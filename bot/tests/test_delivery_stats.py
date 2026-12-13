"""Count actual QQ message POSTs independently of senders and transport prerequisites."""

import asyncio
import json
import threading
from unittest.mock import AsyncMock

import fakeredis
import fakeredis.aioredis
import httpx
import pytest
from redis import Redis

from eve_risk.clients.qq import QQAPIError, QQOpenAPIClient
from eve_risk.delivery_stats import read_delivery_stats


@pytest.fixture
def store(monkeypatch):
    server = fakeredis.FakeServer()
    monkeypatch.setattr(Redis, "from_pool", lambda pool: fakeredis.FakeRedis(server=server))
    return fakeredis.aioredis.FakeRedis(server=server)


async def test_counts_each_destination_and_real_retry_across_clients(store):
    base_url = "https://qq.test"
    redis_url = "redis://localhost/0"
    for app in ("app-a", "app-b"):
        await store.set(f"qq:access-token:{app}", "test-token")
    calls = []

    def response(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/files"):
            return httpx.Response(200, json={"file_info": "file"})
        if json.loads(request.content)["msg_type"] == 2:
            return httpx.Response(200, json={"err_code": 40001})
        return httpx.Response(200, json={"id": "accepted"})

    assert read_delivery_stats(redis_url, "app-a") == {"success": 0, "failed": 0}
    async with store, httpx.AsyncClient(transport=httpx.MockTransport(response)) as http:
        def sender(app):
            return QQOpenAPIClient(http, store, app, "secret", base_url + "/token", base_url)

        bot, worker = sender("app-a"), sender("app-a")
        with pytest.raises(QQAPIError) as rejected:
            await bot.send_markdown("group-a", "msg", "markdown", 1)
        assert rejected.value.code == 40001
        await asyncio.gather(
            bot.send_text("group-a", "msg", "fallback", 2),
            worker.send_image("group-b", "msg", b"image", 1),
            sender("app-b").send_text("group-c", "msg", "other", 1),
        )
    assert sum(path.endswith("/messages") for path in calls) == 4
    assert read_delivery_stats(redis_url, "app-a") == {"success": 2, "failed": 1}
    assert read_delivery_stats(redis_url, "app-b") == {"success": 1, "failed": 0}


async def test_skips_local_budget_token_and_media_prerequisite_failures(store, monkeypatch):
    calls = []

    def rejected(request):
        calls.append(request.url.path)
        return httpx.Response(403, json={"code": 1})

    async with store, httpx.AsyncClient(transport=httpx.MockTransport(rejected)) as http:
        qq = QQOpenAPIClient(http, store, "app", "secret", "https://qq.test/token", "https://qq.test")
        monkeypatch.setattr(qq.proactive_budget, "reserve", AsyncMock(return_value=1))
        with pytest.raises(QQAPIError, match="budget exhausted"):
            await qq.send_proactive_text("group", "test")
        with pytest.raises(httpx.HTTPStatusError):
            await qq.send_text("group", "msg", "test", 1)
        await store.set("qq:access-token:app", "test-token")
        with pytest.raises(QQAPIError, match="media upload failed"):
            await qq.send_image("group", "msg", b"image", 1)
    assert calls == ["/token", "/v2/groups/group/files"]
    assert read_delivery_stats("redis://localhost", "app") == {"success": 0, "failed": 0}


async def test_transport_and_invalid_acknowledgment_are_failures(store):
    await store.set("qq:access-token:app", "test-token")
    calls = []

    def response(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(200, text="invalid")
        raise httpx.ReadTimeout("response timed out", request=request)

    async with store, httpx.AsyncClient(transport=httpx.MockTransport(response)) as http:
        qq = QQOpenAPIClient(http, store, "app", "secret", "https://qq.test/token", "https://qq.test")
        with pytest.raises(QQAPIError, match="invalid response"):
            await qq.send_text("group", "msg", "test", 1)
        with pytest.raises(QQAPIError, match="message request failed"):
            await qq.send_text("group", "msg", "test", 2)
    assert read_delivery_stats("redis://localhost", "app") == {"success": 0, "failed": 2}


async def test_stalled_counter_preserves_send_and_qq_errors(store, monkeypatch):
    async def stalled(*args):
        await asyncio.Event().wait()

    monkeypatch.setattr("eve_risk.delivery_stats._TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(store, "hincrby", stalled)
    await store.set("qq:access-token:app", "test-token")
    replies = iter([httpx.Response(200, json={"id": "accepted"}), httpx.Response(403, json={"code": 3})])
    async with store, httpx.AsyncClient(transport=httpx.MockTransport(lambda request: next(replies))) as http:
        qq = QQOpenAPIClient(http, store, "app", "secret", "https://qq.test/token", "https://qq.test")
        assert await asyncio.wait_for(qq.send_text("group", "msg", "test", 1), 1) == {"id": "accepted"}
        with pytest.raises(QQAPIError) as rejected:
            await asyncio.wait_for(qq.send_text("group", "msg", "test", 2), 1)
        assert rejected.value.code == 3


def test_unavailable_counter_returns_unknown(monkeypatch):
    def unavailable(pool):
        assert pool.connection_kwargs["socket_timeout"] <= 0.25
        raise OSError("unavailable")

    monkeypatch.setattr(Redis, "from_pool", unavailable)
    assert read_delivery_stats("redis://localhost?socket_timeout=60", "app") is None


def test_stalled_reader_returns_unknown_before_redis_recovers(monkeypatch):
    recover = threading.Event()

    def slow_connection(pool):
        recover.wait(timeout=2)
        return fakeredis.FakeRedis()

    monkeypatch.setattr("eve_risk.delivery_stats._TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(Redis, "from_pool", slow_connection)
    try:
        assert read_delivery_stats("redis://localhost", "app") is None
    finally:
        recover.set()


async def test_hourly_metrics_track_retry_per_event_group_and_application(store):
    from eve_risk.delivery_stats import delivery_scope, record_delivery

    with delivery_scope("private-event"):
        await record_delivery(store, "app-a", group="private-group", success=False,
                              error="rate_limited", elapsed_ms=10)
        await record_delivery(store, "app-a", group="other-group", success=True, elapsed_ms=80)
        await record_delivery(store, "app-b", group="private-group", success=True, elapsed_ms=55)
        await record_delivery(store, "app-a", group="private-group", success=True, elapsed_ms=30)
        await record_delivery(store, "app-a", group="private-group", success=True, elapsed_ms=20)
    data = read_delivery_stats("redis://localhost", "app-a", include_metrics=True)
    state, buckets = data["timing"]
    assert (data["success"], data["failed"]) == (3, 1)
    assert state["last_error"] == "rate_limited" and int(state["consecutive_failures"]) == 0
    assert len(buckets) == 24
    assert sum(h["retries"] for h in buckets.values()) == 1
    assert sum(h["elapsed_ms"] for h in buckets.values()) == 140
    assert sum(h["failed"] for h in buckets.values()) == 1
    other = read_delivery_stats("redis://localhost", "app-b", include_metrics=True)
    assert sum(h["retries"] for h in other["timing"][1].values()) == 0
    assert all(b"private" not in key for key in await store.keys("qq:delivery-stats:*"))
    assert "private" not in str(data)
    for key in await store.keys("qq:delivery-stats:*:hour:*"):
        assert 0 < await store.ttl(key) <= 25 * 3600
    await store.aclose()
