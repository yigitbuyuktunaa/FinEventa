"""Celery tasks for SEC EDGAR data maintenance.

Currently contains one task:

  refresh_sec_companies -- weekly refresh of the sec_companies master table
      from SEC's company_tickers.json (single ~1MB request, ~10K companies).
      Does NOT call submissions JSON per company (SEC fair access policy,
      and that would be ~10K additional HTTP requests per run).

Submissions backfill for individual companies is handled by the
scripts/seed_sec_companies.py runbook script, not by this beat task.
"""

from __future__ import annotations

import asyncio
import time

import httpx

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
