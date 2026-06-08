"""Runbook: backfill filing_reactions for all existing SEC EDGAR notifications.

Computes market reactions for every kap_notification with source='sec_edgar'
that does not yet have a filing_reactions row. Unlike the beat worker (which
only processes filings older than REACTION_MIN_TRADING_DAYS), this script
processes ALL pending rows regardless of age -- intended for one-time or
recovery runs.

Usage:
    cd api/
    python scripts/backfill_reactions.py [--limit N] [--dry-run]

Requires the same environment variables as the API:
    DATABASE_URL=postgresql+asyncpg://...
    APP_SECRET_KEY=...
    REDIS_URL=redis://...
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

# Make the `app` package importable when run as `python scripts/backfill_reactions.py`
# from the api/ directory without an editable install.
_API_ROOT = Path(__file__).resolve().parent.parent
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

import pandas as pd  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db.repositories.reactions import FilingReactionRepository  # noqa: E402
from app.db.session import AsyncSessionFactory  # noqa: E402
from app.services.prices.reaction_service import compute_reaction_for_filing  # noqa: E402
from app.services.prices.yfinance_provider import YFinanceProvider  # noqa: E402

# Calendar buffer for price downloads; mirrors the eval and the worker.
_PRICE_BUFFER_DAYS = 15
_BENCHMARK_EXTRA_BUFFER_DAYS = 15
# Backfill uses a generous older_than cutoff so all historical rows are included.
_BACKFILL_OLDER_THAN_DAYS = 2


async def _run_backfill(limit: int, dry_run: bool) -> None:
    settings = get_settings()
    start_wall = time.monotonic()

    older_than: date = (datetime.now(UTC) - timedelta(days=_BACKFILL_OLDER_THAN_DAYS)).date()

    print(f"[backfill] fetching pending SEC filings older than {older_than} (limit={limit})")

    async with AsyncSessionFactory() as session:
        repo = FilingReactionRepository(session)
        filings = await repo.list_pending(
            source="sec_edgar",
            older_than=older_than,
            limit=limit,
        )

    print(f"[backfill] {len(filings)} filings to process")
    if not filings:
        print("[backfill] nothing to do")
        return

    provider = YFinanceProvider()

    # Determine a wide-enough benchmark download window.
    earliest: date = min(f.published_at.date() for f in filings)
    latest: date = max(f.published_at.date() for f in filings)
    buffer = timedelta(days=_PRICE_BUFFER_DAYS + _BENCHMARK_EXTRA_BUFFER_DAYS)
    bench_start = earliest - buffer
    bench_end = latest + buffer

    print(
        f"[backfill] downloading benchmark {settings.REACTION_BENCHMARK} "
        f"{bench_start} .. {bench_end}"
    )
    benchmark_series = await provider.get_daily_closes(
        symbol=settings.REACTION_BENCHMARK,
        start=bench_start,
        end=bench_end,
    )

    if benchmark_series is None or benchmark_series.empty:
        print(
            f"[backfill] ERROR: could not download benchmark {settings.REACTION_BENCHMARK}",
            file=sys.stderr,
        )
        sys.exit(1)

    stock_cache: dict[str, pd.Series | None] = {}
    computed_count = 0
    unavailable_count = 0
    failed_count = 0
    now_utc = datetime.now(UTC)

    async with AsyncSessionFactory() as session:
        repo = FilingReactionRepository(session)

        for i, filing in enumerate(filings, start=1):
            try:
                ticker = filing.ticker
                if ticker is not None and ticker not in stock_cache:
                    stock_cache[ticker] = await provider.get_daily_closes(
                        symbol=ticker,
                        start=bench_start,
                        end=bench_end,
                    )

                outcome = await compute_reaction_for_filing(
                    filing=filing,
                    provider=provider,
                    benchmark_series=benchmark_series,
                    settings=settings,
                )

                if dry_run:
                    status = "computed" if outcome.computed is not None else "unavailable"
                    print(f"  [{i}/{len(filings)}] {filing.id} ticker={filing.ticker} -> {status}")
                    if outcome.computed is not None:
                        computed_count += 1
                    else:
                        unavailable_count += 1
                    continue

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
                    print(
                        f"  [{i}/{len(filings)}] {filing.id} ticker={filing.ticker} "
                        f"-> computed ar_0_1={rc.abnormal_return_0_1:.4f}"
                    )
                else:
                    await repo.upsert(
                        notification_id=filing.id,
                        status="unavailable",
                        unavailable_reason=outcome.unavailable_reason,
                        computed_at=now_utc,
                    )
                    unavailable_count += 1
                    print(
                        f"  [{i}/{len(filings)}] {filing.id} ticker={filing.ticker} "
                        f"-> unavailable ({outcome.unavailable_reason})"
                    )

            except Exception as exc:
                failed_count += 1
                print(
                    f"  [{i}/{len(filings)}] {filing.id} ticker={filing.ticker} "
                    f"-> FAILED: {type(exc).__name__}: {exc}",
                    file=sys.stderr,
                )

        if not dry_run:
            await session.commit()
            print("[backfill] committed")

    duration_ms = int((time.monotonic() - start_wall) * 1000)
    print(
        f"\n[backfill] done in {duration_ms}ms -- "
        f"computed={computed_count} unavailable={unavailable_count} failed={failed_count} "
        f"total={len(filings)}"
    )
    if dry_run:
        print("[backfill] DRY RUN: no rows written")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backfill filing_reactions for SEC EDGAR filings")
    parser.add_argument(
        "--limit",
        type=int,
        default=5000,
        help="Maximum number of filings to process (default: 5000)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Compute but do not write to DB",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    asyncio.run(_run_backfill(limit=args.limit, dry_run=args.dry_run))
