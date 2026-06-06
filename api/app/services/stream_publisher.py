"""Redis pub/sub publisher for real-time filing events.

Publishes newly inserted filings to a Redis channel after they are committed
to the database. This is the write side of the streaming pipeline; the read
side (WebSocket endpoint) is implemented in Sprint 4E-2.

Intentionally stateless: callers own the Redis client lifecycle.
"""

from typing import Final

import redis.asyncio

from app.config import Settings
from app.core.redis import close_redis_pool, create_redis_client
from app.schemas.kap import FilingResponseSchema
from app.utils.logging import get_logger

logger = get_logger(__name__)

# Channel name for new filing events.  All worker processes publish here;
# the future WebSocket handler subscribes to this channel.
FILINGS_NEW_CHANNEL: Final = "fineventa:filings:new"


async def publish_new_filings(
    redis: redis.asyncio.Redis,
    filings: list[FilingResponseSchema],
) -> int:
    """Publish each filing as a JSON message to FILINGS_NEW_CHANNEL.

    A publish failure for one filing does not abort the others - ingestion
    must never be blocked by a Redis outage. Each failure is logged as a
    warning with source/external_id/error_type for observability.

    Args:
        redis:    Caller-managed Redis client (async).
        filings:  Newly inserted filings to publish.

    Returns:
        Number of filings successfully published.
    """
    published = 0

    for filing in filings:
        try:
            payload = filing.model_dump_json()
            await redis.publish(FILINGS_NEW_CHANNEL, payload)
            published += 1
        except Exception as exc:
            logger.warning(
                "filing_publish_failed",
                source=filing.source,
                external_id=filing.external_id,
                error_type=type(exc).__name__,
            )

    if published > 0:
        logger.info(
            "filings_published",
            channel=FILINGS_NEW_CHANNEL,
            count=published,
        )

    return published


async def publish_new_filings_via_new_client(
    filings: list[FilingResponseSchema],
    settings: Settings,
) -> int:
    """Publish filings using a short-lived Redis client, never raising.

    Convenience for Celery workers (separate process from the API, so no
    app-scoped Redis client is available). Creates a client, publishes, and
    always closes it. A Redis outage - including failure to even connect -
    must never fail the ingestion task, so all errors are swallowed and logged.

    Returns the number of filings published (0 on empty input or any failure).
    """
    if not filings:
        return 0

    redis_client: redis.asyncio.Redis | None = None
    try:
        redis_client = await create_redis_client(settings)
        return await publish_new_filings(redis_client, filings)
    except Exception as exc:
        logger.warning(
            "filing_publish_client_failed",
            error_type=type(exc).__name__,
            count=len(filings),
        )
        return 0
    finally:
        if redis_client is not None:
            await close_redis_pool(redis_client)
