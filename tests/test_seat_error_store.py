"""Retention, privacy and attribution for the administrator's SeAT error feed."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime, timedelta

from app.server.auth import AuthService
from app.server.auth_store import AuthRepository, migrate_auth_schema
from tests.auth_test_store import AuthTestStore
from tests.test_http_server import _create_seat_http_key


def test_seat_errors_expose_only_safe_labels_and_verified_accounts(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    repo = AuthRepository(store._connect)
    auth = AuthService(repo, None, seat_auth_mode="enforce")
    try:
        admin = auth.create_user("operator", "test-password", display_name="private note", role="admin")
        key = _create_seat_http_key(auth, admin["user_id"], account_id="account-N")
        auth.sync_seat_account_nicknames([{"account_id": "account-N", "nickname": "北辰"}])
        secret = "untrusted bearer token / query / exception text"
        repo.record_seat_error(operation=secret, reason=secret)
        assert repo.list_seat_errors() == []
        repo.record_seat_error(operation="settings.update", reason="seat_settings_conflict", actor_user_id=admin["user_id"])
        repo.record_seat_error(operation="keys.revoke", reason="integration_storage_error", key_id=key["key_id"])
        repo.record_seat_error(operation="keys.create", reason="invalid_permissions", account_id="account-N")
        repo.record_seat_error(operation="keys.create", reason="seat_integration_unauthorized", account_id="account-N")
        repo.record_seat_error(operation="keys.create", reason="operation_conflict", account_id=secret, key_id=key["key_id"])
        repo.record_seat_error(operation="keys.revoke", reason=secret, key_id=secret)
        rows = repo.list_seat_errors()
        assert [row["account_name"] for row in rows] == [None, None, None, "北辰", "北辰", "operator"]
        assert rows[0]["reason"] == "操作失败"
        assert rows[2]["reason"] == "服务令牌缺失或无效"
        assert rows[-1]["operation"] == "保存接入设置"
        assert all(set(row) == {"id", "created_at", "operation", "reason", "account_name"} for row in rows)
        assert all(datetime.fromisoformat(row["created_at"]).utcoffset() == timedelta(0) for row in rows)
        with store._connect() as connection:
            raw_rows = [tuple(row) for row in connection.execute("SELECT * FROM seat_recent_errors")]
        for sensitive in (secret, key["secret"], key["key_id"], admin["user_id"], "private note"):
            assert sensitive not in str(raw_rows)
    finally:
        store.close()


def test_failed_key_creation_attributes_only_an_authenticated_unambiguous_account(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    repo = AuthRepository(store._connect)
    auth = AuthService(repo, None, seat_auth_mode="enforce")
    try:
        _create_seat_http_key(auth, "", account_id="existing-owner")
        other = _create_seat_http_key(auth, "", account_id="other-owner")
        auth.sync_seat_account_nicknames([{"account_id": "existing-owner", "nickname": "北辰"}])
        for operation, reason, key_id, account_id in (
            ("keys.create", "invalid_permissions", "new-key", "existing-owner"),
            ("keys.create", "integration_storage_error", "new-key", "existing-owner"),
            ("keys.create", "operation_conflict", other["key_id"], "existing-owner"),
            ("keys.create", "invalid_permissions", "new-key", "unknown-owner"),
            ("keys.create", "seat_integration_unauthorized", "new-key", "existing-owner"),
            ("keys.revoke", "seat_key_not_found", "new-key", "existing-owner"),
        ):
            repo.record_seat_error(operation=operation, reason=reason, key_id=key_id, account_id=account_id)
        assert [row["account_name"] for row in reversed(repo.list_seat_errors())] == [
            "北辰", "北辰", None, None, None, None,
        ]
    finally:
        store.close()


def test_rejected_authenticated_sessions_keep_the_verified_username(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    repo = AuthRepository(store._connect)
    auth = AuthService(repo, None)
    try:
        admin = auth.create_user("operator", "test-password", role="admin")
        member = auth.create_user("member", "test-password")
        repo.record_seat_error(operation="settings.update", reason="invalid_csrf_token", actor_user_id=admin["user_id"])
        repo.record_seat_error(operation="settings.read", reason="forbidden", actor_user_id=member["user_id"])
        repo.record_seat_error(operation="settings.read", reason="invalid_session", actor_user_id=admin["user_id"])
        repo.record_seat_error(operation="settings.read", reason="forbidden")
        assert [row["account_name"] for row in repo.list_seat_errors()] == [None, None, "member", "operator"]
    finally:
        store.close()


def test_seat_errors_stay_bounded_across_writers_and_restart(tmp_path):
    database = tmp_path / "errors.sqlite"

    @contextmanager
    def connect():
        with closing(sqlite3.connect(database, timeout=30)) as connection, connection:
            connection.row_factory = sqlite3.Row
            yield connection

    with connect() as connection:
        migrate_auth_schema(connection)

    def write_batch():
        repo = AuthRepository(connect)
        for _ in range(30):
            repo.record_seat_error(operation="client_usage.read", reason="invalid_cursor")

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(write_batch) for _ in range(4)]
        for future in futures:
            future.result()
    with connect() as connection:
        migrate_auth_schema(connection)
        assert connection.execute("SELECT COUNT(*) FROM seat_recent_errors").fetchone()[0] == 100
    rows = AuthRepository(connect).list_seat_errors()
    assert [row["id"] for row in rows] == [str(i) for i in range(120, 100, -1)]


def test_seat_error_write_failure_rolls_back_and_allows_recovery(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    repo = AuthRepository(store._connect)
    try:
        with store._connect() as connection:
            connection.execute("""
                CREATE TRIGGER reject_error BEFORE INSERT ON seat_recent_errors
                BEGIN SELECT RAISE(ABORT, 'failed to store event'); END
            """)
        repo.record_seat_error(operation="token.copy", reason="seat_token_required")
        assert repo.list_seat_errors() == []
        with store._connect() as connection:
            connection.execute("DROP TRIGGER reject_error")
        repo.record_seat_error(operation="token.copy", reason="seat_token_required")
        assert [row["id"] for row in repo.list_seat_errors()] == ["1"]
    finally:
        store.close()
