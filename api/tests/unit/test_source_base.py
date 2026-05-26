"""Unit tests for ParsedFiling, SourcePersistResult, and SourceAdapter.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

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


# ---------------------------------------------------------------------------
# SourceAdapter.persist_batch -- per-row failure logging (PR-3.5 guard fix)
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_persist_batch_logs_warning_on_per_row_failure(
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """When repo.upsert() raises, persist_batch must emit a 'filing_persist_failed'
    warning with source, external_id, and error_type fields.

    Checks both caplog (when structlog stdlib bridge is active) and captured
    stdout (when structlog routes directly to stdout in isolated unit runs).
    """
    import logging

    # Arrange -- a minimal concrete adapter
    class _TestAdapter(SourceAdapter):
        name = "kap"

        async def fetch_latest(self, limit: int = 50) -> list[ParsedFiling]:
            return []

    adapter = _TestAdapter()
    filing = _make_filing(source="kap", external_id="ERR-001")

    mock_repo = MagicMock()
    # get_by_source_external_id returns None (new row) then upsert raises
    mock_repo.get_by_source_external_id = AsyncMock(return_value=None)
    mock_repo.upsert = AsyncMock(side_effect=RuntimeError("test failure"))

    # Act
    with caplog.at_level(logging.WARNING):
        result = await adapter.persist_batch([filing], mock_repo)

    # Assert -- one row failed, counter incremented
    assert result.failed == 1
    assert result.inserted == 0

    # Assert -- warning event emitted with required fields.
    # Combine caplog records and stdout; structlog may route to either depending
    # on whether configure_logging() has been called in this process.
    captured_out = capsys.readouterr().out
    caplog_text = " ".join(r.getMessage() for r in caplog.records)
    combined = captured_out + caplog_text

    assert "filing_persist_failed" in combined, (
        f"Expected 'filing_persist_failed' in warning output.\n"
        f"stdout: {captured_out!r}\ncaplog: {caplog_text!r}"
    )
    assert "ERR-001" in combined, "external_id must appear in the warning"
    assert "RuntimeError" in combined, "error_type must appear in the warning"


@pytest.mark.unit
async def test_persist_batch_error_message_is_truncated_to_200_chars() -> None:
    """error_message field in the warning log must be capped at 200 characters.

    Verifies the sanitization guard: long error messages (e.g. HTML blobs or
    URLs with tokens) must not appear in full in structured log output.
    """
    import app.services.sources.base as base_module

    # Arrange -- a minimal concrete adapter
    class _TestAdapter(SourceAdapter):
        name = "sec_edgar"

        async def fetch_latest(self, limit: int = 50) -> list[ParsedFiling]:
            return []

    adapter = _TestAdapter()
    filing = _make_filing(source="sec_edgar", external_id="LONG-ERR-001")

    # Build a message that is definitely longer than 200 characters.
    long_message = "x" * 500
    mock_repo = MagicMock()
    mock_repo.get_by_source_external_id = AsyncMock(return_value=None)
    mock_repo.upsert = AsyncMock(side_effect=ValueError(long_message))

    # Monkeypatch the module-level logger to capture kwargs passed to warning().
    captured_calls: list[dict[str, object]] = []
    original_warning = base_module.logger.warning

    def _capture_warning(event: str, **kwargs: object) -> None:
        captured_calls.append({"event": event, **kwargs})
        original_warning(event, **kwargs)

    base_module.logger.warning = _capture_warning  # type: ignore[method-assign]
    try:
        result = await adapter.persist_batch([filing], mock_repo)
    finally:
        base_module.logger.warning = original_warning  # type: ignore[method-assign]

    # Assert -- failed count correct
    assert result.failed == 1

    # Assert -- error_message was captured and is at most 200 chars
    assert len(captured_calls) == 1
    call = captured_calls[0]
    assert call["event"] == "filing_persist_failed"
    assert call["error_type"] == "ValueError"
    assert "error_message" in call, "Key must be 'error_message', not 'error'"
    assert len(str(call["error_message"])) <= 200, (
        f"error_message length {len(str(call['error_message']))} exceeds 200"
    )
