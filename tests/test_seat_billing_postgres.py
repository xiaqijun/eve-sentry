"""Real PostgreSQL upgrade and online-time evidence regressions."""

from contextlib import contextmanager
import os
import uuid

import pytest

from app.server.postgres_store import _PostgresConnection
from app.server.postgres_store import PostgreSQLIntelStore
from app.server.intel_store import IntelStore, StarSystem
from app.server.seat_billing import SeatBillingRepository, migrate_seat_billing_schema


DSN = os.environ.get("EVE_SENTRY_TEST_POSTGRES_DSN", "").strip()
if not DSN:
    pytest.skip("EVE_SENTRY_TEST_POSTGRES_DSN is not configured", allow_module_level=True)

psycopg = pytest.importorskip("psycopg")
from psycopg import sql
from psycopg.rows import dict_row


@pytest.fixture
def database():
    schema = "seat_billing_test_" + uuid.uuid4().hex
    with psycopg.connect(DSN) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

    @contextmanager
    def connect():
        with _PostgresConnection(psycopg.connect(DSN, row_factory=dict_row)) as connection:
            connection.execute(f'SET LOCAL search_path TO "{schema}"')
            yield connection

    try:
        with connect() as connection:
            migrate_seat_billing_schema(connection)
        yield connect
    finally:
        with psycopg.connect(DSN) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def interval(**overrides):
    return {
        "account_id": "account-a", "key_id": "key-a", "client_id": "shared-client",
        "system_id": "30000142", "system_name": "Jita", "primary_generation": 1,
        "started_at": "2026-10-24T12:00:00+00:00",
        "ended_at": "2026-10-24T12:00:10+00:00", "duration_seconds": 10,
        **overrides,
    }


def test_name_only_detector_evidence_attributes_postgres_usage(database, tmp_path):
    store = PostgreSQLIntelStore.__new__(PostgreSQLIntelStore)
    store._load_reports = lambda: []
    IntelStore.__init__(store, tmp_path / "unused.json", systems={
        "R-YWID": StarSystem("R-YWID", 0, 0, system_id=30003631),
        "S-KSWL": StarSystem("S-KSWL", 1, 1, system_id=30003629),
    }, links=[])
    store._connect = database
    store._upsert_active_intel_rows = lambda _connection, _rows: None
    store._persist_hostile_wave_changes = lambda _connection, _changes: None
    store._persist_intel_events = lambda _connection, _events: None
    try:
        for system_name in ("R-YWID", "S-KSWL"):
            for seen_at in ("2026-10-24T12:00:00+00:00", "2026-10-24T12:00:10+00:00"):
                store.record_hostile_presence({
                    "client_id": "detector-" + system_name, "system_name": system_name,
                    "hostile_icon_count": 0, "seen_at": seen_at, "server_received_at": seen_at,
                    "seat_account_id": "account-a", "seat_key_id": "monitor-key",
                })
        repository = SeatBillingRepository(database)
        assert {row["system_id"] for row in repository.list_monitor_contributions()["contributions"]} == {30003631, 30003629}
        selected = interval(system_ids=[30003631, 30003629])
        result = repository.record_client_usage(selected)
        assert {row["system_id"] for row in result["usages"]} == {"30003631", "30003629"}
        assert repository.record_client_usage(selected)["created"] is False
        assert len(repository.list_client_usage()["usage"]) == 2
    finally:
        IntelStore.close(store)


@pytest.mark.parametrize("legacy_columns", [
    "client_id, started_at, ended_at",
    "client_id, system_id, started_at, ended_at",
])
@pytest.mark.parametrize("legacy_kind", ["index", "constraint"])
def test_upgrade_preserves_usage_and_separates_accounts_and_keys(database, legacy_columns, legacy_kind):
    repository = SeatBillingRepository(database)
    saved = repository.record_client_usage(interval())["usage"]
    with database() as connection:
        constraints = connection.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid = 'seat_client_usage'::regclass AND contype = 'u'"
        ).fetchall()
        for row in constraints:
            connection.execute('ALTER TABLE seat_client_usage DROP CONSTRAINT "' + row["conname"] + '"')
        connection.execute("DROP INDEX IF EXISTS idx_seat_client_usage_identity")
        if legacy_kind == "index":
            connection.execute(f"CREATE UNIQUE INDEX idx_seat_client_usage_identity ON seat_client_usage ({legacy_columns})")
        else:
            connection.execute(f"ALTER TABLE seat_client_usage ADD UNIQUE ({legacy_columns})")
        connection.execute("CREATE INDEX unrelated_usage_account ON seat_client_usage(account_id)")

    with database() as connection:
        migrate_seat_billing_schema(connection)
        before = connection.execute("SELECT indexrelid FROM pg_index WHERE indrelid='seat_client_usage'::regclass ORDER BY indexrelid").fetchall()
        migrate_seat_billing_schema(connection)
        after = connection.execute("SELECT indexrelid FROM pg_index WHERE indrelid='seat_client_usage'::regclass ORDER BY indexrelid").fetchall()
        assert after == before

    assert repository.record_client_usage(interval())["created"] is False
    assert repository.record_client_usage(interval(account_id="account-b"))["created"] is True
    assert repository.record_client_usage(interval(key_id="key-b"))["created"] is True
    rows = repository.list_client_usage()["usage"]
    assert len(rows) == 3
    assert next(row for row in rows if row["usage_id"] == saved["usage_id"]) == saved
    with database() as connection:
        assert connection.execute("SELECT to_regclass('unrelated_usage_account') AS name").fetchone()["name"]


def test_upgrade_removes_truncated_monitor_constraint(database):
    repository = SeatBillingRepository(database)
    saved = repository.record_monitor_contribution(interval())["contribution"]
    with database() as connection:
        # PostgreSQL truncates the generated constraint name to 63 bytes.
        connection.execute("ALTER TABLE seat_monitor_contributions ADD UNIQUE (client_id, system_name, primary_generation, started_at, ended_at)")
        migrate_seat_billing_schema(connection)
        migrate_seat_billing_schema(connection)
    assert repository.record_monitor_contribution(interval())["created"] is False
    assert repository.record_monitor_contribution(interval(account_id="account-b"))["created"] is True
    assert repository.record_monitor_contribution(interval(key_id="key-b"))["created"] is True
    rows = repository.list_monitor_contributions()["contributions"]
    assert len(rows) == 3
    assert next(row for row in rows if row["contribution_id"] == saved["contribution_id"]) == saved


def test_usage_page_bounds_postgres(database):
    repository = SeatBillingRepository(database)
    assert repository.list_client_usage()["committed_watermark"] == ""
    start = "2026-10-24T12:00:10+00:00"
    end = "2026-10-24T12:01:10+00:00"
    for identifier, stamp in (("z", start), ("b", end), ("a", end)):
        repository.record_client_usage(interval(
            usage_id=identifier, created_at=stamp, client_id=identifier,
        ))
    page = repository.list_client_usage(after=f"{start}|z", limit=2)
    assert [row["usage_id"] for row in page["usage"]] == ["a", "b"]
    assert page["has_more"] and page["next_cursor"] == f"{end}|b"
    tail = repository.list_client_usage(after=page["next_cursor"])
    assert tail["usage"] == [] and tail["next_cursor"] == ""
    assert tail["committed_watermark"] == f"{end}|b"
    assert tail["earliest_available_watermark"] == start


def test_postgres_usage_attributes_monitored_systems(database):
    repository = SeatBillingRepository(database)
    repository.record_monitor_contribution(interval())
    repository.record_monitor_contribution(interval(system_id="30004759", system_name="S-KSWL"))
    evidence = interval()
    evidence.pop("system_id")
    evidence["system_ids"] = [30000142, 30004759]
    result = repository.record_client_usage(evidence)
    assert {row["system_id"] for row in result["usages"]} == {"30000142", "30004759"}
    assert sum(row["duration_seconds"] for row in result["usages"]) == 20
    assert repository.record_client_usage(evidence)["created"] is False


def test_unexpected_index_aborts_migration_without_changing_data(database):
    repository = SeatBillingRepository(database)
    saved = repository.record_client_usage(interval())["usage"]
    with database() as connection:
        connection.execute("DROP INDEX IF EXISTS idx_seat_client_usage_identity")
        connection.execute("CREATE INDEX idx_seat_client_usage_identity ON seat_client_usage(account_id)")
        connection.execute("ALTER TABLE seat_client_usage ADD CONSTRAINT legacy_identity UNIQUE (client_id, started_at, ended_at)")
        before = connection.execute("SELECT indexrelid FROM pg_index WHERE indrelid='seat_client_usage'::regclass ORDER BY indexrelid").fetchall()
    with pytest.raises(RuntimeError, match="Unexpected billing index"):
        with database() as connection:
            migrate_seat_billing_schema(connection)
    with database() as connection:
        after = connection.execute("SELECT indexrelid FROM pg_index WHERE indrelid='seat_client_usage'::regclass ORDER BY indexrelid").fetchall()
    assert after == before
    assert repository.list_client_usage()["usage"] == [saved]


def test_duplicate_evidence_aborts_upgrade_without_deleting_rows(database):
    repository = SeatBillingRepository(database)
    repository.record_client_usage(interval())
    with database() as connection:
        constraints = connection.execute("SELECT conname FROM pg_constraint WHERE conrelid='seat_client_usage'::regclass AND contype='u'").fetchall()
        for row in constraints:
            connection.execute('ALTER TABLE seat_client_usage DROP CONSTRAINT "' + row["conname"] + '"')
        connection.execute("DROP INDEX IF EXISTS idx_seat_client_usage_identity")
        connection.execute("""
            INSERT INTO seat_client_usage
            SELECT 'duplicate-id', account_id, key_id, client_id, system_id,
                   started_at, ended_at, duration_seconds, created_at
            FROM seat_client_usage
        """)
    before = repository.list_client_usage()["usage"]
    with pytest.raises(psycopg.errors.UniqueViolation):
        with database() as connection:
            migrate_seat_billing_schema(connection)
    assert repository.list_client_usage()["usage"] == before


def test_selected_scope_survives_postgres_heartbeat_reload_without_other_system_charges(database, tmp_path):
    from tests.test_alert_billing_scope import heartbeat, selection

    with database() as connection:
        connection.execute("""
            CREATE TABLE client_heartbeats (
                client_id TEXT PRIMARY KEY, client_type TEXT, label TEXT, status TEXT,
                seen_at TEXT, heartbeat_interval_seconds DOUBLE PRECISION,
                details_json TEXT, user_id TEXT, api_key_id TEXT, remote_ip TEXT
            )
        """)
    store = PostgreSQLIntelStore.__new__(PostgreSQLIntelStore)
    store._load_reports = lambda: []
    IntelStore.__init__(store, tmp_path / "unused.json", systems={
        "R-YWID": StarSystem("R-YWID", 0, 0, system_id=30003631),
        "S-KSWL": StarSystem("S-KSWL", 1, 1, system_id=30003629),
    }, links=[])
    store._connect = database
    repository = SeatBillingRepository(database)
    try:
        for sid, name in ((30003631, "R-YWID"), (30003629, "S-KSWL")):
            repository.record_monitor_contribution(interval(
                system_id=sid, system_name=name,
                started_at="2026-10-25T00:00:00+00:00",
                ended_at="2026-10-25T00:01:00+00:00", duration_seconds=60,
            ))
        heartbeat(store, 0)  # old client cannot infer scope from contributions
        heartbeat(store, 10)
        assert repository.list_client_usage()["usage"] == []
        heartbeat(store, 20, selection("R-YWID"))
        store._heartbeats = store._read_heartbeats()
        heartbeat(store, 30, selection("R-YWID"))
        heartbeat(store, 30, selection("R-YWID"))
        heartbeat(store, 40, selection("S-KSWL", revision="selection-b"))
        store._heartbeats = store._read_heartbeats()
        heartbeat(store, 50, selection("S-KSWL", revision="selection-b"))
        rows = repository.list_client_usage()["usage"]
        assert [(row["system_id"], row["duration_seconds"]) for row in rows] == [
            ("30003631", 10), ("30003629", 10),
        ]
        assert [row["started_at"] for row in rows] == [
            "2026-10-25T00:00:20+00:00", "2026-10-25T00:00:40+00:00",
        ]
    finally:
        IntelStore.close(store)
