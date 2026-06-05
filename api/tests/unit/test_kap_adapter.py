"""Unit tests for KapAdapter.

All tests run in fixture mode -- no HTTP calls are made.
The repository is replaced with an AsyncMock so no database is required.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from datetime import UTC
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from app.db.repositories.kap import KapNotificationRepository
from app.services.sources.base import ParsedFiling
from app.services.sources.kap import KapAdapter

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_adapter(fixture_dir: Path) -> KapAdapter:
    """Return a KapAdapter wired for fixture mode with a mock repo."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_repo = AsyncMock(spec=KapNotificationRepository)
    return KapAdapter(mock_client, mock_repo, fixture_dir=fixture_dir)


# ---------------------------------------------------------------------------
# name attribute
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_kap_adapter_name_attribute() -> None:
    # Arrange / Act / Assert
    assert KapAdapter.name == "kap"


# ---------------------------------------------------------------------------
# fetch_latest -- returns ParsedFiling list
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_kap_adapter_fetch_latest_returns_parsed_filings(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    adapter = _make_adapter(kap_fixture_dir)

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert
    assert len(filings) > 0
    assert all(isinstance(f, ParsedFiling) for f in filings)


@pytest.mark.unit
async def test_kap_adapter_fetch_latest_all_source_is_kap(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    adapter = _make_adapter(kap_fixture_dir)

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert
    assert all(f.source == "kap" for f in filings)


@pytest.mark.unit
async def test_kap_adapter_fetch_latest_filing_type_is_none(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    adapter = _make_adapter(kap_fixture_dir)

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert -- KAP adapter does not set filing_type; that is reserved for PR-5 AI routing
    assert all(f.filing_type is None for f in filings)


@pytest.mark.unit
async def test_kap_adapter_fetch_latest_pdf_urls_are_lists(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    adapter = _make_adapter(kap_fixture_dir)

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert
    assert all(isinstance(f.pdf_urls, list) for f in filings)


# ---------------------------------------------------------------------------
# fetch_latest -- field mapping
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_kap_adapter_maps_kap_id_to_external_id(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    adapter = _make_adapter(kap_fixture_dir)

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert -- for KAP source, external_id must equal the stringified disclosureIndex
    first = filings[0]
    assert first.external_id  # non-empty
    # external_id is a numeric-looking string matching KAP's ID format
    assert first.external_id.isdigit(), (
        f"KAP external_id should be numeric string, got: {first.external_id!r}"
    )


@pytest.mark.unit
async def test_kap_adapter_first_filing_has_correct_external_id_and_ticker(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- fixture[0] has disclosureIndex=1614109, stockCode="AKBNK"
    adapter = _make_adapter(kap_fixture_dir)

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert -- spot-check the first fixture entry
    first = filings[0]
    assert first.external_id == "1614109"
    assert first.ticker == "AKBNK"
    assert first.source == "kap"


@pytest.mark.unit
async def test_kap_adapter_preserves_ticker_subject_content(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    adapter = _make_adapter(kap_fixture_dir)

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert -- subject comes from title field; content comes from summary field
    first = filings[0]
    assert first.ticker == "AKBNK"
    assert first.subject == "Finansal Tablolar ve Bagimsiz Denetci Raporu"
    assert first.content == "Finansal Tablolar ve Bagimsiz Denetci Raporu"


@pytest.mark.unit
async def test_kap_adapter_preserves_pdf_urls(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    adapter = _make_adapter(kap_fixture_dir)

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert -- pdf_urls field is a list (empty; list API has no attachments)
    for filing in filings:
        assert isinstance(filing.pdf_urls, list)
        for url in filing.pdf_urls:
            assert isinstance(url, str)
            assert url.startswith("http"), f"Expected absolute URL, got: {url!r}"


# ---------------------------------------------------------------------------
# fetch_latest -- timezone-aware published_at
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_kap_adapter_published_at_is_timezone_aware(
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    adapter = _make_adapter(kap_fixture_dir)

    # Act
    filings = await adapter.fetch_latest(limit=50)

    # Assert -- KapScraper already converts to UTC; adapter must not strip tzinfo
    for filing in filings:
        assert filing.published_at.tzinfo is not None, (
            f"published_at must be timezone-aware, got naive: {filing.published_at!r}"
        )
        assert filing.published_at.tzinfo == UTC, (
            f"Expected UTC, got {filing.published_at.tzinfo!r}"
        )


# ---------------------------------------------------------------------------
# fetch_latest -- limit parameter
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_kap_adapter_fetch_latest_respects_limit(
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- fixture has 5 notifications
    adapter = _make_adapter(kap_fixture_dir)

    # Act
    filings = await adapter.fetch_latest(limit=2)

    # Assert
    assert len(filings) == 2
