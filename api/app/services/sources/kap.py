"""KAP source adapter.

Wraps KapScraper to conform to the SourceAdapter interface.
KapScraper's internal run_once() and upsert_batch() are not used here;
those are the legacy worker path. This adapter only calls fetch_latest()
and parse_notification_list() to produce ParsedFiling objects.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

import httpx

from app.db.repositories.kap import KapNotificationRepository
from app.services.kap_scraper import KapScraper
from app.services.sources.base import ParsedFiling, SourceAdapter


class KapAdapter(SourceAdapter):
    """Source adapter wrapping the existing KapScraper.

    Maps KapScraper's ParsedNotification -> ParsedFiling so the registry
    persistence path is source-agnostic. KapScraper internals are untouched.
    """

    name: ClassVar[str] = "kap"

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        notification_repo: KapNotificationRepository,
        fixture_dir: Path | None = None,
    ) -> None:
        self._scraper = KapScraper(http_client, notification_repo, fixture_dir=fixture_dir)

    async def fetch_latest(self, limit: int = 50) -> list[ParsedFiling]:
        """Fetch and parse KAP notifications, returning them as ParsedFiling objects.

        Delegates to KapScraper for HTTP + parsing. Does NOT persist.
        """
        raw = await self._scraper.fetch_latest()
        notifications = await self._scraper.parse_notification_list(raw, limit)

        filings: list[ParsedFiling] = []
        for notification in notifications:
            filings.append(
                ParsedFiling(
                    source="kap",
                    external_id=notification.kap_id,
                    ticker=notification.ticker,
                    subject=notification.subject,
                    content=notification.content,
                    raw_html=notification.raw_html,
                    published_at=notification.published_at,
                    filing_type=None,
                    pdf_urls=list(notification.pdf_urls),
                )
            )

        return filings
