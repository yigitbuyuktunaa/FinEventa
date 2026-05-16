"""Redis client lifecycle and dependency provider."""

from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import ConnectionPool, Redis

from app.config import Settings


async def create_redis_client(settings: Settings) -> Redis:
    """Create a Redis client backed by a connection pool. Call on app startup."""
    pool = ConnectionPool.from_url(
        settings.REDIS_URL,
        max_connections=settings.REDIS_MAX_CONNECTIONS,
        decode_responses=True,
    )
    client: Redis = Redis(connection_pool=pool)
    return client


async def close_redis_pool(redis: Redis) -> None:
    """Close the Redis pool. Call on app shutdown."""
    await redis.aclose()


def get_redis(request: Request) -> Redis:
    """FastAPI dependency that returns the app-scoped Redis client."""
    redis = getattr(request.app.state, "redis", None)
    if redis is None:
        raise RuntimeError("Redis pool not initialized — lifespan failed?")
    return redis  # type: ignore[no-any-return]


RedisDep = Annotated[Redis, Depends(get_redis)]
