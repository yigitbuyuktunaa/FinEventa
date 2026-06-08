"""Matplotlib Figure factories for the analysis notebook.

The Agg (non-interactive) backend is activated at import time, before
pyplot is imported, so this module is safe to import in headless
environments (CI, server-side execution).

All functions return matplotlib Figure objects. They do NOT call
plt.show() or plt.savefig(); that is the caller's responsibility.
"""

from __future__ import annotations

import matplotlib

# Must be set before importing pyplot to avoid display-backend errors in
# headless environments. This is a one-time module-level call.
matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402


def plot_return_distribution(returns: pd.Series[float]) -> Figure:
    """Plot a histogram of abnormal returns with a vertical zero line.

    Parameters
    ----------
    returns:
        Series of float abnormal return values. NaN values are dropped.

    Returns
    -------
    matplotlib.figure.Figure
    """
    clean = returns.dropna()

    fig, ax = plt.subplots(figsize=(8, 4))
    ax.hist(clean, bins=20, edgecolor="white", color="#4c72b0", linewidth=0.5)
    ax.axvline(x=0, color="crimson", linewidth=1.2, linestyle="--", label="zero")
    ax.set_xlabel("Abnormal return (0,1 window)")
    ax.set_ylabel("Count")
    ax.set_title("Distribution of Abnormal Returns")
    ax.legend()
    fig.tight_layout()
    return fig


def plot_cohort_base_rates(cohort_df: pd.DataFrame) -> Figure:
    """Bar chart of mean abnormal return by cohort with count annotations.

    Parameters
    ----------
    cohort_df:
        DataFrame as produced by stats.cohort_base_rates().
        Expected columns: mean, count.  Index holds cohort labels.

    Returns
    -------
    matplotlib.figure.Figure
    """
    fig, ax = plt.subplots(figsize=(10, 5))

    means = cohort_df["mean"].fillna(0.0)
    counts = cohort_df["count"].fillna(0).astype(int)
    labels = cohort_df.index.astype(str)

    colors = ["#4c72b0" if v >= 0 else "#dd8452" for v in means]
    bars = ax.bar(labels, means, color=colors, edgecolor="white", linewidth=0.5)

    # Annotate each bar with its observation count.
    for bar, count_val in zip(bars, counts, strict=True):
        bar_height = bar.get_height()
        y_pos = bar_height + 0.0005 if bar_height >= 0 else bar_height - 0.002
        ax.text(
            bar.get_x() + bar.get_width() / 2.0,
            y_pos,
            f"n={count_val}",
            ha="center",
            va="bottom",
            fontsize=8,
        )

    ax.axhline(y=0, color="black", linewidth=0.8)
    ax.set_xlabel("Cohort")
    ax.set_ylabel("Mean abnormal return")
    ax.set_title("Mean Abnormal Return by Cohort")
    plt.xticks(rotation=30, ha="right")
    fig.tight_layout()
    return fig
