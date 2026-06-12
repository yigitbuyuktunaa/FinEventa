"""Unit tests for historical_context service reliability gating.

These tests monkeypatch repositories so they run without PostgreSQL. Integration
coverage for the same endpoint lives in tests/integration/test_historical_context_endpoint.py.
"""

from types import SimpleNamespace
from typing import Any

import pytest

from app.schemas.reactions import LOW_CONFIDENCE_THRESHOLD
from app.services import historical_context


class _FakeKapRepo:
    filing: SimpleNamespace | None = None

    def __init__(self, session: object) -> None:
        self._session = session

    async def get_by_id_with_enrichment(self, filing_id: int) -> SimpleNamespace | None:
        return self.filing


class _FakeReactionRepo:
    broad_raw: dict[str, Any] = {"count": 0}
    ticker_raw: dict[str, Any] = {"count": 0}

    def __init__(self, session: object) -> None:
        self._session = session

    async def cohort_stats(
        self,
        *,
        source: str,
        basis_column: str,
        basis_value: str,
        ticker: str | None = None,
        min_n: int = 1,
    ) -> dict[str, Any]:
        return self.ticker_raw if ticker is not None else self.broad_raw


def _patch_repositories(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(historical_context, "KapNotificationRepository", _FakeKapRepo)
    monkeypatch.setattr(historical_context, "FilingReactionRepository", _FakeReactionRepo)


def _filing(
    *,
    source: str = "sec_edgar",
    ticker: str | None = "AAPL",
    category: str = "corporate_action",
    event_subtype: str | None = "share_buyback",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=42,
        source=source,
        ticker=ticker,
        enrichment=SimpleNamespace(category=category, event_subtype=event_subtype),
    )


def _raw_stats(count: int) -> dict[str, Any]:
    return {
        "count": count,
        "mean": 0.01,
        "stddev": 0.02,
        "p10": -0.01,
        "p25": -0.005,
        "p50": 0.001,
        "p75": 0.006,
        "p90": 0.02,
        "share_positive": 0.6,
        "share_negative": 0.3,
    }


@pytest.mark.unit
async def test_historical_context_hides_stats_when_sample_below_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    _patch_repositories(monkeypatch)
    _FakeKapRepo.filing = _filing()
    _FakeReactionRepo.broad_raw = _raw_stats(LOW_CONFIDENCE_THRESHOLD - 1)
    _FakeReactionRepo.ticker_raw = _raw_stats(5)

    # Act
    result = await historical_context.build_historical_context(
        filing_id=42,
        session=object(),  # type: ignore[arg-type]
    )

    # Assert
    assert result.sample_size == LOW_CONFIDENCE_THRESHOLD - 1
    assert result.stats is None
    assert result.ticker_cut is None
    assert result.low_confidence is True
    assert result.reason == "cohort sample size below reliability threshold"


@pytest.mark.unit
async def test_historical_context_returns_stats_when_sample_reaches_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    _patch_repositories(monkeypatch)
    _FakeKapRepo.filing = _filing()
    _FakeReactionRepo.broad_raw = _raw_stats(LOW_CONFIDENCE_THRESHOLD)
    _FakeReactionRepo.ticker_raw = _raw_stats(8)

    # Act
    result = await historical_context.build_historical_context(
        filing_id=42,
        session=object(),  # type: ignore[arg-type]
    )

    # Assert
    assert result.sample_size == LOW_CONFIDENCE_THRESHOLD
    assert result.stats is not None
    assert result.stats.mean == 0.01
    assert result.ticker_cut is not None
    assert result.low_confidence is False
    assert result.reason is None


@pytest.mark.unit
async def test_historical_context_preserves_non_sec_insufficient_data_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    _patch_repositories(monkeypatch)
    _FakeKapRepo.filing = _filing(source="kap", ticker="AKBNK")
    _FakeReactionRepo.broad_raw = {"count": 0}
    _FakeReactionRepo.ticker_raw = {"count": 0}

    # Act
    result = await historical_context.build_historical_context(
        filing_id=42,
        session=object(),  # type: ignore[arg-type]
    )

    # Assert
    assert result.sample_size == 0
    assert result.stats is None
    assert result.ticker_cut is None
    assert result.low_confidence is True
    assert result.reason is not None
    assert "source" in result.reason
