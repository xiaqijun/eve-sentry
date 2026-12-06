"""End-to-end error sampling and attribution for the SeAT integration."""

import json
from http.client import HTTPConnection
from urllib.parse import urlsplit
from uuid import uuid4

import pytest

from app.server import seat_errors
from app.server.auth import AuthService
from app.server.auth_store import AuthRepository
from app.server.http_server import IntelHTTPServer, IntelRequestHandler
from tests.auth_test_store import AuthTestStore
from tests.test_http_server import _create_seat_http_key, authenticated_request
from tests.test_seat_runtime_settings import browser_session


ADMIN = "/api/v1/admin/seat-integration"
INTEGRATION = "/api/v1/integrations/seat"
TOKEN = "synthetic-test-service-token-only-0123456789"


@pytest.fixture
def site(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    repo = AuthRepository(store._connect)
    auth = AuthService(repo, None, seat_auth_mode="enforce")
    admin = auth.create_user("admin", "test-password", role="admin")
    auth.create_user("member", "test-password")
    server = IntelHTTPServer(store, port=0, auth_service=auth, seat_integration_token=TOKEN)
    server.start()
    try:
        yield server, auth, admin
    finally:
        server.stop()
        store.close()


def test_only_failed_seat_operations_are_visible_to_admin_sessions(site, monkeypatch):
    server, auth, admin = site
    admin_session = browser_session(auth, "admin")
    member = browser_session(auth, "member")
    url = server.url + ADMIN
    errors = url + "/errors"
    assert authenticated_request(errors)[0] == 401
    assert authenticated_request(errors, headers=member)[0] == 403
    key = auth.create_api_key(admin["user_id"], "admin API", admin["user_id"])
    assert authenticated_request(errors, headers={"Authorization": "Bearer " + key["secret"]})[0] == 403
    assert authenticated_request(url, headers=admin_session)[0] == 200
    assert authenticated_request(server.url + "/api/v1/admin/users", headers=member)[0] == 403
    assert authenticated_request(errors, headers=admin_session)[2] == {"errors": []}
    assert authenticated_request(url, headers=member)[0] == 403
    csrf = dict(admin_session, **{"X-CSRF-Token": "invalid-test-csrf"})
    assert authenticated_request(url, "POST", {}, csrf)[0] == 403
    invalid_change = {"revision": 12, "enabled": True}
    assert authenticated_request(url, "POST", invalid_change, admin_session)[0] == 409
    # The auth repository is healthy while the business store is unavailable.
    monkeypatch.setattr(server.store, "_connect", None)
    assert authenticated_request(url + "/usage", headers=admin_session)[0] == 503
    status, headers, body = authenticated_request(errors, headers=admin_session)
    assert status == 200 and headers["Cache-Control"] == "no-store"
    rows = body["errors"]
    assert [(row["operation"], row["reason"], row["account_name"]) for row in rows] == [
        (seat_errors.OPERATIONS[op], seat_errors.REASONS[code], name) for op, code, name in [
            ("usage.read", "billing_storage_unavailable", "admin"),
            ("settings.update", "seat_settings_conflict", "admin"),
            ("settings.update", "invalid_csrf_token", "admin"),
            ("settings.read", "forbidden", "member"),
        ]
    ]
    assert all(set(row) == {"id", "created_at", "operation", "reason", "account_name"} for row in rows)
    assert len({row["id"] for row in rows}) == 4

    def unavailable(*args, **kwargs):
        raise RuntimeError("private-error-canary")

    with monkeypatch.context() as patch:
        patch.setattr(auth.repository, "list_seat_errors", unavailable)
        status, _, payload = authenticated_request(errors, headers=admin_session)
        assert status == 503 and "private-error-canary" not in str(payload)
    with monkeypatch.context() as patch:
        patch.setattr(auth.repository, "record_seat_error", unavailable)
        status, _, payload = authenticated_request(url, "POST", invalid_change, admin_session)
        assert status == 409 and payload["code"] == "seat_settings_conflict"
    assert authenticated_request(errors, headers=admin_session)[2] == body


def test_service_key_attribution_sampling_and_keepalive_isolation(site, monkeypatch):
    server, auth, admin = site
    monkeypatch.setattr(IntelRequestHandler, "protocol_version", "HTTP/1.1")
    account = str(uuid4())
    key = _create_seat_http_key(auth, admin["user_id"], account_id=account)
    auth.sync_seat_account_nicknames([{"account_id": account, "nickname": "北辰"}])
    admin_session = browser_session(auth, "admin")
    origin = urlsplit(server.url)
    conn = HTTPConnection(origin.hostname, origin.port, timeout=8)

    def request(method, path, headers, body=None):
        encoded = json.dumps(body).encode() if body is not None else None
        conn.request(method, path, body=encoded, headers={**headers, "Content-Type": "application/json"})
        response = conn.getresponse()
        return response.status, json.loads(response.read())

    try:
        valid = {"Authorization": "Bearer " + TOKEN}
        invalid = {"Authorization": "Bearer private-bearer-canary"}
        assert request("GET", INTEGRATION + "/alert-consumption", valid)[0] == 200
        socket = conn.sock
        assert socket is not None
        body = {"operation_id": "private-body-canary", "key_id": key["key_id"], "account_id": account}
        assert request("POST", INTEGRATION + "/keys", valid, body)[0] == 400
        new_key_id = str(uuid4())
        new_key = {"operation_id": str(uuid4()), "key_id": new_key_id, "account_id": account}
        status, failure = request("POST", INTEGRATION + "/keys", valid, new_key)
        assert status == 400 and failure["code"] == "invalid_name"
        assert auth.repository.seat_integration_key_by_id(new_key_id) is None
        # A later request on this connection cannot inherit a verified target.
        for _ in range(2):
            assert request("POST", INTEGRATION + "/keys?account_id=" + account, invalid)[0] == 401
        assert request("GET", INTEGRATION + "/client-usage?after=private-query-canary", valid)[0] == 400
        assert request("DELETE", INTEGRATION + "/keys/private-path-canary", valid)[0] == 404
        status, report = request("GET", ADMIN + "/errors", admin_session)
        assert conn.sock is socket and status == 200
        rows = report["errors"]
        assert [(row["operation"], row["reason"], row["account_name"]) for row in rows] == [
            (seat_errors.OPERATIONS[op], seat_errors.REASONS[code], name) for op, code, name in [
                ("keys.revoke", "seat_key_not_found", None),
                ("client_usage.read", "invalid_cursor", None),
                ("keys.create", "seat_integration_unauthorized", None),
                ("keys.create", "invalid_name", "北辰"),
                ("keys.create", "invalid_operation_id", "北辰"),
            ]
        ]
        serialized = json.dumps(report)
        assert all(private not in serialized for private in (
            "private-", account, key["key_id"], new_key_id, key["secret"], TOKEN,
        ))
    finally:
        conn.close()


def test_service_auth_check_is_separate_from_consumption_audit(site):
    server, auth, _ = site
    check_url = server.url + INTEGRATION + "/auth-check"
    billing_url = server.url + INTEGRATION + "/alert-consumption"
    errors_url = server.url + ADMIN + "/errors"
    admin_session = browser_session(auth, "admin")
    valid = {"Authorization": "Bearer " + TOKEN}
    invalid = {"Authorization": "Bearer wrong-test-service-token"}

    for headers in ({}, invalid, admin_session):
        assert authenticated_request(check_url, headers=headers)[0] == 401
    status, headers, result = authenticated_request(check_url, headers=valid)
    assert status == 200
    assert headers["Cache-Control"] == "no-store"
    assert result == {"ok": True}
    assert authenticated_request(errors_url, headers=admin_session)[2] == {"errors": []}

    status, _, result = authenticated_request(billing_url, headers=invalid)
    assert status == 401 and result["code"] == "seat_integration_unauthorized"
    status, _, result = authenticated_request(billing_url, headers=valid)
    assert status == 200 and result == {"enabled": False, "protocol_version": 1}
    status, _, result = authenticated_request(errors_url, headers=admin_session)
    assert status == 200
    assert [(row["operation"], row["reason"]) for row in result["errors"]] == [
        (seat_errors.OPERATIONS["consumption.read"], seat_errors.REASONS["seat_integration_unauthorized"])
    ]
