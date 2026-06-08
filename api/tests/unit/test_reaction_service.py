"""Unit tests for the market-reaction computation service.

No DB, no network. A FakePriceProvider returns canned pandas Series.
All tests are pure-function checks on the math and ET cutoff logic.

Coverage targets:
  - event_day_candidate: before/at/after 16:00 ET, DST summer+winter, UTC-to-ET
  - compute_window_returns: correct [0,+1] and [0,0] windows, abnormal=stock-bench,
    snap-forward on weekends/holidays, None when t-1 or t+1 is missing
  - compute_reaction_for_filing: computed on good data, unavailable on missing ticker
    / no stock series / unformable window
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time

import pandas as pd
import pytest

from app.services.prices.base import PriceProvider
from app.services.prices.reaction_service import (
    REASON_NO_STOCK_DATA,
    REASON_NO_TICKER,
    REASON_WINDOW_UNAVAILABLE,
    compute_reaction_for_filing,
    compute_window_returns,
    event_day_candidate,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_CUTOFF_ET = time(16, 0)


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    """Build a UTC-aware datetime."""
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def _close_series(prices: dict[date, float]) -> pd.Series:
    """Build a tz-naive, normalized DatetimeIndex Series from a date->price dict."""
    index = pd.to_datetime(list(prices.keys())).normalize()
    return pd.Series(list(prices.values()), index=index, dtype=float)


# ---------------------------------------------------------------------------
# FakePriceProvider
# ---------------------------------------------------------------------------


class FakePriceProvider(PriceProvider):
    """Canned price provider for unit tests -- no network."""

    def __init__(self, data: dict[str, pd.Series | None]) -> None:
        # Maps symbol -> Series (or None for "not found")
        self._data = data

    async def get_daily_closes(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> pd.Series | None:
        return self._data.get(symbol)


# ---------------------------------------------------------------------------
# Minimal Settings stub
# ---------------------------------------------------------------------------


class _FakeSettings:
    """Minimal settings stub -- only the fields consumed by compute_reaction_for_filing."""

    REACTION_BENCHMARK: str = "SPY"
    REACTION_AFTER_CLOSE_CUTOFF_ET: time = _CUTOFF_ET
    REACTION_PRICE_BUFFER_DAYS: int = 15


# ---------------------------------------------------------------------------
# Minimal KapNotification stub
# ---------------------------------------------------------------------------


class _FakeFiling:
    """Minimal ORM-like object for unit tests (no SQLAlchemy)."""

    def __init__(
        self,
        notification_id: int,
        published_at: datetime,
        ticker: str | None,
    ) -> None:
        self.id = notification_id
        self.published_at = published_at
        self.ticker = ticker


# ---------------------------------------------------------------------------
# Tests: event_day_candidate
# ---------------------------------------------------------------------------


class TestEventDayCandidate:
    def test_before_cutoff_returns_same_day(self) -> None:
        # 15:59 ET -- just before the 16:00 cutoff
        # Use a winter date so ET = UTC-5; 20:59 UTC = 15:59 ET.
        published = _utc(2024, 1, 15, 20, 59)
        result = event_day_candidate(published, _CUTOFF_ET)
        assert result == date(2024, 1, 15)

    def test_at_cutoff_returns_next_day(self) -> None:
        # Exactly 16:00 ET; 21:00 UTC in winter (EST = UTC-5).
        published = _utc(2024, 1, 15, 21, 0)
        result = event_day_candidate(published, _CUTOFF_ET)
        assert result == date(2024, 1, 16)

    def test_after_cutoff_returns_next_day(self) -> None:
        # 17:00 ET; 22:00 UTC in winter.
        published = _utc(2024, 1, 15, 22, 0)
        result = event_day_candidate(published, _CUTOFF_ET)
        assert result == date(2024, 1, 16)

    def test_midnight_utc_is_previous_evening_et(self) -> None:
        # 00:00 UTC on Jan 16 = 19:00 ET Jan 15 (winter). >= cutoff -> Jan 16.
        published = _utc(2024, 1, 16, 0, 0)
        result = event_day_candidate(published, _CUTOFF_ET)
        assert result == date(2024, 1, 16)

    def test_dst_summer_before_cutoff(self) -> None:
        # Summer: EDT = UTC-4. 19:59 UTC = 15:59 EDT -- before cutoff.
        published = _utc(2024, 7, 10, 19, 59)
        result = event_day_candidate(published, _CUTOFF_ET)
        assert result == date(2024, 7, 10)

    def test_dst_summer_at_cutoff(self) -> None:
        # Summer: EDT = UTC-4. 20:00 UTC = 16:00 EDT -- at cutoff -> next day.
        published = _utc(2024, 7, 10, 20, 0)
        result = event_day_candidate(published, _CUTOFF_ET)
        assert result == date(2024, 7, 11)

    def test_dst_winter_before_cutoff(self) -> None:
        # Winter: EST = UTC-5. 20:59 UTC = 15:59 EST -- before cutoff.
        published = _utc(2024, 12, 10, 20, 59)
        result = event_day_candidate(published, _CUTOFF_ET)
        assert result == date(2024, 12, 10)

    def test_dst_winter_at_cutoff(self) -> None:
        # Winter: EST = UTC-5. 21:00 UTC = 16:00 EST -- at cutoff -> next day.
        published = _utc(2024, 12, 10, 21, 0)
        result = event_day_candidate(published, _CUTOFF_ET)
        assert result == date(2024, 12, 11)

    def test_naive_datetime_raises(self) -> None:
        naive = datetime(2024, 1, 15, 20, 59)  # no tzinfo
        with pytest.raises(ValueError, match="timezone-aware"):
            event_day_candidate(naive, _CUTOFF_ET)

    def test_dst_transition_spring_forward(self) -> None:
        # 2024 DST spring-forward: clocks advance at 02:00 EST on 2024-03-10.
        # 20:00 UTC on 2024-03-10 = 16:00 EDT (UTC-4 after spring-forward) -> next day.
        published = _utc(2024, 3, 10, 20, 0)
        result = event_day_candidate(published, _CUTOFF_ET)
        assert result == date(2024, 3, 11)


# ---------------------------------------------------------------------------
# Tests: compute_window_returns
# ---------------------------------------------------------------------------

# Shared test series: a simple 5-day trading week (Mon-Fri).
_MON = date(2024, 1, 8)
_TUE = date(2024, 1, 9)
_WED = date(2024, 1, 10)
_THU = date(2024, 1, 11)
_FRI = date(2024, 1, 12)

_STOCK_PRICES: dict[date, float] = {
    _MON: 100.0,
    _TUE: 102.0,
    _WED: 105.0,
    _THU: 108.0,
    _FRI: 107.0,
}
_BENCH_PRICES: dict[date, float] = {
    _MON: 400.0,
    _TUE: 402.0,
    _WED: 404.0,
    _THU: 406.0,
    _FRI: 405.0,
}


class TestComputeWindowReturns:
    def setup_method(self) -> None:
        self.stock = _close_series(_STOCK_PRICES)
        self.bench = _close_series(_BENCH_PRICES)

    def test_correct_0_1_window_denominator(self) -> None:
        # Event on TUE: t-1=MON, t=TUE, t+1=WED.
        # [0,+1] = close[WED] / close[MON] - 1 = 105/100 - 1 = 0.05
        # NOT close[WED] / close[TUE] - 1 (that would be 105/102 - 1 ~ 0.0294)
        result = compute_window_returns(self.stock, self.bench, _TUE)
        assert result is not None
        stock_0_1 = 105.0 / 100.0 - 1.0  # = 0.05
        bench_0_1 = 404.0 / 400.0 - 1.0  # = 0.01
        assert abs(result.abnormal_return_0_1 - (stock_0_1 - bench_0_1)) < 1e-9

    def test_correct_0_0_window(self) -> None:
        # [0,0] = close[TUE] / close[MON] - 1 = 102/100 - 1 = 0.02
        result = compute_window_returns(self.stock, self.bench, _TUE)
        assert result is not None
        stock_0_0 = 102.0 / 100.0 - 1.0  # = 0.02
        bench_0_0 = 402.0 / 400.0 - 1.0  # = 0.005
        assert abs(result.abnormal_return_0_0 - (stock_0_0 - bench_0_0)) < 1e-9

    def test_abnormal_equals_stock_minus_bench(self) -> None:
        # Candidate = WED -> t=0 (WED), t-1=TUE, t+1=THU.
        # [0,+1] uses t-1 as denominator: stock=close[THU]/close[TUE]-1, same for bench.
        result = compute_window_returns(self.stock, self.bench, _WED)
        assert result is not None
        stock_0_1 = self.stock[pd.Timestamp(_THU)] / self.stock[pd.Timestamp(_TUE)] - 1.0
        bench_0_1 = self.bench[pd.Timestamp(_THU)] / self.bench[pd.Timestamp(_TUE)] - 1.0
        expected = stock_0_1 - bench_0_1
        assert abs(result.abnormal_return_0_1 - expected) < 1e-9

    def test_trading_dates_populated_correctly(self) -> None:
        result = compute_window_returns(self.stock, self.bench, _TUE)
        assert result is not None
        assert result.prev_trading_date == _MON
        assert result.event_date == _TUE
        assert result.next_trading_date == _WED

    def test_snap_forward_on_weekend(self) -> None:
        # SAT 2024-01-13 is not in the series; should snap to MON 2024-01-15.
        # But our series only goes to FRI 2024-01-12 and the next trading day
        # after FRI (MON) is beyond the series, so this will return None.
        # Test instead with a candidate that lands on a gap within the series
        # by providing a larger series.
        extended = _close_series(
            {
                date(2024, 1, 8): 100.0,  # MON
                date(2024, 1, 9): 102.0,  # TUE
                # WED skipped (holiday)
                date(2024, 1, 11): 108.0,  # THU
                date(2024, 1, 12): 107.0,  # FRI
                date(2024, 1, 15): 110.0,  # MON next week
            }
        )
        bench_ext = _close_series(
            {
                date(2024, 1, 8): 400.0,
                date(2024, 1, 9): 402.0,
                date(2024, 1, 11): 406.0,
                date(2024, 1, 12): 405.0,
                date(2024, 1, 15): 408.0,
            }
        )
        # Candidate is WED 2024-01-10 (not in series); snaps to THU 2024-01-11.
        result = compute_window_returns(extended, bench_ext, date(2024, 1, 10))
        assert result is not None
        assert result.event_date == date(2024, 1, 11)  # snapped from WED to THU
        assert result.prev_trading_date == date(2024, 1, 9)
        assert result.next_trading_date == date(2024, 1, 12)

    def test_returns_none_when_no_prev_trading_day(self) -> None:
        # Candidate is the first day in the series: no t-1 exists.
        result = compute_window_returns(self.stock, self.bench, _MON)
        assert result is None

    def test_returns_none_when_no_next_trading_day(self) -> None:
        # Candidate is the last day in the series: no t+1 exists.
        result = compute_window_returns(self.stock, self.bench, _FRI)
        assert result is None

    def test_returns_none_when_candidate_beyond_series(self) -> None:
        result = compute_window_returns(self.stock, self.bench, date(2025, 1, 1))
        assert result is None

    def test_returns_none_when_benchmark_missing_event_date(self) -> None:
        # Benchmark has a gap on THU; if the stock event lands on THU the
        # benchmark lookup will fail.
        bench_gap = _close_series(
            {
                _MON: 400.0,
                _TUE: 402.0,
                _WED: 404.0,
                # THU missing
                _FRI: 405.0,
            }
        )
        # Stock event on THU -> benchmark lookup for THU raises KeyError -> None.
        result = compute_window_returns(self.stock, bench_gap, _THU)
        assert result is None


# ---------------------------------------------------------------------------
# Tests: compute_reaction_for_filing
# ---------------------------------------------------------------------------


class TestComputeReactionForFiling:
    """Tests for the async compute_reaction_for_filing orchestrator."""

    def _settings(self) -> _FakeSettings:
        return _FakeSettings()

    async def test_computed_outcome_on_good_data(self) -> None:
        # Filing published well before the cutoff on TUE.
        # 14:00 ET on 2024-01-09 (TUE winter) = 19:00 UTC.
        published = _utc(2024, 1, 9, 19, 0)
        filing = _FakeFiling(notification_id=1, published_at=published, ticker="AAPL")

        stock = _close_series(_STOCK_PRICES)
        bench = _close_series(_BENCH_PRICES)

        provider = FakePriceProvider({"AAPL": stock})
        outcome = await compute_reaction_for_filing(  # type: ignore[arg-type]
            filing=filing,  # type: ignore[arg-type]
            provider=provider,
            benchmark_series=bench,
            settings=self._settings(),  # type: ignore[arg-type]
        )

        assert outcome.computed is not None
        assert outcome.unavailable_reason is None
        # event day = TUE (14:00 ET < 16:00); t-1=MON, t+1=WED
        assert outcome.computed.event_date == _TUE
        assert outcome.computed.prev_trading_date == _MON
        assert outcome.computed.next_trading_date == _WED

    async def test_unavailable_when_no_ticker(self) -> None:
        published = _utc(2024, 1, 9, 19, 0)
        filing = _FakeFiling(notification_id=2, published_at=published, ticker=None)
        provider = FakePriceProvider({})
        bench = _close_series(_BENCH_PRICES)

        outcome = await compute_reaction_for_filing(  # type: ignore[arg-type]
            filing=filing,  # type: ignore[arg-type]
            provider=provider,
            benchmark_series=bench,
            settings=self._settings(),  # type: ignore[arg-type]
        )

        assert outcome.computed is None
        assert outcome.unavailable_reason == REASON_NO_TICKER

    async def test_unavailable_when_no_stock_series(self) -> None:
        published = _utc(2024, 1, 9, 19, 0)
        filing = _FakeFiling(notification_id=3, published_at=published, ticker="UNKN")
        provider = FakePriceProvider({"UNKN": None})  # provider returns None
        bench = _close_series(_BENCH_PRICES)

        outcome = await compute_reaction_for_filing(  # type: ignore[arg-type]
            filing=filing,  # type: ignore[arg-type]
            provider=provider,
            benchmark_series=bench,
            settings=self._settings(),  # type: ignore[arg-type]
        )

        assert outcome.computed is None
        assert outcome.unavailable_reason == REASON_NO_STOCK_DATA

    async def test_unavailable_when_window_unformable(self) -> None:
        # Stock series has only one day so t-1 and t+1 cannot both exist.
        published = _utc(2024, 1, 9, 19, 0)
        filing = _FakeFiling(notification_id=4, published_at=published, ticker="THIN")
        thin_stock = _close_series({_TUE: 100.0})
        provider = FakePriceProvider({"THIN": thin_stock})
        bench = _close_series(_BENCH_PRICES)

        outcome = await compute_reaction_for_filing(  # type: ignore[arg-type]
            filing=filing,  # type: ignore[arg-type]
            provider=provider,
            benchmark_series=bench,
            settings=self._settings(),  # type: ignore[arg-type]
        )

        assert outcome.computed is None
        assert outcome.unavailable_reason == REASON_WINDOW_UNAVAILABLE

    async def test_after_close_filing_pushed_to_next_day(self) -> None:
        # 17:00 ET on MON (2024-01-08, winter) = 22:00 UTC. Candidate -> TUE.
        published = _utc(2024, 1, 8, 22, 0)
        filing = _FakeFiling(notification_id=5, published_at=published, ticker="AAPL")

        stock = _close_series(_STOCK_PRICES)
        bench = _close_series(_BENCH_PRICES)

        provider = FakePriceProvider({"AAPL": stock})
        outcome = await compute_reaction_for_filing(  # type: ignore[arg-type]
            filing=filing,  # type: ignore[arg-type]
            provider=provider,
            benchmark_series=bench,
            settings=self._settings(),  # type: ignore[arg-type]
        )

        assert outcome.computed is not None
        # Event date is TUE (pushed from MON because filing was after 16:00 ET)
        assert outcome.computed.event_date == _TUE
        assert outcome.computed.prev_trading_date == _MON
        assert outcome.computed.next_trading_date == _WED

    async def test_empty_stock_series_returns_unavailable(self) -> None:
        published = _utc(2024, 1, 9, 19, 0)
        filing = _FakeFiling(notification_id=6, published_at=published, ticker="EMPTY")
        # Empty series (still a Series, just empty)
        empty = pd.Series([], dtype=float, index=pd.DatetimeIndex([]))
        provider = FakePriceProvider({"EMPTY": empty})
        bench = _close_series(_BENCH_PRICES)

        outcome = await compute_reaction_for_filing(  # type: ignore[arg-type]
            filing=filing,  # type: ignore[arg-type]
            provider=provider,
            benchmark_series=bench,
            settings=self._settings(),  # type: ignore[arg-type]
        )

        assert outcome.computed is None
        assert outcome.unavailable_reason == REASON_NO_STOCK_DATA
