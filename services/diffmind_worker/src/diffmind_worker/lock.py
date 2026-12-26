import logging
import secrets
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from redis.asyncio import Redis
from redis.exceptions import RedisError

from diffmind_worker.settings import settings

logger = logging.getLogger(__name__)

redis = Redis.from_url(settings.redis_url, decode_responses=True)

_RELEASE_LOCK = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
end
return 0
"""


@asynccontextmanager
async def redis_lock(key: str, ttl_seconds: int) -> AsyncGenerator[bool]:
    """Acquire a Redis lock, failing open if Redis is unavailable."""
    token = secrets.token_urlsafe(24)
    acquired = False
    try:
        acquired = bool(await redis.set(key, token, nx=True, ex=ttl_seconds))
    except RedisError:
        logger.exception("Redis is unavailable, continuing without lock %s", key)
        yield True
        return

    try:
        yield acquired
    finally:
        if acquired:
            try:
                await redis.eval(_RELEASE_LOCK, 1, key, token)
            except RedisError:
                logger.exception("Failed to release Redis lock %s", key)


async def close_redis() -> None:
    await redis.aclose()
