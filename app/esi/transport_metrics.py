"""Bounded, credential-free metrics for logical ESI transport requests."""

import logging
import math
import re
import threading
import time
from collections import Counter, defaultdict, deque
from functools import wraps
from urllib.error import HTTPError
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

# Only these operation names may be retained. None matches a numeric path ID.
_ENDPOINTS = {
    ("POST", "universe", "ids"): "resolve_ids",
    ("POST", "universe", "names"): "resolve_names",
    ("POST", "characters", "affiliation"): "get_character_affiliations",
    ("GET", "characters", None): "get_character",
    ("GET", "corporations", None): "get_corporation",
    ("GET", "alliances", None): "get_alliance",
    ("GET", "universe", "systems", None): "get_system",
    ("GET", "characters", None, "search"): "search_characters",
    ("GET", "characters", None, "location"): "get_character_location",
    ("GET", "characters", None, "standings"): "get_character_standings",
    ("GET", "characters", None, "contacts"): "get_character_contacts",
    ("GET", "corporations", None, "contacts"): "get_corporation_contacts",
    ("GET", "alliances", None, "contacts"): "get_alliance_contacts",
}


def operation_name(method: str, path: str) -> str | None:
    """Return only known operation names, never user-provided path segments."""
    parts = path.strip("/").split("/")
    if parts[0] in {"latest", "legacy", "dev"} or re.fullmatch(r"v[0-9]+", parts[0]):
        parts = parts[1:]
    template = tuple(None if part.isascii() and part.isdecimal() else part for part in parts)
    return _ENDPOINTS.get((method, *template))


class TransportMetrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.counts = Counter()
        self.samples = deque(maxlen=1000)
        self._endpoint_counts = Counter()
        self._endpoint_samples = defaultdict(lambda: deque(maxlen=1000))

    def record_relay_attempt(self, method: str, path: str, started: float, finished: float) -> None:
        endpoint = operation_name(method, path)
        if endpoint is not None:
            with self.lock:
                self._endpoint_counts[endpoint] += 1
                self._endpoint_samples[endpoint].append((finished, (finished - started) * 1000))

    def endpoint_snapshot(self) -> dict[str, dict[str, int | float | None]]:
        """Cumulative Relay attempts and nearest-rank P95 of recent completed calls."""
        with self.lock:
            cutoff = time.monotonic() - 300
            counts = self._endpoint_counts.copy()
            recent = {
                endpoint: [value for at, value in samples if at >= cutoff]
                for endpoint, samples in self._endpoint_samples.items()
            }
        result = {}
        for endpoint, values in recent.items():
            values.sort()
            p95 = values[math.ceil(len(values) * 0.95) - 1] if values else None
            result[endpoint] = {"requests": counts[endpoint], "p95_ms": p95}
        return result

    def record(self, *, mode, route, attempted, status, elapsed):
        success = 200 <= status < 400
        with self.lock:
            self.counts["requests"] += 1
            self.counts["attempts"] += int(attempted)
            self.counts["success"] += int(success)
            self.counts["final_errors"] += int(not success)
            self.counts["first_attempt_errors"] += int(attempted and not success)
            self.counts["budget_or_validation_errors"] += int(not attempted)
            self.samples.append((time.monotonic(), elapsed))
        logger.info(
            "esi_transport mode=%s route=%s attempted=%s status=%s elapsed_ms=%.1f retry=0 fallback=0",
            mode,
            route,
            attempted,
            status,
            elapsed,
        )

    def snapshot(self):
        with self.lock:
            values = sorted(
                value for at, value in self.samples if time.monotonic() - at <= 300
            )
            return {
                **self.counts,
                "retries": 0,
                "fallbacks": 0,
                "sample_window_seconds": 300,
                "sample_count": len(values),
                "sample_limit": 1000,
                "p50_ms": values[len(values) // 2] if values else None,
                "p95_ms": values[min(len(values) - 1, int(len(values) * 0.95))]
                if values
                else None,
                "max_ms": max(values) if values else None,
            }


def observe_transport(function):
    @wraps(function)
    def measured(self, request, *, timeout, probe=False):
        started = time.monotonic()
        self.local.attempted = False
        self.local.relay_started_at = None
        if probe:
            # Probe outcomes have their own denominator and latency series.
            return function(self, request, timeout=timeout, probe=True)
        status = 0
        path = urlsplit(request.full_url).path
        parts = path.split("/")
        route = (
            "contacts"
            if "contacts" in parts
            else "affiliation"
            if "affiliation" in parts
            else "public"
        )
        try:
            result = function(self, request, timeout=timeout)
            status = result.status
            return result
        except HTTPError as exc:
            status = exc.code
            raise
        finally:
            finished = time.monotonic()
            if self.local.relay_started_at is not None:
                self.telemetry.record_relay_attempt(request.get_method(), path, self.local.relay_started_at, finished)
            self.telemetry.record(
                mode="relay" if self.relay_host else "direct",
                route=route,
                attempted=self.local.attempted,
                status=status,
                elapsed=(finished - started) * 1000,
            )

    return measured
