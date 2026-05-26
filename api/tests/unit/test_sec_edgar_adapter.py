"""Unit tests for SecEdgarAdapter.

All tests run in fixture mode -- no HTTP calls are made.
The SecCompanyRepository is replaced with an AsyncMock so no database
is required.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.db.models import SecCompany
from app.db.repositories.sec_companies import SecCompanyRepository
from app.services.sources.base import ParsedFiling
from app.services.sources.sec_edgar import SecEdgarAdapter

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _fixture_dir() -> Path:
    """Return the path to the sec_edgar fixtures directory."""
    return Path(__file__).parent.parent / "fixtures" / "sec_edgar"


def _make_adapter(
    company_repo: AsyncMock | None = None,
    fixture_dir: Path | None = None,
) -> SecEdgarAdapter:
    """Return a SecEdgarAdapter wired for fixture mode with a mock repo."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    repo = company_repo if company_repo is not None else AsyncMock(spec=SecCompanyRepository)
    # Default: get_by_cik_batch returns empty dict (no ticker mappings)
    if company_repo is None:
        repo.get_by_cik_batch = AsyncMock(return_value={})
    return SecEdgarAdapter(
        http_client=mock_client,
        company_repo=repo,
        user_agent="TestApp contact@test.com",
        fixture_dir=fixture_dir or _fixture_dir(),
    )


# ---------------------------------------------------------------------------
# name class attribute
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_adapter_name_is_sec_edgar() -> None:
    assert SecEdgarAdapter.name == "sec_edgar"


# ---------------------------------------------------------------------------
# Constructor validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_constructor_rejects_empty_user_agent() -> None:
    # Arrange / Act / Assert
    with pytest.raises(ValueError, match="User-Agent"):
        SecEdgarAdapter(
            http_client=AsyncMock(spec=httpx.AsyncClient),
            company_repo=AsyncMock(spec=SecCompanyRepository),
            user_agent="",
            fixture_dir=_fixture_dir(),
        )


@pytest.mark.unit
def test_constructor_accepts_valid_user_agent() -> None:
    # Should not raise
    adapter = _make_adapter()
    assert adapter is not None


# ---------------------------------------------------------------------------
# fetch_latest -- fixture mode
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_fetch_latest_reads_atom_fixture_returns_five_filings() -> None:
    # Arrange
    adapter = _make_adapter()

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert -- fixture has exactly 5 entries
    assert len(filings) == 5
    assert all(isinstance(f, ParsedFiling) for f in filings)


@pytest.mark.unit
async def test_fetch_latest_parsed_filing_has_correct_source_and_type() -> None:
    # Arrange
    adapter = _make_adapter()

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert -- every filing is source=sec_edgar, filing_type=8-K
    for filing in filings:
        assert filing.source == "sec_edgar", f"Expected sec_edgar, got {filing.source}"
        assert filing.filing_type == "8-K", f"Expected 8-K, got {filing.filing_type}"


@pytest.mark.unit
async def test_fetch_latest_external_id_is_accession_number_format() -> None:
    # Arrange
    adapter = _make_adapter()
    import re

    accession_pattern = re.compile(r"^\d{10}-\d{2}-\d{6}$")

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert -- external_id matches canonical accession format
    for filing in filings:
        assert accession_pattern.match(filing.external_id), (
            f"external_id {filing.external_id!r} does not match accession format"
        )


@pytest.mark.unit
async def test_fetch_latest_respects_limit_parameter() -> None:
    # Arrange -- fixture has 5 entries, we request only 2
    adapter = _make_adapter()

    # Act
    filings = await adapter.fetch_latest(limit=2)

    # Assert
    assert len(filings) == 2


@pytest.mark.unit
async def test_fetch_latest_maps_cik_to_ticker_via_repo() -> None:
    # Arrange -- mock repo returns AAPL for CIK 0000320193
    mock_repo = AsyncMock(spec=SecCompanyRepository)
    mock_company = MagicMock(spec=SecCompany)
    mock_company.ticker = "AAPL"
    mock_company.cik = "0000320193"
    # fixture first entry is Apple with CIK 0000320193
    mock_repo.get_by_cik_batch = AsyncMock(return_value={"0000320193": mock_company})

    adapter = _make_adapter(company_repo=mock_repo)

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert -- first filing (Apple) has ticker AAPL
    apple_filings = [f for f in filings if f.external_id == "0000320193-26-000123"]
    assert len(apple_filings) == 1
    assert apple_filings[0].ticker == "AAPL"


@pytest.mark.unit
async def test_fetch_latest_handles_unknown_cik_with_none_ticker() -> None:
    # Arrange -- repo returns empty dict (no company matches)
    mock_repo = AsyncMock(spec=SecCompanyRepository)
    mock_repo.get_by_cik_batch = AsyncMock(return_value={})
    adapter = _make_adapter(company_repo=mock_repo)

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert -- all filings have ticker=None when not in sec_companies
    for filing in filings:
        assert filing.ticker is None


@pytest.mark.unit
async def test_fetch_latest_skips_malformed_entry_and_continues_batch() -> None:
    """A fixture with one malformed entry (missing <id>) should skip it and return the rest."""
    # Arrange -- create a minimal XML with one bad entry and one good entry
    bad_xml = b"""<?xml version="1.0" encoding="ISO-8859-1" ?>
<feed xmlns="http://www.w3.org/2005/Atom">
<entry>
  <title>8-K - BAD ENTRY (missing id)</title>
  <updated>2026-05-22T17:30:15-04:00</updated>
</entry>
<entry>
  <title>8-K - Apple Inc. (0000320193) (Filer)</title>
  <link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/320193/000032019326000123/0000320193-26-000123-index.htm"/>
  <summary type="html">Filed: 2026-05-22</summary>
  <updated>2026-05-22T17:30:15-04:00</updated>
  <id>urn:tag:sec.gov,2008:accession-number=0000320193-26-000123</id>
</entry>
</feed>"""

    mock_repo = AsyncMock(spec=SecCompanyRepository)
    mock_repo.get_by_cik_batch = AsyncMock(return_value={})
    adapter = _make_adapter(company_repo=mock_repo)

    # Act -- parse malformed XML directly (bypass fixture file)
    filings = await adapter._parse_atom_feed_async(bad_xml)

    # Assert -- skipped the malformed entry, returned the good one
    assert len(filings) == 1
    assert filings[0].external_id == "0000320193-26-000123"


# ---------------------------------------------------------------------------
# HTTP get -- User-Agent header
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_http_get_sets_user_agent_header_on_request() -> None:
    # Arrange
    mock_response = MagicMock(spec=httpx.Response)
    mock_response.raise_for_status = MagicMock()
    mock_response.content = b"<feed/>"

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.get = AsyncMock(return_value=mock_response)

    repo = AsyncMock(spec=SecCompanyRepository)
    repo.get_by_cik_batch = AsyncMock(return_value={})

    adapter = SecEdgarAdapter(
        http_client=mock_client,
        company_repo=repo,
        user_agent="TestApp contact@test.com",
        fixture_dir=None,
    )

    # Act
    await adapter._http_get("https://www.sec.gov/test")

    # Assert -- User-Agent header was set correctly
    call_kwargs = mock_client.get.call_args
    assert call_kwargs is not None
    assert "headers" in call_kwargs.kwargs
    assert call_kwargs.kwargs["headers"]["User-Agent"] == "TestApp contact@test.com"


@pytest.mark.unit
async def test_http_get_enforces_min_request_interval_between_calls() -> None:
    """Two consecutive _http_get calls must have at least 0.11s between them."""
    # Arrange
    mock_response = MagicMock(spec=httpx.Response)
    mock_response.raise_for_status = MagicMock()
    mock_response.content = b""

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.get = AsyncMock(return_value=mock_response)

    repo = AsyncMock(spec=SecCompanyRepository)
    adapter = SecEdgarAdapter(
        http_client=mock_client,
        company_repo=repo,
        user_agent="TestApp contact@test.com",
        fixture_dir=None,
    )

    # Act -- make two rapid back-to-back calls
    t0 = time.monotonic()
    await adapter._http_get("https://www.sec.gov/a")
    await adapter._http_get("https://www.sec.gov/b")
    elapsed = time.monotonic() - t0

    # Assert -- total elapsed must cover at least one min interval
    assert elapsed >= adapter._MIN_REQUEST_INTERVAL_SECONDS, (
        f"Expected >= {adapter._MIN_REQUEST_INTERVAL_SECONDS}s elapsed, got {elapsed:.3f}s"
    )


# ---------------------------------------------------------------------------
# fetch_company_master -- fixture mode
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_fetch_company_master_reads_fixture_and_returns_normalized_list() -> None:
    # Arrange
    adapter = _make_adapter()

    # Act
    companies = await adapter.fetch_company_master()

    # Assert -- fixture has 50 companies, CIKs are zero-padded to 10 digits
    assert len(companies) == 50
    for company in companies:
        assert "cik" in company
        assert len(company["cik"]) == 10, f"CIK {company['cik']!r} not 10 digits"
        assert "name" in company


@pytest.mark.unit
async def test_fetch_company_master_includes_well_known_companies() -> None:
    # Arrange
    adapter = _make_adapter()

    # Act
    companies = await adapter.fetch_company_master()

    # Assert -- fixture includes AAPL, MSFT, NVDA
    tickers = {c["ticker"] for c in companies}
    assert "AAPL" in tickers
    assert "MSFT" in tickers
    assert "NVDA" in tickers


# ---------------------------------------------------------------------------
# HTTP get -- tenacity retry behaviour (PR-9)
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_http_get_retries_on_429_then_succeeds() -> None:
    """First call returns 429, second returns 200; adapter must succeed after 2 calls."""
    # Arrange
    response_429 = MagicMock(spec=httpx.Response)
    response_429.status_code = 429
    response_429.raise_for_status = MagicMock(
        side_effect=httpx.HTTPStatusError(
            "429 Too Many Requests",
            request=MagicMock(),
            response=response_429,
        )
    )

    response_200 = MagicMock(spec=httpx.Response)
    response_200.status_code = 200
    response_200.raise_for_status = MagicMock()  # no-op on 200
    response_200.content = b"<feed/>"

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.get = AsyncMock(side_effect=[response_429, response_200])

    repo = AsyncMock(spec=SecCompanyRepository)
    adapter = SecEdgarAdapter(
        http_client=mock_client,
        company_repo=repo,
        user_agent="TestApp contact@test.com",
        fixture_dir=None,
    )

    # Act
    result = await adapter._http_get("https://www.sec.gov/test")

    # Assert -- call went through on the second attempt
    assert mock_client.get.call_count == 2
    assert result is response_200


@pytest.mark.unit
async def test_http_get_raises_after_max_attempts_exhausted() -> None:
    """All 3 attempts return 503; after exhausting retries the error must propagate."""
    # Arrange
    response_503 = MagicMock(spec=httpx.Response)
    response_503.status_code = 503
    # side_effect with an exception instance causes MagicMock to raise it on call.
    response_503.raise_for_status = MagicMock(
        side_effect=httpx.HTTPStatusError(
            "503 Service Unavailable",
            request=MagicMock(),
            response=response_503,
        )
    )

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    # Return the same 503 mock for all 3 retry attempts.
    mock_client.get = AsyncMock(return_value=response_503)

    repo = AsyncMock(spec=SecCompanyRepository)
    adapter = SecEdgarAdapter(
        http_client=mock_client,
        company_repo=repo,
        user_agent="TestApp contact@test.com",
        fixture_dir=None,
    )

    # Act / Assert -- HTTPStatusError must bubble up after 3 attempts
    with pytest.raises(httpx.HTTPStatusError):
        await adapter._http_get("https://www.sec.gov/test")

    assert mock_client.get.call_count == 3
