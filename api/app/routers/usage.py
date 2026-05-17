"""Router for API usage reporting."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.api_usage import ApiUsageRepository
from app.db.session import get_session
from app.middleware.auth import AuthContext
from app.middleware.rate_limit import require_rate_limit
from app.schemas.pagination import Envelope
from app.schemas.usage import UsageEndpointBreakdownSchema, UsageTodayResponseSchema

router = APIRouter(prefix="/usage", tags=["usage"])


@router.get(
    "",
    response_model=Envelope[UsageTodayResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_usage(
    ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[UsageTodayResponseSchema]:
    """Return current user's usage totals since UTC midnight."""
    repo = ApiUsageRepository(session)
    period_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    period_end = period_start + timedelta(days=1)
    aggregate = await repo.aggregate_cost_by_user_today(
        ctx.user_id,
        period_start=period_start,
        period_end=period_end,
    )
    by_endpoint = await repo.aggregate_by_endpoint_today(
        ctx.user_id,
        period_start=period_start,
        period_end=period_end,
    )
    return Envelope(
        data=UsageTodayResponseSchema(
            period="today_utc",
            period_start=period_start,
            period_end=period_end,
            requests=aggregate["requests"],
            tokens=aggregate["tokens"],
            by_endpoint=[
                UsageEndpointBreakdownSchema(
                    endpoint=row["endpoint"],
                    requests=row["requests"],
                    tokens=row["tokens"],
                )
                for row in by_endpoint
            ],
        )
    )
