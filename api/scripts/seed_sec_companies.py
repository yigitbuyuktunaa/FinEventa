"""Seed the sec_companies table from SEC company_tickers.json.

Usage:
    cd api && python -m scripts.seed_sec_companies [--limit N] [--fixture-dir PATH]

Options:
    --limit N          Only seed the first N companies (useful for testing).
    --fixture-dir PATH Use local fixture files instead of hitting SEC's servers.
                       Expects company_tickers_sample.json in the given directory.

Fetches ~10K US public companies from SEC and bulk upserts them into
sec_companies via SecCompanyRepository.bulk_upsert().

Run once on first deploy, then rely on the weekly Celery beat task
(app.workers.sec_edgar_worker.refresh_sec_companies) for ongoing refreshes.

Requires:
    DATABASE_URL env var (async DSN: postgresql+asyncpg://...)
    SEC_USER_AGENT env var (format: 'AppName contact@email.com')

Example:
    DATABASE_URL=postgresql+asyncpg://user:pass@localhost/borsadata \\
    SEC_USER_AGENT="FinEventa contact@fineventaapi.com" \\
    python -m scripts.seed_sec_companies

    # Test run with fixture data (no SEC HTTP call):
    python -m scripts.seed_sec_companies --fixture-dir tests/fixtures/sec_edgar --limit 50

Notes:
    - This script is NOT called from CI. It is a runbook-only operation.
    - Full documentation will be added in PR-9 (docs sprint).
    - exchange and sic_code are not populated by this seed (not in company_tickers.json).
      They can be enriched later via fetch_submissions() for individual companies.
"""

from __future__ import annotations

import argparse
import asyncio
import time
from pathlib import Path


async def _run(limit: int | None, fixture_dir: Path | None) -> None:
    import httpx

    from app.config import get_settings
    from app.db.repositories.sec_companies import SecCompanyRepository
    from app.db.session import async_session_factory
    from app.services.sources.sec_edgar import SecEdgarAdapter

    settings = get_settings()

    if not settings.SEC_USER_AGENT and fixture_dir is None:
        print(
            "ERROR: SEC_USER_AGENT env var is required when not using --fixture-dir.\n"
            "Format: 'AppName contact@email.com'\n"
            "Set it in your .env file or as an environment variable."
        )
        raise SystemExit(1)

    user_agent = settings.SEC_USER_AGENT or "FinEventa-seed-script contact@example.com"

    print("Seeding sec_companies table...")
    if fixture_dir is not None:
        print(f"  Fixture mode: {fixture_dir}")
    else:
        print(f"  Fetching from SEC (User-Agent: {user_agent[:40]}...)")

    start = time.monotonic()

    async with httpx.AsyncClient() as http_client, async_session_factory() as session:
        repo = SecCompanyRepository(session)
        adapter = SecEdgarAdapter(
            http_client=http_client,
            company_repo=repo,
            user_agent=user_agent,
            fixture_dir=fixture_dir,
        )

        companies = await adapter.fetch_company_master()
        if limit is not None:
            companies = companies[:limit]

        print(f"  Fetched {len(companies)} companies. Upserting...")
        inserted, updated = await repo.bulk_upsert(companies)
        await session.commit()

    duration_ms = int((time.monotonic() - start) * 1000)
    print(
        f"Done. inserted={inserted}, updated={updated}, "
        f"total={len(companies)}, duration={duration_ms}ms"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Seed sec_companies table from SEC company_tickers.json"
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Only seed the first N companies (useful for testing).",
    )
    parser.add_argument(
        "--fixture-dir",
        type=Path,
        default=None,
        help="Use local fixture files instead of hitting SEC's servers.",
    )
    args = parser.parse_args()
    asyncio.run(_run(limit=args.limit, fixture_dir=args.fixture_dir))


if __name__ == "__main__":
    main()
