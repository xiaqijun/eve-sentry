"""Administrator projection of recorded SeAT alert-client intervals."""

from types import SimpleNamespace

from app.server import map_settings
from app.server.auth import AuthService
from app.server.auth_store import AuthRepository
from app.server.http_server import IntelHTTPServer
from app.server.intel_store import StarSystem
from app.server.seat_billing import SeatBillingRepository
from tests.auth_test_store import AuthTestStore
from tests.test_http_server import authenticated_request
from tests.test_seat_runtime_settings import browser_session


PATH = "/api/v1/admin/seat-integration/usage"


def test_recent_usage_uses_stable_record_order_and_actual_intervals(tmp_path, monkeypatch):
    store = AuthTestStore(tmp_path / "intel.json")
    repository = AuthRepository(store._connect)
    auth = AuthService(repository, None)
    admin = auth.create_user("admin", "test-password", role="admin")
    auth.create_user("member", "test-password")
    api_key = auth.create_api_key(admin["user_id"], "private", admin["user_id"])
    store.set_map_data({
        "Example": StarSystem(name="Example", x=1, y=2, system_id=30000111),
        "System 30000999": StarSystem(name="System 30000999", x=2, y=3, system_id=30000999),
    }, [])
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    try:
        url = server.url + PATH
        session = browser_session(auth, "admin")
        assert authenticated_request(url)[0] == 401
        assert authenticated_request(url, headers=browser_session(auth, "member"))[0] == 403
        assert authenticated_request(url, headers={"Authorization": "Bearer " + api_key["secret"]})[0] == 403
        assert authenticated_request(url, headers=session)[2] == {"usage": []}
        with store._connect() as connection:
            connection.execute(
                "INSERT INTO seat_account_nicknames (account_id, nickname) VALUES (?, ?)",
                ("account-a", "北辰"),
            )
        billing = SeatBillingRepository(store._connect)
        for i in range(25):
            billing.record_client_usage({
                "account_id": "account-a" if i % 2 else "account-b",
                "key_id": "private-key", "client_id": f"private-client-{i}",
                "system_id": "30000111" if i % 2 else "30000999",
                "usage_id": f"event-{i:02}", "started_at": "2026-12-05T10:00:00Z",
                "ended_at": "2026-12-05T10:00:17Z", "duration_seconds": 17,
                "created_at": "2026-12-05T11:00:00Z",
            })
        with store._connect() as connection:
            connection.execute(
                "UPDATE seat_client_usage SET system_id = '', created_at = '2027-01-01' WHERE usage_id = 'event-24'"
            )
        status, headers, payload = authenticated_request(url, headers=session)
        assert status == 200 and headers["Cache-Control"] == "no-store"
        assert payload == {"usage": [
            {"id": f"event-{i:02}", "account_name": "北辰" if i % 2 else "seat:account-b",
             "system_name": "Example" if i % 2 else None,
             "system_id": "30000111" if i % 2 else "30000999",
             "started_at": "2026-12-05T10:00:00Z", "ended_at": "2026-12-05T10:00:17Z",
             "duration_seconds": 17}
            for i in range(23, 3, -1)
        ]}
        with store._connect() as connection:
            connection.execute("DROP TABLE seat_client_usage")
        status, _, payload = authenticated_request(url, headers=session)
        assert status == 503 and payload["code"] == "billing_storage_error"
        monkeypatch.setattr(store, "_connect", None)
        status, _, payload = authenticated_request(url, headers=session)
        assert status == 503 and payload["code"] == "billing_storage_unavailable"
    finally:
        server.stop()
        store.close()


def test_usage_system_name_can_resolve_outside_current_map(tmp_path, monkeypatch):
    store = AuthTestStore(tmp_path / "intel.json")
    try:
        store.set_map_data({}, [])
        monkeypatch.setattr(map_settings, "catalogue", lambda _: (
            [{"system_id": 30000111, "name": "Example"}], []
        ))
        assert map_settings.system_names_for_ids(
            store, SimpleNamespace(sde_path="catalogue"), {"30000111", "30000999"},
        ) == {"30000111": "Example"}
    finally:
        store.close()
