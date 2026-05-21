"""Routers for stored AI enrichment result endpoints."""

from fastapi import APIRouter, Depends, Path, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.middleware.auth import AuthContext
from app.middleware.rate_limit import require_rate_limit
from app.schemas.ai import (
    ClassifyResponseSchema,
    EnrichmentPendingResponseSchema,
    SentimentResponseSchema,
    SummaryResponseSchema,
)
from app.schemas.pagination import Envelope
from app.services.ai_endpoint_helpers import (
    build_classify_response,
    build_sentiment_response,
    build_summary_response,
)

router = APIRouter(prefix="/kap/notifications", tags=["ai"])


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
    return await build_summary_response(response, notification_id, session)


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
    return await build_sentiment_response(response, notification_id, session)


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
    return await build_classify_response(response, notification_id, session)
