"""Repository for KapNotification and KapEnrichment models.

All methods are async and use SQLAlchemy 2.0 Core/ORM style.
No session.commit() here -- callers (service or router) own the transaction.
"""

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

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
