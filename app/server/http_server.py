"""Local HTTP server exposing the hostile intel JSON API."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from types import SimpleNamespace
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from app.channels.parser import parse_chat_line
from app.server.auth import LOCAL_CLIENT_KEY_TYPE
from app.server.auth_http import AuthHttpMixin, local_client_source_prefix
from app.server.client_status import monitored_system_names
from app.server.event_cache import ActiveEventSnapshot
from app.server.state_maintenance import pilot_position_state
from app.server.intel_store import IntelStore, utc_now_iso
from app.server.source_authority import (
    source_identity_from_metadata,
    superseded_parent_clients,
)
from app.server.system_state import realtime_event_payload
from app.server.monitoring_scope import current_scope, in_scope
from app.server.map_settings import (
    handle_settings, install_scope, static_topology, sync_catalogue_scope, system_names_for_ids,
)
from app.server.seat_billing import (
    SEAT_BILLING_PROTOCOL_VERSION,
    SeatBillingError,
    SeatBillingRepository,
)

logger = logging.getLogger(__name__)
access_logger = logging.getLogger(f"{__name__}.access")
API_V1_PREFIX = "/api/v1"
_EVENT_STREAM_CONDITION = threading.Condition()
_EVENT_STREAM_GENERATION = 0
_ACTIVE_EVENT_STREAMS = 0
_SSE_REJECTED_CAPACITY = 0
_SSE_REJECTED_WRITE_QUEUE = 0
try:
    MAX_SSE_CONNECTIONS = int(os.environ.get("EVE_SENTRY_MAX_SSE_CONNECTIONS", "256"))
    if MAX_SSE_CONNECTIONS <= 0:
        raise ValueError
except ValueError:
    logger.warning("Invalid EVE_SENTRY_MAX_SSE_CONNECTIONS, using 256")
    MAX_SSE_CONNECTIONS = 256
_ACTIVE_EVENT_SNAPSHOT_INIT_LOCK = threading.Lock()
_ACTIVE_EVENT_SNAPSHOT_TTL_SECONDS = 1.0
_ACTIVE_EVENT_SNAPSHOT_LOCK_WAIT_SECONDS = 1.0
SSE_AUTH_RECHECK_SECONDS = 30.0
MAX_JSON_BODY_BYTES = 1024 * 1024
MAX_QUERY_LIMIT = 1000
DEFAULT_QUERY_LIMIT = 100
MAX_SSE_TIMEOUT_SECONDS = 300.0
MAX_SSE_HEARTBEAT_SECONDS = 60.0
MAX_ACCESS_LOG_PATH_CHARS = 512
_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}\Z")
_OCR_QUERY_LOCK = threading.Lock()
_OCR_QUERY_JOBS: dict[str, dict[str, Any]] = {}
_OCR_QUERY_TTL_SECONDS = 60.0
_OCR_QUERY_RETENTION_SECONDS = 120.0


class RequestBodyError(ValueError):
    """Request body error with the HTTP status that should be returned."""

    def __init__(
        self,
        message: str,
        status: HTTPStatus = HTTPStatus.BAD_REQUEST,
    ) -> None:
        super().__init__(message)
        self.status = status


class SeatIntegrationError(RequestBodyError):
    """Stable error for the SeAT integration contract."""

    def __init__(
        self,
        message: str,
        code: str,
        status: HTTPStatus = HTTPStatus.BAD_REQUEST,
    ) -> None:
        super().__init__(message, status)
        self.code = str(code)


def _request_error_status(exc: ValueError) -> HTTPStatus:
    return getattr(exc, "status", HTTPStatus.BAD_REQUEST)


def _prune_ocr_query_jobs(now: float | None = None) -> None:
    current = time.monotonic() if now is None else float(now)
    expired = [
        query_id
        for query_id, job in _OCR_QUERY_JOBS.items()
        if current >= float(job.get("retained_until", job.get("deadline", 0.0)))
    ]
    for query_id in expired:
        _OCR_QUERY_JOBS.pop(query_id, None)


def _online_detector_client_ids(snapshot: dict[str, Any]) -> list[str]:
    result: list[str] = []
    for heartbeat in snapshot.get("heartbeats", []):
        if not isinstance(heartbeat, dict):
            continue
        if str(heartbeat.get("client_type") or "").strip() != "detector_client":
            continue
        if not bool(heartbeat.get("online")):
            continue
        details = heartbeat.get("details")
        if not isinstance(details, dict) or not bool(details.get("monitoring")):
            continue
        heartbeat_client_id = str(heartbeat.get("client_id") or "").strip()
        targets = details.get("targets")
        if not isinstance(targets, list) or not targets:
            targets = [details]
        for target in targets:
            if not isinstance(target, dict) or not bool(target.get("monitoring", True)):
                continue
            client_id = str(target.get("client_id") or heartbeat_client_id).strip()
            if client_id and client_id not in result:
                result.append(client_id)
    return result


def _online_detector_targets(
    snapshot: dict[str, Any],
    system_name: str = "",
) -> list[dict[str, str]]:
    """Return monitored target IDs and their heartbeat parent IDs."""
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    requested_system = str(system_name or "").strip().casefold()
    for heartbeat in snapshot.get("heartbeats", []):
        if not isinstance(heartbeat, dict):
            continue
        if str(heartbeat.get("client_type") or "").strip() != "detector_client":
            continue
        if not bool(heartbeat.get("online")):
            continue
        details = heartbeat.get("details")
        if not isinstance(details, dict) or not bool(details.get("monitoring")):
            continue
        heartbeat_client_id = str(heartbeat.get("client_id") or "").strip()
        targets = details.get("targets")
        if not isinstance(targets, list) or not targets:
            targets = [details]
        for target in targets:
            if not isinstance(target, dict) or not bool(target.get("monitoring", True)):
                continue
            target_system = str(
                target.get("system_name")
                or target.get("system")
                or details.get("system_name")
                or details.get("system")
                or ""
            ).strip()
            if requested_system and target_system.casefold() != requested_system:
                continue
            client_id = str(target.get("client_id") or heartbeat_client_id).strip()
            if not client_id or client_id in seen:
                continue
            seen.add(client_id)
            result.append(
                {
                    "client_id": client_id,
                    "heartbeat_client_id": heartbeat_client_id or client_id,
                    "system_name": target_system,
                }
            )
    return result


def _create_ocr_query(
    snapshot: dict[str, Any],
    filters: dict[str, str],
    timeout_seconds: float,
    system_name: str = "",
) -> dict[str, Any]:
    now = time.monotonic()
    query_id = f"ocrq_{uuid.uuid4().hex}"
    requested_system = str(system_name or "").strip()
    targets = _online_detector_targets(snapshot, requested_system)
    if not targets:
        message = (
            f"星系 {requested_system} 当前没有在线监控节点"
            if requested_system
            else "没有在线监控节点"
        )
        raise RequestBodyError(message, HTTPStatus.CONFLICT)
    ttl_seconds = max(5.0, min(_OCR_QUERY_TTL_SECONDS, timeout_seconds))
    expires_at = (
        datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
    ).isoformat()
    job = {
        "query_id": query_id,
        "created_at": utc_now_iso(),
        "expires_at": expires_at,
        "deadline": now + ttl_seconds,
        "retained_until": now + ttl_seconds + _OCR_QUERY_RETENTION_SECONDS,
        "filters": dict(filters),
        "system_name": requested_system,
        "clients": {
            target["client_id"]: {
                "claimed": False,
                "heartbeat_client_id": target["heartbeat_client_id"],
            }
            for target in targets
        },
        "results": {},
        "status": "pending",
    }
    with _OCR_QUERY_LOCK:
        _prune_ocr_query_jobs(now)
        _OCR_QUERY_JOBS[query_id] = job
    return {
        "query_id": query_id,
        "status": "pending",
        "requested_clients": [target["client_id"] for target in targets],
        "system_name": requested_system,
        "expires_at": expires_at,
    }


def _create_ocr_query_from_payload(store: Any, payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise RequestBodyError("OCR query payload must be an object")
    filters = {
        key: str(payload.get(key) or "").strip()
        for key in ("name", "corporation", "alliance")
        if str(payload.get(key) or "").strip()
    }
    system_name = str(payload.get("system_name") or "").strip()
    timeout_seconds = float(payload.get("timeout_seconds") or 30.0)
    if timeout_seconds <= 0:
        raise RequestBodyError("timeout_seconds must be positive")
    return _create_ocr_query(store.heartbeat_snapshot(), filters, timeout_seconds, system_name)


def _claim_ocr_query_commands(client_id: str) -> list[dict[str, Any]]:
    normalized = str(client_id or "").strip()
    if not normalized:
        return []
    now = time.monotonic()
    commands: list[dict[str, Any]] = []
    with _OCR_QUERY_LOCK:
        _prune_ocr_query_jobs(now)
        for job in _OCR_QUERY_JOBS.values():
            if job.get("status") != "pending" or now >= float(job.get("deadline", 0.0)):
                continue
            for target_client_id, client in job.get("clients", {}).items():
                if not isinstance(client, dict):
                    continue
                heartbeat_client_id = str(
                    client.get("heartbeat_client_id") or ""
                ).strip()
                # The detector normally heartbeats with its parent ID, but
                # older/single-window clients may heartbeat with the target
                # child ID. Accept either form so a valid query is not lost
                # merely because the runtime identity format changed.
                if normalized != heartbeat_client_id and not _query_client_matches(
                    target_client_id,
                    normalized,
                ):
                    continue
                # A delivery is deliberately retryable until that target has
                # uploaded a result. The previous one-shot `claimed` gate
                # dropped commands when a heartbeat raced worker startup,
                # reconnect, or a transient UI dispatch failure.
                if any(
                    _query_client_matches(
                        target_client_id,
                        str(result.get("client_id") or "").strip(),
                    )
                    for result in job.get("results", {}).values()
                    if isinstance(result, dict)
                ):
                    continue
                client["claimed"] = True
                client["delivery_attempts"] = int(
                    client.get("delivery_attempts") or 0
                ) + 1
                commands.append(
                    {
                        "command": "ocr_query",
                        "query_id": str(job["query_id"]),
                        "target_client_id": target_client_id,
                        "filters": dict(job.get("filters") or {}),
                        "system_name": str(job.get("system_name") or ""),
                        "expires_at": job["expires_at"],
                    }
                )
    return commands


def _query_client_matches(expected: str, actual: str) -> bool:
    return actual == expected or actual.startswith(f"{expected}:")


def _complete_ocr_query(
    query_id: str,
    client_id: str,
    payload: dict[str, Any],
    server_result: dict[str, Any],
    store: Any | None = None,
) -> None:
    normalized_query = str(query_id or "").strip()
    normalized_client = str(client_id or "").strip()
    if not normalized_query or not normalized_client:
        return
    now = time.monotonic()
    with _OCR_QUERY_LOCK:
        _prune_ocr_query_jobs(now)
        job = _OCR_QUERY_JOBS.get(normalized_query)
        if not isinstance(job, dict) or job.get("status") != "pending":
            return
        expected = next(
            (
                expected_id
                for expected_id in job.get("clients", {})
                if _query_client_matches(expected_id, normalized_client)
            ),
            None,
        )
        if expected is None:
            return
        active_rows: list[dict[str, Any]] = []
        if store is not None:
            try:
                rows = store.list_active_intel()
            except Exception:
                rows = []
            system_name = str(payload.get("system_name") or "").strip().casefold()
            query_name_keys = {
                str(name).strip().casefold()
                for name in payload.get("names", [])
                if str(name).strip()
            }
            for row in rows if isinstance(rows, list) else []:
                if not isinstance(row, dict) or row.get("active") is False:
                    continue
                metadata = row.get("metadata")
                metadata = metadata if isinstance(metadata, dict) else {}
                row_client = str(metadata.get("client_id") or "").strip()
                if not _query_client_matches(normalized_client, row_client):
                    continue
                if system_name and str(row.get("system_name") or "").strip().casefold() != system_name:
                    continue
                # A query is a one-shot snapshot. Never leak a previously
                # active person from the same client/system into this result.
                row_name = str(row.get("name") or "").strip().casefold()
                if row_name not in query_name_keys:
                    continue
                active_rows.append(dict(row))
        job["results"][normalized_client] = {
            "client_id": normalized_client,
            "system_name": str(payload.get("system_name") or "Unknown"),
            "names": [str(name) for name in payload.get("names", []) if str(name).strip()],
            "received_at": utc_now_iso(),
            "server_result": dict(server_result),
            "recognized": active_rows,
        }
        if len(job["results"]) >= len(job.get("clients", {})):
            job["status"] = "completed"


def _refresh_ocr_query_results(job: dict[str, Any], store: Any | None) -> None:
    if store is None:
        return
    try:
        rows = store.list_active_intel()
    except Exception:
        return
    if not isinstance(rows, list):
        return
    for result in job.get("results", {}).values():
        client_id = str(result.get("client_id") or "").strip()
        system_name = str(result.get("system_name") or "").strip().casefold()
        # The OCR response is a one-shot snapshot.  Keep the original names
        # as the authority when refreshing the result; active intel can still
        # contain people from an earlier capture on the same client/window.
        query_name_keys = {
            str(name).strip().casefold()
            for name in result.get("names", [])
            if str(name).strip()
        }
        recognized: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict) or row.get("active") is False:
                continue
            metadata = row.get("metadata")
            metadata = metadata if isinstance(metadata, dict) else {}
            row_client = str(metadata.get("client_id") or "").strip()
            if not _query_client_matches(client_id, row_client):
                continue
            if system_name and str(row.get("system_name") or "").strip().casefold() != system_name:
                continue
            row_name = str(row.get("name") or "").strip().casefold()
            if row_name not in query_name_keys:
                continue
            recognized.append(dict(row))
        result["recognized"] = recognized


def _ocr_query_status(query_id: str, store: Any | None = None) -> dict[str, Any] | None:
    normalized = str(query_id or "").strip()
    now = time.monotonic()
    with _OCR_QUERY_LOCK:
        _prune_ocr_query_jobs(now)
        job = _OCR_QUERY_JOBS.get(normalized)
        if not isinstance(job, dict):
            return None
        _refresh_ocr_query_results(job, store)
        if job.get("status") == "pending" and now >= float(job.get("deadline", 0.0)):
            job["status"] = "completed" if job.get("results") else "timed_out"
        expected = len(job.get("clients", {}))
        received = len(job.get("results", {}))
        return {
            "query_id": normalized,
            "status": job.get("status", "pending"),
            "created_at": job.get("created_at", ""),
            "expires_at": job.get("expires_at"),
            "requested_clients": sorted(job.get("clients", {}).keys()),
            "system_name": str(job.get("system_name") or ""),
            "received_clients": received,
            "expected_clients": expected,
            "results": list(job.get("results", {}).values()),
        }


def _notify_event_streams() -> None:
    """Wake connected SSE clients after alert-producing state changes."""
    global _EVENT_STREAM_GENERATION
    with _EVENT_STREAM_CONDITION:
        _EVENT_STREAM_GENERATION += 1
        _EVENT_STREAM_CONDITION.notify_all()


def _notify_state_consumers(store: Any) -> None:
    """Wake SSE and same-process consumers after an HTTP state mutation."""
    notifier = getattr(store, "_change_notifier", None)
    if callable(notifier):
        notifier()
    else:
        # Lightweight stores used by compatibility callers may not install the
        # server notifier; keep their SSE behavior unchanged.
        _notify_event_streams()


def _event_stream_generation() -> int:
    with _EVENT_STREAM_CONDITION:
        return _EVENT_STREAM_GENERATION


def _wait_for_event_stream_change(generation: int, timeout: float) -> None:
    """Wait until ingestion changes alert state or the fallback timeout expires."""
    if timeout <= 0:
        return
    with _EVENT_STREAM_CONDITION:
        if _EVENT_STREAM_GENERATION == generation:
            _EVENT_STREAM_CONDITION.wait(timeout=timeout)


def _active_event_stream_count() -> int:
    """Return the number of SSE responses currently being served."""
    with _EVENT_STREAM_CONDITION:
        return _ACTIVE_EVENT_STREAMS


def _track_event_stream(method):
    """Track an event-stream handler for its full response lifetime."""

    @wraps(method)
    def tracked(handler, *args, **kwargs):
        global _ACTIVE_EVENT_STREAMS, _SSE_REJECTED_CAPACITY, _SSE_REJECTED_WRITE_QUEUE
        # Never wait on the store, a socket or another writer under the SSE lock.
        check_queue = getattr(handler._store(), "db_write_backlogged", None)
        busy = callable(check_queue) and check_queue()
        with _EVENT_STREAM_CONDITION:
            full = _ACTIVE_EVENT_STREAMS >= MAX_SSE_CONNECTIONS
            if full:
                _SSE_REJECTED_CAPACITY += 1
            elif busy:
                _SSE_REJECTED_WRITE_QUEUE += 1
            else:
                _ACTIVE_EVENT_STREAMS += 1
        if full or busy:
            handler.send_response(HTTPStatus.SERVICE_UNAVAILABLE)
            handler._send_common_headers(content_type=None, content_length=0)
            handler.send_header("Retry-After", "3")
            handler.end_headers()
            return
        try:
            return method(handler, *args, **kwargs)
        finally:
            with _EVENT_STREAM_CONDITION:
                _ACTIVE_EVENT_STREAMS = max(0, _ACTIVE_EVENT_STREAMS - 1)

    return tracked


def _next_monitoring_heartbeat_stale_in(client_snapshot: Any) -> float | None:
    """Return seconds until the next detector health-state boundary."""
    if not isinstance(client_snapshot, dict):
        return None
    heartbeats = client_snapshot.get("heartbeats")
    if not isinstance(heartbeats, list):
        return None

    remaining: list[float] = []
    for heartbeat in heartbeats:
        if not isinstance(heartbeat, dict):
            continue
        if str(heartbeat.get("client_type") or "") != "detector_client":
            continue
        details = heartbeat.get("details")
        if not isinstance(details, dict) or not (details.get("monitoring") or details.get("pilot_positions")):
            continue
        if str(heartbeat.get("health_status") or "online").strip().casefold() == "removed":
            continue
        try:
            age_seconds = float(heartbeat.get("age_seconds", 0.0))
            health_status = str(heartbeat.get("health_status") or "online").strip()
            boundary_key = {
                "online": "degraded_after_seconds",
                "degraded": "offline_after_seconds",
                "offline": "remove_after_seconds",
            }.get(health_status)
            if not boundary_key:
                continue
            stale_after_seconds = float(heartbeat[boundary_key])
        except (KeyError, TypeError, ValueError):
            continue
        remaining.append(max(0.0, stale_after_seconds - age_seconds))
        if details.get("pilot_positions") and "pilot_positions_age_seconds" in heartbeat:
            remaining.append(max(0.0, heartbeat["degraded_after_seconds"] - heartbeat["pilot_positions_age_seconds"]))

    if not remaining:
        return None
    # The online check includes the exact deadline, so cross it before refreshing.
    return min(remaining) + 0.01


def _presence_payloads_from_heartbeat(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract versioned Presence reconciliation snapshots from a heartbeat."""
    if str(payload.get("client_type") or "") != "detector_client":
        return []
    details = payload.get("details")
    if not isinstance(details, dict):
        return []
    targets = details.get("targets")
    if not isinstance(targets, list):
        return []
    reconciliations: list[dict[str, Any]] = []
    for target in targets:
        if not isinstance(target, dict) or not target.get("monitoring", True):
            continue
        try:
            presence_version = max(0, int(target.get("presence_version") or 0))
            hostile_count = max(0, int(target.get("hostile_icon_count") or 0))
        except (TypeError, ValueError):
            continue
        presence_state_id = str(target.get("presence_state_id") or "").strip()
        captured_at = str(target.get("captured_at") or "").strip()
        client_id = str(target.get("client_id") or "").strip()
        system_name = str(
            target.get("system_name") or target.get("system") or ""
        ).strip()
        if (
            not client_id
            or not system_name
            or presence_version <= 0
            or not presence_state_id
            or not captured_at
        ):
            continue
        reconciliations.append(
            {
                "client_id": client_id,
                "source_instance": str(
                    target.get("source_instance")
                    or target.get("window_title")
                    or client_id
                ).strip(),
                "system_name": system_name,
                "system_id": target.get("system_id"),
                "hostile_icon_count": hostile_count,
                "presence_version": presence_version,
                "presence_state_id": presence_state_id,
                "captured_at": captured_at,
                "seen_at": captured_at,
                "server_received_at": str(payload.get("server_received_at") or "").strip(),
                "seat_account_id": str(payload.get("seat_account_id") or "").strip(),
                "seat_key_id": str(payload.get("seat_key_id") or "").strip(),
                "_server_seat_enabled_at": str(payload.get("_server_seat_enabled_at") or ""),
            }
        )
    return reconciliations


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


def _split_query_values(values: list[str]) -> list[str]:
    """Normalize repeated or comma-separated query values."""
    result: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        for item in str(raw or "").split(","):
            value = item.strip()
            if value and value.casefold() not in seen:
                seen.add(value.casefold())
                result.append(value)
    return result


def _is_hostile_history_alert(alert: object) -> bool:
    """Keep friendly classification records out of the hostile history feed."""
    if not isinstance(alert, dict):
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
    return True


def _monitoring_target_state(client_snapshot: Any) -> list[dict[str, Any]]:
    """Return visible detector nodes, including degraded and offline states."""
    if not isinstance(client_snapshot, dict):
        return []
    heartbeats = client_snapshot.get("heartbeats")
    if not isinstance(heartbeats, list):
        return []
    state: list[dict[str, Any]] = []
    for heartbeat in heartbeats:
        if not isinstance(heartbeat, dict):
            continue
        if str(heartbeat.get("client_type") or "") != "detector_client":
            continue
        heartbeat_health = str(
            heartbeat.get("health_status") or ("online" if heartbeat.get("online") else "removed")
        ).strip().casefold()
        if heartbeat_health == "removed":
            continue
        details = heartbeat.get("details")
        if not isinstance(details, dict) or not bool(details.get("monitoring")):
            continue
        targets = details.get("targets")
        if not isinstance(targets, list) or not targets:
            targets = [details]
        details_system_name = str(
            details.get("system_name") or details.get("system") or ""
        ).strip()
        for target in targets:
            if not isinstance(target, dict) or not bool(
                target.get("monitoring", True)
            ):
                continue
            health_status = heartbeat_health
            if target.get("capture_online") is False:
                health_status = "offline"
            target_system_name = str(
                target.get("system_name") or target.get("system") or ""
            ).strip()
            if target_system_name.casefold() in {"", "unknown", "未知星系"}:
                target_system_name = details_system_name
            if target_system_name.casefold() in {
                "",
                "unknown",
                "\u672a\u77e5\u661f\u7cfb",
            }:
                # Heartbeats may arrive before local chatlog detection. Keep
                # those clients online, but do not expose an unusable node in
                # the map or robot snapshot until its location is known.
                continue
            try:
                hostile_count = max(0, int(target.get("hostile_icon_count") or 0))
            except (TypeError, ValueError):
                hostile_count = 0
            try:
                presence_version = max(0, int(target.get("presence_version") or 0))
            except (TypeError, ValueError):
                presence_version = 0
            state.append(
                {
                    "heartbeat_client_id": str(
                        heartbeat.get("client_id") or ""
                    ).strip(),
                    "client_id": str(target.get("client_id") or "").strip(),
                    "character_name": str(
                        target.get("character_name") or ""
                    ).strip(),
                    "source_instance": str(
                        target.get("source_instance")
                        or target.get("window_title")
                        or ""
                    ).strip(),
                    "system_name": target_system_name,
                    "system_id": target.get("system_id"),
                    "health_status": health_status,
                    "hostile_count": hostile_count,
                    "presence_version": presence_version,
                    "presence_state_id": str(
                        target.get("presence_state_id") or ""
                    ).strip(),
                    "captured_at": str(target.get("captured_at") or "").strip(),
                }
            )
    return sorted(
        state,
        key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True),
    )


def _monitoring_nodes_version(nodes: list[dict[str, Any]]) -> str:
    """Return a stable version for an online monitoring-node snapshot."""
    version_nodes = [
        {
            "node_id": _monitoring_node_key(node),
            "system_name": str(
                node.get("system_name") or node.get("system") or ""
            ).strip(),
            "health_status": str(node.get("health_status") or "online").strip(),
        }
        for node in nodes
        if isinstance(node, dict)
    ]
    version_nodes.sort(
        key=lambda item: (
            item["node_id"],
            item["system_name"],
            item["health_status"],
        )
    )
    encoded = json.dumps(
        version_nodes,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def _monitoring_snapshot_version(store: Any) -> tuple:
    """Track node and pilot changes without waking consumers for each heartbeat."""
    heartbeat_snapshot = getattr(store, "heartbeat_snapshot", None)
    if not callable(heartbeat_snapshot):
        return ()
    try:
        snapshot = heartbeat_snapshot()
    except Exception:
        return ()
    return _monitoring_nodes_version(_monitoring_target_state(snapshot)), pilot_position_state(snapshot)


def _presence_state_fingerprint(store: Any, payload: dict[str, Any]) -> tuple:
    """Return stable active presence fields, excluding upload timestamps."""
    list_active = getattr(store, "list_active_intel", None)
    if not callable(list_active):
        return ()
    client_id = str(payload.get("client_id") or "").strip()
    system_name = str(
        payload.get("system_name") or payload.get("system") or ""
    ).strip()
    if not client_id or not system_name:
        return ()
    try:
        rows = list_active(
            source="eve-sentry-detector",
            system=system_name,
            active=True,
        )
    except Exception:
        return ()
    fingerprint = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        metadata = row.get("metadata")
        if not isinstance(metadata, dict):
            continue
        if str(metadata.get("client_id") or "").strip() != client_id:
            continue
        try:
            hostile_count = max(0, int(metadata.get("hostile_icon_count") or 0))
        except (TypeError, ValueError):
            hostile_count = 0
        fingerprint.append(
            (
                str(row.get("id") or "").strip(),
                str(row.get("system_name") or system_name).strip().casefold(),
                hostile_count,
            )
        )
    return tuple(sorted(fingerprint))


def _monitoring_node_key(node: dict[str, Any]) -> str:
    """Return a stable identity for one monitored account/window target."""
    client_id = str(node.get("client_id") or "").strip()
    if client_id:
        return f"client:{client_id}"
    heartbeat_id = str(node.get("heartbeat_client_id") or "").strip()
    source_instance = str(node.get("source_instance") or "").strip()
    if heartbeat_id or source_instance:
        return f"window:{heartbeat_id}:{source_instance}"
    character_name = str(node.get("character_name") or "").strip()
    return f"character:{character_name.casefold()}"


def _monitoring_node_changes(
    previous: list[dict[str, Any]],
    current: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Describe node lifecycle, health, and system changes between snapshots."""
    previous_by_key = {
        _monitoring_node_key(node): node
        for node in previous
        if isinstance(node, dict)
    }
    current_by_key = {
        _monitoring_node_key(node): node
        for node in current
        if isinstance(node, dict)
    }
    changes: list[dict[str, Any]] = []

    for key in sorted(current_by_key.keys() - previous_by_key.keys()):
        change = dict(current_by_key[key])
        change.update({"node_id": key, "change": "online"})
        changes.append(change)

    for key in sorted(previous_by_key.keys() - current_by_key.keys()):
        change = dict(previous_by_key[key])
        change.update({"node_id": key, "change": "removed"})
        changes.append(change)

    for key in sorted(current_by_key.keys() & previous_by_key.keys()):
        before = previous_by_key[key]
        after = current_by_key[key]
        before_system = str(
            before.get("system_name") or before.get("system") or ""
        ).strip()
        after_system = str(
            after.get("system_name") or after.get("system") or ""
        ).strip()
        before_health = str(before.get("health_status") or "online").strip().casefold()
        after_health = str(after.get("health_status") or "online").strip().casefold()
        if before_system.casefold() != after_system.casefold():
            change = dict(after)
            change.update(
                {
                    "node_id": key,
                    "change": "moved",
                    "from_system": before_system or "Unknown",
                    "to_system": after_system or "Unknown",
                }
            )
            changes.append(change)
        if before_health != after_health:
            change = dict(after)
            change.update(
                {
                    "node_id": key,
                    "change": after_health,
                    "previous_health_status": before_health,
                }
            )
            changes.append(change)

    return changes


class IntelHTTPServer:
    """Small background HTTP server for local intel sharing."""

    def __init__(
        self,
        store: IntelStore,
        host: str = "127.0.0.1",
        port: int = 8765,
        config_store: Any | None = None,
        esi_session: Any | None = None,
        esi_config: dict[str, Any] | None = None,
        map_config_store: Any | None = None,
        esi_login: Any | None = None,
        auth_service: Any | None = None,
        seat_integration_token: str = "",
        allow_alert_consumption: bool = False,
    ) -> None:
        self.store = store
        self.host = host
        self.port = port
        self.config_store = config_store
        self.esi_session = esi_session
        self.esi_config = dict(esi_config or {})
        self.esi_login = esi_login
        self.auth_service = auth_service
        # Keep this token in process memory only; never include it in logs or
        # response payloads. Empty means the integration is deliberately off.
        self.seat_integration_token = str(seat_integration_token or "").strip()
        # The protocol is deployed dark until the Seat exchange and client
        # rollout are jointly enabled.  Storing grants while this is false is
        # deliberately forbidden so a misconfigured platform cannot consume.
        self.allow_alert_consumption = bool(allow_alert_consumption)
        self.map_config_store = map_config_store
        install_scope(store, map_config_store)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._embedded_listener_lock = threading.Lock()
        self._embedded_listeners: set[Callable[[], None]] = set()
        # Embedded QQ delivery does not traverse the SSE loop, so retain the
        # last node projection here to recreate the monitoring_node transition
        # that SSE consumers receive between Bootstrap events.
        self._embedded_monitoring_nodes: list[dict[str, Any]] | None = None
        set_change_notifier = getattr(self.store, "set_change_notifier", None)
        if callable(set_change_notifier):
            # Keep the existing SSE wake-up and fan out a lightweight marker
            # to in-process consumers.  The marker is deliberately coalesced
            # by each consumer; durable intel_events remains the source of
            # truth for replay.
            set_change_notifier(self._on_store_change)
        add_auth_listener = getattr(
            self.auth_service,
            "add_authorization_change_listener",
            None,
        )
        if callable(add_auth_listener):
            add_auth_listener(_notify_event_streams)

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> None:
        """Start the server in a daemon thread."""
        if self._thread and self._thread.is_alive():
            return

        handler = self._make_handler()
        self._httpd = ThreadingHTTPServer((self.host, self.port), handler)
        self._httpd.store = self.store  # type: ignore[attr-defined]
        self._httpd.config_store = self.config_store  # type: ignore[attr-defined]
        self._httpd.esi_session = self.esi_session  # type: ignore[attr-defined]
        self._httpd.esi_config = self.esi_config  # type: ignore[attr-defined]
        self._httpd.esi_login = self.esi_login  # type: ignore[attr-defined]
        self._httpd.map_config_store = self.map_config_store  # type: ignore[attr-defined]
        self.host, self.port = self._httpd.server_address[:2]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="eve-sentry-intel-server",
            daemon=True,
        )
        self._thread.start()
        logger.info("Intel server listening on %s", self.url)

    def stop(self) -> None:
        """Stop the background server."""
        if self._httpd is None:
            return
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._httpd = None
        self._thread = None

    def register_embedded_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Register a same-process state-change marker consumer.

        Listeners must be fast and non-blocking.  They are invoked from the
        store's change-notifier path, while the actual snapshot and delivery
        work happens on the embedded bot's asyncio loop.
        """
        if not callable(listener):
            raise TypeError("embedded listener must be callable")
        with self._embedded_listener_lock:
            self._embedded_listeners.add(listener)

        def unregister() -> None:
            with self._embedded_listener_lock:
                self._embedded_listeners.discard(listener)

        return unregister

    def _on_store_change(self) -> None:
        """Wake SSE clients and same-process consumers after a store change."""
        _notify_event_streams()
        with self._embedded_listener_lock:
            listeners = tuple(self._embedded_listeners)
        for listener in listeners:
            try:
                listener()
            except Exception:
                logger.exception("Embedded event listener failed")

    def _embedded_request_handler(self) -> IntelRequestHandler:
        handler = object.__new__(self._make_handler())
        handler.server = SimpleNamespace(
            store=self.store,
            config_store=self.config_store,
            esi_config=self.esi_config,
            esi_session=self.esi_session,
            map_config_store=self.map_config_store,
        )
        return handler

    def build_embedded_status(self) -> dict[str, Any]:
        """Build the status command view for the in-process bot."""
        return self._embedded_request_handler()._bootstrap_payload()

    def create_embedded_ocr_query(self, payload: dict[str, str]) -> dict[str, Any]:
        """Queue the same bounded OCR command for a trusted in-process caller."""
        return _create_ocr_query_from_payload(self.store, payload)

    def read_embedded_ocr_query(self, query_id: str) -> dict[str, Any] | None:
        return _ocr_query_status(query_id, self.store)

    def build_embedded_event_snapshot(self, after_seq: int = 0) -> dict[str, Any]:
        """Build the bot's event input without making an HTTP request.

        The projection intentionally reuses the request handler's authoritative
        bootstrap builder so the map, hostile roster, monitoring-node state,
        and visibility rules stay identical to SSE/Web consumers.
        """
        handler = self._embedded_request_handler()
        (
            active_items,
            alerts,
            presence_alerts,
            state_event_seq,
            ready,
        ) = handler._cached_active_event_snapshot(self.store)
        if not ready:
            return {
                "bootstrap": {},
                "events": [],
                "state_event_seq": max(0, int(state_event_seq or 0)),
                "ready": False,
            }
        bootstrap = handler._event_bootstrap_payload(
            active_items,
            [*alerts, *presence_alerts],
        )
        monitoring_nodes = bootstrap.get("monitoring_nodes")
        if not isinstance(monitoring_nodes, list):
            monitoring_nodes = []
        current_monitoring_nodes = [
            dict(node) for node in monitoring_nodes if isinstance(node, dict)
        ]
        previous_monitoring_nodes = self._embedded_monitoring_nodes
        monitoring_node_changes = (
            _monitoring_node_changes(
                previous_monitoring_nodes,
                current_monitoring_nodes,
            )
            if previous_monitoring_nodes is not None
            else []
        )
        self._embedded_monitoring_nodes = current_monitoring_nodes
        bootstrap["monitoring_node_changes"] = monitoring_node_changes
        list_events = getattr(self.store, "list_intel_event_page", None)
        events: list[dict[str, Any]] = []
        if callable(list_events):
            try:
                events = list_events(
                    after_seq=max(0, int(after_seq or 0)),
                    since="",
                    limit=100,
                )
            except Exception:
                logger.exception("Embedded event page read failed")
        return {
            "bootstrap": bootstrap,
            "events": [item for item in events if isinstance(item, dict)],
            "state_event_seq": max(0, int(state_event_seq or 0)),
            "ready": True,
        }

    def _make_handler(self):
        class Handler(IntelRequestHandler):
            _seat_error_sample_lock = threading.Lock()
            _seat_error_next_sample: dict[str, float] = {}

        Handler.auth_service = self.auth_service
        Handler.seat_integration_token = self.seat_integration_token
        Handler.allow_alert_consumption = self.allow_alert_consumption
        return Handler


class IntelRequestHandler(AuthHttpMixin, BaseHTTPRequestHandler):
    """Request handler for the local intel service."""

    server_version = "EveSentryIntel/1.0"

    def handle_one_request(self) -> None:
        """Serve one request and emit one structured access-log record."""
        self._request_id = uuid.uuid4().hex
        self._response_status = None
        self._seat_error_context = None
        self._seat_integration_authenticated = False
        self._auth_principal = None
        started_at = time.perf_counter()
        try:
            super().handle_one_request()
        except Exception:
            if self._response_status is None:
                self._record_seat_failure("request_failed")
            raise
        finally:
            if getattr(self, "raw_requestline", b""):
                self._log_access_request(started_at)

    def parse_request(self) -> bool:
        """Adopt a safe upstream request ID after parsing request headers."""
        parsed = super().parse_request()
        peer = str(getattr(self, "client_address", ("",))[0]).strip()
        try:
            peer_is_loopback = ip_address(peer).is_loopback
        except ValueError:
            peer_is_loopback = False
        if parsed and peer_is_loopback:
            request_id = str(self.headers.get("X-Request-ID") or "").strip()
            if _REQUEST_ID_PATTERN.fullmatch(request_id):
                self._request_id = request_id
        return parsed

    def end_headers(self) -> None:
        self.send_header("X-Request-ID", self._request_id)
        self.send_header("Access-Control-Expose-Headers", "X-Request-ID")
        super().end_headers()

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """Capture response status; final logging happens after the response."""
        _ = size
        try:
            self._response_status = int(code)
        except (TypeError, ValueError):
            self._response_status = None

    def _log_access_request(self, started_at: float) -> None:
        duration_ms = max(0.0, (time.perf_counter() - started_at) * 1000.0)
        raw_path = str(getattr(self, "path", "") or "")
        try:
            path = urlparse(raw_path).path or "/"
        except ValueError:
            path = "/"
        path = path[:MAX_ACCESS_LOG_PATH_CHARS]
        record = {
            "event": "http_request",
            "request_id": self._request_id,
            "method": str(getattr(self, "command", "") or ""),
            "path": path,
            "status": self._response_status,
            "duration_ms": round(duration_ms, 3),
        }
        access_logger.info(
            json.dumps(record, ensure_ascii=True, separators=(",", ":"))
        )

    def _send_auth_exception(self, exc: Exception) -> None:
        if isinstance(exc, RequestBodyError):
            self._send_json({"error": str(exc)}, exc.status)
            return
        super()._send_auth_exception(exc)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path in {
            f"{API_V1_PREFIX}/esi/callback",
            f"{API_V1_PREFIX}/auth/esi/callback",
        }:
            self._handle_esi_callback()
            return
        if not self._authorize_request("GET", path):
            return
        if self._handle_auth_get(path):
            return
        if path.startswith(API_V1_PREFIX):
            self._handle_v1_get(parsed)
            return
        if path == "/api/health":
            self._send_json({"health": self._health_payload()})
            return
        if path == "/api/livez":
            self._send_json({"ok": True})
            return
        if path == "/api/readyz":
            payload = self._readiness_payload()
            status = (
                HTTPStatus.OK
                if payload["ok"]
                else HTTPStatus.SERVICE_UNAVAILABLE
            )
            self._send_json(payload, status)
            return
        if path == "/api/heartbeats":
            self._send_json(self._store().heartbeat_snapshot())
            return
        if path == "/api/config":
            config_store = self._config_store()
            if config_store is None:
                self._send_json({"error": "config not enabled"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json({"config": config_store.to_dict()})
            return
        if path == "/api/map/config":
            map_config_store = self._map_config_store()
            if map_config_store is None:
                self._send_json({"error": "map config not enabled"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json({"map": map_config_store.to_dict()})
            return
        if path == "/api/esi/status":
            self._send_json(self._esi_status_payload())
            return
        if path in {"/api/intel", "/api/systems"}:
            snapshot = self._store().snapshot()
            if path == "/api/systems":
                snapshot = {
                    "systems": snapshot["systems"],
                    "links": snapshot["links"],
                    "generated_at": snapshot["generated_at"],
                }
            self._send_json(snapshot)
            return
        if path.startswith("/api/characters/by-name/"):
            name = unquote(path[len("/api/characters/by-name/"):]).strip()
            self._send_optional_json(
                "character",
                self._store().character_by_name(name),
                "character not found or ESI not enabled",
            )
            return
        if path.startswith("/api/characters/"):
            try:
                character_id = self._parse_path_int(
                    path,
                    "/api/characters/",
                    "character_id",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_optional_json(
                "character",
                self._store().character_profile(character_id),
                "character not found or ESI not enabled",
            )
            return
        if path.startswith("/api/systems/by-name/"):
            name = unquote(path[len("/api/systems/by-name/"):]).strip()
            self._send_optional_json(
                "system",
                self._store().system_by_name(name),
                "system not found or ESI not enabled",
            )
            return
        if path.startswith("/api/systems/"):
            try:
                system_id = self._parse_path_int(
                    path,
                    "/api/systems/",
                    "system_id",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_optional_json(
                "system",
                self._store().system_profile(system_id),
                "system not found or ESI not enabled",
            )
            return
        if path.startswith("/api/kill-activity/character/"):
            try:
                character_id = self._parse_path_int(
                    path,
                    "/api/kill-activity/character/",
                    "character_id",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_optional_json(
                "activity",
                self._store().character_kill_activity(character_id),
                "character kill activity not found or killboard not enabled",
            )
            return
        if path.startswith("/api/kill-activity/system/"):
            try:
                system_id = self._parse_path_int(
                    path,
                    "/api/kill-activity/system/",
                    "system_id",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_optional_json(
                "activity",
                self._store().system_kill_activity(system_id),
                "system kill activity not found or killboard not enabled",
            )
            return
        if path.startswith("/api/kill-activity/corporation/"):
            try:
                corporation_id = self._parse_path_int(
                    path,
                    "/api/kill-activity/corporation/",
                    "corporation_id",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_optional_json(
                "activity",
                self._store().corporation_kill_activity(corporation_id),
                "corporation kill activity not found or killboard not enabled",
            )
            return
        if path.startswith("/api/kill-activity/alliance/"):
            try:
                alliance_id = self._parse_path_int(
                    path,
                    "/api/kill-activity/alliance/",
                    "alliance_id",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_optional_json(
                "activity",
                self._store().alliance_kill_activity(alliance_id),
                "alliance kill activity not found or killboard not enabled",
            )
            return
        if path.startswith("/api/intel/character/"):
            self._send_entity_intel(
                path,
                parsed.query,
                "/api/intel/character/",
                "character_id",
                self._store().character_intel,
            )
            return
        if path.startswith("/api/intel/system/"):
            self._send_entity_intel(
                path,
                parsed.query,
                "/api/intel/system/",
                "system_id",
                self._store().system_intel,
            )
            return
        if path.startswith("/api/intel/corporation/"):
            self._send_entity_intel(
                path,
                parsed.query,
                "/api/intel/corporation/",
                "corporation_id",
                self._store().corporation_intel,
            )
            return
        if path.startswith("/api/intel/alliance/"):
            self._send_entity_intel(
                path,
                parsed.query,
                "/api/intel/alliance/",
                "alliance_id",
                self._store().alliance_intel,
            )
            return
        if path == "/api/reports":
            query = parse_qs(parsed.query)
            try:
                limit = self._parse_optional_int(query.get("limit", [""])[0])
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            reports = self._store().list_reports(
                system=query.get("system", [""])[0],
                name=query.get("name", [""])[0],
                limit=DEFAULT_QUERY_LIMIT if limit is None else limit,
            )
            self._send_json({"reports": reports, "count": len(reports)})
            return
        if path == "/api/observations":
            query = parse_qs(parsed.query)
            try:
                limit = self._parse_optional_int(query.get("limit", [""])[0])
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            observations = self._store().list_observations(
                source=query.get("source", [""])[0],
                system=query.get("system", [""])[0],
                name=query.get("name", [""])[0],
                limit=DEFAULT_QUERY_LIMIT if limit is None else limit,
            )
            self._send_json(
                {"observations": observations, "count": len(observations)}
            )
            return
        if path == "/api/alerts":
            query = parse_qs(parsed.query)
            try:
                limit = self._parse_optional_int(query.get("limit", [""])[0])
                filters = self._parse_alert_filters(query)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            alerts = self._store().list_alerts(
                since=query.get("since", [""])[0],
                limit=DEFAULT_QUERY_LIMIT if limit is None else limit,
                **filters,
            )
            self._send_json({"alerts": alerts, "count": len(alerts)})
            return
        if path.startswith("/api/alerts/"):
            alert_id = unquote(path[len("/api/alerts/"):]).strip()
            detail = self._store().alert_detail(alert_id)
            if detail is None:
                self._send_json({"error": "alert not found"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json({"detail": detail})
            return
        if path == "/api/events":
            query = parse_qs(parsed.query)
            try:
                parsed_limit = self._parse_optional_int(query.get("limit", [""])[0])
                parsed_timeout = self._parse_optional_float_param(
                    query.get("timeout", [""])[0],
                    "timeout",
                )
                parsed_heartbeat = self._parse_optional_float_param(
                    query.get("heartbeat", [""])[0],
                    "heartbeat",
                )
                filters = self._parse_alert_filters(query)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            (
                since,
                resume_after_id,
                include_since,
                stream_cursor,
            ) = self._event_stream_cursor(query.get("since", [""])[0])
            self._stream_events(
                since=since,
                resume_after_id=resume_after_id,
                stream_cursor=stream_cursor,
                include_since=include_since,
                limit=50 if parsed_limit is None else parsed_limit,
                timeout_seconds=parsed_timeout,
                heartbeat_seconds=15.0 if parsed_heartbeat is None else parsed_heartbeat,
                **filters,
            )
            return
        self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if not self._authorize_request("POST", path):
            return
        if self._handle_auth_post(path):
            return
        if path.startswith(API_V1_PREFIX):
            self._handle_v1_post(path)
            return
        if path == "/api/channel-lines":
            try:
                result = self._add_channel_line(self._read_json())
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, _request_error_status(exc))
                return
            if not result.get("ignored"):
                _notify_event_streams()
            self._send_json(
                result,
                HTTPStatus.OK if result.get("ignored") else HTTPStatus.CREATED,
            )
            return
        if path == "/api/heartbeats":
            try:
                heartbeat = self._store().record_heartbeat(
                    self._attributed_heartbeat_payload(self._read_json())
                )
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, _request_error_status(exc))
                return
            _notify_event_streams()
            self._send_json({"ok": True, "heartbeat": heartbeat}, HTTPStatus.CREATED)
            return
        if path == "/api/map/refresh":
            map_config_store = self._map_config_store()
            if map_config_store and map_config_store.to_dict().get("monitoring_version"):
                self._send_json({"error": "use /api/v1/admin/map-settings"}, HTTPStatus.CONFLICT)
                return
            if map_config_store is None:
                self._send_json({"error": "map config not enabled"}, HTTPStatus.NOT_FOUND)
                return
            try:
                payload = self._read_optional_json()
                if payload:
                    map_config_store.update(payload)
                config = map_config_store.refresh_from_source(
                    resolver=getattr(self._store(), "_resolver", None)
                )
                systems, links = map_config_store.build_map(
                    resolver=getattr(self._store(), "_resolver", None),
                    refresh_if_needed=False,
                )
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, _request_error_status(exc))
                return
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)
                return

            install_scope(self._store(), map_config_store, map_data=(systems, links))
            self._send_json(
                {
                    "ok": True,
                    "map": config,
                    "counts": {
                        "systems": len(systems),
                        "links": len(links),
                    },
                }
            )
            return

        if path not in {"/api/intel", "/api/observations"}:
            self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            return

        try:
            payload = self._read_json()
            if path == "/api/observations":
                observation = self._store().add_observation(payload)
                _notify_event_streams()
                self._send_json(
                    {
                        "ok": True,
                        "observation": observation.to_dict(),
                        "alert": self._alert_for_observation(
                            observation.observation_id
                        ),
                    },
                    HTTPStatus.CREATED,
                )
                return

            report = self._store().add_report(
                system=str(payload.get("system", "")),
                names=payload.get("names", []),
                source=str(payload.get("source", "api")),
                confidence=payload.get("confidence"),
                note=str(payload.get("note", "")),
                seen_at=payload.get("seen_at"),
            )
            _notify_event_streams()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, _request_error_status(exc))
            return

        self._send_json(
            {
                "ok": True,
                "report": report.to_dict(),
                "observation": report.to_observation().to_dict(),
                "alert": self._alert_for_observation(report.report_id),
            },
            HTTPStatus.CREATED,
        )

    def do_PUT(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if not self._authorize_request("PUT", path):
            return
        if path.startswith(API_V1_PREFIX):
            self._handle_v1_put(path)
            return
        if path == "/api/map/config":
            map_config_store = self._map_config_store()
            if map_config_store and map_config_store.to_dict().get("monitoring_version"):
                self._send_json({"error": "use /api/v1/admin/map-settings"}, HTTPStatus.CONFLICT)
                return
            if map_config_store is None:
                self._send_json({"error": "map config not enabled"}, HTTPStatus.NOT_FOUND)
                return

            try:
                payload = self._read_json()
                config = map_config_store.update(payload)
                systems, links = map_config_store.build_map(
                    resolver=getattr(self._store(), "_resolver", None),
                    refresh_if_needed=config.get("source") in {"sde", "esi"},
                )
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, _request_error_status(exc))
                return

            install_scope(self._store(), map_config_store, map_data=(systems, links))
            self._send_json(
                {
                    "ok": True,
                    "map": map_config_store.to_dict(),
                    "counts": {
                        "systems": len(systems),
                        "links": len(links),
                    },
                }
            )
            return

        if path != "/api/config":
            self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            return

        config_store = self._config_store()
        if config_store is None:
            self._send_json({"error": "config not enabled"}, HTTPStatus.NOT_FOUND)
            return

        try:
            payload = self._read_json()
            config = config_store.update(payload)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, _request_error_status(exc))
            return

        self._store().set_scorer(config.build_scorer())
        self._invalidate_identity_cache()
        self._send_json({"ok": True, "config": config.to_dict()})

    def do_DELETE(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if not self._authorize_request("DELETE", path):
            return
        if path.startswith(f"{API_V1_PREFIX}/integrations/seat/keys/"):
            # Seat integration DELETE requests are authenticated by the
            # service token above, not by a browser/API-key principal.  Route
            # them before the legacy auth DELETE handler, which requires
            # ``_auth_principal`` and would otherwise raise a 401/502.
            self._handle_seat_integration_key_revoke(path)
            return
        if self._handle_auth_delete(path):
            return
        if path.startswith(f"{API_V1_PREFIX}/reports/"):
            report_id = unquote(path[len(f"{API_V1_PREFIX}/reports/"):]).strip()
            if not self._store().delete_report(report_id):
                self._send_json({"error": "report not found"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json({"ok": True, "id": report_id})
            return
        prefix = "/api/intel/"
        if not path.startswith(prefix):
            self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            return

        report_id = unquote(path[len(prefix):]).strip()
        if not self._store().delete_report(report_id):
            self._send_json({"error": "report not found"}, HTTPStatus.NOT_FOUND)
            return
        self._send_json({"ok": True, "id": report_id})

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_common_headers(content_type=None, content_length=0)
        self.send_header(
            "Access-Control-Allow-Methods",
            "GET, POST, PUT, DELETE, OPTIONS",
        )
        self.send_header(
            "Access-Control-Allow-Headers",
            "Authorization, Content-Type, X-CSRF-Token, Last-Event-ID",
        )
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        logger.debug("intel-server: " + format, *args)

    def _handle_v1_get(self, parsed) -> None:
        path = parsed.path
        if path == f"{API_V1_PREFIX}/integrations/seat/auth-check":
            self._send_json({"ok": True})
            return
        if path == f"{API_V1_PREFIX}/integrations/seat/alert-consumption":
            self._handle_seat_alert_consumption_get()
            return
        if path == f"{API_V1_PREFIX}/integrations/seat/monitor-contributions":
            self._handle_seat_monitor_contributions_get(parsed.query)
            return
        if path == f"{API_V1_PREFIX}/integrations/seat/client-usage":
            self._handle_seat_client_usage_get(parsed.query)
            return
        if path == f"{API_V1_PREFIX}/admin/map-settings":
            sync_catalogue_scope(self._store(), self._map_config_store())
            handle_settings(self)
            return
        if path.startswith(f"{API_V1_PREFIX}/ocr/query/"):
            query_id = unquote(path[len(f"{API_V1_PREFIX}/ocr/query/"):]).strip()
            status = _ocr_query_status(query_id, self._store())
            if status is None:
                self._send_json({"error": "OCR query not found"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json(status)
            return
        if path == f"{API_V1_PREFIX}/bootstrap":
            self._send_json({"bootstrap": self._bootstrap_payload()})
            return
        if path == f"{API_V1_PREFIX}/map":
            if parse_qs(parsed.query).get("view") == ["topology"]:
                sync_catalogue_scope(self._store(), self._map_config_store())
                self._send_json({"map": static_topology(self._map_config_store())})
            else:
                self._send_json({"map": self._map_snapshot_payload()})
            return
        if path == f"{API_V1_PREFIX}/map/neighborhood":
            query = parse_qs(parsed.query)
            try:
                hops = self._parse_optional_int_param(
                    query.get("hops", [""])[0],
                    "hops",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            system_names = _split_query_values(query.get("systems", []))
            system_ids = _split_query_values(query.get("system_ids", []))
            self._send_json(
                {
                    "map": self._map_neighborhood_payload(
                        system_names=system_names,
                        system_ids=system_ids,
                        hops=3 if hops is None else hops,
                    )
                }
            )
            return
        if path == f"{API_V1_PREFIX}/clients":
            self._send_json({"clients": self._store().heartbeat_snapshot()})
            return
        if path == f"{API_V1_PREFIX}/active-intel":
            self._send_active_intel(parsed.query)
            return
        if path == f"{API_V1_PREFIX}/alert-history":
            self._send_alert_history(parsed.query)
            return
        if path == f"{API_V1_PREFIX}/hostile-waves":
            self._send_hostile_waves(parsed.query)
            return
        if path == f"{API_V1_PREFIX}/integrations/hostile-systems":
            self._send_hostile_systems()
            return
        if path == f"{API_V1_PREFIX}/config":
            config_store = self._config_store()
            if config_store is None:
                self._send_json({"error": "config not enabled"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json({"config": config_store.to_dict()})
            return
        if path == f"{API_V1_PREFIX}/esi/status":
            self._send_json(self._esi_status_payload())
            return
        if path == f"{API_V1_PREFIX}/esi/login":
            esi_login = self._esi_login()
            if esi_login is None or not hasattr(esi_login, "snapshot"):
                self._send_json({"error": "ESI login not configured"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json({"login": esi_login.snapshot()})
            return
        if path == f"{API_V1_PREFIX}/esi/session":
            query = parse_qs(parsed.query)
            try:
                include_location = self._parse_optional_bool_default(
                    query.get("location", [""])[0], True, "location"
                )
                include_contacts = self._parse_optional_bool_default(
                    query.get("contacts", [""])[0], True, "contacts"
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_esi_snapshot(include_location, include_contacts)
            return
        if path.startswith(f"{API_V1_PREFIX}/characters/by-name/"):
            name = unquote(path[len(f"{API_V1_PREFIX}/characters/by-name/"):]).strip()
            self._send_optional_json(
                "character",
                self._store().character_by_name(name),
                "character not found or ESI not enabled",
            )
            return
        if path.startswith(f"{API_V1_PREFIX}/characters/"):
            try:
                character_id = self._parse_path_int(
                    path,
                    f"{API_V1_PREFIX}/characters/",
                    "character_id",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_optional_json(
                "character",
                self._store().character_profile(character_id),
                "character not found or ESI not enabled",
            )
            return
        if path == f"{API_V1_PREFIX}/systems":
            self._send_json({"map": self._map_snapshot_payload()})
            return
        if path.startswith(f"{API_V1_PREFIX}/systems/by-name/"):
            name = unquote(path[len(f"{API_V1_PREFIX}/systems/by-name/"):]).strip()
            self._send_optional_json(
                "system",
                self._store().system_by_name(name),
                "system not found or ESI not enabled",
            )
            return
        if path.startswith(f"{API_V1_PREFIX}/systems/"):
            try:
                system_id = self._parse_path_int(
                    path,
                    f"{API_V1_PREFIX}/systems/",
                    "system_id",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_optional_json(
                "system",
                self._store().system_profile(system_id),
                "system not found or ESI not enabled",
            )
            return
        if path.startswith(f"{API_V1_PREFIX}/map/systems/"):
            try:
                system_id = self._parse_path_int(
                    path,
                    f"{API_V1_PREFIX}/map/systems/",
                    "system_id",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            payload = self._map_system_payload(system_id)
            if payload is None:
                self._send_json({"error": "system not found"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json({"system": payload})
            return
        if path.startswith(f"{API_V1_PREFIX}/kill-activity/character/"):
            try:
                character_id = self._parse_path_int(
                    path,
                    f"{API_V1_PREFIX}/kill-activity/character/",
                    "character_id",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_optional_json(
                "activity",
                self._store().character_kill_activity(character_id),
                "character kill activity not found or killboard not enabled",
            )
            return
        if path.startswith(f"{API_V1_PREFIX}/kill-activity/system/"):
            try:
                system_id = self._parse_path_int(
                    path,
                    f"{API_V1_PREFIX}/kill-activity/system/",
                    "system_id",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_optional_json(
                "activity",
                self._store().system_kill_activity(system_id),
                "system kill activity not found or killboard not enabled",
            )
            return
        if path.startswith(f"{API_V1_PREFIX}/kill-activity/corporation/"):
            try:
                corporation_id = self._parse_path_int(
                    path,
                    f"{API_V1_PREFIX}/kill-activity/corporation/",
                    "corporation_id",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_optional_json(
                "activity",
                self._store().corporation_kill_activity(corporation_id),
                "corporation kill activity not found or killboard not enabled",
            )
            return
        if path.startswith(f"{API_V1_PREFIX}/kill-activity/alliance/"):
            try:
                alliance_id = self._parse_path_int(
                    path,
                    f"{API_V1_PREFIX}/kill-activity/alliance/",
                    "alliance_id",
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_optional_json(
                "activity",
                self._store().alliance_kill_activity(alliance_id),
                "alliance kill activity not found or killboard not enabled",
            )
            return
        if path == f"{API_V1_PREFIX}/reports":
            self._send_report_list(parsed.query)
            return
        if path == f"{API_V1_PREFIX}/observations":
            self._send_observation_list(parsed.query)
            return
        if path == f"{API_V1_PREFIX}/alerts":
            self._send_alert_list(parsed.query, active_only=True)
            return
        if path.startswith(f"{API_V1_PREFIX}/alerts/"):
            alert_id = unquote(path[len(f"{API_V1_PREFIX}/alerts/"):]).strip()
            detail = self._store().alert_detail(alert_id)
            if detail is None:
                self._send_json({"error": "alert not found"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json({"detail": detail})
            return
        if path == f"{API_V1_PREFIX}/events":
            query = parse_qs(parsed.query)
            try:
                parsed_limit = self._parse_optional_int(query.get("limit", [""])[0])
                parsed_timeout = self._parse_optional_float_param(
                    query.get("timeout", [""])[0],
                    "timeout",
                )
                parsed_heartbeat = self._parse_optional_float_param(
                    query.get("heartbeat", [""])[0],
                    "heartbeat",
                )
                include_bootstrap = self._parse_optional_bool_default(
                    query.get("bootstrap", [""])[0],
                    False,
                    "bootstrap",
                )
                filters = self._parse_alert_filters(query)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            (
                since,
                resume_after_id,
                include_since,
                stream_cursor,
            ) = self._event_stream_cursor(query.get("since", [""])[0])
            self._stream_events(
                since=since,
                resume_after_id=resume_after_id,
                stream_cursor=stream_cursor,
                include_since=include_since,
                limit=50 if parsed_limit is None else parsed_limit,
                timeout_seconds=30.0 if parsed_timeout is None else parsed_timeout,
                heartbeat_seconds=15.0 if parsed_heartbeat is None else parsed_heartbeat,
                active_only=True,
                include_bootstrap=include_bootstrap,
                **filters,
            )
            return
        self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def _handle_v1_post(self, path: str) -> None:
        if path == f"{API_V1_PREFIX}/me/combat-analysis":
            from app.server.combat_analysis_http import handle_combat_analysis

            handle_combat_analysis(self)
            return
        if path == f"{API_V1_PREFIX}/esi/login":
            esi_login = self._esi_login()
            if esi_login is None or not hasattr(esi_login, "start"):
                self._send_json({"error": "ESI login not configured"}, HTTPStatus.NOT_FOUND)
                return
            try:
                login = esi_login.start()
            except Exception as exc:
                self._send_json({"error": f"ESI login unavailable: {exc}"}, HTTPStatus.BAD_GATEWAY)
                return
            self._send_json({"ok": True, "login": login})
            return
        if path == f"{API_V1_PREFIX}/integrations/seat/keys":
            self._handle_seat_integration_key_create()
            return
        if path == f"{API_V1_PREFIX}/channel-lines":
            try:
                result = self._add_channel_line(self._read_json())
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, _request_error_status(exc))
                return
            if not result.get("ignored"):
                _notify_event_streams()
            self._send_json(
                result,
                HTTPStatus.OK if result.get("ignored") else HTTPStatus.CREATED,
            )
            return
        if path == f"{API_V1_PREFIX}/ocr/query":
            try:
                payload = self._read_optional_json() or {}
                result = _create_ocr_query_from_payload(self._store(), payload)
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, _request_error_status(exc))
                return
            self._send_json(result, HTTPStatus.ACCEPTED)
            return
        if path == f"{API_V1_PREFIX}/ocr/snapshot":
            try:
                store = self._store()
                payload = self._attributed_ocr_payload(self._read_json())
                result = store.record_ocr_snapshot(payload)
                store.refresh_detector_heartbeat(payload.get("client_id"))
                _complete_ocr_query(
                    str(payload.get("query_id") or ""),
                    str(payload.get("client_id") or ""),
                    payload,
                    result,
                    store,
                )
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, _request_error_status(exc))
                return
            # OCR snapshots can create or clear authoritative hostile state.
            # Wake same-process consumers (including the embedded QQ bot) as
            # well as SSE clients so transient alert.entered/alert.cleared
            # transitions are not left waiting for the next heartbeat.
            _notify_state_consumers(store)
            status = HTTPStatus.CREATED if result.get("created") else HTTPStatus.OK
            self._send_json(result, status)
            return
        if path == f"{API_V1_PREFIX}/hostile-presence":
            try:
                store = self._store()
                payload = self._attributed_presence_payload(self._read_json())
                presence_before = _presence_state_fingerprint(store, payload)
                result = store.record_hostile_presence(payload)
                store.refresh_detector_heartbeat(payload.get("client_id"))
                presence_after = _presence_state_fingerprint(store, payload)
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, _request_error_status(exc))
                return
            presence_changed = (
                presence_before != presence_after
                or bool(result.get("expired"))
                or bool(result.get("scope_expired"))
            )
            if (result.get("accepted", True) or result.get("scope_expired")) and presence_changed:
                _notify_state_consumers(store)
            status = HTTPStatus.CREATED if result.get("created") else HTTPStatus.OK
            self._send_json(result, status)
            return
        if path == f"{API_V1_PREFIX}/clients/heartbeats":
            try:
                payload = self._attributed_heartbeat_payload(self._read_json())
                store = self._store()
                nodes_before = _monitoring_snapshot_version(store)
                presence_changed = False
                for presence_payload in _presence_payloads_from_heartbeat(payload):
                    presence_before = _presence_state_fingerprint(store, presence_payload)
                    presence_result = store.record_hostile_presence(presence_payload)
                    presence_after = _presence_state_fingerprint(store, presence_payload)
                    presence_changed = presence_changed or (
                        presence_before != presence_after
                        or bool(presence_result.get("expired"))
                        or bool(presence_result.get("scope_expired"))
                    )
                heartbeat = store.record_heartbeat(payload)
                nodes_after = _monitoring_snapshot_version(store)
                commands = _claim_ocr_query_commands(payload.get("client_id"))
                if prefix := self._local_client_source_prefix():
                    for command in commands:
                        command["target_client_id"] = command["target_client_id"].removeprefix(prefix)
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, _request_error_status(exc))
                return
            if presence_changed or nodes_before != nodes_after:
                _notify_state_consumers(store)
            self._send_json(
                {"ok": True, "heartbeat": heartbeat, "commands": commands,
                 "monitoring_scope": current_scope(store).to_dict()},
                HTTPStatus.CREATED,
            )
            return
        if path in {
            f"{API_V1_PREFIX}/client/identity-check",
            f"{API_V1_PREFIX}/client/identity-checks",
        }:
            # EVE identity risk control was retired.  Older clients may still
            # send this request before starting their monitor; acknowledge it
            # without reading EVE data or creating an identity job so the
            # compatibility call cannot block normal monitoring.
            self._read_optional_json()
            self._send_json(
                {
                    "identity": {
                        "verified": True,
                        "permanent": True,
                        "pending": False,
                        "accepted": True,
                        "status": "retired",
                        "characters": [],
                    }
                },
                HTTPStatus.OK,
            )
            return
        if path in {f"{API_V1_PREFIX}/reports", f"{API_V1_PREFIX}/observations"}:
            self._handle_v1_ingest(path)
            return
        self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def _handle_seat_integration_key_create(self) -> None:
        """Persist a key projection supplied by the SeAT service."""
        try:
            payload = self._read_json()
            operation_id = str(payload.get("operation_id") or "").strip()
            key_id = str(payload.get("key_id") or "").strip()
            account_id = str(payload.get("account_id") or "").strip()
            if self._seat_integration_authenticated and self._seat_error_context:
                self._seat_error_context.key_id = key_id if 0 < len(key_id) <= 128 else None
                self._seat_error_context.account_id = account_id if 0 < len(account_id) <= 128 else None
            protocol_version = payload.get("protocol_version")
            if not operation_id or len(operation_id) > 128:
                raise SeatIntegrationError(
                    "operation_id must be a non-empty UUID",
                    "invalid_operation_id",
                )
            try:
                uuid.UUID(operation_id)
            except (ValueError, AttributeError):
                raise SeatIntegrationError(
                    "operation_id must be a valid UUID",
                    "invalid_operation_id",
                ) from None
            if not key_id or len(key_id) > 128:
                raise SeatIntegrationError(
                    "key_id must be a non-empty UUID or Seat key ID",
                    "invalid_key_id",
                )
            if not account_id or len(account_id) > 128:
                raise SeatIntegrationError(
                    "account_id must be a non-empty UUID",
                    "invalid_account_id",
                )
            try:
                uuid.UUID(account_id)
            except (ValueError, AttributeError):
                raise SeatIntegrationError(
                    "account_id must be a valid UUID",
                    "invalid_account_id",
                ) from None
            name = str(payload.get("name") or "").strip()
            if not name or len(name) > 80:
                raise SeatIntegrationError(
                    "name must contain 1 to 80 characters",
                    "invalid_name",
                )
            raw_permissions = payload.get("permissions")
            if not isinstance(raw_permissions, list) or not raw_permissions:
                raise SeatIntegrationError(
                    "permissions must be a non-empty array",
                    "invalid_permissions",
                )
            permissions: list[str] = []
            seen_permissions: set[str] = set()
            for value in raw_permissions:
                permission = str(value or "").strip()
                if not permission or len(permission) > 80:
                    raise SeatIntegrationError(
                        "permissions must contain non-empty strings up to 80 characters",
                        "invalid_permissions",
                    )
                if permission.casefold() not in seen_permissions:
                    seen_permissions.add(permission.casefold())
                    permissions.append(permission)
            if len(permissions) > 32:
                raise SeatIntegrationError(
                    "permissions must contain at most 32 values",
                    "invalid_permissions",
                )
            if any(
                permission.casefold() not in {"monitor", "alert"}
                for permission in permissions
            ):
                raise SeatIntegrationError(
                    "permissions must be monitor or alert",
                    "invalid_permissions",
                )
            if isinstance(protocol_version, bool) or protocol_version != 1:
                raise SeatIntegrationError(
                    "protocol_version must be 1",
                    "invalid_protocol_version",
                )
            key_prefix = str(payload.get("key_prefix") or "").strip()
            if not key_prefix or len(key_prefix) > 32:
                raise SeatIntegrationError(
                    "key_prefix must contain 1 to 32 characters",
                    "invalid_key_prefix",
                )
            key_hash = str(payload.get("key_hash") or "").strip().lower()
            if not re.fullmatch(r"[0-9a-f]{64}", key_hash):
                raise SeatIntegrationError(
                    "key_hash must be a SHA-256 hex digest",
                    "invalid_key_hash",
                )
            request_payload = {
                "operation_id": operation_id,
                "key_id": key_id,
                "account_id": account_id,
                "name": name,
                "key_prefix": key_prefix,
                "key_hash": key_hash,
                "permissions": permissions,
                "protocol_version": 1,
            }
            request_hash = hashlib.sha256(
                json.dumps(
                    request_payload,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            now = utc_now_iso()
            repository = self._seat_integration_repository()
            result = repository.create_seat_integration_key(
                {
                    "key_id": key_id,
                    "account_id": account_id,
                    "name": name,
                    "key_prefix": key_prefix,
                    "key_hash": key_hash,
                    "permissions_json": json.dumps(
                        permissions,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    "protocol_version": 1,
                    "status": "active",
                    "created_at": now,
                    "revoked_at": "",
                    "revoked_reason": "",
                },
                operation_id,
                request_hash,
                self._seat_integration_audit(
                    "seat_key.created",
                    key_id,
                    {
                        "operation_id": operation_id,
                        "account_id": account_id,
                        "name": name,
                        "key_prefix": key_prefix,
                        "permissions": permissions,
                        "protocol_version": 1,
                    },
                ),
            )
            if result.get("idempotency_conflict"):
                raise SeatIntegrationError(
                    "operation_id was already used for a different request",
                    "operation_conflict",
                    HTTPStatus.CONFLICT,
                )
            key = result.get("key")
            if not isinstance(key, dict):
                raise SeatIntegrationError(
                    "Seat integration key could not be persisted",
                    "integration_storage_error",
                    HTTPStatus.SERVICE_UNAVAILABLE,
                )
        except SeatIntegrationError as exc:
            self._send_json(
                {"error": str(exc), "code": exc.code},
                exc.status,
            )
            return
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(
                {"error": str(exc), "code": "invalid_request"},
                _request_error_status(exc),
            )
            return
        except Exception:
            logger.exception("Seat integration key creation failed")
            self._send_json(
                {
                    "error": "Seat integration storage is unavailable",
                    "code": "integration_storage_error",
                },
                HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return

        response = {
            "key_id": str(key.get("key_id") or ""),
            "version": int(key.get("protocol_version") or 1),
            "status": str(key.get("status") or "active"),
            "permissions": list(key.get("permissions") or []),
            "created_at": str(key.get("created_at") or ""),
        }
        response["idempotent_replay"] = not bool(result.get("created"))
        self._send_json(
            response,
            HTTPStatus.CREATED if result.get("created") else HTTPStatus.OK,
        )

    def _handle_seat_integration_key_revoke(self, path: str) -> None:
        prefix = f"{API_V1_PREFIX}/integrations/seat/keys/"
        key_id = unquote(path[len(prefix):]).strip("/")
        if not key_id or "/" in key_id:
            self._send_json(
                {"error": "Seat integration key not found", "code": "seat_key_not_found"},
                HTTPStatus.NOT_FOUND,
            )
            return
        if self._seat_integration_authenticated and self._seat_error_context and len(key_id) <= 128:
            self._seat_error_context.key_id = key_id
        try:
            repository = self._seat_integration_repository()
            result = repository.revoke_seat_integration_key(
                key_id,
                utc_now_iso(),
                "revoked by Seat integration",
                self._seat_integration_audit(
                    "seat_key.revoked",
                    key_id,
                    {"reason": "revoked by Seat integration"},
                ),
            )
        except SeatIntegrationError as exc:
            self._send_json(
                {"error": str(exc), "code": exc.code},
                exc.status,
            )
            return
        except Exception:
            logger.exception("Seat integration key revoke failed")
            self._send_json(
                {
                    "error": "Seat integration storage is unavailable",
                    "code": "integration_storage_error",
                },
                HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return
        if result is None:
            self._send_json(
                {"error": "Seat integration key not found", "code": "seat_key_not_found"},
                HTTPStatus.NOT_FOUND,
            )
            return
        if result.get("changed"):
            service = self._auth_service()
            notify = getattr(service, "notify_external_authorization_changed", None)
            if callable(notify):
                notify()
        self._send_json(
            {
                "key_id": key_id,
                "status": str(result.get("status") or "revoked"),
                "revoked": True,
                "revoked_at": str(result.get("revoked_at") or ""),
            }
        )

    def _seat_consumption_enabled(self) -> bool:
        default = bool(getattr(type(self), "allow_alert_consumption", False))
        try:
            enabled = self._seat_billing_repository().alert_consumption_enabled(default)
        except Exception:
            logger.exception("Seat alert consumption setting read failed")
            self._send_json(
                {
                    "error": "Seat billing storage is unavailable",
                    "code": "billing_storage_error",
                },
                HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return False
        if enabled:
            return True
        self._send_json(
            {
                "error": "Seat alert consumption is disabled",
                "code": "alert_consumption_disabled",
                "protocol_version": SEAT_BILLING_PROTOCOL_VERSION,
            },
            HTTPStatus.SERVICE_UNAVAILABLE,
        )
        return False

    def _handle_seat_alert_consumption_get(self) -> None:
        try:
            enabled = self._seat_billing_repository().alert_consumption_enabled(
                bool(getattr(type(self), "allow_alert_consumption", False))
            )
        except Exception:
            logger.exception("Seat alert consumption setting read failed")
            self._send_json(
                {
                    "error": "Seat billing storage is unavailable",
                    "code": "billing_storage_error",
                },
                HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return
        self._send_json(
            {
                "enabled": enabled,
                "protocol_version": SEAT_BILLING_PROTOCOL_VERSION,
            }
        )

    def _handle_seat_alert_consumption_put(self) -> None:
        try:
            payload = self._read_json()
            enabled = payload.get("enabled")
            if not isinstance(enabled, bool):
                raise SeatIntegrationError("enabled must be a boolean", "invalid_enabled")
            result = self._seat_billing_repository().set_alert_consumption_enabled(
                enabled,
                updated_by="seat-integration",
            )
        except SeatIntegrationError as exc:
            self._send_json({"error": str(exc), "code": exc.code}, exc.status)
            return
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc), "code": "invalid_request"}, _request_error_status(exc))
            return
        except Exception:
            logger.exception("Seat alert consumption setting update failed")
            self._send_json(
                {
                    "error": "Seat billing storage is unavailable",
                    "code": "billing_storage_error",
                },
                HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return
        self._send_json(
            {
                "enabled": bool(result["enabled"]),
                "updated_at": result["updated_at"],
                "protocol_version": SEAT_BILLING_PROTOCOL_VERSION,
            }
        )

    def _handle_seat_monitor_contributions_get(self, query_string: str) -> None:
        """Export server-confirmed primary monitoring intervals to Seat."""
        try:
            query = parse_qs(query_string)
            limit = self._parse_optional_int(query.get("limit", [""])[0]) or 100
            result = self._seat_billing_repository().list_monitor_contributions(
                after=str(query.get("after", [""])[0] or "").strip(),
                limit=limit,
            )
        except SeatBillingError as exc:
            self._send_json({"error": str(exc), "code": exc.code}, exc.status)
            return
        except Exception:
            logger.exception("Seat monitor contribution page failed")
            self._send_json(
                {
                    "error": "Seat billing storage is unavailable",
                    "code": "billing_storage_error",
                },
                HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return
        self._send_json(result)

    def _handle_seat_admin_usage(self) -> None:
        try:
            usage = self._seat_billing_repository().recent_admin_usage()
            if usage:
                names = system_names_for_ids(
                    self._store(), self._map_config_store(), {row["system_id"] for row in usage},
                )
                for row in usage:
                    row["system_name"] = names.get(row["system_id"])
        except SeatIntegrationError as exc:
            self._send_auth_json({"error": str(exc), "code": exc.code}, exc.status)
            return
        except Exception:
            logger.exception("Seat admin usage read failed")
            self._send_auth_json(
                {"error": "Seat billing storage is unavailable", "code": "billing_storage_error"},
                HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return
        self._send_auth_json({"usage": usage})

    def _handle_seat_client_usage_get(self, query_string: str) -> None:
        """Export authenticated client online intervals to Seat."""
        try:
            query = parse_qs(query_string)
            limit = self._parse_optional_int(query.get("limit", [""])[0]) or 100
            result = self._seat_billing_repository().list_client_usage(
                after=str(query.get("after", [""])[0] or "").strip(),
                limit=limit,
            )
        except SeatBillingError as exc:
            self._send_json({"error": str(exc), "code": exc.code}, exc.status)
            return
        except Exception:
            logger.exception("Seat client usage page failed")
            self._send_json(
                {"error": "Seat billing storage is unavailable", "code": "billing_storage_error"},
                HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return
        self._send_json(result)

    @staticmethod
    def _positive_int(value: Any, field: str) -> int:
        if isinstance(value, bool):
            raise SeatIntegrationError(f"{field} must be a positive integer", f"invalid_{field}")
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise SeatIntegrationError(f"{field} must be a positive integer", f"invalid_{field}") from None
        if number <= 0:
            raise SeatIntegrationError(f"{field} must be a positive integer", f"invalid_{field}")
        return number

    @staticmethod
    def _parse_iso_timestamp(value: str) -> datetime | None:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)

    def _seat_billing_repository(self) -> SeatBillingRepository:
        connect = getattr(self._store(), "_connect", None)
        if not callable(connect):
            raise SeatIntegrationError(
                "Seat billing requires SQL-backed storage",
                "billing_storage_unavailable",
                HTTPStatus.SERVICE_UNAVAILABLE,
            )
        return SeatBillingRepository(connect)

    def _seat_integration_repository(self) -> Any:
        service = self._auth_service()
        repository = getattr(service, "repository", None)
        if repository is not None:
            return repository
        connect = getattr(self._store(), "_connect", None)
        if not callable(connect):
            raise SeatIntegrationError(
                "Seat integration requires SQL-backed storage",
                "integration_storage_unavailable",
                HTTPStatus.SERVICE_UNAVAILABLE,
            )
        from app.server.auth_store import AuthRepository

        return AuthRepository(connect)

    def _seat_integration_audit(
        self,
        action: str,
        key_id: str,
        details: dict[str, Any],
    ) -> dict[str, Any]:
        audit_details = {
            "integration": "seat",
            "caller_ip": self._login_client_ip(),
            "request_id": str(getattr(self, "_request_id", "") or ""),
            **details,
        }
        return {
            "audit_id": uuid.uuid4().hex,
            "actor_user_id": "seat-integration",
            "target_user_id": str(key_id),
            "action": action,
            "details": audit_details,
            "created_at": utc_now_iso(),
        }

    def _attributed_heartbeat_payload(
        self,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Replace client-supplied heartbeat trust fields with request state."""
        service = self._auth_service()
        principal = self._auth_principal
        valid_monitor_principal = bool(
            principal is not None
            and principal.auth_type == "api_key"
            and (
                principal.api_key_type in {"desktop", LOCAL_CLIENT_KEY_TYPE}
                or (principal.is_seat and "monitor" in principal.permissions)
            )
        )
        if service is not None and service.enforce_requests and not valid_monitor_principal:
            raise RequestBodyError(
                "desktop API key is required",
                HTTPStatus.FORBIDDEN,
            )
        attributed = self._scoped_local_client_payload(payload)
        attributed["user_id"] = principal.user_id if principal is not None else ""
        attributed["api_key_id"] = (
            principal.api_key_id if principal is not None else ""
        )
        attributed["remote_ip"] = self._login_client_ip()
        attributed["seen_at"] = utc_now_iso()
        attributed["server_received_at"] = attributed["seen_at"]
        attributed["seat_account_id"] = (
            principal.account_id if principal is not None and principal.is_seat else ""
        )
        attributed["seat_key_id"] = (
            principal.api_key_id if principal is not None and principal.is_seat else ""
        )
        attributed["_server_seat_enabled_at"] = principal.seat_enabled_at if principal else ""
        return attributed

    def _attributed_presence_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Attach server-owned identity and receipt time to direct Presence uploads."""
        attributed = self._scoped_local_client_payload(payload)
        principal = self._auth_principal
        received_at = utc_now_iso()
        attributed["server_received_at"] = received_at
        attributed["seat_account_id"] = (
            principal.account_id if principal is not None and principal.is_seat else ""
        )
        attributed["seat_key_id"] = (
            principal.api_key_id if principal is not None and principal.is_seat else ""
        )
        attributed["_server_seat_enabled_at"] = principal.seat_enabled_at if principal else ""
        return attributed

    def _attributed_ocr_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Attach the authenticated source scope to detector OCR uploads."""
        attributed = self._scoped_local_client_payload(payload)
        principal = self._auth_principal
        attributed["seat_account_id"] = (
            principal.account_id if principal is not None and principal.is_seat else ""
        )
        attributed["seat_key_id"] = (
            principal.api_key_id if principal is not None and principal.is_seat else ""
        )
        return attributed

    def _local_client_source_prefix(self) -> str:
        principal = self._auth_principal
        if getattr(principal, "api_key_type", "") != LOCAL_CLIENT_KEY_TYPE:
            return ""
        return local_client_source_prefix(principal.user_id)

    def _scoped_local_client_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Keep raw client IDs reusable between independent local accounts."""
        attributed = dict(payload)
        prefix = self._local_client_source_prefix()
        if not prefix:
            return attributed
        client_id = str(payload.get("client_id") or "").strip()
        if client_id:
            attributed["client_id"] = prefix + client_id
        details = payload.get("details")
        if isinstance(details, dict) and isinstance(details.get("targets"), list):
            targets = []
            for target in details["targets"]:
                if isinstance(target, dict):
                    target_id = str(target.get("client_id") or "").strip()
                    if target_id:
                        target = {**target, "client_id": prefix + target_id}
                targets.append(target)
            attributed["details"] = {**details, "targets": targets}
        return attributed

    def _handle_v1_put(self, path: str) -> None:
        if path == f"{API_V1_PREFIX}/integrations/seat/account-nicknames":
            self._handle_seat_account_nicknames()
            return
        if path == f"{API_V1_PREFIX}/integrations/seat/alert-consumption":
            self._handle_seat_alert_consumption_put()
            return
        if path == f"{API_V1_PREFIX}/admin/map-settings":
            handle_settings(self, save=True)
            return
        if path != f"{API_V1_PREFIX}/config":
            self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            return
        config_store = self._config_store()
        if config_store is None:
            self._send_json({"error": "config not enabled"}, HTTPStatus.NOT_FOUND)
            return
        try:
            payload = self._read_json()
            config = config_store.update(payload)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, _request_error_status(exc))
            return
        self._store().set_scorer(config.build_scorer())
        self._invalidate_identity_cache()
        self._send_json({"ok": True, "config": config.to_dict()})

    def _handle_v1_ingest(self, path: str) -> None:
        try:
            payload = self._read_json()
            if path.endswith("/observations"):
                observation = self._store().add_observation(payload)
                _notify_event_streams()
                self._send_json(
                    {
                        "ok": True,
                        "observation": observation.to_dict(),
                        "alert": self._alert_for_observation(
                            observation.observation_id
                        ),
                    },
                    HTTPStatus.CREATED,
                )
                return
            report = self._store().add_report(
                system=str(payload.get("system", "")),
                names=payload.get("names", []),
                source=str(payload.get("source", "api")),
                confidence=payload.get("confidence"),
                note=str(payload.get("note", "")),
                seen_at=payload.get("seen_at"),
            )
            _notify_event_streams()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, _request_error_status(exc))
            return
        self._send_json(
            {
                "ok": True,
                "report": report.to_dict(),
                "observation": report.to_observation().to_dict(),
                "alert": self._alert_for_observation(report.report_id),
            },
            HTTPStatus.CREATED,
        )

    def _bootstrap_payload(self) -> dict[str, Any]:
        sync_catalogue_scope(self._store(), self._map_config_store())
        snapshot = self._runtime_snapshot()
        clients = self._store().heartbeat_snapshot()
        monitoring_nodes = _monitoring_target_state(clients)
        return {
            "schema_version": "intel_bootstrap.v1",
            "state_source": "system_current_state" if callable(getattr(self._store(), "read_active_event_snapshot", None)) else "legacy",
            "generated_at": snapshot.get("generated_at", ""),
            "map": self._map_snapshot_from_snapshot(snapshot),
            "reports": snapshot.get("reports", []),
            "observations": snapshot.get("observations", []),
            "alerts": snapshot.get("alerts", []),
            "active_intel": snapshot.get("active_intel", []),
            "hostile_personnel": snapshot.get("hostile_personnel", []),
            "clients": clients,
            "monitoring_nodes": monitoring_nodes,
            "monitoring_nodes_version": _monitoring_nodes_version(monitoring_nodes),
            "monitoring_scope": current_scope(self._store()).to_dict(),
            "config": self._config_store().to_dict() if self._config_store() else None,
            "esi": self._esi_status_payload(),
        }

    def _public_esi_health(self) -> dict[str, Any]:
        status = self._esi_status_payload()
        public_status = {
            key: status[key]
            for key in (
                "enabled",
                "public",
                "authenticated",
                "session",
                "expired",
                "refreshable",
            )
            if key in status
        }
        config = status.get("config")
        if isinstance(config, dict):
            public_status["config"] = {
                key: config[key]
                for key in (
                    "client_id_configured",
                    "token_file_present",
                    "token_storage",
                )
                if key in config
            }
        if status.get("error"):
            public_status["degraded"] = True
        return public_status

    def _esi_gateway_observability(self) -> dict[str, Any]:
        """Return admin-only gateway and client metrics without credentials."""
        from app.esi.gateway_observation import transport_gateway, transport_request_metrics

        config = self._esi_config()
        resolver = self._esi_public_resolver()
        client = getattr(resolver, "client", None) if resolver is not None else None
        gateway = {
            "configured": callable(getattr(client, "gateway_health", None)),
            "reachable": False,
            "url": str(config.get("gateway_url") or ""),
            "checked_at": utc_now_iso(),
        }
        health = getattr(client, "gateway_health", None)
        transport = transport_gateway(client)
        if transport is not None:
            gateway.update(transport)
        elif callable(health):
            try:
                gateway["health"] = health()
                gateway["reachable"] = True
            except Exception as exc:
                gateway["error"] = str(exc)
        metrics = getattr(getattr(client, "metrics", None), "snapshot", None)
        resolver_cache = getattr(resolver, "cache_snapshot", None)
        if not callable(resolver_cache):
            resolver_cache = getattr(getattr(resolver, "cache", None), "snapshot", None)
        cache_payload = resolver_cache() if callable(resolver_cache) else {}
        runtime = getattr(self._store(), "_personnel_runtime", None)
        if runtime is not None:
            cache_payload["archive"] = runtime.snapshot()
        client_metrics = metrics() if callable(metrics) else {}
        payload = {
            "gateway": gateway,
            "resolver_cache": cache_payload,
            "client_metrics": client_metrics,
            "esi": self._public_esi_health(),
        }
        transport_metrics = transport_request_metrics(client, client_metrics)
        if transport_metrics is not None:
            payload["transport_metrics"] = transport_metrics
        if gateway.get("transport_mode") == "relay":
            endpoints = client.connections.telemetry.endpoint_snapshot()
            payload["client_metrics"] = {**client_metrics, "endpoints": endpoints}
        return payload

    def _event_bootstrap_payload(
        self,
        active_items: list[dict[str, Any]],
        alerts: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Build the compact state required by alert SSE consumers."""
        active_items = [item for item in active_items if in_scope(self._store(), item)]
        alerts = [item for item in alerts if in_scope(self._store(), item)]
        unavailable = [item for item in active_items
                       if isinstance(item.get("metadata"), dict)
                       and item["metadata"].get("freshness") == "unknown"]
        unavailable_ids = {str(item["id"]) for item in unavailable if item.get("id")}
        active_items = [item for item in active_items
                        if not (isinstance(item.get("metadata"), dict)
                                and item["metadata"].get("freshness") == "unknown")]
        alerts = [alert for alert in alerts if alert.get("freshness") != "unknown"
                  and str(alert.get("active_intel_id") or "") not in unavailable_ids]
        hostile_counts = _active_hostile_counts(alerts, active_items)
        systems = [
            {
                "name": system_name,
                "system_name": system_name,
                "hostile_count": hostile_count,
            }
            for system_name, hostile_count in sorted(hostile_counts.items())
        ]
        clients = self._store().heartbeat_snapshot()
        monitoring_nodes = _monitoring_target_state(clients)
        return {
            "schema_version": "intel_bootstrap.v1",
            "state_source": "system_current_state" if callable(getattr(self._store(), "read_active_event_snapshot", None)) else "legacy",
            "generated_at": utc_now_iso(),
            "map": {
                "systems": systems,
                "summary": {
                    "system_count": len(systems),
                    "alert_count": len(alerts),
                },
            },
            "alerts": alerts,
            "active_intel": active_items,
            "hostile_personnel": self._hostile_personnel_snapshot(active_items),
            "clients": clients,
            "monitoring_nodes": monitoring_nodes,
            "monitoring_nodes_version": _monitoring_nodes_version(monitoring_nodes),
            "monitoring_scope": current_scope(self._store()).to_dict(),
        }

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

    def _map_snapshot_payload(self) -> dict[str, Any]:
        return self._map_snapshot_from_snapshot(
            self._runtime_snapshot(
                include_reports=False,
                include_alerts=False,
                include_hostile_personnel=False,
            )
        )

    def _map_neighborhood_payload(
        self,
        *,
        system_names: list[str],
        system_ids: list[str],
        hops: int,
    ) -> dict[str, Any]:
        """Return only the configured map nodes within a few jumps of centers."""
        snapshot = self._map_snapshot_payload()
        systems = [
            item for item in snapshot.get("systems", []) if isinstance(item, dict)
        ]
        links = [
            item for item in snapshot.get("links", []) if isinstance(item, dict)
        ]
        max_hops = max(0, min(10, int(hops)))
        by_name = {
            str(item.get("name") or "").strip().casefold(): item
            for item in systems
            if str(item.get("name") or "").strip()
        }
        by_id = {
            str(item.get("system_id")): item
            for item in systems
            if self._optional_positive_int(item.get("system_id")) is not None
        }
        center_names: set[str] = set()
        for name in system_names:
            item = by_name.get(str(name or "").strip().casefold())
            if item is not None:
                center_names.add(str(item["name"]).strip())
        for system_id in system_ids:
            item = by_id.get(str(system_id or "").strip())
            if item is not None:
                center_names.add(str(item["name"]).strip())

        adjacency: dict[str, set[str]] = {
            str(item["name"]): set() for item in systems
        }
        for link in links:
            source = str(link.get("from") or "").strip()
            target = str(link.get("to") or "").strip()
            if source not in adjacency or target not in adjacency:
                continue
            adjacency[source].add(target)
            adjacency[target].add(source)

        included = set(center_names)
        frontier = set(center_names)
        for _ in range(max_hops):
            next_frontier = {
                neighbor
                for name in frontier
                for neighbor in adjacency.get(name, set())
                if neighbor not in included
            }
            included.update(next_frontier)
            frontier = next_frontier
            if not frontier:
                break

        return {
            "schema_version": "map_neighborhood.v1",
            "generated_at": snapshot.get("generated_at", ""),
            "hops": max_hops,
            "centers": sorted(center_names),
            "systems": [
                item for item in systems if str(item.get("name")) in included
            ],
            "links": [
                item
                for item in links
                if str(item.get("from") or "").strip() in included
                and str(item.get("to") or "").strip() in included
            ],
            "summary": {
                "system_count": len(included),
                "link_count": sum(
                    1
                    for item in links
                    if str(item.get("from") or "").strip() in included
                    and str(item.get("to") or "").strip() in included
                ),
            },
        }

    def _runtime_snapshot(
        self,
        include_reports: bool = True,
        include_alerts: bool = True,
        include_hostile_personnel: bool = True,
        limit: int = 200,
    ) -> dict[str, Any]:
        store = self._store()
        snapshot_reader = getattr(store, "read_active_event_snapshot", None)
        if callable(snapshot_reader):
            active_items, snapshot_reports, _ = snapshot_reader()
            active_items = self._visible_active_items_from_reports(
                store, active_items, snapshot_reports,
            )
        else:
            active_items = self._visible_active_items(store, store.list_active_intel())
        active_items = [item for item in active_items if in_scope(store, item)]
        system_intel = store._aggregate_active_by_system(active_items)
        with store._lock:
            system_items = dict(store._systems)
            link_items = list(store._links)
            heartbeat_count = len(store._heartbeats)
            report_items = list(store._reports) if include_reports else []

        systems = []
        for name, system in sorted(system_items.items()):
            data = system.to_dict()
            data.update(system_intel.get(name, store._empty_system_intel()))
            if isinstance(data["hostiles"], set):
                data["hostiles"] = sorted(data["hostiles"])
            systems.append(data)

        reports = []
        observations = []
        if include_reports:
            report_items = store._visible_reports(report_items)
            recent_reports = sorted(
                report_items,
                key=lambda report: report.seen_at,
                reverse=True,
            )
            reports = [report.to_dict() for report in recent_reports[:limit]]
            observations = [
                report.to_observation().to_dict() for report in recent_reports[:limit]
            ]

        alerts = (
            self._active_alerts_from_reports(store, report_items, active_items, limit)
            if include_alerts
            else []
        )
        hostile_personnel = (
            self._hostile_personnel_snapshot(active_items)
            if include_hostile_personnel
            else []
        )
        return {
            "generated_at": utc_now_iso(),
            "systems": systems,
            "links": [
                {"from": source, "to": target}
                for source, target in link_items
                if source in system_items and target in system_items
            ],
            "reports": reports,
            "observations": observations,
            "alerts": alerts,
            "active_intel": active_items,
            "hostile_personnel": hostile_personnel,
            "summary": {
                "system_count": len(system_items),
                "active_system_count": sum(
                    1
                    for name, data in system_intel.items()
                    if name in system_items and data["hostile_count"]
                ),
                "report_count": len(report_items),
                "observation_count": len(report_items),
                "alert_count": len(alerts),
                "hostile_count": sum(
                    len(data["hostiles"])
                    for name, data in system_intel.items()
                    if name in system_items
                ),
                "heartbeat_count": heartbeat_count,
            },
        }

    def _visible_active_items(
        self,
        store: IntelStore,
        items: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        items = [item for item in items if in_scope(store, item)]
        scorer = getattr(store, "_scorer", None)
        if not bool(getattr(scorer, "suppress_whitelisted_reports", True)):
            return list(items)
        watchlist = getattr(scorer, "watchlist", None)
        whitelist = getattr(watchlist, "whitelist", None)
        with store._lock:
            reports = list(store._reports)
        whitelist_names = {str(name).casefold() for name in whitelist or []}
        all_source_ids = {str(report.report_id) for report in reports}
        visible_source_ids = {
            str(report.report_id) for report in store._visible_reports(reports)
        }
        hidden_source_ids = all_source_ids - visible_source_ids
        visible = []
        for item in items:
            name_key = str(item.get("name") or "").casefold()
            if name_key in whitelist_names:
                continue
            if self._active_item_only_has_hidden_sources(item, hidden_source_ids):
                continue
            visible.append(item)
        return visible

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

    def _map_snapshot_from_snapshot(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        summary = snapshot.get("summary")
        systems = snapshot.get("systems", [])
        links = snapshot.get("links", [])
        allowed_systems = self._configured_map_system_keys()
        if allowed_systems:
            systems = [
                system
                for system in systems
                if self._map_system_matches_keys(system, allowed_systems)
            ]
            allowed_names = {
                str(system.get("name") or "").strip()
                for system in systems
                if isinstance(system, dict)
            }
            links = [
                link
                for link in links
                if isinstance(link, dict)
                and str(link.get("from") or "").strip() in allowed_names
                and str(link.get("to") or "").strip() in allowed_names
            ]
        return {
            "schema_version": "map_snapshot.v1",
            "generated_at": snapshot.get("generated_at", ""),
            "systems": systems,
            "links": links,
            "summary": summary if isinstance(summary, dict) else {},
        }

    def _configured_map_system_keys(self) -> set[tuple[str, str]]:
        map_config_store = self._map_config_store()
        if map_config_store is None:
            return set()
        config = map_config_store.to_dict()
        systems = config.get("systems", [])
        if not isinstance(systems, list):
            return set()
        keys: set[tuple[str, str]] = set()
        for system in systems:
            if not isinstance(system, dict):
                continue
            system_id = self._optional_positive_int(system.get("system_id"))
            if system_id is not None:
                keys.add(("id", str(system_id)))
            name = str(system.get("name") or "").strip()
            if name:
                keys.add(("name", name.casefold()))
        return keys

    def _map_system_matches_keys(
        self,
        system: Any,
        keys: set[tuple[str, str]],
    ) -> bool:
        if not isinstance(system, dict):
            return False
        system_id = self._optional_positive_int(system.get("system_id"))
        if system_id is not None and ("id", str(system_id)) in keys:
            return True
        name = str(system.get("name") or "").strip()
        return bool(name and ("name", name.casefold()) in keys)

    def _map_system_payload(self, system_id: int) -> dict[str, Any] | None:
        profile = self._store().system_profile(system_id)
        intel = self._store().system_intel(system_id)
        if not isinstance(profile, dict) or not isinstance(intel, dict):
            return None
        map_node = None
        profile_name = str(profile.get("name") or "").strip()
        for system in self._store().snapshot().get("systems", []):
            if not isinstance(system, dict):
                continue
            if self._optional_positive_int(system.get("system_id")) == system_id:
                map_node = system
                break
            if profile_name and str(system.get("name") or "").strip() == profile_name:
                map_node = system
                break
        return {
            "profile": profile,
            "map_node": map_node,
            "intel": intel,
        }

    def _send_report_list(self, raw_query: str) -> None:
        query = parse_qs(raw_query)
        try:
            limit = self._parse_optional_int(query.get("limit", [""])[0])
            cursor_values = query.get("cursor")
            if cursor_values:
                cursor = str(cursor_values[0] or "").strip()
                page = self._store().report_page(
                    cursor="" if cursor == "start" else cursor,
                    system=query.get("system", [""])[0],
                    name=query.get("name", [""])[0],
                    limit=limit or 100,
                )
                reports = page["reports"]
                next_cursor = str(page.get("next_cursor") or "")
                self._send_json(
                    {
                        "reports": reports,
                        "count": len(reports),
                        "next_cursor": next_cursor or None,
                        "has_more": bool(next_cursor),
                    }
                )
                return
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        reports = self._store().list_reports(
            system=query.get("system", [""])[0],
            name=query.get("name", [""])[0],
            limit=DEFAULT_QUERY_LIMIT if limit is None else limit,
        )
        self._send_json({"reports": reports, "count": len(reports)})

    def _send_observation_list(self, raw_query: str) -> None:
        query = parse_qs(raw_query)
        try:
            limit = self._parse_optional_int(query.get("limit", [""])[0])
            cursor_values = query.get("cursor")
            if cursor_values:
                cursor = str(cursor_values[0] or "").strip()
                page = self._store().observation_page(
                    cursor="" if cursor == "start" else cursor,
                    source=query.get("source", [""])[0],
                    system=query.get("system", [""])[0],
                    name=query.get("name", [""])[0],
                    limit=limit or 100,
                )
                observations = page["observations"]
                next_cursor = str(page.get("next_cursor") or "")
                self._send_json(
                    {
                        "observations": observations,
                        "count": len(observations),
                        "next_cursor": next_cursor or None,
                        "has_more": bool(next_cursor),
                    }
                )
                return
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        observations = self._store().list_observations(
            source=query.get("source", [""])[0],
            system=query.get("system", [""])[0],
            name=query.get("name", [""])[0],
            limit=DEFAULT_QUERY_LIMIT if limit is None else limit,
        )
        self._send_json({"observations": observations, "count": len(observations)})

    def _send_active_intel(self, raw_query: str = "") -> None:
        query = parse_qs(raw_query)
        try:
            limit = self._parse_optional_int(query.get("limit", [""])[0])
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        active = self._store().list_active_intel(
            source=query.get("source", [""])[0],
            system=query.get("system", [""])[0],
            active=True,
            limit=DEFAULT_QUERY_LIMIT if limit is None else limit,
        )
        active = self._visible_active_items(self._store(), active)
        self._send_json(
            {
                "active_intel": active,
                "count": len(active),
                "generated_at": utc_now_iso(),
            }
        )

    def _send_alert_history(self, raw_query: str = "") -> None:
        query = parse_qs(raw_query)
        try:
            limit = self._parse_optional_int(query.get("limit", [""])[0])
            filters = self._parse_alert_filters(query)
            store = self._store()
            list_history = getattr(store, "list_alert_history", None)
            if not callable(list_history):
                list_history = store.list_alerts
            alerts = list_history(
                since=query.get("since", [""])[0],
                limit=DEFAULT_QUERY_LIMIT if limit is None else limit,
                **filters,
            )
            alerts = [alert for alert in alerts if _is_hostile_history_alert(alert)]
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        self._send_json(
            {
                "schema_version": "alert_history.v1",
                "alerts": alerts,
                "count": len(alerts),
            }
        )

    def _send_hostile_waves(self, raw_query: str = "") -> None:
        query = parse_qs(raw_query)
        try:
            limit = self._parse_optional_int(query.get("limit", [""])[0])
            waves = self._store().list_hostile_waves(
                since=query.get("since", [""])[0],
                limit=DEFAULT_QUERY_LIMIT if limit is None else limit,
            )
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        self._send_json(
            {
                "schema_version": "hostile_waves.v1",
                "waves": waves,
                "count": len(waves),
                "generated_at": utc_now_iso(),
            }
        )

    def _send_hostile_systems(self) -> None:
        """Return a stable, minimal hostile-system feed for integrations."""
        store = self._store()
        active_items = self._visible_active_items(store, store.list_active_intel())
        alerts = self._active_alert_list(limit=None, active_items=active_items)
        systems = sorted(
            _active_hostile_counts(alerts, active_items),
            key=str.casefold,
        )
        self._send_json(
            {
                "schema_version": "hostile_systems.v1",
                "generated_at": utc_now_iso(),
                "count": len(systems),
                "systems": systems,
            }
        )

    def _send_alert_list(self, raw_query: str, active_only: bool = False) -> None:
        query = parse_qs(raw_query)
        try:
            limit = self._parse_optional_int(query.get("limit", [""])[0])
            filters = self._parse_alert_filters(query)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if active_only:
            try:
                alerts = self._active_alert_list(
                    since=query.get("since", [""])[0],
                    limit=DEFAULT_QUERY_LIMIT if limit is None else limit,
                    **filters,
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
        else:
            alerts = self._store().list_alerts(
                since=query.get("since", [""])[0],
                limit=DEFAULT_QUERY_LIMIT if limit is None else limit,
                **filters,
            )
        self._send_json({"alerts": alerts, "count": len(alerts)})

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
        active_items = [item for item in active_items if in_scope(store, item)]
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

    def _visible_active_items_from_reports(
        self,
        store: IntelStore,
        items: list[dict[str, Any]],
        reports: list[Any],
    ) -> list[dict[str, Any]]:
        """Apply visibility using reports from the same database snapshot."""
        items = [item for item in items if in_scope(store, item)]
        scorer = getattr(store, "_scorer", None)
        if not bool(getattr(scorer, "suppress_whitelisted_reports", True)):
            return list(items)
        watchlist = getattr(scorer, "watchlist", None)
        whitelist = getattr(watchlist, "whitelist", None)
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

    def _cached_active_event_state(
        self,
        store: IntelStore,
        *,
        minimum_state_event_seq: int = 0,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """Return the shared active state without exposing its event watermark."""
        active_items, alerts, presence_alerts, _, _ = (
            self._cached_active_event_snapshot(
                store,
                minimum_state_event_seq=minimum_state_event_seq,
            )
        )
        return active_items, alerts, presence_alerts

    def _cached_active_event_snapshot(
        self,
        store: IntelStore,
        *,
        minimum_state_event_seq: int = 0,
        report_cursors: dict[str, tuple[int, str]] | None = None,
    ) -> tuple[
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
        int,
        bool,
    ]:
        """Build the active SSE state once per change generation and second."""
        cache = getattr(store, "_sse_active_event_cache", None)
        if cache is None:
            with _ACTIVE_EVENT_SNAPSHOT_INIT_LOCK:
                cache = getattr(store, "_sse_active_event_cache", None)
                if cache is None:
                    cache = {"lock": threading.Lock(), "entry": None}
                    store._sse_active_event_cache = cache

        required_state_event_seq = max(0, int(minimum_state_event_seq or 0))
        if report_cursors is not None:
            report_cursors.clear()
        entry = cache["entry"]
        if entry is not None and entry.is_fresh(
            _event_stream_generation(),
            time.monotonic(),
            _ACTIVE_EVENT_SNAPSHOT_TTL_SECONDS,
            required_state_event_seq,
        ):
            return entry.copy_result(True, report_cursors)

        # Only builders serialize. Ordinary readers do not wait for a slow
        # refresh; durable replay may wait briefly for its required watermark.
        acquired = (
            cache["lock"].acquire(
                timeout=_ACTIVE_EVENT_SNAPSHOT_LOCK_WAIT_SECONDS,
            )
            if required_state_event_seq
            else cache["lock"].acquire(blocking=False)
        )
        if not acquired:
            entry = cache["entry"]
            if entry is None:
                return [], [], [], 0, False
            # A refresh might have completed at the wait boundary. Metadata,
            # state and cursors all belong to this one published object.
            ready = entry.is_fresh(
                _event_stream_generation(),
                time.monotonic(),
                _ACTIVE_EVENT_SNAPSHOT_TTL_SECONDS,
                required_state_event_seq,
            )
            return entry.copy_result(ready, report_cursors)
        try:
            # Callers may have waited behind a slow builder. Re-read both
            # values under the cache lock so an old waiter cannot publish an
            # already-expired entry or move the cache generation backwards.
            now = time.monotonic()
            generation = _event_stream_generation()
            entry = cache["entry"]
            if entry is None or not entry.is_fresh(
                generation, now, _ACTIVE_EVENT_SNAPSHOT_TTL_SECONDS,
                required_state_event_seq,
            ):
                snapshot_reader = getattr(store, "read_active_event_snapshot", None)
                snapshot_state_event_seq = required_state_event_seq
                snapshot_cursors = None
                if callable(snapshot_reader):
                    (
                        snapshot_items,
                        snapshot_reports,
                        snapshot_state_event_seq,
                    ) = snapshot_reader()
                    state = self._build_active_event_state(
                        store,
                        active_items=snapshot_items,
                        reports=snapshot_reports,
                    )
                    snapshot_cursors = {
                        f"evt_{report.report_id}": store._report_stream_cursor(report)
                        for report in snapshot_reports
                    }
                else:
                    state = self._build_active_event_state(store)
                entry = ActiveEventSnapshot(
                    generation=generation,
                    created_at=time.monotonic(),
                    state_event_seq=max(0, int(snapshot_state_event_seq or 0)),
                    state=state,
                    report_cursors=snapshot_cursors,
                )
                cache["entry"] = entry
        finally:
            cache["lock"].release()
        return entry.copy_result(
            entry.state_event_seq >= required_state_event_seq, report_cursors,
        )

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

    def _store(self) -> IntelStore:
        return self.server.store  # type: ignore[attr-defined,no-any-return]

    def _config_store(self) -> Any | None:
        return self.server.config_store  # type: ignore[attr-defined,no-any-return]

    def _esi_session(self) -> Any | None:
        return getattr(self.server, "esi_session", None)

    def _esi_login(self) -> Any | None:
        return getattr(self.server, "esi_login", None)

    def _invalidate_identity_cache(self) -> None:
        """Drop identity profiles after watchlist/standing rules change."""
        resolver = getattr(self._store(), "_resolver", None)
        cache = getattr(resolver, "cache", None)
        invalidate = getattr(cache, "invalidate_namespace", None)
        if not callable(invalidate):
            return
        for namespace in ("character", "corporation", "alliance"):
            invalidate(namespace)

    def _esi_config(self) -> dict[str, Any]:
        config = getattr(self.server, "esi_config", None)
        if not isinstance(config, dict):
            return {"authenticated_esi_enabled": False}
        gateway_settings = getattr(self._store(), "_esi_gateway_settings", None)
        if gateway_settings is not None:
            config = {**config, "gateway_url": gateway_settings.snapshot()["url"]}
        return {
            key: config[key]
            for key in (
                "backend",
                "gateway_url",
                "local_fallback",
                "client_id_configured",
                "redirect_uri",
                "token_file",
                "token_file_present",
                "token_storage",
                "scopes",
            )
            if key in config
        } | {
            "authenticated_esi_enabled": bool(
                config.get("authenticated_esi_enabled")
            )
        }

    def _esi_public_resolver(self) -> Any | None:
        resolver = getattr(self._store(), "_resolver", None)
        if resolver is None:
            return None
        if any(
            hasattr(resolver, name)
            for name in ("resolve_names", "character_profile", "system_profile")
        ):
            return resolver
        return None

    def _map_config_store(self) -> Any | None:
        return self.server.map_config_store  # type: ignore[attr-defined,no-any-return]

    def _esi_status_payload(self) -> dict[str, Any]:
        session = self._esi_session()
        public_enabled = self._esi_public_resolver() is not None
        config = self._esi_config()
        resolver = self._esi_public_resolver()
        connections = getattr(getattr(resolver, "client", None), "connections", None)
        if connections is not None and hasattr(connections, "telemetry"):
            config["transport"] = {"mode": "relay" if connections.relay_host else "direct",
                                   **connections.telemetry.snapshot()}
        if session is None:
            return {
                "enabled": public_enabled,
                "public": public_enabled,
                "authenticated": False,
                "session": False,
                "refreshable": False,
                "config": config,
            }
        try:
            tokens = session.load_tokens(refresh_if_needed=False)
        except Exception as exc:
            return {
                "enabled": True,
                "public": public_enabled,
                "authenticated": False,
                "session": True,
                "refreshable": False,
                "config": config,
                "error": str(exc),
            }
        return {
            "enabled": True,
            "public": public_enabled,
            "authenticated": True,
            "session": True,
            "refreshable": bool(getattr(tokens, "refresh_token", "")),
            "config": config,
            "character_id": getattr(tokens, "character_id", None),
            "character_owner_hash": getattr(tokens, "character_owner_hash", ""),
            "scopes": list(getattr(tokens, "scopes", []) or []),
            "expires_at": getattr(tokens, "expires_at", 0.0),
            "expired": bool(tokens.is_expired()),
        }

    def _handle_esi_callback(self) -> None:
        login = self._esi_login()
        owns_callback = getattr(login, "owns_callback", None)
        complete_callback = getattr(login, "complete_callback", None)
        if login is None or not callable(owns_callback) or not callable(complete_callback):
            self._send_json({"error": "ESI login not configured"}, HTTPStatus.NOT_FOUND)
            return
        if not owns_callback(self.path):
            self._send_json({"error": "ESI callback state is invalid"}, HTTPStatus.BAD_REQUEST)
            return
        try:
            result = complete_callback(self.path)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)
            return
        self._send_json({"ok": True, "login": result})

    def _send_esi_snapshot(self, include_location: bool, include_contacts: bool) -> None:
        session = self._esi_session()
        if session is None or not hasattr(session, "snapshot"):
            self._send_json({"error": "ESI session not enabled"}, HTTPStatus.NOT_FOUND)
            return
        try:
            snapshot = session.snapshot(
                include_location=include_location,
                include_contacts=include_contacts,
            )
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)
            return
        self._send_json(
            {
                "enabled": True,
                "authenticated": True,
                "snapshot": snapshot.to_dict(),
            }
        )

    def _health_payload(self) -> dict[str, Any]:
        store = self._store()
        client_summary = store.heartbeat_summary()
        return {
            "ok": True,
            "schema_version": "health.v1",
            "generated_at": utc_now_iso(),
            "storage": self._storage_health(store),
            "config": self._config_health(),
            "map": self._map_health(store),
            "esi": self._public_esi_health(),
            "killboard": self._killboard_health(store),
            "clients": {
                key: client_summary[key]
                for key in (
                    "count",
                    "online_count",
                    "stale_count",
                    "by_type",
                    "by_status",
                    "latest_seen_at",
                )
            },
            "events": self._event_health(store),
        }

    def _readiness_payload(self) -> dict[str, Any]:
        storage_ready = self._storage_ready(self._store())
        return {
            "ok": storage_ready,
            "checks": {
                "storage": {"ok": storage_ready},
            },
        }

    def _storage_ready(self, store: IntelStore) -> bool:
        connect = getattr(store, "_connect", None)
        if callable(connect):
            try:
                with connect() as connection:
                    row = connection.execute("SELECT 1").fetchone()
                return row is not None
            except Exception as exc:
                logger.warning(
                    "Storage readiness probe failed (%s)",
                    type(exc).__name__,
                )
                return False

        path = getattr(store, "_filepath", None)
        return path is not None and self._storage_path_writable(path)

    def _storage_health(self, store: IntelStore) -> dict[str, Any]:
        postgres_dsn = getattr(store, "_postgres_safe_dsn", "")
        if postgres_dsn:
            metrics = getattr(store, "db_write_metrics", None)
            return {
                "type": type(store).__name__,
                "writable": True,
                **({"write_queue": metrics()} if callable(metrics) else {}),
            }
        path = getattr(store, "_db_path", None) or getattr(store, "_filepath", None)
        return {
            "type": type(store).__name__,
            "writable": self._storage_path_writable(path),
        }

    def _storage_path_writable(self, path: Any) -> bool:
        if path is None:
            return True
        try:
            target = os.fspath(path)
            directory = os.path.dirname(target) or "."
            if os.path.exists(target):
                return os.access(target, os.W_OK)
            return os.path.isdir(directory) and os.access(directory, os.W_OK)
        except (TypeError, ValueError, OSError):
            return False

    def _config_health(self) -> dict[str, Any]:
        config_store = self._config_store()
        if config_store is None:
            return {"enabled": False}
        config = config_store.to_dict()
        return {
            "enabled": True,
            "schema_version": config.get("schema_version", ""),
            "scoring_version": config.get("scoring_version", ""),
            "evidence_rule_count": len(config.get("evidence_rules") or []),
            "cooldown_seconds": config.get("cooldown_seconds"),
        }

    def _killboard_health(self, store: IntelStore) -> dict[str, Any]:
        return {"enabled": False}

    def _map_health(self, store: IntelStore) -> dict[str, Any]:
        map_config_store = self._map_config_store()
        active_system_count = len(getattr(store, "_systems", {}))
        active_link_count = len(getattr(store, "_links", []))
        if map_config_store is None:
            return {
                "enabled": False,
                "system_count": active_system_count,
                "link_count": active_link_count,
            }
        config = map_config_store.to_dict()
        return {
            "enabled": True,
            "schema_version": config.get("schema_version", ""),
            "source": config.get("source", ""),
            "layout_mode": config.get("layout_mode", ""),
            "system_count": active_system_count,
            "link_count": active_link_count,
            "last_refreshed_at": config.get("last_refreshed_at", ""),
            "refresh_error": bool(config.get("last_refresh_error")),
        }

    def _event_health(self, store: IntelStore) -> dict[str, Any]:
        with _EVENT_STREAM_CONDITION:
            active = _ACTIVE_EVENT_STREAMS
            rejected_capacity = _SSE_REJECTED_CAPACITY
            rejected_write_queue = _SSE_REJECTED_WRITE_QUEUE
        return {
            "alert_query_ok": True,
            "sse": {
                "enabled": True,
                "path": "/api/v1/events",
                "legacy_path": "/api/events",
                "active_connections": active,
                "max_connections": MAX_SSE_CONNECTIONS,
                "rejected_capacity": rejected_capacity,
                "rejected_write_queue": rejected_write_queue,
            },
        }

    def _alert_for_observation(self, observation_id: str) -> dict[str, Any] | None:
        return self._store().alert_for_observation(observation_id)

    def _add_channel_line(self, payload: dict[str, Any]) -> dict[str, Any]:
        line = str(payload.get("line") or payload.get("raw_line") or "").strip()
        if not line:
            raise ValueError("line is required")

        channel = str(
            payload.get("channel") or payload.get("source_instance") or ""
        ).strip()
        parsed = parse_chat_line(line, channel=channel)
        if parsed is None:
            return {
                "ok": True,
                "ignored": True,
                "reason": "not a chat message",
            }

        observation_payload = parsed.to_observation_payload()
        metadata = dict(observation_payload.get("metadata") or {})
        metadata["raw_line"] = line
        defer_enrichment = self._payload_bool(payload.get("defer_enrichment"))
        if defer_enrichment:
            metadata["enrichment_deferred"] = True
        observation_payload["metadata"] = metadata
        observation = self._store().add_observation(observation_payload)
        alert = (
            None
            if defer_enrichment
            else self._alert_for_observation(observation.observation_id)
        )
        return {
            "ok": True,
            "ignored": False,
            "parsed": observation_payload,
            "observation": observation.to_dict(),
            "alert": alert,
        }

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_json_body()
        try:
            data = json.loads(raw.decode("utf-8"))
        except UnicodeDecodeError as exc:
            raise RequestBodyError("request body must be valid UTF-8") from exc
        if not isinstance(data, dict):
            raise ValueError("request body must be a JSON object")
        return data

    def _read_optional_json(self) -> dict[str, Any]:
        raw = self._read_json_body()
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except UnicodeDecodeError as exc:
            raise RequestBodyError("request body must be valid UTF-8") from exc
        if not isinstance(data, dict):
            raise ValueError("request body must be a JSON object")
        return data

    def _read_json_body(self) -> bytes:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise RequestBodyError("Content-Length header is required")
        if not raw_length.isascii() or not raw_length.isdecimal():
            raise RequestBodyError("Content-Length must be a non-negative integer")
        try:
            length = int(raw_length)
        except (TypeError, ValueError) as exc:
            raise RequestBodyError(
                "Content-Length must be a non-negative integer"
            ) from exc
        if length < 0:
            raise RequestBodyError("Content-Length must be a non-negative integer")
        if length > MAX_JSON_BODY_BYTES:
            raise RequestBodyError(
                f"request body must not exceed {MAX_JSON_BODY_BYTES} bytes",
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            )
        return self.rfile.read(length)

    def _parse_optional_int(self, raw: str) -> int | None:
        raw = raw.strip()
        if not raw:
            return None
        value = int(raw)
        if value < 0:
            raise ValueError("limit must be non-negative")
        if value > MAX_QUERY_LIMIT:
            raise ValueError(f"limit must not exceed {MAX_QUERY_LIMIT}")
        return value

    def _parse_optional_float_param(self, raw: str, label: str) -> float | None:
        raw = raw.strip()
        if not raw:
            return None
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError(f"{label} must be finite")
        if value < 0:
            raise ValueError(f"{label} must be non-negative")
        maximum = {
            "timeout": MAX_SSE_TIMEOUT_SECONDS,
            "heartbeat": MAX_SSE_HEARTBEAT_SECONDS,
        }.get(label)
        if maximum is not None and value > maximum:
            raise ValueError(f"{label} must not exceed {maximum:g}")
        return value

    def _parse_alert_filters(
        self,
        query: dict[str, list[str]],
    ) -> dict[str, Any]:
        min_level = str(query.get("min_level", [""])[0] or "").strip()
        if min_level and min_level.casefold() not in {
            "low",
            "medium",
            "high",
            "critical",
        }:
            raise ValueError(
                "min_level must be one of low, medium, high, or critical"
            )
        return {
            "min_score": self._parse_optional_int_param(
                query.get("min_score", [""])[0],
                "min_score",
            ),
            "min_level": min_level,
        }

    def _parse_optional_int_param(self, raw: str, label: str) -> int | None:
        raw = raw.strip()
        if not raw:
            return None
        value = int(raw)
        if value < 0:
            raise ValueError(f"{label} must be non-negative")
        return value

    def _send_entity_intel(
        self,
        path: str,
        raw_query: str,
        prefix: str,
        label: str,
        fetcher: Any,
    ) -> None:
        query = parse_qs(raw_query)
        try:
            entity_id = self._parse_path_int(path, prefix, label)
            limit = self._parse_optional_int(query.get("limit", [""])[0])
            filters = self._parse_alert_filters(query)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return

        payload = fetcher(
            entity_id,
            since=query.get("since", [""])[0],
            limit=DEFAULT_QUERY_LIMIT if limit is None else limit,
            **filters,
        )
        if payload is None:
            self._send_json({"error": f"{label} not found"}, HTTPStatus.NOT_FOUND)
            return
        self._send_json({"intel": payload})

    def _parse_optional_bool(self, raw: str, label: str) -> bool | None:
        value = raw.strip().casefold()
        if not value:
            return None
        if value in {"1", "true", "yes", "y", "on"}:
            return True
        if value in {"0", "false", "no", "n", "off"}:
            return False
        raise ValueError(f"{label} must be true or false")

    def _payload_bool(self, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value != 0
        if isinstance(value, str):
            return value.strip().casefold() in {"1", "true", "yes", "y", "on"}
        return False

    def _parse_optional_bool_default(
        self,
        raw: str,
        default: bool,
        label: str,
    ) -> bool:
        value = self._parse_optional_bool(raw, label)
        return default if value is None else value

    def _parse_path_int(self, path: str, prefix: str, label: str) -> int:
        raw = unquote(path[len(prefix):]).strip()
        try:
            value = int(raw)
        except ValueError as exc:
            raise ValueError(f"{label} must be a positive integer") from exc
        if value <= 0:
            raise ValueError(f"{label} must be a positive integer")
        return value

    def _optional_positive_int(self, value: Any) -> int | None:
        if value in {None, ""}:
            return None
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return number if number > 0 else None

    def _event_stream_cursor(
        self,
        since: str,
    ) -> tuple[str, str, bool, tuple[int, str] | None]:
        """Resolve explicit since or browser Last-Event-ID into a stream cursor."""
        since = str(since or "").strip()
        last_event_id = str(self.headers.get("Last-Event-ID") or "").strip()
        if last_event_id:
            if last_event_id.startswith("state:"):
                # A durable sequence is authoritative even when it is zero.
                # Combining state:0 with a timestamp would skip retained
                # events whose occurred_at predates their eventual commit.
                return "", last_event_id, False, None
            # Presence-only events are synthesized from the active OCR state
            # and have no persisted report cursor. Resolving one through the
            # PostgreSQL store falls back to scanning the hot report set
            # before querying history, delaying SSE response headers long
            # enough for consumers to time out and reconnect repeatedly.
            # Bootstrap is authoritative for this state, so resume from the
            # optional timestamp cursor without attempting a report lookup.
            if last_event_id.startswith("presence_"):
                return since, "", False, None
            if "T" in last_event_id and last_event_id[:1].isdigit():
                return last_event_id, "", False, None
            store = self._store()
            stream_cursor = store.resolve_alert_stream_cursor(last_event_id)
            if stream_cursor is not None:
                return (
                    store.alert_cursor(last_event_id),
                    last_event_id,
                    True,
                    stream_cursor,
                )

        if since:
            return since, "", False, None
        return "", "", False, None

    @_track_event_stream
    def _stream_events(
        self,
        since: str = "",
        resume_after_id: str = "",
        stream_cursor: tuple[int, str] | None = None,
        include_since: bool = False,
        limit: int = 50,
        timeout_seconds: float | None = None,
        heartbeat_seconds: float = 15.0,
        min_score: int | None = None,
        min_level: str | None = None,
        active_only: bool = False,
        include_bootstrap: bool = True,
    ) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-transform")
        # Disable reverse-proxy buffering even when a deployment uses the
        # generic /api/ location instead of the dedicated SSE location.
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        # Flush a byte immediately so clients can distinguish a live stream
        # from a handler blocked while building the first active snapshot.
        try:
            self._write_sse_comment("connected")
        except (BrokenPipeError, ConnectionResetError):
            return

        last_seen = since.strip()
        resume_after_id = resume_after_id.strip()
        stream_event_id = resume_after_id or last_seen
        has_durable_state_cursor = stream_event_id.startswith("state:")
        state_event_seq = 0
        if has_durable_state_cursor:
            try:
                state_event_seq = max(0, int(stream_event_id.split(":", 1)[1]))
            except (TypeError, ValueError):
                state_event_seq = 0
        resumed_from_durable_state = has_durable_state_cursor
        skip_initial_state_replay = bool(
            active_only
            and include_bootstrap
            and not resume_after_id
            and not last_seen
        )
        sent_ids: set[str] = set()
        last_bootstrap_fingerprint = ""
        last_monitoring_target_state: list[dict[str, Any]] | None = None
        active_hostile_counts: dict[str, int] | None = None
        deadline = (
            time.monotonic() + max(0.0, timeout_seconds)
            if timeout_seconds is not None
            else None
        )
        heartbeat_interval = max(0.0, heartbeat_seconds)
        next_heartbeat_at = (
            time.monotonic() + heartbeat_interval if heartbeat_interval else 0.0
        )
        auth_service = self._auth_service()
        last_auth_generation: int | None = None
        next_auth_check_at = 0.0
        while True:
            now = time.monotonic()
            auth_generation = (
                int(auth_service.authorization_generation)
                if auth_service is not None
                and hasattr(auth_service, "authorization_generation")
                else 0
            )
            if (
                last_auth_generation is None
                or auth_generation != last_auth_generation
                or now >= next_auth_check_at
            ):
                if not self._stream_principal_active():
                    return
                last_auth_generation = auth_generation
                next_auth_check_at = now + SSE_AUTH_RECHECK_SECONDS
            next_client_stale_in: float | None = None
            try:
                event_generation = _event_stream_generation()
                wrote_event = False
                store = self._store()
                current_include_since = bool(last_seen) and (
                    include_since or bool(sent_ids)
                )
                active_items: list[dict[str, Any]] | None = None
                alert_cursors: dict[str, tuple[int, str]] = {}
                active_presence_alerts: list[dict[str, Any]] = []
                durable_state_events: list[dict[str, Any]] = []
                durable_systems: set[str] = set()
                active_snapshot_state_event_seq = 0
                active_snapshot_ready = True
                active_report_cursors: dict[str, tuple[int, str]] = {}
                if active_only:
                    (
                        active_items,
                        active_alerts,
                        active_presence_alerts,
                        active_snapshot_state_event_seq,
                        active_snapshot_ready,
                    ) = self._cached_active_event_snapshot(
                        store, report_cursors=active_report_cursors,
                    )
                else:
                    stream_page = self._store().list_alert_stream_page(
                        after=stream_cursor,
                        since="" if stream_cursor is not None else last_seen,
                        include_since=current_include_since,
                        limit=limit,
                        min_score=min_score,
                        min_level=min_level,
                    )
                    ordered_alerts = [alert for _, alert in stream_page]
                    alert_cursors = {
                        str(alert.get("id") or ""): cursor
                        for cursor, alert in stream_page
                    }
                    alerts = list(ordered_alerts)
                    list_events = getattr(store, "list_intel_event_page", None)
                    if callable(list_events):
                        durable_state_events = list_events(
                            after_seq=state_event_seq,
                            since="" if has_durable_state_cursor else last_seen,
                            limit=max(1, limit),
                        )
                        for event in durable_state_events:
                            payload = dict(event.get("payload") or {})
                            system_name = str(
                                payload.get("system_name")
                                or event.get("entity_key")
                                or ""
                            ).strip()
                            if not system_name:
                                continue
                            event_type = str(event.get("event_type") or "").strip()
                            event_name = {
                                "alert.entered": "alert",
                                "alert.cleared": "safe",
                                "alert.updated": "alert",
                            }.get(event_type)
                            if not event_name:
                                continue
                            event_id = f"state:{int(event.get('seq') or 0)}"
                            payload.update(
                                {
                                    "id": event_id,
                                    "event_key": event.get("event_key"),
                                    "event_type": event_type,
                                    "system_name": system_name,
                                    "system": system_name,
                                    "created_at": event.get("occurred_at") or utc_now_iso(),
                                    "active": event_type != "alert.cleared",
                                    "message": (
                                        f"✅ {system_name} 清空"
                                        if event_type == "alert.cleared"
                                        else f"❗ {system_name} 来敌"
                                    ),
                                }
                            )
                            payload["hostile_count"] = max(
                                0,
                                int(payload.get("hostile_count") or 0),
                            )
                            payload["presence_only"] = not bool(
                                payload.get("hostile_personnel")
                            )
                            durable_systems.add(system_name.casefold())
                            self._write_sse(event_name, event_id, realtime_event_payload(payload))
                            wrote_event = True
                            state_event_seq = max(state_event_seq, int(event.get("seq") or 0))
                            has_durable_state_cursor = True
                            stream_event_id = event_id
                            last_seen = max(last_seen, str(event.get("occurred_at") or ""))
                if active_only:
                    list_events = getattr(store, "list_intel_event_page", None)
                    if callable(list_events):
                        page_limit = max(1, limit)
                        if skip_initial_state_replay:
                            durable_state_events = []
                            if active_snapshot_ready:
                                # A client with no cursor asked for current
                                # state, not a replay of the entire retained
                                # log. Anchor it at the atomic snapshot water-
                                # mark; an explicit state:0 still replays all.
                                state_event_seq = active_snapshot_state_event_seq
                                if callable(
                                    getattr(
                                        store,
                                        "read_active_event_snapshot",
                                        None,
                                    )
                                ):
                                    stream_event_id = f"state:{state_event_seq}"
                                    has_durable_state_cursor = True
                                skip_initial_state_replay = False
                        else:
                            durable_state_events = list_events(
                                after_seq=state_event_seq,
                                since="" if has_durable_state_cursor else last_seen,
                                limit=page_limit,
                            )
                        if durable_state_events:
                            required_state_event_seq = max(
                                int(event.get("seq") or 0)
                                for event in durable_state_events
                            )
                            (
                                active_items,
                                active_alerts,
                                active_presence_alerts,
                                active_snapshot_state_event_seq,
                                active_snapshot_ready,
                            ) = self._cached_active_event_snapshot(
                                store,
                                minimum_state_event_seq=required_state_event_seq,
                                report_cursors=active_report_cursors,
                            )
                            if not active_snapshot_ready:
                                logger.warning(
                                    "SSE active snapshot watermark %s is behind "
                                    "required state event %s",
                                    active_snapshot_state_event_seq,
                                    required_state_event_seq,
                                )
                                return
                            snapshot_watermark = active_snapshot_state_event_seq
                            while durable_state_events:
                                for event in durable_state_events:
                                    event_seq = max(0, int(event.get("seq") or 0))
                                    if event_seq <= state_event_seq:
                                        continue
                                    if event_seq > snapshot_watermark:
                                        state_event_seq = snapshot_watermark
                                        break
                                    state_event_seq = event_seq
                                    has_durable_state_cursor = True
                                    payload = dict(event.get("payload") or {})
                                    system_name = str(
                                        payload.get("system_name")
                                        or event.get("entity_key")
                                        or ""
                                    ).strip()
                                    event_type = str(
                                        event.get("event_type") or ""
                                    ).strip()
                                    event_name = {
                                        "alert.entered": "alert",
                                        "alert.cleared": "safe",
                                        "alert.updated": "alert",
                                    }.get(event_type)
                                    if not system_name or not event_name:
                                        continue
                                    event_id = f"state:{event_seq}"
                                    payload.update(
                                        {
                                            "id": event_id,
                                            "event_key": event.get("event_key"),
                                            "event_type": event_type,
                                            "system_name": system_name,
                                            "system": system_name,
                                            "created_at": event.get("occurred_at")
                                            or utc_now_iso(),
                                            "active": event_type != "alert.cleared",
                                            "message": (
                                                f"✅ {system_name} 清空"
                                                if event_type == "alert.cleared"
                                                else f"❗ {system_name} 来敌"
                                            ),
                                        }
                                    )
                                    payload["hostile_count"] = max(
                                        0,
                                        int(payload.get("hostile_count") or 0),
                                    )
                                    payload["presence_only"] = not bool(
                                        payload.get("hostile_personnel")
                                    )
                                    durable_systems.add(system_name.casefold())
                                    self._write_sse(event_name, event_id, realtime_event_payload(payload))
                                    wrote_event = True
                                    stream_event_id = event_id
                                    last_seen = max(
                                        last_seen,
                                        str(event.get("occurred_at") or ""),
                                    )
                                if state_event_seq >= snapshot_watermark:
                                    break
                                durable_state_events = list_events(
                                    after_seq=state_event_seq,
                                    since="",
                                    limit=page_limit,
                                )
                                if not durable_state_events:
                                    break
                            state_event_seq = max(
                                state_event_seq,
                                snapshot_watermark,
                            )
                            has_durable_state_cursor = True
                            stream_event_id = f"state:{state_event_seq}"
                        elif (
                            active_snapshot_ready
                            and active_snapshot_state_event_seq > state_event_seq
                        ):
                            # The Bootstrap is authoritative for older events
                            # excluded by a timestamp cursor. Carry the durable
                            # watermark forward for all subsequent iterations.
                            state_event_seq = active_snapshot_state_event_seq
                            has_durable_state_cursor = True
                            stream_event_id = f"state:{state_event_seq}"
                    if (
                        active_snapshot_ready
                        and active_snapshot_state_event_seq < state_event_seq
                    ):
                        logger.warning(
                            "SSE active snapshot watermark %s is behind client cursor %s",
                            active_snapshot_state_event_seq,
                            state_event_seq,
                        )
                        return
                    if active_snapshot_ready and resumed_from_durable_state:
                        # A durable state cursor already represents the
                        # client's complete acknowledged alert state.  New
                        # transitions above are replayed from intel_events and
                        # Bootstrap carries the current detailed snapshot.
                        # Preserve the compatibility alert events, but do not
                        # resolve their legacy report cursors: that lookup takes
                        # the shared store lock and can stall all resumed SSE
                        # handlers behind ingestion or enrichment.
                        alerts = self._filter_active_alerts(
                            store,
                            active_alerts,
                            since="",
                            limit=None,
                            min_score=min_score,
                            min_level=min_level,
                            include_since=current_include_since,
                        )
                        ordered_alerts = list(alerts)
                    elif active_snapshot_ready:
                        alerts = self._filter_active_alerts(
                            store,
                            active_alerts,
                            since="" if stream_cursor is not None else last_seen,
                            limit=None,
                            include_since=current_include_since,
                            min_score=min_score,
                            min_level=min_level,
                        )
                        cursor_alerts: list[
                            tuple[tuple[int, str], dict[str, Any]]
                        ] = []
                        for alert in alerts:
                            alert_id = str(alert.get("id") or "")
                            if alert_id.startswith("evt_") and callable(
                                getattr(store, "read_active_event_snapshot", None)
                            ):
                                # Resolve from the same cached database view.
                                # Fresh and legacy connections must not rescan
                                # hot history or score unrelated reports here.
                                cursor = active_report_cursors.get(alert_id)
                            else:
                                cursor = store.resolve_alert_stream_cursor(alert_id)
                            if cursor is None:
                                continue
                            if stream_cursor is not None and cursor <= stream_cursor:
                                continue
                            alert_cursors[alert_id] = cursor
                            cursor_alerts.append((cursor, alert))
                        cursor_alerts.sort(key=lambda item: item[0])
                        if stream_cursor is None and not last_seen and limit > 0:
                            cursor_alerts = cursor_alerts[-limit:]
                        ordered_alerts = [alert for _, alert in cursor_alerts]
                        alerts = list(ordered_alerts)
                    else:
                        alerts = []
                        ordered_alerts = []
                active_snapshot_alerts: list[dict[str, Any]] = []
                if active_only and active_snapshot_ready:
                    active_snapshot_alerts = list(active_alerts)
                    active_snapshot_alerts.extend(active_presence_alerts)
                    active_snapshot_alerts.sort(
                        key=lambda item: str(item.get("created_at") or ""),
                        reverse=True,
                    )
                    current_hostile_counts = _active_hostile_counts(
                        active_snapshot_alerts,
                        active_items,
                    )
                    if not callable(getattr(store, "list_intel_event_page", None)):
                        if active_hostile_counts is not None:
                            for system_name in sorted(
                                set(active_hostile_counts) - set(current_hostile_counts)
                            ):
                                safe_at = utc_now_iso()
                                self._write_sse(
                                    "safe",
                                    safe_at,
                                    {
                                        "system_name": system_name,
                                        "system": system_name,
                                        "hostile_count": 0,
                                        "active": False,
                                        "created_at": safe_at,
                                        "message": f"✅ {system_name} 清空",
                                    },
                                )
                                wrote_event = True
                    active_hostile_counts = current_hostile_counts
                if active_only and include_bootstrap and active_snapshot_ready:
                    bootstrap = self._event_bootstrap_payload(
                        active_items or [],
                        active_snapshot_alerts,
                    )
                    current_monitoring_target_state = _monitoring_target_state(
                        bootstrap.get("clients")
                    )
                    monitoring_node_changes = (
                        _monitoring_node_changes(
                            last_monitoring_target_state,
                            current_monitoring_target_state,
                        )
                        if last_monitoring_target_state is not None
                        else []
                    )
                    last_monitoring_target_state = current_monitoring_target_state
                    next_client_stale_in = _next_monitoring_heartbeat_stale_in(
                        bootstrap.get("clients")
                    )
                    fingerprint = self._bootstrap_event_fingerprint(bootstrap)
                    if fingerprint != last_bootstrap_fingerprint:
                        # Give Bootstrap a resumable cursor for both native
                        # EventSource and explicit HTTP consumers.
                        if callable(
                            getattr(store, "read_active_event_snapshot", None)
                        ):
                            bootstrap_event_id = (
                                f"state:{active_snapshot_state_event_seq}"
                            )
                        else:
                            bootstrap_event_id = stream_event_id
                            if not bootstrap_event_id and ordered_alerts:
                                bootstrap_event_id = str(
                                    ordered_alerts[-1].get("id") or ""
                                ).strip()
                            if not bootstrap_event_id:
                                bootstrap_event_id = str(
                                    bootstrap.get("generated_at") or last_seen or ""
                                ).strip()
                        bootstrap["monitoring_node_changes"] = monitoring_node_changes
                        if monitoring_node_changes:
                            self._write_sse(
                                "monitoring_node",
                                bootstrap_event_id,
                                {
                                    "schema_version": "monitoring_node_event.v1",
                                    "generated_at": str(
                                        bootstrap.get("generated_at") or utc_now_iso()
                                    ),
                                    "changes": monitoring_node_changes,
                                    "nodes": current_monitoring_target_state,
                                    "nodes_version": _monitoring_nodes_version(
                                        current_monitoring_target_state
                                    ),
                                },
                            )
                        self._write_sse("bootstrap", bootstrap_event_id, bootstrap)
                        if bootstrap_event_id.startswith("state:"):
                            has_durable_state_cursor = True
                            stream_event_id = bootstrap_event_id
                        last_bootstrap_fingerprint = fingerprint
                        wrote_event = True
                if active_only and active_snapshot_ready:
                    presence_alerts = list(active_presence_alerts)
                    if last_seen:
                        if current_include_since:
                            presence_alerts = [
                                alert
                                for alert in presence_alerts
                                if str(alert.get("created_at") or "") >= last_seen
                            ]
                        else:
                            presence_alerts = [
                                alert
                                for alert in presence_alerts
                                if str(alert.get("created_at") or "") > last_seen
                            ]
                    presence_alerts.sort(
                        key=lambda item: str(item.get("created_at") or "")
                    )
                    # Emit synthesized Presence before persisted report alerts.
                    # The final event ID then remains a durable report cursor,
                    # so reconnecting consumers can resume a paged backlog.
                    alerts = [
                        item
                        for item in presence_alerts
                        if str(item.get("system_name") or item.get("system") or "")
                        .strip()
                        .casefold()
                        not in durable_systems
                    ] + alerts
                    alerts = [
                        item
                        for item in alerts
                        if str(item.get("system_name") or item.get("system") or "")
                        .strip()
                        .casefold()
                        not in durable_systems
                    ] + [
                        item for item in alerts
                        if str(item.get("system_name") or item.get("system") or "")
                        .strip()
                        .casefold() in durable_systems
                        and str(item.get("id") or "").startswith("state:")
                    ]
                ordered_alerts = alerts
                emitted_alert_count = 0
                for alert in ordered_alerts:
                    alert_id = str(alert.get("id") or "")
                    if not alert_id or alert_id in sent_ids:
                        continue
                    alert_cursor = alert_cursors.get(alert_id)
                    if alert_cursor is not None and emitted_alert_count >= limit:
                        continue
                    self._write_sse("alert", alert_id, alert)
                    wrote_event = True
                    if alert_cursor is not None:
                        emitted_alert_count += 1
                    sent_ids.add(alert_id)
                    stream_event_id = alert_id
                    if alert_cursor is not None and (
                        stream_cursor is None or alert_cursor > stream_cursor
                    ):
                        stream_cursor = alert_cursor
                    created_at = str(alert.get("created_at") or "")
                    if created_at > last_seen:
                        last_seen = created_at
                durable_snapshot_cursor = ""
                if (
                    active_only
                    and active_snapshot_ready
                    and callable(
                        getattr(store, "read_active_event_snapshot", None)
                    )
                ):
                    durable_snapshot_cursor = (
                        f"state:{active_snapshot_state_event_seq}"
                    )
                if (
                    durable_snapshot_cursor
                    and stream_event_id != durable_snapshot_cursor
                ):
                    # Native EventSource remembers the last parsed ``id:``
                    # even when a block has no data and dispatches no event.
                    # Restore the durable snapshot cursor after derived report
                    # or Presence alerts without changing their wire IDs.
                    self._write_sse_cursor(durable_snapshot_cursor)
                    stream_event_id = durable_snapshot_cursor
                    state_event_seq = max(
                        state_event_seq,
                        active_snapshot_state_event_seq,
                    )
                    has_durable_state_cursor = True
                    wrote_event = True
                now = time.monotonic()
                if heartbeat_interval and wrote_event:
                    next_heartbeat_at = now + heartbeat_interval
                if (
                    heartbeat_interval
                    and not wrote_event
                    and now >= next_heartbeat_at
                ):
                    self._write_sse_comment("keepalive")
                    next_heartbeat_at = now + heartbeat_interval
            except (BrokenPipeError, ConnectionResetError):
                return

            now = time.monotonic()
            remaining = deadline - now if deadline is not None else None
            if remaining is not None and remaining <= 0:
                break
            sleep_for = min(1.0, remaining) if remaining is not None else 1.0
            if heartbeat_interval:
                sleep_for = min(sleep_for, max(0.0, next_heartbeat_at - now))
            if next_client_stale_in is not None:
                sleep_for = min(sleep_for, next_client_stale_in)
            _wait_for_event_stream_change(event_generation, sleep_for)

    def _bootstrap_event_fingerprint(self, payload: dict[str, Any]) -> str:
        stable_payload = self._without_generated_at(
            {
                "active_intel": payload.get("active_intel"),
                "alerts": payload.get("alerts"),
                "hostile_personnel": payload.get("hostile_personnel"),
                "pilot_positions": pilot_position_state(payload.get("clients")),
                "monitoring_scope": payload.get("monitoring_scope"),
                "monitoring_targets": _monitoring_target_state(
                    payload.get("clients")
                ),
            }
        )
        encoded = json.dumps(
            stable_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()[:16]

    def _without_generated_at(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: self._without_generated_at(item)
                for key, item in value.items()
                if key
                not in {
                    "generated_at",
                    "identity_checked_at",
                    "last_seen_at",
                }
            }
        if isinstance(value, list):
            return [self._without_generated_at(item) for item in value]
        return value

    def _write_sse(
        self,
        event_name: str,
        event_id: str,
        payload: dict[str, Any],
    ) -> None:
        if event_name in {"alert", "safe"} and not in_scope(self._store(), payload):
            self._write_sse_cursor(event_id)
            return
        data = json.dumps(payload, ensure_ascii=False)
        body = f"id: {event_id}\nevent: {event_name}\ndata: {data}\n\n"
        self.wfile.write(body.encode("utf-8"))
        self.wfile.flush()

    def _write_sse_cursor(self, event_id: str) -> None:
        """Advance native EventSource resume state without dispatching data."""
        self.wfile.write(f"id: {event_id}\n\n".encode("utf-8"))
        self.wfile.flush()

    def _write_sse_comment(self, comment: str) -> None:
        body = f": {comment}\n\n"
        self.wfile.write(body.encode("utf-8"))
        self.wfile.flush()

    def _send_json(
        self,
        payload: dict[str, Any],
        status: HTTPStatus = HTTPStatus.OK,
    ) -> None:
        if status >= 400:
            self._record_seat_failure(payload.get("code"))
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_common_headers("application/json; charset=utf-8", len(body))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _send_optional_json(
        self,
        key: str,
        payload: dict[str, Any] | None,
        missing_message: str,
    ) -> None:
        if payload is None:
            self._send_json({"error": missing_message}, HTTPStatus.NOT_FOUND)
            return
        self._send_json({key: payload})

    def _send_text(
        self,
        text: str,
        content_type: str,
        status: HTTPStatus = HTTPStatus.OK,
    ) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self._send_common_headers(content_type, len(body))
        self.end_headers()
        self.wfile.write(body)

    def _send_common_headers(
        self,
        content_type: str | None,
        content_length: int,
    ) -> None:
        if content_type is not None:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(content_length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
