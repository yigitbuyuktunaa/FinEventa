"""Service for building the historical-context response for a single filing.

Orchestrates:
  1. Load the filing with its enrichment record from KapNotificationRepository.
  2. Determine the cohort basis (event_subtype > category > none).
  3. Call FilingReactionRepository.cohort_stats() for the broad cohort and
     optionally for the ticker-specific cut.
  4. Map raw repo dicts into HistoricalContextResponseSchema.

The router calls build_historical_context() and wraps the result in an
Envelope.  No session.commit() here -- this service only reads.
"""

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.kap import KapNotificationRepository
from app.db.repositories.reactions import FilingReactionRepository
from app.exceptions import NotFoundError
from app.schemas.reactions import (
    HISTORICAL_CONTEXT_DISCLAIMER,
    LOW_CONFIDENCE_THRESHOLD,
    CohortSchema,
    HistoricalContextResponseSchema,
    ReactionStatsSchema,
)

logger = structlog.get_logger()

# Source that has computed reactions. Non-SEC filings produce count=0 naturally
# but we surface a clearer reason message for them.
_SEC_SOURCE = "sec_edgar"

# Reason strings for the insufficient-data path.
_REASON_NO_ENRICHMENT = (
    "filing has no category/event_subtype yet (enrichment pending or unavailable)"
)
_REASON_NON_SEC_SOURCE = (
    "no historical reaction data for this source yet (reactions are computed for SEC filings)"
)
_REASON_EMPTY_COHORT = "not enough historical filings of this type yet"
_REASON_LOW_SAMPLE = "cohort sample size below reliability threshold"


def _stats_from_dict(raw: dict[str, object]) -> ReactionStatsSchema:
    """Map the dict returned by cohort_stats() into ReactionStatsSchema.

    cohort_stats() returns p50 for the median; the schema exposes it as
    'median' to be self-explanatory to API consumers.
    """
    return ReactionStatsSchema(
        mean=raw.get("mean"),  # type: ignore[arg-type]
        stddev=raw.get("stddev"),  # type: ignore[arg-type]
        median=raw.get("p50"),  # type: ignore[arg-type]
        p10=raw.get("p10"),  # type: ignore[arg-type]
        p25=raw.get("p25"),  # type: ignore[arg-type]
        p75=raw.get("p75"),  # type: ignore[arg-type]
        p90=raw.get("p90"),  # type: ignore[arg-type]
        share_positive=raw.get("share_positive"),  # type: ignore[arg-type]
        share_negative=raw.get("share_negative"),  # type: ignore[arg-type]
    )


def _insufficient_data(
    filing_id: int,
    reason: str,
    cohort: CohortSchema | None = None,
) -> HistoricalContextResponseSchema:
    """Return the canonical 200 insufficient-data payload."""
    return HistoricalContextResponseSchema(
        filing_id=filing_id,
        cohort=cohort,
        sample_size=0,
        stats=None,
        ticker_cut=None,
        low_confidence=True,
        reason=reason,
        disclaimer=HISTORICAL_CONTEXT_DISCLAIMER,
    )


async def build_historical_context(
    *,
    filing_id: int,
    session: AsyncSession,
) -> HistoricalContextResponseSchema:
    """Load a filing and compute its historical reaction distribution.

    Returns a HistoricalContextResponseSchema. The router wraps this in
    an Envelope; no HTTP response logic lives here.

    Raises NotFoundError (-> 404) when filing_id does not exist.
    """
    kap_repo = KapNotificationRepository(session)
    filing = await kap_repo.get_by_id_with_enrichment(filing_id)
    if filing is None:
        raise NotFoundError(f"Filing {filing_id} not found.")

    # Determine cohort basis: event_subtype takes priority over category.
    basis_column: str | None = None
    basis_value: str | None = None

    enrichment = filing.enrichment
    if enrichment is not None:
        if enrichment.event_subtype is not None:
            basis_column = "event_subtype"
            basis_value = enrichment.event_subtype
        elif enrichment.category is not None:
            basis_column = "category"
            basis_value = enrichment.category

    if basis_column is None or basis_value is None:
        logger.info(
            "historical_context_no_cohort_key",
            filing_id=filing_id,
            source=filing.source,
        )
        return _insufficient_data(filing_id, _REASON_NO_ENRICHMENT)

    cohort = CohortSchema(
        basis=basis_column,  # type: ignore[arg-type]
        value=basis_value,
        source=filing.source,
        ticker=filing.ticker,
    )

    reaction_repo = FilingReactionRepository(session)

    broad_raw = await reaction_repo.cohort_stats(
        source=filing.source,
        basis_column=basis_column,
        basis_value=basis_value,
        min_n=1,
    )

    broad_count: int = broad_raw.get("count", 0)

    if broad_count == 0:
        reason = _REASON_NON_SEC_SOURCE if filing.source != _SEC_SOURCE else _REASON_EMPTY_COHORT
        logger.info(
            "historical_context_empty_cohort",
            filing_id=filing_id,
            source=filing.source,
            basis_column=basis_column,
            basis_value=basis_value,
        )
        return _insufficient_data(filing_id, reason, cohort)

    if broad_count < LOW_CONFIDENCE_THRESHOLD:
        logger.info(
            "historical_context_low_sample",
            filing_id=filing_id,
            source=filing.source,
            basis_column=basis_column,
            basis_value=basis_value,
            broad_count=broad_count,
        )
        return HistoricalContextResponseSchema(
            filing_id=filing_id,
            cohort=cohort,
            sample_size=broad_count,
            stats=None,
            ticker_cut=None,
            low_confidence=True,
            reason=_REASON_LOW_SAMPLE,
            disclaimer=HISTORICAL_CONTEXT_DISCLAIMER,
        )

    stats = _stats_from_dict(broad_raw)

    # Ticker cut: only include when the ticker has at least 1 computed reaction.
    ticker_cut: ReactionStatsSchema | None = None
    if filing.ticker is not None:
        ticker_raw = await reaction_repo.cohort_stats(
            source=filing.source,
            basis_column=basis_column,
            basis_value=basis_value,
            ticker=filing.ticker,
            min_n=1,
        )
        ticker_count: int = ticker_raw.get("count", 0)
        if ticker_count > 0:
            ticker_cut = _stats_from_dict(ticker_raw)

    logger.info(
        "historical_context_built",
        filing_id=filing_id,
        source=filing.source,
        basis_column=basis_column,
        basis_value=basis_value,
        broad_count=broad_count,
        ticker=filing.ticker,
    )

    return HistoricalContextResponseSchema(
        filing_id=filing_id,
        cohort=cohort,
        sample_size=broad_count,
        stats=stats,
        ticker_cut=ticker_cut,
        low_confidence=broad_count < LOW_CONFIDENCE_THRESHOLD,
        reason=None,
        disclaimer=HISTORICAL_CONTEXT_DISCLAIMER,
    )
