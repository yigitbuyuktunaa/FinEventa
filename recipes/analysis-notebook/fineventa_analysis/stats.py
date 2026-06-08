"""Pure statistical aggregation functions for filing reaction analysis.

All functions are stateless and receive pandas Series/DataFrame arguments.
No I/O, no network calls.

Semantics match the FinEventa API's cohort_stats() repository method:
  - percentiles use pandas .quantile() with linear interpolation
  - share_positive = fraction of returns strictly greater than 0
  - share_negative = fraction of returns strictly less than 0
  - median corresponds to the p50 (0.50 quantile)
"""

from __future__ import annotations

import pandas as pd


def base_rate_stats(
    returns: pd.Series[float],
    *,
    min_n: int = 1,
) -> dict[str, object]:
    """Compute descriptive statistics for a series of abnormal returns.

    Parameters
    ----------
    returns:
        A pandas Series of float abnormal return values.
        NaN values are dropped before computation.
    min_n:
        Minimum number of non-NaN observations required.
        Returns ``{"count": 0}`` when the cleaned series has fewer than
        ``min_n`` rows.

    Returns
    -------
    dict with keys:
        count          -- number of non-NaN observations
        mean           -- arithmetic mean
        std            -- sample standard deviation (pandas default ddof=1)
        median         -- 0.50 quantile (linear interpolation)
        p10            -- 0.10 quantile
        p25            -- 0.25 quantile
        p75            -- 0.75 quantile
        p90            -- 0.90 quantile
        share_positive -- fraction of returns > 0
        share_negative -- fraction of returns < 0

    When count >= 1 but count < 2, std will be NaN (correct behaviour for
    single-observation sample std).
    """
    clean = returns.dropna()
    count = int(len(clean))

    if count < min_n:
        return {"count": 0}

    quantiles = clean.quantile([0.10, 0.25, 0.50, 0.75, 0.90], interpolation="linear")

    return {
        "count": count,
        "mean": float(clean.mean()),
        "std": float(clean.std()),
        "median": float(quantiles[0.50]),
        "p10": float(quantiles[0.10]),
        "p25": float(quantiles[0.25]),
        "p75": float(quantiles[0.75]),
        "p90": float(quantiles[0.90]),
        "share_positive": float((clean > 0).mean()),
        "share_negative": float((clean < 0).mean()),
    }


def cohort_base_rates(
    df: pd.DataFrame,
    *,
    by: str = "event_subtype",
    value_col: str = "abnormal_return_0_1",
    min_n: int = 1,
) -> pd.DataFrame:
    """Apply base_rate_stats per cohort group.

    Parameters
    ----------
    df:
        Analysis frame (as produced by load.build_dataset).
    by:
        Column to group by (e.g. ``"event_subtype"``, ``"category"``).
    value_col:
        Column containing abnormal returns to aggregate.
    min_n:
        Forwarded to base_rate_stats; groups with fewer observations are
        represented as a row with count=0 and all other fields None.

    Returns
    -------
    pd.DataFrame indexed by the unique values of ``by``, with columns:
        count, mean, std, median, p10, p25, p75, p90,
        share_positive, share_negative
    """
    rows: list[dict[str, object]] = []

    for cohort_val, group in df.groupby(by, dropna=True):
        stats = base_rate_stats(group[value_col], min_n=min_n)
        stats[by] = cohort_val
        rows.append(stats)

    if not rows:
        return pd.DataFrame(
            columns=[
                by,
                "count",
                "mean",
                "std",
                "median",
                "p10",
                "p25",
                "p75",
                "p90",
                "share_positive",
                "share_negative",
            ]
        )

    result = pd.DataFrame(rows).set_index(by)
    return result


def dividend_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Summarise dividend extraction data by ticker.

    Filters to rows where extraction_type == "dividend" and
    amount_per_share is present, then returns average amount_per_share
    and count per ticker.

    Parameters
    ----------
    df:
        Analysis frame as produced by load.build_dataset.
        Expected columns: ticker, extraction_type, amount_per_share.

    Returns
    -------
    pd.DataFrame with columns: ticker, avg_amount_per_share, dividend_count.
    Indexed by default integer index. Sorted by avg_amount_per_share descending.
    """
    div_df = df[(df["extraction_type"] == "dividend") & df["amount_per_share"].notna()].copy()

    if div_df.empty:
        return pd.DataFrame(columns=["ticker", "avg_amount_per_share", "dividend_count"])

    summary = (
        div_df.groupby("ticker")["amount_per_share"]
        .agg(avg_amount_per_share="mean", dividend_count="count")
        .reset_index()
        .sort_values("avg_amount_per_share", ascending=False)
    )
    return summary.reset_index(drop=True)
