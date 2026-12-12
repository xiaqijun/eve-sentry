"""Admin-only bounded relay probes; no proxy inheritance or ESI credentials."""

import http.client
import json
import time

from app.esi.diagnostics import failure_summary
from app.esi.transport import TransportEsiClient


def transport_request_metrics(client, client_metrics):
    """Project only the process counters and latency available without endpoint rows."""
    if not isinstance(client, TransportEsiClient):
        return None
    if isinstance(client_metrics, dict) and (client_metrics.get("endpoints") or client_metrics.get("durations_ms")):
        return None
    telemetry = getattr(client.connections, "telemetry", None)
    if telemetry is None:
        return None
    raw = telemetry.snapshot()
    # TransportMetrics uses an empty Counter until the first logical request.
    counts = {key: raw.get(key, 0) for key in ("requests", "attempts", "success", "final_errors")}
    counts["sample_count"] = raw.get("sample_count")
    if any(type(value) is not int or value < 0 for value in counts.values()):
        return None
    p95 = raw.get("p95_ms")
    if p95 is not None and (type(p95) not in (int, float) or not 0 <= p95 < float("inf")):
        return None
    return {**counts, "p95_ms": p95}


def transport_gateway(client):
    """Return None for legacy clients; direct transport has no relay to probe."""
    if not isinstance(client, TransportEsiClient):
        return None
    pool = client.connections
    relay_host, relay_port, _ = pool.relay_target
    result = {
        "transport_mode": "relay" if relay_host else "direct",
        "configured": bool(relay_host),
        "reachable": False,
    }
    if not relay_host:
        return result
    result["rate_limits"] = pool.rate_limit_snapshot()
    probe = getattr(client, "relay_probe", None)
    if probe is not None:
        result["probe"] = probe.snapshot()
    host = f"[{relay_host}]" if ":" in relay_host else relay_host
    result["url"] = f"http://{host}:{relay_port}"
    connection = http.client.HTTPConnection(relay_host, relay_port, timeout=2)
    deadline = time.monotonic() + 2
    try:
        # Separate health connection, not an ESI request/permit or CONNECT tunnel.
        connection.request("GET", "/health")
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("relay health status")
        chunks, size = [], 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("relay health deadline")
            if connection.sock:
                connection.sock.settimeout(remaining)
            chunk = response.read1(min(8192, 65537 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > 65536:
                raise ValueError("relay health too large")
        payload = json.loads(b"".join(chunks))
        if (
            not isinstance(payload, dict)
            or payload.get("ok") is not True
            or payload.get("service") != "eve-sentry-esi-gateway"
            or payload.get("transport_mode") not in ("relay", "dual")
        ):
            raise ValueError("relay health unavailable")
        relay = payload.get("relay")
        if not isinstance(relay, dict):
            raise TypeError("relay counters unavailable")
        counts = {
            key: value
            for key, value in relay.items()
            if key
            in {
                "requests",
                "attempts",
                "active",
                "connected",
                "busy",
                "rejected",
                "connect_errors",
                "stream_errors",
                "busy_5m",
                "rejected_5m",
                "connect_errors_5m",
                "stream_errors_5m",
            }
            and type(value) is int
            and value >= 0
        }
        limit = relay.get("max_tunnels")
        if type(limit) is int and limit > 0:
            counts["max_tunnels"] = limit
        result.update(
            reachable=True,
            health={
                "ok": True,
                "service": payload["service"],
                "transport_mode": payload["transport_mode"],
                "relay": counts,
            },
        )
        uptime = payload.get("uptime_seconds")
        if type(uptime) in {int, float} and 0 <= uptime < float("inf"):
            result["health"]["uptime_seconds"] = uptime
    except (OSError, ValueError, TypeError, http.client.HTTPException) as exc:
        result["error"] = "Relay 健康检查失败；" + failure_summary(exc)
    finally:
        connection.close()
    return result
