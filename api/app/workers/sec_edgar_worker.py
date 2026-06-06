"""Celery tasks for SEC EDGAR data maintenance.

Contains two tasks:

  refresh_sec_companies -- weekly refresh of the sec_companies master table
      from SEC's company_tickers.json (single ~1MB request, ~10K companies).
      Does NOT call submissions JSON per company (SEC fair access policy,
      and that would be ~10K additional HTTP requests per run).

  poll_sec_filings -- every-minute poll of the SEC current 8-K atom feed
      (registered in celery_app.py as crontab(), within SEC fair-access limits).
      Fetches up to 40 most recent 8-K filings, persists them via
      persist_batch() into kap_notifications with source='sec_edgar'.

Submissions backfill for individual companies is handled by the
scripts/seed_sec_companies.py runbook script, not by this beat task.
"""

from __future__ import annotations

import asyncio
import time

import httpx

from app.config import get_settings
from app.db.session import AsyncSessionFactory
from app.services.stream_publisher import publish_new_filings_via_new_client
from app.utils.logging import get_logger
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(name="app.workers.sec_edgar_worker.refresh_sec_companies")  # type: ignore[untyped-decorator]
def refresh_sec_companies() -> dict[str, int]:
    """Weekly refresh of the sec_companies master table.

    Fetches company_tickers.json (single request, ~1MB), bulk upserts into
    sec_companies. Does NOT call the submissions endpoint per company.

    Returns: {"inserted": int, "updated": int, "duration_ms": int}

    Runs as a sync Celery task; uses asyncio.run() to call async methods.
    This is the standard pattern for Celery + async in this codebase.
    """
    return asyncio.run(_refresh_sec_companies_async())


async def _refresh_sec_companies_async() -> dict[str, int]:
    """Async implementation called by refresh_sec_companies via asyncio.run()."""
    from app.config import get_settings
    from app.db.repositories.sec_companies import SecCompanyRepository
    from app.db.session import AsyncSessionFactory
    from app.services.sources.sec_edgar import SecEdgarAdapter

    settings = get_settings()

    if not settings.SEC_USER_AGENT:
        logger.error(
            "refresh_sec_companies_skipped",
            reason="SEC_USER_AGENT not set. Configure SEC_USER_AGENT env var.",
        )
        return {"inserted": 0, "updated": 0, "duration_ms": 0}

    start = time.monotonic()

    async with httpx.AsyncClient() as http_client, AsyncSessionFactory() as session:
        company_repo = SecCompanyRepository(session)
        adapter = SecEdgarAdapter(
            http_client=http_client,
            company_repo=company_repo,
            user_agent=settings.SEC_USER_AGENT,
            fixture_dir=None,
        )

        companies = await adapter.fetch_company_master()
        inserted, updated = await company_repo.bulk_upsert(companies)
        await session.commit()

    duration_ms = int((time.monotonic() - start) * 1000)

    logger.info(
        "sec_companies_refresh_completed",
        inserted=inserted,
        updated=updated,
        total=len(companies),
        duration_ms=duration_ms,
    )

    return {"inserted": inserted, "updated": updated, "duration_ms": duration_ms}


@celery_app.task(name="app.workers.sec_edgar_worker.poll_sec_filings")  # type: ignore[untyped-decorator]
def poll_sec_filings() -> dict[str, int]:
    """Poll recent SEC EDGAR 8-K filings and persist them.

    Runs as a sync Celery task; uses asyncio.run() to call async methods.
    Returns: {"fetched": int, "inserted": int, "updated": int, "failed": int,
              "duration_ms": int}
    """
    return asyncio.run(_poll_sec_filings_async())


async def _poll_sec_filings_async() -> dict[str, int]:
    """Async implementation called by poll_sec_filings via asyncio.run()."""
    from app.db.repositories.kap import KapNotificationRepository
    from app.db.repositories.sec_companies import SecCompanyRepository
    from app.services.sources.sec_edgar import SecEdgarAdapter

    settings = get_settings()

    if not settings.SEC_EDGAR_ENABLED:
        logger.info("sec_filings_poll_skipped", reason="SEC_EDGAR_ENABLED=false")
        return {"fetched": 0, "inserted": 0, "updated": 0, "failed": 0, "duration_ms": 0}

    if not settings.SEC_USER_AGENT:
        logger.error("sec_filings_poll_skipped", reason="SEC_USER_AGENT not set")
        return {"fetched": 0, "inserted": 0, "updated": 0, "failed": 0, "duration_ms": 0}

    start = time.monotonic()

    async with httpx.AsyncClient() as http_client, AsyncSessionFactory() as session:
        company_repo = SecCompanyRepository(session)
        adapter = SecEdgarAdapter(
            http_client=http_client,
            company_repo=company_repo,
            user_agent=settings.SEC_USER_AGENT,
            fixture_dir=None,
        )
        notification_repo = KapNotificationRepository(session)

        filings = await adapter.fetch_latest()
        result = await adapter.persist_batch(filings, notification_repo)
        await session.commit()

    # Publish after commit so downstream consumers only see committed rows.
    # Redis errors never fail the Celery task (helper swallows them).
    await publish_new_filings_via_new_client(result.inserted_filings, settings)

    duration_ms = int((time.monotonic() - start) * 1000)

    logger.info(
        "sec_filings_poll_completed",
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
