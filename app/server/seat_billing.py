"""SeAT-compatible online-time evidence persistence.

This module stores the Sentry-side facts needed by GloryNavy_Seat. Charging and
monitor rewards are based on effective online time intervals; Seat owns pricing
and coin settlement. Event, delivery, ACK and historical grant compatibility
are intentionally removed from the current contract.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import nullcontext
from datetime import datetime, timezone
from http import HTTPStatus
from typing import Any

# v1 remains the event/delivery wire version. v2 is used only for the new
# time-grant request, which deliberately removes pricing from the Sentry
# contract: Seat owns policy, coin reservation, settlement and refunds;
# Sentry only authorizes/report seconds and delivery evidence.
SEAT_BILLING_PROTOCOL_VERSION = 1


class SeatBillingError(ValueError):
    """Stable API error for the Sentry/Seat consumption contract."""

    def __init__(self, message: str, code: str, status: HTTPStatus = HTTPStatus.BAD_REQUEST) -> None:
        super().__init__(message)
        self.code = str(code)
        self.status = status


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _sqlite_unique_index_columns(connection: sqlite3.Connection, table: str) -> list[list[str]]:
    """Return columns for every unique SQLite index on a table."""
    result: list[list[str]] = []
    for index in connection.execute(f"PRAGMA index_list({table!r})").fetchall():
        if not int(index[2]):
            continue
        result.append(
            [
                row[2]
                for row in connection.execute(f"PRAGMA index_info({index[1]!r})").fetchall()
            ]
        )
    return result


def _migrate_postgres_interval_identity(
    connection: Any,
    table: str,
    index_name: str,
    columns: tuple[str, ...],
    legacy_columns: set[tuple[str, ...]],
) -> None:
    """Replace known legacy identities using catalog columns, in one transaction."""
    indexes = connection.execute(
        """
        SELECT index_class.relname AS index_name, namespace.nspname AS schema_name,
               constraint_row.conname AS constraint_name,
               index_row.indisunique AS is_unique, index_row.indisvalid AS is_valid,
               index_row.indpred IS NULL AND index_row.indexprs IS NULL AS is_full,
               ARRAY(
                   SELECT attribute.attname::text
                   FROM unnest(index_row.indkey) WITH ORDINALITY AS key(attnum, position)
                   LEFT JOIN pg_attribute AS attribute
                     ON attribute.attrelid = index_row.indrelid
                    AND attribute.attnum = key.attnum
                   WHERE key.position <= index_row.indnkeyatts
                   ORDER BY key.position
               ) AS columns
        FROM pg_index AS index_row
        JOIN pg_class AS index_class ON index_class.oid = index_row.indexrelid
        JOIN pg_namespace AS namespace ON namespace.oid = index_class.relnamespace
        LEFT JOIN pg_constraint AS constraint_row
          ON constraint_row.conindid = index_row.indexrelid
         AND constraint_row.conrelid = index_row.indrelid
         AND constraint_row.contype = 'u'
        WHERE index_row.indrelid = CAST(? AS regclass)
          AND NOT index_row.indisprimary
        """,
        (table,),
    ).fetchall()
    expected_exists = False
    for index in indexes:
        actual_columns = tuple(index["columns"])
        legacy = index["is_unique"] and index["is_full"] and actual_columns in legacy_columns
        expected = (
            index["is_unique"] and index["is_full"] and index["is_valid"]
            and actual_columns == columns
        )
        if index["index_name"] == index_name and not (legacy or expected):
            raise RuntimeError(f"Unexpected billing index definition: {index_name}")
        if legacy:
            # Catalog names can be truncated or administrator-assigned. Quote
            # them and remove only the known obsolete column combinations.
            name = str(index["constraint_name"] or index["index_name"]).replace('"', '""')
            if index["constraint_name"]:
                connection.execute(f'ALTER TABLE {table} DROP CONSTRAINT "{name}"')
            else:
                schema = str(index["schema_name"]).replace('"', '""')
                connection.execute(f'DROP INDEX "{schema}"."{name}"')
        elif expected:
            expected_exists = True
    if not expected_exists:
        connection.execute(f"CREATE UNIQUE INDEX {index_name} ON {table} ({', '.join(columns)})")


def migrate_seat_billing_schema(connection: Any) -> None:
    """Create the Seat-side online-time evidence and monitor export tables."""
    statements = (
        # The former event/grant/delivery billing model is intentionally
        # removed. Existing local databases are reset to the time-only schema.
        "DROP TABLE IF EXISTS seat_alert_deliveries",
        "DROP TABLE IF EXISTS seat_alert_consumptions",
        "DROP TABLE IF EXISTS seat_alert_events",
        "DROP TABLE IF EXISTS seat_alert_grants",
        """
        CREATE TABLE IF NOT EXISTS seat_monitor_contributions (
            contribution_id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL DEFAULT '',
            key_id TEXT NOT NULL DEFAULT '',
            client_id TEXT NOT NULL,
            system_id BIGINT,
            system_name TEXT NOT NULL,
            primary_generation INTEGER NOT NULL CHECK (primary_generation > 0),
            started_at TEXT NOT NULL,
            ended_at TEXT NOT NULL,
            duration_seconds INTEGER NOT NULL CHECK (duration_seconds > 0),
            rule_version TEXT NOT NULL DEFAULT 'primary-presence.v1',
            eligibility TEXT NOT NULL DEFAULT 'eligible',
            evidence_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            UNIQUE (account_id, key_id, client_id, system_name,
                    primary_generation, started_at, ended_at)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_seat_monitor_contributions_created ON seat_monitor_contributions(created_at, contribution_id)",
        "CREATE INDEX IF NOT EXISTS idx_seat_monitor_contributions_system ON seat_monitor_contributions(system_name, started_at, ended_at)",
        """
        CREATE TABLE IF NOT EXISTS seat_client_usage (
            usage_id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            key_id TEXT NOT NULL,
            client_id TEXT NOT NULL,
            system_id TEXT NOT NULL DEFAULT '',
            started_at TEXT NOT NULL,
            ended_at TEXT NOT NULL,
            duration_seconds INTEGER NOT NULL CHECK (duration_seconds > 0),
            created_at TEXT NOT NULL,
            UNIQUE (account_id, key_id, client_id, system_id, started_at, ended_at)
        )
        """,
        # Older production installs created this table before system
        # attribution was added. Keep startup migration additive so existing
        # usage rows remain readable while new heartbeats can be persisted.
        (
            "ALTER TABLE seat_client_usage ADD COLUMN system_id TEXT NOT NULL DEFAULT ''"
            if isinstance(connection, sqlite3.Connection)
            else "ALTER TABLE seat_client_usage ADD COLUMN IF NOT EXISTS system_id TEXT NOT NULL DEFAULT ''"
        ),
        "CREATE INDEX IF NOT EXISTS idx_seat_client_usage_created ON seat_client_usage(created_at, usage_id)",
        """
        CREATE TABLE IF NOT EXISTS seat_integration_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            alert_consumption_enabled BOOLEAN NOT NULL DEFAULT FALSE,
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL DEFAULT ''
        )
        """,
    )
    for statement in statements:
        try:
            connection.execute(statement)
        except sqlite3.OperationalError as exc:
            # SQLite has no ADD COLUMN IF NOT EXISTS; an already-upgraded
            # local database is the one expected idempotent exception.
            if isinstance(connection, sqlite3.Connection) and "duplicate column" in str(exc).lower():
                continue
            raise

    # The original time-only table keyed a row by client and interval.  A
    # warning client can cover more than one monitored system during the same
    # heartbeat interval, so the system attribution is part of the identity.
    # PostgreSQL can replace the old generated UNIQUE constraint in place;
    # SQLite installs created before this change are rebuilt below because it
    # cannot drop an auto-index backing a table constraint.
    if isinstance(connection, sqlite3.Connection):
        legacy_index = any(
            columns
            in {
                ("client_id", "started_at", "ended_at"),
                ("client_id", "system_id", "started_at", "ended_at"),
            }
            for columns in (
                tuple(index_columns)
                for index_columns in _sqlite_unique_index_columns(
                    connection, "seat_client_usage"
                )
            )
        )
        if legacy_index:
            connection.execute("ALTER TABLE seat_client_usage RENAME TO seat_client_usage_legacy")
            connection.execute(
                """
                CREATE TABLE seat_client_usage (
                    usage_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    key_id TEXT NOT NULL,
                    client_id TEXT NOT NULL,
                    system_id TEXT NOT NULL DEFAULT '',
                    started_at TEXT NOT NULL,
                    ended_at TEXT NOT NULL,
                    duration_seconds INTEGER NOT NULL CHECK (duration_seconds > 0),
                    created_at TEXT NOT NULL,
                    UNIQUE (account_id, key_id, client_id, system_id, started_at, ended_at)
                )
                """
            )
            connection.execute(
                """
                INSERT INTO seat_client_usage
                    (usage_id, account_id, key_id, client_id, system_id,
                     started_at, ended_at, duration_seconds, created_at)
                SELECT usage_id, account_id, key_id, client_id,
                       coalesce(system_id, ''), started_at, ended_at,
                       duration_seconds, created_at
                FROM seat_client_usage_legacy
                """
            )
            connection.execute("DROP TABLE seat_client_usage_legacy")

        monitor_legacy = any(
            columns
            == (
                "client_id",
                "system_name",
                "primary_generation",
                "started_at",
                "ended_at",
            )
            for columns in (
                tuple(index_columns)
                for index_columns in _sqlite_unique_index_columns(
                    connection, "seat_monitor_contributions"
                )
            )
        )
        if monitor_legacy:
            connection.execute(
                "ALTER TABLE seat_monitor_contributions RENAME TO seat_monitor_contributions_legacy"
            )
            connection.execute(
                """
                CREATE TABLE seat_monitor_contributions (
                    contribution_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL DEFAULT '',
                    key_id TEXT NOT NULL DEFAULT '',
                    client_id TEXT NOT NULL,
                    system_id BIGINT,
                    system_name TEXT NOT NULL,
                    primary_generation INTEGER NOT NULL CHECK (primary_generation > 0),
                    started_at TEXT NOT NULL,
                    ended_at TEXT NOT NULL,
                    duration_seconds INTEGER NOT NULL CHECK (duration_seconds > 0),
                    rule_version TEXT NOT NULL DEFAULT 'primary-presence.v1',
                    eligibility TEXT NOT NULL DEFAULT 'eligible',
                    evidence_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    UNIQUE (account_id, key_id, client_id, system_name,
                            primary_generation, started_at, ended_at)
                )
                """
            )
            connection.execute(
                """
                INSERT INTO seat_monitor_contributions
                    (contribution_id, account_id, key_id, client_id, system_id,
                     system_name, primary_generation, started_at, ended_at,
                     duration_seconds, rule_version, eligibility, evidence_json,
                     created_at)
                SELECT contribution_id, account_id, key_id, client_id, system_id,
                       system_name, primary_generation, started_at, ended_at,
                       duration_seconds, rule_version, eligibility, evidence_json,
                       created_at
                FROM seat_monitor_contributions_legacy
                """
            )
            connection.execute("DROP TABLE seat_monitor_contributions_legacy")
    else:
        _migrate_postgres_interval_identity(
            connection, "seat_client_usage", "idx_seat_client_usage_identity",
            ("account_id", "key_id", "client_id", "system_id", "started_at", "ended_at"),
            {
                ("client_id", "started_at", "ended_at"),
                ("client_id", "system_id", "started_at", "ended_at"),
            },
        )
        _migrate_postgres_interval_identity(
            connection, "seat_monitor_contributions", "idx_seat_monitor_contributions_identity",
            ("account_id", "key_id", "client_id", "system_name", "primary_generation", "started_at", "ended_at"),
            {("client_id", "system_name", "primary_generation", "started_at", "ended_at")},
        )

class SeatBillingRepository:
    """SQL operations for online-time billing and primary-monitor evidence."""

    def __init__(self, connect: Callable[[], Any]) -> None:
        self._connect = connect

    def alert_consumption_enabled(self, default: bool = False) -> bool:
        """Read the durable warning gate, seeding it from the deployment default once."""
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO seat_integration_settings
                    (id, alert_consumption_enabled, updated_at, updated_by)
                VALUES (1, ?, ?, 'environment')
                ON CONFLICT (id) DO NOTHING
                """,
                (bool(default), utc_now_iso()),
            )
            row = connection.execute(
                "SELECT alert_consumption_enabled FROM seat_integration_settings WHERE id = 1"
            ).fetchone()
        return bool(row["alert_consumption_enabled"]) if row is not None else bool(default)

    def set_alert_consumption_enabled(self, enabled: bool, *, updated_by: str = "seat") -> dict[str, Any]:
        """Persist the warning gate changed by the trusted Seat integration."""
        now = utc_now_iso()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO seat_integration_settings
                    (id, alert_consumption_enabled, updated_at, updated_by)
                VALUES (1, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    alert_consumption_enabled = EXCLUDED.alert_consumption_enabled,
                    updated_at = EXCLUDED.updated_at,
                    updated_by = EXCLUDED.updated_by
                """,
                (bool(enabled), now, str(updated_by or "seat")),
            )
            row = connection.execute(
                "SELECT alert_consumption_enabled, updated_at, updated_by FROM seat_integration_settings WHERE id = 1"
            ).fetchone()
        return {
            "enabled": bool(row["alert_consumption_enabled"]) if row is not None else bool(enabled),
            "updated_at": str(row["updated_at"]) if row is not None else now,
            "updated_by": str(row["updated_by"] or "") if row is not None else str(updated_by or "seat"),
        }

    def record_monitor_contribution(
        self,
        record: dict[str, Any],
        *,
        connection: Any | None = None,
    ) -> dict[str, Any]:
        """Persist one server-confirmed primary-node monitoring interval."""
        client_id = str(record.get("client_id") or "").strip()
        system_name = str(record.get("system_name") or "").strip()
        started_at = str(record.get("started_at") or "").strip()
        ended_at = str(record.get("ended_at") or "").strip()
        try:
            generation = int(record.get("primary_generation") or 0)
            duration_seconds = int(record.get("duration_seconds") or 0)
        except (TypeError, ValueError) as exc:
            raise SeatBillingError(
                "monitor contribution interval is invalid",
                "invalid_monitor_contribution",
            ) from exc
        if (
            not client_id
            or not system_name
            or not started_at
            or not ended_at
            or generation <= 0
            or duration_seconds <= 0
        ):
            raise SeatBillingError(
                "monitor contribution interval is invalid",
                "invalid_monitor_contribution",
            )
        contribution_id = str(record.get("contribution_id") or "").strip()
        if not contribution_id:
            contribution_id = hashlib.sha256(
                "|".join(
                    (
                        str(record.get("account_id") or ""),
                        str(record.get("key_id") or ""),
                        client_id,
                        system_name.casefold(),
                        str(generation),
                        started_at,
                        ended_at,
                    )
                ).encode("utf-8")
            ).hexdigest()
        created_at = str(record.get("created_at") or utc_now_iso())
        evidence = record.get("evidence") if isinstance(record.get("evidence"), dict) else {}
        normalized = {
            "contribution_id": contribution_id,
            "account_id": str(record.get("account_id") or ""),
            "key_id": str(record.get("key_id") or ""),
            "client_id": client_id,
            "system_id": record.get("system_id"),
            "system_name": system_name,
            "primary_generation": generation,
            "started_at": started_at,
            "ended_at": ended_at,
            "duration_seconds": duration_seconds,
            "rule_version": str(record.get("rule_version") or "primary-presence.v1"),
            "eligibility": str(record.get("eligibility") or "eligible"),
            "evidence_json": json.dumps(
                evidence,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
            "created_at": created_at,
        }
        connection_context = nullcontext(connection) if connection is not None else self._connect()
        with connection_context as connection:
            existing = connection.execute(
                "SELECT * FROM seat_monitor_contributions WHERE contribution_id = ?",
                (contribution_id,),
            ).fetchone()
            if existing is not None:
                return {"contribution": self._monitor_contribution(dict(existing)), "created": False}
            connection.execute(
                """
                INSERT INTO seat_monitor_contributions (
                    contribution_id, account_id, key_id, client_id, system_id,
                    system_name, primary_generation, started_at, ended_at,
                    duration_seconds, rule_version, eligibility, evidence_json,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (account_id, key_id, client_id, system_name,
                             primary_generation, started_at, ended_at)
                DO NOTHING
                """,
                tuple(normalized.values()),
            )
            row = connection.execute(
                "SELECT * FROM seat_monitor_contributions WHERE contribution_id = ?",
                (contribution_id,),
            ).fetchone()
            if row is None:
                row = connection.execute(
                    """
                    SELECT * FROM seat_monitor_contributions
                    WHERE account_id = ? AND key_id = ? AND client_id = ?
                      AND system_name = ? AND primary_generation = ?
                      AND started_at = ? AND ended_at = ?
                    """,
                    (
                        normalized["account_id"],
                        normalized["key_id"],
                        client_id,
                        system_name,
                        generation,
                        started_at,
                        ended_at,
                    ),
                ).fetchone()
        return {
            "contribution": self._monitor_contribution(dict(row)) if row is not None else normalized,
            "created": row is not None and str(row["contribution_id"]) == contribution_id,
        }

    def list_monitor_contributions(self, *, after: str = "", limit: int = 100) -> dict[str, Any]:
        """Return primary-only monitoring evidence for Seat reconciliation."""
        page_limit = max(1, min(500, int(limit)))
        created_at, contribution_id = self._parse_monitor_cursor(after)
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM seat_monitor_contributions
                WHERE (? = '' OR (created_at, contribution_id) > (?, ?))
                ORDER BY created_at ASC, contribution_id ASC
                LIMIT ?
                """,
                ("" if not after else after, created_at, contribution_id, page_limit),
            ).fetchall()
            earliest = connection.execute(
                "SELECT MIN(created_at) AS created_at FROM seat_monitor_contributions"
            ).fetchone()
            latest = connection.execute(
                "SELECT created_at, contribution_id FROM seat_monitor_contributions ORDER BY created_at DESC, contribution_id DESC LIMIT 1"
            ).fetchone()
        contributions = [self._monitor_contribution(dict(row)) for row in rows]
        next_cursor = (
            self._monitor_cursor(
                contributions[-1]["created_at"], contributions[-1]["contribution_id"]
            )
            if contributions
            else ""
        )
        watermark = (
            self._monitor_cursor(str(latest["created_at"]), str(latest["contribution_id"]))
            if latest is not None
            else ""
        )
        return {
            "contributions": contributions,
            "next_cursor": next_cursor,
            "committed_watermark": watermark,
            "earliest_available_watermark": str(earliest["created_at"] or "") if earliest is not None else "",
            "has_more": len(contributions) >= page_limit,
            "protocol_version": SEAT_BILLING_PROTOCOL_VERSION,
            "rule_version": "primary-presence.v1",
        }

    def record_client_usage(self, record: dict[str, Any]) -> dict[str, Any]:
        """Persist one authenticated client heartbeat interval for time billing."""
        account_id = str(record.get("account_id") or "").strip()
        key_id = str(record.get("key_id") or "").strip()
        client_id = str(record.get("client_id") or "").strip()
        started_at = str(record.get("started_at") or "").strip()
        ended_at = str(record.get("ended_at") or "").strip()
        try:
            duration_seconds = int(record.get("duration_seconds") or 0)
        except (TypeError, ValueError) as exc:
            raise SeatBillingError("client usage duration is invalid", "invalid_client_usage") from exc
        if not account_id or not key_id or not client_id or not started_at or not ended_at or duration_seconds <= 0:
            raise SeatBillingError("client usage interval is invalid", "invalid_client_usage")
        try:
            started = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
            ended = datetime.fromisoformat(ended_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise SeatBillingError("client usage interval is invalid", "invalid_client_usage") from exc
        if ended <= started or int((ended - started).total_seconds()) != duration_seconds:
            raise SeatBillingError("client usage interval is invalid", "invalid_client_usage")
        usage_id = str(record.get("usage_id") or "").strip()
        if not usage_id:
            usage_id = hashlib.sha256(
                f"{account_id}|{key_id}|{client_id}|{started_at}|{ended_at}".encode()
            ).hexdigest()
        created_at = str(record.get("created_at") or utc_now_iso())
        normalized = {
            "usage_id": usage_id,
            "account_id": account_id,
            "key_id": key_id,
            "client_id": client_id,
            "system_id": str(record.get("system_id") or "").strip(),
            "started_at": started_at,
            "ended_at": ended_at,
            "duration_seconds": duration_seconds,
            "created_at": created_at,
        }
        with self._connect() as connection:
            # Monitoring contributions describe producers, not the alert
            # client's selection. Missing/empty scope must never bill them.
            supplied = record.get("system_ids", [normalized["system_id"]] if normalized["system_id"] else [])
            if not isinstance(supplied, (list, tuple, set)):
                raise SeatBillingError("client usage systems are invalid", "invalid_client_usage")
            if not supplied:
                return {"usage": None, "usages": [], "created": False}
            system_ids = []
            for value in supplied:
                text_id = str(value).strip()
                if type(value) not in (str, int) or len(text_id) > 10 or not text_id.isascii() or not text_id.isdecimal() or int(text_id) <= 0:
                    raise SeatBillingError("client usage systems are invalid", "invalid_client_usage")
                system_ids.append(str(int(text_id)))
            system_ids = sorted(set(system_ids))
            saved: list[dict[str, Any]] = []
            created = False
            for system_id in system_ids:
                row_usage_id = usage_id if len(system_ids) == 1 else f"{usage_id}:{system_id}"
                row_data = dict(normalized)
                row_data["usage_id"] = row_usage_id
                row_data["system_id"] = system_id
                inserted = connection.execute(
                    """
                    INSERT INTO seat_client_usage (
                        usage_id, account_id, key_id, client_id, system_id,
                        started_at, ended_at, duration_seconds, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (account_id, key_id, client_id, system_id,
                                 started_at, ended_at) DO NOTHING
                    """,
                    tuple(row_data.values()),
                )
                created = created or int(getattr(inserted, "rowcount", 0)) == 1
                row = connection.execute("SELECT * FROM seat_client_usage WHERE usage_id = ?", (row_usage_id,)).fetchone()
                if row is None:
                    row = connection.execute(
                        """
                        SELECT * FROM seat_client_usage
                        WHERE account_id = ? AND key_id = ? AND client_id = ?
                          AND system_id = ? AND started_at = ? AND ended_at = ?
                        """,
                        (
                            account_id,
                            key_id,
                            client_id,
                            system_id,
                            started_at,
                            ended_at,
                        ),
                    ).fetchone()
                if row is not None:
                    saved.append(self._client_usage(dict(row)))
            first = saved[0] if saved else normalized
        return {
            "usage": first,
            "usages": saved,
            "created": created,
        }

    def recent_admin_usage(self) -> list[dict[str, Any]]:
        """Return the twenty latest recorded, attributed alert-client intervals."""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT u.usage_id AS id, u.system_id, u.started_at, u.ended_at,
                       u.duration_seconds,
                       COALESCE(NULLIF(TRIM(n.nickname), ''), 'seat:' || u.account_id) AS account_name
                FROM seat_client_usage AS u
                LEFT JOIN seat_account_nicknames AS n ON n.account_id = u.account_id
                WHERE TRIM(u.account_id) <> '' AND TRIM(u.key_id) <> ''
                  AND TRIM(u.client_id) <> '' AND TRIM(u.system_id) <> ''
                  AND u.duration_seconds > 0
                ORDER BY u.created_at DESC, u.usage_id DESC
                LIMIT 20
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def list_client_usage(self, *, after: str = "", limit: int = 100) -> dict[str, Any]:
        """Return authenticated client online intervals in stable cursor order."""
        page_limit = max(1, min(500, int(limit)))
        created_at, usage_id = self._parse_monitor_cursor(after)
        # Keep the cursor comparison indexable even with a generic PostgreSQL plan.
        seek = "WHERE (created_at, usage_id) > (?, ?)" if after else ""
        params = (created_at, usage_id, page_limit) if after else (page_limit,)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                WITH page AS (
                    SELECT * FROM seat_client_usage
                    {seek}
                    ORDER BY created_at, usage_id
                    LIMIT ?
                ), latest AS (
                    SELECT created_at AS last_at, usage_id AS last_id
                    FROM seat_client_usage
                    ORDER BY created_at DESC, usage_id DESC
                    LIMIT 1
                )
                SELECT page.*, latest.last_at, latest.last_id,
                       (SELECT MIN(created_at) FROM seat_client_usage) AS first_at
                FROM latest LEFT JOIN page ON TRUE
                ORDER BY page.created_at, page.usage_id
                """,
                params,
            ).fetchall()
        # The left join retains both watermarks even when the cursor is at the end.
        usage = [self._client_usage(dict(row)) for row in rows if row["usage_id"] is not None]
        next_cursor = self._monitor_cursor(usage[-1]["created_at"], usage[-1]["usage_id"]) if usage else ""
        watermark = self._monitor_cursor(rows[0]["last_at"], rows[0]["last_id"]) if rows else ""
        return {
            "usage": usage,
            "next_cursor": next_cursor,
            "committed_watermark": watermark,
            "earliest_available_watermark": rows[0]["first_at"] if rows else "",
            "has_more": len(usage) >= page_limit,
            "protocol_version": SEAT_BILLING_PROTOCOL_VERSION,
            "rule_version": "client-heartbeat.v1",
        }

    @staticmethod
    def _parse_monitor_cursor(cursor: str) -> tuple[str, str]:
        if not cursor:
            return "", ""
        try:
            created_at, identifier = str(cursor).split("|", 1)
        except ValueError as exc:
            raise SeatBillingError("cursor is invalid", "invalid_cursor") from exc
        if not created_at or not identifier:
            raise SeatBillingError("cursor is invalid", "invalid_cursor")
        return created_at, identifier

    @staticmethod
    def _monitor_cursor(created_at: str, identifier: str) -> str:
        return f"{created_at}|{identifier}"

    @staticmethod
    def _monitor_contribution(row: dict[str, Any]) -> dict[str, Any]:
        try:
            evidence = json.loads(row.get("evidence_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            evidence = {}
        if not isinstance(evidence, dict):
            evidence = {}
        return {
            "contribution_id": str(row["contribution_id"]),
            "account_id": str(row.get("account_id") or ""),
            "key_id": str(row.get("key_id") or ""),
            "client_id": str(row["client_id"]),
            "system_id": row.get("system_id"),
            "system_name": str(row["system_name"]),
            "primary_generation": int(row["primary_generation"]),
            "started_at": str(row["started_at"]),
            "ended_at": str(row["ended_at"]),
            "duration_seconds": int(row["duration_seconds"]),
            "rule_version": str(row.get("rule_version") or "primary-presence.v1"),
            "eligibility": str(row.get("eligibility") or "eligible"),
            "evidence": evidence,
            "created_at": str(row["created_at"]),
            "protocol_version": SEAT_BILLING_PROTOCOL_VERSION,
        }

    @staticmethod
    def _client_usage(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "usage_id": str(row["usage_id"]),
            "account_id": str(row["account_id"]),
            "key_id": str(row["key_id"]),
            "client_id": str(row["client_id"]),
            "system_id": str(row.get("system_id") or ""),
            "started_at": str(row["started_at"]),
            "ended_at": str(row["ended_at"]),
            "duration_seconds": int(row["duration_seconds"]),
            "created_at": str(row["created_at"]),
            "protocol_version": SEAT_BILLING_PROTOCOL_VERSION,
            "rule_version": "client-heartbeat.v1",
        }
