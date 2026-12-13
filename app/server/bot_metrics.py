"""Shared view of the two delivery stores. Timestamps are Unix seconds."""

from __future__ import annotations

import time
from typing import Any

HOUR = 3600
ERROR_CODES = {"rate_limited", "rejected", "transport", "send_failed"}


def delivery_metrics(state: dict, buckets: dict[int, dict], *, now: int | None = None) -> dict[str, Any] | None:
    """Use 24 aligned hourly buckets. Hours before the first sample stay unknown."""
    if not state or not state.get("started_at"):
        return None
    current = (int(time.time()) if now is None else now) // HOUR
    midnight = current - (current + 8) % 24
    start = int(state["started_at"])
    today = count = elapsed = retries = 0
    hours = []
    for hour in range(current - 23, current + 1):
        if hour < start // HOUR:
            hours.append({"at": hour * HOUR, "success": None, "failed": None})
            continue
        row = buckets.get(hour, {})
        success = int(row.get("success", 0))
        failed = int(row.get("failed", 0))
        count += success + failed
        elapsed += int(row.get("elapsed_ms", 0))
        retries += int(row.get("retries", 0))
        if hour >= midnight:
            today += success + failed
        hours.append({"at": hour * HOUR, "success": success, "failed": failed})
    code = state.get("last_error")
    return {
        "started_at": start,
        "last_attempt_at": int(state["last_attempt_at"]),
        "last_failure_at": int(state.get("last_failure_at") or 0) or None,
        "last_error": code if code in ERROR_CODES else None,
        "consecutive_failures": int(state["consecutive_failures"]),
        "today": today,
        "sample_count": count,
        "avg_latency_ms": round(elapsed / count, 1) if count else None,
        "retries": retries,
        "hourly": hours,
    }


def record_timing(connection, platform: str, success: bool, elapsed_ms: int, retry: bool, error: str) -> None:
    """Update Feishu state in the same transaction as its lifetime counters."""
    now = int(time.time())
    hour = now // HOUR
    connection.execute("""
        INSERT INTO bot_delivery_state
            (platform_id, started_at, last_attempt_at, consecutive_failures, last_failure_at, last_error)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (platform_id) DO UPDATE SET
            last_attempt_at = excluded.last_attempt_at,
            consecutive_failures = CASE WHEN excluded.consecutive_failures = 0 THEN 0
                ELSE bot_delivery_state.consecutive_failures + 1 END,
            last_failure_at = COALESCE(excluded.last_failure_at, bot_delivery_state.last_failure_at),
            last_error = COALESCE(excluded.last_error, bot_delivery_state.last_error)
    """, (platform, now, now, int(not success), None if success else now,
          None if success else error if error in ERROR_CODES else "send_failed"))
    connection.execute("""
        INSERT INTO bot_delivery_hours (platform_id, hour, success, failed, elapsed_ms, retries)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (platform_id, hour) DO UPDATE SET
            success = bot_delivery_hours.success + excluded.success,
            failed = bot_delivery_hours.failed + excluded.failed,
            elapsed_ms = bot_delivery_hours.elapsed_ms + excluded.elapsed_ms,
            retries = bot_delivery_hours.retries + excluded.retries
    """, (platform, hour, int(success), int(not success), elapsed_ms, int(retry)))
    connection.execute("DELETE FROM bot_delivery_hours WHERE platform_id = ? AND hour < ?",
                       (platform, hour - 23))
