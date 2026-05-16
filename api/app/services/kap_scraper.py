"""KAP (Kamuyu Aydinlatma Platformu) scraper service.

Fetches disclosure notifications from KAP's home page (https://www.kap.org.tr/tr),
which SSR-renders today's notifications in an HTML table during Turkish market hours.

Two operating modes:
  - Production mode: live HTTP fetch from KAP (enabled when fixture_dir is None).
  - Fixture mode:    reads from a local HTML or JSON file in fixture_dir (CI-safe).

The env var KAP_FIXTURE_MODE=1 forces fixture mode at the session factory level;
the service itself is mode-agnostic and only cares about fixture_dir.
"""

import asyncio
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup, Tag

from app.db.repositories.kap import KapNotificationRepository
from app.exceptions import UpstreamError
from app.utils.logging import get_logger

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

KAP_BASE_URL: str = "https://www.kap.org.tr"
KAP_HOME_PATH: str = "/tr"

# The home page table columns (0-indexed, excluding the checkbox column):
# 0: checkbox, 1: #, 2: Tarih, 3: Kod, 4: Sirket, 5: Tip, 6: Konu, 7: Ozet Bilgi,
# 8: Ilgili Sirketler, 9: Yil, 10: Periyot, 11: Islemler
COL_DATE = 2
COL_TICKER = 3
COL_SUBJECT = 6
COL_SUMMARY = 7

HTTP_TIMEOUT_SECONDS: float = 10.0
RETRY_COUNT: int = 3
RETRY_BACKOFF_BASE: float = 1.0  # seconds; doubles each attempt

FIXTURE_HTML_NAME: str = "kap_sample_list.html"
FIXTURE_JSON_NAME: str = "kap_sample_list.json"

# Marker in the empty-state tbody row returned by KAP when no disclosures exist.
EMPTY_TABLE_MARKER: str = "Bildirim bulunamadi"

USER_AGENT: str = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


# --------------------------------------------------------------------------- #
# Domain models
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ParsedNotification:
    """A single KAP notification extracted from the HTML table."""

    kap_id: str
    ticker: str | None
    subject: str | None
    content: str | None
    raw_html: str | None
    pdf_urls: list[str]
    published_at: datetime  # timezone-aware UTC


@dataclass
class ScraperRunResult:
    """Summary statistics from a single polling iteration."""

    fetched: int
    inserted: int
    updated: int
    failed: int
    duration_ms: int


# --------------------------------------------------------------------------- #
# Scraper
# --------------------------------------------------------------------------- #


class KapScraper:
    """Fetches, parses, and upserts KAP disclosure notifications."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        notification_repo: KapNotificationRepository,
        fixture_dir: Path | None = None,
    ) -> None:
        """
        Args:
            http_client:       Shared async httpx client (caller owns lifecycle).
            notification_repo: Repository for kap_notifications table.
            fixture_dir:       If set, read from local fixture files instead of
                               hitting KAP. Set to None for production mode.
        """
        self._client = http_client
        self._repo = notification_repo
        self._fixture_dir = fixture_dir
        self._logger = get_logger(__name__)

    # ---------------------------------------------------------------------- #
    # Public interface
    # ---------------------------------------------------------------------- #

    async def fetch_latest(self) -> str | dict[str, Any]:
        """Return raw KAP response (HTML string or parsed JSON dict).

        In fixture mode reads from disk.  In production mode fetches the KAP
        home page which SSR-renders today's notifications in a table.

        The caller should not assume which type is returned; pass the result
        directly to parse_notification_list().

        Returns:
            HTML string from the page or a dict if fixture is JSON.
        """
        if self._fixture_dir is not None:
            return self._load_fixture()

        url = f"{KAP_BASE_URL}{KAP_HOME_PATH}"
        response = await self._fetch_with_retry(url)
        return response.text

    async def parse_notification_list(
        self,
        raw: str | dict[str, Any],
        limit: int = 50,
    ) -> list[ParsedNotification]:
        """Convert a raw KAP response into a list of ParsedNotification objects.

        Handles both HTML (production + HTML fixture) and dict (JSON fixture).

        Args:
            raw:   The value returned by fetch_latest().
            limit: Maximum number of parsed notifications to return.

        Returns:
            List of parsed notifications; empty list when the table has no rows.
        """
        if isinstance(raw, dict):
            return self._parse_json_fixture(raw, limit)
        return self._parse_html(raw, limit)

    async def upsert_batch(
        self,
        notifications: list[ParsedNotification],
    ) -> ScraperRunResult:
        """Persist parsed notifications via idempotent upsert.

        Counts inserts vs updates by checking whether the kap_id already
        exists before upserting.  On per-row failure the row is skipped and
        counted in failed; the batch continues.

        The caller must commit the session after this method returns.

        Args:
            notifications: Parsed notifications from parse_notification_list().

        Returns:
            ScraperRunResult with per-category counts (duration_ms is 0 here;
            run_once() fills it in for the full cycle time).
        """
        inserted = 0
        updated = 0
        failed = 0

        for notification in notifications:
            try:
                existing = await self._repo.get_by_kap_id(notification.kap_id)
                await self._repo.upsert(
                    kap_id=notification.kap_id,
                    ticker=notification.ticker,
                    subject=notification.subject,
                    content=notification.content,
                    raw_html=notification.raw_html,
                    pdf_urls=notification.pdf_urls,
                    published_at=notification.published_at,
                )
                if existing is None:
                    inserted += 1
                else:
                    updated += 1
            except Exception as exc:
                failed += 1
                self._logger.error(
                    "kap_upsert_row_failed",
                    kap_id=notification.kap_id,
                    error=str(exc),
                    exc_info=True,
                )

        return ScraperRunResult(
            fetched=len(notifications),
            inserted=inserted,
            updated=updated,
            failed=failed,
            duration_ms=0,
        )

    async def run_once(self, limit: int = 50) -> ScraperRunResult:
        """Execute a single polling iteration: fetch, parse, upsert.

        Caller must commit the session after this returns successfully.

        Args:
            limit: Maximum notifications to process in this run.

        Returns:
            ScraperRunResult with fetched/inserted/updated/failed counts and
            total wall-clock duration in milliseconds.

        Raises:
            UpstreamError: When KAP is unreachable after all retries.
        """
        start_ms = int(time.monotonic() * 1000)
        self._logger.info("kap_scraper_run_started", limit=limit)

        raw = await self.fetch_latest()
        notifications = await self.parse_notification_list(raw, limit)

        result = await self.upsert_batch(notifications)
        result.duration_ms = int(time.monotonic() * 1000) - start_ms

        self._logger.info(
            "kap_scraper_run_finished",
            fetched=result.fetched,
            inserted=result.inserted,
            updated=result.updated,
            failed=result.failed,
            duration_ms=result.duration_ms,
        )
        return result

    # ---------------------------------------------------------------------- #
    # Internal helpers
    # ---------------------------------------------------------------------- #

    async def _fetch_with_retry(self, url: str) -> httpx.Response:
        """GET url with exponential backoff on network/HTTP errors.

        Retries on httpx.HTTPError and httpx.TimeoutException only.
        Other exceptions propagate immediately.

        Args:
            url: Absolute URL to fetch.

        Returns:
            Successful httpx.Response.

        Raises:
            UpstreamError: After RETRY_COUNT exhausted retries.
        """
        last_exc: Exception | None = None
        for attempt in range(RETRY_COUNT):
            try:
                response = await self._client.get(
                    url,
                    timeout=HTTP_TIMEOUT_SECONDS,
                    headers={"User-Agent": USER_AGENT},
                    follow_redirects=True,
                )
                response.raise_for_status()
                return response
            except (httpx.HTTPError, httpx.TimeoutException) as exc:
                last_exc = exc
                if attempt == RETRY_COUNT - 1:
                    break
                backoff = RETRY_BACKOFF_BASE * (2**attempt)
                self._logger.warning(
                    "kap_fetch_retry",
                    attempt=attempt,
                    backoff_seconds=backoff,
                    error=str(exc),
                    url=url,
                )
                await asyncio.sleep(backoff)

        raise UpstreamError(f"KAP fetch failed after {RETRY_COUNT} attempts: {last_exc}")

    def _load_fixture(self) -> str | dict[str, Any]:
        """Read a fixture file from fixture_dir.

        Prefers JSON over HTML if both exist.

        Returns:
            Parsed dict for JSON fixtures, raw HTML string for HTML fixtures.

        Raises:
            FileNotFoundError: When neither fixture file exists in fixture_dir.
        """
        assert self._fixture_dir is not None  # guarded by caller

        json_path = self._fixture_dir / FIXTURE_JSON_NAME
        html_path = self._fixture_dir / FIXTURE_HTML_NAME

        if json_path.exists():
            import json

            with json_path.open(encoding="utf-8") as fh:
                data: dict[str, Any] = json.load(fh)
                return data

        if html_path.exists():
            return html_path.read_text(encoding="utf-8")

        raise FileNotFoundError(
            f"No fixture file found in {self._fixture_dir}. "
            f"Expected {FIXTURE_HTML_NAME} or {FIXTURE_JSON_NAME}."
        )

    def _parse_html(self, html: str, limit: int) -> list[ParsedNotification]:
        """Parse KAP home page HTML to extract disclosure notifications.

        Looks for the first <table> with the known header structure (columns:
        Tarih, Kod, Konu, Ozet Bilgi).  Skips empty-state rows.

        Args:
            html:  Full HTML of https://www.kap.org.tr/tr.
            limit: Maximum rows to return.

        Returns:
            List of ParsedNotification; may be empty if no disclosures today.
        """
        soup = BeautifulSoup(html, "html.parser")
        table = self._find_disclosure_table(soup)
        if table is None:
            self._logger.info("kap_parse_no_table_found")
            return []

        tbody = table.find("tbody")
        if tbody is None or not isinstance(tbody, Tag):
            return []

        rows = tbody.find_all("tr")
        results: list[ParsedNotification] = []

        for row in rows:
            if not isinstance(row, Tag):
                continue
            cells = row.find_all("td")
            # Skip empty-state row ("Bildirim bulunamadi.")
            if len(cells) <= 1:
                continue
            raw_text = row.get_text(" ", strip=True)
            normalized = raw_text.replace("ı", "i").lower()  # normalize Turkish 'i'
            if EMPTY_TABLE_MARKER.lower() in normalized:
                continue

            parsed = self._parse_row(row, cells)
            if parsed is not None:
                results.append(parsed)
                if len(results) >= limit:
                    break

        self._logger.info("kap_parse_html_done", rows_parsed=len(results))
        return results

    def _find_disclosure_table(self, soup: BeautifulSoup) -> Tag | None:
        """Return the first table that contains the KAP notification columns.

        Identifies the table by looking for the "Tarih" and "Kod" header cells.
        This guards against accidentally picking up unrelated tables (e.g. the
        calendar table on the same page).

        Args:
            soup: Parsed BeautifulSoup of the full page.

        Returns:
            The matching Tag, or None if not found.
        """
        for table in soup.find_all("table"):
            if not isinstance(table, Tag):
                continue
            thead = table.find("thead")
            if thead is None:
                continue
            header_text = thead.get_text(" ", strip=True)
            if "Tarih" in header_text and "Kod" in header_text and "Konu" in header_text:
                return table
        return None

    def _parse_row(self, row: Tag, cells: list[Tag]) -> ParsedNotification | None:
        """Extract a single ParsedNotification from a table <tr> element.

        Column layout (0-indexed):
          0  checkbox
          1  row number (#)
          2  Tarih (date + time, e.g. "12.05.2026 09:45:32")
          3  Kod (ticker, e.g. "AKBNK")
          4  Sirket (company name)
          5  Tip (type)
          6  Konu (subject)
          7  Ozet Bilgi (summary text)
          8  Ilgili Sirketler (related companies)
          9  Yil (year)
          10 Periyot (period)
          11 Islemler (action links, including detail page link)

        The notification kap_id is parsed from the detail link href:
          /tr/Bildirim/736584 -> kap_id = "736584"

        Args:
            row:   The <tr> Tag.
            cells: Pre-fetched list of <td> Tags for this row.

        Returns:
            ParsedNotification, or None if required fields are missing/malformed.
        """
        if len(cells) < 8:
            return None

        # Extract kap_id from the detail link in any cell
        kap_id = self._extract_kap_id(row)
        if kap_id is None:
            return None

        date_str = cells[COL_DATE].get_text(" ", strip=True) if len(cells) > COL_DATE else ""
        published_at = self._parse_date(date_str)
        if published_at is None:
            self._logger.warning("kap_parse_invalid_date", date_str=date_str, kap_id=kap_id)
            return None

        ticker_raw = cells[COL_TICKER].get_text(strip=True) if len(cells) > COL_TICKER else ""
        ticker = ticker_raw.upper().strip() or None

        subject_raw = (
            cells[COL_SUBJECT].get_text(" ", strip=True) if len(cells) > COL_SUBJECT else ""
        )
        subject = subject_raw[:500] or None

        summary_raw = (
            cells[COL_SUMMARY].get_text(" ", strip=True) if len(cells) > COL_SUMMARY else ""
        )
        content = summary_raw or None

        # Collect PDF links from the actions column (last column)
        pdf_urls = self._extract_pdf_urls(row)

        return ParsedNotification(
            kap_id=kap_id,
            ticker=ticker,
            subject=subject,
            content=content,
            raw_html=str(row),
            pdf_urls=pdf_urls,
            published_at=published_at,
        )

    def _extract_kap_id(self, row: Tag) -> str | None:
        """Parse the disclosure ID from the row's detail link href.

        Expected href format: /tr/Bildirim/736584
        Falls back to scanning all anchor hrefs in the row.

        Args:
            row: Table row Tag.

        Returns:
            The numeric string ID, or None if no valid link is found.
        """
        import re

        for anchor in row.find_all("a", href=True):
            href_raw = anchor.get("href")
            if not isinstance(href_raw, str):
                continue
            match = re.search(r"/Bildirim/(\d+)", href_raw, re.IGNORECASE)
            if match:
                return match.group(1)
        return None

    def _extract_pdf_urls(self, row: Tag) -> list[str]:
        """Collect absolute PDF URLs from any anchor in the row.

        Args:
            row: Table row Tag.

        Returns:
            List of absolute PDF URL strings; may be empty.
        """
        pdf_urls: list[str] = []
        for anchor in row.find_all("a", href=True):
            href_raw = anchor.get("href")
            if not isinstance(href_raw, str):
                continue
            if ".pdf" in href_raw.lower():
                if href_raw.startswith("http"):
                    pdf_urls.append(href_raw)
                else:
                    pdf_urls.append(f"{KAP_BASE_URL}{href_raw}")
        return pdf_urls

    def _parse_date(self, date_str: str) -> datetime | None:
        """Parse a KAP date string into a timezone-aware UTC datetime.

        KAP dates are in Turkey/Istanbul time (UTC+3).  We store as UTC.

        Accepted formats (KAP uses DD.MM.YYYY HH:MM:SS):
          "12.05.2026 09:45:32"
          "12.05.2026"  (date only; time defaults to 00:00:00)

        Args:
            date_str: Raw text from the Tarih cell.

        Returns:
            UTC datetime, or None if parsing fails.
        """
        import re
        from zoneinfo import ZoneInfo

        # Collapse multiple spaces
        cleaned = " ".join(date_str.split())

        formats = [
            "%d.%m.%Y %H:%M:%S",
            "%d.%m.%Y %H:%M",
            "%d.%m.%Y",
        ]
        istanbul_tz = ZoneInfo("Europe/Istanbul")

        for fmt in formats:
            try:
                naive = datetime.strptime(cleaned, fmt)
                # Interpret as Istanbul time, convert to UTC
                local_dt = naive.replace(tzinfo=istanbul_tz)
                return local_dt.astimezone(UTC)
            except ValueError:
                continue

        # If none matched, try extracting with regex first
        match = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", cleaned)
        if match:
            try:
                naive = datetime.strptime(match.group(0), "%d.%m.%Y")
                return naive.replace(tzinfo=istanbul_tz).astimezone(UTC)
            except ValueError:
                pass

        return None

    def _parse_json_fixture(
        self,
        data: dict[str, Any],
        limit: int,
    ) -> list[ParsedNotification]:
        """Parse a JSON fixture dict into ParsedNotification objects.

        Expected JSON structure (kap_sample_list.json):
        {
          "notifications": [
            {
              "kap_id": "736584",
              "ticker": "AKBNK",
              "subject": "Finansal Tablolar",
              "content": "Ozet bilgi metni",
              "published_at": "2026-05-09T09:45:32+03:00",
              "pdf_urls": ["https://www.kap.org.tr/...pdf"]
            }
          ]
        }

        Args:
            data:  Parsed JSON dict from the fixture file.
            limit: Maximum number of items to return.

        Returns:
            List of ParsedNotification objects.
        """
        items = data.get("notifications", [])
        results: list[ParsedNotification] = []
        for item in items[:limit]:
            try:
                published_at_raw = item.get("published_at", "")
                published_at = datetime.fromisoformat(published_at_raw)
                if published_at.tzinfo is None:
                    from zoneinfo import ZoneInfo

                    published_at = published_at.replace(tzinfo=ZoneInfo("Europe/Istanbul"))
                published_at = published_at.astimezone(UTC)

                results.append(
                    ParsedNotification(
                        kap_id=str(item["kap_id"]),
                        ticker=item.get("ticker") or None,
                        subject=item.get("subject") or None,
                        content=item.get("content") or None,
                        raw_html=item.get("raw_html") or None,
                        pdf_urls=list(item.get("pdf_urls", [])),
                        published_at=published_at,
                    )
                )
            except (KeyError, ValueError) as exc:
                self._logger.warning(
                    "kap_json_fixture_row_skipped",
                    error=str(exc),
                    item=str(item)[:100],
                )
        return results
