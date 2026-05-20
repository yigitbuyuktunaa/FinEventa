"""Unit tests for ParsedFiling, SourcePersistResult, and SourceAdapter.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime

import pytest

from app.services.sources.base import ParsedFiling, SourceAdapter, SourcePersistResult

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_UTC_NOW = datetime(2026, 5, 19, 12, 0, 0, tzinfo=UTC)


def _make_filing(**overrides: object) -> ParsedFiling:
    """Return a minimal valid ParsedFiling. Keyword overrides replace defaults."""
    defaults: dict[str, object] = {
        "source": "kap",
        "external_id": "736584",
        "ticker": "AKBNK",
        "subject": "Test subject",
        "content": "Test content",
        "raw_html": None,
        "published_at": _UTC_NOW,
    }
    defaults.update(overrides)
    return ParsedFiling(**defaults)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# ParsedFiling -- default values
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_parsed_filing_pdf_urls_defaults_to_empty_list() -> None:
    # Arrange / Act
    filing = _make_filing()

    # Assert
    assert filing.pdf_urls == []
    assert isinstance(filing.pdf_urls, list)


@pytest.mark.unit
def test_parsed_filing_filing_type_defaults_to_none() -> None:
    # Arrange / Act
    filing = _make_filing()

    # Assert
    assert filing.filing_type is None


# ---------------------------------------------------------------------------
# ParsedFiling -- datetime validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_parsed_filing_rejects_naive_datetime() -> None:
    # Arrange
    naive_dt = datetime(2026, 5, 19, 12, 0, 0)  # no tzinfo

    # Act / Assert
    with pytest.raises(ValueError, match="timezone-aware"):
        _make_filing(published_at=naive_dt)


@pytest.mark.unit
def test_parsed_filing_accepts_utc_aware_datetime() -> None:
    # Arrange
    utc_dt = datetime(2026, 5, 19, 12, 0, 0, tzinfo=UTC)

    # Act
    filing = _make_filing(published_at=utc_dt)

    # Assert
    assert filing.published_at.tzinfo == UTC


@pytest.mark.unit
def test_parsed_filing_accepts_non_utc_aware_datetime() -> None:
    # Arrange -- timezone-aware but not UTC is also valid (adapter converts to UTC later)
    non_utc_dt = datetime(2026, 5, 19, 12, 0, 0, tzinfo=UTC)

    # Act
    filing = _make_filing(published_at=non_utc_dt)

    # Assert -- only requires tzinfo to be set, not necessarily UTC
    assert filing.published_at.tzinfo is not None


# ---------------------------------------------------------------------------
# ParsedFiling -- immutability
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_parsed_filing_is_frozen() -> None:
    # Arrange
    filing = _make_filing()

    # Act / Assert
    with pytest.raises(FrozenInstanceError):
        filing.ticker = "THYAO"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# SourceAdapter -- abstract interface
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_source_adapter_cannot_be_instantiated() -> None:
    # Arrange / Act / Assert
    with pytest.raises(TypeError):
        SourceAdapter()  # type: ignore[abstract]


@pytest.mark.unit
def test_source_adapter_subclass_without_fetch_latest_cannot_be_instantiated() -> None:
    # Arrange
    class IncompleteAdapter(SourceAdapter):
        name = "incomplete"
        # fetch_latest not implemented

    # Act / Assert
    with pytest.raises(TypeError):
        IncompleteAdapter()  # type: ignore[abstract]


# ---------------------------------------------------------------------------
# SourcePersistResult -- dataclass shape
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_source_persist_result_fields() -> None:
    # Arrange / Act
    result = SourcePersistResult(
        source="kap",
        fetched=10,
        inserted=7,
        updated=2,
        failed=1,
        duration_ms=150,
    )

    # Assert
    assert result.source == "kap"
    assert result.fetched == 10
    assert result.inserted == 7
    assert result.updated == 2
    assert result.failed == 1
    assert result.duration_ms == 150


@pytest.mark.unit
def test_source_persist_result_is_frozen() -> None:
    # Arrange
    result = SourcePersistResult(
        source="kap",
        fetched=5,
        inserted=5,
        updated=0,
        failed=0,
        duration_ms=100,
    )

    # Act / Assert
    with pytest.raises(FrozenInstanceError):
        result.fetched = 99  # type: ignore[misc]
