"""Routers for stored AI enrichment result endpoints."""

from fastapi import APIRouter, Depends, Path
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KapEnrichment
from app.db.repositories.kap import KapNotificationRepository
from app.db.session import get_session
from app.exceptions import ConflictError, NotFoundError
from app.middleware.auth import AuthContext
from app.middleware.rate_limit import require_rate_limit
from app.schemas.ai import ClassifyResponseSchema, SentimentResponseSchema, SummaryResponseSchema
from app.schemas.pagination import Envelope

router = APIRouter(prefix="/kap/notifications", tags=["kap"])


async def _get_enrichment_or_raise(
    *,
    notification_id: int,
    session: AsyncSession,
) -> KapEnrichment:
    """Return stored enrichment or raise API-domain errors."""
    notification = await KapNotificationRepository(session).get_by_id_with_enrichment(
        notification_id
    )
    if notification is None:
        raise NotFoundError(f"Notification {notification_id} not found.")
    if notification.enrichment is None:
        raise ConflictError("Notification enrichment is not ready yet.")
    return notification.enrichment


@router.get(
    "/{notification_id}/summary",
    response_model=Envelope[SummaryResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_notification_summary(
    notification_id: int = Path(..., ge=1),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[SummaryResponseSchema]:
    """Return stored AI summary for a processed KAP notification."""
    enrichment = await _get_enrichment_or_raise(
        notification_id=notification_id,
        session=session,
    )
    return Envelope(data=SummaryResponseSchema.model_validate(enrichment))


@router.get(
    "/{notification_id}/sentiment",
    response_model=Envelope[SentimentResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_notification_sentiment(
    notification_id: int = Path(..., ge=1),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[SentimentResponseSchema]:
    """Return stored AI sentiment for a processed KAP notification."""
    enrichment = await _get_enrichment_or_raise(
        notification_id=notification_id,
        session=session,
    )
    return Envelope(data=SentimentResponseSchema.model_validate(enrichment))


@router.get(
    "/{notification_id}/classify",
    response_model=Envelope[ClassifyResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_notification_classify(
    notification_id: int = Path(..., ge=1),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[ClassifyResponseSchema]:
    """Return stored AI classification for a processed KAP notification."""
    enrichment = await _get_enrichment_or_raise(
        notification_id=notification_id,
        session=session,
    )
    return Envelope(data=ClassifyResponseSchema.model_validate(enrichment))
