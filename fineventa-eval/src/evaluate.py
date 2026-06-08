"""Stage 5: evaluation metrics.

Joins event_returns.csv (market reaction, from prices) with ai_sentiment.csv
(LLM output) on ticker + accession_number, then computes the Level 1 metrics:

  - direction accuracy (sentiment_label vs market_reaction_label)
  - Spearman correlation (sentiment_score vs abnormal_return)  [primary]
  - Pearson correlation                                        [secondary]
  - 3x3 confusion matrix over negative/neutral/positive
  - baselines: always-neutral, random (fixed seed)
  - label distributions (AI and market)

If the sentiment came from mock mode, eval_metrics.json is flagged
mock_results=true so nobody mistakes plumbing output for a real result.

Level 2/3 TODO (deferred per spec): market-model abnormal returns, SCAR,
quadratic weighted kappa, 5-bucket ordinal agreement, permutation tests, and
robustness windows.

Outputs:
  - data/outputs/eval_metrics.json
  - data/outputs/confusion_matrix.csv
  - data/outputs/eval_joined.csv
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from .config import (
    AI_SENTIMENT_CSV,
    CONFUSION_MATRIX_CSV,
    EVAL_JOINED_CSV,
    EVAL_METRICS_JSON,
    EVENT_RETURNS_CSV,
    LABELS,
    get_logger,
)

log = get_logger("evaluate")

RANDOM_SEED = 42


def _confusion_matrix(true_labels: pd.Series, pred_labels: pd.Series) -> pd.DataFrame:
    """3x3 confusion matrix, rows = market (true), cols = AI (pred)."""
    matrix = pd.DataFrame(0, index=list(LABELS), columns=list(LABELS), dtype=int)
    for true, pred in zip(true_labels, pred_labels):
        if true in matrix.index and pred in matrix.columns:
            matrix.loc[true, pred] += 1
    matrix.index.name = "market_true"
    matrix.columns.name = "ai_pred"
    return matrix


def _safe_correlation(
    x: np.ndarray, y: np.ndarray, method: str
) -> dict[str, float | None]:
    """Spearman/Pearson with guards for tiny or constant inputs."""
    if len(x) < 3 or np.std(x) == 0 or np.std(y) == 0:
        return {"coefficient": None, "pvalue": None}
    if method == "spearman":
        res = stats.spearmanr(x, y)
        return {"coefficient": float(res.statistic), "pvalue": float(res.pvalue)}
    res = stats.pearsonr(x, y)
    return {"coefficient": float(res.statistic), "pvalue": float(res.pvalue)}


def evaluate() -> dict[str, Any]:
    """Run all Level 1 metrics and write the three output artifacts."""
    if not EVENT_RETURNS_CSV.exists():
        raise FileNotFoundError(
            f"{EVENT_RETURNS_CSV} not found. Run `python -m src.prices` first."
        )
    if not AI_SENTIMENT_CSV.exists():
        raise FileNotFoundError(
            f"{AI_SENTIMENT_CSV} not found. Run `python -m src.sentiment_llm` first."
        )

    returns = pd.read_csv(EVENT_RETURNS_CSV)
    sentiment = pd.read_csv(AI_SENTIMENT_CSV)

    joined = returns.merge(sentiment, on=["ticker", "accession_number"], how="inner")
    EVAL_JOINED_CSV.parent.mkdir(parents=True, exist_ok=True)
    joined.to_csv(EVAL_JOINED_CSV, index=False)
    log.info(
        "Joined %s rows (returns=%s, sentiment=%s)",
        len(joined),
        len(returns),
        len(sentiment),
    )

    mock_results = bool(
        len(sentiment)
        and sentiment["model_name"].astype(str).str.contains("mock", case=False).any()
    )
    model_name = sentiment["model_name"].iloc[0] if len(sentiment) else "unknown"

    n = len(joined)
    if n == 0:
        metrics: dict[str, Any] = {
            "mock_results": mock_results,
            "model_name": model_name,
            "n_joined": 0,
            "note": "No rows joined; nothing to evaluate.",
        }
        EVAL_METRICS_JSON.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
        _confusion_matrix(pd.Series(dtype=str), pd.Series(dtype=str)).to_csv(
            CONFUSION_MATRIX_CSV
        )
        log.warning("No joined rows; wrote empty metrics.")
        return metrics

    ai_label = joined["sentiment_label"].astype(str)
    market_label = joined["market_reaction_label"].astype(str)

    direction_accuracy = float((ai_label.values == market_label.values).mean())

    spearman = _safe_correlation(
        joined["sentiment_score"].to_numpy(dtype=float),
        joined["abnormal_return"].to_numpy(dtype=float),
        "spearman",
    )
    pearson = _safe_correlation(
        joined["sentiment_score"].to_numpy(dtype=float),
        joined["abnormal_return"].to_numpy(dtype=float),
        "pearson",
    )

    matrix = _confusion_matrix(market_label, ai_label)
    matrix.to_csv(CONFUSION_MATRIX_CSV)

    # Baselines.
    always_neutral_acc = float((market_label.values == "neutral").mean())
    # Majority-class: always predict the most common market label (strongest
    # naive baseline; direction accuracy must clear this to mean anything).
    majority_label = market_label.value_counts().idxmax()
    majority_acc = float((market_label.values == majority_label).mean())
    rng = np.random.default_rng(RANDOM_SEED)
    random_preds = rng.choice(list(LABELS), size=n)
    random_acc = float((random_preds == market_label.values).mean())

    metrics = {
        "mock_results": mock_results,
        "model_name": model_name,
        "prompt_version": str(sentiment["prompt_version"].iloc[0])
        if len(sentiment)
        else None,
        "n_joined": n,
        "direction_accuracy": round(direction_accuracy, 4),
        "spearman": {
            "rho": None
            if spearman["coefficient"] is None
            else round(spearman["coefficient"], 4),
            "pvalue": None
            if spearman["pvalue"] is None
            else round(spearman["pvalue"], 4),
        },
        "pearson": {
            "r": None
            if pearson["coefficient"] is None
            else round(pearson["coefficient"], 4),
            "pvalue": None
            if pearson["pvalue"] is None
            else round(pearson["pvalue"], 4),
        },
        "baselines": {
            "always_neutral_accuracy": round(always_neutral_acc, 4),
            "majority_class_accuracy": round(majority_acc, 4),
            "majority_class_label": str(majority_label),
            "random_accuracy": round(random_acc, 4),
            "random_seed": RANDOM_SEED,
        },
        "label_distribution": {
            "ai": ai_label.value_counts()
            .reindex(LABELS, fill_value=0)
            .astype(int)
            .to_dict(),
            "market": market_label.value_counts()
            .reindex(LABELS, fill_value=0)
            .astype(int)
            .to_dict(),
        },
        "confusion_matrix_labels": list(LABELS),
        "confusion_matrix": matrix.values.tolist(),
    }

    EVAL_METRICS_JSON.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    log.info("Wrote metrics to %s", EVAL_METRICS_JSON)
    log.info(
        "direction_acc=%.3f spearman_rho=%s (baseline neutral=%.3f random=%.3f)%s",
        direction_accuracy,
        metrics["spearman"]["rho"],
        always_neutral_acc,
        random_acc,
        "  [MOCK]" if mock_results else "",
    )
    return metrics


def main() -> None:
    evaluate()


if __name__ == "__main__":
    main()
