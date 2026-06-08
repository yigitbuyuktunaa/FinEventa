"""yfinance-backed PriceProvider implementation.

yfinance is synchronous and blocking. All network I/O is delegated to
asyncio.to_thread() so the async event loop is never stalled. yfinance
itself is imported lazily inside the download function to keep module
import fast and the rest of the price package importable without yfinance
installed (useful for unit tests that inject a FakePriceProvider).

Ported from fineventa-eval/src/prices.py::_download_close with the
following adjustments:
  - Runs inside asyncio.to_thread() (eval was synchronous).
  - Returns None on any failure with a structlog warning (never raises,
    never crashes the per-filing loop in the worker).
  - Index normalization mirrors the eval: tz_localize(None).normalize().
"""

from __future__ import annotations

import asyncio
from datetime import date

import pandas as pd

from app.services.prices.base import PriceProvider
from app.utils.logging import get_logger

logger = get_logger(__name__)


def _sync_download(symbol: str, start: str, end: str) -> pd.Series | None:
    """Blocking yfinance download -- call only via asyncio.to_thread().

    Mirrors fineventa-eval/src/prices.py::_download_close exactly:
      auto_adjust=True (split/dividend-adjusted closes)
      progress=False    (suppress console progress bar)
      threads=False     (single-threaded; avoids spawning extra threads inside
                         an already-offloaded thread)
    """
    try:
        import yfinance as yf  # lazy import: keeps tests fast, not a hard dep at import time
    except ImportError as exc:  # pragma: no cover
        raise ImportError(
            "yfinance is required for price downloads. Install it: pip install 'yfinance>=0.2.40'"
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
    except Exception as exc:
        logger.warning(
            "yfinance_download_failed",
            symbol=symbol,
            error_type=type(exc).__name__,
            error=str(exc)[:200],
        )
        return None

    if df is None or df.empty or "Close" not in df.columns:
        logger.warning("yfinance_no_data", symbol=symbol, start=start, end=end)
        return None

    close = df["Close"]
    # Single-ticker downloads can still come back as a 1-column DataFrame.
    if isinstance(close, pd.DataFrame):
        close = close.iloc[:, 0]

    close = close.dropna()
    close.index = pd.to_datetime(close.index).tz_localize(None).normalize()
    return close


class YFinanceProvider(PriceProvider):
    """Production PriceProvider backed by yfinance."""

    async def get_daily_closes(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> pd.Series | None:
        """Download adjusted daily closes for *symbol* in [start, end].

        Delegates the blocking yfinance call to a thread pool via
        asyncio.to_thread() so the event loop is never blocked.

        Returns None (with a logged warning) on any download failure.
        """
        start_str = start.isoformat()
        # yfinance end is exclusive; add one day to include the end date.
        from datetime import timedelta

        end_str = (end + timedelta(days=1)).isoformat()

        try:
            series = await asyncio.to_thread(_sync_download, symbol, start_str, end_str)
        except Exception as exc:
            logger.warning(
                "yfinance_thread_error",
                symbol=symbol,
                error_type=type(exc).__name__,
                error=str(exc)[:200],
            )
            return None

        return series
