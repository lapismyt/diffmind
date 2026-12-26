import hashlib
import logging

from fastapi import HTTPException, Request, status
from redis.exceptions import RedisError

from diffmind_api.redis_client import redis
from diffmind_api.settings import settings

logger = logging.getLogger(__name__)

_INCREMENT_SCRIPT = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], ARGV[1])
end
local ttl = redis.call("TTL", KEYS[1])
return {current, ttl}
"""


def client_ip(request: Request) -> str:
    if settings.trust_proxy_headers:
        real_ip = request.headers.get("x-real-ip")
        if real_ip:
            return real_ip.strip()
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    if request.client:
        return request.client.host
    return "unknown"


def _identifier_hash(identifier: str) -> str:
    return hashlib.sha256(identifier.encode()).hexdigest()[:32]


async def enforce_rate_limit(
    scope: str, identifier: str, limit: int, window_seconds: int
) -> None:
    if not settings.rate_limit_enabled or limit <= 0:
        return
    key = f"diffmind:ratelimit:{scope}:{_identifier_hash(identifier)}"
    try:
        current, ttl = await redis.eval(_INCREMENT_SCRIPT, 1, key, str(window_seconds))
    except RedisError:
        logger.exception("Redis is unavailable while checking rate limit %s", scope)
        if settings.rate_limit_fail_closed:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Rate limiting is temporarily unavailable",
            ) from None
        return

    current = int(current)
    ttl = int(ttl)
    if current > limit:
        retry_after = ttl if ttl > 0 else window_seconds
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )
