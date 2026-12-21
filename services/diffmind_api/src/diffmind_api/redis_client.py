from redis.asyncio import Redis

from diffmind_api.settings import settings

redis = Redis.from_url(settings.redis_url, decode_responses=True)


async def close_redis() -> None:
    await redis.aclose()
