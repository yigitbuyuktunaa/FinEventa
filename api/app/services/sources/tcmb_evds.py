"""TCMB EVDS REST API source adapter.

Fetches 4 macro indicator series at 3 native frequencies (daily, weekly,
monthly), parses each data point into a ParsedFiling, and upserts on
revisions. Tenacity retry with exponential backoff guards HTTP calls.
Fixture mode reads from tests/fixtures/tcmb_evds/ instead of hitting
the live EVDS API.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from datetime import time as dt_time
from pathlib import Path
from typing import ClassVar
from zoneinfo import ZoneInfo

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.services.sources.base import ParsedFiling, SourceAdapter
from app.utils.logging import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

TCMB_EVDS_BASE_URL: str = "https://evds2.tcmb.gov.tr/service/evds"
_MAX_RETRY_ATTEMPTS: int = 3

_FREQ_DAILY: int = 1
_FREQ_WEEKLY: int = 3
_FREQ_MONTHLY: int = 5

_FREQ_LABEL: dict[int, str] = {
    _FREQ_DAILY: "daily",
    _FREQ_WEEKLY: "weekly",
    _FREQ_MONTHLY: "monthly",
}

# Each tuple: (series_code, frequency, event_subtype_label, indicator_label, unit).
# event_subtype_label is deterministic source metadata. It is kept here as the
# source of truth until ParsedFiling or the enrichment worker can persist it
# without asking the LLM to infer the macro subtype from prose.
_SERIES_CONFIG: tuple[tuple[str, int, str, str, str], ...] = (
    ("TP.FG.J0", _FREQ_MONTHLY, "inflation_release", "TUFE", "endeks"),
    ("TP.PY.P01.W", _FREQ_WEEKLY, "policy_rate_decision", "Politika Faizi", "%"),
    ("TP.DK.USD.S.YTL", _FREQ_DAILY, "usd_try_rate", "USD/TRY", "TL"),
    ("TP.AB.A1", _FREQ_WEEKLY, "fx_reserves", "Brut Rezerv", "milyon USD"),
)

_HTTP_TIMEOUT_SECONDS: float = 30.0
_ISTANBUL_TZ: ZoneInfo = ZoneInfo("Europe/Istanbul")


# ---------------------------------------------------------------------------
# Tenacity-retried HTTP fetch
# ---------------------------------------------------------------------------


@retry(
    stop=stop_after_attempt(_MAX_RETRY_ATTEMPTS),
    wait=wait_exponential(multiplier=1, max=10),
    retry=retry_if_exception_type((httpx.HTTPStatusError, httpx.TransportError)),
    reraise=True,
)
async def _fetch_series_with_retry(
    client: httpx.AsyncClient,
    series_code: str,
    frequency: int,
    start_str: str,
    end_str: str,
    api_key: str,
) -> dict[str, object]:
    """Fetch a single EVDS series with tenacity retry.

    Sends the API key in the 'key' header only -- never as a query parameter
    to avoid access-log leakage.

    Raises httpx.HTTPStatusError or httpx.TransportError after 3 attempts;
    callers log the failure and re-raise.
    """
    url = (
        f"{TCMB_EVDS_BASE_URL}"
        f"/series={series_code}"
        f"&startDate={start_str}"
        f"&endDate={end_str}"
        f"&type=json"
        f"&frequency={frequency}"
    )
    response = await client.get(
        url,
        headers={"key": api_key},
        timeout=_HTTP_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    result: dict[str, object] = response.json()
    return result


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------


class TcmbEvdsAdapter(SourceAdapter):
    """TCMB EVDS macro indicator adapter.

    Fetches 4 series at 3 native frequencies (monthly TUFE, weekly policy
    rate, daily USD/TRY, weekly gross FX reserves), converts each data point
    to a ParsedFiling, and returns them newest-first up to the requested limit.

    Fixture mode reads sample_response_{daily|weekly|monthly}.json from
    fixture_dir instead of hitting the live EVDS API. Useful in tests and CI.
    """

    name: ClassVar[str] = "tcmb_evds"

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        api_key: str,
        lookback_days: int = 7,
        fixture_dir: Path | None = None,
    ) -> None:
        if not api_key:
            raise ValueError(
                "TCMB EVDS adapter requires a non-empty API key. "
                "Register at https://evds2.tcmb.gov.tr to obtain one."
            )
        self._client = http_client
        self._api_key = api_key
        self._lookback_days = lookback_days
        self._fixture_dir = fixture_dir

    # ------------------------------------------------------------------
    # SourceAdapter interface
    # ------------------------------------------------------------------

    async def fetch_latest(self, limit: int = 50) -> list[ParsedFiling]:
        """Fetch recent macro data points for all configured EVDS series.

        Dispatches one HTTP request (or fixture read) per series code.
        Per-row parse failures are logged and skipped; the batch continues.
        Returns up to `limit` ParsedFiling objects sorted newest-first.
        """
        end_date = datetime.now(_ISTANBUL_TZ).date()
        start_date = end_date - timedelta(days=self._lookback_days)

        start_str = start_date.strftime("%d-%m-%Y")
        end_str = end_date.strftime("%d-%m-%Y")

        all_filings: list[ParsedFiling] = []

        for series_code, frequency, _event_subtype, indicator_label, unit in _SERIES_CONFIG:
            try:
                filings = await self._fetch_series(
                    series_code=series_code,
                    frequency=frequency,
                    indicator_label=indicator_label,
                    unit=unit,
                    start_str=start_str,
                    end_str=end_str,
                )
            except (httpx.HTTPStatusError, httpx.TransportError) as exc:
                logger.error(
                    "tcmb_evds_series_skipped",
                    series_code=series_code,
                    error_type=type(exc).__name__,
                )
                continue
            all_filings.extend(filings)

        # Sort newest-first across all series, then apply limit.
        all_filings.sort(key=lambda f: f.published_at, reverse=True)
        return all_filings[:limit]

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _fetch_series(
        self,
        series_code: str,
        frequency: int,
        indicator_label: str,
        unit: str,
        start_str: str,
        end_str: str,
    ) -> list[ParsedFiling]:
        """Fetch and parse one series, returning ParsedFiling objects."""
        freq_label = _FREQ_LABEL[frequency]

        logger.info(
            "tcmb_evds_fetch_started",
            series_code=series_code,
            frequency=freq_label,
            start=start_str,
            end=end_str,
        )

        t0 = time.monotonic()

        raw_data = await self._load_series_data(
            series_code=series_code,
            frequency=frequency,
            start_str=start_str,
            end_str=end_str,
        )

        duration_ms = int((time.monotonic() - t0) * 1000)
        items = raw_data.get("items", [])
        if not isinstance(items, list):
            items = []

        logger.info(
            "tcmb_evds_fetch_completed",
            series_code=series_code,
            item_count=len(items),
            duration_ms=duration_ms,
        )

        return self._parse_series_items(
            items=items,
            series_code=series_code,
            indicator_label=indicator_label,
            unit=unit,
        )

    async def _load_series_data(
        self,
        series_code: str,
        frequency: int,
        start_str: str,
        end_str: str,
    ) -> dict[str, object]:
        """Return raw EVDS JSON for a series -- from fixture or HTTP."""
        if self._fixture_dir is not None:
            return self._read_fixture(frequency)

        try:
            return await _fetch_series_with_retry(
                client=self._client,
                series_code=series_code,
                frequency=frequency,
                start_str=start_str,
                end_str=end_str,
                api_key=self._api_key,
            )
        except (httpx.HTTPStatusError, httpx.TransportError) as exc:
            status_code: int | None = None
            if isinstance(exc, httpx.HTTPStatusError):
                status_code = exc.response.status_code
            logger.error(
                "tcmb_evds_http_failed",
                series_code=series_code,
                status_code=status_code,
                attempt=_MAX_RETRY_ATTEMPTS,
                error_type=type(exc).__name__,
            )
            raise

    def _read_fixture(self, frequency: int) -> dict[str, object]:
        """Read a sample fixture JSON file based on series frequency."""
        assert self._fixture_dir is not None, "fixture_dir must be set in fixture mode"
        freq_label = _FREQ_LABEL[frequency]
        fixture_path = self._fixture_dir / f"sample_response_{freq_label}.json"
        raw: dict[str, object] = json.loads(fixture_path.read_text(encoding="utf-8"))
        return raw

    def _parse_series_items(
        self,
        items: list[object],
        series_code: str,
        indicator_label: str,
        unit: str,
    ) -> list[ParsedFiling]:
        """Parse EVDS response items into ParsedFiling objects.

        TCMB EVDS replaces dots with underscores in item keys:
        e.g. 'TP.FG.J0' -> 'TP_FG_J0'.

        Skips rows with missing, null, dash, or unparseable values.
        Skips rows with malformed dates. Continues on per-row errors.
        """
        value_key = series_code.replace(".", "_")
        filings: list[ParsedFiling] = []

        for item in items:
            if not isinstance(item, dict):
                continue

            # Parse date
            raw_date = item.get("Tarih")
            if not isinstance(raw_date, str):
                logger.warning(
                    "tcmb_evds_invalid_date",
                    series_code=series_code,
                    raw_value=str(raw_date)[:50],
                )
                continue

            try:
                row_date = datetime.strptime(raw_date, "%d-%m-%Y").date()
            except ValueError:
                logger.warning(
                    "tcmb_evds_invalid_date",
                    series_code=series_code,
                    raw_value=raw_date[:50],
                )
                continue

            # Parse value
            raw_value = item.get(value_key)
            if raw_value is None:
                logger.warning(
                    "tcmb_evds_missing_value",
                    series_code=series_code,
                    date=raw_date,
                )
                continue

            value_str = str(raw_value).strip()
            if not value_str or value_str == "-":
                logger.warning(
                    "tcmb_evds_missing_value",
                    series_code=series_code,
                    date=raw_date,
                    raw_value=value_str[:50],
                )
                continue

            try:
                value = float(value_str)
            except ValueError:
                logger.warning(
                    "tcmb_evds_invalid_value",
                    series_code=series_code,
                    date=raw_date,
                    raw_value=value_str[:50],
                )
                continue

            # Build ParsedFiling
            external_id = f"tcmb_evds:{series_code}:{row_date.strftime('%Y%m%d')}"
            published_at = datetime.combine(
                row_date,
                dt_time.min,
                tzinfo=_ISTANBUL_TZ,
            )
            summary = f"{indicator_label} {value} {unit} ({row_date.isoformat()})"

            filings.append(
                ParsedFiling(
                    source="tcmb_evds",
                    external_id=external_id,
                    ticker=None,
                    subject=indicator_label,
                    content=summary,
                    raw_html=None,
                    published_at=published_at,
                    filing_type="macro_data",
                    pdf_urls=[],
                )
            )

        return filings
