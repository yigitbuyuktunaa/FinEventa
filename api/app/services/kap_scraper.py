"""KAP (Kamuyu Aydinlatma Platformu) scraper service.

Fetches disclosure notifications from KAP's JSON API endpoint:
  https://www.kap.org.tr/tr/api/disclosures

Two operating modes:
  - Production mode: live HTTP fetch from KAP's JSON API (fixture_dir is None).
  - Fixture mode:    reads from a local JSON file in fixture_dir (CI-safe).

The env var KAP_FIXTURE_MODE=1 forces fixture mode at the session factory level;
the service itself is mode-agnostic and only cares about fixture_dir.

WAF note: the /api/ path uses Cloudflare WAF with JA3 TLS fingerprint checks.
Plain httpx (OpenSSL) is detected and tarpitted. The live fetch uses curl_cffi
to impersonate Chrome's real TLS fingerprint, bypassing JA3 inspection.
Tests use fixture mode exclusively and never touch the network.
"""

import asyncio
import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from curl_cffi.requests import AsyncSession
from curl_cffi.requests.errors import RequestsError

from app.db.repositories.kap import KapNotificationRepository
from app.exceptions import UpstreamError
from app.utils.logging import get_logger

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

KAP_BASE_URL: str = "https://www.kap.org.tr"
KAP_DISCLOSURES_PATH: str = "/tr/api/disclosures"

HTTP_TIMEOUT_SECONDS: float = 10.0
RETRY_COUNT: int = 3
RETRY_BACKOFF_BASE: float = 1.0  # seconds; doubles each attempt

FIXTURE_JSON_NAME: str = "kap_sample_list.json"

# Maximum ticker length to fit in the model's VARCHAR(10) column.
TICKER_MAX_LEN: int = 10

# Subject field is capped at 500 chars to match DB column size.
SUBJECT_MAX_LEN: int = 500

USER_AGENT: str = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

# Browser-like headers required by KAP's WAF; bare clients are rejected.
_BROWSER_HEADERS: dict[str, str] = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
    "Referer": "https://www.kap.org.tr/tr/bildirim-sorgu",
    "X-Requested-With": "XMLHttpRequest",
}


# --------------------------------------------------------------------------- #
# Domain models
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ParsedNotification:
    """A single KAP notification parsed from the JSON API response."""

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
            http_client:       Kept for interface compatibility with KapAdapter
                               and the source registry; the live fetch path no
                               longer uses it (curl_cffi manages its own session
                               for TLS impersonation). Caller still owns the
                               lifecycle.
            notification_repo: Repository for kap_notifications table.
            fixture_dir:       If set, read from local fixture files instead of
                               hitting KAP. Set to None for production mode.
        """
        # Stored for interface compatibility; live fetch uses curl_cffi instead.
        self._client = http_client
        self._repo = notification_repo
        self._fixture_dir = fixture_dir
        self._logger = get_logger(__name__)

    # ---------------------------------------------------------------------- #
    # Public interface
    # ---------------------------------------------------------------------- #

    async def fetch_latest(self) -> list[Any]:
        """Return the raw KAP API response as a list.

        In fixture mode reads from disk. In production mode calls:
          GET https://www.kap.org.tr/tr/api/disclosures
        with browser-like headers required by the WAF.

        Returns:
            JSON array from the API; each element has a nested 'basic' object.
        """
        if self._fixture_dir is not None:
            return self._load_fixture()

        url = f"{KAP_BASE_URL}{KAP_DISCLOSURES_PATH}"
        response = await self._fetch_with_retry(url)
        data: list[Any] = response.json()
        return data

    async def parse_notification_list(
        self,
        raw: list[Any],
        limit: int = 50,
    ) -> list[ParsedNotification]:
        """Convert a raw KAP API response into ParsedNotification objects.

        Args:
            raw:   The value returned by fetch_latest() -- a list in the real
                   API shape (each element has a 'basic' sub-object).
            limit: Maximum number of parsed notifications to return.

        Returns:
            List of parsed notifications; empty list when the response is empty.
        """
        return self._parse_api_response(raw, limit)

    async def upsert_batch(
        self,
        notifications: list[ParsedNotification],
    ) -> ScraperRunResult:
        """Persist parsed notifications via idempotent upsert.

        Counts inserts vs updates by checking whether the kap_id already
        exists before upserting. On per-row failure the row is skipped and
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

    async def _fetch_with_retry(self, url: str) -> Any:
        """GET url via curl_cffi with Chrome TLS impersonation and exponential backoff.

        Uses a fresh AsyncSession per attempt so that WAF TLS session state does
        not carry over between retries. Retries on RequestsError (covers network
        errors, connection resets, and timeouts from curl_cffi). Other exceptions
        propagate immediately.

        Args:
            url: Absolute URL to fetch.

        Returns:
            Successful curl_cffi Response object (has .json(), .raise_for_status(),
            .status_code, .content, .text).

        Raises:
            UpstreamError: After RETRY_COUNT exhausted retries.
        """
        last_exc: Exception | None = None
        for attempt in range(RETRY_COUNT):
            try:
                # A new AsyncSession per attempt ensures a fresh TLS handshake,
                # which prevents stale session state from poisoning retries.
                async with AsyncSession() as session:
                    response = await session.get(
                        url,
                        headers=_BROWSER_HEADERS,
                        impersonate="chrome",
                        timeout=HTTP_TIMEOUT_SECONDS,
                    )
                response.raise_for_status()
                return response
            except RequestsError as exc:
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

    def _load_fixture(self) -> list[Any]:
        """Read the JSON fixture file from fixture_dir.

        The fixture must be a JSON array in the real KAP API shape
        (list of objects each with a 'basic' sub-object).

        Returns:
            Parsed list from the fixture file.

        Raises:
            FileNotFoundError: When the fixture file does not exist.
        """
        if self._fixture_dir is None:
            raise RuntimeError("_load_fixture called without a fixture_dir set.")

        json_path = self._fixture_dir / FIXTURE_JSON_NAME
        if json_path.exists():
            with json_path.open(encoding="utf-8") as fh:
                data: list[Any] = json.load(fh)
                return data

        raise FileNotFoundError(
            f"No fixture file found in {self._fixture_dir}. Expected {FIXTURE_JSON_NAME}."
        )

    def _parse_api_response(self, data: list[Any], limit: int) -> list[ParsedNotification]:
        """Parse the KAP JSON API response into ParsedNotification objects.

        Each element in the API array has a nested 'basic' object containing
        the disclosure fields. Per-item failures log a warning and continue;
        the batch is never aborted on a single bad row.

        Args:
            data:  The JSON array returned by the /tr/api/disclosures endpoint.
            limit: Maximum number of results to return.

        Returns:
            List of ParsedNotification objects; may be empty.
        """
        results: list[ParsedNotification] = []

        # Iterate the full response and stop once `limit` valid rows are
        # collected. Slicing data[:limit] up front would let skipped rows
        # (missing fields) eat into the limit and silently drop good rows.
        for item in data:
            if len(results) >= limit:
                break

            basic: dict[str, Any] = item.get("basic", {})

            # kap_id is required; skip without it.
            disclosure_index = basic.get("disclosureIndex")
            if disclosure_index is None:
                self._logger.warning(
                    "kap_api_row_skipped",
                    reason="missing disclosureIndex",
                    item_preview=str(item)[:120],
                )
                continue

            kap_id = str(disclosure_index)

            ticker = self._extract_ticker(basic)
            subject = (basic.get("summary") or "")[:SUBJECT_MAX_LEN] or None
            content = basic.get("summary") or None

            published_at = self._parse_date(basic.get("publishDate", ""))
            if published_at is None:
                self._logger.warning(
                    "kap_api_row_skipped",
                    reason="unparseable publishDate",
                    kap_id=kap_id,
                    publish_date=basic.get("publishDate"),
                )
                continue

            results.append(
                ParsedNotification(
                    kap_id=kap_id,
                    ticker=ticker,
                    subject=subject,
                    content=content,
                    raw_html=None,
                    pdf_urls=[],
                    published_at=published_at,
                )
            )

        self._logger.info("kap_parse_api_done", rows_parsed=len(results))
        return results

    def _extract_ticker(self, basic: dict[str, Any]) -> str | None:
        """Extract and normalise the ticker from a 'basic' object.

        Prefers stockCodes; falls back to relatedStocks when stockCodes is
        empty. When the field contains multiple comma-separated codes, only
        the first is taken. Result is upper-cased and capped at TICKER_MAX_LEN.

        Args:
            basic: The 'basic' sub-object from a single API array element.

        Returns:
            Normalised ticker string, or None when both fields are empty.
        """
        raw = basic.get("stockCodes") or basic.get("relatedStocks") or ""
        if not raw or not raw.strip():
            return None
        # Take first token when multiple codes are present ("AKBNK, GARAN").
        first = raw.split(",")[0].strip().upper()
        return first[:TICKER_MAX_LEN] or None

    def _parse_date(self, date_str: str) -> datetime | None:
        """Parse a KAP date string into a timezone-aware UTC datetime.

        KAP dates are in Turkey/Istanbul time (UTC+3). We store as UTC.

        Accepted formats:
          "09.05.2026 09:45:32"    absolute datetime with seconds
          "09.05.2026 09:45"       absolute datetime without seconds
          "09.05.2026"             date only; time defaults to 00:00:00
          "Bugün 10:12"            relative today (also "Bugun" ASCII variant)
          "Bugün 10:12:05"         relative today with seconds
          "Bugün"                  relative today, no time (defaults to 00:00)
          "Dün 10:12"              relative yesterday (also "Dun" ASCII variant)

        Args:
            date_str: Raw publishDate value from the API 'basic' object.

        Returns:
            UTC datetime, or None if parsing fails.
        """
        # Collapse multiple spaces.
        cleaned = " ".join(date_str.split())
        istanbul_tz = ZoneInfo("Europe/Istanbul")

        lower = cleaned.lower()

        # Relative date: "Bugün ..." / "Bugun ..."
        if lower.startswith("bugün") or lower.startswith("bugun"):
            return self._parse_relative_date(cleaned, offset_days=0, tz=istanbul_tz)

        # Relative date: "Dün ..." / "Dun ..."
        if lower.startswith("dün") or lower.startswith("dun"):
            return self._parse_relative_date(cleaned, offset_days=-1, tz=istanbul_tz)

        # Absolute formats (DD.MM.YYYY ...).
        formats = [
            "%d.%m.%Y %H:%M:%S",
            "%d.%m.%Y %H:%M",
            "%d.%m.%Y",
        ]

        for fmt in formats:
            try:
                naive = datetime.strptime(cleaned, fmt)
                return naive.replace(tzinfo=istanbul_tz).astimezone(UTC)
            except ValueError:
                continue

        # Last resort: extract a date with regex and discard the time portion.
        match = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", cleaned)
        if match:
            try:
                naive = datetime.strptime(match.group(0), "%d.%m.%Y")
                return naive.replace(tzinfo=istanbul_tz).astimezone(UTC)
            except ValueError:
                pass

        return None

    def _parse_relative_date(
        self,
        date_str: str,
        offset_days: int,
        tz: ZoneInfo,
    ) -> datetime | None:
        """Parse a relative KAP date string ("Bugün HH:MM" or "Dün HH:MM").

        Strips the leading Turkish day word, then parses the optional time
        component. The date is today's date in Istanbul time, adjusted by
        offset_days.

        Args:
            date_str:    The raw string (e.g. "Bugün 10:12").
            offset_days: 0 for today, -1 for yesterday.
            tz:          The Istanbul ZoneInfo object.

        Returns:
            UTC datetime, or None if the time portion is malformed.
        """
        # Remove the leading word and any whitespace.
        # Split on first space: ["Bugün", "10:12"] or ["Bugun", "10:12:05"].
        parts = date_str.strip().split(None, 1)
        time_part = parts[1].strip() if len(parts) > 1 else ""

        today_istanbul: date = datetime.now(tz).date()
        target_date: date = today_istanbul + timedelta(days=offset_days)

        time_formats = ["%H:%M:%S", "%H:%M"]
        for fmt in time_formats:
            try:
                parsed_time = datetime.strptime(time_part, fmt).time()
                naive = datetime.combine(target_date, parsed_time)
                return naive.replace(tzinfo=tz).astimezone(UTC)
            except ValueError:
                continue

        if not time_part:
            # No time component; default to midnight.
            naive = datetime.combine(target_date, datetime.min.time())
            return naive.replace(tzinfo=tz).astimezone(UTC)

        return None
