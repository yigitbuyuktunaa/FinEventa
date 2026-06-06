"""Standalone KAP scraper polling worker.

Runs as a long-lived process that polls enabled source adapters every
INTERVAL_SECONDS seconds. Each iteration opens its own DB session, commits on
success, and rolls back on failure -- so a single bad run does not poison the
next one.

When no adapters are enabled (all flags off) the worker idles and logs
scraper_worker_idle each iteration so the process stays alive.

Usage:
    python -m app.workers.scraper_worker               # default 30s interval
    python -m app.workers.scraper_worker --interval 60
    python -m app.workers.scraper_worker --interval 5 --max-iterations 3  # test mode

Environment:
    DATABASE_URL              required async PostgreSQL DSN
    DATABASE_URL_SYNC         optional; only needed by Alembic, not this worker
    REDIS_URL                 required (used by other workers; imported via session.py)
    APP_SECRET_KEY            required (via Settings validation)
    KAP_FIXTURE_MODE          set to "1" to force fixture mode (reads from
                              api/tests/fixtures/ instead of hitting KAP)
    KAP_SCRAPING_ENABLED      set to "true" to enable the KAP source adapter
    SEC_EDGAR_ENABLED         reserved; adapter ships in Sprint 3 PR-6
    TCMB_EVDS_ENABLED         reserved; adapter ships in Sprint 3 PR-7
    TUIK_ENABLED              reserved; adapter ships in Sprint 3 PR-8
"""

import argparse
import asyncio
import os
import sys
from pathlib import Path

import httpx

from app.config import get_settings
from app.db.repositories.kap import KapNotificationRepository
from app.db.session import AsyncSessionFactory
from app.services.sources.registry import get_registry
from app.services.stream_publisher import publish_new_filings_via_new_client
from app.utils.logging import configure_logging, get_logger

# Default polling interval in seconds
DEFAULT_INTERVAL_SECONDS: int = 30

# Path to the fixture directory; used when KAP_FIXTURE_MODE env var is set.
_FIXTURE_DIR: Path = Path(__file__).parent.parent.parent / "tests" / "fixtures"


def _resolve_fixture_dir() -> Path | None:
    """Return the fixture directory when KAP_FIXTURE_MODE=1, else None."""
    if os.environ.get("KAP_FIXTURE_MODE", "").strip() == "1":
        return _FIXTURE_DIR
    return None


async def run_polling_loop(
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
    max_iterations: int | None = None,
) -> None:
    """Poll enabled source adapters in a loop, committing each successful run.

    Args:
        interval_seconds: Seconds to sleep between polling iterations.
        max_iterations:   Stop after this many iterations (None = run forever).
                          Useful for smoke tests.
    """
    logger = get_logger("scraper_worker")
    fixture_dir = _resolve_fixture_dir()
    if fixture_dir is not None:
        logger.info("scraper_worker_fixture_mode", fixture_dir=str(fixture_dir))

    iteration = 0

    async with httpx.AsyncClient() as client:
        while max_iterations is None or iteration < max_iterations:
            iteration += 1
            logger.info("scraper_worker_iteration_start", iteration=iteration)

            async with AsyncSessionFactory() as session:
                registry = get_registry(
                    settings=get_settings(),
                    http_client=client,
                    session=session,
                    fixture_dir=fixture_dir,
                )

                active_adapters = registry.enabled_adapters()

                if not active_adapters:
                    logger.info(
                        "scraper_worker_idle",
                        iteration=iteration,
                        reason="no enabled source adapters",
                    )
                else:
                    for adapter in active_adapters:
                        try:
                            filings = await adapter.fetch_latest(limit=50)
                            repo = KapNotificationRepository(session)
                            result = await adapter.persist_batch(filings, repo)
                            await session.commit()
                            logger.info(
                                "source_adapter_run_completed",
                                iteration=iteration,
                                source=result.source,
                                fetched=result.fetched,
                                inserted=result.inserted,
                                updated=result.updated,
                                failed=result.failed,
                                duration_ms=result.duration_ms,
                            )
                            # Publish after commit so consumers see committed rows.
                            # Redis errors never disrupt the polling loop (helper swallows them).
                            await publish_new_filings_via_new_client(
                                result.inserted_filings, get_settings()
                            )
                        except Exception as exc:
                            await session.rollback()
                            logger.error(
                                "source_adapter_run_failed",
                                iteration=iteration,
                                source=adapter.name,
                                error=str(exc),
                                exc_info=True,
                            )

            if max_iterations is not None and iteration >= max_iterations:
                break

            logger.info(
                "scraper_worker_sleeping",
                seconds=interval_seconds,
                next_iteration=iteration + 1,
            )
            await asyncio.sleep(interval_seconds)

    logger.info("scraper_worker_stopped", total_iterations=iteration)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="FinEventa scraper polling worker",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=DEFAULT_INTERVAL_SECONDS,
        help=f"Polling interval in seconds (default: {DEFAULT_INTERVAL_SECONDS})",
    )
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=None,
        metavar="N",
        help="Stop after N iterations (default: run forever)",
    )
    return parser.parse_args()


if __name__ == "__main__":
    configure_logging(json_logs=False)
    args = _parse_args()
    try:
        asyncio.run(
            run_polling_loop(
                interval_seconds=args.interval,
                max_iterations=args.max_iterations,
            )
        )
    except KeyboardInterrupt:
        sys.exit(0)
