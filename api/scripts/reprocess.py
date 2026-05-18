"""Reset KAP notifications for AI reprocessing.

Examples:
    python scripts/reprocess.py --id 12345
    python scripts/reprocess.py --status failed --limit 100
    python scripts/reprocess.py --ticker AKBNK --status failed
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

from app.db.repositories.kap import KapEnrichmentRepository, KapNotificationRepository
from app.db.session import AsyncSessionFactory
from app.utils.logging import configure_logging, get_logger

logger = get_logger(__name__)
MAX_REPROCESS_LIMIT = 500


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for reprocessing."""
    parser = argparse.ArgumentParser(description="Reset KAP notifications for AI reprocessing.")
    parser.add_argument("--id", dest="notification_id", type=int, help="Internal notification id")
    parser.add_argument("--status", choices=["pending", "processing", "done", "failed"])
    parser.add_argument("--ticker", type=str, help="Optional ticker filter")
    parser.add_argument("--limit", type=int, default=100, help="Maximum rows to reset")
    args = parser.parse_args(argv)
    if args.notification_id is None and args.status is None:
        parser.error("Either --id or --status is required.")
    if args.limit <= 0:
        parser.error("--limit must be positive.")
    if args.limit > MAX_REPROCESS_LIMIT:
        parser.error(f"--limit must be <= {MAX_REPROCESS_LIMIT}.")
    return args


async def reprocess_notifications(args: argparse.Namespace) -> int:
    """Reset matching notifications and delete existing enrichment rows."""
    async with AsyncSessionFactory() as session:
        notification_repo = KapNotificationRepository(session)
        enrichment_repo = KapEnrichmentRepository(session)
        rows = await notification_repo.list_for_reprocess(
            notification_id=args.notification_id,
            status=args.status,
            ticker=args.ticker.upper() if args.ticker else None,
            limit=args.limit,
        )
        ids = [row.id for row in rows]
        for notification_id in ids:
            await enrichment_repo.delete_by_notification_id(notification_id)
        await notification_repo.reset_for_reprocess(ids)
        await session.commit()

    logger.info("kap_notifications_reprocess_reset", count=len(ids), notification_ids=ids)
    return len(ids)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    configure_logging(json_logs=False, log_level="INFO")
    args = parse_args(argv)
    return asyncio.run(reprocess_notifications(args))


if __name__ == "__main__":
    raise SystemExit(main())
