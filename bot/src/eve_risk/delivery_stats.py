"""Per-application QQ message attempts shared by the bot and analysis workers."""

from __future__ import annotations

import asyncio
import hashlib
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from redis.asyncio import Redis


_TIMEOUT_SECONDS = 0.25
_READ_SLOTS = threading.BoundedSemaphore(2)


def _key(app_id: str) -> str:
    return "qq:delivery-stats:" + hashlib.sha256(app_id.encode()).hexdigest()


_SCOPE: ContextVar[str] = ContextVar("delivery_scope", default="")
_STATE = ("started_at", "last_attempt_at", "last_failure_at", "consecutive_failures", "last_error")
_HOURLY = ("success", "failed", "elapsed_ms", "retries")


@contextmanager
def delivery_scope(event: str):
    """Carry the caller's logical notification identity through format fallbacks."""
    token = _SCOPE.set(event)
    try:
        yield
    finally:
        _SCOPE.reset(token)


async def record_delivery(
    redis: Redis, app_id: str, *, success: bool, elapsed_ms: int = 0,
    group: str = "", reply_id: str = "", error: str = "",
) -> None:
    try:
        async with asyncio.timeout(_TIMEOUT_SECONDS):
            key = _key(app_id)
            now = int(time.time())
            hour_key = f"{key}:hour:{now // 3600}"
            outcome = "success" if success else "failed"
            # Keep the original counters usable even under a legacy Redis ACL.
            await redis.hincrby(key, outcome, 1)
            event = _SCOPE.get() or reply_id
            marker = None
            if event:
                digest = hashlib.sha256(f"{group}\0{event}".encode()).hexdigest()
                marker = f"{key}:retry:{digest}"
            retry = marker is not None and await redis.exists(marker)
            async with redis.pipeline(transaction=True) as pipe:
                pipe.hsetnx(key, "started_at", now)
                pipe.hset(key, "last_attempt_at", now)
                if success:
                    pipe.hset(key, "consecutive_failures", 0)
                    if retry:
                        pipe.delete(marker)
                else:
                    pipe.hincrby(key, "consecutive_failures", 1)
                    pipe.hset(key, mapping={"last_failure_at": now, "last_error": error or "send_failed"})
                    if marker:
                        pipe.set(marker, "1", ex=3600)
                pipe.hincrby(hour_key, outcome, 1)
                pipe.hincrby(hour_key, "elapsed_ms", elapsed_ms)
                if retry:
                    pipe.hincrby(hour_key, "retries", 1)
                pipe.expire(hour_key, 25 * 3600)
                await pipe.execute()
    except Exception:
        # A metrics failure must never cause a duplicate send or mask the QQ error.
        return


def _timings(reader, key: str) -> tuple[dict, dict]:
    current = int(time.time()) // 3600
    hours = range(current - 23, current + 1)
    with reader.pipeline(transaction=False) as pipe:
        pipe.hmget(key, _STATE)
        for hour in hours:
            pipe.hmget(f"{key}:hour:{hour}", _HOURLY)
        state, *rows = pipe.execute()
    metadata = {k: v.decode() if isinstance(v, bytes) else v
                for k, v in zip(_STATE, state, strict=True) if v is not None}
    buckets = {hour: {k: int(v or 0) for k, v in zip(_HOURLY, row, strict=True)}
               for hour, row in zip(hours, rows, strict=True)}
    return metadata, buckets


def read_delivery_stats(
    redis_url: str, app_id: str, *, include_metrics: bool = False,
) -> dict[str, Any] | None:
    # Socket timeouts alone do not bound hostname resolution. A slow resolver
    # must not hold the admin response or create a thread for every refresh.
    if not app_id or not _READ_SLOTS.acquire(blocking=False):
        return None
    done = threading.Event()
    result = None

    def read() -> None:
        nonlocal result
        try:
            from redis import ConnectionPool, Redis
            from redis.backoff import NoBackoff
            from redis.retry import Retry

            url = redis_url
            if not url:
                from .config import Settings

                url = Settings().redis_url
            pool = ConnectionPool.from_url(url)
            pool.connection_kwargs.update(
                socket_connect_timeout=_TIMEOUT_SECONDS, socket_timeout=_TIMEOUT_SECONDS,
                retry=Retry(NoBackoff(), 0), retry_on_timeout=False, retry_on_error=[],
            )
            with Redis.from_pool(pool) as reader:
                values = reader.hmget(_key(app_id), ["success", "failed"])
                timing = None
                if include_metrics:
                    try:
                        timing = _timings(reader, _key(app_id))
                    except Exception:
                        pass
            counts = {field: int(value) if value is not None else 0
                      for field, value in zip(("success", "failed"), values, strict=True)}
            if all(count >= 0 for count in counts.values()):
                result = {**counts, "timing": timing} if include_metrics else counts
        except Exception:
            pass
        finally:
            _READ_SLOTS.release()
            done.set()

    try:
        threading.Thread(target=read, name="qq-delivery-stats", daemon=True).start()
    except RuntimeError:
        _READ_SLOTS.release()
        return None
    return result if done.wait(_TIMEOUT_SECONDS) else None
