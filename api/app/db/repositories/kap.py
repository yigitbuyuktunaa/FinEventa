"""Repository for KapNotification and KapEnrichment models.

All methods are async and use SQLAlchemy 2.0 Core/ORM style.
No session.commit() here -- callers (service or router) own the transaction.
"""

from datetime import datetime

from pydantic import AwareDatetime
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import KapEnrichment, KapNotification

# Valid enrichment status values -- matches the DB CHECK constraint.
ENRICHMENT_STATUSES = frozenset({"pending", "processing", "done", "failed"})


class KapNotificationRepository:
    """Data access layer for the kap_notifications table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, notification_id: int) -> KapNotification | None:
        """Return a notification by internal BIGSERIAL id, or None."""
        stmt = select(KapNotification).where(KapNotification.id == notification_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_kap_id(self, kap_id: str) -> KapNotification | None:
        """Return a notification by the external KAP identifier, or None."""
        stmt = select(KapNotification).where(KapNotification.kap_id == kap_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_recent(
        self,
        ticker: str | None,
        limit: int,
        offset: int,
    ) -> list[KapNotification]:
        """Return recent notifications, optionally filtered by ticker.

        Results are ordered by published_at DESC (most recent first).
        Pagination is offset-based.
        """
        stmt = select(KapNotification).order_by(KapNotification.published_at.desc())
        if ticker is not None:
            stmt = stmt.where(KapNotification.ticker == ticker)
        stmt = stmt.limit(limit).offset(offset)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def _count_only(
        self,
        *,
        ticker: str | None,
        from_date: AwareDatetime | None,
        to_date: AwareDatetime | None,
        enrichment_status: str | None,
    ) -> int:
        """Return count for the given filters without a LIMIT/OFFSET.

        Private helper used by list_filtered when the page falls outside the
        result set so we can still return the correct total.
        """
        return await self.count_filtered(
            ticker=ticker,
            from_date=from_date,
            to_date=to_date,
            enrichment_status=enrichment_status,
        )

    async def list_filtered(
        self,
        *,
        ticker: str | None,
        from_date: AwareDatetime | None,
        to_date: AwareDatetime | None,
        enrichment_status: str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[KapNotification], int]:
        """Return (notifications, total) atomically using a single window-function query.

        Date range is half-open: from_date inclusive, to_date exclusive.
        Results are ordered by published_at DESC, id DESC for stable pagination.
        Pagination is offset-based.
        When the requested page is past the end of the result set, a separate
        count query runs to return the correct total -- that case is rare so
        the extra round-trip is acceptable.
        """
        stmt = select(KapNotification, func.count().over().label("total_count"))
        if ticker is not None:
            stmt = stmt.where(KapNotification.ticker == ticker)
        if from_date is not None:
            stmt = stmt.where(KapNotification.published_at >= from_date)
        if to_date is not None:
            stmt = stmt.where(KapNotification.published_at < to_date)
        if enrichment_status is not None:
            stmt = stmt.where(KapNotification.enrichment_status == enrichment_status)
        stmt = (
            stmt.order_by(
                KapNotification.published_at.desc(),
                KapNotification.id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        rows = result.all()
        if not rows:
            total = await self._count_only(
                ticker=ticker,
                from_date=from_date,
                to_date=to_date,
                enrichment_status=enrichment_status,
            )
            return [], total
        notifications = [r[0] for r in rows]
        total = int(rows[0][1])
        return notifications, total

    async def count_filtered(
        self,
        *,
        ticker: str | None,
        from_date: AwareDatetime | None,
        to_date: AwareDatetime | None,
        enrichment_status: str | None,
    ) -> int:
        """Return the total number of notifications matching the given filters.

        Uses the same WHERE composition as list_filtered so the count is always
        consistent with the page results.
        """
        stmt = select(func.count()).select_from(KapNotification)
        if ticker is not None:
            stmt = stmt.where(KapNotification.ticker == ticker)
        if from_date is not None:
            stmt = stmt.where(KapNotification.published_at >= from_date)
        if to_date is not None:
            stmt = stmt.where(KapNotification.published_at < to_date)
        if enrichment_status is not None:
            stmt = stmt.where(KapNotification.enrichment_status == enrichment_status)
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def get_by_id_with_enrichment(self, notification_id: int) -> KapNotification | None:
        """Return a notification by id with its enrichment eagerly loaded.

        Uses selectinload to avoid N+1 and so the enrichment can be accessed
        after the session is released.
        """
        stmt = (
            select(KapNotification)
            .options(selectinload(KapNotification.enrichment))
            .where(KapNotification.id == notification_id)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_pending_enrichment(self, limit: int) -> list[KapNotification]:
        """Return notifications with enrichment_status in ('pending', 'failed').

        Used by the AI worker to pick up work.  Ordered by published_at ASC
        so oldest unprocessed notifications are handled first.
        """
        stmt = (
            select(KapNotification)
            .where(KapNotification.enrichment_status.in_(["pending", "failed"]))
            .order_by(KapNotification.published_at.asc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def claim_pending_enrichment(self, limit: int) -> list[KapNotification]:
        """Atomically claim pending/failed notifications for AI enrichment.

        Rows are selected oldest-first using FOR UPDATE SKIP LOCKED, then marked
        as processing before they are returned.  The caller owns the commit.
        This prevents two scheduler runs from enqueueing the same notification
        while still allowing concurrent workers to claim disjoint batches.
        """
        if limit <= 0:
            raise ValueError(f"limit must be positive, got {limit}")

        id_stmt = (
            select(KapNotification.id)
            .where(KapNotification.enrichment_status.in_(["pending", "failed"]))
            .order_by(KapNotification.published_at.asc(), KapNotification.id.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        id_result = await self._session.execute(id_stmt)
        notification_ids = list(id_result.scalars().all())
        if not notification_ids:
            return []

        stmt = (
            update(KapNotification)
            .where(KapNotification.id.in_(notification_ids))
            .values(enrichment_status="processing")
            .returning(KapNotification)
        )
        result = await self._session.execute(stmt)
        rows = list(result.scalars().all())
        return sorted(rows, key=lambda n: (n.published_at, n.id))

    async def upsert(
        self,
        kap_id: str,
        ticker: str | None,
        subject: str | None,
        content: str | None,
        raw_html: str | None,
        pdf_urls: list[str],
        published_at: datetime,
    ) -> KapNotification:
        """Insert or update a KAP notification, keyed on kap_id.

        Conflict resolution updates all mutable fields.  The enrichment_status
        is NOT updated on conflict so a re-scraped notification does not reset
        an in-progress enrichment.  The caller must commit the session.
        """
        stmt = (
            pg_insert(KapNotification)
            .values(
                kap_id=kap_id,
                ticker=ticker,
                subject=subject,
                content=content,
                raw_html=raw_html,
                pdf_urls=pdf_urls,
                published_at=published_at,
            )
            .on_conflict_do_update(
                index_elements=["kap_id"],
                set_={
                    "ticker": ticker,
                    "subject": subject,
                    "content": content,
                    "raw_html": raw_html,
                    "pdf_urls": pdf_urls,
                    "published_at": published_at,
                },
            )
            .returning(KapNotification)
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one()
        return row

    async def mark_enrichment_status(
        self,
        notification_id: int,
        status: str,
    ) -> None:
        """Update the enrichment_status of a single notification.

        Raises ValueError for unknown status values so callers cannot
        accidentally set an invalid status that would fail the DB constraint.
        The caller must commit the session.
        """
        if status not in ENRICHMENT_STATUSES:
            raise ValueError(
                f"Invalid enrichment_status '{status}'. "
                f"Must be one of: {sorted(ENRICHMENT_STATUSES)}"
            )
        stmt = (
            update(KapNotification)
            .where(KapNotification.id == notification_id)
            .values(enrichment_status=status)
        )
        await self._session.execute(stmt)


class KapEnrichmentRepository:
    """Data access layer for the kap_enrichments table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_notification_id(self, notification_id: int) -> KapEnrichment | None:
        """Return the enrichment record for a notification, or None."""
        stmt = select(KapEnrichment).where(KapEnrichment.notification_id == notification_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(
        self,
        notification_id: int,
        summary_tr: str | None,
        summary_en: str | None,
        sentiment_score: float | None,
        category: str | None,
        importance: str | None,
        ai_model: str,
        ai_cost_usd: float,
        prompt_version: str,
    ) -> KapEnrichment:
        """Insert a new enrichment record.

        notification_id is the PK; a second call for the same ID will raise
        IntegrityError.  The AI worker must check for an existing enrichment
        before calling this.  The caller must commit the session.
        """
        enrichment = KapEnrichment(
            notification_id=notification_id,
            summary_tr=summary_tr,
            summary_en=summary_en,
            sentiment_score=sentiment_score,
            category=category,
            importance=importance,
            ai_model=ai_model,
            ai_cost_usd=ai_cost_usd,
            prompt_version=prompt_version,
        )
        self._session.add(enrichment)
        await self._session.flush()
        return enrichment
