"""Routers for /v1/kap endpoints.

All endpoints use offset-based pagination and require a valid API key
with rate limit headroom (via require_rate_limit).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from pydantic import AwareDatetime
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.kap import ENRICHMENT_STATUSES, KapNotificationRepository
from app.db.session import get_session
from app.exceptions import NotFoundError, ValidationError
from app.middleware.auth import AuthContext
from app.middleware.rate_limit import require_rate_limit
from app.schemas.ai import KAP_CATEGORY_VALUES
from app.schemas.kap import KapNotificationDetailResponseSchema, KapNotificationResponseSchema
from app.schemas.pagination import Envelope, build_pagination

router = APIRouter(prefix="/kap", tags=["kap"])


@router.get("/notifications", response_model=Envelope[list[KapNotificationResponseSchema]])
async def list_notifications(
    ticker: str | None = Query(None, min_length=2, max_length=10, pattern=r"^[A-Z0-9]+$"),
    from_date: Annotated[AwareDatetime | None, Query(alias="from")] = None,
    to_date: Annotated[AwareDatetime | None, Query(alias="to")] = None,
    enrichment_status: str | None = Query(None, max_length=20),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100_000),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[list[KapNotificationResponseSchema]]:
    """List KAP notifications with optional filters.

    Date range is half-open: from inclusive, to exclusive.
    Both from/to must be timezone-aware ISO 8601 datetimes.
    Pagination: offset-based, max 200 per page.
    """
    if enrichment_status is not None and enrichment_status not in ENRICHMENT_STATUSES:
        raise ValidationError(
            f"Invalid enrichment_status. Must be one of: {sorted(ENRICHMENT_STATUSES)}"
        )
    if from_date is not None and to_date is not None and from_date >= to_date:
        raise ValidationError("'from' must be earlier than 'to'.")

    normalized_ticker = ticker.upper() if ticker is not None else None

    repo = KapNotificationRepository(session)
    rows, total = await repo.list_filtered(
        ticker=normalized_ticker,
        from_date=from_date,
        to_date=to_date,
        enrichment_status=enrichment_status,
        source="kap",  # KAP namespace must never leak non-KAP rows.
        limit=limit,
        offset=offset,
    )
    return Envelope(
        data=[KapNotificationResponseSchema.model_validate(r) for r in rows],
        pagination=build_pagination(
            total=total,
            limit=limit,
            offset=offset,
            base_path="/v1/kap/notifications",
            query_params={
                "ticker": normalized_ticker,
                "from": from_date.isoformat() if from_date is not None else None,
                "to": to_date.isoformat() if to_date is not None else None,
                "enrichment_status": enrichment_status,
            },
        ),
    )


@router.get(
    "/notifications/latest",
    response_model=Envelope[list[KapNotificationDetailResponseSchema]],
    response_model_exclude={"pagination"},
)
async def list_latest_notifications(
    limit: int = Query(10, ge=1, le=50),
    ticker: str | None = Query(None, min_length=2, max_length=10, pattern=r"^[A-Z0-9]+$"),
    category: str | None = Query(None, max_length=50),
    include_pending: bool = Query(False),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[list[KapNotificationDetailResponseSchema]]:
    """Return the newest notifications for dashboard/demo widgets.

    This endpoint is intentionally non-paginated and capped at 50 rows.
    By default, it returns only AI-enriched notifications.
    """
    if category is not None and category not in KAP_CATEGORY_VALUES:
        raise ValidationError(f"Invalid category. Must be one of: {list(KAP_CATEGORY_VALUES)}")

    rows = await KapNotificationRepository(session).list_latest(
        limit=limit,
        ticker=ticker.upper() if ticker is not None else None,
        category=category,
        include_pending=include_pending,
        source="kap",  # KAP namespace must never leak non-KAP rows.
    )
    return Envelope(data=[KapNotificationDetailResponseSchema.model_validate(r) for r in rows])


@router.get(
    "/notifications/{notification_id}",
    response_model=Envelope[KapNotificationDetailResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_notification(
    notification_id: int = Path(..., ge=1),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[KapNotificationDetailResponseSchema]:
    """Fetch a single KAP notification with its enrichment record.

    The enrichment field is null when the notification has not been processed yet.
    raw_html is never included in the response.
    Returns 404 when the notification_id does not exist.
    """
    row = await KapNotificationRepository(session).get_by_id_with_enrichment(notification_id)
    if row is None or row.source != "kap":
        # Non-KAP rows (SEC EDGAR, TCMB, TuIK) are not addressable via the
        # /v1/kap namespace; return 404 to avoid leaking source details.
        raise NotFoundError(f"Notification {notification_id} not found.")
    return Envelope(data=KapNotificationDetailResponseSchema.model_validate(row))
