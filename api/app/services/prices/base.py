"""Abstract base class for price data providers.

Callers depend only on this interface; the concrete implementation
(YFinanceProvider) is injected at the worker level so tests can swap it
for a FakePriceProvider without touching the network.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pandas as pd


class PriceProvider(ABC):
    """Minimal interface for fetching daily adjusted close prices."""

    @abstractmethod
    async def get_daily_closes(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> pd.Series | None:
        """Return a date-indexed adjusted-close Series for *symbol*.

        The index is tz-naive, normalized (time component = midnight) dates.
        Returns None when no data is available -- callers must handle this
        gracefully and should NOT raise on None returns.

        Args:
            symbol: Ticker symbol (e.g. "AAPL", "SPY").
            start:  First date to include (inclusive).
            end:    Last date to include (inclusive).

        Returns:
            A pandas Series with a DatetimeIndex (tz-naive, normalized) or None.
        """
        raise NotImplementedError
