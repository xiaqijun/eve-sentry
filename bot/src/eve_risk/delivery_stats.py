"""Per-application QQ message attempts shared by the bot and analysis workers."""

from __future__ import annotations

import asyncio
import hashlib
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from redis.asyncio import Redis


_TIMEOUT_SECONDS = 0.25
_READ_SLOTS = threading.BoundedSemaphore(2)


def _key(app_id: str) -> str:
    return "qq:delivery-stats:" + hashlib.sha256(app_id.encode()).hexdigest()


async def record_delivery(redis: Redis, app_id: str, *, success: bool) -> None:
    try:
        async with asyncio.timeout(_TIMEOUT_SECONDS):
            await redis.hincrby(_key(app_id), "success" if success else "failed", 1)
    except Exception:
        # A metrics failure must never cause a duplicate send or mask the QQ error.
        return


def read_delivery_stats(redis_url: str, app_id: str) -> dict[str, int] | None:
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
            counts = {field: int(value) if value is not None else 0
                      for field, value in zip(("success", "failed"), values, strict=True)}
            if all(count >= 0 for count in counts.values()):
                result = counts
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
