"""Market-reaction computation service.

Ported from fineventa-eval/src/prices.py with two key changes:

1. ET cutoff uses published_at (UTC, timezone-aware) converted to America/New_York
   via zoneinfo.ZoneInfo. The eval used a raw acceptance_datetime string that was
   parsed as naive ET, silently ignoring DST. zoneinfo handles DST correctly.

2. The worker passes the KapNotification ORM object; there is no separate
   acceptance_datetime column, so published_at is the sole timestamp source.

Window definition (load-bearing, DO NOT change):
  [0,+1] = close[t+1] / close[t-1] - 1  (t-1 close to t+1 close)
  [0, 0] = close[t]   / close[t-1] - 1  (t-1 close to t   close)

The [0,+1] window is intentionally based on close[t-1] as the denominator,
NOT close[t]. Using close[t] as the denominator would skip the event-day
reaction (t-1 -> t) and capture only the next-day drift, which the eval
showed can manufacture a spurious negative result via post-news reversal.
This was a real bug in an earlier eval version; this comment is here so the
window definition is never accidentally "fixed" back to the wrong form.

abnormal_return = stock_window_return - benchmark_window_return
  (market-adjusted, alpha=0, beta=1)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import pandas as pd

from app.utils.logging import get_logger

if TYPE_CHECKING:
    from app.config import Settings
    from app.db.models import KapNotification
    from app.services.prices.base import PriceProvider

_ET = ZoneInfo("America/New_York")

logger = get_logger(__name__)

# Outcome reasons for unavailable reactions.
REASON_NO_TICKER = "no ticker"
REASON_NO_STOCK_DATA = "no stock price data"
REASON_WINDOW_UNAVAILABLE = "window unavailable"


@dataclass(frozen=True)
class ReactionComputation:
    """Successful window computation result (no DB, purely in-memory)."""

    event_date: date
    prev_trading_date: date
    next_trading_date: date
    abnormal_return_0_1: float
    abnormal_return_0_0: float


@dataclass(frozen=True)
class ReactionOutcome:
    """Final outcome for a single filing: either computed or unavailable."""

    computed: ReactionComputation | None
    unavailable_reason: str | None


def event_day_candidate(published_at_utc: datetime, cutoff_et: time) -> date:
    """Return the candidate event date for a filing, applying the ET cutoff rule.

    Args:
        published_at_utc: Timezone-aware UTC datetime (KapNotification.published_at).
        cutoff_et:        After-close cutoff in ET wall-clock time (e.g. time(16, 0)).

    Returns:
        If the ET wall-clock time of the filing is >= cutoff_et, the NEXT
        calendar day. Otherwise the filing's calendar date in ET.

    Notes on zoneinfo vs the eval:
        The eval parsed acceptance_datetime as a naive ET string (the 'Z' suffix
        was stripped but the value was Eastern Time in practice -- a documented
        limitation). Here we convert the UTC timestamp via ZoneInfo("America/New_York"),
        which correctly accounts for DST transitions. A filing published at
        2024-03-10T20:00:00Z converts to 16:00 ET (EST -> EDT changeover day)
        using this method; the naive-ET approach would be off by an hour.
    """
    if published_at_utc.tzinfo is None:
        raise ValueError("published_at_utc must be timezone-aware")

    # Convert from UTC to Eastern Time (handles EST/EDT automatically).
    et_dt = published_at_utc.astimezone(_ET)
    et_time = et_dt.time()
    et_date = et_dt.date()

    if et_time >= cutoff_et:
        return et_date + timedelta(days=1)
    return et_date


def compute_window_returns(
    stock: pd.Series,
    benchmark: pd.Series,
    candidate: date,
) -> ReactionComputation | None:
    """Compute [0,+1] and [0,0] abnormal returns for a candidate event date.

    The candidate date is snapped forward to the first trading day on/after it
    (that is t=0). Both t-1 and t+1 must exist in both the stock and benchmark
    series; if either is missing, returns None.

    Window definition (load-bearing):
        [0,+1] = close[t+1] / close[t-1] - 1   (includes event-day reaction)
        [0, 0] = close[t]   / close[t-1] - 1   (event-day only, robustness)

    The denominator is close[t-1] for both windows. Using close[t] as the
    denominator for [0,+1] would skip the event-day reaction and capture only
    next-day drift -- this is a real bug that was present in an earlier eval
    version and manufactured a spurious negative result via post-news reversal.

    Args:
        stock:     Date-indexed adjusted-close Series (tz-naive, normalized index).
        benchmark: Same format as stock; must share the same trading calendar.
        candidate: Calendar date of the filing event (output of event_day_candidate).

    Returns:
        ReactionComputation on success, None when the window cannot be formed.
    """
    candidate_ts = pd.Timestamp(candidate)
    idx = stock.index

    # Snap candidate forward to first trading day on/after it (t=0).
    pos = int(idx.searchsorted(candidate_ts))

    # Need positions pos-1 (t-1), pos (t=0), pos+1 (t+1) all in bounds.
    if pos == 0 or pos >= len(idx) or pos + 1 >= len(idx):
        return None

    prev_ts = idx[pos - 1]
    event_ts = idx[pos]
    next_ts = idx[pos + 1]

    sp_prev = float(stock.iloc[pos - 1])
    sp_event = float(stock.iloc[pos])
    sp_next = float(stock.iloc[pos + 1])

    if sp_prev == 0:
        return None

    # Benchmark must contain the SAME calendar dates as the stock event window.
    try:
        bp_prev = float(benchmark.loc[prev_ts])
        bp_event = float(benchmark.loc[event_ts])
        bp_next = float(benchmark.loc[next_ts])
    except KeyError:
        return None

    if bp_prev == 0:
        return None

    # [0,+1]: t-1 close -> t+1 close (includes the event-day reaction t-1 -> t).
    # WARNING: do NOT change the denominator to close[t]. See module docstring.
    stock_0_1 = sp_next / sp_prev - 1.0
    bench_0_1 = bp_next / bp_prev - 1.0
    abnormal_0_1 = stock_0_1 - bench_0_1

    # [0,0]: t-1 close -> t close (event-day only), robustness check.
    stock_0_0 = sp_event / sp_prev - 1.0
    bench_0_0 = bp_event / bp_prev - 1.0
    abnormal_0_0 = stock_0_0 - bench_0_0

    return ReactionComputation(
        event_date=event_ts.date(),
        prev_trading_date=prev_ts.date(),
        next_trading_date=next_ts.date(),
        abnormal_return_0_1=abnormal_0_1,
        abnormal_return_0_0=abnormal_0_0,
    )


async def compute_reaction_for_filing(
    filing: KapNotification,
    provider: PriceProvider,
    benchmark_series: pd.Series,
    settings: Settings,
) -> ReactionOutcome:
    """Fetch stock prices and compute the market reaction for a single filing.

    No DB access here. The worker owns the DB session and repository; this
    function is a pure computation unit that only fetches prices via the
    provider and runs the math.

    Args:
        filing:           KapNotification ORM object (must have published_at and ticker).
        provider:         PriceProvider instance (YFinanceProvider in production).
        benchmark_series: Pre-fetched benchmark closes (passed in to avoid redundant
                          downloads across the batch; the worker fetches once).
        settings:         App settings (for REACTION_AFTER_CLOSE_CUTOFF_ET and benchmark name).

    Returns:
        ReactionOutcome with either a computed ReactionComputation or an
        unavailable_reason string.
    """
    if not filing.ticker:
        return ReactionOutcome(computed=None, unavailable_reason=REASON_NO_TICKER)

    cutoff_et = settings.REACTION_AFTER_CLOSE_CUTOFF_ET
    candidate = event_day_candidate(filing.published_at, cutoff_et)

    # Determine the download window: candidate - buffer to candidate + buffer.
    buffer = timedelta(days=settings.REACTION_PRICE_BUFFER_DAYS)
    dl_start = candidate - buffer
    dl_end = candidate + buffer

    stock_series = await provider.get_daily_closes(
        symbol=filing.ticker,
        start=dl_start,
        end=dl_end,
    )

    if stock_series is None or stock_series.empty:
        logger.warning(
            "reaction_no_stock_data",
            notification_id=filing.id,
            ticker=filing.ticker,
        )
        return ReactionOutcome(computed=None, unavailable_reason=REASON_NO_STOCK_DATA)

    result = compute_window_returns(
        stock=stock_series,
        benchmark=benchmark_series,
        candidate=candidate,
    )

    if result is None:
        logger.warning(
            "reaction_window_unavailable",
            notification_id=filing.id,
            ticker=filing.ticker,
            candidate=candidate.isoformat(),
        )
        return ReactionOutcome(computed=None, unavailable_reason=REASON_WINDOW_UNAVAILABLE)

    return ReactionOutcome(computed=result, unavailable_reason=None)
