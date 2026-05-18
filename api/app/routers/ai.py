"""Routers for stored AI enrichment result endpoints."""

from typing import Literal

from fastapi import APIRouter, Depends, Path, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KapEnrichment
from app.db.repositories.kap import KapNotificationRepository
from app.db.session import get_session
from app.exceptions import NotFoundError, UpstreamError
from app.middleware.auth import AuthContext
from app.middleware.rate_limit import require_rate_limit
from app.schemas.ai import (
    ClassifyResponseSchema,
    EnrichmentPendingResponseSchema,
    SentimentResponseSchema,
    SummaryResponseSchema,
)
from app.schemas.pagination import Envelope

router = APIRouter(prefix="/kap/notifications", tags=["ai"])
RETRY_AFTER_SECONDS = 30


def _mark_pending_response(response: Response) -> None:
    """Apply standard HTTP 202 metadata for pending enrichment responses."""
    response.status_code = status.HTTP_202_ACCEPTED
    response.headers["Retry-After"] = str(RETRY_AFTER_SECONDS)


async def _get_enrichment_or_pending(
    *,
    notification_id: int,
    session: AsyncSession,
) -> KapEnrichment | EnrichmentPendingResponseSchema:
    """Return stored enrichment, 202 payload data, or raise API-domain errors."""
    notification = await KapNotificationRepository(session).get_by_id_with_enrichment(
        notification_id
    )
    if notification is None:
        raise NotFoundError(f"Notification {notification_id} not found.")
    if notification.enrichment is not None:
        return notification.enrichment
    if notification.enrichment_status == "failed":
        raise UpstreamError("Notification enrichment failed. Please retry later.")
    if notification.enrichment_status in {"pending", "processing"}:
        enrichment_status: Literal["pending", "processing"] = (
            "pending" if notification.enrichment_status == "pending" else "processing"
        )
        return EnrichmentPendingResponseSchema(
            notification_id=notification_id,
            status=enrichment_status,
            message="Notification enrichment is not ready yet.",
        )
    raise UpstreamError("Notification enrichment is unavailable.")


@router.get(
    "/{notification_id}/summary",
    response_model=Envelope[SummaryResponseSchema | EnrichmentPendingResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_notification_summary(
    response: Response,
    notification_id: int = Path(..., ge=1),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[SummaryResponseSchema | EnrichmentPendingResponseSchema]:
    """Return stored AI summary for a processed KAP notification."""
    result = await _get_enrichment_or_pending(
        notification_id=notification_id,
        session=session,
    )
    if isinstance(result, EnrichmentPendingResponseSchema):
        _mark_pending_response(response)
        return Envelope(data=result)
    return Envelope(data=SummaryResponseSchema.model_validate(result))


@router.get(
    "/{notification_id}/sentiment",
    response_model=Envelope[SentimentResponseSchema | EnrichmentPendingResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_notification_sentiment(
    response: Response,
    notification_id: int = Path(..., ge=1),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[SentimentResponseSchema | EnrichmentPendingResponseSchema]:
    """Return stored AI sentiment for a processed KAP notification."""
    result = await _get_enrichment_or_pending(
        notification_id=notification_id,
        session=session,
    )
    if isinstance(result, EnrichmentPendingResponseSchema):
        _mark_pending_response(response)
        return Envelope(data=result)
    return Envelope(data=SentimentResponseSchema.model_validate(result))


@router.get(
    "/{notification_id}/classify",
    response_model=Envelope[ClassifyResponseSchema | EnrichmentPendingResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_notification_classify(
    response: Response,
    notification_id: int = Path(..., ge=1),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[ClassifyResponseSchema | EnrichmentPendingResponseSchema]:
    """Return stored AI classification for a processed KAP notification."""
    result = await _get_enrichment_or_pending(
        notification_id=notification_id,
        session=session,
    )
    if isinstance(result, EnrichmentPendingResponseSchema):
        _mark_pending_response(response)
        return Envelope(data=result)
    return Envelope(data=ClassifyResponseSchema.model_validate(result))
