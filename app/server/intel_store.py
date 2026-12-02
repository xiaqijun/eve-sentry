"""Thread-safe hostile intel store used by the local star-map server."""

from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import json
import logging
from math import isclose
import threading
import time
from app.esi.personnel_policy import classification_profile
from app.server.personnel_routing import PersonnelRoutingMixin, personnel_read, personnel_task
from app.server.monitoring_scope import in_scope, ignored_upload, scoped_heartbeat, expire_outside_scope
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.channels.parser import (
    extract_direction,
    extract_hostile_count,
    extract_jump_count,
    extract_names,
    extract_system_candidates,
    remove_system,
    strip_inline_sender_prefix,
    strip_repeated_sender_prefix,
)
from app.core.active_intel import (
    ActiveIntelItem,
    ActiveIntelSnapshotResult,
    DEFAULT_OCR_GRACE_SECONDS,
    OCR_MISSING_CONFIRMATIONS,
    channel_ttl_seconds,
    contains_clear_signal,
)
from app.core.models import Observation, ThreatEvent
from app.engine.ocr_names import is_plausible_ocr_name
from app.intel.scoring import ChannelMention
from app.server.esi_worker import EsiWorker
from app.server.capture_state import capture_guard, capture_is_current, capture_payload, record_roster_quality, expire_captures, update_roster_wait, reconcile_missing_roster


logger = logging.getLogger(__name__)


CHANNEL_SAME_SYSTEM_WINDOW_SECONDS = 10 * 60
CHANNEL_ADJACENT_SYSTEM_WINDOW_SECONDS = 30 * 60
ALERT_LEVEL_RANKS = {
    "low": 1,
    "medium": 2,
    "high": 3,
    "critical": 4,
}
STALE_HEARTBEAT_STARTUP_GRACE_SECONDS = 45.0
_DETECTOR_MONITOR_STOPPED_AT_KEY = "_server_monitor_stopped_at"
_DETECTOR_MONITOR_TARGET_IDS_KEY = "_server_monitor_target_ids"
_DETECTOR_MISSING_TARGETS_KEY = "_server_missing_targets"
_PILOT_POSITIONS_RECEIVED_AT_KEY = "_server_pilot_positions_received_at"
_SEAT_ACCOUNT_ID_KEY = "_server_seat_account_id"
_SEAT_KEY_ID_KEY = "_server_seat_key_id"
_DETECTOR_PRIVATE_DETAIL_KEYS = (
    _DETECTOR_MONITOR_STOPPED_AT_KEY,
    _DETECTOR_MONITOR_TARGET_IDS_KEY,
    _DETECTOR_MISSING_TARGETS_KEY,
    _PILOT_POSITIONS_RECEIVED_AT_KEY,
    _SEAT_ACCOUNT_ID_KEY,
    _SEAT_KEY_ID_KEY,
)
_STREAM_POSITION_LOCK = threading.Lock()
_LAST_STREAM_POSITION = 0


def _new_stream_position() -> int:
    """Return a process-local monotonic position for persisted event order."""
    global _LAST_STREAM_POSITION
    with _STREAM_POSITION_LOCK:
        _LAST_STREAM_POSITION = max(time.time_ns(), _LAST_STREAM_POSITION + 1)
        return _LAST_STREAM_POSITION


def _observe_stream_position(value: int) -> int:
    """Keep newly generated positions above positions restored from storage."""
    global _LAST_STREAM_POSITION
    position = max(0, int(value))
    with _STREAM_POSITION_LOCK:
        _LAST_STREAM_POSITION = max(_LAST_STREAM_POSITION, position)
    return position


class HeartbeatOwnershipConflict(ValueError):
    """Raised when a client ID is already bound to another platform user."""

    status = HTTPStatus.CONFLICT


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp with second precision."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _ocr_i_l_candidates(name: str) -> list[str]:
    text = str(name or "").strip()
    if not text:
        return []
    positions = [
        index for index, char in enumerate(text)
        if char in {"I", "l"}
    ]
    if not positions:
        return [text]

    candidates = [text]
    seen = {text.casefold()}
    total = 1 << len(positions)
    for mask in range(1, total):
        chars = list(text)
        for bit, position in enumerate(positions):
            if not mask & (1 << bit):
                continue
            chars[position] = "l" if chars[position] == "I" else "I"
        candidate = "".join(chars)
        key = candidate.casefold()
        if key in seen:
            continue
        seen.add(key)
        candidates.append(candidate)
    return candidates


def _ocr_confusion_candidates(name: str) -> list[str]:
    """Return bounded OCR alternatives for common zero/letter confusion."""
    text = str(name or "").strip()
    if not text:
        return []

    candidates = _ocr_i_l_candidates(text)
    seen = {candidate.casefold() for candidate in candidates}
    positions = [
        index
        for index, char in enumerate(text)
        if char in {"0", "O", "o"}
    ][:8]
    for mask in range(1, 1 << len(positions)):
        chars = list(text)
        for bit, position in enumerate(positions):
            if not mask & (1 << bit):
                continue
            char = chars[position]
            chars[position] = "0" if char in {"O", "o"} else "O"
        candidate = "".join(chars)
        key = candidate.casefold()
        if key in seen:
            continue
        seen.add(key)
        candidates.append(candidate)
    return candidates


@dataclass(frozen=True)
class StarSystem:
    """A map node in the lightweight intel map."""

    name: str
    x: float
    y: float
    region: str = "Unknown region"
    security: float | None = None
    system_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "system_id": self.system_id,
            "x": self.x,
            "y": self.y,
            "region": self.region,
            "security": self.security,
        }


@dataclass(frozen=True)
class _OcrEsiTask:
    active_id: str
    report_id: str
    client_id: str
    original_name: str
    force_profile_refresh: bool = False


@dataclass
class IntelReport:
    """One hostile sighting report.

    This remains the persistence format for compatibility. New phase-1
    observation and alert APIs derive their canonical models from it.
    """

    system: str
    names: list[str]
    source: str = "ocr"
    source_instance: str = ""
    system_id: int | None = None
    character_ids: list[int] = field(default_factory=list)
    confidence: float | None = None
    note: str = ""
    raw_text: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    seen_at: str = field(default_factory=utc_now_iso)
    received_at: str = field(default_factory=utc_now_iso)
    report_id: str = field(default_factory=lambda: uuid4().hex)
    stream_position: int = field(default=0, repr=False)
    acknowledged_at: str = ""
    acknowledged_by: str = ""
    acknowledgement_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.report_id,
            "system": self.system,
            "system_name": self.system,
            "system_id": self.system_id,
            "names": list(self.names),
            "character_ids": list(self.character_ids),
            "source": self.source,
            "source_instance": self.source_instance,
            "confidence": self.confidence,
            "note": self.note,
            "raw_text": self.raw_text,
            "metadata": dict(self.metadata),
            "seen_at": self.seen_at,
            "received_at": self.received_at,
            "observation_id": self.report_id,
            "acknowledged": bool(self.acknowledged_at),
            "acknowledged_at": self.acknowledged_at,
            "acknowledged_by": self.acknowledged_by,
            "acknowledgement_note": self.acknowledgement_note,
        }

    def to_observation(self) -> Observation:
        """Return this report as the canonical phase-1 observation model."""
        return Observation(
            observation_id=self.report_id,
            source=self.source,
            source_instance=self.source_instance or self.source,
            system_name=self.system,
            system_id=self.system_id,
            names=list(self.names),
            character_ids=list(self.character_ids),
            confidence=self.confidence,
            raw_text=self.raw_text or self.note,
            metadata=dict(self.metadata),
            seen_at=self.seen_at,
            received_at=self.received_at,
        )


DEFAULT_SYSTEMS: dict[str, StarSystem] = {
    "Jita": StarSystem("Jita", 690, 210, "The Forge", 0.9),
    "Perimeter": StarSystem("Perimeter", 625, 240, "The Forge", 1.0),
    "New Caldari": StarSystem("New Caldari", 570, 200, "The Forge", 1.0),
    "Sobaseki": StarSystem("Sobaseki", 760, 245, "Lonetrek", 0.5),
    "Uedama": StarSystem("Uedama", 505, 335, "The Citadel", 0.5),
    "Tama": StarSystem("Tama", 430, 250, "The Citadel", 0.3),
    "Oijanen": StarSystem("Oijanen", 365, 205, "The Forge", 0.4),
    "Amarr": StarSystem("Amarr", 260, 560, "Domain", 1.0),
    "Niarja": StarSystem("Niarja", 365, 485, "Domain", 0.5),
    "Dodixie": StarSystem("Dodixie", 805, 545, "Sinq Laison", 0.9),
    "Rens": StarSystem("Rens", 170, 250, "Heimatar", 0.9),
    "Hek": StarSystem("Hek", 230, 310, "Metropolis", 0.5),
}


DEFAULT_LINKS: list[tuple[str, str]] = [
    ("Jita", "Perimeter"),
    ("Jita", "Sobaseki"),
    ("Perimeter", "New Caldari"),
    ("Perimeter", "Uedama"),
    ("Uedama", "Tama"),
    ("Tama", "Oijanen"),
    ("Uedama", "Niarja"),
    ("Niarja", "Amarr"),
    ("Niarja", "Dodixie"),
    ("Rens", "Hek"),
    ("Hek", "Tama"),
]


class IntelStore(PersonnelRoutingMixin):
    """Stores hostile sightings and derives star-map friendly snapshots."""

    def __init__(
        self,
        filepath: str | Path = "intel_reports.json",
        systems: dict[str, StarSystem] | None = None,
        links: list[tuple[str, str]] | None = None,
        resolver: Any | None = None,
        scorer: Any | None = None,
        enricher: Any | None = None,
        allow_unmapped_systems: bool = True,
    ) -> None:
        self._filepath = Path(filepath)
        self._systems = dict(DEFAULT_SYSTEMS if systems is None else systems)
        self._links = list(DEFAULT_LINKS if links is None else links)
        self._allow_unmapped_systems = bool(allow_unmapped_systems)
        self._personnel_local = threading.local()
        self._personnel_generation = 0
        self._live_personnel_runtime = None
        self._resolver = resolver
        self._scorer = scorer
        self._enricher = enricher
        self._lock = threading.RLock()
        self._alert_cache: dict[str, ThreatEvent | None] = {}
        self._heartbeats: dict[str, dict[str, Any]] = {}
        self._stale_heartbeat_cleanup_after = 0.0
        self._active_intel: dict[str, ActiveIntelItem] = {}
        self._ocr_missing_counts: dict[str, int] = {}
        self._ocr_name_corrections: dict[str, str] = {}
        self._character_profile_cache: dict[int, dict[str, Any]] = {}
        self._change_notifier: Any | None = None
        self._reports: list[IntelReport] = self._load_reports()
        self._esi_worker = EsiWorker(self._process_ocr_esi_task)

    def wait_for_esi_idle(self, timeout: float | None = None) -> bool:
        """Wait until queued OCR ESI enrichment has finished."""
        return self._esi_worker.wait_idle(timeout=timeout)

    def _resume_pending_ocr_esi_tasks(self) -> int:
        """Requeue persisted OCR identities left pending by a server restart."""
        if self._resolver is None and self._enricher is None:
            return 0
        with self._lock:
            report_ids = {report.report_id for report in self._reports}
            tasks = [
                _OcrEsiTask(
                    active_id=item.active_id,
                    report_id=next(
                        report_id
                        for report_id in item.source_observation_ids
                        if report_id in report_ids
                    ),
                    client_id=str(item.metadata.get("client_id") or ""),
                    original_name=item.name,
                )
                for item in self._active_intel.values()
                if item.active
                and item.target_type == "character"
                and item.name.strip()
                and item.metadata.get("identity_status") == "pending"
                and any(
                    report_id in report_ids
                    for report_id in item.source_observation_ids
                )
            ]
        resumed = sum(
            1
            for task in tasks
            if self._esi_worker.submit(task.active_id, task)
        )
        if resumed:
            logger.info("Resumed %s pending OCR identity tasks", resumed)
        return resumed

    def close(self, *, wait: bool = True) -> None:
        """Stop the dedicated ESI worker."""
        controller = getattr(self, "_personnel_controller", None)
        if controller is not None:
            controller.close()
            self._esi_worker.close(wait=wait)
            return
        runtime = getattr(self, "_personnel_runtime", None)
        if runtime is not None:
            runtime.close()
        self._esi_worker.close(wait=wait)
        pool = getattr(self, "_personnel_pool", None)
        if pool is not None:
            pool.close()

    @personnel_read
    def refresh_personnel(self, changed_ids: set[int], all_current: bool = False, *, expected_runtime=None) -> bool:
        """Reclassify only currently observed OCR rows, never accumulated wave history."""
        runtime = getattr(self, "_personnel_runtime", None)
        if runtime is None or (expected_runtime is not None and runtime is not expected_runtime):
            return True
        with self._lock:
            if not self._personnel_read_current():
                return True
            reports = {report.report_id for report in self._reports}
            items = [item for item in self._active_intel.values()
                     if item.active and item.target_type == "character"
                     and item.source in {"local_ocr", "ocr", "eve-sentry-detector"}]
            identities = []
            tasks = []
            for item in items:
                try:
                    seen = datetime.fromisoformat(item.last_seen_at.replace("Z", "+00:00")).timestamp()
                except (ValueError, TypeError):
                    continue
                identities.append((item.character_id, item.name, seen))
                report_id = next((value for value in reversed(item.source_observation_ids) if value in reports), None)
                if report_id and (all_current or item.character_id in changed_ids or item.character_id is None):
                    tasks.append(_OcrEsiTask(item.active_id, report_id, str(item.metadata.get("client_id") or ""), item.name))
        runtime.set_active(identities)
        accepted = True
        if getattr(self._resolver, "personnel_enabled", False):
            for task in tasks:
                accepted = self._esi_worker.submit(task.active_id, task) and accepted
        return accepted

    def set_scorer(self, scorer: Any | None) -> None:
        """Replace the alert scorer and force cached alerts to be regenerated."""
        with self._lock:
            self._scorer = scorer
            self._alert_cache.clear()
        if getattr(self._resolver, "personnel_enabled", False):
            self.refresh_personnel(set(), True)

    def set_enricher(self, enricher: Any | None) -> None:
        """Replace optional alert enrichment and regenerate cached alerts."""
        with self._lock:
            self._enricher = enricher
            self._alert_cache.clear()
            self._character_profile_cache.clear()

    def set_change_notifier(self, notifier: Any | None) -> None:
        """Register a callback for asynchronous state changes."""
        self._change_notifier = notifier if callable(notifier) else None

    def set_map_data(
        self,
        systems: dict[str, StarSystem],
        links: list[tuple[str, str]],
        allow_unmapped_systems: bool | None = None,
    ) -> None:
        """Replace the configured map topology without touching stored reports."""
        with self._lock:
            self._systems = dict(systems)
            self._links = list(links)
            if allow_unmapped_systems is not None:
                self._allow_unmapped_systems = bool(allow_unmapped_systems)
            for report in self._reports:
                self._ensure_system(report.system)

    def character_by_name(self, name: str) -> dict[str, Any] | None:
        """Resolve a character name and return its public profile when available."""
        resolved = self._resolve_entity_by_name(name, "character")
        if resolved is None:
            return None
        character_id = self._optional_int(getattr(resolved, "entity_id", None))
        if character_id is None:
            return None
        profile = self.character_profile(character_id) or {}
        return self._profile_result(
            profile,
            id_key="character_id",
            id_value=character_id,
            name=str(getattr(resolved, "name", name)).strip(),
        )

    @personnel_read
    def character_profile(self, character_id: int) -> dict[str, Any] | None:
        """Return a public character profile via optional ESI integration."""
        if getattr(self._resolver, "personnel_enabled", False):
            # Never let the legacy enriched-profile cache override newer archive data.
            return self._call_enricher_profile("character_profile", character_id) or self._resolver.character_profile(character_id)
        character_id = self._optional_int(character_id)
        if character_id is None:
            return None
        with self._lock:
            cached = self._character_profile_cache.get(character_id)
            if cached is not None:
                return dict(cached)

        profile = self._call_enricher_profile("character_profile", character_id)
        if profile is None and self._resolver is not None:
            try:
                resolved = self._resolver.character_profile(character_id)
            except Exception:
                resolved = None
            profile = resolved if isinstance(resolved, dict) else None
        if profile is None:
            return None
        result = self._profile_result(
            profile,
            id_key="character_id",
            id_value=character_id,
        )
        with self._lock:
            if self._personnel_read_current():
                self._character_profile_cache[character_id] = dict(result)
        return result

    def system_by_name(self, name: str) -> dict[str, Any] | None:
        """Resolve a solar-system name and return its public profile."""
        resolved = self._resolve_entity_by_name(name, "solar_system")
        if resolved is None:
            return None
        system_id = self._optional_int(getattr(resolved, "entity_id", None))
        if system_id is None:
            return None
        profile = self.system_profile(system_id) or {}
        return self._profile_result(
            profile,
            id_key="system_id",
            id_value=system_id,
            name=str(getattr(resolved, "name", name)).strip(),
        )

    def system_profile(self, system_id: int) -> dict[str, Any] | None:
        """Return a public solar-system profile via optional ESI integration."""
        system_id = self._optional_int(system_id)
        if system_id is None:
            return None

        profile = self._call_enricher_profile("system_profile", system_id)
        if profile is None and self._resolver is not None:
            try:
                resolved = self._resolver.system_profile(system_id)
            except Exception:
                resolved = None
            profile = resolved if isinstance(resolved, dict) else None
        if profile is None:
            return None
        return self._profile_result(profile, id_key="system_id", id_value=system_id)

    def character_kill_activity(self, character_id: int) -> dict[str, Any] | None:
        """Return killboard activity when the feature is available."""
        return None

    def system_kill_activity(self, system_id: int) -> dict[str, Any] | None:
        """Return killboard activity when the feature is available."""
        return None

    def corporation_kill_activity(
        self,
        corporation_id: int,
    ) -> dict[str, Any] | None:
        """Return killboard activity when the feature is available."""
        return None

    def alliance_kill_activity(self, alliance_id: int) -> dict[str, Any] | None:
        """Return killboard activity when the feature is available."""
        return None

    def add_report(
        self,
        system: str,
        names: list[str],
        source: str = "ocr",
        confidence: float | None = None,
        note: str = "",
        seen_at: str | None = None,
    ) -> IntelReport:
        """Add a legacy hostile sighting report and persist it."""
        normalized_system = self._normalize_system(system)
        clean_names = self._normalize_names(names)
        if not clean_names:
            raise ValueError("names must contain at least one non-empty value")

        report = IntelReport(
            system=normalized_system,
            names=clean_names,
            source=source.strip() or "ocr",
            confidence=confidence,
            note=note.strip(),
            raw_text=note.strip(),
            seen_at=seen_at or utc_now_iso(),
        )
        with self._lock:
            self._ensure_system(normalized_system)
            self._reports.append(report)
            self._save_reports()
        return report

    def add_observation(self, observation: Observation | dict[str, Any]) -> Observation:
        """Add a canonical observation and persist it."""
        if isinstance(observation, dict):
            observation = Observation.from_payload(observation)

        observation.system_name = self._normalize_system(observation.system_name)
        observation.names = self._normalize_names(observation.names)
        observation.character_ids = self._normalize_ints(observation.character_ids)
        observation = self._enrich_observation(observation)
        observation.validate()

        report = IntelReport(
            report_id=observation.observation_id,
            system=observation.system_name,
            names=observation.names,
            source=observation.source.strip() or "api",
            source_instance=observation.source_instance.strip(),
            system_id=observation.system_id,
            character_ids=observation.character_ids,
            confidence=observation.confidence,
            note=observation.raw_text.strip(),
            raw_text=observation.raw_text.strip(),
            metadata=dict(observation.metadata),
            seen_at=observation.seen_at or utc_now_iso(),
            received_at=observation.received_at or utc_now_iso(),
        )
        with self._lock:
            duplicate = self._find_duplicate_observation(report)
            if duplicate is not None:
                self._apply_channel_active_state(duplicate)
                return duplicate.to_observation()
            self._ensure_system(report.system)
            self._reports.append(report)
            self._apply_channel_active_state(report)
            self._save_reports()
        return report.to_observation()

    def _report_from_observation(self, observation: Observation) -> IntelReport:
        return IntelReport(
            report_id=observation.observation_id,
            system=observation.system_name,
            names=observation.names,
            source=observation.source.strip() or "api",
            source_instance=observation.source_instance.strip(),
            system_id=observation.system_id,
            character_ids=observation.character_ids,
            confidence=observation.confidence,
            note=observation.raw_text.strip(),
            raw_text=observation.raw_text.strip(),
            metadata=dict(observation.metadata),
            seen_at=observation.seen_at or utc_now_iso(),
            received_at=observation.received_at or utc_now_iso(),
        )

    def _build_ocr_observation_report(
        self,
        *,
        source: str,
        source_instance: str,
        system_name: str,
        system_id: int | None,
        client_id: str,
        name: str,
        seen_at: str,
        metadata: dict[str, Any] | None = None,
        enrich: bool = True,
    ) -> tuple[IntelReport, Observation]:
        observation_metadata = {"client_id": client_id}
        observation_metadata.update(metadata or {})
        observation = Observation.from_payload(
            {
                "source": source,
                "source_instance": source_instance,
                "system_name": system_name,
                "system_id": system_id,
                "names": [name],
                "raw_text": name,
                "metadata": observation_metadata,
                "seen_at": seen_at,
            }
        )
        observation.system_name = self._normalize_system(observation.system_name)
        observation.names = self._normalize_names(observation.names)
        observation.character_ids = self._normalize_ints(observation.character_ids)
        if enrich:
            observation = self._enrich_observation(observation)
        else:
            observation.metadata["identity_status"] = "pending"
        observation.validate()
        report = self._report_from_observation(observation)
        return report, observation

    def _apply_cached_ocr_identity(
        self,
        observation: Observation,
    ) -> tuple[Observation, list[dict[str, Any]], bool, bool]:
        """Use cached ESI identity data without blocking snapshot ingestion."""
        resolver = self._resolver
        cached_name = getattr(resolver, "cached_name", None)
        if not callable(cached_name) or not observation.names:
            return observation, [], False, True

        original_name = observation.names[0]
        try:
            if getattr(resolver, "personnel_enabled", False):
                resolved, cache_status = cached_name(
                    original_name,
                    allow_stale=True,
                    allow_network=False,
                )
            else:
                resolved, cache_status = cached_name(original_name, allow_stale=True)
        except Exception:
            return observation, [], False, True
        cache_status = str(cache_status or "miss")
        if cache_status == "miss":
            return observation, [], False, True

        checked_at = utc_now_iso()
        resolution = {
            "attempted": True,
            "cache_status": cache_status,
            "character_name_count": 1,
            "resolved_character_count": 0,
            "system_name_matched": observation.system_id is not None,
        }
        needs_refresh = cache_status.startswith("stale")
        if resolved is None or str(resolved.category).casefold() != "character":
            resolution["unresolved_character_names"] = [original_name]
            observation.metadata["esi_resolution"] = resolution
            observation.metadata["identity_status"] = "unresolved"
            observation.metadata["identity_checked_at"] = checked_at
            return observation, [], True, needs_refresh

        canonical_name = str(resolved.name or original_name).strip() or original_name
        character_id = int(resolved.entity_id)
        observation.names = [canonical_name]
        observation.raw_text = canonical_name
        observation.character_ids = [character_id]
        resolution["resolved_character_count"] = 1
        resolution["resolved_character_names"] = [canonical_name]
        observation.metadata["esi_resolution"] = resolution
        observation.metadata["identity_status"] = "resolved"
        observation.metadata["identity_checked_at"] = checked_at

        profile = self._cached_ocr_character_profile(character_id)
        profiles = [profile] if profile is not None else []
        if profile is None:
            needs_refresh = True
        else:
            if str(profile.get("cache_status") or "").casefold() == "stale":
                needs_refresh = True
            esi_session = getattr(self._enricher, "esi_session", None)
            if (
                esi_session is not None
                and "contact_standing" not in profile
                and "standing" not in profile
            ):
                needs_refresh = True
            summary = self._active_character_profile_summary(profile)
            if summary:
                observation.metadata["character_profiles"] = [summary]
        return observation, profiles, True, needs_refresh

    def _cached_ocr_character_profile(
        self,
        character_id: int,
    ) -> dict[str, Any] | None:
        """Merge cached public and previously enriched profile data."""
        if getattr(self._resolver, "personnel_enabled", False):
            return self._resolver.cached_character_profile(character_id, allow_stale=True)
        character_id = int(character_id)
        profile: dict[str, Any] = {}
        cached_profile = getattr(self._resolver, "cached_character_profile", None)
        if callable(cached_profile):
            try:
                value = cached_profile(character_id, allow_stale=True)
            except Exception:
                value = None
            if isinstance(value, dict):
                profile.update(value)

        for item in self._active_intel.values():
            metadata = item.metadata if isinstance(item.metadata, dict) else {}
            rows = metadata.get("character_profiles")
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                if self._optional_int(row.get("character_id")) == character_id:
                    profile.update(row)

        memory_profile = self._character_profile_cache.get(character_id)
        if isinstance(memory_profile, dict):
            profile.update(memory_profile)
        if not profile:
            return None
        profile["character_id"] = character_id
        self._character_profile_cache[character_id] = dict(profile)
        return profile

    @personnel_task
    def _process_ocr_esi_task(
        self,
        task: _OcrEsiTask,
    ) -> None:
        archive_enabled = bool(getattr(self._resolver, "personnel_enabled", False))
        guard = None
        scorer_guard = self._scorer
        contacts_guard = self._enricher.contact_standings() if archive_enabled else None
        with self._lock:
            frame_guard = capture_guard(self._active_intel.values(), task.client_id)
            current_item = self._active_intel.get(task.active_id)
            if current_item is None or not current_item.active or task.report_id not in current_item.source_observation_ids:
                return
            if archive_enabled:
                current_item = self._active_intel.get(task.active_id)
                if current_item is None or not current_item.active or task.report_id not in current_item.source_observation_ids:
                    return
                guard = (current_item.first_seen_at, current_item.last_seen_at, current_item.system_name)
            current_report = next(
                (
                    report
                    for report in self._reports
                    if report.report_id == task.report_id
                ),
                None,
            )
            if current_report is None:
                return
            observation = current_report.to_observation()

        canonical_name = task.original_name if archive_enabled else self._canonicalize_ocr_name(task.original_name)
        observation.names = self._normalize_names([canonical_name])
        observation.raw_text = canonical_name
        observation = self._enrich_observation(observation)
        if task.force_profile_refresh and not archive_enabled:
            self._invalidate_ocr_character_profile_cache(observation)
        observation.validate()
        character_profiles = self._character_profiles_for_observation(observation)
        profile_summaries = [
            summary
            for summary in (
                self._active_character_profile_summary(profile)
                for profile in character_profiles
                if isinstance(profile, dict)
            )
            if summary
        ]
        if profile_summaries:
            observation.metadata["character_profiles"] = profile_summaries
            if archive_enabled:
                canonical_name = str(profile_summaries[0].get("name") or canonical_name)
                observation.names = [canonical_name]
        suppressed = self._observation_is_suppressed(
            observation,
            character_profiles=character_profiles,
        )
        checked_at = utc_now_iso()
        observation.metadata["identity_status"] = (
            "resolved" if observation.character_ids else "unresolved"
        )
        observation.metadata["identity_checked_at"] = checked_at
        enriched_report = self._report_from_observation(observation)
        # Enrichment may call the remote ESI Gateway. Finish that work before
        # taking the store-wide mutation lock so a slow gateway cannot block
        # heartbeats, hostile-presence uploads, or SSE snapshots.
        enriched_metadata = self._active_ocr_metadata(
            task.client_id,
            observation,
            checked_at=checked_at,
            character_profiles=character_profiles,
        )

        with self._lock:
            if not self._personnel_read_current():
                return
            current_item = self._active_intel.get(task.active_id)
            if (capture_guard(self._active_intel.values(), task.client_id) != frame_guard
                    or current_item is None or not current_item.active
                    or task.report_id not in current_item.source_observation_ids):
                return
            if archive_enabled:
                current_item = self._active_intel.get(task.active_id)
                runtime = self._personnel_runtime
                stale_profile = any(
                    any(profile.get(key) != (runtime.profile(profile["character_id"]) or {}).get(key)
                        for key in ("name", "revision", "affiliation_fetched_at"))
                    for profile in character_profiles if profile.get("character_id")
                )
                if (current_item is None or not current_item.active
                        or guard != (current_item.first_seen_at, current_item.last_seen_at, current_item.system_name)
                        or task.report_id not in current_item.source_observation_ids
                        or stale_profile or scorer_guard is not self._scorer
                        or contacts_guard != self._enricher.contact_standings()):
                    if current_item is not None and current_item.active and current_item.character_id:
                        with runtime._lock:
                            runtime._changed.add(current_item.character_id)
                        runtime._wake.set()
                    return
            report_index = next(
                (
                    index
                    for index, report in enumerate(self._reports)
                    if report.report_id == task.report_id
                ),
                None,
            )
            if report_index is None:
                return
            persisted_report = self._reports[report_index]
            enriched_report.stream_position = persisted_report.stream_position
            enriched_report.acknowledged_at = persisted_report.acknowledged_at
            enriched_report.acknowledged_by = persisted_report.acknowledged_by
            enriched_report.acknowledgement_note = (
                persisted_report.acknowledgement_note
            )
            self._reports[report_index] = enriched_report
            self._alert_cache.pop(task.report_id, None)

            item = self._active_intel.get(task.active_id)
            if item is None:
                item = next(
                    (
                        candidate
                        for candidate in self._active_intel.values()
                        if task.report_id in candidate.source_observation_ids
                    ),
                    None,
                )

            previous_active_id = task.active_id
            if item is not None:
                previous_active_id = item.active_id
                canonical_active_id = self._active_ocr_id(
                    task.client_id,
                    observation.system_name,
                    canonical_name,
                )
                if canonical_active_id != item.active_id:
                    existing = self._active_intel.get(canonical_active_id)
                    if existing is not None and existing is not item and existing.active:
                        existing.first_seen_at = min(
                            existing.first_seen_at,
                            item.first_seen_at,
                        )
                        existing.last_seen_at = max(
                            existing.last_seen_at,
                            item.last_seen_at,
                        )
                        existing.active = existing.active or item.active
                        for report_id in item.source_observation_ids:
                            if report_id not in existing.source_observation_ids:
                                existing.source_observation_ids.append(report_id)
                        self._active_intel.pop(item.active_id, None)
                        item = existing
                    elif existing is None:
                        self._active_intel.pop(item.active_id, None)
                        item.active_id = canonical_active_id
                        self._active_intel[canonical_active_id] = item

                item.name = canonical_name
                item.system_id = observation.system_id
                item.character_id = (
                    observation.character_ids[0]
                    if observation.character_ids
                    else None
                )
                current_icon_metadata = {
                    key: item.metadata[key]
                    for key in (
                        "hostile_icon_detected",
                        "hostile_icon_count",
                        "hostile_icon_seen_at",
                    )
                    if key in item.metadata
                }
                current_icon_seen_at = str(
                    current_icon_metadata.get("hostile_icon_seen_at") or ""
                )
                enriched_icon_seen_at = str(
                    enriched_metadata.get("hostile_icon_seen_at") or ""
                )
                if current_icon_seen_at and (
                    not enriched_icon_seen_at
                    or not self._channel_seen_after(
                        enriched_icon_seen_at,
                        current_icon_seen_at,
                    )
                ):
                    enriched_metadata.update(current_icon_metadata)
                # Identity enrichment owns profile fields, not the current
                # observation's authenticated source or query/capture scope.
                # Read under this lock so an intervening OCR refresh wins.
                for key in (_SEAT_ACCOUNT_ID_KEY, _SEAT_KEY_ID_KEY, "query_only", "capture"):
                    if key in item.metadata:
                        enriched_metadata[key] = copy.deepcopy(item.metadata[key])
                item.metadata = enriched_metadata
                item.metadata["identity_status"] = observation.metadata[
                    "identity_status"
                ]
                if suppressed and not archive_enabled:
                    item.active = False
                    item.left_at = item.last_seen_at or checked_at

            persistence_context = copy.deepcopy(
                self._ocr_esi_persistence_context()
            )
            persisted_report = copy.deepcopy(enriched_report)
            persisted_item = copy.deepcopy(item)
            # Reserve only after all fallible snapshot preparation succeeds;
            # otherwise an abandoned ticket would stall the FIFO forever.
            persistence_ticket = self._reserve_ocr_esi_persistence()

        self._persist_ocr_esi_result(
            persisted_report,
            persisted_item,
            previous_active_id=previous_active_id,
            persistence_ticket=persistence_ticket,
            persistence_context=persistence_context,
        )

        notifier = self._change_notifier
        if callable(notifier):
            try:
                notifier()
            except Exception:
                logger.exception("Asynchronous OCR identity change notification failed")

    def _invalidate_ocr_character_profile_cache(
        self,
        observation: Observation,
    ) -> None:
        """Drop cached OCR profiles before an explicitly queued ESI refresh."""
        character_ids = self._normalize_ints(observation.character_ids)
        if not character_ids:
            return

        resolver = self._resolver
        cache = getattr(resolver, "cache", None)
        invalidate = getattr(cache, "invalidate", None)
        with self._lock:
            for character_id in character_ids:
                self._character_profile_cache.pop(character_id, None)

            if not callable(invalidate):
                return

            changed = False
            for character_id in character_ids:
                try:
                    changed = bool(invalidate(f"character:{character_id}")) or changed
                except Exception:
                    logger.exception(
                        "Failed to invalidate ESI character cache for %s",
                        character_id,
                    )
            if changed:
                save = getattr(cache, "save", None)
                if callable(save):
                    try:
                        save()
                    except Exception:
                        logger.exception(
                            "Failed to persist ESI character cache invalidation"
                        )

    def _apply_hostile_icon_metadata(
        self,
        item: ActiveIntelItem,
        metadata: dict[str, Any],
    ) -> list[IntelReport]:
        """Refresh detector count state and promote newly verified red sightings."""
        if not metadata:
            return []
        current_seen_at = str(item.metadata.get("hostile_icon_seen_at") or "")
        next_seen_at = str(metadata.get("hostile_icon_seen_at") or "")
        if (
            current_seen_at
            and next_seen_at
            and self._channel_seen_after(current_seen_at, next_seen_at)
        ):
            return []
        was_detected = bool(item.metadata.get("hostile_icon_detected"))
        item.metadata.update(metadata)
        if was_detected or not metadata.get("hostile_icon_detected"):
            return []
        changed: list[IntelReport] = []
        report_ids = set(item.source_observation_ids)
        for report in self._reports:
            if report.report_id not in report_ids:
                continue
            report.metadata.update(metadata)
            self._alert_cache.pop(report.report_id, None)
            changed.append(report)
        return changed

    def _reserve_ocr_esi_persistence(self) -> Any:
        """Reserve ordered persistence while the mutation lock is held."""
        return None

    def _ocr_esi_persistence_context(self) -> Any:
        """Capture backend-specific causal state while mutation is locked."""
        return None

    def _persist_ocr_esi_result(
        self,
        report: IntelReport,
        item: ActiveIntelItem | None,
        *,
        previous_active_id: str,
        persistence_ticket: Any = None,
        persistence_context: Any = None,
    ) -> None:
        del (
            report,
            item,
            previous_active_id,
            persistence_ticket,
            persistence_context,
        )
        with self._lock:
            self._save_reports()

    def _enrich_observation(self, observation: Observation) -> Observation:
        """Optionally enrich an observation without blocking ingestion on failure."""
        if bool(observation.metadata.get("enrichment_deferred")):
            return observation
        observation = self._repair_channel_observation(observation)
        if self._resolver is None:
            return observation
        try:
            enriched = self._resolver.enrich_observation(observation)
        except Exception:
            return observation
        return enriched if isinstance(enriched, Observation) else observation

    def _repair_channel_observation(self, observation: Observation) -> Observation:
        if self._resolver is None or not hasattr(self._resolver, "resolve_names"):
            return observation
        if observation.source.strip().casefold() != "intel_channel":
            return observation
        if observation.system_name.strip().casefold() != "unknown":
            current_name = observation.system_name.strip()
            if current_name and observation.system_id is not None:
                return observation

        message = self._channel_message_body(observation)
        if not message:
            return observation

        candidates = extract_system_candidates(message)
        if not candidates:
            return observation
        try:
            resolved = self._resolver.resolve_names(candidates)
        except Exception:
            return observation

        system_matches = [
            item for item in resolved
            if str(getattr(item, "category", "")).casefold() == "solar_system"
        ]
        suppressed_names = self._prune_system_chain_names(observation, system_matches)
        repair_status = self._channel_repair_status(observation, system_matches)
        self._record_channel_resolution(
            observation,
            candidates,
            system_matches,
            repair_status,
            suppressed_names=suppressed_names,
        )
        resolved_system = self._pick_repair_system(observation, candidates, system_matches)
        if resolved_system is None:
            return observation

        previous_system_name = observation.system_name.strip()
        repaired_name = str(getattr(resolved_system, "name", "")).strip()
        repaired_id = self._optional_int(getattr(resolved_system, "entity_id", None))
        if not repaired_name or repaired_id is None:
            return observation

        observation.system_name = repaired_name
        observation.system_id = repaired_id
        self._record_channel_resolution(
            observation,
            candidates,
            system_matches,
            "repaired",
            repaired_from=previous_system_name,
            repaired_to=repaired_name,
            suppressed_names=suppressed_names,
        )
        self._reparse_channel_observation(observation, message)
        return observation

    def _channel_message_body(self, observation: Observation) -> str:
        raw_text = observation.raw_text.strip()
        if not raw_text:
            return ""
        sender = str(observation.metadata.get("sender") or "").strip()
        if sender:
            prefix = f"{sender}:"
            if raw_text.startswith(prefix):
                raw_text = raw_text[len(prefix):].strip()
            else:
                stripped = strip_repeated_sender_prefix(raw_text, sender)
                if stripped != raw_text:
                    raw_text = stripped
        inline_stripped = strip_inline_sender_prefix(raw_text)
        if inline_stripped != raw_text:
            return inline_stripped
        if ":" in raw_text:
            _, body = raw_text.split(":", 1)
            return body.strip()
        return raw_text

    def _pick_repair_system(
        self,
        observation: Observation,
        candidates: list[str],
        resolved: list[Any],
    ) -> Any | None:
        query = observation.system_name.strip().casefold()
        matches_by_name: dict[str, Any] = {}
        for item in resolved:
            name = str(getattr(item, "name", "")).strip()
            if not name:
                continue
            matches_by_name[name.casefold()] = item
        if query and query in matches_by_name:
            return None

        matched_candidates = []
        for candidate in candidates:
            item = matches_by_name.get(candidate.casefold())
            if item is not None:
                matched_candidates.append(item)
        unique_by_id: dict[int, Any] = {}
        for item in matched_candidates:
            entity_id = self._optional_int(getattr(item, "entity_id", None))
            if entity_id is not None and entity_id not in unique_by_id:
                unique_by_id[entity_id] = item
        if len(unique_by_id) != 1:
            return None
        return next(iter(unique_by_id.values()))

    def _channel_repair_status(
        self,
        observation: Observation,
        resolved: list[Any],
    ) -> str:
        query = observation.system_name.strip().casefold()
        matched_current = False
        unique_ids: set[int] = set()
        for item in resolved:
            name = str(getattr(item, "name", "")).strip()
            if name and name.casefold() == query:
                matched_current = True
            entity_id = self._optional_int(getattr(item, "entity_id", None))
            if entity_id is not None:
                unique_ids.add(entity_id)
        if matched_current:
            return "validated"
        if len(unique_ids) == 1:
            return "repaired"
        if unique_ids:
            return "ambiguous"
        return "no_match"

    def _prune_system_chain_names(
        self,
        observation: Observation,
        resolved: list[Any],
    ) -> list[str]:
        if not observation.names:
            return []
        system_tokens = self._resolved_system_token_set(resolved)
        if len(system_tokens) < 2:
            return []

        kept_names: list[str] = []
        suppressed_names: list[str] = []
        for name in observation.names:
            if self._is_system_chain_name(name, system_tokens):
                suppressed_names.append(name)
                continue
            kept_names.append(name)
        if suppressed_names:
            observation.names = kept_names
        return suppressed_names

    def _resolved_system_token_set(self, resolved: list[Any]) -> set[str]:
        tokens: set[str] = set()
        for item in resolved:
            name = str(getattr(item, "name", "")).strip()
            if not name:
                continue
            for part in name.split():
                token = part.strip().casefold()
                if token:
                    tokens.add(token)
        return tokens

    def _is_system_chain_name(
        self,
        name: str,
        system_tokens: set[str],
    ) -> bool:
        parts = [part.strip().casefold() for part in name.split() if part.strip()]
        return len(parts) >= 2 and all(part in system_tokens for part in parts)

    def _record_channel_resolution(
        self,
        observation: Observation,
        candidates: list[str],
        resolved: list[Any],
        status: str,
        repaired_from: str = "",
        repaired_to: str = "",
        suppressed_names: list[str] | None = None,
    ) -> None:
        metadata = dict(observation.metadata)
        resolution = self._resolution_metadata_dict(metadata.get("esi_resolution"))
        resolution["candidate_system_names"] = list(candidates)
        resolved_names = self._resolved_system_names(resolved)
        if resolved_names:
            resolution["resolved_system_candidates"] = resolved_names
        else:
            resolution.pop("resolved_system_candidates", None)
        resolution["system_repair_status"] = status
        if repaired_from and repaired_to:
            resolution["system_repaired_from"] = repaired_from
            resolution["system_repaired_to"] = repaired_to
        else:
            resolution.pop("system_repaired_from", None)
            resolution.pop("system_repaired_to", None)
        if suppressed_names:
            resolution["suppressed_name_candidates"] = list(suppressed_names)
        else:
            resolution.pop("suppressed_name_candidates", None)
        metadata["esi_resolution"] = resolution
        observation.metadata = metadata

    def _resolution_metadata_dict(self, value: Any) -> dict[str, Any]:
        return dict(value) if isinstance(value, dict) else {}

    def _resolved_system_names(self, resolved: list[Any]) -> list[str]:
        names: list[str] = []
        seen: set[str] = set()
        for item in resolved:
            name = str(getattr(item, "name", "")).strip()
            key = name.casefold()
            if not name or key in seen:
                continue
            seen.add(key)
            names.append(name)
        return names

    def _reparse_channel_observation(
        self,
        observation: Observation,
        message: str,
    ) -> None:
        rest = remove_system(message, observation.system_name)
        observation.names = self._normalize_names(extract_names(rest))
        metadata = dict(observation.metadata)
        self._set_optional_metadata(
            metadata,
            "hostile_count",
            extract_hostile_count(rest),
        )
        self._set_optional_metadata(
            metadata,
            "jump_count",
            extract_jump_count(rest),
        )
        self._set_optional_metadata(
            metadata,
            "direction",
            extract_direction(rest).strip(),
        )
        observation.metadata = metadata

    def _set_optional_metadata(
        self,
        metadata: dict[str, Any],
        key: str,
        value: Any,
    ) -> None:
        if value in {None, ""}:
            metadata.pop(key, None)
            return
        metadata[key] = value

    def list_reports(
        self,
        system: str | None = None,
        name: str | None = None,
        limit: int | None = None,
        include_suppressed: bool = False,
    ) -> list[dict[str, Any]]:
        """Return recent reports, optionally filtered by system or character."""
        report_items = self._visible_reports(
            self._reports_snapshot(),
            include_suppressed=include_suppressed,
        )
        reports = [report.to_dict() for report in report_items]
        return self._filter_report_like(reports, system=system, name=name, limit=limit)

    def list_observations(
        self,
        source: str | None = None,
        system: str | None = None,
        name: str | None = None,
        limit: int | None = None,
        include_suppressed: bool = False,
    ) -> list[dict[str, Any]]:
        """Return recent observations, optionally filtered by source/system/name."""
        source_query = source.strip().casefold() if source else ""
        report_items = self._visible_reports(
            self._reports_snapshot(),
            include_suppressed=include_suppressed,
        )
        observations = [
            report.to_observation().to_dict() for report in report_items
        ]

        filtered = []
        for observation in observations:
            if source_query and observation["source"].casefold() != source_query:
                continue
            filtered.append(observation)
        return self._filter_report_like(
            filtered,
            system=system,
            name=name,
            limit=limit,
            system_key="system_name",
        )

    def report_page(
        self,
        *,
        cursor: str = "",
        limit: int = 100,
        system: str | None = None,
        name: str | None = None,
        include_suppressed: bool = False,
    ) -> dict[str, Any]:
        """Return a deterministic keyset-paginated report page."""
        reports, next_cursor = self._report_page_items(
            cursor=cursor,
            limit=limit,
            system=system,
            name=name,
            include_suppressed=include_suppressed,
        )
        return {
            "reports": [report.to_dict() for report in reports],
            "next_cursor": next_cursor,
        }

    def observation_page(
        self,
        *,
        cursor: str = "",
        limit: int = 100,
        source: str | None = None,
        system: str | None = None,
        name: str | None = None,
        include_suppressed: bool = False,
    ) -> dict[str, Any]:
        """Return a deterministic keyset-paginated observation page."""
        reports, next_cursor = self._report_page_items(
            cursor=cursor,
            limit=limit,
            source=source,
            system=system,
            name=name,
            include_suppressed=include_suppressed,
        )
        return {
            "observations": [
                report.to_observation().to_dict() for report in reports
            ],
            "next_cursor": next_cursor,
        }

    def _report_page_items(
        self,
        *,
        cursor: str,
        limit: int,
        source: str | None = None,
        system: str | None = None,
        name: str | None = None,
        include_suppressed: bool = False,
    ) -> tuple[list[IntelReport], str]:
        limit = self._validate_page_limit(limit)
        anchor = self._decode_report_page_cursor(cursor)
        reports = sorted(
            self._reports_snapshot(),
            key=self._report_page_key,
            reverse=True,
        )
        visible = self._visible_reports(
            reports,
            include_suppressed=include_suppressed,
        )
        filtered = [
            report
            for report in visible
            if (anchor is None or self._report_page_key(report) < anchor)
            and self._report_matches_page_filters(
                report,
                source=source,
                system=system,
                name=name,
            )
        ]
        page = filtered[:limit]
        next_cursor = (
            self._encode_report_page_cursor(page[-1])
            if len(filtered) > limit and page
            else ""
        )
        return page, next_cursor

    def _report_matches_page_filters(
        self,
        report: IntelReport,
        *,
        source: str | None = None,
        system: str | None = None,
        name: str | None = None,
    ) -> bool:
        source_query = str(source or "").strip().casefold()
        system_query = str(system or "").strip().casefold()
        name_query = str(name or "").strip().casefold()
        if source_query and report.source.casefold() != source_query:
            return False
        if system_query and report.system.casefold() != system_query:
            return False
        return not name_query or any(
            value.casefold() == name_query for value in report.names
        )

    def _validate_page_limit(self, limit: int) -> int:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit must be a positive integer")
        if limit > 1000:
            raise ValueError("limit must not exceed 1000")
        return limit

    def _report_page_key(self, report: IntelReport) -> tuple[str, str, str]:
        return (
            str(report.seen_at or ""),
            str(report.received_at or ""),
            str(report.report_id or ""),
        )

    def _encode_report_page_cursor(self, report: IntelReport) -> str:
        payload = json.dumps(
            [1, *self._report_page_key(report)],
            ensure_ascii=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")

    def _decode_report_page_cursor(
        self,
        cursor: str,
    ) -> tuple[str, str, str] | None:
        token = str(cursor or "").strip()
        if not token:
            return None
        if len(token) > 2048:
            raise ValueError("invalid pagination cursor")
        try:
            padding = "=" * (-len(token) % 4)
            raw = base64.urlsafe_b64decode((token + padding).encode("ascii"))
            payload = json.loads(raw.decode("utf-8"))
        except (
            UnicodeDecodeError,
            UnicodeEncodeError,
            binascii.Error,
            json.JSONDecodeError,
            ValueError,
        ) as exc:
            raise ValueError("invalid pagination cursor") from exc
        if (
            not isinstance(payload, list)
            or len(payload) != 4
            or payload[0] != 1
            or not all(isinstance(value, str) for value in payload[1:])
            or any(len(value) > 256 for value in payload[1:])
            or not payload[3]
        ):
            raise ValueError("invalid pagination cursor")
        return payload[1], payload[2], payload[3]

    def record_ocr_snapshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Record one detector OCR snapshot and update active intel state."""
        if not in_scope(self, payload):
            return ignored_upload(self)
        client_id = str(payload.get("client_id") or "").strip()
        if not client_id:
            raise ValueError("client_id is required")

        source = "eve-sentry-detector"
        source_instance = (
            str(payload.get("source_instance") or client_id).strip() or client_id
        )
        system_name = self._normalize_system(
            str(payload.get("system_name") or payload.get("system") or "")
        )
        system_id = self._optional_int(payload.get("system_id"))
        seen_at = self._clean_snapshot_seen_at(payload.get("seen_at"))
        query_only = bool(str(payload.get("query_id") or "").strip())
        if query_only:
            # On-demand queries must never move or overwrite monitor rows.
            query_key = hashlib.sha256(str(payload["query_id"]).encode()).hexdigest()[:24]
            client_id = f"{client_id}:query:{query_key}"
        defer_esi = self._resolver is not None or self._enricher is not None
        names = self._normalize_ocr_names(
            payload.get("names"),
            resolve=not defer_esi,
        )
        snapshot_metadata = {"query_only": True} if query_only else {}
        source_metadata: dict[str, Any] = {}
        if not query_only:
            for field, private_field in (
                ("seat_account_id", _SEAT_ACCOUNT_ID_KEY),
                ("seat_key_id", _SEAT_KEY_ID_KEY),
            ):
                value = str(payload.get(field) or "").strip()
                if value:
                    source_metadata[private_field] = value
        capture = capture_payload(payload)
        if capture:
            snapshot_metadata["capture"] = capture
        raw_text = ", ".join(names)
        result = ActiveIntelSnapshotResult()
        seen_name_keys = {name.casefold() for name in names}
        changed_reports = False
        esi_tasks: list[_OcrEsiTask] = []
        with self._lock:
            if not in_scope(self, payload):
                return ignored_upload(self)
            if not query_only and not capture_is_current(self._active_intel.values(), client_id, capture, ocr=True):
                return {**result.to_dict(include_active=False), "accepted": False, "stale": True}
            presence_active = any(
                candidate.active
                and candidate.source == source
                and candidate.target_type == "system"
                and candidate.metadata.get("presence_only")
                and candidate.metadata.get("client_id") == client_id
                and candidate.system_name.casefold() == system_name.casefold()
                and max(
                    0,
                    self._optional_int(
                        candidate.metadata.get("hostile_icon_count")
                    )
                    or 0,
                )
                > 0
                for candidate in self._active_intel.values()
            )
            if not query_only and not presence_active:
                result.filtered += len(names)
                return result.to_dict(include_active=False)
            accepted, moved_items = self._transition_ocr_client_system(
                client_id,
                system_name,
                seen_at,
            )
            if not accepted:
                result.active = self.list_active_intel(source=source)
                return result.to_dict(include_active=False)
            result.expired += len(moved_items)

            if not query_only:
                record_roster_quality(self._active_intel.values(), client_id, system_name, capture, has_names=bool(names))

            for name in names:
                active_id = self._active_ocr_id(
                    client_id,
                    system_name,
                    name,
                )
                item = self._active_intel.get(active_id)
                if item is None or not item.active:
                    for candidate in self._active_intel.values():
                        if (
                            candidate.active
                            and candidate.source == source
                            and candidate.target_type == "character"
                            and candidate.metadata.get("client_id") == client_id
                            and candidate.system_name.casefold()
                            == system_name.casefold()
                            and candidate.name.casefold() == name.casefold()
                        ):
                            active_id = candidate.active_id
                            item = candidate
                            break
                if item is None or not item.active:
                    active_id = self._active_ocr_reentry_id(
                        client_id,
                        system_name,
                        name,
                        seen_at,
                    )
                    report, observation = self._build_ocr_observation_report(
                        source=source,
                        source_instance=source_instance,
                        system_name=system_name,
                        system_id=system_id,
                        client_id=client_id,
                        name=name,
                        seen_at=seen_at,
                        metadata=snapshot_metadata,
                        enrich=not defer_esi,
                    )
                    identity_cached = not defer_esi
                    needs_esi_refresh = defer_esi
                    character_profiles: list[dict[str, Any]] = []
                    if defer_esi:
                        (
                            observation,
                            character_profiles,
                            identity_cached,
                            needs_esi_refresh,
                        ) = self._apply_cached_ocr_identity(observation)
                        report = self._report_from_observation(observation)
                    duplicate = self._find_duplicate_observation(report)
                    if duplicate is not None:
                        observation = duplicate.to_observation()
                    else:
                        self._ensure_system(report.system)
                        self._reports.append(report)
                        changed_reports = True
                    if not defer_esi:
                        character_profiles = self._character_profiles_for_observation(
                            observation
                        )
                    if self._observation_is_suppressed(
                        observation,
                        character_profiles=character_profiles,
                    ) and not getattr(self._resolver, "personnel_enabled", False):
                        item = self._active_intel.get(active_id)
                        if item is not None and item.active:
                            item.active = False
                            item.left_at = seen_at
                        result.filtered += 1
                        continue
                    item_metadata = (
                        {
                            "client_id": client_id,
                            "identity_status": "pending",
                            **snapshot_metadata,
                        }
                        if defer_esi and not identity_cached
                        else self._active_ocr_metadata(
                            client_id,
                            observation,
                            checked_at=str(
                                observation.metadata.get("identity_checked_at") or ""
                            )
                            or None,
                            character_profiles=character_profiles,
                            cached_only=defer_esi and identity_cached,
                        )
                    )
                    if defer_esi and identity_cached:
                        item_metadata["identity_status"] = str(
                            observation.metadata.get("identity_status") or "unresolved"
                        )
                    item_metadata.update(snapshot_metadata)
                    item_metadata.update(source_metadata)
                    self._active_intel[active_id] = ActiveIntelItem(
                        active_id=active_id,
                        source=source,
                        source_instance=source_instance,
                        system_name=system_name,
                        system_id=system_id,
                        character_id=(
                            observation.character_ids[0]
                            if observation.character_ids
                            else None
                        ),
                        target_type="character",
                        name=(observation.names[0] if observation.names else name),
                        raw_text=raw_text,
                        metadata=item_metadata,
                        first_seen_at=seen_at,
                        last_seen_at=seen_at,
                        active=True,
                        seen_count=1,
                        source_observation_ids=[observation.observation_id],
                    )
                    if defer_esi and needs_esi_refresh:
                        esi_tasks.append(
                            _OcrEsiTask(
                                active_id=active_id,
                                report_id=observation.observation_id,
                                client_id=client_id,
                                original_name=name,
                                force_profile_refresh=(
                                    identity_cached and needs_esi_refresh
                                ),
                            )
                        )
                    result.created += 1
                    continue

                elapsed = self._seconds_between_iso(item.last_seen_at, seen_at)
                if elapsed is None or elapsed >= 0:
                    item.last_seen_at = seen_at
                    item.source_instance = source_instance
                    item.raw_text = raw_text
                item.active = True
                item.left_at = ""
                if self._apply_hostile_icon_metadata(item, snapshot_metadata):
                    changed_reports = True
                if source_metadata:
                    item.metadata.update(source_metadata)
                self._ocr_missing_counts.pop(item.active_id, None)
                result.refreshed += 1

            for item in self._active_intel.values():
                if not item.active:
                    continue
                if item.source != source:
                    continue
                if item.target_type != "character":
                    continue
                if item.metadata.get("client_id") != client_id:
                    continue
                if item.system_name.casefold() != system_name.casefold():
                    continue
                if item.name.casefold() in seen_name_keys:
                    continue

                if self._apply_hostile_icon_metadata(item, snapshot_metadata):
                    changed_reports = True

                elapsed = self._seconds_between_iso(item.last_seen_at, seen_at)
                missing_count = self._ocr_missing_counts.get(item.active_id, 0) + 1
                self._ocr_missing_counts[item.active_id] = missing_count
                if (
                    elapsed is None
                    or elapsed <= DEFAULT_OCR_GRACE_SECONDS
                    or missing_count < OCR_MISSING_CONFIRMATIONS
                ):
                    result.missing += 1
                    continue

                item.active = False
                item.left_at = seen_at
                self._ocr_missing_counts.pop(item.active_id, None)
                self._reset_ocr_alert_cooldown(item)
                result.expired += 1

            result.active = self.list_active_intel(source=source)
            if changed_reports:
                self._save_reports()

        for task in esi_tasks:
            self._esi_worker.submit(task.active_id, task)
        return result.to_dict(include_active=False)

    def record_hostile_presence(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Record the latest visual hostile count without creating pilot reports."""
        client_id = str(payload.get("client_id") or "").strip()
        if not client_id:
            raise ValueError("client_id is required")
        if "hostile_icon_count" not in payload:
            raise ValueError("hostile_icon_count is required")
        try:
            hostile_count = max(0, int(payload.get("hostile_icon_count")))
        except (TypeError, ValueError) as exc:
            raise ValueError("hostile_icon_count must be an integer") from exc

        source = "eve-sentry-detector"
        source_instance = (
            str(payload.get("source_instance") or client_id).strip() or client_id
        )
        system_name = self._normalize_system(
            str(payload.get("system_name") or payload.get("system") or "")
        )
        system_id = self._optional_int(payload.get("system_id"))
        seen_at = self._clean_snapshot_seen_at(payload.get("seen_at"))
        presence_version = max(
            0,
            self._optional_int(
                payload.get("presence_version", payload.get("sequence"))
            )
            or 0,
        )
        presence_state_id = str(
            payload.get("presence_state_id") or payload.get("snapshot_id") or ""
        ).strip()
        active_id = self._active_hostile_presence_id(client_id, system_name)
        result = ActiveIntelSnapshotResult()
        capture = capture_payload(payload)
        source_status = str(payload.get("source_status") or "active")
        if source_status not in {"active", "stopped", "departed"}:
            raise ValueError("source_status must be active, stopped or departed")
        if source_status != "active" and hostile_count != 0:
            raise ValueError("a stopped source must have a zero upload count")

        with self._lock:
            if not capture_is_current(self._active_intel.values(), client_id, capture):
                return {**result.to_dict(include_active=False), "accepted": False, "stale": True}
            accepted, moved_items = self._transition_ocr_client_system(
                client_id,
                system_name,
                seen_at,
            )
            if not accepted:
                response = result.to_dict(include_active=False)
                response.update(
                    {
                        "accepted": False,
                        "hostile_icon_count": hostile_count,
                        "seen_at": seen_at,
                    }
                )
                return response
            result.expired += len(moved_items)

            if not in_scope(self, payload):
                # The location transition must still retire this source's old
                # in-scope presence. Otherwise a legacy node can leave a ghost.
                return {**ignored_upload(self), "scope_expired": len(moved_items), "seen_at": seen_at}

            item = self._active_intel.get(active_id)
            if item is not None:
                existing_version = max(
                    0,
                    self._optional_int(item.metadata.get("presence_version")) or 0,
                )
                existing_state_id = str(
                    item.metadata.get("presence_state_id") or ""
                ).strip()
                if presence_version and existing_version > presence_version:
                    response = result.to_dict(include_active=False)
                    response.update(
                        {
                            "accepted": False,
                            "stale": True,
                            "hostile_icon_count": hostile_count,
                            "presence_version": presence_version,
                            "presence_state_id": presence_state_id,
                            "seen_at": seen_at,
                        }
                    )
                    return response
                if (
                    presence_version
                    and existing_version == presence_version
                    and (
                        not presence_state_id
                        or not existing_state_id
                        or existing_state_id == presence_state_id
                    )
                ):
                    response = result.to_dict(include_active=False)
                    response.update(
                        {
                            "accepted": True,
                            "duplicate": True,
                            "hostile_icon_count": max(
                                0,
                                self._optional_int(
                                    item.metadata.get("hostile_icon_count")
                                )
                                or 0,
                            ),
                            "presence_version": presence_version,
                            "presence_state_id": presence_state_id,
                            "seen_at": str(item.last_seen_at or seen_at),
                        }
                    )
                    return response
            if item is not None and self._channel_seen_after(item.last_seen_at, seen_at):
                response = result.to_dict(include_active=False)
                response.update(
                    {
                        "accepted": False,
                        "hostile_icon_count": hostile_count,
                        "seen_at": seen_at,
                    }
                )
                return response

            metadata = {
                "client_id": client_id,
                "presence_only": True,
                "hostile_icon_detected": hostile_count > 0,
                "hostile_icon_count": hostile_count,
                "hostile_icon_seen_at": seen_at,
                "presence_version": presence_version,
                "presence_state_id": presence_state_id,
                "captured_at": str(payload.get("captured_at") or seen_at),
            }
            # Seat attribution is attached by the authenticated HTTP layer.
            # Keep it server-private so authority and billing can distinguish
            # reused local runtime IDs without trusting client-supplied IDs.
            for field, private_field in (
                ("seat_account_id", _SEAT_ACCOUNT_ID_KEY),
                ("seat_key_id", _SEAT_KEY_ID_KEY),
            ):
                value = str(payload.get(field) or "").strip()
                if value:
                    metadata[private_field] = value
            if source_status != "active":
                metadata["left_reason"] = "monitor_stopped" if source_status == "stopped" else "system_changed"
            from app.server.source_authority import is_resident_presence, next_join_order
            metadata["source_join_order"] = (
                int(item.metadata.get("source_join_order") or 0)
                if item is not None and is_resident_presence(item)
                else next_join_order(self._active_intel.values())
            )
            if capture:
                previous_capture = item.metadata.get("capture") if item is not None else None
                if (previous_capture and previous_capture["session_id"] == capture["session_id"]
                        and previous_capture["session_epoch"] == capture["session_epoch"]):
                    metadata["roster_quality_samples"] = list(item.metadata.get("roster_quality_samples") or [])
                    metadata["roster_quality_fingerprint"] = item.metadata.get("roster_quality_fingerprint")
                    for key in ("roster_has_names", "roster_observed_at", "roster_missing_since",
                                "roster_missing_frames", "roster_wait_sequence", "authority_change_reason"):
                        if key in item.metadata:
                            metadata[key] = item.metadata[key]
                else:
                    metadata["source_join_order"] = next_join_order(self._active_intel.values())
                    # A restarted monitor cannot inherit an old session's roster.
                    for candidate in self._active_intel.values():
                        if candidate.source == source and candidate.metadata.get("client_id") == client_id and candidate.target_type == "character":
                            candidate.active = False
                            candidate.left_at = seen_at
                metadata["capture"] = capture
                metadata["capture_received_at"] = time.time()
            if hostile_count == 0:
                for candidate in self._active_intel.values():
                    if not candidate.active or candidate.source != source:
                        continue
                    if candidate.metadata.get("client_id") != client_id:
                        continue
                    if candidate.system_name.casefold() != system_name.casefold():
                        continue
                    if self._channel_seen_after(candidate.last_seen_at, seen_at):
                        continue
                    candidate.active = False
                    candidate.left_at = seen_at
                    self._ocr_missing_counts.pop(candidate.active_id, None)
                    self._reset_ocr_alert_cooldown(candidate)
                    result.expired += 1

                if item is None:
                    self._active_intel[active_id] = ActiveIntelItem(
                        active_id=active_id,
                        source=source,
                        source_instance=source_instance,
                        system_name=system_name,
                        system_id=system_id,
                        target_type="system",
                        metadata=metadata,
                        first_seen_at=seen_at,
                        last_seen_at=seen_at,
                        left_at=seen_at,
                        active=False,
                    )
                else:
                    item.source_instance = source_instance
                    item.system_id = system_id
                    item.metadata = metadata
                    item.last_seen_at = seen_at
                    item.left_at = seen_at
                    item.active = False
                update_roster_wait(self._active_intel[active_id], time.time())
                response = result.to_dict(include_active=False)
                response.update(
                    {
                        "accepted": True,
                        "hostile_icon_count": 0,
                        "presence_version": presence_version,
                        "presence_state_id": presence_state_id,
                        "seen_at": seen_at,
                    }
                )
                return response

            self._ensure_system(system_name)
            if item is None:
                self._active_intel[active_id] = ActiveIntelItem(
                    active_id=active_id,
                    source=source,
                    source_instance=source_instance,
                    system_name=system_name,
                    system_id=system_id,
                    target_type="system",
                    metadata=metadata,
                    first_seen_at=seen_at,
                    last_seen_at=seen_at,
                    active=True,
                )
                result.created = 1
            else:
                was_active = item.active
                item.source_instance = source_instance
                item.system_id = system_id
                item.metadata = metadata
                if not was_active:
                    item.first_seen_at = seen_at
                item.last_seen_at = seen_at
                item.left_at = ""
                item.cleared_at = ""
                item.active = True
                item.seen_count = item.seen_count + 1 if was_active else 1
                result.refreshed = 1

            now = time.time()
            update_roster_wait(self._active_intel[active_id], now)
            reconcile_missing_roster(self._active_intel.values(), system_name, now)
            response = result.to_dict(include_active=False)
            response.update(
                {
                    "accepted": True,
                    "hostile_icon_count": hostile_count,
                    "presence_version": presence_version,
                    "presence_state_id": presence_state_id,
                    "seen_at": seen_at,
                }
            )
            return response

    def list_active_intel(
        self,
        source: str = "",
        system: str = "",
        active: bool = True,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return active intel items ordered by most recent sighting first."""
        self.expire_active_intel()
        source_query = source.strip().casefold()
        system_query = system.strip().casefold()
        with self._lock:
            items = [item.to_dict() for item in self._active_intel.values()]

        filtered = []
        for item in items:
            if bool(item["active"]) is not active:
                continue
            if source_query and item["source"].casefold() != source_query:
                continue
            if system_query and item["system_name"].casefold() != system_query:
                continue
            filtered.append(item)

        filtered.sort(key=lambda item: item["last_seen_at"], reverse=True)
        if limit is not None:
            filtered = filtered[:max(0, limit)]
        return filtered

    def list_hostile_waves(
        self,
        since: str = "",
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return persisted hostile-system wave lifecycles when supported."""
        return []

    def expire_active_intel(self, now: str | None = None) -> int:
        """Mark active TTL-based intel inactive once its expiry passes."""
        left_at = str(now or utc_now_iso()).strip()
        now_at = self._parse_timestamp(left_at)
        if now_at is None:
            return 0

        expired = 0
        with self._lock:
            for item in self._active_intel.values():
                if not item.active or not item.expires_at:
                    continue
                expires_at = self._parse_timestamp(item.expires_at)
                if expires_at is None or now_at <= expires_at:
                    continue
                item.active = False
                item.left_at = left_at
                self._reset_ocr_alert_cooldown(item)
                expired += 1
            expired += self._expire_stale_detector_ocr_active_intel(left_at)
        return expired

    def list_alerts(
        self,
        since: str | None = None,
        limit: int | None = None,
        acknowledged: bool | None = None,
        min_score: int | None = None,
        min_level: str | None = None,
        include_since: bool = False,
    ) -> list[dict[str, Any]]:
        """Return generated phase-1 threat events from stored observations."""
        return self._alerts_from_reports(
            self._reports_snapshot(),
            since=since,
            limit=limit,
            acknowledged=acknowledged,
            min_score=min_score,
            min_level=min_level,
            include_since=include_since,
        )

    def resolve_alert_stream_cursor(
        self,
        alert_id: str,
    ) -> tuple[int, str] | None:
        """Return the stable report cursor represented by an alert id."""
        alert_id = str(alert_id or "").strip()
        if not alert_id:
            return None
        # The normal event id is derived directly from the persisted report id.
        # Resolve this cheap, deterministic form before rebuilding an alert;
        # rebuilding can invoke scoring and live enrichment (including zKill).
        is_standard_event = alert_id.startswith("evt_")
        report_id = alert_id[4:] if is_standard_event else ""
        for report in self._reports_snapshot():
            if is_standard_event and report.report_id == report_id:
                return self._report_stream_cursor(report)
            alert = self._alert_from_report(report)
            if alert is None:
                continue
            alert_data = self._alert_to_dict(report, alert)
            if self._alert_matches(alert_id, report, alert_data):
                return self._report_stream_cursor(report)
        return None

    def list_alert_stream_page(
        self,
        *,
        after: tuple[int, str] | None = None,
        since: str = "",
        include_since: bool = False,
        limit: int = 50,
        min_score: int | None = None,
        min_level: str | None = None,
    ) -> list[tuple[tuple[int, str], dict[str, Any]]]:
        """Return the next oldest alert page after a stable stream cursor."""
        page_limit = max(0, int(limit))
        if page_limit == 0:
            return []

        since_query = str(since or "").strip()
        min_score_value = self._optional_score(min_score)
        min_level_rank = self._alert_level_rank(min_level)
        newest_page = after is None and not since_query
        reports = sorted(
            self._reports_snapshot(),
            key=self._report_stream_cursor,
            reverse=newest_page,
        )
        page: list[tuple[tuple[int, str], dict[str, Any]]] = []
        for report in reports:
            cursor = self._report_stream_cursor(report)
            if after is not None and cursor <= after:
                continue
            if after is None and since_query:
                in_window = (
                    report.received_at >= since_query
                    if include_since
                    else report.received_at > since_query
                )
                if not in_window:
                    continue
            alert = self._alert_from_report(report)
            if alert is None:
                continue
            alert_data = self._alert_to_dict(report, alert)
            if not self._alert_passes_filters(
                alert_data,
                acknowledged=None,
                min_score=min_score_value,
                min_level_rank=min_level_rank,
            ):
                continue
            page.append((cursor, alert_data))
            if len(page) >= page_limit:
                break
        return list(reversed(page)) if newest_page else page

    @staticmethod
    def _report_stream_cursor(report: IntelReport) -> tuple[int, str]:
        return (
            max(0, int(report.stream_position)),
            str(report.report_id or ""),
        )

    def _alerts_from_reports(
        self,
        reports: list[IntelReport],
        *,
        since: str | None = None,
        limit: int | None = None,
        acknowledged: bool | None = None,
        min_score: int | None = None,
        min_level: str | None = None,
        include_since: bool = False,
    ) -> list[dict[str, Any]]:
        """Generate recent alerts without scoring reports outside the query window."""
        since_query = since.strip() if since else ""
        min_score_value = self._optional_score(min_score)
        min_level_rank = self._alert_level_rank(min_level)
        if limit is not None and limit <= 0:
            return []

        ordered_reports = sorted(
            reports,
            key=lambda report: str(report.received_at or report.seen_at),
            reverse=True,
        )
        alerts: list[dict[str, Any]] = []
        for report in ordered_reports:
            report_created_at = str(report.received_at or report.seen_at)
            if since_query:
                in_window = (
                    report_created_at >= since_query
                    if include_since
                    else report_created_at > since_query
                )
                if not in_window:
                    continue
            alert = self._alert_from_report(report)
            if alert is not None:
                alert_data = self._alert_to_dict(report, alert)
                if self._alert_passes_filters(
                    alert_data,
                    acknowledged=acknowledged,
                    min_score=min_score_value,
                    min_level_rank=min_level_rank,
                ):
                    alerts.append(alert_data)
                    if limit is not None and len(alerts) >= limit:
                        break
        return alerts

    def alert_for_observation(self, observation_id: str) -> dict[str, Any] | None:
        """Return the alert derived from one observation without scanning alerts."""
        observation_id = str(observation_id or "").strip()
        if not observation_id:
            return None
        for report in reversed(self._reports_snapshot()):
            if report.report_id != observation_id:
                continue
            alert = self._alert_from_report(report)
            return self._alert_to_dict(report, alert) if alert is not None else None
        return None

    def character_intel(
        self,
        character_id: int,
        since: str | None = None,
        limit: int | None = None,
        acknowledged: bool | None = None,
        min_score: int | None = None,
        min_level: str | None = None,
    ) -> dict[str, Any] | None:
        """Return observations, alerts, and enrichment for one character."""
        character_id = self._optional_int(character_id)
        if character_id is None:
            return None
        reports = self._visible_reports(self._reports_for_character_id(character_id))
        observations = [report.to_observation().to_dict() for report in reports]
        alerts = self._alerts_from_reports(
            reports,
            since=since,
            limit=limit,
            acknowledged=acknowledged,
            min_score=min_score,
            min_level=min_level,
        )
        observations = self._limit_recent_items(observations, "seen_at", limit)
        profile = self.character_profile(character_id)
        return self._intel_payload(
            entity_type="character",
            entity_id=character_id,
            observations=observations,
            alerts=alerts,
            profile=profile,
            activity=self.character_kill_activity(character_id),
            since=since,
            limit=limit,
            acknowledged=acknowledged,
            min_score=min_score,
            min_level=min_level,
        )

    def system_intel(
        self,
        system_id: int,
        since: str | None = None,
        limit: int | None = None,
        acknowledged: bool | None = None,
        min_score: int | None = None,
        min_level: str | None = None,
    ) -> dict[str, Any] | None:
        """Return observations, alerts, and enrichment for one solar system."""
        system_id = self._optional_int(system_id)
        if system_id is None:
            return None
        reports = self._visible_reports(self._reports_for_system_id(system_id))
        observations = [report.to_observation().to_dict() for report in reports]
        alerts = self._alerts_from_reports(
            reports,
            since=since,
            limit=limit,
            acknowledged=acknowledged,
            min_score=min_score,
            min_level=min_level,
        )
        observations = self._limit_recent_items(observations, "seen_at", limit)
        profile = self.system_profile(system_id)
        return self._intel_payload(
            entity_type="system",
            entity_id=system_id,
            observations=observations,
            alerts=alerts,
            profile=profile,
            activity=self.system_kill_activity(system_id),
            since=since,
            limit=limit,
            acknowledged=acknowledged,
            min_score=min_score,
            min_level=min_level,
        )

    def corporation_intel(
        self,
        corporation_id: int,
        since: str | None = None,
        limit: int | None = None,
        acknowledged: bool | None = None,
        min_score: int | None = None,
        min_level: str | None = None,
    ) -> dict[str, Any] | None:
        """Return observations, alerts, and enrichment for one corporation."""
        corporation_id = self._optional_int(corporation_id)
        if corporation_id is None:
            return None
        observations, alerts = self._intel_by_affiliation(
            "corporation_id",
            corporation_id,
            since=since,
            acknowledged=acknowledged,
            min_score=min_score,
            min_level=min_level,
        )
        observations = self._limit_recent_items(observations, "seen_at", limit)
        alerts = self._limit_recent_items(alerts, "created_at", limit)
        return self._intel_payload(
            entity_type="corporation",
            entity_id=corporation_id,
            observations=observations,
            alerts=alerts,
            profile={"corporation_id": corporation_id},
            activity=self.corporation_kill_activity(corporation_id),
            since=since,
            limit=limit,
            acknowledged=acknowledged,
            min_score=min_score,
            min_level=min_level,
        )

    def alliance_intel(
        self,
        alliance_id: int,
        since: str | None = None,
        limit: int | None = None,
        acknowledged: bool | None = None,
        min_score: int | None = None,
        min_level: str | None = None,
    ) -> dict[str, Any] | None:
        """Return observations, alerts, and enrichment for one alliance."""
        alliance_id = self._optional_int(alliance_id)
        if alliance_id is None:
            return None
        observations, alerts = self._intel_by_affiliation(
            "alliance_id",
            alliance_id,
            since=since,
            acknowledged=acknowledged,
            min_score=min_score,
            min_level=min_level,
        )
        observations = self._limit_recent_items(observations, "seen_at", limit)
        alerts = self._limit_recent_items(alerts, "created_at", limit)
        return self._intel_payload(
            entity_type="alliance",
            entity_id=alliance_id,
            observations=observations,
            alerts=alerts,
            profile={"alliance_id": alliance_id},
            activity=self.alliance_kill_activity(alliance_id),
            since=since,
            limit=limit,
            acknowledged=acknowledged,
            min_score=min_score,
            min_level=min_level,
        )

    def alert_detail(self, alert_id: str) -> dict[str, Any] | None:
        """Return one alert with its source observation and explanation context."""
        alert_id = str(alert_id or "").strip()
        if not alert_id:
            return None

        for report in self._reports_snapshot():
            alert = self._alert_from_report(report)
            if alert is None:
                continue
            alert_data = self._alert_to_dict(report, alert)
            if not self._alert_matches(alert_id, report, alert_data):
                continue
            observation = report.to_observation()
            context = self._alert_context(observation)
            degraded_sources = self._alert_degraded_sources(observation, context)
            explanation = self._alert_explanation(
                alert_data,
                observation,
                context,
                degraded_sources=degraded_sources,
            )
            return {
                "schema_version": "alert_detail.v1",
                "alert": alert_data,
                "observation": observation.to_dict(),
                "entities": self._alert_entities(observation, context),
                "context": context,
                "explanation": explanation,
            }
        return None

    def alert_cursor(self, alert_id: str) -> str:
        """Return the created_at cursor for an alert id, if it is known."""
        alert_id = str(alert_id or "").strip()
        if not alert_id:
            return ""

        for report in self._reports_snapshot():
            alert = self._alert_from_report(report)
            if alert is None:
                continue
            alert_data = self._alert_to_dict(report, alert)
            if self._alert_matches(alert_id, report, alert_data):
                return str(alert_data.get("created_at") or "")
        return ""

    def ack_alert(
        self,
        alert_id: str,
        acknowledged_by: str = "",
        note: str = "",
        acknowledged_at: str | None = None,
    ) -> dict[str, Any] | None:
        """Mark a generated threat event as acknowledged."""
        alert_id = str(alert_id or "").strip()
        if not alert_id:
            return None

        with self._lock:
            matched_report: IntelReport | None = None
            matched_alert: ThreatEvent | None = None

            for report in self._reports:
                if (
                    report.report_id == alert_id
                    or f"evt_{report.report_id}" == alert_id
                ):
                    matched_report = report
                    break

            if matched_report is None:
                for report in self._reports:
                    alert = self._alert_from_report(report)
                    if alert is not None and alert.event_id == alert_id:
                        matched_report = report
                        matched_alert = alert
                        break

            if matched_report is None:
                return None

            matched_alert = matched_alert or self._alert_from_report(matched_report)
            if matched_alert is None:
                return None

            matched_report.acknowledged_at = (
                str(acknowledged_at or "").strip()
                or matched_report.acknowledged_at
                or utc_now_iso()
            )
            matched_report.acknowledged_by = (
                str(acknowledged_by or "").strip()
                or matched_report.acknowledged_by
            )
            matched_report.acknowledgement_note = (
                str(note or "").strip()
                or matched_report.acknowledgement_note
            )
            self._save_reports()
            return self._alert_to_dict(matched_report, matched_alert)

    def delete_report(self, report_id: str) -> bool:
        """Delete a report by id. Returns True when a report was removed."""
        report_id = report_id.strip()
        if not report_id:
            return False

        with self._lock:
            original_count = len(self._reports)
            self._reports = [
                report for report in self._reports if report.report_id != report_id
            ]
            if len(self._reports) == original_count:
                return False
            self._alert_cache.pop(report_id, None)
            self._save_reports()
            return True

    def prune_reports_older_than(
        self,
        retention_days: int,
        *,
        now: str | None = None,
    ) -> int:
        """Delete reports received before the configured retention window."""
        if isinstance(retention_days, bool) or not isinstance(retention_days, int):
            raise ValueError("retention_days must be an integer")
        if retention_days < 0:
            raise ValueError("retention_days must not be negative")
        if retention_days == 0:
            return 0

        now_at = self._parse_timestamp(now or utc_now_iso())
        if now_at is None:
            raise ValueError("now must be an ISO timestamp")
        cutoff = now_at - timedelta(days=retention_days)

        with self._lock:
            protected_ids = {
                report_id
                for item in self._active_intel.values()
                if item.active
                for report_id in item.source_observation_ids
            }
            retained: list[IntelReport] = []
            removed_ids: list[str] = []
            for report in self._reports:
                received_at = self._parse_timestamp(
                    report.received_at or report.seen_at
                )
                if (
                    report.report_id in protected_ids
                    or received_at is None
                    or received_at >= cutoff
                ):
                    retained.append(report)
                else:
                    removed_ids.append(report.report_id)

            if not removed_ids:
                return 0

            previous_reports = self._reports
            self._reports = retained
            try:
                self._persist_pruned_reports(removed_ids)
            except Exception:
                self._reports = previous_reports
                raise
            for report_id in removed_ids:
                self._alert_cache.pop(report_id, None)
            return len(removed_ids)

    def _persist_pruned_reports(self, report_ids: list[str]) -> None:
        """Persist report pruning for the file-backed store."""
        _ = report_ids
        self._save_reports()

    def record_heartbeat(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Record one client heartbeat in memory for runtime diagnostics."""
        client_id = str(payload.get("client_id") or "").strip()
        if not client_id:
            raise ValueError("client_id is required")

        client_type = str(payload.get("client_type") or "client").strip() or "client"
        label = str(payload.get("label") or client_id).strip() or client_id
        status = str(payload.get("status") or "running").strip() or "running"
        seen_at = str(payload.get("seen_at") or utc_now_iso()).strip() or utc_now_iso()
        interval_seconds = self._clean_non_negative_float(
            payload.get("heartbeat_interval_seconds", 0),
            "heartbeat_interval_seconds",
        )
        details = payload.get("details")
        if details is not None and not isinstance(details, dict):
            raise ValueError("details must be a JSON object")

        heartbeat_details = dict(details or {})
        heartbeat_details.pop("pilot_positions_at", None)
        for private_key in _DETECTOR_PRIVATE_DETAIL_KEYS:
            heartbeat_details.pop(private_key, None)
        if client_type == "detector_client" and isinstance(heartbeat_details.get("pilot_positions"), list):
            heartbeat_details[_PILOT_POSITIONS_RECEIVED_AT_KEY] = utc_now_iso()
        seat_account_id = str(payload.get("seat_account_id") or "").strip()
        seat_key_id = str(payload.get("seat_key_id") or "").strip()
        if seat_account_id:
            heartbeat_details[_SEAT_ACCOUNT_ID_KEY] = seat_account_id
        if seat_key_id:
            heartbeat_details[_SEAT_KEY_ID_KEY] = seat_key_id
        heartbeat = {
            "client_id": client_id,
            "client_type": client_type,
            "label": label,
            "status": status,
            "seen_at": seen_at,
            "heartbeat_interval_seconds": interval_seconds,
            "details": heartbeat_details,
            "user_id": str(payload.get("user_id") or "").strip(),
            "api_key_id": str(payload.get("api_key_id") or "").strip(),
            "remote_ip": str(payload.get("remote_ip") or "").strip(),
        }
        with self._lock:
            existing = self._heartbeats.get(client_id)
            existing_user_id = str(
                (existing or {}).get("user_id") or ""
            ).strip()
            new_user_id = str(heartbeat.get("user_id") or "").strip()
            if existing_user_id and existing_user_id != new_user_id:
                existing_status = str((existing or {}).get("status") or "").strip().casefold()
                existing_seen_at = str((existing or {}).get("seen_at") or "").strip()
                existing_interval = max(
                    1.0,
                    self._clean_non_negative_float(
                        (existing or {}).get("heartbeat_interval_seconds", 0),
                        "heartbeat_interval_seconds",
                    )
                    or 10.0,
                )
                existing_age = self._heartbeat_age_seconds(existing_seen_at)
                reclaim_after = max(30.0, existing_interval * 3.0 + min(5.0, existing_interval * 0.5))
                if existing_status not in {"stopped", "offline", "error"} and (
                    existing_age is None or existing_age <= reclaim_after
                ):
                    raise HeartbeatOwnershipConflict(
                        "client_id is already owned by another active user"
                    )
                # A persisted heartbeat can outlive the process that created
                # it. Reclaim stale ownership for the new authenticated
                # client instead of forcing a user to change a local ID after
                # a crash, reinstall, or key rotation.
                self._heartbeats.pop(client_id, None)
                existing = None
            if client_type == "detector_client":
                existing_details = (
                    (existing or {}).get("details")
                    if isinstance((existing or {}).get("details"), dict)
                    else {}
                )
                target_ids = self._authoritative_detector_target_ids(
                    client_id,
                    heartbeat_details,
                )
                if target_ids is not None:
                    previous_target_ids = self._detector_private_target_ids(
                        client_id,
                        existing_details,
                    )
                    missing_targets = self._detector_private_missing_targets(
                        client_id,
                        existing_details,
                    )
                    known_target_ids = (
                        previous_target_ids
                        | set(missing_targets)
                        | self._active_detector_child_ids(client_id)
                    )
                    for target_id in target_ids:
                        missing_targets.pop(target_id, None)
                    for target_id in known_target_ids - target_ids:
                        missing_targets.setdefault(target_id, seen_at)
                    heartbeat_details[_DETECTOR_MONITOR_TARGET_IDS_KEY] = sorted(
                        target_ids
                    )
                    if missing_targets:
                        heartbeat_details[_DETECTOR_MISSING_TARGETS_KEY] = dict(
                            sorted(missing_targets.items())
                        )
                else:
                    for private_key in (
                        _DETECTOR_MONITOR_TARGET_IDS_KEY,
                        _DETECTOR_MISSING_TARGETS_KEY,
                    ):
                        if private_key in existing_details:
                            heartbeat_details[private_key] = existing_details[private_key]
                stopped_at = str(
                    existing_details.get(_DETECTOR_MONITOR_STOPPED_AT_KEY) or ""
                ).strip()
                monitoring = heartbeat_details.get("monitoring")
                if monitoring is True:
                    stopped_at = ""
                elif not stopped_at and monitoring is False and str(
                    heartbeat_details.get("last_action") or ""
                ).strip() == "monitor_stopped":
                    stopped_at = seen_at
                if stopped_at:
                    heartbeat_details[_DETECTOR_MONITOR_STOPPED_AT_KEY] = stopped_at
            self._heartbeats[client_id] = heartbeat
        return self._heartbeat_view(heartbeat)

    def refresh_detector_heartbeat(
        self,
        upload_client_id: str,
    ) -> dict[str, Any] | None:
        """Refresh the parent detector heartbeat after a successful upload."""
        target_client_id = str(upload_client_id or "").strip()
        if not target_client_id:
            return None

        with self._lock:
            heartbeat = self._heartbeats.get(target_client_id)
            if (
                heartbeat is None
                or str(heartbeat.get("client_type") or "").strip()
                != "detector_client"
            ):
                heartbeat = None
                for candidate in self._heartbeats.values():
                    if (
                        str(candidate.get("client_type") or "").strip()
                        != "detector_client"
                    ):
                        continue
                    details = candidate.get("details")
                    if not isinstance(details, dict):
                        continue
                    targets = details.get("targets")
                    if not isinstance(targets, list):
                        continue
                    if any(
                        isinstance(target, dict)
                        and str(target.get("client_id") or "").strip()
                        == target_client_id
                        for target in targets
                    ):
                        heartbeat = candidate
                        break
            if heartbeat is None:
                return None

            heartbeat["seen_at"] = utc_now_iso()
            return self._heartbeat_view(heartbeat)

    def list_heartbeats(self) -> list[dict[str, Any]]:
        """Return recent client heartbeat states ordered by newest first."""
        with self._lock:
            items = [self._heartbeat_view(item) for item in self._heartbeats.values()]
        return sorted(items, key=lambda item: str(item.get("seen_at") or ""), reverse=True)

    def heartbeat_snapshot(self) -> dict[str, Any]:
        """Return heartbeat list plus aggregate summary for runtime diagnostics."""
        items = self.list_heartbeats()
        return {
            "heartbeats": items,
            "count": len(items),
            "summary": self._heartbeat_summary_from_items(items),
        }

    def management_heartbeat_snapshot(self) -> dict[str, Any]:
        """Return heartbeat state with server-owned credential attribution."""
        with self._lock:
            items = []
            for heartbeat in self._heartbeats.values():
                item = self._heartbeat_view(heartbeat)
                item.update(
                    {
                        "user_id": str(heartbeat.get("user_id") or "").strip(),
                        "api_key_id": str(
                            heartbeat.get("api_key_id") or ""
                        ).strip(),
                        "remote_ip": str(
                            heartbeat.get("remote_ip") or ""
                        ).strip(),
                    }
                )
                items.append(item)
        items.sort(
            key=lambda item: str(item.get("seen_at") or ""),
            reverse=True,
        )
        return {
            "heartbeats": items,
            "count": len(items),
            "summary": self._heartbeat_summary_from_items(items),
        }

    def heartbeat_summary(self) -> dict[str, Any]:
        """Return aggregate client heartbeat status for health and dashboards."""
        return self._heartbeat_summary_from_items(self.list_heartbeats())

    def _heartbeat_summary_from_items(
        self,
        items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        online_count = 0
        stale_count = 0
        by_type: dict[str, int] = {}
        by_status: dict[str, int] = {}
        for item in items:
            client_type = str(item.get("client_type") or "client").strip() or "client"
            status = str(item.get("status") or "unknown").strip() or "unknown"
            by_type[client_type] = by_type.get(client_type, 0) + 1
            by_status[status] = by_status.get(status, 0) + 1
            if item.get("online"):
                online_count += 1
            else:
                stale_count += 1
        return {
            "count": len(items),
            "online_count": online_count,
            "stale_count": stale_count,
            "by_type": by_type,
            "by_status": by_status,
            "latest_seen_at": str(items[0].get("seen_at") or "") if items else "",
            "items": items,
        }

    def _expire_stale_detector_ocr_active_intel(self, left_at: str) -> int:
        from app.server.source_authority import superseded_parent_clients

        scope_expired = expire_outside_scope(self, left_at)
        if time.monotonic() < self._stale_heartbeat_cleanup_after:
            return scope_expired
        now_at = self._parse_timestamp(left_at)
        if now_at is None:
            return 0
        capture_expired = scope_expired + expire_captures(self._active_intel.values(), now_at.timestamp())
        expiring_parent_client_ids: dict[str, tuple[str, str]] = {}
        expiring_child_client_ids: dict[str, tuple[str, str]] = {}
        retired = superseded_parent_clients(self._active_intel.values())
        for item in self._active_intel.values():
            client_id = str(item.metadata.get("client_id") or "").strip()
            if client_id in retired and item.metadata.get("presence_only"):
                # Exact identity only: expiring a parent heartbeat here would
                # also retire the live windows that replaced this legacy row.
                expiring_child_client_ids[client_id] = (item.last_seen_at, "target_removed")
        for heartbeat in self._heartbeats.values():
            if str(heartbeat.get("client_type") or "").strip() != "detector_client":
                continue
            view = self._heartbeat_view(heartbeat)
            heartbeat_seen_at = str(view.get("seen_at") or left_at).strip() or left_at
            client_id = str(view.get("client_id") or "").strip()
            details = heartbeat.get("details")
            details = details if isinstance(details, dict) else {}
            if view.get("online"):
                stopped_at = str(
                    details.get(_DETECTOR_MONITOR_STOPPED_AT_KEY) or ""
                ).strip()
                if stopped_at and client_id:
                    expiring_parent_client_ids[client_id] = (
                        stopped_at,
                        "monitor_stopped",
                    )
            else:
                expiry_left_at = self._detector_heartbeat_stale_left_at(
                    view,
                    heartbeat_seen_at,
                )
                if client_id:
                    expiring_parent_client_ids[client_id] = (
                        expiry_left_at,
                        "heartbeat_stale",
                    )

            missing_targets = self._detector_private_missing_targets(
                client_id,
                details,
            )
            for target_id, missing_at in missing_targets.items():
                expiring_child_client_ids[target_id] = (
                    missing_at,
                    "target_removed",
                )

        if not expiring_parent_client_ids and not expiring_child_client_ids:
            return capture_expired

        expired = capture_expired
        for item in self._active_intel.values():
            if not item.active and not (
                item.metadata.get("presence_only")
                and not item.metadata.get("left_reason")
            ):
                continue
            if item.source != "eve-sentry-detector":
                continue
            client_id = str(item.metadata.get("client_id") or "").strip()
            expiry_state = expiring_parent_client_ids.get(client_id)
            if not expiry_state:
                for parent_client_id, candidate_state in (
                    expiring_parent_client_ids.items()
                ):
                    if client_id.startswith(f"{parent_client_id}:"):
                        expiry_state = candidate_state
                        break
            if not expiry_state:
                expiry_state = expiring_child_client_ids.get(client_id)
            if not expiry_state:
                continue
            expiry_seen_at, left_reason = expiry_state
            if left_reason == "heartbeat_stale":
                expiry_at = self._parse_timestamp(expiry_seen_at)
                if expiry_at is None or now_at <= expiry_at:
                    continue
            if left_reason in {"monitor_stopped", "target_removed"}:
                stopped_at = self._parse_timestamp(expiry_seen_at)
                last_seen_at = self._parse_timestamp(item.last_seen_at)
                if stopped_at is None or last_seen_at is None:
                    continue
                grace_anchor = max(stopped_at, last_seen_at)
                if now_at <= grace_anchor + timedelta(
                    seconds=DEFAULT_OCR_GRACE_SECONDS
                ):
                    continue
                expiry_seen_at = (
                    grace_anchor + timedelta(seconds=DEFAULT_OCR_GRACE_SECONDS)
                ).isoformat()
            elif self._channel_seen_after(item.last_seen_at, expiry_seen_at):
                last_seen_at = self._parse_timestamp(item.last_seen_at)
                if last_seen_at is None or now_at <= last_seen_at + timedelta(
                    seconds=DEFAULT_OCR_GRACE_SECONDS
                ):
                    continue
                expiry_seen_at = (
                    last_seen_at + timedelta(seconds=DEFAULT_OCR_GRACE_SECONDS)
                ).isoformat()
            item.active = False
            item.left_at = expiry_seen_at
            item.metadata["left_reason"] = left_reason
            self._ocr_missing_counts.pop(item.active_id, None)
            self._reset_ocr_alert_cooldown(item)
            expired += 1
        return expired

    def _reset_ocr_alert_cooldown(self, item: ActiveIntelItem) -> None:
        """Allow a confirmed departed OCR target to alert on its next entry."""
        if item.source != "eve-sentry-detector" or item.target_type != "character":
            return
        reset = getattr(self._scorer, "reset_cooldown", None)
        if callable(reset):
            reset(item.system_name, [item.name])

    def _detector_heartbeat_stale_left_at(
        self,
        heartbeat: dict[str, Any],
        seen_at: str,
    ) -> str:
        try:
            stale_after_seconds = float(
                heartbeat.get("offline_after_seconds")
                or heartbeat.get("stale_after_seconds")
                or 0
            )
        except (TypeError, ValueError):
            stale_after_seconds = 0.0
        if stale_after_seconds <= 0:
            return seen_at
        parsed = self._parse_timestamp(seen_at)
        if parsed is None:
            return seen_at
        return (parsed + timedelta(seconds=stale_after_seconds)).isoformat()

    def snapshot(self) -> dict[str, Any]:
        """Return systems, links, reports, observations, alerts, and summary."""
        self.expire_active_intel()
        with self._lock:
            report_items = list(self._reports)
            system_items = dict(self._systems)
            link_items = list(self._links)
            heartbeat_count = len(self._heartbeats)
            active_items = [
                item.to_dict() for item in self._active_intel.values() if item.active
            ]

        visible_report_items = self._visible_reports(report_items)
        reports = [report.to_dict() for report in visible_report_items]
        observations = [
            report.to_observation().to_dict() for report in visible_report_items
        ]
        active_source_ids = {
            str(source_id)
            for item in active_items
            for source_id in item.get("source_observation_ids", [])
            if source_id
        }
        alerts = []
        for report in visible_report_items:
            alert = self._alert_from_report(report)
            if alert is not None:
                alert_data = self._alert_to_dict(report, alert)
                source_id = str(
                    alert_data.get("source_observation_id") or report.report_id
                )
                if source_id in active_source_ids:
                    alerts.append(alert_data)
        system_intel = self._aggregate_active_by_system(active_items)
        character_intel = self._aggregate_by_character(reports)

        systems = []
        for name, system in sorted(system_items.items()):
            data = system.to_dict()
            data.update(system_intel.get(name, self._empty_system_intel()))
            if isinstance(data["hostiles"], set):
                data["hostiles"] = sorted(data["hostiles"])
            systems.append(data)

        return {
            "generated_at": utc_now_iso(),
            "systems": systems,
            "links": [
                {"from": source, "to": target}
                for source, target in link_items
                if source in system_items and target in system_items
            ],
            "reports": sorted(
                reports,
                key=lambda report: report["seen_at"],
                reverse=True,
            ),
            "observations": sorted(
                observations,
                key=lambda observation: observation["seen_at"],
                reverse=True,
            ),
            "alerts": sorted(
                alerts,
                key=lambda alert: alert["created_at"],
                reverse=True,
            ),
            "characters": sorted(
                character_intel.values(),
                key=lambda item: item["latest_seen"],
                reverse=True,
            ),
            "summary": {
                "system_count": len(system_items),
                "active_system_count": sum(
                    1
                    for name, data in system_intel.items()
                    if name in system_items and data["hostile_count"]
                ),
                "report_count": len(reports),
                "observation_count": len(observations),
                "alert_count": len(alerts),
                "hostile_count": len(character_intel),
                "heartbeat_count": heartbeat_count,
            },
        }

    def _heartbeat_view(self, heartbeat: dict[str, Any]) -> dict[str, Any]:
        details = dict(heartbeat.get("details") or {})
        position_received_at = details.get(_PILOT_POSITIONS_RECEIVED_AT_KEY)
        for private_key in _DETECTOR_PRIVATE_DETAIL_KEYS:
            details.pop(private_key, None)
        item = {
            "client_id": str(heartbeat.get("client_id") or "").strip(),
            "client_type": str(heartbeat.get("client_type") or "client").strip(),
            "label": str(heartbeat.get("label") or "").strip(),
            "status": str(heartbeat.get("status") or "running").strip(),
            "seen_at": str(heartbeat.get("seen_at") or "").strip(),
            "heartbeat_interval_seconds": self._clean_non_negative_float(
                heartbeat.get("heartbeat_interval_seconds", 0),
                "heartbeat_interval_seconds",
            ),
            "details": details,
        }
        age_seconds = self._heartbeat_age_seconds(item["seen_at"])
        if age_seconds is not None:
            item["age_seconds"] = age_seconds
        interval = max(1.0, item["heartbeat_interval_seconds"] or 10.0)
        # Heartbeats, uploads, and expiry checks run on independent schedulers.
        # Reserve half an interval, capped at five seconds, so normal client and
        # network jitter cannot briefly flip every target to degraded. This is
        # still shorter than an additional heartbeat cycle.
        scheduling_grace = min(5.0, interval * 0.5)
        degraded_after = interval + scheduling_grace
        offline_after = interval * 2.0 + scheduling_grace
        remove_after = interval * 3.0 + scheduling_grace
        if age_seconds is None or age_seconds > remove_after:
            health_status = "removed"
        elif age_seconds > offline_after:
            health_status = "offline"
        elif age_seconds > degraded_after:
            health_status = "degraded"
        else:
            health_status = "online"
        item["degraded_after_seconds"] = degraded_after
        item["offline_after_seconds"] = offline_after
        item["remove_after_seconds"] = remove_after
        item["stale_after_seconds"] = offline_after
        item["health_status"] = health_status
        item["online"] = health_status == "online"
        if isinstance(details.get("pilot_positions"), list):
            details.pop("pilot_positions_at", None)
            position_age = self._heartbeat_age_seconds(position_received_at) if position_received_at else None
            if position_age is None or position_age > degraded_after:
                # OCR uploads refresh the detector, but only a real window
                # snapshot can attest to the other pilots on that installation.
                details["pilot_positions"] = []
            else:
                details["pilot_positions_at"] = position_received_at
                item["pilot_positions_age_seconds"] = position_age
        return scoped_heartbeat(self, item)

    def _authoritative_detector_target_ids(
        self,
        parent_client_id: str,
        details: dict[str, Any],
    ) -> set[str] | None:
        if details.get("monitoring") is not True:
            return None
        targets = details.get("targets")
        if not isinstance(targets, list) or not targets:
            return None
        target_ids: set[str] = set()
        child_prefix = f"{parent_client_id}:"
        for target in targets:
            if not isinstance(target, dict):
                return None
            target_id = str(target.get("client_id") or "").strip()
            if not target_id or not target_id.startswith(child_prefix):
                return None
            target_ids.add(target_id)
        return target_ids

    def _detector_private_target_ids(
        self,
        parent_client_id: str,
        details: dict[str, Any],
    ) -> set[str]:
        values = details.get(_DETECTOR_MONITOR_TARGET_IDS_KEY)
        if not isinstance(values, list):
            return set()
        child_prefix = f"{parent_client_id}:"
        return {
            target_id
            for value in values
            if (target_id := str(value or "").strip()).startswith(child_prefix)
        }

    def _detector_private_missing_targets(
        self,
        parent_client_id: str,
        details: dict[str, Any],
    ) -> dict[str, str]:
        values = details.get(_DETECTOR_MISSING_TARGETS_KEY)
        if not isinstance(values, dict):
            return {}
        child_prefix = f"{parent_client_id}:"
        missing_targets: dict[str, str] = {}
        for raw_target_id, raw_missing_at in values.items():
            target_id = str(raw_target_id or "").strip()
            missing_at = str(raw_missing_at or "").strip()
            if target_id.startswith(child_prefix) and missing_at:
                missing_targets[target_id] = missing_at
        return missing_targets

    def _active_detector_child_ids(self, parent_client_id: str) -> set[str]:
        child_prefix = f"{parent_client_id}:"
        return {
            client_id
            for item in self._active_intel.values()
            if item.active and item.source == "eve-sentry-detector"
            if (client_id := str(item.metadata.get("client_id") or "").strip())
            and client_id.startswith(child_prefix)
        }

    def _heartbeat_age_seconds(self, seen_at: str) -> float | None:
        seen = self._parse_iso_datetime(seen_at)
        if seen is None:
            return None
        delta = datetime.now(timezone.utc) - seen
        return max(0.0, delta.total_seconds())

    def _parse_iso_datetime(self, value: str) -> datetime | None:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def _clean_non_negative_float(self, value: Any, label: str) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} must be a non-negative number") from exc
        if number < 0:
            raise ValueError(f"{label} must be a non-negative number")
        return number

    def _reports_snapshot(self) -> list[IntelReport]:
        with self._lock:
            return list(self._reports)

    def _reports_for_character_id(self, character_id: int) -> list[IntelReport]:
        return [
            report
            for report in self._reports_snapshot()
            if character_id in self._normalize_ints(report.character_ids)
        ]

    def _reports_for_system_id(self, system_id: int) -> list[IntelReport]:
        return [
            report
            for report in self._reports_snapshot()
            if self._optional_int(report.system_id) == system_id
        ]

    def _find_duplicate_observation(
        self,
        report: IntelReport,
    ) -> IntelReport | None:
        key = self._observation_dedupe_key(report)
        for existing in reversed(self._reports):
            if existing.report_id == report.report_id:
                return existing
            if key and self._observation_dedupe_key(existing) == key:
                return existing
        return None

    def _observation_dedupe_key(
        self,
        report: IntelReport,
    ) -> tuple[str, str, str, str] | None:
        raw_text = report.raw_text.strip()
        seen_at = report.seen_at.strip()
        if not raw_text or not seen_at:
            return None
        source = (report.source.strip() or "api").casefold()
        source_instance = (report.source_instance.strip() or source).casefold()
        return (source, source_instance, seen_at, raw_text)

    def _alert_from_report(self, report: IntelReport) -> ThreatEvent | None:
        with self._lock:
            if report.report_id in self._alert_cache:
                return self._alert_cache[report.report_id]

        observation = report.to_observation()
        if self._scorer is None:
            alert = ThreatEvent.from_observation(observation)
            with self._lock:
                self._alert_cache[report.report_id] = alert
            return alert
        try:
            kwargs = self._scoring_kwargs(observation)
            alert = self._scorer.score(observation, **kwargs)
        except Exception:
            alert = ThreatEvent.from_observation(observation)
        with self._lock:
            self._alert_cache[report.report_id] = alert
        return alert

    def _alert_to_dict(
        self,
        report: IntelReport,
        alert: ThreatEvent,
    ) -> dict[str, Any]:
        data = alert.to_dict()
        data["verified_characters"] = self._verified_characters_for_report(report)
        data["acknowledged"] = bool(report.acknowledged_at)
        data["acknowledged_at"] = report.acknowledged_at
        data["acknowledged_by"] = report.acknowledged_by
        data["acknowledgement_note"] = report.acknowledgement_note
        return data

    def _verified_characters_for_report(
        self,
        report: IntelReport,
    ) -> list[dict[str, Any]]:
        """Return only character ids paired with names confirmed by ESI."""
        resolution = report.metadata.get("esi_resolution")
        if not isinstance(resolution, dict):
            return []

        character_ids = self._normalize_ints(report.character_ids)
        resolved_names = self._normalize_names(
            resolution.get("resolved_character_names")
        )
        if not character_ids or len(character_ids) != len(resolved_names):
            return []

        profiles = report.metadata.get("character_profiles")
        profiles_by_id: dict[int, dict[str, Any]] = {}
        if isinstance(profiles, list):
            for profile in profiles:
                if not isinstance(profile, dict):
                    continue
                profile_id = self._optional_int(profile.get("character_id"))
                if profile_id is not None:
                    profiles_by_id[profile_id] = profile

        verified = []
        for character_id, name in zip(character_ids, resolved_names):
            item: dict[str, Any] = {"character_id": character_id, "name": name}
            profile = profiles_by_id.get(character_id)
            zkill = profile.get("zkill") if profile is not None else None
            if isinstance(zkill, dict) and zkill:
                item["zkill"] = dict(zkill)
            verified.append(item)
        return verified

    def _alert_matches(
        self,
        alert_id: str,
        report: IntelReport,
        alert: dict[str, Any],
    ) -> bool:
        return alert_id in {
            report.report_id,
            f"evt_{report.report_id}",
            str(alert.get("id") or ""),
            str(alert.get("source_observation_id") or ""),
        }

    def _alert_passes_filters(
        self,
        alert: dict[str, Any],
        acknowledged: bool | None,
        min_score: int | None,
        min_level_rank: int | None,
    ) -> bool:
        if acknowledged is not None and bool(alert.get("acknowledged")) != acknowledged:
            return False
        if min_score is not None:
            score = self._optional_score(alert.get("score"))
            if score is None or score < min_score:
                return False
        if min_level_rank is not None:
            level_rank = self._alert_level_rank(str(alert.get("level") or ""))
            if level_rank is None or level_rank < min_level_rank:
                return False
        return True

    def _alert_level_rank(self, value: str | None) -> int | None:
        level = str(value or "").strip().casefold()
        if not level:
            return None
        if level not in ALERT_LEVEL_RANKS:
            raise ValueError(
                "min_level must be one of low, medium, high, or critical"
            )
        return ALERT_LEVEL_RANKS[level]

    def _optional_score(self, value: Any) -> int | None:
        if value in {None, ""}:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _intel_by_affiliation(
        self,
        id_key: str,
        entity_id: int,
        since: str | None = None,
        acknowledged: bool | None = None,
        min_score: int | None = None,
        min_level: str | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        observations = []
        alerts = []
        since_query = since.strip() if since else ""
        min_score_value = self._optional_score(min_score)
        min_level_rank = self._alert_level_rank(min_level)

        for report in self._reports_snapshot():
            observation = report.to_observation()
            context = self._alert_context(observation)
            if not self._context_matches_affiliation(context, id_key, entity_id):
                continue

            observations.append(observation.to_dict())
            alert = self._alert_from_report(report)
            if alert is None:
                continue
            alert_data = self._alert_to_dict(report, alert)
            if since_query and alert_data["created_at"] <= since_query:
                continue
            if not self._alert_passes_filters(
                alert_data,
                acknowledged=acknowledged,
                min_score=min_score_value,
                min_level_rank=min_level_rank,
            ):
                continue
            alerts.append(alert_data)
        return observations, alerts

    def _context_matches_affiliation(
        self,
        context: dict[str, Any],
        id_key: str,
        entity_id: int,
    ) -> bool:
        profiles = context.get("character_profiles")
        if isinstance(profiles, list):
            for profile in profiles:
                if not isinstance(profile, dict):
                    continue
                if self._optional_int(profile.get(id_key)) == entity_id:
                    return True

        entity_type = id_key.removesuffix("_id")
        activities = context.get("group_activities")
        if isinstance(activities, list):
            for activity in activities:
                if not isinstance(activity, dict):
                    continue
                if str(activity.get("entity_type") or "") != entity_type:
                    continue
                activity_id = activity.get("entity_id") or activity.get(id_key)
                if self._optional_int(activity_id) == entity_id:
                    return True
        return False

    def _intel_payload(
        self,
        entity_type: str,
        entity_id: int,
        observations: list[dict[str, Any]],
        alerts: list[dict[str, Any]],
        profile: dict[str, Any] | None,
        activity: dict[str, Any] | None,
        since: str | None,
        limit: int | None,
        acknowledged: bool | None,
        min_score: int | None,
        min_level: str | None,
    ) -> dict[str, Any]:
        return {
            "schema_version": "intel_entity.v1",
            "entity": {
                "type": entity_type,
                "id": entity_id,
                "profile": profile or {},
            },
            "observations": observations,
            "alerts": alerts,
            "activity": activity or {},
            "counts": {
                "observations": len(observations),
                "alerts": len(alerts),
                "has_activity": bool(activity),
            },
            "filters": {
                "since": since or "",
                "limit": limit,
                "acknowledged": acknowledged,
                "min_score": min_score,
                "min_level": min_level or "",
            },
        }

    def _limit_recent_items(
        self,
        items: list[dict[str, Any]],
        key: str,
        limit: int | None,
    ) -> list[dict[str, Any]]:
        items = sorted(items, key=lambda item: str(item.get(key) or ""), reverse=True)
        if limit is None:
            return items
        return items[:max(0, limit)]

    def _alert_context(self, observation: Observation) -> dict[str, Any]:
        enrichment = self._best_effort_enrichment(observation)
        character_profiles = list(
            getattr(enrichment, "character_profiles", None) or []
        )
        if not character_profiles:
            character_profiles = self._character_profiles_for_observation(observation)

        return {
            "channel_mentions": [
                self._channel_mention_to_dict(mention)
                for mention in self._channel_mentions_for_observation(observation)
            ],
            "character_profiles": character_profiles,
            "kill_activities": [
                item
                for item in (
                    self._activity_result(activity)
                    for activity in getattr(enrichment, "kill_activities", []) or []
                )
                if item is not None
            ],
            "group_activities": [
                item
                for item in (
                    self._activity_result(activity)
                    for activity in getattr(enrichment, "group_activities", []) or []
                )
                if item is not None
            ],
            "resolution": self._alert_resolution_context(observation),
        }

    def _alert_explanation(
        self,
        alert: dict[str, Any],
        observation: Observation,
        context: dict[str, Any],
        degraded_sources: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        reasons = self._alert_reason_summaries(alert)
        context_summaries = self._observation_resolution_summaries(observation)
        context_summaries.extend(self._alert_context_summaries(context))
        names = alert.get("names") if isinstance(alert.get("names"), list) else []
        target = ", ".join(str(name) for name in names if str(name).strip())
        if not target and observation.character_ids:
            target = ", ".join(str(item) for item in observation.character_ids)
        if not target:
            target = observation.raw_text or "Unknown target"

        level = str(alert.get("level") or "low").upper()
        score = alert.get("score")
        score_suffix = f" (score {score})" if score not in {None, ""} else ""
        summary = (
            f"{level} alert for {target} in {observation.system_name}{score_suffix}"
        )
        return {
            "summary": summary,
            "reasons": reasons,
            "context": context_summaries,
            "degraded_sources": list(degraded_sources or []),
            "scoring_version": str(alert.get("scoring_version") or ""),
            "sources": self._alert_explanation_sources(
                observation,
                reasons,
                context_summaries,
            ),
        }

    def _alert_entities(
        self,
        observation: Observation,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        character_ids = self._normalize_ints(observation.character_ids)
        characters = self._entity_profiles(
            context.get("character_profiles"),
            id_key="character_id",
            fallback_ids=character_ids,
        )

        corporations = self._affiliation_entities(
            characters,
            id_key="corporation_id",
            name_key="corporation_name",
        )
        alliances = self._affiliation_entities(
            characters,
            id_key="alliance_id",
            name_key="alliance_name",
        )
        self._merge_group_activity_entities(
            corporations,
            alliances,
            context.get("group_activities"),
        )

        system = {
            "system_id": observation.system_id,
            "name": observation.system_name,
        }
        return {
            "characters": characters,
            "systems": [system] if observation.system_name or observation.system_id else [],
            "corporations": list(corporations.values()),
            "alliances": list(alliances.values()),
        }

    def _entity_profiles(
        self,
        value: Any,
        id_key: str,
        fallback_ids: list[int],
    ) -> list[dict[str, Any]]:
        items = value if isinstance(value, list) else []
        entities: dict[int, dict[str, Any]] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            entity_id = self._optional_int(item.get(id_key))
            if entity_id is None:
                continue
            entity = dict(item)
            entity[id_key] = entity_id
            entities[entity_id] = entity
        for entity_id in fallback_ids:
            entities.setdefault(entity_id, {id_key: entity_id})
        return list(entities.values())

    def _affiliation_entities(
        self,
        characters: list[dict[str, Any]],
        id_key: str,
        name_key: str,
    ) -> dict[int, dict[str, Any]]:
        entities: dict[int, dict[str, Any]] = {}
        for character in characters:
            entity_id = self._optional_int(character.get(id_key))
            if entity_id is None:
                continue
            entity = entities.setdefault(entity_id, {id_key: entity_id})
            name = str(character.get(name_key) or "").strip()
            if name and not entity.get("name"):
                entity["name"] = name
        return entities

    def _merge_group_activity_entities(
        self,
        corporations: dict[int, dict[str, Any]],
        alliances: dict[int, dict[str, Any]],
        value: Any,
    ) -> None:
        if not isinstance(value, list):
            return
        for item in value:
            if not isinstance(item, dict):
                continue
            entity_type = str(item.get("entity_type") or "").strip().casefold()
            entity_id = self._optional_int(
                item.get("entity_id") or item.get(f"{entity_type}_id")
            )
            if entity_id is None:
                continue
            if entity_type == "corporation":
                corporations.setdefault(entity_id, {"corporation_id": entity_id})
            elif entity_type == "alliance":
                alliances.setdefault(entity_id, {"alliance_id": entity_id})

    def _alert_resolution_context(self, observation: Observation) -> dict[str, Any]:
        resolution = observation.metadata.get("esi_resolution")
        if not isinstance(resolution, dict):
            return {}
        result = dict(resolution)
        suppressed = resolution.get("suppressed_name_candidates")
        if isinstance(suppressed, list):
            result["suppressed_name_candidates"] = [
                str(item).strip() for item in suppressed if str(item).strip()
            ]
        return result

    def _alert_degraded_sources(
        self,
        observation: Observation,
        context: dict[str, Any],
    ) -> list[dict[str, Any]]:
        degraded: list[dict[str, Any]] = []
        if observation.character_ids and not context.get("character_profiles"):
            degraded.append(
                {
                    "source": "esi",
                    "reason": "character profiles unavailable",
                }
            )
        if not observation.character_ids and observation.names and self._resolver is None:
            degraded.append(
                {
                    "source": "esi",
                    "reason": "character ids unavailable and ESI resolver disabled",
                }
            )
        return degraded

    def _observation_resolution_summaries(
        self,
        observation: Observation,
    ) -> list[str]:
        resolution = observation.metadata.get("esi_resolution")
        if not isinstance(resolution, dict):
            return []
        summaries: list[str] = []
        suppressed = resolution.get("suppressed_name_candidates")
        if isinstance(suppressed, list):
            suppressed_text = ", ".join(
                str(item).strip() for item in suppressed if str(item).strip()
            )
            if suppressed_text:
                summaries.append(
                    f"ESI suppressed channel name candidates that matched system chains: "
                    f"{suppressed_text}"
                )
        status = str(resolution.get("system_repair_status") or "").strip().casefold()
        if status != "repaired":
            return summaries
        repaired_from = str(resolution.get("system_repaired_from") or "").strip()
        repaired_to = str(
            resolution.get("system_repaired_to") or observation.system_name or ""
        ).strip()
        if not repaired_from or not repaired_to:
            return summaries
        candidates = resolution.get("candidate_system_names")
        if isinstance(candidates, list):
            candidate_text = ", ".join(
                str(item).strip() for item in candidates if str(item).strip()
            )
        else:
            candidate_text = ""
        if candidate_text:
            summaries.append(
                f"ESI repaired channel system {repaired_from} -> {repaired_to} "
                f"from candidates {candidate_text}"
            )
            return summaries
        summaries.append(f"ESI repaired channel system {repaired_from} -> {repaired_to}")
        return summaries

    def _alert_reason_summaries(self, alert: dict[str, Any]) -> list[str]:
        evidence = alert.get("evidence")
        if not isinstance(evidence, list):
            return []
        reasons = []
        for item in evidence:
            if not isinstance(item, dict):
                continue
            summary = str(item.get("summary") or item.get("type") or "").strip()
            if summary:
                reasons.append(summary)
        return reasons

    def _alert_context_summaries(self, context: dict[str, Any]) -> list[str]:
        summaries: list[str] = []
        summaries.extend(
            self._channel_context_summaries(context.get("channel_mentions"))
        )
        summaries.extend(
            self._profile_context_summaries(context.get("character_profiles"))
        )
        summaries.extend(self._kill_context_summaries(context.get("kill_activities")))
        summaries.extend(self._group_context_summaries(context.get("group_activities")))
        return summaries

    def _channel_context_summaries(self, value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        summaries = []
        for item in value:
            if not isinstance(item, dict):
                continue
            observation = item.get("observation")
            if not isinstance(observation, dict):
                continue
            relation = self._relation_label(str(item.get("relation") or ""))
            system = str(
                observation.get("system_name") or observation.get("system") or "Unknown"
            )
            age = self._age_label(item.get("age_seconds"))
            age_suffix = f" {age}" if age else ""
            summaries.append(f"Recent channel {relation} mention in {system}{age_suffix}")
        return summaries

    def _profile_context_summaries(self, value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        summaries = []
        for item in value:
            if not isinstance(item, dict):
                continue
            label = str(item.get("name") or item.get("character_id") or "").strip()
            if not label:
                continue
            affiliations = []
            corporation_id = item.get("corporation_id")
            alliance_id = item.get("alliance_id")
            if corporation_id not in {None, ""}:
                affiliations.append(f"corp {corporation_id}")
            if alliance_id not in {None, ""}:
                affiliations.append(f"alliance {alliance_id}")
            standing = self._standing_label(
                item.get("contact_standing", item.get("standing"))
            )
            if standing:
                affiliations.append(f"standing {standing}")
            cache_status = str(item.get("cache_status") or "").strip()
            if cache_status:
                affiliations.append(f"cache {cache_status}")
            suffix = f": {', '.join(affiliations)}" if affiliations else ""
            summaries.append(f"ESI profile {label}{suffix}")
        return summaries

    def _standing_label(self, value: Any) -> str:
        if value in {None, ""}:
            return ""
        try:
            return f"{float(value):g}"
        except (TypeError, ValueError):
            return str(value).strip()

    def _kill_context_summaries(self, value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        summaries = []
        for item in value:
            if not isinstance(item, dict):
                continue
            character_id = item.get("character_id")
            if character_id in {None, ""}:
                continue
            cache = self._cache_status_label(item)
            cache_suffix = f" ({cache})" if cache else ""
            summaries.append(
                "Character "
                f"{character_id} has {self._activity_counts(item)}"
                f" in {item.get('window') or 'recent'}{cache_suffix}"
            )
        return summaries

    def _group_context_summaries(self, value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        summaries = []
        for item in value:
            if not isinstance(item, dict):
                continue
            entity_type = str(item.get("entity_type") or "group")
            entity_id = item.get("entity_id") or item.get(f"{entity_type}_id")
            if entity_id in {None, ""}:
                continue
            label = entity_type.replace("_", " ")
            cache = self._cache_status_label(item)
            cache_suffix = f" ({cache})" if cache else ""
            summaries.append(
                f"{label.title()} {entity_id} has {self._activity_counts(item)}"
                f" in {item.get('window') or 'recent'}{cache_suffix}"
            )
        return summaries

    def _cache_status_label(self, item: dict[str, Any]) -> str:
        labels = []
        status = str(item.get("cache_status") or "").strip()
        if status:
            labels.append(f"cache {status}")
        request_status = str(item.get("request_status") or "").strip()
        if request_status:
            labels.append(f"request {request_status}")
        return ", ".join(labels)

    def _activity_counts(self, item: dict[str, Any]) -> str:
        parts = []
        if self._has_count(item.get("kills")):
            parts.append(self._plural_count(item["kills"], "kill"))
        if self._has_count(item.get("losses")):
            parts.append(self._plural_count(item["losses"], "loss"))
        return ", ".join(parts) or "activity"

    def _has_count(self, value: Any) -> bool:
        if value in {None, ""}:
            return False
        try:
            return int(value) != 0
        except (TypeError, ValueError):
            return True

    def _alert_explanation_sources(
        self,
        observation: Observation,
        reasons: list[str],
        context_summaries: list[str],
    ) -> list[str]:
        sources = [observation.source]
        if reasons:
            sources.append("scoring")
        if context_summaries:
            sources.append("enrichment")
        return list(dict.fromkeys(source for source in sources if source))

    def _plural_count(self, value: Any, label: str) -> str:
        if str(value) == "1":
            return f"{value} {label}"
        plural = "losses" if label == "loss" else f"{label}s"
        return f"{value} {plural}"

    def _relation_label(self, value: str) -> str:
        relation = value.strip().casefold()
        if relation == "same_system":
            return "same-system"
        if relation == "adjacent_system":
            return "adjacent-system"
        return relation.replace("_", "-") or "related"

    def _age_label(self, value: Any) -> str:
        if value in {None, ""}:
            return ""
        try:
            seconds = max(0, int(float(value)))
        except (TypeError, ValueError):
            return ""
        if seconds < 60:
            return f"{seconds}s ago"
        minutes = seconds // 60
        if minutes < 60:
            return f"{minutes}m ago"
        hours = minutes // 60
        if hours < 24:
            return f"{hours}h ago"
        days = hours // 24
        return f"{days}d ago"

    def _best_effort_enrichment(self, observation: Observation) -> Any:
        if self._enricher is None:
            return {}
        try:
            return self._enricher.enrich(observation) or {}
        except Exception:
            return {}

    def _character_profiles_for_observation(
        self,
        observation: Observation,
    ) -> list[dict[str, Any]]:
        profiles = []
        for character_id in self._normalize_ints(observation.character_ids):
            profile = self.character_profile(character_id)
            if profile is not None:
                profiles.append(profile)
        return profiles

    def _channel_mention_to_dict(
        self,
        mention: ChannelMention,
    ) -> dict[str, Any]:
        return {
            "relation": mention.relation,
            "age_seconds": mention.age_seconds,
            "observation": mention.observation.to_dict(),
        }

    def _scoring_kwargs(self, observation: Observation) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        channel_mentions = self._channel_mentions_for_observation(observation)
        if channel_mentions:
            kwargs["channel_mentions"] = channel_mentions

        if self._enricher is None:
            character_profiles = self._character_profiles_for_observation(observation)
            if character_profiles:
                kwargs["character_profiles"] = character_profiles
            return kwargs
        try:
            enrichment = self._enricher.enrich(observation)
        except Exception:
            character_profiles = self._character_profiles_for_observation(observation)
            if character_profiles:
                kwargs["character_profiles"] = character_profiles
            return kwargs

        character_profiles = getattr(enrichment, "character_profiles", None)
        if character_profiles:
            kwargs["character_profiles"] = character_profiles
        elif observation.character_ids:
            character_profiles = self._character_profiles_for_observation(observation)
            if character_profiles:
                kwargs["character_profiles"] = character_profiles
        kill_activities = getattr(enrichment, "kill_activities", None)
        if kill_activities:
            kwargs["kill_activities"] = kill_activities
        group_activities = getattr(enrichment, "group_activities", None)
        if group_activities:
            kwargs["group_activities"] = group_activities
        return kwargs

    def _observation_is_suppressed(
        self,
        observation: Observation,
        character_profiles: list[dict[str, Any]] | None = None,
    ) -> bool:
        if self._scorer is None or not hasattr(self._scorer, "suppresses_observation"):
            return False
        profiles = (
            character_profiles
            if character_profiles is not None
            else self._character_profiles_for_observation(observation)
        )
        try:
            return bool(self._scorer.suppresses_observation(observation, None, profiles))
        except Exception:
            return False

    def _active_ocr_metadata(
        self,
        client_id: str,
        observation: Observation,
        checked_at: str | None = None,
        character_profiles: list[dict[str, Any]] | None = None,
        cached_only: bool = False,
    ) -> dict[str, Any]:
        metadata: dict[str, Any] = {"client_id": client_id}
        for key in (
            "hostile_icon_detected",
            "hostile_icon_count",
            "hostile_icon_seen_at",
        ):
            value = observation.metadata.get(key)
            if value not in {None, "", False, 0}:
                metadata[key] = value
        if checked_at:
            metadata["identity_checked_at"] = checked_at
        resolution = observation.metadata.get("esi_resolution")
        if isinstance(resolution, dict):
            metadata["esi_resolution"] = dict(resolution)

        profiles = self._active_character_profile_summaries(
            observation,
            character_profiles=character_profiles,
            cached_only=cached_only,
        )
        if not profiles:
            return metadata

        metadata["character_profiles"] = profiles
        first = profiles[0]
        for key in (
            "character_id",
            "corporation_id",
            "corporation_name",
            "alliance_id",
            "alliance_name",
            "contact_standing",
            "standing",
            "standing_source",
            "standing_contact_id",
            "standing_contact_type",
            "standing_label",
        ):
            value = first.get(key)
            if value not in {None, ""}:
                metadata[key] = value
        return metadata

    def _active_character_profile_summaries(
        self,
        observation: Observation,
        character_profiles: list[dict[str, Any]] | None = None,
        cached_only: bool = False,
    ) -> list[dict[str, Any]]:
        profiles = []
        if not cached_only and self._enricher is not None:
            enrichment = self._best_effort_enrichment(observation)
            profiles = list(getattr(enrichment, "character_profiles", None) or [])
        if not profiles:
            profiles = list(character_profiles or [])
        if not profiles and not cached_only:
            profiles = self._character_profiles_for_observation(observation)

        summaries: list[dict[str, Any]] = []
        for profile in profiles:
            if not isinstance(profile, dict):
                continue
            summary = self._active_character_profile_summary(profile)
            if summary:
                summaries.append(summary)
        return summaries

    def _active_character_profile_summary(
        self,
        profile: dict[str, Any],
    ) -> dict[str, Any]:
        summary: dict[str, Any] = {}
        for key in (
            "character_id",
            "name",
            "corporation_id",
            "corporation_name",
            "alliance_id",
            "alliance_name",
            "security_status",
            "contact_standing",
            "standing",
            "standing_source",
            "standing_contact_id",
            "standing_contact_type",
            "standing_label",
            "cache_status",
            "affiliation_trusted",
            "affiliation_fetched_at",
            "revision",
            "cached_at",
            "expires_at",
            "zkill_url",
            "zkill_danger_ratio",
        ):
            value = profile.get(key)
            if value not in {None, ""}:
                summary[key] = value
        zkill = profile.get("zkill")
        if isinstance(zkill, dict) and zkill:
            summary["zkill"] = dict(zkill)
        return summary

    def _visible_reports(
        self,
        reports: list[IntelReport],
        include_suppressed: bool = False,
    ) -> list[IntelReport]:
        if include_suppressed:
            return list(reports)
        return [
            report for report in reports
            if not self._report_has_whitelisted_names(report)
        ]

    def _report_has_whitelisted_names(self, report: IntelReport) -> bool:
        scorer = self._scorer
        if not bool(getattr(scorer, "suppress_whitelisted_reports", True)):
            return False
        watchlist = getattr(scorer, "watchlist", None)
        whitelist = getattr(watchlist, "whitelist", None)
        if not whitelist:
            return False
        names = self._normalize_names(report.names)
        if not names:
            observation = report.to_observation()
            names = self._normalize_names(observation.names)
        if not names:
            return False
        whitelist_names = {str(name).casefold() for name in whitelist}
        return all(name.casefold() in whitelist_names for name in names)

    def _channel_mentions_for_observation(
        self,
        observation: Observation,
    ) -> list[ChannelMention]:
        if observation.source.strip().casefold() == "intel_channel":
            return []

        observed_at = self._parse_timestamp(observation.seen_at)
        if observed_at is None:
            observed_at = self._parse_timestamp(observation.received_at)
        if observed_at is None:
            return []

        system = observation.system_name.strip()
        adjacent_systems = self._adjacent_systems(system)
        mentions = []
        for report in self._reports_snapshot():
            if report.report_id == observation.observation_id:
                continue
            if report.source.strip().casefold() != "intel_channel":
                continue
            relation = ""
            window_seconds = 0
            if report.system.casefold() == system.casefold():
                relation = "same_system"
                window_seconds = CHANNEL_SAME_SYSTEM_WINDOW_SECONDS
            elif report.system.casefold() in adjacent_systems:
                relation = "adjacent_system"
                window_seconds = CHANNEL_ADJACENT_SYSTEM_WINDOW_SECONDS
            else:
                continue

            mentioned_at = self._parse_timestamp(report.seen_at)
            if mentioned_at is None:
                continue
            age_seconds = (observed_at - mentioned_at).total_seconds()
            if age_seconds < 0 or age_seconds > window_seconds:
                continue
            mentions.append(
                ChannelMention(
                    observation=report.to_observation(),
                    relation=relation,
                    age_seconds=age_seconds,
                )
            )
        return mentions

    def _adjacent_systems(self, system: str) -> set[str]:
        query = system.casefold()
        adjacent: set[str] = set()
        for source, target in self._links:
            if source.casefold() == query:
                adjacent.add(target.casefold())
            if target.casefold() == query:
                adjacent.add(source.casefold())
        return adjacent

    def _parse_timestamp(self, value: str) -> datetime | None:
        raw = str(value or "").strip()
        if not raw:
            return None
        if raw.endswith("Z"):
            raw = f"{raw[:-1]}+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def _add_seconds_iso(self, timestamp: str, seconds: int) -> str:
        base = self._parse_timestamp(timestamp)
        if base is None:
            base = datetime.now(timezone.utc).replace(microsecond=0)
        return (base + timedelta(seconds=seconds)).isoformat()

    def _active_ocr_id(
        self,
        client_id: str,
        system: str,
        name: str,
    ) -> str:
        key = "\x1f".join(
            [
                client_id.strip().casefold(),
                system.strip().casefold(),
                name.strip().casefold(),
            ]
        )
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return f"ocr:{digest}"

    def _active_ocr_reentry_id(
        self,
        client_id: str,
        system: str,
        name: str,
        seen_at: str,
    ) -> str:
        """Create a distinct active row id for a later OCR wave."""
        key = "\x1f".join(
            [
                client_id.strip().casefold(),
                system.strip().casefold(),
                name.strip().casefold(),
                seen_at.strip(),
            ]
        )
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return f"ocr:{digest}"

    def _active_hostile_presence_id(self, client_id: str, system: str) -> str:
        key = "\x1f".join(
            [
                client_id.strip().casefold(),
                system.strip().casefold(),
            ]
        )
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return f"presence:{digest}"

    def _transition_ocr_client_system(
        self,
        client_id: str,
        system_name: str,
        seen_at: str,
    ) -> tuple[bool, list[ActiveIntelItem]]:
        """Expire one detector target's old system state before a location change."""
        normalized_system = str(system_name or "").strip()
        incoming_seen_at = self._parse_timestamp(seen_at)
        for item in self._active_intel.values():
            if item.source != "eve-sentry-detector":
                continue
            if not item.metadata.get("presence_only"):
                continue
            if item.metadata.get("client_id") != client_id:
                continue
            item_seen_at = self._parse_timestamp(item.last_seen_at)
            if (
                incoming_seen_at is not None
                and item_seen_at is not None
                and item_seen_at > incoming_seen_at
            ):
                return False, []

        if not normalized_system or normalized_system.casefold() == "unknown":
            return True, []

        moved_items: list[ActiveIntelItem] = []
        for item in self._active_intel.values():
            if item.source != "eve-sentry-detector":
                continue
            if not item.active and not (
                item.metadata.get("presence_only")
                and not item.metadata.get("left_reason")
            ):
                continue
            if item.metadata.get("client_id") != client_id:
                continue
            if item.system_name.casefold() == normalized_system.casefold():
                continue
            item_seen_at = self._parse_timestamp(item.last_seen_at)
            if (
                incoming_seen_at is not None
                and item_seen_at is not None
                and item_seen_at > incoming_seen_at
            ):
                return False, []
            moved_items.append(item)

        for item in moved_items:
            item.active = False
            item.left_at = seen_at
            item.metadata["left_reason"] = "system_changed"
            item.metadata["next_system_name"] = normalized_system
            self._ocr_missing_counts.pop(item.active_id, None)
            self._reset_ocr_alert_cooldown(item)
        return True, moved_items

    def _active_channel_id(
        self,
        source_instance: str,
        system: str,
        raw_text: str,
    ) -> str:
        key = "\x1f".join(
            [
                source_instance.strip().casefold(),
                system.strip().casefold(),
                raw_text.strip().casefold(),
            ]
        )
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return f"channel:{digest}"

    def _apply_channel_active_state(self, report: IntelReport) -> None:
        if report.source.strip().casefold() != "intel_channel":
            return
        if self._observation_is_suppressed(report.to_observation()):
            return

        seen_at = report.seen_at or report.received_at or utc_now_iso()
        if contains_clear_signal(report.raw_text):
            self._clear_channel_active_state(report, seen_at)
            return

        source_instance = report.source_instance.strip() or report.source
        active_id = self._active_channel_id(
            source_instance,
            report.system,
            report.raw_text,
        )
        expires_at = self._add_seconds_iso(
            seen_at,
            channel_ttl_seconds(report.metadata),
        )
        item = self._active_intel.get(active_id)
        if (
            item is not None
            and not item.active
            and item.cleared_at
            and not self._channel_seen_after(seen_at, item.cleared_at)
        ):
            if report.report_id not in item.source_observation_ids:
                item.source_observation_ids.append(report.report_id)
            return
        if item is None:
            self._active_intel[active_id] = ActiveIntelItem(
                active_id=active_id,
                source="intel_channel",
                source_instance=source_instance,
                system_name=report.system,
                system_id=report.system_id,
                target_type="system",
                raw_text=report.raw_text,
                metadata=dict(report.metadata),
                first_seen_at=seen_at,
                last_seen_at=seen_at,
                expires_at=expires_at,
                active=True,
                seen_count=1,
                confidence=report.confidence,
                source_observation_ids=[report.report_id],
            )
            return

        item.source_instance = source_instance
        item.system_name = report.system
        item.system_id = report.system_id
        item.raw_text = report.raw_text
        item.metadata = dict(report.metadata)
        item.last_seen_at = seen_at
        item.expires_at = expires_at
        item.active = True
        item.cleared_at = ""
        item.seen_count += 1
        item.confidence = report.confidence
        if report.report_id not in item.source_observation_ids:
            item.source_observation_ids.append(report.report_id)

    def _clear_channel_active_state(
        self,
        report: IntelReport,
        cleared_at: str,
    ) -> None:
        source_instance = report.source_instance.strip() or report.source
        system_key = report.system.casefold()
        for item in self._active_intel.values():
            if not item.active:
                continue
            if item.source.casefold() != "intel_channel":
                continue
            if item.source_instance.casefold() != source_instance.casefold():
                continue
            if item.system_name.casefold() != system_key:
                continue
            if not self._channel_seen_after_or_equal(cleared_at, item.last_seen_at):
                continue
            item.active = False
            item.cleared_at = cleared_at

    def _channel_seen_after(self, left: str, right: str) -> bool:
        left_at = self._parse_timestamp(left)
        right_at = self._parse_timestamp(right)
        if left_at is None or right_at is None:
            return False
        return left_at > right_at

    def _channel_seen_after_or_equal(self, left: str, right: str) -> bool:
        left_at = self._parse_timestamp(left)
        right_at = self._parse_timestamp(right)
        if left_at is None or right_at is None:
            return False
        return left_at >= right_at

    def _clean_snapshot_seen_at(self, value: Any) -> str:
        raw = str(value or "").strip()
        if not raw:
            return utc_now_iso()
        if self._parse_timestamp(raw) is None:
            raise ValueError("seen_at must be a valid ISO-8601 timestamp")
        return raw

    def _normalize_ocr_names(
        self,
        names: list[str] | Any,
        *,
        resolve: bool = True,
    ) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for name in self._normalize_names(names):
            if not is_plausible_ocr_name(name):
                continue
            if "".join(name.split()).isnumeric():
                continue
            if resolve:
                name = self._canonicalize_ocr_name(name)
            else:
                name = self._ocr_name_corrections.get(name.casefold(), name)
            if not is_plausible_ocr_name(name):
                continue
            key = name.casefold()
            if key in seen:
                continue
            seen.add(key)
            result.append(name)
        return result

    def _canonicalize_ocr_name(self, name: str) -> str:
        text = str(name or "").strip()
        if not text:
            return text
        cache_key = text.casefold()
        cached = self._ocr_name_corrections.get(cache_key)
        if cached is not None:
            return cached

        candidates = _ocr_i_l_candidates(text)
        canonical = self._resolve_character_name_candidate(candidates)
        if canonical is None:
            confusion_candidates = _ocr_confusion_candidates(text)
            if confusion_candidates != candidates:
                candidates = confusion_candidates
                canonical = self._resolve_character_name_candidate(candidates)
        canonical = (
            canonical
            or self._resolve_truncated_esi_name(candidates)
            or text
        )
        self._ocr_name_corrections[cache_key] = canonical
        return canonical

    def _resolve_truncated_esi_name(self, candidates: list[str]) -> str | None:
        """Use public ESI search after exact name resolution fails."""
        if self._enricher is None or not hasattr(
            self._enricher, "complete_character_name"
        ):
            return None

        matches: dict[str, str] = {}
        for candidate in candidates:
            candidate_key = candidate.casefold()
            if len(candidate_key) < 8:
                continue
            try:
                completed = self._enricher.complete_character_name(candidate)
            except Exception:
                continue
            completed = str(completed or "").strip()
            completed_key = completed.casefold()
            if (
                len(completed_key) > len(candidate_key)
                and completed_key.startswith(candidate_key)
            ):
                matches[completed_key] = completed

        if len(matches) == 1:
            return next(iter(matches.values()))
        return None

    def _resolve_character_name_candidate(self, candidates: list[str]) -> str | None:
        if self._resolver is None or not hasattr(self._resolver, "resolve_names"):
            return None
        try:
            resolved = self._resolver.resolve_names(candidates)
        except Exception:
            return None
        matches: dict[str, Any] = {}
        for item in resolved:
            if str(getattr(item, "category", "")).casefold() != "character":
                continue
            item_name = str(getattr(item, "name", "")).strip()
            if not item_name:
                continue
            for candidate in candidates:
                if item_name.casefold() == candidate.casefold():
                    matches[candidate.casefold()] = item

        if not matches:
            return None

        original_key = candidates[0].casefold()
        if original_key in matches:
            selected = matches[original_key]
        elif len(matches) == 1:
            selected = next(iter(matches.values()))
        else:
            return None

        character_id = self._optional_int(getattr(selected, "entity_id", None))
        if character_id is not None:
            self.character_profile(character_id)
        return str(getattr(selected, "name", "")).strip() or None

    def _seconds_between_iso(self, left: str, right: str) -> float | None:
        left_at = self._parse_timestamp(left)
        right_at = self._parse_timestamp(right)
        if left_at is None or right_at is None:
            return None
        return (right_at - left_at).total_seconds()

    def _resolve_entity_by_name(self, name: str, category: str) -> Any | None:
        if self._resolver is None:
            return None
        query = str(name or "").strip()
        if not query:
            return None
        target_category = category.casefold()
        try:
            resolved = self._resolver.resolve_names([query])
        except Exception:
            return None
        for item in resolved:
            if str(getattr(item, "category", "")).casefold() == target_category:
                return item
        return None

    def _call_enricher_profile(
        self,
        method_name: str,
        entity_id: int,
    ) -> dict[str, Any] | None:
        if self._enricher is None or not hasattr(self._enricher, method_name):
            return None
        try:
            profile = getattr(self._enricher, method_name)(entity_id)
        except Exception:
            return None
        return profile if isinstance(profile, dict) else None

    def _profile_result(
        self,
        profile: dict[str, Any],
        id_key: str,
        id_value: int,
        name: str = "",
    ) -> dict[str, Any]:
        result = dict(profile)
        result[id_key] = int(id_value)
        if name and not result.get("name"):
            result["name"] = name
        return result

    def _activity_result(self, activity: Any | None) -> dict[str, Any] | None:
        if activity is None:
            return None
        if isinstance(activity, dict):
            return dict(activity)
        if hasattr(activity, "to_dict"):
            result = activity.to_dict()
            return result if isinstance(result, dict) else None
        return None

    def _filter_report_like(
        self,
        items: list[dict[str, Any]],
        system: str | None = None,
        name: str | None = None,
        limit: int | None = None,
        system_key: str = "system",
    ) -> list[dict[str, Any]]:
        system_query = system.strip().casefold() if system else ""
        name_query = name.strip().casefold() if name else ""

        filtered = []
        for item in items:
            if system_query and item[system_key].casefold() != system_query:
                continue
            if name_query and not any(
                value.casefold() == name_query for value in item["names"]
            ):
                continue
            filtered.append(item)

        filtered.sort(key=lambda item: item["seen_at"], reverse=True)
        if limit is not None:
            filtered = filtered[:max(0, limit)]
        return filtered

    def _load_reports(self) -> list[IntelReport]:
        try:
            if not self._filepath.exists():
                return []
            raw = json.loads(self._filepath.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []

        reports: list[IntelReport] = []
        if not isinstance(raw, list):
            return reports
        for item in raw:
            if not isinstance(item, dict):
                continue
            names = self._normalize_names(item.get("names", []))
            system = self._normalize_system(str(item.get("system", "")))
            raw_text = str(item.get("raw_text") or item.get("note") or "")
            character_ids = self._normalize_ints(item.get("character_ids"))
            metadata = self._normalize_metadata(item.get("metadata"))
            for key in ("hostile_count", "sender", "channel", "jump_count", "direction"):
                value = item.get(key)
                if value is not None and value != "" and key not in metadata:
                    metadata[key] = value
            if not system or (not names and not raw_text and not character_ids):
                continue
            reports.append(
                IntelReport(
                    report_id=str(item.get("id") or uuid4().hex),
                    system=system,
                    names=names,
                    source=str(item.get("source") or "ocr"),
                    source_instance=str(item.get("source_instance") or ""),
                    system_id=self._optional_int(item.get("system_id")),
                    character_ids=character_ids,
                    confidence=item.get("confidence"),
                    note=str(item.get("note") or ""),
                    raw_text=raw_text,
                    metadata=metadata,
                    seen_at=str(item.get("seen_at") or utc_now_iso()),
                    received_at=str(
                        item.get("received_at") or item.get("seen_at") or utc_now_iso()
                    ),
                    stream_position=_observe_stream_position(
                        self._optional_int(item.get("_stream_position"))
                        or _new_stream_position()
                    ),
                    acknowledged_at=str(item.get("acknowledged_at") or ""),
                    acknowledged_by=str(item.get("acknowledged_by") or ""),
                    acknowledgement_note=str(item.get("acknowledgement_note") or ""),
                )
            )
            self._ensure_system(system)
        return reports

    def _save_reports(self) -> None:
        for report in self._reports:
            if report.stream_position <= 0:
                report.stream_position = _new_stream_position()
        self._filepath.write_text(
            json.dumps(
                [
                    {
                        **report.to_dict(),
                        "_stream_position": report.stream_position,
                    }
                    for report in self._reports
                ],
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    def _ensure_system(self, system: str) -> None:
        if system in self._systems:
            return
        if not self._allow_unmapped_systems:
            return
        self._systems[system] = self._generated_system(system)

    def _generated_system(self, system: str) -> StarSystem:
        digest = hashlib.sha256(system.encode("utf-8")).digest()
        x = 90 + int.from_bytes(digest[:2], "big") / 65535 * 820
        y = 90 + int.from_bytes(digest[2:4], "big") / 65535 * 520
        return StarSystem(system, round(x, 1), round(y, 1), "Unmapped", None)

    def _aggregate_by_system(
        self,
        reports: list[dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        intel: dict[str, dict[str, Any]] = {}
        for report in reports:
            system = report["system"]
            entry = intel.setdefault(system, self._empty_system_intel())
            names = set(report["names"])
            entry["hostiles"].update(names)
            entry["hostile_count"] = len(entry["hostiles"])
            entry["latest_seen"] = max(
                entry["latest_seen"] or report["seen_at"],
                report["seen_at"],
            )
            entry["report_count"] += 1

        for entry in intel.values():
            entry["hostiles"] = sorted(entry["hostiles"])
        return intel

    def _aggregate_active_by_system(
        self,
        active_items: list[dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        intel: dict[str, dict[str, Any]] = {}
        detector_counts: dict[str, dict[str, tuple[str, int]]] = {}
        for item in active_items:
            system = str(item.get("system_name") or "").strip()
            if not system:
                continue
            entry = intel.setdefault(system, self._empty_system_intel())
            name = str(item.get("name") or "").strip()
            raw_text = str(item.get("raw_text") or "").strip()
            label = name or raw_text
            is_hostile = self._active_item_is_hostile(item)
            entry["latest_seen"] = max(
                entry["latest_seen"] or item["last_seen_at"],
                item["last_seen_at"],
            )
            metadata = (
                item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            )
            if metadata.get("system_state") and metadata.get("freshness") == "unknown":
                entry["freshness"] = "unknown"
            source = str(item.get("source") or "").strip().casefold()
            has_identity_metadata = any(
                key in metadata
                for key in ("identity_status", "contact_standing", "standing")
            )
            if (
                source == "eve-sentry-detector"
                and "hostile_icon_count" in metadata
                and (
                    str(item.get("target_type") or "").strip().casefold() == "system"
                    or bool(metadata.get("presence_only"))
                    or not has_identity_metadata
                    or (has_identity_metadata and is_hostile)
                )
            ):
                snapshot_seen_at = str(
                    metadata.get("hostile_icon_seen_at")
                    or item.get("last_seen_at")
                    or ""
                )
                if (
                    label
                    and is_hostile
                    and snapshot_seen_at == str(item.get("last_seen_at") or "")
                ):
                    entry["hostiles"].add(label)
                    entry["report_count"] += max(
                        1,
                        int(item.get("seen_count") or 1),
                    )
                client_id = str(
                    metadata.get("client_id")
                    or item.get("source_instance")
                    or "unknown"
                ).strip() or "unknown"
                try:
                    icon_count = max(0, int(metadata.get("hostile_icon_count") or 0))
                except (TypeError, ValueError):
                    icon_count = 0
                node_counts = detector_counts.setdefault(system, {})
                previous = node_counts.get(client_id)
                if previous is None or snapshot_seen_at >= previous[0]:
                    node_counts[client_id] = (snapshot_seen_at, icon_count)
                continue
            if (
                source == "eve-sentry-detector"
                and str(item.get("target_type") or "").strip().casefold()
                == "character"
            ):
                if label and is_hostile:
                    entry["hostiles"].add(label)
                    entry["report_count"] += max(
                        1,
                        int(item.get("seen_count") or 1),
                    )
                continue
            if label and is_hostile:
                entry["hostiles"].add(label)
            if is_hostile:
                entry["report_count"] += max(1, int(item.get("seen_count") or 1))
            hostile_count = metadata.get("hostile_count")
            if is_hostile and isinstance(hostile_count, int) and hostile_count > 0:
                entry["hostile_count"] += hostile_count
            elif is_hostile and label:
                entry["hostile_count"] += 1

        for system, node_counts in detector_counts.items():
            if node_counts:
                intel[system]["hostile_count"] += max(
                    count for _, count in node_counts.values()
                )

        for entry in intel.values():
            entry["hostiles"] = sorted(entry["hostiles"])
        return intel

    def _active_item_is_hostile(self, item: dict[str, Any]) -> bool:
        from app.esi.organization_relations import PENDING_SOURCE, STANDING_SOURCE
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        source = str(item.get("source") or "").strip().casefold()
        if source == "eve-sentry-detector" and metadata.get("presence_only"):
            try:
                return int(metadata.get("hostile_icon_count") or 0) > 0
            except (TypeError, ValueError):
                return False
        hostile_count = metadata.get("hostile_count")
        if isinstance(hostile_count, int) and hostile_count > 0:
            return True

        if source not in {"local_ocr", "ocr", "eve-sentry-detector"}:
            return False

        # OCR rows are enriched asynchronously. Once ESI has resolved a
        # character, activity aggregation must apply the same hostile identity
        # rules as report scoring. Contact standing is optional, so relying on
        # it alone silently drops hostile corporation/alliance matches.
        scorer = self._scorer
        watchlist = getattr(scorer, "watchlist", None)
        if watchlist is not None:
            name = str(item.get("name") or "").strip().casefold()
            blacklist = {
                str(value).strip().casefold()
                for value in (getattr(watchlist, "blacklist", set()) or set())
                if str(value).strip()
            }
            if name and name in blacklist:
                return True

            profiles = metadata.get("character_profiles")
            if isinstance(profiles, list):
                hostile_corporations = set(
                    getattr(watchlist, "hostile_corporation_ids", set()) or set()
                )
                hostile_alliances = set(
                    getattr(watchlist, "hostile_alliance_ids", set()) or set()
                )
                friendly_corporations = set(
                    getattr(watchlist, "friendly_corporation_ids", set()) or set()
                )
                friendly_alliances = set(
                    getattr(watchlist, "friendly_alliance_ids", set()) or set()
                )
                hostile_threshold = getattr(
                    watchlist,
                    "hostile_standing_threshold",
                    0.0,
                )
                friendly_profile = False
                neutral_hostile_profile = False
                unprotected_neutral_hostile_profile = False
                threshold_hostile_profile = False
                for profile in profiles:
                    if not isinstance(profile, dict):
                        continue
                    profile = classification_profile(profile)
                    corporation_id = self._optional_int(profile.get("corporation_id"))
                    alliance_id = self._optional_int(profile.get("alliance_id"))
                    if (
                        corporation_id is not None
                        and corporation_id in hostile_corporations
                    ) or (
                        alliance_id is not None
                        and alliance_id in hostile_alliances
                    ):
                        return True
                    profile_friendly = (
                        corporation_id in friendly_corporations
                        or alliance_id in friendly_alliances
                    )
                    if profile_friendly:
                        friendly_profile = True
                    standing = self._optional_float(profile.get("contact_standing"))
                    if standing is None:
                        standing = self._optional_float(profile.get("standing"))
                    organization_rule = profile.get("standing_source") == STANDING_SOURCE
                    profile_threshold = 0.0 if organization_rule else hostile_threshold
                    if organization_rule and standing is not None and standing > 0:
                        friendly_profile = True
                    if (
                        standing is not None
                        and profile_threshold is not None
                        and standing <= float(profile_threshold)
                    ):
                        if standing == 0 if organization_rule else isclose(standing, 0.0, abs_tol=1e-9):
                            neutral_hostile_profile = True
                            if not profile_friendly:
                                unprotected_neutral_hostile_profile = True
                        else:
                            threshold_hostile_profile = True
                if (
                    threshold_hostile_profile
                    or unprotected_neutral_hostile_profile
                ):
                    return True
                if friendly_profile:
                    # A configured friendly affiliation is allowed to protect
                    # neutral standing (0) and the shared icon count. Negative
                    # and other threshold-matched standings returned above.
                    return False
                if neutral_hostile_profile:
                    return True

                if any(isinstance(profile, dict) and (profile.get("affiliation_trusted") is False
                       or profile.get("standing_source") == PENDING_SOURCE)
                       for profile in profiles):
                    # Do not reintroduce rejected organization standing via flattened metadata.
                    return False

        standing = self._optional_float(
            metadata.get("contact_standing", metadata.get("standing"))
        )
        if metadata.get("standing_source") == PENDING_SOURCE:
            return False
        if metadata.get("standing_source") == STANDING_SOURCE:
            return standing is not None and standing <= 0
        if standing is None:
            return False
        watchlist = getattr(scorer, "watchlist", None)
        friendly_threshold = getattr(watchlist, "friendly_standing_threshold", 5.0)
        hostile_threshold = getattr(watchlist, "hostile_standing_threshold", 0.0)
        if friendly_threshold is not None and standing >= float(friendly_threshold):
            return False
        return hostile_threshold is not None and standing <= float(hostile_threshold)

    def _aggregate_by_character(
        self,
        reports: list[dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        intel: dict[str, dict[str, Any]] = {}
        for report in reports:
            for name in report["names"]:
                entry = intel.setdefault(
                    name,
                    {
                        "name": name,
                        "systems": set(),
                        "first_seen": report["seen_at"],
                        "latest_seen": report["seen_at"],
                        "sighting_count": 0,
                    },
                )
                entry["systems"].add(report["system"])
                entry["first_seen"] = min(entry["first_seen"], report["seen_at"])
                entry["latest_seen"] = max(entry["latest_seen"], report["seen_at"])
                entry["sighting_count"] += 1

        for entry in intel.values():
            entry["systems"] = sorted(entry["systems"])
        return intel

    def _empty_system_intel(self) -> dict[str, Any]:
        return {
            "hostiles": set(),
            "hostile_count": 0,
            "latest_seen": None,
            "report_count": 0,
        }

    def _normalize_system(self, system: str) -> str:
        return system.strip() or "Unknown"

    def _normalize_names(self, names: list[str] | Any) -> list[str]:
        if isinstance(names, str):
            names = [names]
        if not isinstance(names, list):
            return []
        seen: set[str] = set()
        result: list[str] = []
        for name in names:
            text = str(name).strip()
            if text and text not in seen:
                seen.add(text)
                result.append(text)
        return result

    def _normalize_ints(self, values: Any) -> list[int]:
        if values is None:
            return []
        if isinstance(values, int):
            values = [values]
        if not isinstance(values, list):
            return []
        seen: set[int] = set()
        result: list[int] = []
        for value in values:
            try:
                number = int(value)
            except (TypeError, ValueError):
                continue
            if number > 0 and number not in seen:
                seen.add(number)
                result.append(number)
        return result

    def _normalize_metadata(self, value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            return {}
        result: dict[str, Any] = {}
        for key, item in value.items():
            text = str(key).strip()
            if text:
                result[text] = item
        return result

    def _optional_int(self, value: Any) -> int | None:
        if value in {None, ""}:
            return None
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return number if number > 0 else None

    def _optional_float(self, value: Any) -> float | None:
        if value in {None, ""}:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
