"""Shared helper functions for AI enrichment read endpoints.

These helpers were extracted from app/routers/ai.py so that the filings
router can reuse the same 4-state pending logic without a circular import
(filings -> ai -> filings would form a cycle).

Both the /v1/kap/notifications/{id}/* and /v1/filings/{id}/* endpoints call
these directly.
"""

from typing import Literal

from fastapi import Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KapEnrichment
from app.db.repositories.kap import KapNotificationRepository
from app.exceptions import NotFoundError, UpstreamError
from app.schemas.ai import (
    ClassifyResponseSchema,
    EnrichmentPendingResponseSchema,
    SentimentResponseSchema,
    SummaryResponseSchema,
)
from app.schemas.pagination import Envelope

RETRY_AFTER_SECONDS: int = 30


def mark_pending_response(response: Response) -> None:
    """Apply standard HTTP 202 metadata for pending enrichment responses."""
    response.status_code = status.HTTP_202_ACCEPTED
    response.headers["Retry-After"] = str(RETRY_AFTER_SECONDS)


async def get_enrichment_or_pending(
    *,
    notification_id: int,
    session: AsyncSession,
) -> KapEnrichment | EnrichmentPendingResponseSchema:
    """Return stored enrichment, 202 payload data, or raise API-domain errors.

    4-state logic:
      done       -> KapEnrichment row (caller serializes)
      pending    -> EnrichmentPendingResponseSchema (status=pending)
      processing -> EnrichmentPendingResponseSchema (status=processing)
      failed     -> UpstreamError 502
      missing    -> NotFoundError 404
    """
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


async def build_summary_response(
    response: Response,
    notification_id: int,
    session: AsyncSession,
) -> Envelope[SummaryResponseSchema | EnrichmentPendingResponseSchema]:
    """Shared handler body for /summary endpoints."""
    result = await get_enrichment_or_pending(
        notification_id=notification_id,
        session=session,
    )
    if isinstance(result, EnrichmentPendingResponseSchema):
        mark_pending_response(response)
        return Envelope(data=result)
    return Envelope(data=SummaryResponseSchema.model_validate(result))


async def build_sentiment_response(
    response: Response,
    notification_id: int,
    session: AsyncSession,
) -> Envelope[SentimentResponseSchema | EnrichmentPendingResponseSchema]:
    """Shared handler body for /sentiment endpoints."""
    result = await get_enrichment_or_pending(
        notification_id=notification_id,
        session=session,
    )
    if isinstance(result, EnrichmentPendingResponseSchema):
        mark_pending_response(response)
        return Envelope(data=result)
    return Envelope(data=SentimentResponseSchema.model_validate(result))


async def build_classify_response(
    response: Response,
    notification_id: int,
    session: AsyncSession,
) -> Envelope[ClassifyResponseSchema | EnrichmentPendingResponseSchema]:
    """Shared handler body for /classify endpoints."""
    result = await get_enrichment_or_pending(
        notification_id=notification_id,
        session=session,
    )
    if isinstance(result, EnrichmentPendingResponseSchema):
        mark_pending_response(response)
        return Envelope(data=result)
    return Envelope(data=ClassifyResponseSchema.model_validate(result))
