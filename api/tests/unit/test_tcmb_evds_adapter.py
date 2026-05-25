"""Unit tests for TcmbEvdsAdapter.

All tests run in fixture mode -- no HTTP calls are made.
The adapter reads sample JSON files from tests/fixtures/tcmb_evds/.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.services.sources.base import ParsedFiling
from app.services.sources.tcmb_evds import _SERIES_CONFIG, TcmbEvdsAdapter

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _fixture_dir() -> Path:
    """Return the path to the tcmb_evds fixtures directory."""
    return Path(__file__).parent.parent / "fixtures" / "tcmb_evds"


def _make_adapter(
    api_key: str = "test-api-key-123",
    lookback_days: int = 7,
    fixture_dir: Path | None = None,
) -> TcmbEvdsAdapter:
    """Return a TcmbEvdsAdapter wired for fixture mode."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    return TcmbEvdsAdapter(
        http_client=mock_client,
        api_key=api_key,
        lookback_days=lookback_days,
        fixture_dir=fixture_dir or _fixture_dir(),
    )


# ---------------------------------------------------------------------------
# name class attribute
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_adapter_name_is_tcmb_evds() -> None:
    assert TcmbEvdsAdapter.name == "tcmb_evds"


# ---------------------------------------------------------------------------
# Constructor validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_constructor_rejects_empty_api_key() -> None:
    with pytest.raises(ValueError, match="API key"):
        TcmbEvdsAdapter(
            http_client=AsyncMock(spec=httpx.AsyncClient),
            api_key="",
            fixture_dir=_fixture_dir(),
        )


@pytest.mark.unit
def test_api_key_not_in_exception_message_when_constructor_validates() -> None:
    """Constructor ValueError must not leak any API key content in its message."""
    # Arrange -- use a non-empty key to confirm only empty raises; then check
    # that the empty-key error does not mention a key value.
    try:
        TcmbEvdsAdapter(
            http_client=AsyncMock(spec=httpx.AsyncClient),
            api_key="",
            fixture_dir=_fixture_dir(),
        )
    except ValueError as exc:
        # The error message should not contain any secret. Since the key is
        # empty here, we verify the message has no placeholder that could
        # accidentally be formatted with a real key in future code changes.
        assert "API key" in str(exc)
        # Confirm the word "secret" or the key value itself is not present.
        assert "secret-value" not in str(exc)
    else:
        pytest.fail("Expected ValueError was not raised")


# ---------------------------------------------------------------------------
# fetch_latest -- fixture mode, monthly
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_fetch_latest_reads_monthly_fixture_returns_three_filings() -> None:
    # Arrange -- use an adapter with only monthly fixture data by overriding
    # series config to a single monthly series.
    adapter = _make_adapter()

    # Act -- fetch only TP.FG.J0 by reading the monthly fixture directly
    raw_data = adapter._read_fixture(5)  # _FREQ_MONTHLY = 5
    items = raw_data.get("items", [])
    filings = adapter._parse_series_items(
        items=items,
        series_code="TP.FG.J0",
        indicator_label="TUFE",
        unit="endeks",
    )

    # Assert -- fixture has 3 items
    assert len(filings) == 3
    assert all(isinstance(f, ParsedFiling) for f in filings)


# ---------------------------------------------------------------------------
# fetch_latest -- all 4 series in fixture mode
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_fetch_latest_all_series_returns_aggregated_filings_when_fixture_mode() -> None:
    # Arrange
    adapter = _make_adapter()

    # Act
    filings = await adapter.fetch_latest(limit=100)

    # Assert -- 3 monthly + 5 daily + 4 weekly (TP_PY_P01_W) + 4 weekly (TP_AB_A1) = 16
    assert len(filings) == 16
    assert all(isinstance(f, ParsedFiling) for f in filings)
    assert all(f.source == "tcmb_evds" for f in filings)


# ---------------------------------------------------------------------------
# ParsedFiling field correctness
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_parsed_filing_has_timezone_aware_published_at_when_parsed() -> None:
    # Arrange
    adapter = _make_adapter()

    # Act
    filings = await adapter.fetch_latest(limit=100)

    # Assert -- every filing has a timezone-aware published_at
    for f in filings:
        assert f.published_at.tzinfo is not None, f"published_at is naive for {f.external_id}"


@pytest.mark.unit
async def test_external_id_format_is_source_code_yyyymmdd_when_parsed() -> None:
    # Arrange -- parse monthly fixture which has 01-05-2026 -> 20260501
    adapter = _make_adapter()
    raw_data = adapter._read_fixture(5)  # monthly
    items = raw_data.get("items", [])
    filings = adapter._parse_series_items(
        items=items,
        series_code="TP.FG.J0",
        indicator_label="TUFE",
        unit="endeks",
    )

    # Assert -- last item is 01-05-2026
    may_filing = next(
        (f for f in filings if "20260501" in f.external_id),
        None,
    )
    assert may_filing is not None, (
        f"Expected 20260501 filing, got {[f.external_id for f in filings]}"
    )
    assert may_filing.external_id == "tcmb_evds:TP.FG.J0:20260501"


@pytest.mark.unit
async def test_summary_contains_label_value_unit_date_when_parsed() -> None:
    # Arrange
    adapter = _make_adapter()
    raw_data = adapter._read_fixture(5)  # monthly
    items = raw_data.get("items", [])
    filings = adapter._parse_series_items(
        items=items,
        series_code="TP.FG.J0",
        indicator_label="TUFE",
        unit="endeks",
    )

    # Act -- check any filing's content
    assert len(filings) > 0
    filing = filings[0]

    # Assert -- summary has label, value, unit, date
    assert "TUFE" in (filing.content or "")
    assert "endeks" in (filing.content or "")
    assert "2026-" in (filing.content or "")


# ---------------------------------------------------------------------------
# Malformed data handling
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_invalid_date_skipped_with_warning_log_when_malformed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    adapter = _make_adapter()
    warning_spy = MagicMock()
    monkeypatch.setattr("app.services.sources.tcmb_evds.logger.warning", warning_spy)

    bad_items = [
        {"Tarih": "not-a-date", "TP_FG_J0": "4521.32"},
        {"Tarih": "01-05-2026", "TP_FG_J0": "4521.32"},
    ]

    # Act
    filings = adapter._parse_series_items(
        items=bad_items,
        series_code="TP.FG.J0",
        indicator_label="TUFE",
        unit="endeks",
    )

    # Assert -- bad row skipped, good row parsed
    assert len(filings) == 1
    warning_spy.assert_called()
    assert any(c.args[0] == "tcmb_evds_invalid_date" for c in warning_spy.call_args_list)


@pytest.mark.unit
def test_missing_value_skipped_with_warning_when_dash_placeholder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    adapter = _make_adapter()
    warning_spy = MagicMock()
    monkeypatch.setattr("app.services.sources.tcmb_evds.logger.warning", warning_spy)

    dash_items = [
        {"Tarih": "01-05-2026", "TP_FG_J0": "-"},
        {"Tarih": "01-04-2026", "TP_FG_J0": "4456.88"},
    ]

    # Act
    filings = adapter._parse_series_items(
        items=dash_items,
        series_code="TP.FG.J0",
        indicator_label="TUFE",
        unit="endeks",
    )

    # Assert -- dash row skipped
    assert len(filings) == 1
    warning_spy.assert_called()
    assert any(c.args[0] == "tcmb_evds_missing_value" for c in warning_spy.call_args_list)


@pytest.mark.unit
async def test_empty_response_returns_no_filings() -> None:
    # Arrange -- inject items from empty_response.json manually
    adapter = _make_adapter()

    # Act
    filings = adapter._parse_series_items(
        items=[],
        series_code="TP.FG.J0",
        indicator_label="TUFE",
        unit="endeks",
    )

    # Assert
    assert filings == []


# ---------------------------------------------------------------------------
# API key security -- never appears in logs
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_api_key_not_in_warning_log_when_value_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The API key string must never appear in any warning log call args."""
    # Arrange
    secret_key = "super-secret-evds-key-do-not-log"
    adapter = _make_adapter(api_key=secret_key)
    warning_spy = MagicMock()
    monkeypatch.setattr("app.services.sources.tcmb_evds.logger.warning", warning_spy)

    bad_items = [
        {"Tarih": "bad-date", "TP_FG_J0": "not-a-float"},
        {"Tarih": "01-05-2026", "TP_FG_J0": "not-a-float"},
    ]

    # Act
    adapter._parse_series_items(
        items=bad_items,
        series_code="TP.FG.J0",
        indicator_label="TUFE",
        unit="endeks",
    )

    # Assert -- secret key string never appears in any warning call
    all_call_str = str(warning_spy.call_args_list)
    assert secret_key not in all_call_str, "API key leaked into warning log calls"


# ---------------------------------------------------------------------------
# fetch_latest -- per-series fault isolation
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_fetch_latest_continues_when_one_series_http_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When one series raises after tenacity exhaustion, the other three continue."""
    # Arrange
    adapter = _make_adapter()

    # The first series code in _SERIES_CONFIG is the one that will fail.
    failing_series_code = _SERIES_CONFIG[0][0]

    # Build a real _fetch_series that only fails for the targeted series.
    original_fetch_series = adapter._fetch_series

    async def _patched_fetch_series(
        series_code: str,
        **kwargs: object,
    ) -> list[ParsedFiling]:
        if series_code == failing_series_code:
            # Simulate tenacity exhaustion re-raising the transport error.
            raise httpx.TransportError("simulated network failure")
        return await original_fetch_series(series_code=series_code, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(adapter, "_fetch_series", _patched_fetch_series)

    error_spy = MagicMock()
    monkeypatch.setattr("app.services.sources.tcmb_evds.logger.error", error_spy)

    # Act
    filings = await adapter.fetch_latest(limit=100)

    # Assert -- 3 remaining series produce filings (16 total - monthly's 3 = 13)
    assert len(filings) == 13
    assert all(isinstance(f, ParsedFiling) for f in filings)

    # Assert -- error was logged with the right event name
    error_spy.assert_called()
    assert any(c.args[0] == "tcmb_evds_series_skipped" for c in error_spy.call_args_list), (
        f"Expected tcmb_evds_series_skipped event, got: {error_spy.call_args_list}"
    )
