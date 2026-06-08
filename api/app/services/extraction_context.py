"""Service for building the extraction response for a single filing.

Orchestrates:
  1. Load the filing from KapNotificationRepository (404 if absent).
  2. Load the extraction row from FilingExtractionRepository.
  3. Map the row (or its absence) into ExtractionResponseSchema.

The router calls build_extraction() and wraps the result in an Envelope.
No session.commit() here -- this service only reads.
"""

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.extractions import FilingExtractionRepository
from app.db.repositories.kap import KapNotificationRepository
from app.exceptions import NotFoundError
from app.schemas.extractions import EXTRACTION_DISCLAIMER, ExtractionResponseSchema

logger = structlog.get_logger()

# Human-readable reason strings for non-computed states.
_REASON_PENDING = "extraction has not run for this filing yet"
_REASON_NOT_APPLICABLE = "this filing type does not yield structured facts"
_REASON_UNAVAILABLE_GENERIC = "extraction was attempted but no structured data could be produced"


async def build_extraction(
    *,
    filing_id: int,
    session: AsyncSession,
) -> ExtractionResponseSchema:
    """Load a filing and return its AI-extracted typed facts.

    Returns an ExtractionResponseSchema. The router wraps this in an Envelope;
    no HTTP response logic lives here.

    Raises NotFoundError (-> 404) when filing_id does not exist.
    Never raises for a valid filing that simply lacks extraction data.
    """
    kap_repo = KapNotificationRepository(session)
    filing = await kap_repo.get_by_id_with_enrichment(filing_id)
    if filing is None:
        raise NotFoundError(f"Filing {filing_id} not found.")

    extraction_repo = FilingExtractionRepository(session)
    row = await extraction_repo.get_by_notification_id(filing_id)

    if row is None:
        logger.info(
            "extraction_built",
            filing_id=filing_id,
            status="pending",
        )
        return ExtractionResponseSchema(
            filing_id=filing_id,
            status="pending",
            reason=_REASON_PENDING,
            disclaimer=EXTRACTION_DISCLAIMER,
        )

    status = row.status

    if status == "computed":
        # confidence_score is stored as Numeric(4,3); convert to float for the schema.
        confidence: float | None = (
            float(row.confidence_score) if row.confidence_score is not None else None
        )
        logger.info(
            "extraction_built",
            filing_id=filing_id,
            status=status,
        )
        return ExtractionResponseSchema(
            filing_id=filing_id,
            status=status,
            extraction_type=row.extraction_type,
            fields=row.fields,
            evidence=row.evidence,
            confidence=confidence,
            schema_version=row.schema_version,
            reason=None,
            disclaimer=EXTRACTION_DISCLAIMER,
        )

    if status == "not_applicable":
        logger.info(
            "extraction_built",
            filing_id=filing_id,
            status=status,
        )
        return ExtractionResponseSchema(
            filing_id=filing_id,
            status=status,
            reason=_REASON_NOT_APPLICABLE,
            disclaimer=EXTRACTION_DISCLAIMER,
        )

    # status == "unavailable"
    reason = row.unavailable_reason or _REASON_UNAVAILABLE_GENERIC
    logger.info(
        "extraction_built",
        filing_id=filing_id,
        status=status,
    )
    return ExtractionResponseSchema(
        filing_id=filing_id,
        status=status,
        reason=reason,
        disclaimer=EXTRACTION_DISCLAIMER,
    )
