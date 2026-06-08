"""Celery task for filing market-reaction computation.

Scans kap_notifications with source='sec_edgar' that have no filing_reactions
row yet (via FilingReactionRepository.list_pending), fetches adjusted-close
prices via YFinanceProvider, and upserts the computed abnormal returns.

Task: compute_pending_reactions
Beat schedule: hourly at :15 (offset from top-of-hour jobs), registered in
celery_app.py as crontab(minute=15).

Design notes:
  - Benchmark series is fetched ONCE for the entire batch to stay within
    SEC fair-access limits and avoid redundant yfinance calls.
  - Per-ticker stock series are cached in a dict (fetched once per ticker).
  - Per-filing try/except mirrors SourceAdapter.persist_batch: one bad
    filing never crashes the batch; it is logged and counted as failed.
  - Only source='sec_edgar' is processed (list_pending enforces this).
    Non-SEC filings get NO row -- 5-6c will handle other sources separately.
  - The session is committed once at the end of the batch; partial commits
    on large batches can be added later if memory becomes an issue.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, date, datetime, timedelta

import pandas as pd

from app.config import get_settings
from app.db.session import AsyncSessionFactory
from app.utils.logging import get_logger
from app.workers.celery_app import celery_app

logger = get_logger(__name__)

# Calendar buffer (days) for the benchmark download window.
# Matches fineventa-eval PRICE_BUFFER_DAYS so event/next dates near the edges
# still have price data on both sides when computing the window.
_BENCHMARK_EXTRA_BUFFER_DAYS = 15


@celery_app.task(name="app.workers.reaction_worker.compute_pending_reactions")  # type: ignore[untyped-decorator]
def compute_pending_reactions() -> dict[str, int]:
    """Compute and persist market reactions for pending SEC EDGAR filings.

    Runs as a sync Celery task; uses asyncio.run() to call async methods.
    This is the standard pattern for Celery + async in this codebase.

    Returns: {"computed": int, "unavailable": int, "failed": int,
              "total": int, "duration_ms": int}
    """
    return asyncio.run(_compute_pending_reactions_async())


async def _compute_pending_reactions_async() -> dict[str, int]:
    """Async implementation called by compute_pending_reactions via asyncio.run()."""
    from app.db.repositories.reactions import FilingReactionRepository
    from app.services.prices.reaction_service import compute_reaction_for_filing
    from app.services.prices.yfinance_provider import YFinanceProvider

    settings = get_settings()
    start_wall = time.monotonic()

    # older_than is a simple date proxy for "filing is old enough that t+1 exists".
    # Precise trading-day counting is not required; REACTION_MIN_TRADING_DAYS=2
    # is a conservative calendar-day buffer.
    older_than: date = (
        datetime.now(UTC) - timedelta(days=settings.REACTION_MIN_TRADING_DAYS)
    ).date()

    async with AsyncSessionFactory() as session:
        repo = FilingReactionRepository(session)
        filings = await repo.list_pending(
            source="sec_edgar",
            older_than=older_than,
            limit=200,
        )

    if not filings:
        logger.info("reaction_worker_no_pending", older_than=older_than.isoformat())
        return {"computed": 0, "unavailable": 0, "failed": 0, "total": 0, "duration_ms": 0}

    provider = YFinanceProvider()

    # Determine a download window wide enough to cover all filings in the batch
    # plus the calendar buffer.
    earliest: date = min(f.published_at.date() for f in filings)
    latest: date = max(f.published_at.date() for f in filings)
    buffer = timedelta(days=settings.REACTION_PRICE_BUFFER_DAYS + _BENCHMARK_EXTRA_BUFFER_DAYS)
    bench_start = earliest - buffer
    bench_end = latest + buffer

    # Fetch the benchmark series ONCE for the entire batch.
    benchmark_series = await provider.get_daily_closes(
        symbol=settings.REACTION_BENCHMARK,
        start=bench_start,
        end=bench_end,
    )

    if benchmark_series is None or benchmark_series.empty:
        logger.error(
            "reaction_worker_benchmark_unavailable",
            benchmark=settings.REACTION_BENCHMARK,
            bench_start=bench_start.isoformat(),
            bench_end=bench_end.isoformat(),
        )
        return {
            "computed": 0,
            "unavailable": 0,
            "failed": 0,
            "total": len(filings),
            "duration_ms": 0,
        }

    # Cache per-ticker stock series: fetched once per unique ticker.
    stock_cache: dict[str, pd.Series | None] = {}

    computed_count = 0
    unavailable_count = 0
    failed_count = 0

    now_utc = datetime.now(UTC)

    async with AsyncSessionFactory() as session:
        repo = FilingReactionRepository(session)

        for filing in filings:
            try:
                ticker = filing.ticker
                if ticker is not None and ticker not in stock_cache:
                    stock_series = await provider.get_daily_closes(
                        symbol=ticker,
                        start=bench_start,
                        end=bench_end,
                    )
                    stock_cache[ticker] = stock_series

                outcome = await compute_reaction_for_filing(
                    filing=filing,
                    provider=provider,
                    benchmark_series=benchmark_series,
                    settings=settings,
                )

                if outcome.computed is not None:
                    rc = outcome.computed
                    await repo.upsert(
                        notification_id=filing.id,
                        status="computed",
                        event_date=rc.event_date,
                        prev_trading_date=rc.prev_trading_date,
                        next_trading_date=rc.next_trading_date,
                        benchmark=settings.REACTION_BENCHMARK,
                        abnormal_return_0_1=rc.abnormal_return_0_1,
                        abnormal_return_0_0=rc.abnormal_return_0_0,
                        unavailable_reason=None,
                        computed_at=now_utc,
                    )
                    computed_count += 1
                else:
                    await repo.upsert(
                        notification_id=filing.id,
                        status="unavailable",
                        unavailable_reason=outcome.unavailable_reason,
                        computed_at=now_utc,
                    )
                    unavailable_count += 1

            except Exception as exc:
                # Mirror SourceAdapter.persist_batch: log and count, never crash the batch.
                failed_count += 1
                logger.warning(
                    "reaction_filing_failed",
                    notification_id=filing.id,
                    ticker=filing.ticker,
                    error_type=type(exc).__name__,
                    error_message=str(exc)[:200],
                )

        await session.commit()

    duration_ms = int((time.monotonic() - start_wall) * 1000)

    logger.info(
        "reaction_worker_completed",
        total=len(filings),
        computed=computed_count,
        unavailable=unavailable_count,
        failed=failed_count,
        duration_ms=duration_ms,
    )

    return {
        "computed": computed_count,
        "unavailable": unavailable_count,
        "failed": failed_count,
        "total": len(filings),
        "duration_ms": duration_ms,
    }
