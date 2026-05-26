"""SEC EDGAR 8-K source adapter.

Fetches the current 8-K atom feed (most recent ~40 filings), parses each
entry into a ParsedFiling, and maps CIK to ticker via the sec_companies table.

Fixture mode reads from tests/fixtures/sec_edgar/ instead of hitting SEC's
servers. Set fixture_dir on construction to enable.

Rate limit: SEC's published policy is 10 requests per second. We enforce
this with a real time-based pacer (asyncio.Lock + min_interval). A semaphore
alone is a concurrency limit, not a rate limit; fast response cycles can
blow past 10 req/s with semaphore(10) and no time enforcement.
"""

from __future__ import annotations

import asyncio
import html
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import ClassVar

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.db.models import SecCompany
from app.db.repositories.sec_companies import SecCompanyRepository
from app.services.sources.base import ParsedFiling, SourceAdapter
from app.utils.logging import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SEC_BASE_URL: str = "https://www.sec.gov"
SEC_DATA_URL: str = "https://data.sec.gov"
SEC_CURRENT_8K_ATOM: str = (
    f"{SEC_BASE_URL}/cgi-bin/browse-edgar?action=getcurrent&type=8-K&output=atom"
)
SEC_COMPANY_TICKERS_URL: str = f"{SEC_BASE_URL}/files/company_tickers.json"

# Atom XML namespace declared in the SEC feed.
_ATOM_NS: str = "http://www.w3.org/2005/Atom"

# Regex to extract CIK from atom entry <title>.
# Format: "8-K - COMPANY NAME (0001234567) (Filer)"
# We capture the 7-to-10-digit CIK inside the first parenthesised group that
# precedes "(Filer)". CIKs are always <= 10 digits.
_CIK_FROM_TITLE_RE: re.Pattern[str] = re.compile(r"\((\d{7,10})\)\s*\(Filer\)")

# Strip HTML tags from atom summary content.
_HTML_TAG_RE: re.Pattern[str] = re.compile(r"<[^>]+>")

# Accession number canonical format: {10-digit-CIK}-{2-digit-year}-{6-digit-seq}
# e.g. "0000320193-26-000123"
_ACCESSION_RE: re.Pattern[str] = re.compile(r"^\d{10}-\d{2}-\d{6}$")

# Max attempts for the tenacity retry on transient HTTP errors (429, 5xx, transport).
_MAX_RETRY_ATTEMPTS: int = 3


# ---------------------------------------------------------------------------
# Tenacity-retried HTTP fetch (module-level so tenacity can wrap it correctly)
# ---------------------------------------------------------------------------


@retry(
    stop=stop_after_attempt(_MAX_RETRY_ATTEMPTS),
    wait=wait_exponential(multiplier=1, max=10),
    retry=retry_if_exception_type((httpx.HTTPStatusError, httpx.TransportError)),
    reraise=True,
)
async def _fetch_with_retry(
    client: httpx.AsyncClient,
    url: str,
    user_agent: str,
) -> httpx.Response:
    """Execute a single GET request with tenacity retry.

    Retries on HTTPStatusError (covers 429, 5xx) and TransportError (network
    drops, timeouts at the transport layer). The rate-pacer in _http_get
    operates OUTSIDE this function so each retry attempt also passes through
    the pacer, ensuring SEC's 10 req/s policy is honoured on retries too.

    reraise=True so the final exception propagates to the caller unchanged.
    """
    response = await client.get(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept-Encoding": "gzip",
        },
        timeout=10.0,
    )
    response.raise_for_status()
    return response


# ---------------------------------------------------------------------------
# Module-level URL builder (imported by app/schemas/kap.py for source_url)
# ---------------------------------------------------------------------------


def build_sec_filing_url(accession_number: str) -> str:
    """Build the SEC EDGAR archive index URL from an accession number.

    Accession format: {10-digit-CIK}-{2-digit-year}-{6-digit-seq}
    e.g. "0000320193-26-000123" -> archive index URL for CIK 320193.

    Returns empty string for malformed input so callers get a safe fallback.
    """
    if not _ACCESSION_RE.match(accession_number):
        return ""
    cik_padded = accession_number.split("-")[0]  # "0000320193"
    try:
        cik_int = str(int(cik_padded))  # "320193" (strip leading zeros)
    except ValueError:
        return ""
    accession_clean = accession_number.replace("-", "")
    return (
        f"{SEC_BASE_URL}/Archives/edgar/data/{cik_int}/{accession_clean}/"
        f"{accession_number}-index.htm"
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _extract_accession_from_id(entry_id: str) -> str | None:
    """Extract accession number from atom <id> URN.

    Format: "urn:tag:sec.gov,2008:accession-number=0001999371-26-011367"
    Returns the accession number string, or None if malformed.
    """
    if "accession-number=" not in entry_id:
        return None
    candidate = entry_id.split("=")[-1].strip()
    if _ACCESSION_RE.match(candidate):
        return candidate
    return None


def _extract_cik_from_title(title: str) -> str | None:
    """Extract zero-padded 10-digit CIK from atom entry <title>.

    Title format: "8-K - COMPANY NAME (0001234567) (Filer)"
    Returns zero-padded 10-digit string, or None if no match.
    """
    match = _CIK_FROM_TITLE_RE.search(title)
    if not match:
        return None
    raw_cik = match.group(1)
    return raw_cik.zfill(10)


def _html_to_plaintext(html_content: str) -> str:
    """Convert HTML-encoded summary to plain text.

    SEC summary fields contain HTML entities and tags like:
      &lt;b&gt;Filed:&lt;/b&gt; 2026-05-22 &lt;br&gt;Item 1.01: ...
    We unescape entities first, then strip remaining HTML tags.
    """
    unescaped = html.unescape(html_content)
    plaintext = _HTML_TAG_RE.sub(" ", unescaped)
    # Normalise whitespace
    return " ".join(plaintext.split())


def _parse_atom_datetime(dt_str: str) -> datetime:
    """Parse an ISO 8601 datetime string from the SEC atom feed.

    SEC uses timezone-aware strings like "2026-05-22T17:30:15-04:00".
    Python 3.11+ fromisoformat handles this natively.
    """
    return datetime.fromisoformat(dt_str)


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------


class SecEdgarAdapter(SourceAdapter):
    """SEC EDGAR 8-K filings adapter.

    Fetches the current 8-K atom feed (most recent ~40 filings), parses each
    entry into a ParsedFiling, and maps CIK to ticker via the sec_companies
    table using a single batch DB query (no N+1).

    Fixture mode reads from fixture_dir instead of hitting SEC's servers.

    Rate limiting uses an asyncio.Lock with time.monotonic() pacing. Sleep
    occurs INSIDE the lock so requests are fully serialised -- this is the
    intended behaviour. If future requirements need higher concurrency, replace
    with an aiolimiter token bucket.
    """

    name: ClassVar[str] = "sec_edgar"

    # SEC published policy: 10 requests per second.
    # 100ms per request + 10ms safety margin = 0.11s minimum interval.
    _MIN_REQUEST_INTERVAL_SECONDS: ClassVar[float] = 0.11

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        company_repo: SecCompanyRepository,
        user_agent: str,
        fixture_dir: Path | None = None,
    ) -> None:
        if not user_agent:
            raise ValueError(
                "SEC EDGAR adapter requires a non-empty User-Agent. "
                "SEC policy requires identifying your application and contact email. "
                "Format: 'AppName contact@email.com'"
            )
        self._client = http_client
        self._company_repo = company_repo
        self._user_agent = user_agent
        self._fixture_dir = fixture_dir
        self._rate_lock: asyncio.Lock = asyncio.Lock()
        self._last_request_at: float = 0.0

    # ------------------------------------------------------------------
    # Internal HTTP
    # ------------------------------------------------------------------

    async def _http_get(self, url: str) -> httpx.Response:
        """Rate-paced GET with SEC-required User-Agent, gzip support, and retry.

        Serialises all requests through _rate_lock with time-based pacing.
        Sleep occurs inside the lock -- other callers block until the sleep
        completes. This guarantees <= 1 request per _MIN_REQUEST_INTERVAL_SECONDS
        regardless of response latency.

        Each call (including retried attempts) passes through the pacer so SEC's
        10 req/s policy is respected even during backoff recovery. The tenacity
        retry logic lives in _fetch_with_retry (module-level) and handles 429 /
        5xx / transport errors with exponential backoff up to 3 attempts.

        Raises httpx.HTTPStatusError or httpx.TransportError after all retries
        are exhausted.
        """
        async with self._rate_lock:
            now = time.monotonic()
            elapsed = now - self._last_request_at
            if elapsed < self._MIN_REQUEST_INTERVAL_SECONDS:
                await asyncio.sleep(self._MIN_REQUEST_INTERVAL_SECONDS - elapsed)
            self._last_request_at = time.monotonic()

            return await _fetch_with_retry(
                client=self._client,
                url=url,
                user_agent=self._user_agent,
            )

    # ------------------------------------------------------------------
    # SourceAdapter interface
    # ------------------------------------------------------------------

    async def fetch_latest(self, limit: int = 50) -> list[ParsedFiling]:
        """Fetch recent 8-K filings.

        Fixture mode reads atom_feed_sample.xml from fixture_dir.
        Production fetches SEC current 8-K atom feed (~40 most recent).

        Per-entry parse failures are logged and skipped; the batch continues.
        Returns up to `limit` ParsedFiling objects in feed order.
        """
        if self._fixture_dir is not None:
            fixture_path = self._fixture_dir / "atom_feed_sample.xml"
            xml_bytes = fixture_path.read_bytes()
        else:
            response = await self._http_get(SEC_CURRENT_8K_ATOM)
            xml_bytes = response.content

        filings = await self._parse_atom_feed_async(xml_bytes)
        return filings[:limit]

    async def _parse_atom_feed_async(self, xml_bytes: bytes) -> list[ParsedFiling]:
        """Parse an 8-K atom feed into ParsedFiling objects.

        Processes entries in document order, collecting CIKs for a single
        batch DB lookup, then assembles ParsedFiling objects.

        Malformed entries (missing id, unparseable date, missing title) are
        logged and skipped. The batch continues so one bad entry does not
        discard the rest.
        """
        try:
            root = ET.fromstring(xml_bytes)
        except ET.ParseError as exc:
            logger.warning(
                "sec_edgar_atom_parse_error",
                error_type=type(exc).__name__,
                error=str(exc)[:200],
            )
            return []

        entries = root.findall(f"{{{_ATOM_NS}}}entry")

        # --- First pass: extract fields, collect CIKs ---
        raw_entries: list[dict[str, str]] = []
        ciks_to_lookup: list[str] = []

        for entry in entries:
            id_el = entry.find(f"{{{_ATOM_NS}}}id")
            title_el = entry.find(f"{{{_ATOM_NS}}}title")
            updated_el = entry.find(f"{{{_ATOM_NS}}}updated")
            summary_el = entry.find(f"{{{_ATOM_NS}}}summary")
            link_el = entry.find(f"{{{_ATOM_NS}}}link")

            if id_el is None or id_el.text is None:
                logger.warning("sec_edgar_entry_missing_id")
                continue
            if title_el is None or title_el.text is None:
                logger.warning("sec_edgar_entry_missing_title", entry_id=id_el.text[:100])
                continue

            accession = _extract_accession_from_id(id_el.text)
            if accession is None:
                logger.warning("sec_edgar_entry_invalid_accession", entry_id=id_el.text[:100])
                continue

            cik = _extract_cik_from_title(title_el.text)
            updated_text: str = (updated_el.text or "") if updated_el is not None else ""
            summary_text: str = (summary_el.text or "") if summary_el is not None else ""
            link_href: str = (
                (link_el.get("href") or "")
                if link_el is not None and link_el.get("rel") == "alternate"
                else ""
            )

            # title_el.text is not None: checked above (title_el.text is None branch continues)
            raw_entries.append(
                {
                    "accession": accession,
                    "cik": cik or "",
                    "title": str(title_el.text),
                    "updated": updated_text,
                    "summary": summary_text,
                    "link_href": link_href,
                }
            )
            if cik:
                ciks_to_lookup.append(cik)

        # --- Single batch CIK -> SecCompany lookup (no N+1) ---
        cik_to_company: dict[str, SecCompany] = await self._company_repo.get_by_cik_batch(
            ciks_to_lookup
        )

        # --- Second pass: assemble ParsedFiling objects ---
        filings: list[ParsedFiling] = []
        for raw in raw_entries:
            try:
                published_at = _parse_atom_datetime(raw["updated"])
            except (ValueError, KeyError) as exc:
                logger.warning(
                    "sec_edgar_entry_invalid_date",
                    accession=raw["accession"],
                    updated=raw.get("updated", ""),
                    error=str(exc)[:100],
                )
                continue

            cik = raw["cik"]
            company = cik_to_company.get(cik) if cik else None
            ticker: str | None = company.ticker if company is not None else None

            content = _html_to_plaintext(raw["summary"]) if raw["summary"] else None

            filings.append(
                ParsedFiling(
                    source="sec_edgar",
                    external_id=raw["accession"],
                    ticker=ticker,
                    subject=raw["title"],
                    content=content,
                    raw_html=raw["summary"] or None,
                    published_at=published_at,
                    filing_type="8-K",
                    pdf_urls=[],
                )
            )

        return filings

    async def fetch_company_master(self) -> list[dict[str, str]]:
        """Fetch full company_tickers.json from SEC.

        Used by seed_sec_companies.py and the weekly refresh beat task.
        Fixture mode reads company_tickers_sample.json (50 companies).

        Returns a list of dicts:
            [{"cik": "0000320193", "ticker": "AAPL", "name": "Apple Inc."}, ...]

        The CIK is zero-padded to 10 digits in the returned dicts.
        exchange and sic_code are not available from this endpoint.
        """
        if self._fixture_dir is not None:
            fixture_path = self._fixture_dir / "company_tickers_sample.json"
            data: dict[str, dict[str, object]] = json.loads(fixture_path.read_text())
        else:
            response = await self._http_get(SEC_COMPANY_TICKERS_URL)
            data = response.json()

        companies: list[dict[str, str]] = []
        for _idx, company in data.items():
            cik_raw = company.get("cik_str")
            ticker_raw = company.get("ticker")
            name_raw = company.get("title")

            if cik_raw is None or name_raw is None:
                continue

            cik_padded = str(int(str(cik_raw))).zfill(10)
            companies.append(
                {
                    "cik": cik_padded,
                    "ticker": str(ticker_raw) if ticker_raw else "",
                    "name": str(name_raw),
                }
            )

        logger.info(
            "sec_company_master_fetched",
            count=len(companies),
            fixture_mode=self._fixture_dir is not None,
        )
        return companies

    async def fetch_submissions(self, cik: str) -> dict[str, object]:
        """Fetch single-company submissions JSON from SEC.

        Used for ad-hoc backfill only. NOT called by the weekly beat task.
        Fixture mode reads submissions_aapl.json for CIK 0000320193;
        other CIKs raise FileNotFoundError in fixture mode.

        Returns the raw submissions dict as returned by SEC.
        """
        if self._fixture_dir is not None:
            fixture_path = self._fixture_dir / "submissions_aapl.json"
            result: dict[str, object] = json.loads(fixture_path.read_text())
            return result

        cik_padded = cik.zfill(10)
        url = f"{SEC_DATA_URL}/submissions/CIK{cik_padded}.json"
        response = await self._http_get(url)
        submissions: dict[str, object] = response.json()
        return submissions
