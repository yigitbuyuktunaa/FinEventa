"""Stage 3: event dates and abnormal returns.

Reads data/processed/filings_clean.csv, downloads prices with yfinance, and
computes the [0, +1] abnormal return per filing. The [0,+1] window runs from the
t-1 close to the t+1 close (so it includes the event-day reaction t-1 -> t), per
event-study convention. Also computes the [0,0] (event-day only) abnormal return
for robustness.

LEAKAGE NOTE: this stage runs AFTER the LLM stage in the pipeline ordering, but
even if run before, none of these outputs are ever shown to the LLM. Prices and
labels live only in event_returns.csv, which the sentiment stage never reads.

Event date rule:
  - acceptance time at/after the ET cutoff (default 16:00) -> next trading day.
  - otherwise -> same trading day, or the next trading day if the filing date is
    not itself a trading day (weekend/holiday).

abnormal_return = stock_return[0,+1] - benchmark_return[0,+1]   (market-adjusted)

Output: data/processed/event_returns.csv
One failed filing is logged and skipped; it does not crash the run.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

import pandas as pd

from .config import (
    EVENT_RETURNS_CSV,
    FILINGS_CLEAN_CSV,
    EvalConfig,
    get_logger,
    load_eval_config,
)

log = get_logger("prices")

# Calendar buffer (days) around the config window so event/next dates near the
# edges still have price data on both sides.
PRICE_BUFFER_DAYS = 15


def _parse_acceptance_et(
    acceptance_datetime: str, filing_date: str
) -> tuple[date, time | None]:
    """Return (filing calendar date, ET wall-clock time) for a filing.

    SEC's acceptanceDateTime carries a trailing 'Z' but is Eastern Time wall
    clock in practice. We parse the wall-clock components and treat them as ET;
    this is a documented MVP assumption (see README limitations).
    """
    raw = (acceptance_datetime or "").strip()
    if raw:
        cleaned = raw.replace("Z", "").replace("z", "")
        try:
            dt = datetime.fromisoformat(cleaned)
            return dt.date(), dt.time()
        except ValueError:
            log.debug(
                "Could not parse acceptance_datetime %r, falling back to filing_date",
                raw,
            )

    # No usable acceptance timestamp: fall back to the filing date, unknown time.
    return datetime.fromisoformat(filing_date).date(), None


def _candidate_event_date(
    filing_cal_date: date,
    et_time: time | None,
    cfg: EvalConfig,
) -> date:
    """Apply the after-close cutoff rule to get the candidate event date."""
    cutoff = time(cfg.cutoff_hour, cfg.cutoff_minute)
    if et_time is not None and et_time >= cutoff:
        return filing_cal_date + timedelta(days=1)
    return filing_cal_date


def _download_close(symbol: str, start: str, end: str) -> pd.Series | None:
    """Download adjusted close as a date-indexed Series, or None on failure.

    yfinance is imported lazily so the rest of this module (event-date logic,
    labelling) stays importable and testable without the dependency installed.
    """
    try:
        import yfinance as yf
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise ImportError(
            "yfinance is required to download prices. Install it: pip install yfinance"
        ) from exc
    try:
        df = yf.download(
            symbol,
            start=start,
            end=end,
            auto_adjust=True,
            progress=False,
            threads=False,
        )
    except Exception as exc:  # yfinance raises various errors; isolate per symbol
        log.warning("yfinance download failed for %s: %s", symbol, exc)
        return None
    if df is None or df.empty or "Close" not in df:
        log.warning("No price data returned for %s", symbol)
        return None

    close = df["Close"]
    # Single-ticker downloads can still come back as a 1-column DataFrame.
    if isinstance(close, pd.DataFrame):
        close = close.iloc[:, 0]
    close = close.dropna()
    close.index = pd.to_datetime(close.index).tz_localize(None).normalize()
    return close


def _window_prices(
    close: pd.Series, candidate_ts: pd.Timestamp
) -> tuple[float, float, float, pd.Timestamp, pd.Timestamp, pd.Timestamp] | None:
    """Prices and dates for the event window around a candidate date.

    The candidate is snapped forward to the first trading day on/after it: that
    is the event day t=0. Returns (prev_close, event_close, next_close, t-1, t,
    t+1) or None if there is no prior (t-1) or following (t+1) trading day.

    Event-study convention: the [0,+1] cumulative return runs from the t-1 close
    to the t+1 close, so it INCLUDES the event-day reaction (t-1 -> t). Basing
    the return on the event-day close instead would skip that reaction and only
    capture the next-day drift (a real bug we fixed: it can manufacture a
    spurious negative relationship via post-news reversal).
    """
    idx = close.index
    pos = idx.searchsorted(candidate_ts)
    # Need t-1 (baseline) and t+1 (window end) to both exist.
    if pos == 0 or pos >= len(idx) or pos + 1 >= len(idx):
        return None
    prev_ts, event_ts, next_ts = idx[pos - 1], idx[pos], idx[pos + 1]
    prev_c = float(close.iloc[pos - 1])
    event_c = float(close.iloc[pos])
    next_c = float(close.iloc[pos + 1])
    if prev_c == 0:
        return None
    return prev_c, event_c, next_c, prev_ts, event_ts, next_ts


def _label_from_abnormal(abnormal_return: float, threshold: float) -> str:
    if abnormal_return > threshold:
        return "positive"
    if abnormal_return < -threshold:
        return "negative"
    return "neutral"


def compute_event_returns() -> pd.DataFrame:
    """Compute event dates and abnormal returns; write event_returns.csv."""
    cfg = load_eval_config()
    if not FILINGS_CLEAN_CSV.exists():
        raise FileNotFoundError(
            f"{FILINGS_CLEAN_CSV} not found. Run `python -m src.clean_filing_text` first."
        )

    filings = pd.read_csv(FILINGS_CLEAN_CSV, dtype=str).fillna("")
    if filings.empty:
        log.warning("No filings to price.")
        EVENT_RETURNS_CSV.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame().to_csv(EVENT_RETURNS_CSV, index=False)
        return pd.DataFrame()

    # Download a wide-enough range once, then reuse the series per filing.
    dl_start = (
        (datetime.fromisoformat(cfg.start_date) - timedelta(days=PRICE_BUFFER_DAYS))
        .date()
        .isoformat()
    )
    dl_end = (
        (datetime.fromisoformat(cfg.end_date) + timedelta(days=PRICE_BUFFER_DAYS))
        .date()
        .isoformat()
    )

    benchmark_close = _download_close(cfg.benchmark, dl_start, dl_end)
    if benchmark_close is None:
        raise RuntimeError(
            f"Could not download benchmark {cfg.benchmark}; cannot compute abnormal returns."
        )

    price_cache: dict[str, pd.Series | None] = {cfg.benchmark: benchmark_close}

    rows: list[dict[str, Any]] = []
    skipped = 0
    for _, f in filings.iterrows():
        ticker = f["ticker"]
        accession = f["accession_number"]
        try:
            if ticker not in price_cache:
                price_cache[ticker] = _download_close(ticker, dl_start, dl_end)
            stock_close = price_cache[ticker]
            if stock_close is None:
                log.warning("Skipping %s %s: no stock prices", ticker, accession)
                skipped += 1
                continue

            filing_cal_date, et_time = _parse_acceptance_et(
                f.get("acceptance_datetime", ""), f["filing_date"]
            )
            candidate = _candidate_event_date(filing_cal_date, et_time, cfg)
            candidate_ts = pd.Timestamp(candidate)

            stock_res = _window_prices(stock_close, candidate_ts)
            if stock_res is None:
                log.warning(
                    "Skipping %s %s: no [t-1, t+1] window in stock series",
                    ticker,
                    accession,
                )
                skipped += 1
                continue
            sp_prev, sp_event, sp_next, prev_ts, event_ts, next_ts = stock_res

            # Benchmark must use the SAME calendar dates as the stock event.
            try:
                bp_prev = float(benchmark_close.loc[prev_ts])
                bp_event = float(benchmark_close.loc[event_ts])
                bp_next = float(benchmark_close.loc[next_ts])
            except KeyError:
                log.warning(
                    "Skipping %s %s: benchmark missing window dates", ticker, accession
                )
                skipped += 1
                continue
            if bp_prev == 0:
                skipped += 1
                continue

            # [0,+1]: t-1 close -> t+1 close (includes the event-day reaction).
            stock_0_1 = sp_next / sp_prev - 1.0
            bench_0_1 = bp_next / bp_prev - 1.0
            abnormal_0_1 = stock_0_1 - bench_0_1
            # [0,0]: t-1 close -> t close (event-day reaction only), for robustness.
            stock_0_0 = sp_event / sp_prev - 1.0
            bench_0_0 = bp_event / bp_prev - 1.0
            abnormal_0_0 = stock_0_0 - bench_0_0

            rows.append(
                {
                    "ticker": ticker,
                    "accession_number": accession,
                    "prev_trading_date": prev_ts.date().isoformat(),
                    "event_date": event_ts.date().isoformat(),
                    "next_trading_date": next_ts.date().isoformat(),
                    "stock_return_0_1": round(stock_0_1, 6),
                    "benchmark_return_0_1": round(bench_0_1, 6),
                    "abnormal_return": round(abnormal_0_1, 6),
                    "abnormal_return_0_0": round(abnormal_0_0, 6),
                    "market_reaction_label": _label_from_abnormal(
                        abnormal_0_1, cfg.neutral_threshold
                    ),
                }
            )
        except Exception as exc:  # never let one filing crash the whole stage
            log.warning("Skipping %s %s due to error: %s", ticker, accession, exc)
            skipped += 1
            continue

    df = pd.DataFrame(rows)
    EVENT_RETURNS_CSV.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(EVENT_RETURNS_CSV, index=False)
    log.info(
        "Wrote %s event returns to %s (%s skipped)", len(df), EVENT_RETURNS_CSV, skipped
    )
    if not df.empty:
        log.info(
            "Market reaction label distribution:\n%s",
            df["market_reaction_label"].value_counts(),
        )
    return df


def main() -> None:
    compute_event_returns()


if __name__ == "__main__":
    main()
