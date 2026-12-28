"""OCR identity resolution, background refresh and post-commit wakeups."""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core.models import Observation, utc_now_iso
from app.server.capture_state import capture_guard
from app.server.personnel_routing import personnel_read, personnel_task


logger = logging.getLogger(__name__)

# Identity refresh must retain the current authenticated capture owner.
_SEAT_ACCOUNT_ID_KEY = "_server_seat_account_id"
_SEAT_KEY_ID_KEY = "_server_seat_key_id"


@dataclass(frozen=True)
class _OcrEsiTask:
    active_id: str
    report_id: str
    client_id: str
    original_name: str
    force_profile_refresh: bool = False


class OcrEnrichmentMixin:
    """Resolve identities outside the store lock, then publish only current results."""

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
                runtime = self._personnel_runtime
                stale_profile = any(
                    any(profile.get(key) != (runtime.profile(profile["character_id"]) or {}).get(key)
                        for key in ("name", "revision", "affiliation_fetched_at"))
                    for profile in character_profiles if profile.get("character_id")
                )
                if (guard != (current_item.first_seen_at, current_item.last_seen_at, current_item.system_name)
                        or stale_profile or scorer_guard is not self._scorer
                        or contacts_guard != self._enricher.contact_standings()):
                    if current_item.character_id:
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
