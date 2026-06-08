"""Runbook: backfill filing_extractions for all enriched filings.

Computes AI-extracted facts for every kap_notification with
enrichment_status='done' that does not yet have a filing_extractions row.
Unlike the beat worker (which only processes new filings), this script is
intended for one-time or recovery runs.

Usage:
    cd api/
    python scripts/backfill_extractions.py [--limit N] [--dry-run]

Requires the same environment variables as the API:
    DATABASE_URL=postgresql+asyncpg://...
    APP_SECRET_KEY=...
    REDIS_URL=redis://...
    ANTHROPIC_API_KEY=...   (required unless --dry-run)
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

# Make the `app` package importable when run as `python scripts/backfill_extractions.py`
# from the api/ directory without an editable install.
_API_ROOT = Path(__file__).resolve().parent.parent
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.config import get_settings  # noqa: E402
from app.db.repositories.extractions import FilingExtractionRepository  # noqa: E402
from app.db.repositories.kap import KapEnrichmentRepository  # noqa: E402
from app.db.session import AsyncSessionFactory  # noqa: E402
from app.schemas.extractions import select_extraction_type  # noqa: E402
from app.services.ai_enricher import build_enricher_from_settings  # noqa: E402


async def _run_backfill(limit: int, dry_run: bool) -> None:
    settings = get_settings()
    start_wall = time.monotonic()

    print(f"[backfill_extractions] fetching pending filings (limit={limit})")

    async with AsyncSessionFactory() as session:
        extraction_repo = FilingExtractionRepository(session)
        filings = await extraction_repo.list_pending(limit=limit)

    print(f"[backfill_extractions] {len(filings)} filings to process")
    if not filings:
        print("[backfill_extractions] nothing to do")
        return

    enricher = build_enricher_from_settings()
    computed_count = 0
    not_applicable_count = 0
    unavailable_count = 0
    failed_count = 0

    async with AsyncSessionFactory() as session:
        extraction_repo = FilingExtractionRepository(session)
        enrichment_repo = KapEnrichmentRepository(session)

        for i, filing in enumerate(filings, start=1):
            try:
                enrichment_row = await enrichment_repo.get_by_notification_id(filing.id)
                if enrichment_row is None:
                    print(
                        f"  [{i}/{len(filings)}] {filing.id} -> SKIP (no enrichment row)",
                        file=sys.stderr,
                    )
                    failed_count += 1
                    continue

                extraction_type = select_extraction_type(
                    enrichment_row.category,
                    enrichment_row.event_subtype,
                )

                if dry_run:
                    status_label = "not_applicable" if extraction_type is None else extraction_type
                    print(
                        f"  [{i}/{len(filings)}] {filing.id} "
                        f"category={enrichment_row.category} "
                        f"event_subtype={enrichment_row.event_subtype} "
                        f"-> {status_label}"
                    )
                    if extraction_type is None:
                        not_applicable_count += 1
                    else:
                        computed_count += 1
                    continue

                now_utc = datetime.now(UTC)

                if extraction_type is None:
                    await extraction_repo.upsert(
                        notification_id=filing.id,
                        status="not_applicable",
                        computed_at=now_utc,
                    )
                    not_applicable_count += 1
                    print(
                        f"  [{i}/{len(filings)}] {filing.id} "
                        f"category={enrichment_row.category} -> not_applicable"
                    )
                else:
                    input_text: str = (filing.content or filing.subject or "").strip()
                    result = await enricher.extract(input_text, extraction_type=extraction_type)

                    max_chars = settings.EXTRACTION_EVIDENCE_MAX_CHARS
                    # Cast to dict[str, object] to match the upsert signature (invariant dict).
                    truncated_evidence: dict[str, object] = {
                        k: v[:max_chars] for k, v in result.evidence.items()
                    }

                    await extraction_repo.upsert(
                        notification_id=filing.id,
                        status="computed",
                        extraction_type=result.extraction_type,
                        fields=result.fields,
                        evidence=truncated_evidence,
                        schema_version=result.schema_version,
                        confidence_score=result.confidence,
                        ai_model=result.model,
                        ai_cost_usd=result.cost_usd,
                        prompt_version=result.prompt_version,
                        input_tokens=result.tokens_input,
                        output_tokens=result.tokens_output,
                        latency_ms=result.latency_ms,
                        computed_at=now_utc,
                    )
                    computed_count += 1
                    print(
                        f"  [{i}/{len(filings)}] {filing.id} "
                        f"-> {extraction_type} confidence={result.confidence:.2f}"
                    )

            except Exception as exc:
                failed_count += 1
                print(
                    f"  [{i}/{len(filings)}] {filing.id} -> FAILED: {type(exc).__name__}: {exc}",
                    file=sys.stderr,
                )
                with contextlib.suppress(Exception):
                    await session.rollback()
                try:
                    await extraction_repo.upsert(
                        notification_id=filing.id,
                        status="unavailable",
                        unavailable_reason=type(exc).__name__,
                        computed_at=datetime.now(UTC),
                    )
                    unavailable_count += 1
                except Exception:
                    pass

        if not dry_run:
            await session.commit()
            print("[backfill_extractions] committed")

    duration_ms = int((time.monotonic() - start_wall) * 1000)
    print(
        f"\n[backfill_extractions] done in {duration_ms}ms -- "
        f"computed={computed_count} "
        f"not_applicable={not_applicable_count} "
        f"unavailable={unavailable_count} "
        f"failed={failed_count} "
        f"total={len(filings)}"
    )
    if dry_run:
        print("[backfill_extractions] DRY RUN: no rows written")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backfill filing_extractions for enriched filings")
    parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Maximum number of filings to process (default: 100)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Print what would be extracted without AI calls or DB writes",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    asyncio.run(_run_backfill(limit=args.limit, dry_run=args.dry_run))
