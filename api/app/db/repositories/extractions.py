"""Repository for the filing_extractions table.

All methods are async and use SQLAlchemy 2.0 Core/ORM style.
No session.commit() here -- callers (service or router) own the transaction.

list_pending() uses a LEFT JOIN anti-join pattern (same as reactions.py) to
find notifications that have enrichment_status='done' but no extraction row
yet. We only extract after the AI enrichment step is complete so that we can
read the category/event_subtype from kap_enrichments when building the prompt.
"""

from datetime import date, datetime

from sqlalchemy import Date, cast, outerjoin, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import EXTRACTION_STATUSES, FilingExtraction, KapNotification


class FilingExtractionRepository:
    """Data access layer for the filing_extractions table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_notification_id(self, notification_id: int) -> FilingExtraction | None:
        """Return the extraction row for a notification, or None when absent."""
        stmt = select(FilingExtraction).where(FilingExtraction.notification_id == notification_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def upsert(
        self,
        *,
        notification_id: int,
        status: str,
        extraction_type: str | None = None,
        fields: dict[str, object] | None = None,
        evidence: dict[str, object] | None = None,
        schema_version: str | None = None,
        confidence_score: float | None = None,
        ai_model: str | None = None,
        ai_cost_usd: float | None = None,
        prompt_version: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        latency_ms: int | None = None,
        unavailable_reason: str | None = None,
        computed_at: datetime | None = None,
    ) -> FilingExtraction:
        """Insert or update a filing extraction row keyed on notification_id.

        On conflict (same notification_id) all mutable fields are replaced.
        The caller must commit the session.

        Raises ValueError for unknown status values.
        """
        if status not in EXTRACTION_STATUSES:
            raise ValueError(
                f"Invalid extraction status '{status}'. "
                f"Must be one of: {sorted(EXTRACTION_STATUSES)}"
            )

        stmt = (
            pg_insert(FilingExtraction)
            .values(
                notification_id=notification_id,
                status=status,
                extraction_type=extraction_type,
                fields=fields,
                evidence=evidence,
                schema_version=schema_version,
                confidence_score=confidence_score,
                ai_model=ai_model,
                ai_cost_usd=ai_cost_usd,
                prompt_version=prompt_version,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                latency_ms=latency_ms,
                unavailable_reason=unavailable_reason,
                computed_at=computed_at,
            )
            .on_conflict_do_update(
                index_elements=["notification_id"],
                set_={
                    "status": status,
                    "extraction_type": extraction_type,
                    "fields": fields,
                    "evidence": evidence,
                    "schema_version": schema_version,
                    "confidence_score": confidence_score,
                    "ai_model": ai_model,
                    "ai_cost_usd": ai_cost_usd,
                    "prompt_version": prompt_version,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "latency_ms": latency_ms,
                    "unavailable_reason": unavailable_reason,
                    "computed_at": computed_at,
                },
            )
            .returning(FilingExtraction)
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one()
        return row

    async def list_pending(
        self,
        *,
        older_than: date | None = None,
        limit: int = 100,
    ) -> list[KapNotification]:
        """Return filings whose enrichment is done and have no extraction row yet.

        Uses a LEFT JOIN anti-join to find notifications without a
        filing_extractions row. Only notifications with enrichment_status='done'
        are considered -- we need the enrichment output before extracting facts.

        If older_than is provided, results are restricted to notifications whose
        published_at date is <= older_than (date comparison, not datetime).

        Results are ordered oldest-first so the worker processes in
        chronological order.

        Raises ValueError when limit is not positive.
        """
        if limit <= 0:
            raise ValueError(f"limit must be positive, got {limit}")

        # LEFT JOIN filing_extractions; WHERE extraction.notification_id IS NULL
        # selects only notifications that have no extraction row yet.
        join_target = outerjoin(
            KapNotification,
            FilingExtraction,
            KapNotification.id == FilingExtraction.notification_id,
        )
        stmt = (
            select(KapNotification)
            .select_from(join_target)
            .where(FilingExtraction.notification_id.is_(None))
            .where(KapNotification.enrichment_status == "done")
            .order_by(KapNotification.published_at.asc(), KapNotification.id.asc())
            .limit(limit)
        )

        if older_than is not None:
            # Cast published_at (timestamptz) to date before comparing so that
            # a timezone-aware timestamp column can be compared to a plain date.
            stmt = stmt.where(cast(KapNotification.published_at, Date) <= older_than)

        result = await self._session.execute(stmt)
        return list(result.scalars().all())
