"""Relay diagnostics use real transport policy and a deterministic fake upstream."""

import json
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest

from app.esi.gateway_observation import transport_gateway
from app.esi.relay_probe import RelayProbe, monitor_relay
from app.esi.transport import EsiConnections, TransportEsiClient
from tests.test_esi_transport import Connection, Response
from tests.test_gateway_observation import client, health


def test_health_includes_sanitized_relay_counts_without_triggering_probe(monkeypatch):
    transport = client()
    relay = {
        "busy": 3, "rejected": 1, "busy_5m": 0, "rejected_5m": 1, "stream_errors_5m": True,
        "connect_errors_5m": -1, "token": 444, "active": 2, "max_tunnels": 6,
    }
    connection = Connection([Response(json.dumps(health(relay=relay)).encode())])
    monkeypatch.setattr("app.esi.gateway_observation.http.client.HTTPConnection", lambda *a, **kw: connection)
    monkeypatch.setattr(transport.connections, "_connection", lambda *_: pytest.fail("unexpected ESI call"))
    with monitor_relay(transport):
        result = transport_gateway(transport)
        assert result["probe"] == {"status": "pending", "successes": 0, "attempts": 0}
        assert result["health"]["relay"] == {
            "busy": 3, "rejected": 1, "busy_5m": 0, "rejected_5m": 1, "active": 2, "max_tunnels": 6,
        }
    assert transport.relay_probe is None


def test_probe_has_own_totals_and_invalidates_results_on_target_change(monkeypatch):
    transport = client()
    pool = transport.connections
    upstream = Connection([Response(b'{"system_id":30000142}'), Response(b'{"system_id":1}')])
    monkeypatch.setattr(pool, "_connection", lambda *_: upstream)
    now = [10.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    probe = RelayProbe(transport)
    assert probe.run_once() == 300
    result = probe.snapshot()
    assert result["status"] == "ok" and result["attempts"] == result["successes"] == 1
    assert result["elapsed_ms"] == 0 and result["checked_at"]
    args, kwargs = upstream.requests[0]
    assert args == ("GET", "/latest/universe/systems/30000142/")
    assert "Authorization" not in kwargs["headers"] and kwargs["body"] is None
    now[0] += 300
    probe.run_once()
    assert probe.snapshot()["status"] == "invalid_response"
    assert probe.snapshot()["successes"] == 1 and probe.snapshot()["attempts"] == 2
    assert pool.telemetry.snapshot().get("requests", 0) == 0 and not pool.telemetry.endpoint_snapshot()
    pool.set_relay(("10.1.2.4", 8787, "x" * 32))
    assert probe.snapshot() == {"status": "pending", "attempts": 0, "successes": 0}


@pytest.mark.parametrize("status,delay", [(420, 5), (429, 450)])
def test_limits_separate_blocks_from_attempts_and_unrelated_errors(monkeypatch, status, delay):
    pool = client().connections
    now = [12.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    upstream = Connection([Response(status=status, **{"Retry-After": str(delay)})])
    monkeypatch.setattr(pool, "_connection", lambda *_: upstream)
    request = Request("https://esi.evetech.net/latest/characters/1234/?token=private")
    with pytest.raises(HTTPError):
        pool(request, timeout=2)
    with pytest.raises(URLError):
        pool(Request("https://esi.evetech.net/latest/corporations/5555/"), timeout=2)
    with pytest.raises(URLError):
        pool(Request("https://invalid.test/"), timeout=2)
    remaining = max(delay, 300)
    assert pool.rate_limit_snapshot() == {
        "http_420": int(status == 420), "http_429": int(status == 429),
        "cooldown_blocks": 1, "blocked_operations": {"get_corporation": 1},
        "remaining_seconds": remaining, "operations": {"get_character": 1},
    }
    assert len(upstream.requests) == 1
    now[0] += remaining
    assert pool.rate_limit_snapshot()["remaining_seconds"] == 0


def test_probe_yields_to_business_and_honors_shared_backoff(monkeypatch):
    transport = client()
    pool = transport.connections
    upstream = Connection([Response(status=429)])
    monkeypatch.setattr(pool, "_connection", lambda *_: upstream)
    now = [12.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    probe = RelayProbe(transport)
    pool.next_request = 12.1
    assert probe.run_once() == 15 and not upstream.requests
    assert probe.snapshot()["status"] == "busy" and probe.snapshot()["attempts"] == 0
    now[0] += 15
    assert probe.run_once() == 300
    assert probe.snapshot()["status"] == "rate_limited"
    assert pool.rate_limit_snapshot()["operations"] == {"probe": 1}
    now[0] += 90
    assert probe.run_once() == 210
    assert probe.snapshot()["attempts"] == len(upstream.requests) == 1
    assert probe.snapshot()["consecutive_failures"] == 1
    assert len(probe.snapshot()["history"]) == 1
    assert probe.snapshot()["last_success_at"] is None
    assert pool.rate_limit_snapshot()["cooldown_blocks"] == 0


def test_busy_pool_skips_without_queueing_or_failing():
    transport = client()
    pool = transport.connections
    while not pool.pool.empty():
        pool.pool.get_nowait()
    probe = RelayProbe(transport)
    assert probe.run_once() == 15
    assert probe.snapshot()["attempts"] == 0
    assert pool.rate_limit_snapshot()["cooldown_blocks"] == 0


def test_skipping_probe_does_not_discard_idle_connection(monkeypatch):
    transport = client()
    pool = transport.connections
    conn = Connection([Response(), Response()])
    monkeypatch.setattr(pool, "_connection", lambda *_: conn)
    now = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    transport.get_character(1)
    assert RelayProbe(transport).run_once() == 15
    assert not conn.closed and pool.pool.qsize() == 6
    now[0] += 1
    transport.get_character(2)
    assert len(conn.requests) == 2 and not conn.closed


@pytest.mark.parametrize("status", ["upstream_http", "transport", "invalid_response"])
def test_probe_classifies_failures_without_messages(monkeypatch, status):
    transport = client()
    upstream = Connection([Response(b"secret", status=503 if status == "upstream_http" else 200)])
    if status == "transport":
        def fail():
            raise TimeoutError("secret")
        monkeypatch.setattr(upstream, "getresponse", fail)
    monkeypatch.setattr(transport.connections, "_connection", lambda *_: upstream)
    probe = RelayProbe(transport)
    probe.run_once()
    assert probe.snapshot()["status"] == status
    assert "secret" not in str(probe.snapshot())


def test_direct_and_legacy_clients_do_not_start_background_probe():
    for transport in (None, object(), TransportEsiClient(EsiConnections())):
        with monitor_relay(transport):
            assert not hasattr(transport, "relay_probe")


def test_probe_history_is_bounded_and_busy_preserves_streak_and_last_success(monkeypatch):
    transport = client()
    probe = RelayProbe(transport)
    outcomes = iter(["ok", "transport", "busy", "invalid_response"] + ["transport"] * 12 + ["ok"])
    monkeypatch.setattr(probe, "_check", lambda: next(outcomes))
    probe.run_once()
    success = probe.snapshot()
    assert success["consecutive_failures"] == 0
    assert success["last_success_at"] == success["checked_at"]
    probe.run_once()
    failed = probe.snapshot()
    assert probe.run_once() == 15
    skipped = probe.snapshot()
    assert skipped["history"] == failed["history"]
    assert skipped["consecutive_failures"] == 1
    assert [entry["status"] for entry in skipped["history"]] == ["ok", "transport"]
    assert all(set(entry) == {"status", "checked_at", "elapsed_ms"} for entry in skipped["history"])
    skipped["history"][-1]["status"] = "ok"
    assert probe.snapshot()["history"][-1]["status"] == "transport"
    for _ in range(13):
        probe.run_once()
    streak = probe.snapshot()
    assert len(streak["history"]) == 12
    assert streak["consecutive_failures"] == 14
    assert streak["last_success_at"] == success["checked_at"]
    probe.run_once()
    recovered = probe.snapshot()
    assert recovered["consecutive_failures"] == 0
    assert recovered["last_success_at"] == recovered["checked_at"]
    assert recovered["history"][-1]["status"] == "ok"
    transport.connections.set_relay(("10.1.2.4", 8787, "x" * 32))
    assert probe.snapshot() == {"status": "pending", "attempts": 0, "successes": 0}
    monkeypatch.setattr(probe, "_check", lambda: "transport")
    probe.run_once()
    fresh = probe.snapshot()
    assert len(fresh["history"]) == fresh["consecutive_failures"] == 1
    assert fresh["last_success_at"] is None
