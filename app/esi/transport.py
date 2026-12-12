"""Bounded, certificate-verified ESI connections on the state-owning server."""

from __future__ import annotations

import http.client
import io
import ipaddress
import math
import queue
import ssl
import threading
import time
from collections import Counter
from email.utils import parsedate_to_datetime
from functools import lru_cache
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from app.esi.client import EsiClient
from app.esi.transport_metrics import (
    TransportMetrics,
    observe_transport,
    operation_name,
)

HOST = "esi.evetech.net"
MAX_RESPONSE = 8 * 1024 * 1024


class CooldownUnavailable(URLError):
    """The current ESI cooldown exceeds the caller's request budget."""


class BufferedResponse(io.BytesIO):
    def __init__(self, body, headers, status):
        super().__init__(body)
        self.headers, self.status = headers, status


class EsiConnections:
    """One process-wide budget for public/private ESI; no retries or exit switching."""

    def __init__(self, *, relay_host=None, relay_port=8787, relay_token="", size=6, rate=2):
        if type(size) is not int or not 1 <= size <= 8 or not math.isfinite(rate) or rate <= 0:
            raise ValueError("invalid ESI connection budget")
        if not 1 <= int(relay_port) <= 65535:
            raise ValueError("invalid relay port")
        if relay_host:
            address = ipaddress.ip_address(relay_host)
            if not address.is_private or address.is_unspecified or len(relay_token) < 32:
                raise ValueError("relay requires a private address and gateway credential")
        if any(char in relay_token for char in "\r\n"):
            raise ValueError("invalid relay credential")
        self.relay_target = (relay_host, int(relay_port), relay_token)
        self.context = ssl.create_default_context()
        self.pool = queue.LifoQueue(size)
        for _ in range(size):
            self.pool.put(None)
        self.lock = threading.Lock()
        self.next_request, self.blocked_until = 0.0, 0.0
        self.limit_counts = Counter()
        self.limited_operations = Counter()
        self.blocked_operations = Counter()
        self.interval = 1 / rate
        self.local = threading.local()
        self.telemetry = TransportMetrics()

    @property
    def relay_host(self):
        return self.relay_target[0]

    @property
    def relay_port(self):
        return self.relay_target[1]

    def set_relay(self, target):
        self.relay_target = target

    def test_relay(self):
        connection = self._connection(5)
        try:
            connection.connect()
        finally:
            connection.close()

    def _connection(self, timeout):
        host, port, token = self.relay_target
        connection = http.client.HTTPSConnection(host or HOST, port if host else 443,
                                                timeout=timeout, context=self.context)
        if host:
            connection.set_tunnel(HOST, 443, headers={"Authorization": f"Bearer {token}"})
        return connection

    def rate_limit_snapshot(self):
        with self.lock:
            return {
                "http_420": self.limit_counts[420],
                "http_429": self.limit_counts[429],
                "cooldown_blocks": sum(self.blocked_operations.values()),
                "blocked_operations": dict(self.blocked_operations),
                "remaining_seconds": max(0, math.ceil(self.blocked_until - time.monotonic())),
                "operations": dict(self.limited_operations),
            }

    def _permit(self, deadline, *, probe=False):
        while True:
            with self.lock:
                now = time.monotonic()
                if probe and now < max(self.next_request, self.blocked_until):
                    raise URLError("ESI probe budget unavailable")
                if now < deadline <= self.blocked_until:
                    raise CooldownUnavailable("ESI request budget unavailable")
                if now >= deadline:
                    raise URLError("ESI request budget unavailable")
                wait = max(self.next_request, self.blocked_until) - now
                if wait <= 0:
                    self.next_request = now + self.interval
                    return
            if now + wait >= deadline:
                raise URLError("ESI request budget unavailable")
            time.sleep(min(wait, 0.1))

    def _throttle(self, headers, *, status=None, operation=None):
        raw = headers.get("Retry-After", "300")
        try:
            try:
                delay = float(raw)
            except ValueError:
                delay = parsedate_to_datetime(raw).timestamp() - time.time()
            if not 0 <= delay < float("inf"):
                delay = 300
        except (TypeError, ValueError, OverflowError):
            delay = 300
        with self.lock:
            self.blocked_until = max(self.blocked_until, time.monotonic() + max(300, delay))
            if status in (420, 429):
                self.limit_counts[status] += 1
                self.limited_operations[operation or "other"] += 1

    @observe_transport
    def __call__(self, request, *, timeout, probe=False):
        parsed = urlsplit(request.full_url)
        if (parsed.scheme != "https" or parsed.hostname != HOST or parsed.port not in (None, 443)
                or parsed.username or parsed.password or parsed.fragment):
            raise URLError("ESI destination not allowed")
        self.local.metadata = {}
        deadline = time.monotonic() + timeout
        try:
            if probe:
                entry = self.pool.get_nowait()
            else:
                entry = self.pool.get(timeout=max(0.001, deadline - time.monotonic()))
        except queue.Empty as exc:
            raise URLError("ESI connection budget unavailable") from exc
        try:
            # Check the shared cooldown after waiting for a connection. A permit
            # issued before queueing could otherwise escape a newer 429 pause.
            if probe:
                self._permit(deadline, probe=True)
            else:
                self._permit(deadline)
        except URLError as exc:
            # No network I/O yet. A skipped probe must not evict an idle tunnel.
            self.pool.put(entry)
            if isinstance(exc, CooldownUnavailable):
                operation = operation_name(request.get_method(), parsed.path)
                with self.lock:
                    self.blocked_operations[operation or "other"] += 1
            raise
        connection, reusable = entry[0] if entry else None, False
        relay_target = self.relay_target
        try:
            if entry:
                connection, used_at, used_target = entry
                if used_target is not relay_target or time.monotonic() - used_at >= 20:
                    connection.close()
                    connection = None
            remaining = max(0.001, deadline - time.monotonic())
            connection = connection or self._connection(remaining)
            connection.timeout = remaining
            if connection.sock:
                connection.sock.settimeout(remaining)
            started = time.time()
            headers = dict(request.header_items())
            # Gateway credentials only occur in CONNECT, never in the ESI request.
            self.local.attempted = True
            if relay_target[0]:
                self.local.relay_started_at = time.monotonic()
            connection.request(request.get_method(), parsed.path + ("?" + parsed.query if parsed.query else ""),
                               body=request.data, headers=headers)
            response = connection.getresponse()
            if response.status in {420, 429}:
                operation = "probe" if probe else operation_name(request.get_method(), parsed.path)
                self._throttle(response.headers, status=response.status, operation=operation)
            chunks, size = [], 0
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("ESI response deadline exceeded")
                if connection.sock:
                    connection.sock.settimeout(remaining)
                chunk = response.read1(min(65536, MAX_RESPONSE + 1 - size))
                if not chunk:
                    if getattr(response, "length", None) not in (None, 0):
                        raise OSError("incomplete ESI response")
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > MAX_RESPONSE:
                    raise OSError("ESI response too large")
            body = b"".join(chunks)
            reusable = not response.will_close
            received = time.time()
            self.local.metadata = {"headers": response.headers, "started": started, "received": received,
                                   "path": parsed.path, "method": request.get_method()}
            if response.status >= 300:
                # Preserve status and headers for conditional requests and Retry-After.
                raise HTTPError(request.full_url, response.status, "ESI HTTP error", response.headers, io.BytesIO(body))
            return BufferedResponse(body, response.headers, response.status)
        except URLError:
            raise
        except (OSError, http.client.HTTPException) as exc:
            raise URLError("ESI transport failed") from exc
        finally:
            if connection and not reusable:
                connection.close()
                connection = None
            self.pool.put((connection, time.monotonic(), relay_target) if connection else None)


class TransportEsiClient(EsiClient):
    def __init__(self, connections, **kwargs):
        super().__init__(**kwargs)
        self.connections = connections

    def _open(self, request, *, timeout):
        return self.connections(request, timeout=timeout)

    def response_freshness(self):
        from app.esi.http_freshness import public_freshness

        metadata = getattr(self.connections.local, "metadata", {})
        return {"_direct": public_freshness(metadata)} if metadata else {}


@lru_cache(maxsize=4)
def configured_connections(mode, relay_url, relay_token):
    if mode == "direct":
        return EsiConnections()
    parsed = urlsplit(relay_url)
    if (mode != "relay" or parsed.scheme != "http" or not parsed.hostname or parsed.path not in ("", "/")
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("invalid fixed-target ESI relay configuration")
    return EsiConnections(relay_host=parsed.hostname, relay_port=parsed.port or 8787, relay_token=relay_token)


def configured_client(args):
    """Legacy is the rollback default; explicit relay never falls back on errors."""
    import os

    mode = os.environ.get("EVE_SENTRY_ESI_TRANSPORT", "legacy").strip()
    if mode == "legacy":
        return None
    if mode not in {"direct", "relay"}:
        raise ValueError("ESI transport must be legacy, direct or relay")
    connections = configured_connections(mode, getattr(args, "esi_gateway_url", ""),
                                         getattr(args, "esi_gateway_token", ""))
    return TransportEsiClient(connections)
