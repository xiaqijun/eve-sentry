import hashlib
import json
import time
import uuid
from types import SimpleNamespace

import pytest

from app.server.auth import LOGIN_IP_FAILURE_LIMIT, AuthError, AuthService
from app.server.auth_store import AuthRepository
from tests.auth_test_store import AuthTestStore


class FakeResolver:
    def __init__(self) -> None:
        self.characters = {
            "Alice": {"character_id": 101, "corporation_id": 9001, "corporation_name": "Blue Corp"},
            "Mallory": {"character_id": 202, "corporation_id": 9002, "corporation_name": "Red Corp"},
        }

    def resolve_names(self, names):
        return [
            SimpleNamespace(name=name, category="character", entity_id=self.characters[name]["character_id"])
            for name in names
            if name in self.characters
        ]

    def character_profile(self, character_id):
        for name, value in self.characters.items():
            if value["character_id"] == int(character_id):
                return {"name": name, **value}
        raise RuntimeError("not found")

    def corporation_profile(self, corporation_id):
        return {"corporation_id": int(corporation_id), "name": "Blue Corp"}


@pytest.fixture()
def auth(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    service = AuthService(AuthRepository(store._connect), FakeResolver())
    try:
        yield service
    finally:
        service.close()
        store.close()


def _member(auth):
    return auth.create_user("pilot", "a-strong-password", role="member")


def _seat_key(auth, account_id="seat-account-1", permissions=("monitor",)):
    secret = f"seat-secret-{account_id}"
    now = "2026-09-29T00:00:00+00:00"
    key_id = uuid.uuid4().hex
    auth.repository.create_seat_integration_key(
        {
            "key_id": key_id,
            "account_id": account_id,
            "name": "Seat key",
            "key_prefix": secret[:12],
            "key_hash": hashlib.sha256(secret.encode("utf-8")).hexdigest(),
            "permissions_json": json.dumps(list(permissions)),
            "protocol_version": 1,
            "status": "active",
            "created_at": now,
            "revoked_at": "",
            "revoked_reason": "",
        },
        f"operation-{key_id}",
        f"request-{key_id}",
        auth._audit_record(
            "seat-integration",
            key_id,
            "seat_key.created",
            {"account_id": account_id},
            now=now,
        ),
    )
    return secret, key_id


def test_admin_can_change_own_password_to_ten_characters(auth):
    old_password = "fixture-original-password"
    new_password = "new-pass10"
    user = auth.create_user("admin", old_password, role="admin")
    login = auth.login("admin", old_password)
    principal = auth.authenticate_session(login["session_token"])

    with pytest.raises(AuthError) as short_password:
        auth.change_password(principal, old_password, "shortpass")
    assert short_password.value.code == "weak_password"

    with pytest.raises(AuthError) as short_reset:
        auth.reset_password(user["user_id"], new_password, user["user_id"])
    assert short_reset.value.code == "weak_password"

    updated = auth.change_password(principal, old_password, new_password)
    assert not updated["must_change_password"]
    assert auth.login("admin", new_password)["user"]["user_id"] == user["user_id"]


def test_login_session_and_api_key_secrets_are_not_returned_from_lists(auth):
    user = auth.create_user("admin", "a-strong-password", role="admin")
    login = auth.login("admin", "a-strong-password", "test")
    principal = auth.authenticate_session(login["session_token"])
    assert principal.user_id == user["user_id"]
    assert principal.csrf_token == login["csrf_token"]

    created = auth.create_api_key(user["user_id"], "Desktop", user["user_id"])
    assert created["secret"].startswith("eve_")
    assert "secret" not in auth.list_api_keys(user["user_id"])[0]
    principal = auth.authenticate_api_key(created["secret"])
    assert principal.api_key_type == "desktop"


def test_desktop_key_works_without_esi_identity(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    service = AuthService(AuthRepository(store._connect), resolver=None)
    try:
        user = service.create_user("pilot", "", role="member")
        created = service.create_api_key(user["user_id"], "Monitor", user["user_id"])
        principal = service.authenticate_api_key(created["secret"])
        assert principal.user_id == user["user_id"]
        assert service.list_api_keys(user["user_id"])[0]["status"] == "active"
    finally:
        service.close()
        store.close()


def test_seat_key_authenticates_without_local_account_binding(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    repository = AuthRepository(store._connect)
    service = AuthService(repository, resolver=None, seat_auth_mode="enforce")
    try:
        secret, key_id = _seat_key(service)

        principal = service.authenticate_api_key(secret)
        assert principal.user_id == "seat:seat-account-1"
        assert principal.integration == "seat"
        assert principal.account_id == "seat-account-1"
        assert principal.permissions == ("monitor",)
        assert principal.api_key_id == key_id
        assert service.is_principal_active(principal) is True
        managed = service.list_users_with_api_keys()
        assert managed[0]["user_id"] == "seat:seat-account-1"
        assert managed[0]["keys"][0]["key_id"] == key_id
    finally:
        service.close()
        store.close()


def test_seat_nicknames_follow_accounts_without_changing_identity_or_keys(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    repository = AuthRepository(store._connect)
    service = AuthService(repository, None, seat_auth_mode="enforce")
    try:
        secret, key_id = _seat_key(service, "first")
        _seat_key(service, "second")
        local = _member(service)
        snapshot = [
            {"account_id": account_id, "nickname": "  北辰  "}
            for account_id in ("first", "second", "unknown")
        ]
        service.sync_seat_account_nicknames(snapshot)
        service.sync_seat_account_nicknames(snapshot)
        _seat_key(service, "unknown")

        restarted = AuthService(repository, None, seat_auth_mode="enforce")
        for listing in (restarted.list_users(), restarted.list_users_with_api_keys()):
            users = {row["user_id"]: row for row in listing}
            assert len(users) == 4
            assert users["seat:first"]["username"] == "seat:first"
            assert users["seat:first"]["display_name"] == users["seat:second"]["display_name"] == "北辰"
            assert users["seat:unknown"]["display_name"] == "seat:unknown"
            assert users[local["user_id"]]["username"] == "pilot"
            assert users["seat:first"]["keys"][0]["key_id"] == key_id

        restarted.sync_seat_account_nicknames([
            {"account_id": "first", "nickname": "新昵称"},
            {"account_id": "second", "nickname": ""},
        ])
        names = {row["user_id"]: row["display_name"] for row in restarted.list_users()}
        assert names["seat:first"] == "新昵称"
        assert names["seat:second"] == "seat:second"
        assert restarted.authenticate_api_key(secret).user_id == "seat:first"
        assert len(repository.list_users()) == 1
        assert [row["user_id"] for row in AuthService(repository, None).list_users()] == [local["user_id"]]
    finally:
        store.close()


@pytest.mark.parametrize("invalid", [
    None,
    [None],
    [{}],
    [{"account_id": "", "nickname": "pilot"}],
    [{"account_id": "first", "nickname": 2}],
    [{"account_id": "first", "nickname": "x" * 65}],
    [{"account_id": "first", "nickname": "a\x00b"}],
    [{"account_id": "first", "nickname": "a\nb"}],
    [{"account_id": "first", "nickname": "x"}] * 201,
])
def test_seat_nickname_sync_rejects_invalid_batches_without_partial_writes(auth, invalid):
    _seat_key(auth, "first")
    auth.sync_seat_account_nicknames([{"account_id": "first", "nickname": "原名"}])
    with pytest.raises(AuthError) as error:
        batch = [{"account_id": "first", "nickname": "新名"}, *invalid] if isinstance(invalid, list) else invalid
        auth.sync_seat_account_nicknames(batch)
    assert error.value.status == 400
    assert auth.list_users_with_api_keys()[0]["display_name"] == "原名"


def test_seat_auth_modes_and_revocation_disable_active_principal(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    repository = AuthRepository(store._connect)
    try:
        off = AuthService(repository, resolver=None, seat_auth_mode="off")
        secret, key_id = _seat_key(off, account_id="seat-account-2", permissions=("alert",))
        with pytest.raises(AuthError) as off_error:
            off.authenticate_api_key(secret)
        assert off_error.value.code == "invalid_api_key"
        off.close()

        with pytest.raises(ValueError, match="off or enforce"):
            AuthService(repository, resolver=None, seat_auth_mode="shadow")

        enforce = AuthService(repository, resolver=None, seat_auth_mode="enforce")
        principal = enforce.authenticate_api_key(secret)
        assert principal.user_id == "seat:seat-account-2"
        assert principal.permissions == ("alert",)
        assert enforce.is_principal_active(principal) is True
        repository.revoke_seat_integration_key(
            key_id,
            "2026-09-29T00:01:00+00:00",
            "test",
            enforce._audit_record("admin", key_id, "seat_key.revoked", {}),
        )
        assert enforce.is_principal_active(principal) is False
        with pytest.raises(AuthError) as disabled:
            enforce.authenticate_api_key(secret)
        assert disabled.value.code == "invalid_api_key"
        enforce.close()
    finally:
        store.close()


def test_seat_mode_keeps_regular_api_keys_unchanged(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    service = AuthService(AuthRepository(store._connect), resolver=None, seat_auth_mode="enforce")
    try:
        user = service.create_user("pilot", "a-strong-password", role="member")
        created = service.create_api_key(user["user_id"], "Desktop", user["user_id"])
        principal = service.authenticate_api_key(created["secret"])
        assert principal.integration == ""
        assert principal.api_key_type == "desktop"
    finally:
        service.close()
        store.close()


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_disabled_key_risk_control_trusts_desktop_keys_without_esi(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    service = AuthService(
        AuthRepository(store._connect),
        resolver=None,
        key_risk_control=False,
    )
    try:
        user = service.create_user("pilot", "", role="member")
        created = service.create_api_key(
            user["user_id"], "Admin-issued", "admin-user"
        )

        assert created["identity_verified"] is True
        principal = service.authenticate_api_key(
            created["secret"], allow_unverified=False
        )
        assert principal.identity_verified is True
        assert service.list_api_keys(user["user_id"])[0]["identity_verified"] is True

        direct = service.verify_characters(principal, [])
        queued = service.submit_character_report(
            principal, [], client_id="detector:test"
        )
        assert direct == {
            "verified": True,
            "permanent": True,
            "skipped": True,
            "characters": [],
        }
        assert queued["status"] == "verified"
        assert queued["pending"] is False
        assert queued["skipped"] is True
        assert queued["client_id"] == "detector:test"
        assert service.repository.list_audit()[0]["action"] == "api_key.created"
    finally:
        service.close()
        store.close()


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_key_risk_control_setting_is_persistent_and_pauses_identity_queue(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    repository = AuthRepository(store._connect)
    first = AuthService(repository, FakeResolver(), key_risk_control=True)
    admin = first.create_user("admin", "admin-password-123", role="admin")
    assert first.security_settings() == {"key_risk_control": True}

    updated = first.set_key_risk_control(False, admin["user_id"])
    assert updated == {"key_risk_control": False}
    assert first.security_settings() == {"key_risk_control": False}
    first.close()

    second = AuthService(repository, FakeResolver(), key_risk_control=True)
    try:
        assert second.security_settings() == {"key_risk_control": False}
        assert second._claim_identity_job("test-worker") is None
        actions = [item["action"] for item in repository.list_audit()]
        assert "security.key_risk_control_changed" in actions
    finally:
        second.close()
        store.close()


def test_manually_revoked_api_key_can_be_enabled_then_deleted(auth):
    user = auth.create_user("admin", "a-strong-password", role="admin")
    login = auth.login("admin", "a-strong-password", "test")
    principal = auth.authenticate_session(login["session_token"])
    created = auth.create_api_key(user["user_id"], "Desktop", user["user_id"])

    auth.revoke_api_key(created["key_id"], principal)
    revoked = auth.repository.api_key_by_id(created["key_id"])
    assert revoked["status"] == "revoked"
    assert revoked["revoked_reason"] == "revoked by user"

    auth.enable_api_key(created["key_id"], principal)
    enabled = auth.repository.api_key_by_id(created["key_id"])
    assert enabled["status"] == "active"
    assert enabled["revoked_at"] == ""
    assert enabled["revoked_reason"] == ""

    auth.revoke_api_key(created["key_id"], principal)
    auth.delete_api_key(created["key_id"], principal)
    assert auth.repository.api_key_by_id(created["key_id"]) is None
    assert [item["action"] for item in auth.repository.list_audit()[:4]] == [
        "api_key.deleted",
        "api_key.revoked",
        "api_key.enabled",
        "api_key.revoked",
    ]


def test_automatically_revoked_api_key_cannot_be_enabled(auth):
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    member = _member(auth)
    created = auth.create_api_key(member["user_id"], "Desktop", admin["user_id"])
    login = auth.login("admin", "admin-password-123", "test")
    principal = auth.authenticate_session(login["session_token"])
    auth.set_user_status(member["user_id"], False, admin["user_id"])
    auth.set_user_status(member["user_id"], True, admin["user_id"])

    with pytest.raises(AuthError) as exc_info:
        auth.enable_api_key(created["key_id"], principal)

    assert exc_info.value.code == "api_key_restore_forbidden"


def test_member_password_login_works_without_eve_sso(auth):
    _member(auth)

    login = auth.login("pilot", "a-strong-password", "test")

    assert auth.authenticate_session(login["session_token"]).role == "member"


def test_administrator_deletes_user_and_owned_authentication_records(auth):
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    member = _member(auth)
    auth.create_api_key(member["user_id"], "Desktop", member["user_id"])
    auth.delete_user(member["user_id"], admin["user_id"])

    assert auth.repository.user_by_id(member["user_id"]) is None
    assert auth.repository.list_api_keys(member["user_id"]) == []
    assert auth.repository.list_audit()[0]["action"] == "user.deleted"


def test_administrator_cannot_delete_current_account_or_last_admin(auth):
    admin = auth.create_user("admin", "admin-password-123", role="admin")

    with pytest.raises(AuthError) as self_error:
        auth.delete_user(admin["user_id"], admin["user_id"])
    assert self_error.value.code == "cannot_delete_self"

    member = _member(auth)
    with pytest.raises(AuthError) as last_admin_error:
        auth.delete_user(admin["user_id"], member["user_id"])
    assert last_admin_error.value.code == "cannot_delete_last_admin"


def test_password_and_api_key_secrets_are_only_persisted_as_hashes(auth):
    user = _member(auth)
    stored_user = auth.repository.user_by_id(user["user_id"])
    assert stored_user is not None
    assert stored_user["password_hash"].startswith("$argon2id$")
    assert stored_user["password_hash"] != "a-strong-password"

    created = auth.create_api_key(user["user_id"], "Desktop", user["user_id"])
    stored_key = auth.repository.api_key_by_id(created["key_id"])
    assert stored_key is not None
    assert stored_key["key_hash"] != created["secret"]
    assert created["secret"] not in str(stored_key)


def test_login_rate_limit_blocks_repeated_failures(auth):
    _member(auth)
    for _ in range(5):
        with pytest.raises(AuthError) as exc_info:
            auth.login("pilot", "wrong-password", "198.51.100.10")
        assert exc_info.value.code == "invalid_credentials"

    with pytest.raises(AuthError) as exc_info:
        auth.login("pilot", "a-strong-password", "198.51.100.10")
    assert exc_info.value.status == 429
    assert exc_info.value.code == "login_rate_limited"


def test_login_rate_limit_blocks_one_ip_rotating_usernames(auth):
    remote_ip = "198.51.100.44"
    for index in range(LOGIN_IP_FAILURE_LIMIT):
        with pytest.raises(AuthError) as exc_info:
            auth.login(f"missing-{index}", "wrong-password", remote_ip)
        assert exc_info.value.code == "invalid_credentials"

    with pytest.raises(AuthError) as exc_info:
        auth.login("another-missing-user", "wrong-password", remote_ip)
    assert exc_info.value.status == 429
    assert exc_info.value.code == "login_rate_limited"

    with pytest.raises(AuthError) as other_ip_error:
        auth.login("another-missing-user", "wrong-password", "198.51.100.45")
    assert other_ip_error.value.code == "invalid_credentials"


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_allowed_corporation_permanently_verifies_desktop_key(auth):
    user = _member(auth)
    auth.add_allowed_corporation(9001, user["user_id"])
    created = auth.create_api_key(user["user_id"], "Desktop", user["user_id"])
    pending = auth.authenticate_api_key(created["secret"], allow_unverified=True)

    result = auth.verify_characters(pending, ["Alice"])

    assert result["verified"] is True
    assert result["permanent"] is True
    assert auth.authenticate_api_key(created["secret"]).identity_verified is True


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_character_id_verification_skips_name_resolution(auth):
    user = _member(auth)
    auth.add_allowed_corporation(9001, user["user_id"])
    created = auth.create_api_key(user["user_id"], "Desktop", user["user_id"])
    principal = auth.authenticate_api_key(created["secret"], allow_unverified=True)
    auth.resolver.resolve_names = lambda _names: (_ for _ in ()).throw(
        AssertionError("character ID verification must not search by name")
    )

    result = auth.verify_characters(principal, character_ids=[101])

    assert result["verified"] is True
    assert result["characters"] == [
        {
            "character_id": 101,
            "character_name": "Alice",
            "corporation_id": 9001,
            "corporation_name": "Blue Corp",
        }
    ]


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_character_report_is_idempotent_and_returns_completed_result(auth):
    user = _member(auth)
    auth.add_allowed_corporation(9001, user["user_id"])
    created = auth.create_api_key(user["user_id"], "Desktop", user["user_id"])
    principal = auth.authenticate_api_key(created["secret"], allow_unverified=True)

    first = auth.submit_character_report(
        principal,
        client_id="detector:test",
        character_ids=[101],
    )
    duplicate = auth.submit_character_report(
        principal,
        client_id="detector:test",
        character_ids=[101, 101],
    )

    assert first["status"] == "queued"
    assert duplicate["job_id"] == first["job_id"]
    deadline = time.monotonic() + 3
    completed = duplicate
    while time.monotonic() < deadline:
        completed = auth.submit_character_report(
            principal,
            client_id="detector:test",
            character_ids=[101],
        )
        if completed["status"] == "verified":
            break
        time.sleep(0.02)

    assert completed["verified"] is True
    assert completed["characters"][0]["character_name"] == "Alice"
    verified_audits = [
        item for item in auth.repository.list_audit()
        if item["action"] == "identity.verified"
    ]
    assert len(verified_audits) == 1
    assert verified_audits[0]["details"]["client_id"] == "detector:test"


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_character_report_retries_transient_failures_without_audit_flood(
    auth,
    monkeypatch,
):
    class FlakyResolver(FakeResolver):
        def __init__(self):
            super().__init__()
            self.failures = 2

        def character_profile(self, character_id):
            if self.failures:
                self.failures -= 1
                raise RuntimeError("Bad Gateway")
            return super().character_profile(character_id)

    monkeypatch.setattr("app.server.auth.IDENTITY_RETRY_BASE_SECONDS", 0.01)
    auth.resolver = FlakyResolver()
    user = _member(auth)
    auth.add_allowed_corporation(9001, user["user_id"])
    created = auth.create_api_key(user["user_id"], "Desktop", user["user_id"])
    principal = auth.authenticate_api_key(created["secret"], allow_unverified=True)

    pending = auth.submit_character_report(principal, ["Alice"])
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        pending = auth.submit_character_report(principal, ["Alice"])
        if pending["status"] == "verified":
            break
        time.sleep(0.05)

    assert pending["status"] == "verified"
    actions = [item["action"] for item in auth.repository.list_audit()]
    assert actions.count("identity.check_failed") == 1
    assert actions.count("identity.verified") == 1


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_identity_worker_does_not_audit_success_after_losing_its_lease(auth):
    user = _member(auth)
    auth.add_allowed_corporation(9001, user["user_id"])
    created = auth.create_api_key(user["user_id"], "Desktop", user["user_id"])
    key = auth.repository.api_key_by_id(created["key_id"])

    auth._process_identity_job(
        {
            "job_id": "expired-job",
            "api_key_id": key["key_id"],
            "user_id": user["user_id"],
            "client_id": "detector:test",
            "names": ["Alice"],
            "attempt_count": 1,
        },
        "expired-lease",
    )

    actions = [item["action"] for item in auth.repository.list_audit()]
    assert "identity.verified" not in actions


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_user_bound_character_whitelist_allows_character(auth):
    user = _member(auth)
    auth.add_whitelist_character(user["user_id"], 202, "alt", user["user_id"])
    created = auth.create_api_key(user["user_id"], "Desktop", user["user_id"])
    pending = auth.authenticate_api_key(created["secret"], allow_unverified=True)

    assert auth.verify_characters(pending, ["Mallory"])["verified"] is True


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_confirmed_unauthorized_character_revokes_only_submitting_key(auth):
    user = _member(auth)
    first = auth.create_api_key(user["user_id"], "One", user["user_id"])
    second = auth.create_api_key(user["user_id"], "Two", user["user_id"])
    pending = auth.authenticate_api_key(first["secret"], allow_unverified=True)

    with pytest.raises(AuthError) as exc_info:
        auth.verify_characters(pending, ["Mallory"])

    with pytest.raises(AuthError):
        auth.verify_characters(pending, ["Mallory"])

    assert exc_info.value.code == "unauthorized_eve_character"
    actions = [item["action"] for item in auth.repository.list_audit()]
    assert actions.count("identity.key_revoked") == 1
    assert auth.repository.user_by_id(user["user_id"])["status"] == "active"
    assert auth.repository.api_key_by_id(first["key_id"])["status"] == "revoked"
    assert auth.repository.api_key_by_id(second["key_id"])["status"] == "active"
    assert auth.authenticate_api_key(second["secret"], allow_unverified=True).user_id == user["user_id"]
    audit = auth.repository.list_audit()[0]
    assert audit["action"] == "identity.key_revoked"
    assert audit["details"]["api_key_id"] == first["key_id"]


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_identity_audit_records_client_key_character_and_failure_reason(auth):
    user = _member(auth)
    auth.add_allowed_corporation(9001, user["user_id"])
    created = auth.create_api_key(user["user_id"], "Main monitor", user["user_id"])
    pending = auth.authenticate_api_key(created["secret"], allow_unverified=True)

    auth.verify_characters(pending, ["Alice"])

    verified = auth.repository.list_audit()[0]
    assert verified["action"] == "identity.verified"
    assert verified["details"]["api_key_id"] == created["key_id"]
    assert verified["details"]["api_key_name"] == "Main monitor"
    assert verified["details"]["api_key_prefix"] == created["key_prefix"]
    assert verified["details"]["characters"][0]["character_name"] == "Alice"

    with pytest.raises(AuthError) as exc_info:
        auth.verify_characters(pending, ["Unknown Person"])

    assert exc_info.value.code == "identity_validation_unavailable"
    failed = auth.repository.list_audit()[0]
    assert failed["action"] == "identity.check_failed"
    assert failed["details"] == {
        "api_key_id": created["key_id"],
        "api_key_name": "Main monitor",
        "api_key_prefix": created["key_prefix"],
        "characters": ["Unknown Person"],
        "error_code": "identity_validation_unavailable",
        "reason": "EVE character could not be resolved: Unknown Person",
    }
    assert auth.repository.user_by_id(user["user_id"])["status"] == "active"
    assert auth.repository.api_key_by_id(created["key_id"])["status"] == "active"


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_unresolved_character_blocks_without_disabling_user(auth):
    user = _member(auth)
    created = auth.create_api_key(user["user_id"], "Desktop", user["user_id"])
    pending = auth.authenticate_api_key(created["secret"], allow_unverified=True)

    with pytest.raises(AuthError) as exc_info:
        auth.verify_characters(pending, ["Unknown Person"])

    assert exc_info.value.status == 503
    assert auth.repository.user_by_id(user["user_id"])["status"] == "active"


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_missing_listener_does_not_disable_user_or_key(auth):
    user = _member(auth)
    created = auth.create_api_key(user["user_id"], "Desktop", user["user_id"])
    principal = auth.authenticate_api_key(created["secret"])

    with pytest.raises(AuthError) as exc_info:
        auth.verify_characters(principal, [])

    assert exc_info.value.code == "eve_listener_required"
    assert auth.repository.user_by_id(user["user_id"])["status"] == "active"
    assert auth.repository.api_key_by_id(created["key_id"])["status"] == "active"


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_removed_rule_revokes_desktop_keys_without_disabling_user(auth):
    user = _member(auth)
    auth.add_allowed_corporation(9001, user["user_id"])
    created = auth.create_api_key(user["user_id"], "Desktop", user["user_id"])
    service = auth.create_api_key(
        user["user_id"], "Service", user["user_id"], key_type="service_readonly"
    )
    pending = auth.authenticate_api_key(created["secret"], allow_unverified=True)
    auth.verify_characters(pending, ["Alice"])

    auth.delete_allowed_corporation(9001, user["user_id"])
    assert auth.repository.user_by_id(user["user_id"])["status"] == "active"
    assert auth.repository.api_key_by_id(created["key_id"])["status"] == "revoked"
    assert auth.repository.api_key_by_id(service["key_id"])["status"] == "active"
    assert auth.authenticate_api_key(service["secret"]).is_read_only is True
    with pytest.raises(AuthError):
        auth.authenticate_api_key(created["secret"], allow_unverified=True)


def test_standalone_account_key_is_unique_and_rotation_invalidates_old_access(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    store = AuthTestStore(tmp_path / "intel.json")
    service = AuthService(AuthRepository(store._connect), None, local_client_keys_enabled=True)
    try:
        user_id = _member(service)["user_id"]

        def issue():
            try:
                return service.create_api_key(user_id, "Pilot", user_id, key_type="local_client")
            except AuthError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: issue(), range(2)))
        assert outcomes.count("local_client_key_exists") == 1
        old = next(outcome for outcome in outcomes if isinstance(outcome, dict))
        active = service.authenticate_api_key(old["secret"])
        with pytest.raises(AuthError, match="current device key"):
            service.create_api_key(user_id, "Pilot", user_id, key_type="local_client", replace_key_id="different-key")
        assert service.is_principal_active(active)
        new = service.create_api_key(
            user_id, "Pilot", user_id, key_type="local_client", replace_key_id=old["key_id"],
        )
        assert not service.is_principal_active(active)
        with pytest.raises(AuthError):
            service.authenticate_api_key(old["secret"])
        assert service.authenticate_api_key(new["secret"]).api_key_id == new["key_id"]
        assert [k["key_id"] for k in service.list_api_keys(user_id) if k["status"] == "active"] == [new["key_id"]]
        audit = service.repository.list_audit()
        assert any(entry["action"] == "api_key.rotated" for entry in audit)
    finally:
        service.close()
        store.close()


def test_standalone_cannot_restore_another_key_while_one_is_active(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    service = AuthService(AuthRepository(store._connect), None, local_client_keys_enabled=True)
    try:
        member = _member(service)
        user_id = member["user_id"]
        session = service.login(member["username"], "a-strong-password", "test")
        principal = service.authenticate_session(session["session_token"])
        first = service.create_api_key(user_id, "Pilot", user_id, key_type="local_client")
        service.revoke_api_key(first["key_id"], principal)
        second = service.create_api_key(user_id, "Pilot", user_id, key_type="local_client")
        with pytest.raises(AuthError) as conflict:
            service.enable_api_key(first["key_id"], principal)
        assert conflict.value.code == "local_client_key_exists"
        assert service.authenticate_api_key(second["secret"]).api_key_id == second["key_id"]
    finally:
        service.close()
        store.close()


def test_automatic_device_key_audit_failure_rolls_back_new_user(tmp_path):
    import sqlite3

    from app.server.seat_token_vault import SecretCipher

    store = AuthTestStore(tmp_path / "intel.json")
    repository = AuthRepository(store._connect)
    service = AuthService(
        repository, None, local_client_keys_enabled=True,
        device_key_cipher=SecretCipher(tmp_path / "device-keys.key"),
    )
    try:
        with store._connect() as connection:
            connection.execute("""
                CREATE TRIGGER reject_key_audit BEFORE INSERT ON auth_audit_log
                WHEN NEW.action = 'api_key.created'
                BEGIN SELECT RAISE(ABORT, 'device audit unavailable'); END
            """)

        with pytest.raises(sqlite3.IntegrityError, match="device audit unavailable"):
            service.create_user("pilot", "", issue_device_key=True)

        assert repository.user_by_username("pilot") is None
        _, keys = repository.list_users_and_api_keys()
        assert keys == []
        assert repository.list_audit() == []
    finally:
        service.close()
        store.close()
