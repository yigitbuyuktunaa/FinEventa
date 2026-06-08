"""Unit tests for fineventa_analysis.stats.

All tests are network-free and deterministic.  The inline DataFrames
use hand-crafted values so exact assertions are possible.
"""

from __future__ import annotations

import math

import pandas as pd
import pytest

from fineventa_analysis.stats import base_rate_stats, cohort_base_rates, dividend_summary

# ---------------------------------------------------------------------------
# base_rate_stats -- inline data
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_base_rate_stats_returns_count_zero_when_below_min_n() -> None:
    """When the series has fewer observations than min_n, return {"count": 0}."""
    # Arrange
    s = pd.Series([0.01, 0.02])

    # Act
    result = base_rate_stats(s, min_n=5)

    # Assert
    assert result == {"count": 0}


@pytest.mark.unit
def test_base_rate_stats_returns_count_zero_for_empty_series() -> None:
    """An empty (or all-NaN) series must return {"count": 0}."""
    # Arrange
    s: pd.Series[float] = pd.Series([], dtype=float)

    # Act
    result = base_rate_stats(s)

    # Assert
    assert result == {"count": 0}


@pytest.mark.unit
def test_base_rate_stats_drops_nan_values() -> None:
    """NaN values must be excluded from all calculations."""
    # Arrange -- 3 valid, 2 NaN; count should be 3
    s = pd.Series([0.10, float("nan"), 0.20, float("nan"), 0.30])

    # Act
    result = base_rate_stats(s)

    # Assert
    assert result["count"] == 3
    assert isinstance(result["mean"], float)


@pytest.mark.unit
def test_base_rate_stats_known_values() -> None:
    """Exact assertion on a hand-crafted 5-value series."""
    # Arrange -- 5 simple values for easy mental arithmetic
    # Values: -0.02, 0.00, 0.01, 0.03, 0.05
    # mean = (−0.02 + 0.00 + 0.01 + 0.03 + 0.05) / 5 = 0.014
    # share_positive: 0.01, 0.03, 0.05 => 3/5 = 0.6
    # share_negative: -0.02           => 1/5 = 0.2
    # median (p50): 0.01
    s = pd.Series([-0.02, 0.00, 0.01, 0.03, 0.05])

    # Act
    result = base_rate_stats(s)

    # Assert
    assert result["count"] == 5
    assert math.isclose(result["mean"], 0.014, rel_tol=1e-9)  # type: ignore[arg-type]
    assert math.isclose(result["median"], 0.01, rel_tol=1e-9)  # type: ignore[arg-type]
    assert math.isclose(result["share_positive"], 0.6, rel_tol=1e-9)  # type: ignore[arg-type]
    assert math.isclose(result["share_negative"], 0.2, rel_tol=1e-9)  # type: ignore[arg-type]


@pytest.mark.unit
def test_base_rate_stats_all_positive() -> None:
    """share_negative == 0 when all returns are positive."""
    s = pd.Series([0.01, 0.02, 0.03])
    result = base_rate_stats(s)
    assert result["share_negative"] == 0.0
    assert result["share_positive"] == 1.0


@pytest.mark.unit
def test_base_rate_stats_single_observation_has_nan_std() -> None:
    """A single-row series must have NaN std (pandas ddof=1 behaviour)."""
    s = pd.Series([0.05])
    result = base_rate_stats(s)
    assert result["count"] == 1
    assert result["std"] is not None
    assert math.isnan(result["std"])  # type: ignore[arg-type]


@pytest.mark.unit
def test_base_rate_stats_quantile_bounds() -> None:
    """p10 <= p25 <= median <= p75 <= p90 for any valid series."""
    s = pd.Series([0.05, -0.03, 0.01, -0.01, 0.04, 0.02, -0.02, 0.00, 0.03, -0.04])
    result = base_rate_stats(s)
    assert result["p10"] <= result["p25"]  # type: ignore[operator]
    assert result["p25"] <= result["median"]  # type: ignore[operator]
    assert result["median"] <= result["p75"]  # type: ignore[operator]
    assert result["p75"] <= result["p90"]  # type: ignore[operator]


# ---------------------------------------------------------------------------
# base_rate_stats -- bundled fixture (share_buyback cohort)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_base_rate_stats_on_buyback_fixture() -> None:
    """Exact stats for the share_buyback cohort in the bundled sample data.

    Buyback filing_ids: 11-16, reactions:
      11: 0.021
      12: 0.018
      13: 0.031
      14: 0.025
      15: 0.042
      16: 0.019
    All positive => share_positive = 1.0, share_negative = 0.0
    mean = (0.021+0.018+0.031+0.025+0.042+0.019) / 6 = 0.156/6 = 0.026
    sorted: 0.018, 0.019, 0.021, 0.025, 0.031, 0.042
    median = (0.021 + 0.025) / 2 = 0.023
    """
    # Arrange -- use the exact values from reactions.csv
    buyback_returns = pd.Series([0.021, 0.018, 0.031, 0.025, 0.042, 0.019])

    # Act
    result = base_rate_stats(buyback_returns)

    # Assert
    assert result["count"] == 6
    assert math.isclose(result["mean"], 0.026, rel_tol=1e-6)  # type: ignore[arg-type]
    assert math.isclose(result["median"], 0.023, rel_tol=1e-6)  # type: ignore[arg-type]
    assert result["share_positive"] == 1.0
    assert result["share_negative"] == 0.0


# ---------------------------------------------------------------------------
# cohort_base_rates
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_cohort_base_rates_produces_one_row_per_group() -> None:
    """Each unique group value produces exactly one row in the output."""
    # Arrange
    df = pd.DataFrame(
        {
            "cohort": ["A", "A", "B", "B", "B"],
            "returns": [0.01, 0.02, -0.01, 0.03, 0.00],
        }
    )

    # Act
    result = cohort_base_rates(df, by="cohort", value_col="returns")

    # Assert
    assert len(result) == 2
    assert "A" in result.index
    assert "B" in result.index


@pytest.mark.unit
def test_cohort_base_rates_group_with_below_min_n_is_excluded() -> None:
    """Groups with count < min_n should return count=0 and be present in the frame."""
    # Arrange -- group "C" has only 1 row; min_n=2 should yield count=0
    df = pd.DataFrame(
        {
            "cohort": ["A", "A", "C"],
            "returns": [0.01, 0.02, 0.05],
        }
    )

    # Act
    result = cohort_base_rates(df, by="cohort", value_col="returns", min_n=2)

    # Assert
    assert result.loc["A", "count"] == 2
    assert result.loc["C", "count"] == 0


@pytest.mark.unit
def test_cohort_base_rates_empty_dataframe_returns_empty() -> None:
    """An empty input DataFrame returns an empty output DataFrame."""
    # Arrange
    df = pd.DataFrame({"event_subtype": [], "abnormal_return_0_1": []})

    # Act
    result = cohort_base_rates(df)

    # Assert
    assert len(result) == 0


# ---------------------------------------------------------------------------
# dividend_summary
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_dividend_summary_aggregates_correctly() -> None:
    """Average amount_per_share and count per ticker are correct."""
    # Arrange
    df = pd.DataFrame(
        {
            "ticker": ["AAPL", "AAPL", "MSFT"],
            "extraction_type": ["dividend", "dividend", "dividend"],
            "amount_per_share": [0.24, 0.25, 0.75],
        }
    )

    # Act
    result = dividend_summary(df)

    # Assert -- AAPL avg = (0.24 + 0.25) / 2 = 0.245, count = 2
    aapl_row = result[result["ticker"] == "AAPL"].iloc[0]
    assert math.isclose(aapl_row["avg_amount_per_share"], 0.245, rel_tol=1e-9)
    assert aapl_row["dividend_count"] == 2

    msft_row = result[result["ticker"] == "MSFT"].iloc[0]
    assert math.isclose(msft_row["avg_amount_per_share"], 0.75, rel_tol=1e-9)
    assert msft_row["dividend_count"] == 1


@pytest.mark.unit
def test_dividend_summary_excludes_non_dividend_types() -> None:
    """Rows where extraction_type != 'dividend' must be excluded."""
    # Arrange
    df = pd.DataFrame(
        {
            "ticker": ["AAPL", "MSFT"],
            "extraction_type": ["buyback", "dividend"],
            "amount_per_share": [1.00, 0.75],
        }
    )

    # Act
    result = dividend_summary(df)

    # Assert -- only MSFT dividend row
    assert len(result) == 1
    assert result.iloc[0]["ticker"] == "MSFT"


@pytest.mark.unit
def test_dividend_summary_empty_when_no_dividend_rows() -> None:
    """Returns an empty DataFrame when no dividend extractions are present."""
    # Arrange
    df = pd.DataFrame(
        {
            "ticker": ["AAPL"],
            "extraction_type": ["financial_result"],
            "amount_per_share": [None],
        }
    )

    # Act
    result = dividend_summary(df)

    # Assert
    assert len(result) == 0
