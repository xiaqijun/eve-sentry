import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import fakeredis.aioredis
import httpx
import pytest

from eve_risk.alerts import ALERT_GROUPS_KEY
from eve_risk.server_status import EveServerStartupMonitor, EveServerStatus, _delivered_key


def _response(start_time: str = "2026-08-27T11:00:00Z") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "players": 12345,
            "server_version": "3050123",
            "start_time": start_time,
            "vip": False,
        },
        request=httpx.Request("GET", "https://esi.evetech.net/status"),
    )


@pytest.mark.asyncio
async def test_online_startup_only_establishes_baseline() -> None:
    redis = fakeredis.aioredis.FakeRedis()
    http = AsyncMock()
    http.get.return_value = _response()
    qq = AsyncMock()
    monitor = EveServerStartupMonitor(http, redis, qq, "https://esi.evetech.net/status")
    try:
        assert await monitor.check_once() is True
        qq.send_proactive_text.assert_not_awaited()
    finally:
        await redis.aclose()


@pytest.mark.asyncio
async def test_online_poll_interval_is_slower_than_failure_poll_interval() -> None:
    redis = fakeredis.aioredis.FakeRedis()
    monitor = EveServerStartupMonitor(
        AsyncMock(),
        redis,
        AsyncMock(),
        "https://esi.evetech.net/status",
        poll_interval_seconds=5,
        online_poll_interval_seconds=30,
    )
    try:
        assert monitor.poll_interval_seconds == 5
        assert monitor.online_poll_interval_seconds == 30
    finally:
        await redis.aclose()


@pytest.mark.asyncio
async def test_online_poll_interval_cannot_be_faster_than_failure_poll_interval() -> None:
    redis = fakeredis.aioredis.FakeRedis()
    monitor = EveServerStartupMonitor(
        AsyncMock(),
        redis,
        AsyncMock(),
        "https://esi.evetech.net/status",
        poll_interval_seconds=10,
        online_poll_interval_seconds=2,
    )
    try:
        assert monitor.online_poll_interval_seconds == 10
    finally:
        await redis.aclose()


def test_default_online_poll_interval_prioritizes_startup_latency() -> None:
    monitor = EveServerStartupMonitor(
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        "https://esi.evetech.net/status",
    )
    assert monitor.poll_interval_seconds == 5
    assert monitor.online_poll_interval_seconds == 5


@pytest.mark.asyncio
async def test_confirmed_downtime_then_startup_notifies_subscribed_groups_once() -> None:
    redis = fakeredis.aioredis.FakeRedis()
    await redis.sadd(ALERT_GROUPS_KEY, "group-1")
    http = AsyncMock()
    http.get.side_effect = [
        httpx.ConnectError("offline"),
        httpx.ConnectError("offline"),
        _response(),
        _response(),
    ]
    qq = AsyncMock()
    monitor = EveServerStartupMonitor(
        http,
        redis,
        qq,
        "https://esi.evetech.net/status",
        offline_threshold=2,
    )
    try:
        assert await monitor.check_once() is False
        assert await monitor.check_once() is False
        assert await monitor.check_once() is True
        assert await monitor.check_once() is True
        qq.send_proactive_text.assert_awaited_once()
        group, message = qq.send_proactive_text.await_args.args
        assert group == "group-1"
        assert "EVE 服务器已开服" in message
        assert "在线人数｜12345" in message
        assert "服务器版本｜3050123" in message
    finally:
        await redis.aclose()


@pytest.mark.asyncio
async def test_startup_delivery_fans_out_groups_concurrently() -> None:
    redis = fakeredis.aioredis.FakeRedis()
    await redis.sadd(ALERT_GROUPS_KEY, "group-1", "group-2")
    qq = AsyncMock()
    active = 0
    peak = 0
    both_sending = asyncio.Event()

    async def send(group: str, message: str) -> None:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        if active == 2:
            both_sending.set()
        try:
            await asyncio.wait_for(both_sending.wait(), timeout=2)
        finally:
            active -= 1

    qq.send_proactive_text.side_effect = send
    monitor = EveServerStartupMonitor(
        AsyncMock(),
        redis,
        qq,
        "https://esi.evetech.net/status",
    )
    try:
        await monitor._deliver_startup(
            EveServerStatus(
                players=1,
                server_version="test",
                start_time=datetime(2026, 8, 27, 11, tzinfo=UTC),
                vip=False,
            )
        )
        assert peak == 2
        assert qq.send_proactive_text.await_count == 2
    finally:
        await redis.aclose()


@pytest.mark.asyncio
async def test_short_status_failure_does_not_create_startup_alert() -> None:
    redis = fakeredis.aioredis.FakeRedis()
    await redis.sadd(ALERT_GROUPS_KEY, "group-1")
    http = AsyncMock()
    http.get.side_effect = [httpx.ReadTimeout("slow"), _response()]
    qq = AsyncMock()
    monitor = EveServerStartupMonitor(
        http,
        redis,
        qq,
        "https://esi.evetech.net/status",
        offline_threshold=2,
    )
    try:
        assert await monitor.check_once() is False
        assert await monitor.check_once() is True
        qq.send_proactive_text.assert_not_awaited()
    finally:
        await redis.aclose()


@pytest.mark.asyncio
async def test_startup_message_uses_china_time_without_changing_utc_dedupe() -> None:
    redis = fakeredis.aioredis.FakeRedis()
    await redis.sadd(ALERT_GROUPS_KEY, "group-1")
    qq = AsyncMock()
    monitor = EveServerStartupMonitor(
        AsyncMock(), redis, qq, "https://esi.evetech.net/status"
    )
    start_time = datetime(2026, 8, 27, 11, tzinfo=UTC)
    status = EveServerStatus(
        players=12345,
        server_version="3050123",
        start_time=start_time,
        vip=False,
    )
    try:
        await monitor._deliver_startup(status)
        await monitor._deliver_startup(status)

        qq.send_proactive_text.assert_awaited_once()
        _, message = qq.send_proactive_text.await_args.args
        assert "<@" not in message
        assert "qqbot-at-user" not in message
        assert "启动时间｜2026-08-27 19:00:00" in message
        event_id = start_time.astimezone(UTC).isoformat()
        assert await redis.exists(_delivered_key(event_id, "group-1")) == 1
    finally:
        await redis.aclose()
