"""Celery worker task for AI enrichment of KAP notifications.

Each task processes a single notification: summarize, sentiment, classify.
The task is idempotent -- it checks for an existing enrichment record before
doing any AI calls and returns {"status": "skipped"} if one already exists.

Usage:
    # Enqueue a single notification (from the scraper or a batch script)
    from app.workers.ai_worker import enrich_notification
    enrich_notification.delay(notification_id=42)

    # Start the worker process
    celery -A app.workers.celery_app worker -l info
"""

import asyncio
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KapNotification
from app.db.repositories.kap import KapEnrichmentRepository, KapNotificationRepository
from app.db.session import AsyncSessionFactory
from app.exceptions import MissingAPIKeyError
from app.services.ai_enricher import build_enricher_from_settings
from app.utils.logging import get_logger
from app.workers.celery_app import celery_app

logger = get_logger(__name__)

DEFAULT_ENQUEUE_LIMIT: int = 50
MAX_ENQUEUE_LIMIT: int = 500


@dataclass(frozen=True)
class EnqueuePendingResult:
    """Result payload for a pending-enrichment enqueue batch."""

    status: str
    enqueued: int
    notification_ids: list[int]


@celery_app.task(  # type: ignore[untyped-decorator]
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    name="enrich_notification",
)
def enrich_notification(self: Any, notification_id: int) -> dict[str, Any]:
    """Enrich a single KAP notification with AI-generated summary, sentiment, and category.

    This task is the bridge between Celery (sync entrypoint) and the async
    enrichment logic.  asyncio.run() is safe here because Celery worker
    processes do not share an event loop.

    Args:
        notification_id: Internal BIGSERIAL id of the KapNotification row.

    Returns:
        {"status": "done", "cost_usd": ...}  on success
        {"status": "skipped", "reason": ...} on idempotency skip
        {"status": "failed", "reason": ...}  on non-retryable failure
        Raises self.retry() on retryable failures.
    """
    return asyncio.run(_enrich_async(self, notification_id))


@celery_app.task(  # type: ignore[untyped-decorator]
    bind=True,
    name="enqueue_pending_enrichments",
)
def enqueue_pending_enrichments(
    _self: Any,
    limit: int = DEFAULT_ENQUEUE_LIMIT,
) -> dict[str, Any]:
    """Claim pending/failed notifications and enqueue individual enrichment tasks.

    This task is intended to be run periodically by Celery Beat.  It does not
    perform AI calls itself; it only moves eligible rows to processing and
    dispatches enrich_notification tasks.
    """
    result = asyncio.run(
        _enqueue_pending_enrichments_async(
            limit=limit,
            enqueue_notification=_enqueue_enrich_notification,
        )
    )
    return asdict(result)


def _enqueue_enrich_notification(notification_id: int) -> None:
    """Dispatch a single enrichment task through Celery."""
    enrich_notification.delay(notification_id=notification_id)


async def _enqueue_pending_enrichments_async(
    *,
    limit: int,
    enqueue_notification: Callable[[int], object],
) -> EnqueuePendingResult:
    """Async implementation for enqueue_pending_enrichments.

    The DB transaction stays open until all enqueue calls have succeeded.  If
    dispatching to the broker fails, the status claim rolls back and rows remain
    eligible for the next scheduler run.
    """
    if limit <= 0 or limit > MAX_ENQUEUE_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_ENQUEUE_LIMIT}, got {limit}")

    async with AsyncSessionFactory() as session:
        notification_ids = await _enqueue_pending_enrichments_for_session(
            session=session,
            limit=limit,
            enqueue_notification=enqueue_notification,
        )

    logger.info(
        "ai_pending_enrichments_enqueued",
        enqueued=len(notification_ids),
        notification_ids=notification_ids,
    )
    return EnqueuePendingResult(
        status="ok",
        enqueued=len(notification_ids),
        notification_ids=notification_ids,
    )


async def _enqueue_pending_enrichments_for_session(
    *,
    session: AsyncSession,
    limit: int,
    enqueue_notification: Callable[[int], object],
) -> list[int]:
    """Claim rows in a provided session and enqueue enrichment tasks.

    Kept separate from _enqueue_pending_enrichments_async so integration tests
    can reuse the same DB fixture session instead of opening a second engine.
    """
    repo = KapNotificationRepository(session)
    notifications: list[KapNotification] = await repo.claim_pending_enrichment(limit=limit)
    notification_ids = [notification.id for notification in notifications]

    try:
        for notification_id in notification_ids:
            enqueue_notification(notification_id)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    return notification_ids


async def _enrich_async(task: Any, notification_id: int) -> dict[str, Any]:
    """Async implementation of the enrich_notification task."""
    start_ms = int(time.monotonic() * 1000)

    async with AsyncSessionFactory() as session:
        notification_repo = KapNotificationRepository(session)
        enrichment_repo = KapEnrichmentRepository(session)

        # --- Idempotency guard -------------------------------------------
        # If an enrichment row already exists, skip without touching AI APIs.
        # This handles: duplicate Celery deliveries, scraper re-queuing, and
        # manual retries after a "done" row was written.
        existing = await enrichment_repo.get_by_notification_id(notification_id)
        if existing is not None:
            logger.info(
                "ai_worker_skip_already_enriched",
                notification_id=notification_id,
            )
            return {"status": "skipped", "reason": "already_enriched"}

        # --- Fetch notification -------------------------------------------
        notification = await notification_repo.get_by_id(notification_id)
        if notification is None:
            logger.warning(
                "ai_worker_notification_not_found",
                notification_id=notification_id,
            )
            return {"status": "failed", "reason": "notification_not_found"}

        # Prefer content; fall back to subject. Do not pay for empty AI calls.
        input_text: str = (notification.content or notification.subject or "").strip()
        if not input_text:
            logger.warning(
                "ai_worker_empty_content",
                notification_id=notification_id,
            )
            await notification_repo.mark_enrichment_status(notification_id, "failed")
            await session.commit()
            return {"status": "failed", "reason": "empty_content"}

        # --- Mark as in-progress -----------------------------------------
        # Written before the AI calls so that a crashed worker leaves the row
        # in 'processing' rather than 'pending', making orphaned tasks visible.
        await notification_repo.mark_enrichment_status(notification_id, "processing")
        await session.commit()

        # --- AI calls -------------------------------------------------------
        enricher = build_enricher_from_settings()

        try:
            summary = await enricher.summarize(input_text)
            sentiment = await enricher.sentiment(input_text)
            classify = await enricher.classify(input_text)

        except MissingAPIKeyError:
            logger.warning(
                "ai_worker_missing_api_key",
                notification_id=notification_id,
            )
            try:
                await notification_repo.mark_enrichment_status(notification_id, "failed")
                await session.commit()
            except Exception as db_exc:
                logger.error(
                    "ai_worker_status_update_failed",
                    notification_id=notification_id,
                    error=str(db_exc),
                    exc_info=True,
                )
                await session.rollback()
            return {"status": "failed", "reason": "missing_api_key"}

        except Exception as exc:
            logger.error(
                "ai_worker_enrichment_failed",
                notification_id=notification_id,
                error=str(exc),
                exc_info=True,
            )
            current_retries = int(getattr(getattr(task, "request", None), "retries", 0))
            max_retries = int(getattr(task, "max_retries", 0) or 0)
            if current_retries >= max_retries:
                await notification_repo.mark_enrichment_status(notification_id, "failed")
                await session.commit()
            raise task.retry(exc=exc) from exc

        # --- Cost breakdown log (cost dashboard signal) -------------------
        total_cost_usd = summary.cost_usd + sentiment.cost_usd + classify.cost_usd
        logger.info(
            "ai_worker_cost_breakdown",
            notification_id=notification_id,
            summary_cost_usd=summary.cost_usd,
            sentiment_cost_usd=sentiment.cost_usd,
            classify_cost_usd=classify.cost_usd,
            total_cost_usd=total_cost_usd,
            summary_tokens_in=summary.tokens_input,
            summary_tokens_out=summary.tokens_output,
            sentiment_tokens_in=sentiment.tokens_input,
            sentiment_tokens_out=sentiment.tokens_output,
            classify_tokens_in=classify.tokens_input,
            classify_tokens_out=classify.tokens_output,
        )

        # --- Persist enrichment record ------------------------------------
        await enrichment_repo.create(
            notification_id=notification_id,
            summary_tr=summary.summary_tr,
            summary_en=summary.summary_en,
            sentiment_score=sentiment.sentiment_score,
            category=classify.category,
            importance=classify.importance,
            ai_model=summary.model,
            ai_cost_usd=total_cost_usd,
            prompt_version=summary.prompt_version,
        )
        await notification_repo.mark_enrichment_status(notification_id, "done")
        await session.commit()

        duration_ms = int(time.monotonic() * 1000) - start_ms
        logger.info(
            "ai_worker_enrichment_completed",
            notification_id=notification_id,
            ticker=notification.ticker,
            model=summary.model,
            prompt_version=summary.prompt_version,
            total_cost_usd=total_cost_usd,
            duration_ms=duration_ms,
        )

        return {
            "status": "done",
            "cost_usd": total_cost_usd,
        }
