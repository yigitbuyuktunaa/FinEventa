"""Smoke tests for fineventa_analysis.plots.

Tests verify that each plot function returns a matplotlib Figure for
representative input. No visual assertions are made.
"""

from __future__ import annotations

import pandas as pd
import pytest
from matplotlib.figure import Figure

from fineventa_analysis.plots import plot_cohort_base_rates, plot_return_distribution
from fineventa_analysis.stats import cohort_base_rates

# ---------------------------------------------------------------------------
# plot_return_distribution
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_plot_return_distribution_returns_figure() -> None:
    """plot_return_distribution must return a matplotlib Figure."""
    # Arrange
    returns = pd.Series([0.01, -0.02, 0.03, 0.00, -0.01, 0.04])

    # Act
    fig = plot_return_distribution(returns)

    # Assert
    assert isinstance(fig, Figure)


@pytest.mark.unit
def test_plot_return_distribution_handles_single_value() -> None:
    """A single-element Series must not raise."""
    fig = plot_return_distribution(pd.Series([0.05]))
    assert isinstance(fig, Figure)


@pytest.mark.unit
def test_plot_return_distribution_handles_all_nan() -> None:
    """An all-NaN Series must not raise (produces an empty histogram)."""

    s: pd.Series[float] = pd.Series([float("nan"), float("nan")])
    fig = plot_return_distribution(s)
    assert isinstance(fig, Figure)


# ---------------------------------------------------------------------------
# plot_cohort_base_rates
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_plot_cohort_base_rates_returns_figure() -> None:
    """plot_cohort_base_rates must return a matplotlib Figure."""
    # Arrange
    df = pd.DataFrame(
        {
            "event_subtype": [
                "share_buyback",
                "share_buyback",
                "capital_increase",
                "capital_increase",
            ],
            "abnormal_return_0_1": [0.021, 0.018, -0.031, -0.048],
        }
    )
    cohort_df = cohort_base_rates(df, by="event_subtype")

    # Act
    fig = plot_cohort_base_rates(cohort_df)

    # Assert
    assert isinstance(fig, Figure)


@pytest.mark.unit
def test_plot_cohort_base_rates_single_cohort() -> None:
    """A single-cohort DataFrame must produce a Figure without errors."""
    df = pd.DataFrame(
        {
            "event_subtype": ["dividend", "dividend", "dividend"],
            "abnormal_return_0_1": [0.008, 0.012, 0.009],
        }
    )
    cohort_df = cohort_base_rates(df, by="event_subtype")
    fig = plot_cohort_base_rates(cohort_df)
    assert isinstance(fig, Figure)
