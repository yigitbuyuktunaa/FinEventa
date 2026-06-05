"""Standalone live check for the KAP scraper (run from a residential/Turkish IP).

Usage: python scripts/verify_kap.py
Hits the real KAP JSON API via the production scraper path (curl_cffi Chrome
impersonation) and prints the first few parsed disclosures. Prints a clear
diagnostic on timeout/WAF block.
"""

import asyncio
import sys

import httpx
from curl_cffi.requests.errors import RequestsError

from app.exceptions import UpstreamError
from app.services.kap_scraper import KapScraper

_FETCH_LIMIT = 5


async def main() -> None:
    # fixture_dir=None puts the scraper in production mode.
    # http_client is kept for interface compatibility; live fetch uses curl_cffi.
    client = httpx.AsyncClient()
    try:
        scraper = KapScraper(http_client=client, notification_repo=None, fixture_dir=None)  # type: ignore[arg-type]
        print("Fetching KAP disclosures via curl_cffi Chrome impersonation...")
        raw = await scraper.fetch_latest()
        notifications = await scraper.parse_notification_list(raw, limit=_FETCH_LIMIT)

        print(f"\nFetched {len(raw)} raw items, parsed first {len(notifications)}:\n")
        for n in notifications:
            subject_preview = (n.subject or "")[:50]
            print(
                f"  kap_id={n.kap_id}  ticker={n.ticker or '-':10}  "
                f"published_at={n.published_at.isoformat()}  subject={subject_preview!r}"
            )

    except (UpstreamError, RequestsError) as exc:
        print(
            f"\nCould not reach KAP. Are you on a residential/Turkish IP?\nError: {exc}",
            file=sys.stderr,
        )
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001
        print(f"\nUnexpected error: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(2)
    finally:
        await client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
