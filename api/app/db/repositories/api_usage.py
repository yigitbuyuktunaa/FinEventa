"""Repository for ApiUsage model.

All methods are async and use SQLAlchemy 2.0 Core/ORM style.
No session.commit() here -- callers (service or router) own the transaction.
"""

from datetime import UTC, datetime, timedelta
from typing import TypedDict

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey, ApiUsage


class UsageAggregate(TypedDict):
    """Return type for aggregate_cost_by_user_today."""

    requests: int
    tokens: int


class UsageEndpointAggregate(TypedDict):
    """Return type for endpoint-level usage aggregates."""

    endpoint: str
    requests: int
    tokens: int


class ApiUsageRepository:
    """Data access layer for the api_usage table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(
        self,
        api_key_id: int,
        endpoint: str,
        status_code: int,
        latency_ms: int,
        tokens_consumed: int | None = None,
    ) -> None:
        """Insert a single usage record.

        Fire-and-forget: the return value is None because the caller (middleware)
        does not need the generated id.  The caller must commit the session.
        """
        row = ApiUsage(
            api_key_id=api_key_id,
            endpoint=endpoint,
            status_code=status_code,
            latency_ms=latency_ms,
            tokens_consumed=tokens_consumed,
        )
        self._session.add(row)
        await self._session.flush()

    async def count_by_key_in_window(
        self,
        api_key_id: int,
        window_seconds: int,
    ) -> int:
        """Return the number of requests made by an API key in the last N seconds.

        Used by the rate limiting middleware to enforce per-minute (or per-hour)
        sliding-window limits without a Redis round-trip when Redis is cold.

        window_seconds is always positive; a non-positive value raises ValueError
        so callers cannot accidentally query the entire table.
        """
        if window_seconds <= 0:
            raise ValueError(f"window_seconds must be positive, got {window_seconds}")

        cutoff = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=window_seconds)
        stmt = select(func.count()).where(
            ApiUsage.api_key_id == api_key_id,
            ApiUsage.called_at >= cutoff,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one()

    async def aggregate_cost_by_user_today(self, user_id: int) -> UsageAggregate:
        """Return today's total requests and tokens consumed across all of a user's keys.

        Joins api_usage -> api_keys to filter by user_id.  The window is
        midnight UTC today to now, matching the billing cycle.

        Returns {"requests": int, "tokens": int} where tokens is the sum of
        tokens_consumed (NULL rows count as 0).
        """
        today_start = datetime.now(UTC).replace(
            hour=0, minute=0, second=0, microsecond=0, tzinfo=None
        )
        stmt = (
            select(
                func.count(ApiUsage.id).label("requests"),
                func.coalesce(func.sum(ApiUsage.tokens_consumed), 0).label("tokens"),
            )
            .join(ApiKey, ApiUsage.api_key_id == ApiKey.id)
            .where(
                ApiKey.user_id == user_id,
                ApiUsage.called_at >= today_start,
            )
        )
        result = await self._session.execute(stmt)
        row = result.one()
        return UsageAggregate(requests=int(row.requests), tokens=int(row.tokens))

    async def aggregate_by_endpoint_today(self, user_id: int) -> list[UsageEndpointAggregate]:
        """Return today's request/token totals grouped by endpoint for a user."""
        today_start = datetime.now(UTC).replace(
            hour=0, minute=0, second=0, microsecond=0, tzinfo=None
        )
        stmt = (
            select(
                ApiUsage.endpoint.label("endpoint"),
                func.count(ApiUsage.id).label("requests"),
                func.coalesce(func.sum(ApiUsage.tokens_consumed), 0).label("tokens"),
            )
            .join(ApiKey, ApiUsage.api_key_id == ApiKey.id)
            .where(
                ApiKey.user_id == user_id,
                ApiUsage.called_at >= today_start,
            )
            .group_by(ApiUsage.endpoint)
            .order_by(func.count(ApiUsage.id).desc(), ApiUsage.endpoint.asc())
        )
        result = await self._session.execute(stmt)
        return [
            UsageEndpointAggregate(
                endpoint=row.endpoint,
                requests=int(row.requests),
                tokens=int(row.tokens),
            )
            for row in result.all()
        ]
