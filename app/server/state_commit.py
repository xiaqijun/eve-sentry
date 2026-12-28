"""Ordered commits for in-memory mutations backed by PostgreSQL."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from app.server.state_repair import mark_failed_write

if TYPE_CHECKING:
    from app.server.postgres_store import PostgreSQLIntelStore


# A retry must keep the stored cursor and any alert already generated for it.
UPSERT_REPORT = """
INSERT INTO intel_reports (
    report_id, stream_position, system, names_json, source,
    source_instance, system_id, character_ids_json, confidence,
    note, raw_text, metadata_json, seen_at, received_at,
    acknowledged_at, acknowledged_by, acknowledgement_note
)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(report_id) DO UPDATE SET
    system = excluded.system,
    names_json = excluded.names_json,
    source = excluded.source,
    source_instance = excluded.source_instance,
    system_id = excluded.system_id,
    character_ids_json = excluded.character_ids_json,
    confidence = excluded.confidence,
    note = excluded.note,
    raw_text = excluded.raw_text,
    metadata_json = (
        COALESCE(NULLIF(excluded.metadata_json, ''), '{}')::jsonb
        || jsonb_build_object(
            '_stream_position',
            intel_reports.stream_position
        )
        || jsonb_strip_nulls(jsonb_build_object(
            'generated_alert',
            COALESCE(
                NULLIF(intel_reports.metadata_json, ''),
                '{}'
            )::jsonb -> 'generated_alert'
        ))
    )::text,
    seen_at = excluded.seen_at,
    received_at = excluded.received_at,
    acknowledged_at = excluded.acknowledged_at,
    acknowledged_by = excluded.acknowledged_by,
    acknowledgement_note = excluded.acknowledgement_note
"""


@contextmanager
def ordered_state_write(store: PostgreSQLIntelStore, ticket: int) -> Iterator[Any]:
    """Wait outside the store lock for a ticket reserved under that lock."""
    store._wait_for_db_write(ticket)
    try:
        with store._connect() as connection:
            yield connection
    except Exception:
        # Include failures during connection acquisition and transaction exit.
        # Memory has already moved forward, so recovery must retry its snapshot.
        mark_failed_write(store)
        raise
    finally:
        store._finish_db_write(ticket)


def persist_state_changes(
    store: PostgreSQLIntelStore,
    connection: Any,
    rows: list[tuple[Any, ...]],
    waves: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> None:
    """Write active rows and wave history before publishing their event prefix."""
    store._upsert_active_intel_rows(connection, rows)
    store._persist_hostile_wave_changes(connection, waves)
    store._persist_intel_events(connection, events)
