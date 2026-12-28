"""Project hostile systems, derive transitions and record them atomically."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from app.core.active_intel import ActiveIntelItem
from app.core.models import utc_now_iso
from app.esi.organization_relations import PENDING_SOURCE
from app.server.source_authority import authoritative_items, source_identity
from app.server.system_state import APPEND_EVENT


INTEL_EVENT_ADVISORY_LOCK_ID = 1163285843


class HostileStateMixin:
    """Shared projection for live updates, durable snapshots and recovery.

    Writes always use the caller's transaction. The store supplies row decoding,
    timestamp comparisons and the live active set when no snapshot is supplied.
    """

    def _hostile_system_state(
        self,
        items: Any | None = None,
    ) -> dict[str, dict[str, Any]]:
        source_items, primaries = authoritative_items(
            self._active_intel.values() if items is None else items
        )
        systems: dict[str, dict[str, Any]] = {}
        detector_counts: dict[str, dict[str, tuple[str, int]]] = {}
        for item in source_items:
            if not item.active:
                continue
            system_name = str(item.system_name or "").strip()
            if not system_name:
                continue
            metadata = item.metadata if isinstance(item.metadata, dict) else {}
            source = str(item.source or "").strip().casefold()
            detector_count: int | None = None
            has_identity_metadata = any(
                key in metadata
                for key in ("identity_status", "contact_standing", "standing")
            )
            is_hostile = (
                self._active_item_is_hostile(item.to_dict())
                if has_identity_metadata
                else False
            )
            if (
                source == "eve-sentry-detector"
                and "hostile_icon_count" in metadata
                and (
                    item.target_type.casefold() == "system"
                    or bool(metadata.get("presence_only"))
                    or not has_identity_metadata
                    or is_hostile
                )
            ):
                try:
                    detector_count = max(
                        0,
                        int(metadata.get("hostile_icon_count") or 0),
                    )
                except (TypeError, ValueError):
                    detector_count = 0
            system_key = system_name.casefold()
            state = systems.get(system_key)
            first_seen_at = str(item.first_seen_at or item.last_seen_at or "").strip()
            last_seen_at = str(item.last_seen_at or item.first_seen_at or "").strip()
            if state is None:
                systems[system_key] = {
                    "system_key": system_key,
                    "system_name": system_name,
                    "system_id": item.system_id,
                    "first_seen_at": first_seen_at,
                    "last_seen_at": last_seen_at,
                    "hostile_count": 0,
                    "personnel": {},
                    "personnel_complete": True,
                }
                state = systems[system_key]
            else:
                state["first_seen_at"] = self._earlier_iso(
                    str(state.get("first_seen_at") or ""),
                    first_seen_at,
                )
                state["last_seen_at"] = self._later_iso(
                    str(state.get("last_seen_at") or ""),
                    last_seen_at,
                )
                if state.get("system_id") is None and item.system_id is not None:
                    state["system_id"] = item.system_id

            profiles = metadata.get("character_profiles")
            if (
                source == "eve-sentry-detector"
                and item.target_type.casefold() == "character"
                and metadata.get("identity_status") == "resolved"
                and self._optional_positive_int(item.character_id) is not None
                and not is_hostile
                and (
                    metadata.get("standing_source") == PENDING_SOURCE
                    or any(
                        isinstance(profile, dict) and (
                            profile.get("standing_source") == PENDING_SOURCE
                            or profile.get("affiliation_trusted") is False
                        )
                        for profile in (profiles if isinstance(profiles, list) else [])
                    )
                )
            ):
                state["personnel_complete"] = False

            personnel = self._hostile_personnel_entry(item, metadata, is_hostile)
            if personnel is not None:
                identity_key = f"character:{personnel['character_id']}"
                existing = state["personnel"].get(identity_key)
                if existing is None or (
                    not existing.get("first_seen_at")
                    and personnel.get("first_seen_at")
                ):
                    state["personnel"][identity_key] = personnel

            if detector_count is not None:
                client_id = str(
                    metadata.get("client_id") or item.source_instance or "unknown"
                ).strip() or "unknown"
                snapshot_seen_at = str(
                    metadata.get("hostile_icon_seen_at") or last_seen_at
                ).strip()
                client_counts = detector_counts.setdefault(system_key, {})
                source_key = source_identity(item)
                previous = client_counts.get(source_key)
                if previous is None or snapshot_seen_at >= previous[0]:
                    client_counts[source_key] = (snapshot_seen_at, detector_count)
                continue

            if source == "eve-sentry-detector":
                # Detector OCR enriches personnel only. Visual Presence is the
                # sole authority for whether a system is hostile and how many
                # hostile icons are currently visible.
                continue

            if has_identity_metadata and not is_hostile:
                continue

            fallback_count = metadata.get("hostile_count")
            if isinstance(fallback_count, int) and fallback_count > 0:
                state["hostile_count"] += fallback_count
            else:
                state["hostile_count"] += 1

        for system_key, client_counts in detector_counts.items():
            if client_counts:
                primary = primaries.get(system_key)
                if primary is not None:
                    primary_snapshot = client_counts.get(source_identity(primary))
                    if primary_snapshot is None:
                        continue
                    systems[system_key]["hostile_count"] += primary_snapshot[1]
                    continue
                # Legacy rows without a resident Presence do not have enough
                # evidence to elect a primary. Preserve their historical
                # max-count behavior until a real Presence frame arrives.
                systems[system_key]["hostile_count"] += max(
                    count for _, count in client_counts.values()
                )
        return {
            system_key: {
                **state,
                "personnel": list(state.get("personnel", {}).values()),
                "primary_client_id": (
                    str(primaries[system_key].metadata.get("client_id") or "")
                    if system_key in primaries else ""
                ),
                "primary_account_id": (
                    str(primaries[system_key].metadata.get("_server_seat_account_id") or "")
                    if system_key in primaries else ""
                ),
                "primary_key_id": (
                    str(primaries[system_key].metadata.get("_server_seat_key_id") or "")
                    if system_key in primaries else ""
                ),
                "primary_character_id": (
                    primaries[system_key].metadata.get("character_id")
                    if system_key in primaries else None
                ),
                "primary_generation": (
                    int(primaries[system_key].metadata.get("source_join_order") or 0)
                    if system_key in primaries else 0
                ),
            }
            for system_key, state in systems.items()
            if int(state.get("hostile_count") or 0) > 0
        }

    def _hostile_personnel_entry(
        self,
        item: ActiveIntelItem,
        metadata: dict[str, Any],
        is_hostile: bool,
    ) -> dict[str, Any] | None:
        if not is_hostile or item.target_type.casefold() != "character":
            return None
        if str(metadata.get("identity_status") or "").strip().casefold() != "resolved":
            return None
        character_id = self._optional_positive_int(item.character_id)
        name = str(item.name or "").strip()
        if character_id is None or not name:
            return None
        return {
            "name": name,
            "character_id": character_id,
            "identity_status": "resolved",
            "first_seen_at": str(item.first_seen_at or item.last_seen_at or ""),
        }

    def _database_hostile_system_state(
        self,
        connection: Any,
        system_key: str,
    ) -> dict[str, dict[str, Any]]:
        if not system_key:
            return {}
        rows = connection.execute(
            """
            SELECT active_id, source, source_instance, system, system_id,
                   target_type, name, character_id, raw_text, metadata_json,
                   first_seen_at, last_seen_at, expires_at, left_at,
                   cleared_at, active, seen_count, confidence,
                   source_observation_ids_json
            FROM active_intel
            WHERE (active = 1 OR (
                source = 'eve-sentry-detector'
                AND metadata_json::jsonb->>'presence_only' = 'true'
                AND COALESCE(metadata_json::jsonb->>'left_reason', '') = ''
            )) AND LOWER(system) = ?
            """,
            (system_key,),
        ).fetchall()
        items = [
            item
            for row in rows
            if (item := self._active_item_from_row(row)) is not None
        ]
        return self._hostile_system_state(items)

    def _hostile_wave_changes(
        self,
        before: dict[str, dict[str, Any]],
        observed_at: str,
        *,
        after: dict[str, dict[str, Any]] | None = None,
        recover: bool = False,
    ) -> list[dict[str, Any]]:
        after_state = self._hostile_system_state() if after is None else after
        clean_observed_at = str(observed_at or utc_now_iso()).strip() or utc_now_iso()
        changes: list[dict[str, Any]] = []
        for system_key in sorted(set(before) | set(after_state)):
            previous = before.get(system_key)
            current = after_state.get(system_key)
            if current is not None:
                started_at = str(current.get("first_seen_at") or clean_observed_at)
                if previous is None and not recover:
                    started_at = clean_observed_at
                changes.append(
                    {
                        "action": "touch",
                        **current,
                        "started_at": started_at,
                        "last_seen_at": str(
                            current.get("last_seen_at") or clean_observed_at
                        ),
                    }
                )
                continue
            if previous is not None:
                changes.append(
                    {
                        "action": "clear",
                        **previous,
                        "started_at": str(
                            previous.get("first_seen_at") or clean_observed_at
                        ),
                        "last_seen_at": str(
                            previous.get("last_seen_at") or clean_observed_at
                        ),
                        "cleared_at": clean_observed_at,
                    }
                )
        return changes

    def _hostile_state_events(
        self,
        before: dict[str, dict[str, Any]],
        after: dict[str, dict[str, Any]],
        occurred_at: str,
        *,
        clear_reasons: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """Return durable state transitions for realtime consumers.

        Presence and OCR updates share this reducer so a clear event is emitted
        exactly when the authoritative hostile state changes from non-empty to
        empty. Heartbeats that only refresh timestamps do not create events.
        """
        observed_at = str(occurred_at or utc_now_iso()).strip() or utc_now_iso()
        events: list[dict[str, Any]] = []
        for system_key in sorted(set(before) | set(after)):
            previous = before.get(system_key)
            current = after.get(system_key)
            if previous is None and current is not None:
                event_type = "alert.entered"
                state = current
            elif previous is not None and current is None:
                if (clear_reasons or {}).get(system_key) == "node_offline":
                    event_type = "alert.updated"
                    state = {**previous, "freshness": "unknown"}
                else:
                    event_type = "alert.cleared"
                    state = {**previous, "hostile_count": 0, "personnel": []}
            elif previous is not None and current is not None:
                previous_fingerprint = (
                    int(previous.get("hostile_count") or 0),
                    previous.get("personnel_complete", True),
                    json.dumps(previous.get("personnel") or [], sort_keys=True, ensure_ascii=False),
                    previous.get("primary_client_id"),
                    previous.get("primary_account_id"),
                    previous.get("primary_key_id"),
                    previous.get("primary_character_id"),
                    previous.get("primary_generation"),
                    previous.get("freshness", "fresh"),
                )
                current_fingerprint = (
                    int(current.get("hostile_count") or 0),
                    current.get("personnel_complete", True),
                    json.dumps(current.get("personnel") or [], sort_keys=True, ensure_ascii=False),
                    current.get("primary_client_id"),
                    current.get("primary_account_id"),
                    current.get("primary_key_id"),
                    current.get("primary_character_id"),
                    current.get("primary_generation"),
                    current.get("freshness", "fresh"),
                )
                if previous_fingerprint == current_fingerprint:
                    continue
                event_type = "alert.updated"
                state = current
            else:
                continue

            # A second-resolution timestamp and identical state can describe
            # separate pulses. Assign identity once, before any insert retry.
            event_key = f"{event_type}:{system_key}:{observed_at}:{uuid4().hex}"
            payload = {
                "system_name": state.get("system_name") or system_key,
                "system_id": state.get("system_id"),
                "hostile_count": max(0, int(state.get("hostile_count") or 0)),
                "active": event_type != "alert.cleared",
                "hostile_personnel": list(state.get("personnel") or []),
                "personnel_complete": state.get("personnel_complete", True),
                "primary_client_id": str(state.get("primary_client_id") or ""),
                "primary_account_id": str(state.get("primary_account_id") or ""),
                "primary_key_id": str(state.get("primary_key_id") or ""),
                "primary_character_id": state.get("primary_character_id"),
                "primary_generation": int(state.get("primary_generation") or 0),
                "freshness": str(state.get("freshness") or "fresh"),
            }
            if event_type == "alert.cleared":
                clear_reason = str((clear_reasons or {}).get(system_key) or "").strip()
                if clear_reason:
                    payload["clear_reason"] = clear_reason
            events.append(
                {
                    "event_key": event_key,
                    "event_type": event_type,
                    "entity_key": system_key,
                    "occurred_at": observed_at,
                    "payload": payload,
                }
            )
        return events

    def _persist_hostile_wave_changes(
        self,
        connection: Any,
        changes: list[dict[str, Any]],
    ) -> None:
        for change in changes:
            if change["action"] == "touch":
                connection.execute(
                    """
                    INSERT INTO hostile_waves (
                        wave_id, system_key, system_name, system_id,
                        started_at, last_seen_at, cleared_at, active,
                        peak_hostile_count, personnel_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, '', 1, ?, ?)
                    ON CONFLICT (system_key) WHERE active = 1 DO UPDATE SET
                        system_name = excluded.system_name,
                        system_id = COALESCE(excluded.system_id, hostile_waves.system_id),
                        peak_hostile_count = GREATEST(
                            hostile_waves.peak_hostile_count,
                            excluded.peak_hostile_count
                        ),
                        personnel_json = (
                            COALESCE(NULLIF(hostile_waves.personnel_json, ''), '{}')::jsonb
                            || COALESCE(NULLIF(excluded.personnel_json, ''), '{}')::jsonb
                        )::text,
                        last_seen_at = CASE
                            WHEN hostile_waves.last_seen_at::timestamptz
                               >= excluded.last_seen_at::timestamptz
                            THEN hostile_waves.last_seen_at
                            ELSE excluded.last_seen_at
                        END
                    """,
                    (
                        uuid4().hex,
                        change["system_key"],
                        change["system_name"],
                        change.get("system_id"),
                        change["started_at"],
                        change["last_seen_at"],
                        max(0, int(change.get("hostile_count") or 0)),
                        self._hostile_personnel_json(change.get("personnel")),
                    ),
                )
                continue

            result = connection.execute(
                """
                UPDATE hostile_waves
                SET last_seen_at = CASE
                        WHEN last_seen_at::timestamptz >= ?::timestamptz
                        THEN last_seen_at
                        ELSE ?
                    END,
                    peak_hostile_count = GREATEST(peak_hostile_count, ?),
                    personnel_json = (
                        COALESCE(NULLIF(personnel_json, ''), '{}')::jsonb
                        || ?::jsonb
                    )::text,
                    cleared_at = ?,
                    active = 0
                WHERE system_key = ? AND active = 1
                """,
                (
                    change["last_seen_at"],
                    change["last_seen_at"],
                    max(0, int(change.get("hostile_count") or 0)),
                    self._hostile_personnel_json(change.get("personnel")),
                    change["cleared_at"],
                    change["system_key"],
                ),
            )

            if max(0, int(result.rowcount)) > 0:
                continue
            connection.execute(
                """
                INSERT INTO hostile_waves (
                    wave_id, system_key, system_name, system_id,
                    started_at, last_seen_at, cleared_at, active,
                    peak_hostile_count, personnel_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    uuid4().hex,
                    change["system_key"],
                    change["system_name"],
                    change.get("system_id"),
                    change["started_at"],
                    change["last_seen_at"],
                    change["cleared_at"],
                    max(0, int(change.get("hostile_count") or 0)),
                    self._hostile_personnel_json(change.get("personnel")),
                ),
            )

    def _hostile_personnel_json(self, personnel: Any) -> str:
        entries = personnel if isinstance(personnel, list) else []
        keyed = {
            f"character:{item['character_id']}": item
            for item in entries
            if isinstance(item, dict) and self._optional_positive_int(item.get("character_id")) is not None
        }
        return json.dumps(keyed, ensure_ascii=False)

    def _persist_intel_events(
        self,
        connection: Any,
        events: list[dict[str, Any]],
    ) -> None:
        """Append state events idempotently inside the caller's transaction."""
        if not events:
            return
        execute = getattr(connection, "execute", None)
        executemany = getattr(connection, "executemany", None)
        if not callable(execute) or not callable(executemany):
            return
        # BIGSERIAL values are allocated before commit. Serialize every state
        # event transaction at the database level so MAX(seq) is a committed
        # prefix and a reconnect cursor cannot jump over a late lower sequence.
        execute(
            "SELECT pg_advisory_xact_lock(?)",
            (INTEL_EVENT_ADVISORY_LOCK_ID,),
        )
        executemany(
            APPEND_EVENT,
            [
                (
                    event["event_key"],
                    event["event_type"],
                    event["entity_key"],
                    event["occurred_at"],
                    json.dumps(event["payload"], ensure_ascii=False, separators=(",", ":")),
                )
                for event in events
            ],
        )
