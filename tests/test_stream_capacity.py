"""Overload must not block HTTP ingestion or reorder committed state."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from urllib.parse import urlparse

import pytest

from app.server import http_server, postgres_store
from app.server.intel_store import IntelStore


@pytest.fixture
def server(tmp_path):
    store = IntelStore(tmp_path / "intel.json")
    instance = http_server.IntelHTTPServer(store, host="127.0.0.1", port=0)
    instance.start()
    try:
        yield instance
    finally:
        instance.stop()
        store.close()


def request(server, path, data=None):
    url = urlparse(server.url)
    connection = HTTPConnection(url.hostname, url.port, timeout=8)
    try:
        if data is None:
            connection.request("GET", path)
        else:
            connection.request("POST", path, json.dumps(data), {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, response.headers, response.read()
    finally:
        connection.close()


def test_mixed_reconnects_leave_capacity_for_heartbeats_and_reports(server, monkeypatch):
    monkeypatch.setattr(http_server, "MAX_SSE_CONNECTIONS", 4)
    handler = http_server.IntelRequestHandler
    original = handler._write_sse_comment
    occupied = threading.Barrier(5, timeout=10)
    release = threading.Event()

    def hold(self, comment):
        original(self, comment)
        if comment == "connected" and not release.is_set():
            occupied.wait()
            assert release.wait(15)

    monkeypatch.setattr(handler, "_write_sse_comment", hold)
    short = "/api/v1/events?bootstrap=1&timeout=0"
    legacy = "/api/events?timeout=0"
    with ThreadPoolExecutor(max_workers=10) as pool:
        connections = [pool.submit(request, server, path) for path in [legacy, short] * 2]
        try:
            occupied.wait()
            excess = [pool.submit(request, server, path) for path in [short, legacy] * 2]
            heartbeat = pool.submit(request, server, "/api/v1/clients/heartbeats", {
                "client_id": "detector", "client_type": "detector_client",
                "heartbeat_interval_seconds": 10,
            })
            presence = pool.submit(request, server, "/api/v1/hostile-presence", {
                "client_id": "detector", "system_name": "Tama",
                "source_instance": "window", "hostile_icon_count": 2,
            })
            for future in excess:
                status, headers, body = future.result()
                assert status == 503 and int(headers["Retry-After"]) > 0
                assert b"event:" not in body
            assert heartbeat.result()[0] in (200, 201)
            assert presence.result()[0] == 201
            info = json.loads(request(server, "/api/health")[2])["health"]["events"]["sse"]
            assert info["active_connections"] == info["max_connections"] == 4
            assert info["rejected_capacity"] >= 4
        finally:
            release.set()
        assert [future.result()[0] for future in connections] == [200] * 4
    assert http_server._active_event_stream_count() == 0
    assert request(server, short)[0] == 200


def test_slow_writes_defer_new_streams_until_fifo_drains(server, monkeypatch):
    store = postgres_store.PostgreSQLIntelStore.__new__(postgres_store.PostgreSQLIntelStore)
    monkeypatch.setattr(server.store, "db_write_backlogged", lambda: store.db_write_backlogged(), raising=False)
    first = store._reserve_db_write()
    store._wait_for_db_write(first)
    second = store._reserve_db_write()
    third = store._reserve_db_write()
    order = []

    def write(ticket):
        store._wait_for_db_write(ticket)
        try:
            order.append(ticket)
        finally:
            store._finish_db_write(ticket)

    with ThreadPoolExecutor(max_workers=2) as pool:
        last = pool.submit(write, third)
        middle = pool.submit(write, second)
        try:
            monkeypatch.setattr(postgres_store, "DB_WRITE_WAIT_LOG_SECONDS", 0)
            live = store.db_write_metrics()
            assert live["waiting"] == 2 and live["in_flight"] == 1
            assert live["oldest_wait_ms"] >= 0
            assert request(server, "/api/v1/events?timeout=0")[0] == 503
            assert request(server, "/api/livez")[0] == 200
        finally:
            store._finish_db_write(first)
        middle.result()
        last.result()
    assert order == [second, third]
    assert request(server, "/api/v1/events?timeout=0")[0] == 200
    store._postgres_safe_dsn = "private"
    handler = http_server.IntelRequestHandler.__new__(http_server.IntelRequestHandler)
    metrics = handler._storage_health(store)["write_queue"]
    assert metrics["waiting"] == metrics["in_flight"] == metrics["oldest_wait_ms"] == 0
    assert metrics["peak_waiting"] == 2 and metrics["sample_count"] == 3
    assert metrics["slow_waits"] == 2 and metrics["p99_wait_ms"] >= metrics["p95_wait_ms"] > 0
    assert metrics["p99_write_ms"] >= metrics["p95_write_ms"] > 0
    assert "private" not in str(metrics)


def test_broken_stream_returns_capacity(monkeypatch, server):
    handler = http_server.IntelRequestHandler
    monkeypatch.setattr(http_server, "MAX_SSE_CONNECTIONS", 1)

    def broken(self, comment):
        raise BrokenPipeError()

    with monkeypatch.context() as patch:
        patch.setattr(handler, "_write_sse_comment", broken)
        assert request(server, "/api/events?timeout=0")[0] == 200
    assert request(server, "/api/events?timeout=0")[0] == 200
    assert http_server._active_event_stream_count() == 0
