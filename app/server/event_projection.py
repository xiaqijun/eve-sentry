"""Project visible alerts, detector counts and rosters from one active view."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace
from typing import Any

from app.server.intel_store import IntelStore, utc_now_iso
from app.server.monitoring_scope import in_scope
from app.server.source_authority import (
    source_identity_from_metadata,
    superseded_parent_clients,
)


def _authoritative_detector_items(
    active_items: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Keep only the selected detector source for each monitored system."""
    rows = [item for item in (active_items or []) if isinstance(item, dict)]
    candidates: dict[str, list[dict[str, Any]]] = {}
    retired = superseded_parent_clients(
        [
            SimpleNamespace(
                source=item.get("source"),
                metadata=item.get("metadata") if isinstance(item.get("metadata"), dict) else {},
            )
            for item in rows
        ]
    )
    for item in rows:
        if str(item.get("source") or "").strip().casefold() != "eve-sentry-detector":
            continue
        metadata = item.get("metadata")
        if not isinstance(metadata, dict) or not metadata.get("presence_only"):
            continue
        if metadata.get("left_reason") or str(metadata.get("client_id") or "") in retired:
            continue
        if not bool(item.get("active", True)) and metadata.get("hostile_icon_count") != 0:
            continue
        system_key = str(item.get("system_name") or item.get("system") or "").strip().casefold()
        if system_key:
            candidates.setdefault(system_key, []).append(item)

    primaries: dict[str, str] = {}
    for system_key, entries in candidates.items():
        def rank(item: dict[str, Any]) -> tuple[int, str, str]:
            metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            try:
                order = int(metadata.get("source_join_order") or 0)
            except (TypeError, ValueError):
                order = 0
            first_seen = str(item.get("first_seen_at") or item.get("last_seen_at") or "")
            return (
                order,
                first_seen if not order else "",
                source_identity_from_metadata(
                    metadata,
                    str(item.get("source_instance") or ""),
                ),
            )

        primary = min(entries, key=rank)
        metadata = primary.get("metadata") if isinstance(primary.get("metadata"), dict) else {}
        primaries[system_key] = source_identity_from_metadata(
            metadata,
            str(primary.get("source_instance") or ""),
        )

    selected: list[dict[str, Any]] = []
    for item in rows:
        if str(item.get("source") or "").strip().casefold() != "eve-sentry-detector":
            selected.append(item)
            continue
        metadata = item.get("metadata")
        if not isinstance(metadata, dict):
            selected.append(item)
            continue
        system_key = str(item.get("system_name") or item.get("system") or "").strip().casefold()
        primary_identity = primaries.get(system_key)
        if primary_identity is None:
            selected.append(item)
            continue
        if source_identity_from_metadata(
            metadata,
            str(item.get("source_instance") or ""),
        ) == primary_identity:
            selected.append(item)
    return selected


def _active_hostile_counts(
    alerts: list[dict[str, Any]],
    active_items: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Count active hostile alerts and detector presence by solar system."""
    active_items = _authoritative_detector_items(active_items)
    counts: dict[str, int] = {}
    detector_counts: dict[str, dict[str, tuple[str, int]]] = {}
    primary_counts: dict[str, tuple[str, int]] = {}
    display_names: dict[str, str] = {}

    def remember_detector(
        system_name: str,
        client_id: str,
        hostile_count: int,
        seen_at: str,
    ) -> None:
        system_key = system_name.casefold()
        current = detector_counts.setdefault(system_key, {}).get(client_id)
        if current is None or seen_at >= current[0]:
            detector_counts[system_key][client_id] = (seen_at, hostile_count)

    for item in active_items:
        if not isinstance(item, dict) or not bool(item.get("active", True)):
            continue
        source = str(item.get("source") or "").strip().casefold()
        metadata = item.get("metadata")
        if source != "eve-sentry-detector" or not isinstance(metadata, dict):
            continue
        if not metadata.get("presence_only") or "hostile_icon_count" not in metadata:
            continue
        system_name = str(item.get("system_name") or item.get("system") or "Unknown").strip() or "Unknown"
        system_key = system_name.casefold()
        display_names.setdefault(system_key, system_name)
        try:
            hostile_count = max(0, int(metadata.get("hostile_icon_count") or 0))
        except (TypeError, ValueError):
            hostile_count = 0
        source_key = source_identity_from_metadata(
            metadata,
            str(item.get("source_instance") or "unknown"),
        )
        primary_counts[system_key] = (source_key, hostile_count)

    for alert in alerts:
        system_name = str(
            alert.get("system_name") or alert.get("system") or "Unknown"
        ).strip() or "Unknown"
        system_key = system_name.casefold()
        display_names.setdefault(system_key, system_name)
        detector_client_id = str(alert.get("detector_client_id") or "").strip()
        if detector_client_id:
            if system_key not in primary_counts:
                try:
                    hostile_count = max(0, int(alert.get("hostile_count") or 0))
                except (TypeError, ValueError):
                    hostile_count = 0
                remember_detector(
                    system_name,
                    detector_client_id,
                    hostile_count,
                    str(
                        alert.get("hostile_icon_seen_at")
                        or alert.get("created_at")
                        or ""
                    ),
                )
            continue
        counts[system_key] = counts.get(system_key, 0) + 1

    for item in active_items:
        if not isinstance(item, dict) or not bool(item.get("active", True)):
            continue
        source = str(item.get("source") or "").strip().casefold()
        metadata = item.get("metadata")
        if source != "eve-sentry-detector" or not isinstance(metadata, dict):
            continue
        if "hostile_icon_count" not in metadata:
            continue
        system_name = str(
            item.get("system_name") or item.get("system") or "Unknown"
        ).strip() or "Unknown"
        display_names.setdefault(system_name.casefold(), system_name)
        try:
            hostile_count = max(0, int(metadata.get("hostile_icon_count") or 0))
        except (TypeError, ValueError):
            hostile_count = 0
        client_id = str(
            metadata.get("client_id")
            or item.get("source_instance")
            or "unknown"
        ).strip() or "unknown"
        remember_detector(
            system_name,
            client_id,
            hostile_count,
            str(
                metadata.get("hostile_icon_seen_at")
                or item.get("last_seen_at")
                or ""
            ),
        )

    for system_key, (_source_key, count) in primary_counts.items():
        counts[system_key] = counts.get(system_key, 0) + count
    for system_key, node_counts in detector_counts.items():
        if system_key in primary_counts:
            continue
        if node_counts:
            counts[system_key] = counts.get(system_key, 0) + max(
                count for _, count in node_counts.values()
            )
    return {
        display_names.get(system_key, system_key): count
        for system_key, count in counts.items()
    }


class ActiveEventProjectionMixin:
    """Shared view for HTTP queries, SSE and embedded consumers.

    When reports come from a durable snapshot, use only that report set,
    including when it is empty. Live views can read the in-memory store.
    """

    def _visible_active_items(
        self,
        store: IntelStore,
        items: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        return self._visible_active_items_from_reports(store, items, None)

    def _visible_active_items_from_reports(
        self,
        store: IntelStore,
        items: list[dict[str, Any]],
        reports: list[Any] | None,
    ) -> list[dict[str, Any]]:
        """Apply the same scope and whitelist to live and persisted views."""
        items = [item for item in items if in_scope(store, item)]
        scorer = getattr(store, "_scorer", None)
        if not bool(getattr(scorer, "suppress_whitelisted_reports", True)):
            return list(items)
        watchlist = getattr(scorer, "watchlist", None)
        whitelist = getattr(watchlist, "whitelist", None)
        if reports is None:
            with store._lock:
                reports = list(store._reports)
        whitelist_names = {str(name).casefold() for name in whitelist or []}
        all_source_ids = {str(report.report_id) for report in reports}
        visible_source_ids = {
            str(report.report_id) for report in store._visible_reports(reports)
        }
        hidden_source_ids = all_source_ids - visible_source_ids
        return [
            item
            for item in items
            if str(item.get("name") or "").casefold() not in whitelist_names
            and not self._active_item_only_has_hidden_sources(
                item,
                hidden_source_ids,
            )
        ]

    def _active_item_only_has_hidden_sources(
        self,
        item: dict[str, Any],
        hidden_source_ids: set[str],
    ) -> bool:
        source_ids = self._active_item_source_ids(item)
        return bool(source_ids) and all(
            source_id in hidden_source_ids for source_id in source_ids
        )

    def _active_item_source_ids(self, item: dict[str, Any]) -> list[str]:
        raw_source_ids = item.get("source_observation_ids", [])
        if raw_source_ids is None:
            return []
        if isinstance(raw_source_ids, str):
            raw_source_ids = [raw_source_ids]
        if not isinstance(raw_source_ids, list):
            return []
        return [str(source_id) for source_id in raw_source_ids if source_id]

    def _active_alerts_from_reports(
        self,
        store: IntelStore,
        reports: list[Any],
        active_items: list[dict[str, Any]],
        limit: int | None,
        *,
        prefer_persisted_alerts: bool = False,
    ) -> list[dict[str, Any]]:
        active_items = _authoritative_detector_items(active_items)
        active_by_source_id: dict[str, dict[str, Any]] = {}
        for item in active_items:
            for source_id in self._active_item_source_ids(item):
                active_by_source_id[source_id] = item

        # Presence-only state is emitted separately and does not reference a
        # persisted report. Avoid materializing the entire hot report set when
        # there are no active source reports to match, especially during the
        # first SSE bootstrap after a server restart.
        if not active_by_source_id:
            return []

        # A detector can publish one OCR report per character.  Keep the
        # report-level ``names`` field unchanged, but also expose the complete
        # current detector snapshot so integrations do not mistake one report
        # (or a locally truncated message) for the full hostile roster.
        detector_presence: dict[tuple[str, str], tuple[int, str]] = {}
        for item in active_items:
            if not isinstance(item, dict) or not bool(item.get("active", True)):
                continue
            if str(item.get("source") or "").strip().casefold() != "eve-sentry-detector":
                continue
            metadata = item.get("metadata")
            if not isinstance(metadata, dict) or not metadata.get("presence_only"):
                continue
            try:
                presence_count = max(0, int(metadata.get("hostile_icon_count") or 0))
            except (TypeError, ValueError):
                presence_count = 0
            if presence_count <= 0:
                continue
            client_id = str(
                metadata.get("client_id") or item.get("source_instance") or "unknown"
            ).strip() or "unknown"
            system_key = str(
                item.get("system_name") or item.get("system") or "Unknown"
            ).strip().casefold()
            detector_presence[(client_id, system_key)] = (
                presence_count,
                str(metadata.get("hostile_icon_seen_at") or item.get("last_seen_at") or ""),
            )

        detector_rosters: dict[tuple[str, str], dict[str, Any]] = {}
        for item in active_items:
            if not bool(item.get("active", True)):
                continue
            if str(item.get("source") or "").strip().casefold() != (
                "eve-sentry-detector"
            ):
                continue
            metadata = item.get("metadata")
            if not isinstance(metadata, dict) or metadata.get("presence_only"):
                continue
            if not store._active_item_is_hostile(item):
                continue
            if (
                not metadata.get("presence_only")
                and (
                    metadata.get("identity_status") != "resolved"
                    or not item.get("character_id")
                )
            ):
                continue
            client_id = str(
                metadata.get("client_id")
                or item.get("source_instance")
                or "unknown"
            ).strip() or "unknown"
            system_name = str(
                item.get("system_name") or item.get("system") or "Unknown"
            ).strip() or "Unknown"
            if (client_id, system_name.casefold()) not in detector_presence:
                continue
            roster = detector_rosters.setdefault(
                (client_id, system_name.casefold()),
                {"system_name": system_name, "names": {}, "character_ids": set()},
            )
            name = str(item.get("name") or "").strip()
            if name:
                roster["names"].setdefault(name.casefold(), name)
            character_id = item.get("character_id")
            try:
                if character_id is not None:
                    roster["character_ids"].add(int(character_id))
            except (TypeError, ValueError):
                pass

        for roster in detector_rosters.values():
            roster["active_names"] = [
                roster["names"][key] for key in sorted(roster["names"])
            ]
            roster["active_character_ids"] = sorted(roster["character_ids"])

        alert_from_report = store._alert_from_report
        if prefer_persisted_alerts:
            persisted_resolver = getattr(
                store,
                "_alert_from_persisted_report",
                None,
            )
            if callable(persisted_resolver):
                # PostgreSQL SSE snapshots must be derived only from the
                # reports read in that database view. The normal live resolver
                # can hit a process-local cache or persist a generated alert,
                # mixing another state version into this snapshot.
                def persisted_alert_from_report(report: Any) -> Any:
                    return persisted_resolver(report, snapshot_only=True)

                alert_from_report = persisted_alert_from_report
        alerts = []
        report_items = reports if reports else store._reports_snapshot()
        for report in report_items:
            source_id = str(getattr(report, "report_id", "") or "")
            active_item = active_by_source_id.get(source_id)
            if active_item is None:
                continue
            alert = alert_from_report(report)
            if alert is None:
                continue
            alert = store._alert_to_dict(report, alert)
            if not self._active_alert_is_hostile(alert, active_item):
                continue
            data = dict(alert)
            data["active_intel_id"] = active_item.get("id")
            metadata = (
                active_item.get("metadata")
                if isinstance(active_item.get("metadata"), dict)
                else {}
            )
            if str(active_item.get("source") or "").strip().casefold() == (
                "eve-sentry-detector"
            ):
                detector_client_id = str(
                    metadata.get("client_id")
                    or active_item.get("source_instance")
                    or "unknown"
                )
                data["detector_client_id"] = detector_client_id
                detector_key = (
                    detector_client_id,
                    str(
                        active_item.get("system_name")
                        or active_item.get("system")
                        or "Unknown"
                    ).strip().casefold(),
                )
                presence = detector_presence.get(detector_key)
                if presence is None:
                    continue
                roster = detector_rosters.get(detector_key)
                if roster is not None:
                    data["active_names"] = list(roster["active_names"])
                    data["active_character_ids"] = list(
                        roster["active_character_ids"]
                    )
                data["hostile_count"] = presence[0]
                data["hostile_icon_seen_at"] = presence[1]
            alerts.append(data)

        alerts.sort(key=lambda alert: alert["created_at"], reverse=True)
        if limit is not None:
            alerts = alerts[:max(0, limit)]
        return alerts

    def _active_alert_is_hostile(
        self,
        alert: dict[str, Any],
        active_item: dict[str, Any],
    ) -> bool:
        metadata = (
            active_item.get("metadata")
            if isinstance(active_item.get("metadata"), dict)
            else {}
        )
        source = str(active_item.get("source") or "").strip().casefold()
        if source == "eve-sentry-detector" and metadata.get("presence_only"):
            try:
                return int(metadata.get("hostile_icon_count") or 0) > 0
            except (TypeError, ValueError):
                return False

        if source == "eve-sentry-detector" and (
            metadata.get("identity_status") != "resolved"
            or not active_item.get("character_id")
        ):
            return False

        classification = str(alert.get("classification") or "").strip().casefold()
        if classification == "white":
            return False
        if classification == "red":
            return True

        evidence = alert.get("evidence")
        if isinstance(evidence, list):
            evidence_types = {
                str(item.get("type") or "").strip().casefold()
                for item in evidence
                if isinstance(item, dict)
            }
            if any(item.startswith("friendly_") for item in evidence_types):
                return False
            if any(item.startswith("hostile_") for item in evidence_types):
                return True

        hostile_count = metadata.get("hostile_count")
        if isinstance(hostile_count, int) and hostile_count > 0:
            return True

        return source in {"channel", "intel_channel", "intel_channel_report"}

    def _active_alert_list(
        self,
        since: str | None = None,
        limit: int | None = None,
        min_score: int | None = None,
        min_level: str | None = None,
        include_since: bool = False,
        active_items: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        store = self._store()
        if active_items is None:
            active_items = self._visible_active_items(store, store.list_active_intel())
        alerts = self._active_alerts_from_reports(
            store,
            [],
            active_items,
            limit=None,
        )

        return self._filter_active_alerts(
            store,
            alerts,
            since=since,
            limit=limit,
            min_score=min_score,
            min_level=min_level,
            include_since=include_since,
        )

    def _filter_active_alerts(
        self,
        store: IntelStore,
        alerts: list[dict[str, Any]],
        *,
        since: str | None = None,
        limit: int | None = None,
        min_score: int | None = None,
        min_level: str | None = None,
        include_since: bool = False,
    ) -> list[dict[str, Any]]:
        """Apply stream/query filters without rebuilding active alerts."""
        filtered = list(alerts)

        since_query = since.strip() if since else ""
        if since_query:
            if include_since:
                filtered = [
                    alert for alert in filtered
                    if alert["created_at"] >= since_query
                ]
            else:
                filtered = [
                    alert for alert in filtered
                    if alert["created_at"] > since_query
                ]

        min_score_value = store._optional_score(min_score)
        min_level_rank = store._alert_level_rank(min_level)
        filtered = [
            alert for alert in filtered
            if store._alert_passes_filters(
                alert,
                acknowledged=None,
                min_score=min_score_value,
                min_level_rank=min_level_rank,
            )
        ]
        if limit is not None:
            filtered = filtered[:max(0, limit)]
        return filtered

    def _build_active_event_state(
        self,
        store: IntelStore,
        *,
        active_items: list[dict[str, Any]] | None = None,
        reports: list[Any] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """Build one internally consistent active SSE snapshot."""
        if active_items is None and store.__class__.__module__ == "app.server.postgres_store":
            # Do not run the PostgreSQL-backed expiry path while building an
            # SSE snapshot. Regular heartbeat/ingestion paths perform expiry.
            with store._lock:
                active_items = [
                    item.to_dict()
                    for item in store._active_intel.values()
                    if item.active
                ]
        elif active_items is None:
            active_items = store.list_active_intel()
        if reports is None:
            active_items = self._visible_active_items(store, active_items)
            alerts = self._active_alert_list(
                since="",
                limit=None,
                active_items=active_items,
            )
        else:
            active_items = self._visible_active_items_from_reports(
                store,
                active_items,
                reports,
            )
            alerts = (
                self._active_alerts_from_reports(
                    store,
                    reports,
                    active_items,
                    limit=None,
                    prefer_persisted_alerts=True,
                )
                if reports
                else []
            )
            alerts = self._filter_active_alerts(
                store,
                alerts,
                since="",
                limit=None,
            )
        presence_alerts = self._active_presence_alerts(active_items)
        return active_items, alerts, presence_alerts

    def _active_presence_alerts(
        self,
        active_items: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Expose detector-only hostile presence as one resumable alert event."""
        alerts: list[dict[str, Any]] = []
        for item in active_items:
            if not isinstance(item, dict) or not bool(item.get("active", True)):
                continue
            if str(item.get("source") or "").strip().casefold() != (
                "eve-sentry-detector"
            ):
                continue
            metadata = item.get("metadata")
            if not isinstance(metadata, dict) or not metadata.get("presence_only"):
                continue
            try:
                hostile_count = max(0, int(metadata.get("hostile_icon_count") or 0))
            except (TypeError, ValueError):
                hostile_count = 0
            if hostile_count <= 0:
                continue
            active_id = str(item.get("id") or "").strip()
            if not active_id:
                continue
            system_name = str(
                item.get("system_name") or item.get("system") or "Unknown"
            ).strip() or "Unknown"
            first_seen_at = str(
                item.get("first_seen_at")
                or metadata.get("hostile_icon_seen_at")
                or item.get("last_seen_at")
                or utc_now_iso()
            ).strip()
            detector_client_id = str(
                metadata.get("client_id") or item.get("source_instance") or "unknown"
            ).strip() or "unknown"
            event_id = "presence_" + hashlib.sha256(
                active_id.encode("utf-8")
            ).hexdigest()[:24]
            alerts.append(
                {
                    "id": event_id,
                    "level": "critical",
                    "score": 100,
                    "system_name": system_name,
                    "system": system_name,
                    "system_id": item.get("system_id"),
                    "names": [],
                    "character_ids": [],
                    "classification": "red",
                    "hostile_count": hostile_count,
                    "active_names": [],
                    "active_character_ids": [],
                    "created_at": first_seen_at,
                    "seen_at": str(
                        metadata.get("hostile_icon_seen_at")
                        or item.get("last_seen_at")
                        or first_seen_at
                    ),
                    "source_observation_id": active_id,
                    "verified_characters": [],
                    "evidence": [
                        {
                            "type": "hostile_icon",
                            "count": hostile_count,
                            "source": "detector",
                        }
                    ],
                    "presence_only": True,
                    "detector_client_id": detector_client_id,
                }
            )
        alerts.sort(key=lambda alert: str(alert.get("created_at") or ""))
        return alerts

    def _hostile_personnel_snapshot(
        self,
        active_items: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Return the current hostile roster using the map's server-side rules."""
        store = self._store()
        active_items = _authoritative_detector_items(active_items)
        system_intel = store._aggregate_active_by_system(active_items)
        rosters: dict[str, dict[str, Any]] = {}
        for item in active_items:
            metadata = item.get("metadata")
            metadata = metadata if isinstance(metadata, dict) else {}
            if metadata.get("personnel_complete", True) is False:
                system_name = str(item.get("system_name") or item.get("system") or "").strip()
                if system_name and item.get("active", True):
                    rosters[system_name.casefold()] = {
                        "system_name": system_name, "system_id": item.get("system_id"),
                        "hostile_count": 0, "personnel": {}, "personnel_complete": False,
                    }
        for item in active_items:
            if not isinstance(item, dict) or not bool(item.get("active", True)):
                continue
            name = str(item.get("name") or "").strip()
            if not name or not store._active_item_is_hostile(item):
                continue
            source = str(item.get("source") or "").strip().casefold()
            metadata = item.get("metadata")
            metadata = metadata if isinstance(metadata, dict) else {}
            if source == "eve-sentry-detector":
                if metadata.get("presence_only"):
                    continue
                if (
                    metadata.get("identity_status") != "resolved"
                    or self._optional_positive_int(item.get("character_id")) is None
                ):
                    continue
            system_name = str(
                item.get("system_name") or item.get("system") or "Unknown"
            ).strip() or "Unknown"
            system_key = system_name.casefold()
            roster = rosters.setdefault(
                system_key,
                {
                    "system_name": system_name,
                    "system_id": item.get("system_id"),
                    "hostile_count": 0,
                    "personnel": {},
                },
            )
            character_id = self._optional_positive_int(item.get("character_id"))
            identity_key = (
                f"character:{character_id}"
                if character_id is not None
                else f"name:{name.casefold()}"
            )
            personnel = {
                "name": name,
                "character_id": character_id,
                "identity_status": str(metadata.get("identity_status") or "resolved"),
                "first_seen_at": str(item.get("first_seen_at") or ""),
            }
            existing = roster["personnel"].get(identity_key)
            if existing is None or (
                not existing.get("first_seen_at")
                and personnel["first_seen_at"]
            ):
                roster["personnel"][identity_key] = personnel

        result: list[dict[str, Any]] = []
        for system_key, roster in rosters.items():
            system_data = system_intel.get(system_key) or system_intel.get(
                roster["system_name"]
            )
            roster["hostile_count"] = int(
                (system_data or {}).get("hostile_count") or 0
            )
            roster["personnel"] = sorted(
                roster["personnel"].values(),
                key=lambda item: str(item.get("name") or "").casefold(),
            )
            result.append(roster)
        result.sort(key=lambda item: str(item.get("system_name") or "").casefold())
        return result
