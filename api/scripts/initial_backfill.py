"""One-off KAP archive backfill for demo data depth.

Examples:
    python scripts/initial_backfill.py --from 2025-11-19 --to 2026-05-19
    python scripts/initial_backfill.py --tickers AKBNK,GARAN --from 2026-05-01 --to 2026-05-02
"""

import argparse
import asyncio
import json
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from app.db.models import Company
from app.db.repositories.kap import KapNotificationRepository
from app.db.session import AsyncSessionFactory
from app.services.kap_archive_scraper import KapArchiveScraper
from app.utils.logging import configure_logging, get_logger

logger = get_logger(__name__)
DEFAULT_CHECKPOINT_PATH = Path(".kap_backfill_checkpoint.json")
MAX_LIMIT_PER_DAY = 1000


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for initial backfill."""
    parser = argparse.ArgumentParser(description="Backfill KAP archive notifications.")
    parser.add_argument("--tickers", help="Comma-separated ticker override")
    parser.add_argument("--from", dest="from_date", required=True, type=date.fromisoformat)
    parser.add_argument("--to", dest="to_date", required=True, type=date.fromisoformat)
    parser.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT_PATH)
    parser.add_argument("--throttle-seconds", type=float, default=1.0)
    parser.add_argument("--limit-per-day", type=int, default=500)
    args = parser.parse_args(argv)
    if args.from_date > args.to_date:
        parser.error("--from must be earlier than or equal to --to.")
    if args.throttle_seconds < 0:
        parser.error("--throttle-seconds must be non-negative.")
    if args.limit_per_day <= 0:
        parser.error("--limit-per-day must be positive.")
    if args.limit_per_day > MAX_LIMIT_PER_DAY:
        parser.error(f"--limit-per-day must be <= {MAX_LIMIT_PER_DAY}.")
    return args


def _date_range(start: date, end: date) -> list[date]:
    days: list[date] = []
    current = start
    while current <= end:
        days.append(current)
        current += timedelta(days=1)
    return days


def _load_checkpoint(path: Path) -> set[str]:
    if not path.exists():
        return set()
    data: Any = json.loads(path.read_text(encoding="utf-8"))
    completed = data.get("completed", []) if isinstance(data, dict) else []
    return {str(item) for item in completed}


def _save_checkpoint(path: Path, completed: set[str]) -> None:
    payload = {"completed": sorted(completed)}
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


async def _load_bist30_tickers() -> list[str]:
    async with AsyncSessionFactory() as session:
        result = await session.execute(
            select(Company.ticker)
            .where(Company.market.ilike("%BIST 30%"))
            .order_by(Company.ticker.asc())
        )
        return [str(ticker) for ticker in result.scalars().all()]


async def run_backfill(args: argparse.Namespace) -> int:
    """Run the resumable archive backfill.

    Each ticker/day slice is wrapped in try/except so a single fetch failure
    does not kill the whole script. Failed slices are logged and stay out of
    the checkpoint, so a re-run will retry them.
    """
    tickers = (
        [ticker.strip().upper() for ticker in args.tickers.split(",") if ticker.strip()]
        if args.tickers
        else await _load_bist30_tickers()
    )
    if not tickers:
        raise RuntimeError("No tickers found. Pass --tickers or seed companies.market='BIST 30'.")

    completed = _load_checkpoint(args.checkpoint)
    total_upserts = 0
    total_failures = 0
    async with httpx.AsyncClient() as client, AsyncSessionFactory() as session:
        repo = KapNotificationRepository(session)
        scraper = KapArchiveScraper(client, repo)
        for ticker_index, ticker in enumerate(tickers):
            # Throttle between ticker transitions too -- otherwise the first
            # request of each new ticker fires without delay (30 BIST-30
            # tickers would create 30 instant-fire ticker-boundary requests).
            if ticker_index > 0:
                await asyncio.sleep(args.throttle_seconds)
            for day in _date_range(args.from_date, args.to_date):
                checkpoint_key = f"{ticker}:{day.isoformat()}"
                if checkpoint_key in completed:
                    continue

                try:
                    notifications = await scraper.fetch_day(
                        ticker=ticker,
                        day=day,
                        limit=args.limit_per_day,
                    )
                    for notification in notifications:
                        await repo.upsert(
                            kap_id=notification.kap_id,
                            ticker=notification.ticker,
                            subject=notification.subject,
                            content=notification.content,
                            raw_html=notification.raw_html,
                            pdf_urls=notification.pdf_urls,
                            published_at=notification.published_at,
                        )
                    await session.commit()
                except Exception as exc:
                    # Rollback the in-flight transaction so the next slice
                    # starts on a clean session, then log and continue.
                    # Log only the exception class -- str(exc) may embed
                    # HTML fragments or response headers from httpx errors.
                    await session.rollback()
                    total_failures += 1
                    logger.warning(
                        "kap_backfill_day_failed",
                        ticker=ticker,
                        day=day.isoformat(),
                        error_type=type(exc).__name__,
                    )
                    await asyncio.sleep(args.throttle_seconds)
                    continue

                completed.add(checkpoint_key)
                _save_checkpoint(args.checkpoint, completed)
                total_upserts += len(notifications)
                logger.info(
                    "kap_backfill_day_completed",
                    ticker=ticker,
                    day=day.isoformat(),
                    notifications=len(notifications),
                )
                await asyncio.sleep(args.throttle_seconds)

    logger.info(
        "kap_backfill_completed",
        tickers=tickers,
        upserts=total_upserts,
        failed_slices=total_failures,
    )
    return total_upserts


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    configure_logging(json_logs=False, log_level="INFO")
    args = parse_args(argv)
    return asyncio.run(run_backfill(args))


if __name__ == "__main__":
    raise SystemExit(main())
