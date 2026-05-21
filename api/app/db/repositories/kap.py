"""Repository for KapNotification and KapEnrichment models.

All methods are async and use SQLAlchemy 2.0 Core/ORM style.
No session.commit() here -- callers (service or router) own the transaction.
"""

from datetime import UTC, datetime, timedelta

from pydantic import AwareDatetime
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager, selectinload

from app.db.models import KapEnrichment, KapNotification

# Valid enrichment status values -- matches the DB CHECK constraint.
ENRICHMENT_STATUSES = frozenset({"pending", "processing", "done", "failed"})

# KAP_CATEGORY_VALUES lives in app.schemas.ai (single source of truth).
# Callers should import from there.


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

    async def get_by_source_external_id(
        self,
        source: str,
        external_id: str,
    ) -> KapNotification | None:
        """Return a notification by the (source, external_id) dedup key, or None.

        This is the multi-source equivalent of get_by_kap_id. All new adapters
        (SEC EDGAR, TCMB EVDS, TUIK) use this method; KAP adapter uses it too
        so persist_batch() has a single insert-vs-update detection path.
        """
        stmt = select(KapNotification).where(
            KapNotification.source == source,
            KapNotification.external_id == external_id,
        )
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
        source: str | None = None,
        filing_type: str | None = None,
        category: str | None = None,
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
            source=source,
            filing_type=filing_type,
            category=category,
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
        source: str | None = None,
        filing_type: str | None = None,
        category: str | None = None,
    ) -> tuple[list[KapNotification], int]:
        """Return (notifications, total) atomically using a single window-function query.

        Date range is half-open: from_date inclusive, to_date exclusive.
        Results are ordered by published_at DESC, id DESC for stable pagination.
        Pagination is offset-based.
        When the requested page is past the end of the result set, a separate
        count query runs to return the correct total -- that case is rare so
        the extra round-trip is acceptable.

        category filter uses INNER JOIN on kap_enrichments. Only notifications
        that have an enrichment row matching the category are returned. This is
        intentional: a category filter implies "enriched with that category".
        """
        stmt = select(KapNotification, func.count().over().label("total_count"))
        if category is not None:
            # INNER JOIN: only rows that have a matching enrichment record.
            # contains_eager keeps the joined enrichment row populated on the
            # returned KapNotification so callers that touch `.enrichment` after
            # the session closes do not silently hit MissingGreenlet.
            stmt = stmt.join(KapEnrichment, KapEnrichment.notification_id == KapNotification.id)
            stmt = stmt.options(contains_eager(KapNotification.enrichment))
            stmt = stmt.where(KapEnrichment.category == category)
        if ticker is not None:
            stmt = stmt.where(KapNotification.ticker == ticker)
        if from_date is not None:
            stmt = stmt.where(KapNotification.published_at >= from_date)
        if to_date is not None:
            stmt = stmt.where(KapNotification.published_at < to_date)
        if enrichment_status is not None:
            stmt = stmt.where(KapNotification.enrichment_status == enrichment_status)
        if source is not None:
            stmt = stmt.where(KapNotification.source == source)
        if filing_type is not None:
            stmt = stmt.where(KapNotification.filing_type == filing_type)
        stmt = (
            stmt.order_by(
                KapNotification.published_at.desc(),
                KapNotification.id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        # .unique() collapses duplicates produced by the INNER JOIN when
        # category filter is active. No-op when no JOIN is applied.
        rows = result.unique().all()
        if not rows:
            total = await self._count_only(
                ticker=ticker,
                from_date=from_date,
                to_date=to_date,
                enrichment_status=enrichment_status,
                source=source,
                filing_type=filing_type,
                category=category,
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
        source: str | None = None,
        filing_type: str | None = None,
        category: str | None = None,
    ) -> int:
        """Return the total number of notifications matching the given filters.

        Uses the same WHERE/JOIN composition as list_filtered so the count is
        always consistent with the page results.
        """
        stmt = select(func.count()).select_from(KapNotification)
        if category is not None:
            # Mirror the INNER JOIN in list_filtered so count matches rows.
            stmt = stmt.join(KapEnrichment, KapEnrichment.notification_id == KapNotification.id)
            stmt = stmt.where(KapEnrichment.category == category)
        if ticker is not None:
            stmt = stmt.where(KapNotification.ticker == ticker)
        if from_date is not None:
            stmt = stmt.where(KapNotification.published_at >= from_date)
        if to_date is not None:
            stmt = stmt.where(KapNotification.published_at < to_date)
        if enrichment_status is not None:
            stmt = stmt.where(KapNotification.enrichment_status == enrichment_status)
        if source is not None:
            stmt = stmt.where(KapNotification.source == source)
        if filing_type is not None:
            stmt = stmt.where(KapNotification.filing_type == filing_type)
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

    async def last_fetched_at(self) -> datetime | None:
        """Return the newest fetched_at timestamp, or None when the table is empty."""
        result = await self._session.execute(select(func.max(KapNotification.fetched_at)))
        return result.scalar_one_or_none()

    async def count_today(self, now: datetime | None = None) -> int:
        """Return notifications published since today's UTC midnight."""
        utc_now = now if now is not None else datetime.now(UTC)
        start = utc_now.replace(hour=0, minute=0, second=0, microsecond=0)
        result = await self._session.execute(
            select(func.count())
            .select_from(KapNotification)
            .where(KapNotification.published_at >= start)
        )
        return int(result.scalar_one())

    async def count_by_enrichment_status(self) -> dict[str, int]:
        """Return row counts grouped by enrichment_status."""
        result = await self._session.execute(
            select(KapNotification.enrichment_status, func.count())
            .select_from(KapNotification)
            .group_by(KapNotification.enrichment_status)
        )
        counts = dict.fromkeys(ENRICHMENT_STATUSES, 0)
        counts.update({str(status): int(count) for status, count in result.all()})
        return counts

    async def list_latest(
        self,
        *,
        limit: int,
        ticker: str | None,
        category: str | None,
        include_pending: bool,
        source: str | None = None,
        filing_type: str | None = None,
    ) -> list[KapNotification]:
        """Return latest notifications for dashboard-style widgets.

        source and filing_type are new in PR-4 (filings endpoint). All existing
        callers that omit them get the original behaviour via default=None.
        """
        stmt = select(KapNotification).options(selectinload(KapNotification.enrichment))
        if category is not None or not include_pending:
            stmt = (
                select(KapNotification)
                .join(KapEnrichment, KapEnrichment.notification_id == KapNotification.id)
                .options(contains_eager(KapNotification.enrichment))
                .execution_options(populate_existing=True)
            )
        if category is not None:
            stmt = stmt.where(KapEnrichment.category == category)
        if ticker is not None:
            stmt = stmt.where(KapNotification.ticker == ticker)
        if not include_pending:
            stmt = stmt.where(KapNotification.enrichment_status == "done")
        if source is not None:
            stmt = stmt.where(KapNotification.source == source)
        if filing_type is not None:
            stmt = stmt.where(KapNotification.filing_type == filing_type)
        stmt = stmt.order_by(KapNotification.published_at.desc(), KapNotification.id.desc()).limit(
            limit
        )
        result = await self._session.execute(stmt)
        # .unique() is required by SQLAlchemy 2.0 whenever a joined eager
        # load (contains_eager) is in play, even though this 1:1 relationship
        # would not actually expand rows.
        return list(result.scalars().unique().all())

    async def list_pending_enrichment(self, limit: int) -> list[KapNotification]:
        """Return notifications with enrichment_status='pending'.

        Used by the AI worker to pick up work.  Ordered by published_at ASC
        so oldest unprocessed notifications are handled first.
        """
        stmt = (
            select(KapNotification)
            .where(KapNotification.enrichment_status == "pending")
            .order_by(KapNotification.published_at.asc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def claim_pending_enrichment(self, limit: int) -> list[KapNotification]:
        """Atomically claim pending notifications for AI enrichment.

        Rows are selected oldest-first using FOR UPDATE SKIP LOCKED, then marked
        as processing before they are returned.  The caller owns the commit.
        This prevents two scheduler runs from enqueueing the same notification
        while still allowing concurrent workers to claim disjoint batches.
        Failed rows are terminal until scripts/reprocess.py resets them to
        pending; they are not automatically claimed.
        """
        if limit <= 0:
            raise ValueError(f"limit must be positive, got {limit}")

        id_stmt = (
            select(KapNotification.id)
            .where(KapNotification.enrichment_status == "pending")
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
            .values(
                enrichment_status="processing",
                processing_started_at=func.now(),
                processing_attempts=KapNotification.processing_attempts + 1,
                last_error=None,
            )
            .returning(KapNotification)
            .execution_options(populate_existing=True)
        )
        result = await self._session.execute(stmt)
        rows = list(result.scalars().all())
        return sorted(rows, key=lambda n: (n.published_at, n.id))

    async def upsert(
        self,
        *,
        source: str = "kap",
        external_id: str | None = None,
        kap_id: str | None = None,
        ticker: str | None,
        subject: str | None,
        content: str | None,
        raw_html: str | None,
        pdf_urls: list[str],
        published_at: datetime,
        filing_type: str | None = None,
    ) -> KapNotification:
        """Insert or update a filing notification, keyed on (source, external_id).

        Conflict resolution updates all mutable fields.  The enrichment_status
        is NOT updated on conflict so a re-scraped notification does not reset
        an in-progress enrichment.  The caller must commit the session.

        The (source, external_id) composite is the natural dedup key (backed by
        unique index uq_filings_source_external).  For KAP-origin rows the
        caller may omit external_id; it defaults to kap_id.  New source adapters
        (SEC, TCMB) must always supply external_id explicitly.

        Raises ValueError when neither external_id nor kap_id is provided,
        because every filing must be addressable by the dedup index.
        """
        effective_external_id: str
        if external_id is not None:
            effective_external_id = external_id
        elif kap_id is not None:
            # KAP backward-compat: use kap_id as the external identifier.
            effective_external_id = kap_id
        else:
            raise ValueError("upsert() requires either external_id or kap_id to key the row.")

        stmt = (
            pg_insert(KapNotification)
            .values(
                source=source,
                external_id=effective_external_id,
                kap_id=kap_id,
                ticker=ticker,
                subject=subject,
                content=content,
                raw_html=raw_html,
                pdf_urls=pdf_urls,
                published_at=published_at,
                filing_type=filing_type,
            )
            .on_conflict_do_update(
                index_elements=["source", "external_id"],
                set_={
                    "kap_id": kap_id,
                    "ticker": ticker,
                    "subject": subject,
                    "content": content,
                    "raw_html": raw_html,
                    "pdf_urls": pdf_urls,
                    "published_at": published_at,
                    "filing_type": filing_type,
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
        last_error: str | None = None,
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
        values: dict[str, object] = {"enrichment_status": status}
        if status in {"pending", "done", "failed"}:
            values["processing_started_at"] = None
        if status == "done":
            values["last_error"] = None
        elif last_error is not None:
            values["last_error"] = last_error
        stmt = update(KapNotification).where(KapNotification.id == notification_id).values(**values)
        await self._session.execute(stmt)

    async def mark_processing_started(
        self,
        notification_id: int,
        *,
        increment_attempt: bool,
    ) -> None:
        """Mark a notification as processing, optionally incrementing attempts."""
        values: dict[str, object] = {
            "enrichment_status": "processing",
            "processing_started_at": func.now(),
            "last_error": None,
        }
        if increment_attempt:
            values["processing_attempts"] = KapNotification.processing_attempts + 1
        stmt = update(KapNotification).where(KapNotification.id == notification_id).values(**values)
        await self._session.execute(stmt)

    async def rescue_orphaned_processing(
        self,
        *,
        timeout_minutes: int,
        limit: int,
    ) -> list[int]:
        """Move stale processing rows back to pending without incrementing attempts."""
        if timeout_minutes <= 0:
            raise ValueError(f"timeout_minutes must be positive, got {timeout_minutes}")
        if limit <= 0:
            raise ValueError(f"limit must be positive, got {limit}")

        cutoff = datetime.now(UTC) - timedelta(minutes=timeout_minutes)
        id_stmt = (
            select(KapNotification.id)
            .where(KapNotification.enrichment_status == "processing")
            .where(
                or_(
                    KapNotification.processing_started_at.is_(None),
                    KapNotification.processing_started_at < cutoff,
                )
            )
            .order_by(KapNotification.processing_started_at.asc(), KapNotification.id.asc())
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
            .values(
                enrichment_status="pending",
                processing_started_at=None,
                last_error="orphan_recovered",
            )
        )
        await self._session.execute(stmt)
        return notification_ids

    async def list_for_reprocess(
        self,
        *,
        notification_id: int | None,
        status: str | None,
        ticker: str | None,
        limit: int,
    ) -> list[KapNotification]:
        """Return notifications selected by the reprocess CLI."""
        if limit <= 0:
            raise ValueError(f"limit must be positive, got {limit}")
        stmt = select(KapNotification).order_by(KapNotification.published_at.asc())
        if notification_id is not None:
            stmt = stmt.where(KapNotification.id == notification_id)
        if status is not None:
            if status not in ENRICHMENT_STATUSES:
                raise ValueError(
                    f"Invalid enrichment_status '{status}'. "
                    f"Must be one of: {sorted(ENRICHMENT_STATUSES)}"
                )
            stmt = stmt.where(KapNotification.enrichment_status == status)
        if ticker is not None:
            stmt = stmt.where(KapNotification.ticker == ticker)
        stmt = stmt.limit(limit)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def reset_for_reprocess(self, notification_ids: list[int]) -> None:
        """Reset selected notifications so Beat can pick them up again."""
        if not notification_ids:
            return
        stmt = (
            update(KapNotification)
            .where(KapNotification.id.in_(notification_ids))
            .values(
                enrichment_status="pending",
                processing_started_at=None,
                processing_attempts=0,
                last_error=None,
            )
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
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        latency_ms: int | None = None,
        confidence_score: float | None = None,
        event_subtype: str | None = None,
    ) -> KapEnrichment:
        """Insert a new enrichment record.

        notification_id is the PK; a second call for the same ID will raise
        IntegrityError.  The AI worker must check for an existing enrichment
        before calling this.  The caller must commit the session.

        event_subtype captures fine-grain sub-category for corporate_action rows
        (e.g. 'agm_egm', 'share_buyback'). Pass None for other categories.
        """
        enrichment = KapEnrichment(
            notification_id=notification_id,
            summary_tr=summary_tr,
            summary_en=summary_en,
            sentiment_score=sentiment_score,
            category=category,
            event_subtype=event_subtype,
            importance=importance,
            ai_model=ai_model,
            ai_cost_usd=ai_cost_usd,
            prompt_version=prompt_version,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            confidence_score=confidence_score,
        )
        self._session.add(enrichment)
        await self._session.flush()
        return enrichment

    async def delete_by_notification_id(self, notification_id: int) -> None:
        """Delete an enrichment record if it exists."""
        await self._session.execute(
            delete(KapEnrichment).where(KapEnrichment.notification_id == notification_id)
        )
