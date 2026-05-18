"""KAP archive scraper used by one-off historical backfill scripts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import httpx

from app.db.repositories.kap import KapNotificationRepository
from app.exceptions import UpstreamError
from app.services.kap_scraper import KAP_BASE_URL, USER_AGENT, KapScraper, ParsedNotification

ARCHIVE_PATH: str = "/tr/bildirim-sorgu"
HTTP_TIMEOUT_SECONDS: float = 15.0


@dataclass(frozen=True)
class ArchiveFetchRequest:
    """One KAP archive query window."""

    ticker: str
    day: date


class KapArchiveScraper:
    """Fetch and parse historical KAP search results.

    The archive page is SSR/JS heavy, so this class deliberately keeps the
    parser fixture-friendly and reuses the known KAP table parser. Live KAP
    selector drift should be handled here without touching the polling scraper.
    """

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        notification_repo: KapNotificationRepository,
    ) -> None:
        self._client = http_client
        self._notification_repo = notification_repo

    async def fetch_day(self, ticker: str, day: date, limit: int = 500) -> list[ParsedNotification]:
        """Fetch one ticker/day slice from the archive search page."""
        request = ArchiveFetchRequest(ticker=ticker.upper(), day=day)
        response = await self._client.get(
            f"{KAP_BASE_URL}{ARCHIVE_PATH}",
            params={
                "disclosureClass": "ALL",
                "stockCode": request.ticker,
                "fromDate": request.day.strftime("%d.%m.%Y"),
                "toDate": request.day.strftime("%d.%m.%Y"),
            },
            headers={"User-Agent": USER_AGENT},
            timeout=HTTP_TIMEOUT_SECONDS,
            follow_redirects=False,
        )
        try:
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"KAP archive fetch failed for {ticker} on {day}: {exc}") from exc

        parser = KapScraper(self._client, self._notification_repo)
        return await parser.parse_notification_list(response.text, limit=limit)
