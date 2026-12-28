"""Published snapshots shared by realtime event consumers."""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ActiveEventSnapshot:
    """One cache generation; owned payloads must not change after publication."""

    generation: int
    created_at: float
    state_event_seq: int
    state: tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]
    report_cursors: dict[str, tuple[int, str]] | None = None

    def is_fresh(self, generation: int, now: float, ttl: float, minimum_seq: int) -> bool:
        return (
            self.generation == generation
            and now - self.created_at < ttl
            and self.state_event_seq >= minimum_seq
        )

    def copy_result(
        self,
        ready: bool,
        report_cursors: dict[str, tuple[int, str]] | None = None,
    ) -> tuple[
        list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], int, bool,
    ]:
        """Copy mutable consumer data without holding the shared builder lock."""
        if report_cursors is not None:
            report_cursors.clear()
            report_cursors.update(self.report_cursors or {})
        return (*copy.deepcopy(self.state), self.state_event_seq, ready)


_ACTIVE_EVENT_SNAPSHOT_INIT_LOCK = threading.Lock()


def cached_active_snapshot(
    store: Any,
    *,
    build_state: Callable[..., tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]],
    get_generation: Callable[[], int],
    ttl: float,
    wait_seconds: float,
    minimum_state_event_seq: int = 0,
    report_cursors: dict[str, tuple[int, str]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], int, bool]:
    """Share one consistent snapshot per store, generation and TTL window."""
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
        get_generation(),
        time.monotonic(),
        ttl,
        required_state_event_seq,
    ):
        return entry.copy_result(True, report_cursors)

    # Only builders serialize. Ordinary readers do not wait for a slow
    # refresh; durable replay may wait briefly for its required watermark.
    acquired = (
        cache["lock"].acquire(
            timeout=wait_seconds,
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
            get_generation(),
            time.monotonic(),
            ttl,
            required_state_event_seq,
        )
        return entry.copy_result(ready, report_cursors)
    try:
        # Callers may have waited behind a slow builder. Re-read both
        # values under the cache lock so an old waiter cannot publish an
        # already-expired entry or move the cache generation backwards.
        now = time.monotonic()
        generation = get_generation()
        entry = cache["entry"]
        if entry is None or not entry.is_fresh(
            generation, now, ttl,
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
                state = build_state(
                    store,
                    active_items=snapshot_items,
                    reports=snapshot_reports,
                )
                snapshot_cursors = {
                    f"evt_{report.report_id}": store._report_stream_cursor(report)
                    for report in snapshot_reports
                }
            else:
                state = build_state(store)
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
