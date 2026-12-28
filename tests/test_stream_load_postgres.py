"""Loopback pressure test. Run with a disposable PostgreSQL test database and -s."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import math
import os
import threading
import time
from urllib.request import Request, urlopen

import pytest

from app.server import http_server
from tests.test_authority_postgres import postgres_dsn, store  # noqa: F401
from tests.test_stream_capacity import request


LIMIT = int(os.environ.get("EVE_SENTRY_TEST_SSE_LIMIT", "16"))


def percentiles(samples):
    ordered = sorted(samples)
    return {f"p{p}": round(ordered[math.ceil(p * len(ordered) / 100) - 1], 2) for p in (95, 99)}


@pytest.mark.parametrize("connections", [LIMIT // 2, LIMIT])
def test_sse_pressure_and_replay(store, monkeypatch, connections):  # noqa: F811
    assert LIMIT >= 4
    monkeypatch.setattr(http_server, "MAX_SSE_CONNECTIONS", LIMIT)
    server = http_server.IntelHTTPServer(store, host="127.0.0.1", port=0)
    server.start()
    snapshot = "/api/v1/events?bootstrap=1&timeout=0"
    timings = {"presence": [], "heartbeat": [], "poll": [], "reconnect": []}

    def timed(name, path, data=None):
        started = time.perf_counter()
        status, _, _ = request(server, path, data)
        timings[name].append((time.perf_counter() - started) * 1000)
        return status

    try:
        with ExitStack() as streams, ThreadPoolExecutor(max_workers=3) as pool:
            for _ in range(connections):
                stream = streams.enter_context(urlopen(
                    server.url + "/api/v1/events?bootstrap=1&heartbeat=1&timeout=90", timeout=10,
                ))
                assert b"connected" in stream.readline()
            assert http_server._active_event_stream_count() == connections
            threads = threading.active_count()
            for index in range(20):
                poll = pool.submit(timed, "poll", snapshot)
                reconnect = pool.submit(timed, "reconnect", "/api/events?timeout=0")
                heartbeat = pool.submit(timed, "heartbeat", "/api/v1/clients/heartbeats", {
                    "client_id": "load", "client_type": "detector_client", "heartbeat_interval_seconds": 10,
                })
                status = timed("presence", "/api/v1/hostile-presence", {
                    "client_id": "load", "source_instance": "fixture", "system_name": "Tama",
                    "hostile_icon_count": 1 - index % 2,
                })
                assert status in (200, 201) and heartbeat.result() in (200, 201)
                expected = 503 if connections == LIMIT else 200
                assert poll.result() == reconnect.result() == expected
        # A disconnected peer becomes visible to the handler on its next write.
        deadline = time.monotonic() + 10
        while http_server._active_event_stream_count() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert http_server._active_event_stream_count() == 0
        events = store.list_intel_event_page()
        assert [event["event_type"] for event in events] == ["alert.entered", "alert.cleared"] * 10
        assert store.read_active_event_snapshot()[0] == []
        resume = Request(server.url + snapshot + "&limit=3", headers={"Last-Event-ID": "state:0"})
        with urlopen(resume, timeout=10) as response:
            frames = response.read().decode().split("\n\n")
        ids = [frame.splitlines()[0] for frame in frames if "\nevent: alert\n" in frame or "\nevent: safe\n" in frame]
        assert ids == [f"id: state:{event['seq']}" for event in events]
        assert any(frame.startswith(ids[-1] + "\nevent: bootstrap\n") for frame in frames)
        metrics = store.db_write_metrics()
        assert metrics["waiting"] == metrics["in_flight"] == 0
        print(json.dumps({
            "connections": connections,
            "threads": threads,
            "http_ms": {name: percentiles(times) for name, times in timings.items()},
            "write_queue": metrics,
        }))
    finally:
        server.stop()
