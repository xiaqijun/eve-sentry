"""Relay health is bounded, distinct from ESI traffic, and admin-only."""

import json
from types import SimpleNamespace

import pytest

from app.esi.gateway_observation import transport_gateway
from app.esi.transport import EsiConnections, TransportEsiClient
from app.server.http_server import IntelRequestHandler
from tests.test_esi_transport import Connection, Response


def client():
    return TransportEsiClient(
        EsiConnections(relay_host="10.1.2.3", relay_token="secret" * 8)
    )


def health(**extra):
    return {
        "ok": True,
        "service": "eve-sentry-esi-gateway",
        "transport_mode": "relay",
        "relay": {"connected": 632, "active": 2},
        **extra,
    }


def test_relay_probe_uses_fixed_private_address_without_auth_proxy_or_esi_permit(
    monkeypatch,
):
    connection = Connection(
        [Response(json.dumps(health(token="must-not-leak")).encode())]
    )
    created = []
    monkeypatch.setattr(
        "app.esi.gateway_observation.http.client.HTTPConnection",
        lambda *args, **kwargs: created.append((args, kwargs)) or connection,
    )
    transport = client()
    result = transport_gateway(transport)
    assert created == [(("10.1.2.3", 8787), {"timeout": 2})]
    assert connection.requests == [(("GET", "/health"), {})]
    assert connection.closed
    assert transport.connections.pool.qsize() == 6
    assert result["configured"] and result["reachable"]
    assert result["health"]["relay"] == {"connected": 632, "active": 2}
    assert "must-not-leak" not in str(result) and "secret" not in str(result)


@pytest.mark.parametrize(
    "payload",
    [
        b"invalid",
        b"x" * 65537,
        b"[]",
        json.dumps(health(ok=False)).encode(),
        json.dumps(health(transport_mode=[])).encode(),
        json.dumps(health(relay=[])).encode(),
    ],
    ids=[
        "malformed",
        "oversized",
        "array",
        "unhealthy",
        "invalid-mode",
        "invalid-counters",
    ],
)
def test_invalid_or_oversized_health_does_not_claim_reachable(monkeypatch, payload):
    connection = Connection([Response(payload)])
    monkeypatch.setattr(
        "app.esi.gateway_observation.http.client.HTTPConnection",
        lambda *_a, **_k: connection,
    )
    result = transport_gateway(client())
    assert result["configured"] and not result["reachable"]
    assert result["transport_mode"] == "relay"
    assert "health" not in result and connection.closed


def test_timeout_is_sanitized_and_connection_closed(monkeypatch):
    connection = Connection([])

    def fail():
        raise TimeoutError("http://private/?token=secret")

    monkeypatch.setattr(connection, "getresponse", fail)
    monkeypatch.setattr(
        "app.esi.gateway_observation.http.client.HTTPConnection",
        lambda *_a, **_k: connection,
    )
    result = transport_gateway(client())
    assert not result["reachable"] and connection.closed
    assert "TimeoutError" in result["error"] and "secret" not in result["error"]


def test_direct_does_not_probe_and_legacy_is_unchanged(monkeypatch):
    monkeypatch.setattr(
        "app.esi.gateway_observation.http.client.HTTPConnection",
        lambda *_a, **_k: pytest.fail("must not probe"),
    )
    assert transport_gateway(TransportEsiClient(EsiConnections())) == {
        "configured": False,
        "reachable": False,
        "transport_mode": "direct",
    }
    assert transport_gateway(object()) is None


def test_admin_snapshot_recognizes_relay_without_legacy_gateway_health(monkeypatch):
    connection = Connection([Response(json.dumps(health()).encode())])
    monkeypatch.setattr(
        "app.esi.gateway_observation.http.client.HTTPConnection",
        lambda *_a, **_k: connection,
    )
    handler = SimpleNamespace(
        _esi_config=dict,
        _esi_public_resolver=lambda: SimpleNamespace(client=client()),
        _store=lambda: object(),
        _public_esi_health=dict,
    )
    result = IntelRequestHandler._esi_gateway_observability(handler)
    assert result["gateway"]["transport_mode"] == "relay"
    assert result["gateway"]["configured"] and result["gateway"]["reachable"]


@pytest.mark.parametrize("mode", ["direct", "relay", "legacy"])
def test_admin_transport_metrics_use_only_local_numeric_telemetry(mode, monkeypatch):
    probes = []
    response = Connection([Response(json.dumps(health()).encode())])

    def connect(*args, **kwargs):
        probes.append(args)
        return response

    monkeypatch.setattr("app.esi.gateway_observation.http.client.HTTPConnection", connect)
    transport = client() if mode == "relay" else TransportEsiClient(EsiConnections())
    telemetry = transport.connections.telemetry
    telemetry.record(mode=mode, route="public", attempted=True, status=200, elapsed=0)
    telemetry.record(mode=mode, route="public", attempted=False, status=0, elapsed=12.5)
    telemetry.counts["secret_fixture_field"] = 100
    # A legacy client can have a similarly named attribute without opting in.
    resolver_client = transport if mode != "legacy" else SimpleNamespace(
        connections=transport.connections, gateway_health=lambda: {"ok": True}
    )
    handler = SimpleNamespace(_esi_config=dict, _store=lambda: object(), _public_esi_health=dict,
                              _esi_public_resolver=lambda: SimpleNamespace(client=resolver_client))
    result = IntelRequestHandler._esi_gateway_observability(handler)
    if mode == "legacy":
        assert "transport_metrics" not in result
    else:
        assert result["transport_metrics"] == {
            "requests": 2, "attempts": 1, "success": 1, "final_errors": 1,
            "sample_count": 2, "p95_ms": 12.5,
        }
    assert "secret" not in json.dumps(result)
    assert len(probes) == (1 if mode == "relay" else 0)
    assert response.requests == ([(("GET", "/health"), {})] if mode == "relay" else [])


@pytest.mark.parametrize("endpoint_metrics", [{}, {"endpoints": {"get_system": {"requests": 1}}},
                                              {"durations_ms": {"get_system": {"count": 1}}}])
def test_admin_transport_metrics_distinguish_no_samples_from_an_endpoint_breakdown(endpoint_metrics):
    transport = TransportEsiClient(EsiConnections())
    transport.metrics = SimpleNamespace(snapshot=lambda: endpoint_metrics)
    handler = SimpleNamespace(_esi_config=dict, _store=lambda: object(), _public_esi_health=dict,
                              _esi_public_resolver=lambda: SimpleNamespace(client=transport))
    result = IntelRequestHandler._esi_gateway_observability(handler)
    assert result["client_metrics"] == endpoint_metrics
    if endpoint_metrics:
        assert "transport_metrics" not in result
    else:
        assert result["transport_metrics"] == {
            "requests": 0, "attempts": 0, "success": 0, "final_errors": 0,
            "sample_count": 0, "p95_ms": None,
        }
        transport.connections.telemetry.record(mode="direct", route="public", attempted=True, status=200, elapsed=0)
        assert IntelRequestHandler._esi_gateway_observability(handler)["transport_metrics"]["p95_ms"] == 0


def test_public_esi_health_does_not_export_transport_metrics():
    handler = SimpleNamespace(_esi_status_payload=lambda: {
        "public": True, "transport_metrics": {"requests": 5}, "config": {"transport": {"requests": 5}}
    })
    assert IntelRequestHandler._public_esi_health(handler) == {"public": True, "config": {}}


def test_admin_relay_endpoint_rows_match_outbound_calls(monkeypatch):
    pool = EsiConnections(relay_host="10.1.2.3", relay_token="a" * 32, size=1, rate=100000)
    transport = TransportEsiClient(pool)
    upstream = Connection([Response(), Response(), Response()])
    monkeypatch.setattr(pool, "_connection", lambda timeout: upstream)
    monkeypatch.setattr(
        "app.esi.gateway_observation.http.client.HTTPConnection",
        lambda *args, **kwargs: Connection([Response(json.dumps(health()).encode())]),
    )
    handler = SimpleNamespace(_esi_config=dict, _store=lambda: object(), _public_esi_health=dict,
                              _esi_public_resolver=lambda: SimpleNamespace(client=transport))
    assert IntelRequestHandler._esi_gateway_observability(handler)["client_metrics"]["endpoints"] == {}

    transport.get_character(70001)
    transport.get_character(70002)
    transport.get_corporation(70003)

    snapshot = IntelRequestHandler._esi_gateway_observability(handler)
    rows = snapshot["client_metrics"]["endpoints"]
    assert {name: row["requests"] for name, row in rows.items()} == {"get_character": 2, "get_corporation": 1}
    assert all(row["p95_ms"] >= 0 for row in rows.values())
    assert snapshot["transport_metrics"]["attempts"] == len(upstream.requests) == 3
    assert "endpoints" not in pool.telemetry.snapshot()
