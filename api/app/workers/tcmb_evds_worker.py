"""Celery task for TCMB EVDS macro indicator ingestion.

Polls 4 series (TUFE, policy rate, USD/TRY, gross FX reserves) and
persists each data point via SourceAdapter.persist_batch() into
kap_notifications with source='tcmb_evds'.

Beat schedule: hourly at the top of the hour (UTC), registered in
celery_app.py as crontab(minute=0). TCMB data is mostly daily or slower; the
UPSERT overwrites the same point until new data appears, and hourly polling
catches USD/TRY revisions sooner.
"""

from __future__ import annotations

import asyncio
import time

import httpx

from app.config import get_settings
from app.db.repositories.kap import KapNotificationRepository
from app.db.session import AsyncSessionFactory
from app.services.stream_publisher import publish_new_filings_via_new_client
from app.utils.logging import get_logger
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(name="app.workers.tcmb_evds_worker.poll_tcmb_evds")  # type: ignore[untyped-decorator]
def poll_tcmb_evds() -> dict[str, int]:
    """Daily ingest of TCMB EVDS macro indicators.

    Runs as a sync Celery task; uses asyncio.run() to call async methods.
    This is the standard pattern for Celery + async in this codebase.

    Returns: {"fetched": int, "inserted": int, "updated": int, "failed": int,
              "duration_ms": int}
    """
    return asyncio.run(_poll_tcmb_evds_async())


async def _poll_tcmb_evds_async() -> dict[str, int]:
    """Async implementation called by poll_tcmb_evds via asyncio.run()."""
    from app.services.sources.tcmb_evds import TcmbEvdsAdapter

    settings = get_settings()

    if not settings.TCMB_EVDS_ENABLED:
        logger.info("tcmb_evds_poll_skipped", reason="TCMB_EVDS_ENABLED=false")
        return {"fetched": 0, "inserted": 0, "updated": 0, "failed": 0, "duration_ms": 0}

    if not settings.TCMB_EVDS_API_KEY:
        logger.error("tcmb_evds_poll_skipped", reason="TCMB_EVDS_API_KEY not set")
        return {"fetched": 0, "inserted": 0, "updated": 0, "failed": 0, "duration_ms": 0}

    start = time.monotonic()

    async with httpx.AsyncClient() as http_client, AsyncSessionFactory() as session:
        adapter = TcmbEvdsAdapter(
            http_client=http_client,
            api_key=settings.TCMB_EVDS_API_KEY,
            lookback_days=settings.TCMB_EVDS_LOOKBACK_DAYS,
            fixture_dir=None,
        )
        repo = KapNotificationRepository(session)

        filings = await adapter.fetch_latest()
        result = await adapter.persist_batch(filings, repo)
        await session.commit()

    # Publish after commit so downstream consumers only see committed rows.
    # Redis errors never fail the Celery task (helper swallows them).
    await publish_new_filings_via_new_client(result.inserted_filings, settings)

    duration_ms = int((time.monotonic() - start) * 1000)

    logger.info(
        "tcmb_evds_poll_completed",
        fetched=result.fetched,
        inserted=result.inserted,
        updated=result.updated,
        failed=result.failed,
        duration_ms=duration_ms,
    )

    return {
        "fetched": result.fetched,
        "inserted": result.inserted,
        "updated": result.updated,
        "failed": result.failed,
        "duration_ms": duration_ms,
    }
