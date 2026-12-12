"""Low-frequency public ESI check using the server's actual Relay transport."""

import json
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import UTC, datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request

from app.esi.transport import HOST, TransportEsiClient

INTERVAL = 300
TIMEOUT = 5
JITA = 30000142
HISTORY_SIZE = 12


class RelayProbe:
    def __init__(self, client: TransportEsiClient):
        self.pool = client.connections
        self.request = Request(
            f"https://{HOST}/latest/universe/systems/{JITA}/",
            headers={"Accept": "application/json", "User-Agent": client.user_agent},
        )
        self.lock = threading.Lock()
        self._reset(self.pool.relay_target)

    def _reset(self, target) -> None:
        self.target = target
        self.last = {}
        self.attempts = self.successes = self.consecutive_failures = 0
        self.last_success_at = None
        self.history = deque(maxlen=HISTORY_SIZE)

    def snapshot(self) -> dict:
        with self.lock:
            if self.target is not self.pool.relay_target:
                return {"status": "pending", "attempts": 0, "successes": 0}
            result = {"status": "pending", **self.last, "attempts": self.attempts, "successes": self.successes}
            if self.history:
                result.update(
                    consecutive_failures=self.consecutive_failures,
                    last_success_at=self.last_success_at,
                    history=[dict(sample) for sample in self.history],
                )
            return result

    def _check(self) -> str:
        try:
            with self.pool(self.request, timeout=TIMEOUT, probe=True) as response:
                data = json.load(response)
                if response.status != 200 or not isinstance(data, dict) or data.get("system_id") != JITA:
                    return "invalid_response"
                return "ok"
        except HTTPError as exc:
            exc.close()
            return "rate_limited" if exc.code in (420, 429) else "upstream_http"
        except URLError:
            return "transport" if self.pool.local.attempted else "busy"
        except (ValueError, RecursionError):
            return "invalid_response"
        except Exception:  # noqa: BLE001 - isolate the background diagnostic from the server
            # Keep the worker alive without exposing exception messages or payloads.
            return "internal"

    def run_once(self) -> int:
        target = self.pool.relay_target
        if not target[0]:
            return INTERVAL
        remaining = self.pool.rate_limit_snapshot()["remaining_seconds"]
        if remaining:
            return min(INTERVAL, remaining)
        start = time.monotonic()
        status = self._check()
        duration = round((time.monotonic() - start) * 1000)
        with self.lock:
            if target is not self.pool.relay_target:
                return INTERVAL
            if self.target is not target:
                self._reset(target)
            self.last = {"status": status, "checked_at": datetime.now(UTC).isoformat()}
            if status == "busy":
                return 15
            self.last["elapsed_ms"] = duration
            self.attempts += 1
            self.history.append(self.last)
            if status == "ok":
                self.successes += 1
                self.last_success_at = self.last["checked_at"]
                self.consecutive_failures = 0
            else:
                self.consecutive_failures += 1
        return INTERVAL

    def run(self, stop: threading.Event) -> None:
        delay = 10
        while not stop.wait(delay):
            delay = self.run_once()


@contextmanager
def monitor_relay(client):
    if not isinstance(client, TransportEsiClient) or not client.connections.relay_host:
        yield
        return
    probe = RelayProbe(client)
    stop = threading.Event()
    worker = threading.Thread(target=probe.run, args=(stop,), name="esi-relay-probe", daemon=True)
    client.relay_probe = probe
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join(timeout=TIMEOUT + 1)
        client.relay_probe = None
