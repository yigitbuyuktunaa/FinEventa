"""Routers for /v1/filings -- source-agnostic filing read endpoints.

All endpoints are offset-paginated where applicable and require a valid API
key with rate-limit headroom via require_rate_limit.

Route ordering is critical: /latest MUST be declared before /{filing_id} so
FastAPI does not treat the literal string "latest" as an integer path segment.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import AwareDatetime
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.kap import ENRICHMENT_STATUSES, KapNotificationRepository
from app.db.session import get_session
from app.exceptions import NotFoundError, ValidationError
from app.middleware.auth import AuthContext
from app.middleware.rate_limit import require_rate_limit
from app.schemas.ai import (
    KAP_CATEGORY_VALUES,
    ClassifyResponseSchema,
    EnrichmentPendingResponseSchema,
    SentimentResponseSchema,
    SummaryResponseSchema,
)
from app.schemas.extractions import ExtractionResponseSchema
from app.schemas.kap import FilingDetailResponseSchema, FilingResponseSchema
from app.schemas.pagination import Envelope, build_pagination
from app.schemas.reactions import HistoricalContextResponseSchema
from app.services.ai_endpoint_helpers import (
    build_classify_response,
    build_sentiment_response,
    build_summary_response,
)
from app.services.extraction_context import build_extraction
from app.services.historical_context import build_historical_context

router = APIRouter(prefix="/filings", tags=["filings"])

# Source values accepted by this router.
_FilingSource = Literal["kap", "sec_edgar", "tcmb_evds", "tuik"]


def _normalize_ticker(ticker: str | None) -> str | None:
    """Uppercase ticker for source-agnostic normalisation (KAP + SEC both uppercase)."""
    return ticker.upper() if ticker is not None else None


# ---------------------------------------------------------------------------
# GET /v1/filings
# ---------------------------------------------------------------------------


@router.get("", response_model=Envelope[list[FilingResponseSchema]])
async def list_filings(
    source: _FilingSource | None = None,
    ticker: str | None = Query(None, min_length=2, max_length=10, pattern=r"^[A-Z0-9]+$"),
    filing_type: str | None = Query(None, max_length=50),
    category: str | None = Query(None, max_length=50),
    from_date: Annotated[AwareDatetime | None, Query(alias="from")] = None,
    to_date: Annotated[AwareDatetime | None, Query(alias="to")] = None,
    enrichment_status: str | None = Query(None, max_length=20),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100_000),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[list[FilingResponseSchema]]:
    """List filings across all sources with optional filters.

    Date range is half-open: from inclusive, to exclusive.
    Both from/to must be timezone-aware ISO 8601 datetimes.
    Pagination: offset-based, max 200 per page.
    category filter only returns filings that have been AI-enriched with that
    category (INNER JOIN on kap_enrichments).
    """
    if enrichment_status is not None and enrichment_status not in ENRICHMENT_STATUSES:
        raise ValidationError(
            f"Invalid enrichment_status. Must be one of: {sorted(ENRICHMENT_STATUSES)}"
        )
    if category is not None and category not in KAP_CATEGORY_VALUES:
        raise ValidationError(f"Invalid category. Must be one of: {list(KAP_CATEGORY_VALUES)}")
    if from_date is not None and to_date is not None and from_date >= to_date:
        raise ValidationError("'from' must be earlier than 'to'.")

    normalized_ticker = _normalize_ticker(ticker)

    repo = KapNotificationRepository(session)
    rows, total = await repo.list_filtered(
        ticker=normalized_ticker,
        from_date=from_date,
        to_date=to_date,
        enrichment_status=enrichment_status,
        source=source,
        filing_type=filing_type,
        category=category,
        limit=limit,
        offset=offset,
    )
    return Envelope(
        data=[FilingResponseSchema.model_validate(r) for r in rows],
        pagination=build_pagination(
            total=total,
            limit=limit,
            offset=offset,
            base_path="/v1/filings",
            query_params={
                "source": source,
                "ticker": normalized_ticker,
                "filing_type": filing_type,
                "category": category,
                "from": from_date.isoformat() if from_date is not None else None,
                "to": to_date.isoformat() if to_date is not None else None,
                "enrichment_status": enrichment_status,
            },
        ),
    )


# ---------------------------------------------------------------------------
# GET /v1/filings/latest  -- MUST come before /{filing_id}
# ---------------------------------------------------------------------------


@router.get(
    "/latest",
    response_model=Envelope[list[FilingDetailResponseSchema]],
    response_model_exclude={"pagination"},
)
async def list_latest_filings(
    limit: int = Query(10, ge=1, le=50),
    source: _FilingSource | None = None,
    ticker: str | None = Query(None, min_length=2, max_length=10, pattern=r"^[A-Z0-9]+$"),
    filing_type: str | None = Query(None, max_length=50),
    category: str | None = Query(None, max_length=50),
    include_pending: bool = Query(False),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[list[FilingDetailResponseSchema]]:
    """Return the newest filings for dashboard/demo widgets.

    This endpoint is intentionally non-paginated and capped at 50 rows.
    By default, it returns only AI-enriched filings (include_pending=False).
    """
    if category is not None and category not in KAP_CATEGORY_VALUES:
        raise ValidationError(f"Invalid category. Must be one of: {list(KAP_CATEGORY_VALUES)}")

    rows = await KapNotificationRepository(session).list_latest(
        limit=limit,
        ticker=_normalize_ticker(ticker),
        category=category,
        include_pending=include_pending,
        source=source,
        filing_type=filing_type,
    )
    return Envelope(data=[FilingDetailResponseSchema.model_validate(r) for r in rows])


# ---------------------------------------------------------------------------
# GET /v1/filings/{filing_id}  -- MUST come after /latest
# ---------------------------------------------------------------------------


@router.get(
    "/{filing_id}",
    response_model=Envelope[FilingDetailResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_filing(
    filing_id: int = Path(..., ge=1),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[FilingDetailResponseSchema]:
    """Fetch a single filing with its enrichment record.

    The enrichment field is null when the filing has not been AI-processed yet.
    raw_html is never included in the response.
    Returns 404 when filing_id does not exist.
    """
    row = await KapNotificationRepository(session).get_by_id_with_enrichment(filing_id)
    if row is None:
        raise NotFoundError(f"Filing {filing_id} not found.")
    return Envelope(data=FilingDetailResponseSchema.model_validate(row))


# ---------------------------------------------------------------------------
# GET /v1/filings/{filing_id}/summary
# ---------------------------------------------------------------------------


@router.get(
    "/{filing_id}/summary",
    response_model=Envelope[SummaryResponseSchema | EnrichmentPendingResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_filing_summary(
    response: Response,
    filing_id: int = Path(..., ge=1),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[SummaryResponseSchema | EnrichmentPendingResponseSchema]:
    """Return stored AI summary for a processed filing.

    Delegates to the same helper as /v1/kap/notifications/{id}/summary.
    4-state: done (200), pending/processing (202 + Retry-After), failed (502).
    """
    return await build_summary_response(response, filing_id, session)


# ---------------------------------------------------------------------------
# GET /v1/filings/{filing_id}/sentiment
# ---------------------------------------------------------------------------


@router.get(
    "/{filing_id}/sentiment",
    response_model=Envelope[SentimentResponseSchema | EnrichmentPendingResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_filing_sentiment(
    response: Response,
    filing_id: int = Path(..., ge=1),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[SentimentResponseSchema | EnrichmentPendingResponseSchema]:
    """Return stored AI sentiment for a processed filing.

    Delegates to the same helper as /v1/kap/notifications/{id}/sentiment.
    """
    return await build_sentiment_response(response, filing_id, session)


# ---------------------------------------------------------------------------
# GET /v1/filings/{filing_id}/classify
# ---------------------------------------------------------------------------


@router.get(
    "/{filing_id}/classify",
    response_model=Envelope[ClassifyResponseSchema | EnrichmentPendingResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_filing_classify(
    response: Response,
    filing_id: int = Path(..., ge=1),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[ClassifyResponseSchema | EnrichmentPendingResponseSchema]:
    """Return stored AI classification for a processed filing.

    Delegates to the same helper as /v1/kap/notifications/{id}/classify.
    """
    return await build_classify_response(response, filing_id, session)


# ---------------------------------------------------------------------------
# GET /v1/filings/{filing_id}/historical-context
# ---------------------------------------------------------------------------


@router.get(
    "/{filing_id}/historical-context",
    response_model=Envelope[HistoricalContextResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_filing_historical_context(
    filing_id: int = Path(..., ge=1),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[HistoricalContextResponseSchema]:
    """Return historical reaction distribution of similar past filings.

    This is a BASE RATE, not a prediction.  The endpoint surfaces what
    happened to abnormal returns for filings of the same event_subtype or
    category in the past.  It does not imply that the current filing will
    produce the same result.

    The disclaimer field is always present in the response and makes the
    non-predictive nature explicit.

    Cohort basis selection: event_subtype (when set) > category > none.
    Reaction data exists only for SEC EDGAR filings; KAP/TCMB/TUIK filings
    return sample_size=0 with a clear reason (200, not an error).

    Returns 404 when filing_id does not exist.
    """
    data = await build_historical_context(filing_id=filing_id, session=session)
    return Envelope(data=data)


# ---------------------------------------------------------------------------
# GET /v1/filings/{filing_id}/extraction
# ---------------------------------------------------------------------------


@router.get(
    "/{filing_id}/extraction",
    response_model=Envelope[ExtractionResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_filing_extraction(
    filing_id: int = Path(..., ge=1),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[ExtractionResponseSchema]:
    """Return AI-extracted typed facts for a processed filing.

    Each field in the response is paired with a verbatim evidence snippet from
    the original filing text so callers can verify the extraction against the
    source document.

    The extraction is produced by an AI model and must be verified against the
    source before use. It is NOT investment advice.

    Non-extractable filing types (e.g. general announcements) and filings whose
    extraction has not yet run both return HTTP 200 with an explicit status
    (not_applicable or pending) rather than an error code. The reason field
    explains why structured data is absent.

    Returns 404 when filing_id does not exist.
    """
    data = await build_extraction(filing_id=filing_id, session=session)
    return Envelope(data=data)
