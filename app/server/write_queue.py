"""Bounded timings for the PostgreSQL store's ordered state writes."""

from collections import deque
from math import ceil
from time import monotonic


class WriteQueueStats:
    """Update under the store's ticket condition. Keep no request data."""

    def __init__(self) -> None:
        self.pending: dict[int, float] = {}
        self.active: tuple[int, float, float] | None = None
        self.peak_waiting = 0
        self.slow_waits = 0
        self.samples: deque[tuple[float, float]] = deque(maxlen=512)

    def reserve(self, ticket: int) -> None:
        self.pending[ticket] = monotonic()
        self.peak_waiting = max(self.peak_waiting, len(self.pending))

    def start(self, ticket: int, slow_seconds: float) -> float:
        now = monotonic()
        wait = now - self.pending.pop(ticket, now)
        self.active = (ticket, now, wait)
        if wait >= slow_seconds:
            self.slow_waits += 1
        return wait

    def finish(self, ticket: int) -> None:
        if self.active and self.active[0] == ticket:
            _, started, wait = self.active
            self.samples.append((wait, monotonic() - started))
            self.active = None

    def oldest(self) -> float:
        return monotonic() - next(iter(self.pending.values())) if self.pending else 0.0

    def snapshot(self):
        return {
            "waiting": len(self.pending),
            "in_flight": int(self.active is not None),
            "oldest_wait_ms": round(self.oldest() * 1000, 3),
            "peak_waiting": self.peak_waiting,
            "slow_waits": self.slow_waits,
            "sample_count": len(self.samples),
        }, tuple(self.samples)


def write_percentiles(samples: tuple[tuple[float, float], ...]) -> dict[str, float | None]:
    """Nearest-rank percentiles. Sort only a copy, outside the write lock."""
    result = {}
    for index, label in enumerate(("wait", "write")):
        values = sorted(pair[index] for pair in samples)
        for percent in (95, 99):
            rank = ceil(len(values) * percent / 100)
            result[f"p{percent}_{label}_ms"] = round(values[rank - 1] * 1000, 3) if rank else None
    return result
