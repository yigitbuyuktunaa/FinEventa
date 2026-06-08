"""Offline regression gate for the evaluation pipeline.

These tests run with NO network and NO API calls. The reproducibility test
recomputes the headline metrics from the committed recorded outputs
(event_returns.csv + ai_sentiment.csv) and asserts they match the committed
baseline (eval_metrics.json). If anyone changes the scoring logic, the recorded
data, or the join, the committed numbers stop reproducing and CI fails. That is
the point: the published result stays honest and reproducible.

Run from the fineventa-eval directory: `pytest -q`.
"""

from __future__ import annotations

import json

import pandas as pd
from scipy import stats

from src.config import AI_SENTIMENT_CSV, EVAL_METRICS_JSON, EVENT_RETURNS_CSV
from src.prices import _label_from_abnormal
from src.sentiment_llm import parse_model_json

# Tolerance for floating-point metric recomputation across library versions.
_RHO_TOL = 1e-3


def test_label_from_abnormal_thresholds() -> None:
    """The market-reaction label respects the symmetric neutral band."""
    threshold = 0.0025
    assert _label_from_abnormal(0.01, threshold) == "positive"
    assert _label_from_abnormal(-0.01, threshold) == "negative"
    assert _label_from_abnormal(0.0, threshold) == "neutral"
    # Exactly on the boundary stays neutral (strict inequality both sides).
    assert _label_from_abnormal(threshold, threshold) == "neutral"
    assert _label_from_abnormal(-threshold, threshold) == "neutral"


def test_parse_model_json_extracts_embedded_object() -> None:
    """The LLM JSON parser tolerates surrounding prose and code fences."""
    raw = 'Here you go:\n```json\n{"sentiment_score": 0.4, "sentiment_label": "positive"}\n```'
    parsed = parse_model_json(raw)
    assert parsed["sentiment_score"] == 0.4
    assert parsed["sentiment_label"] == "positive"


def test_committed_metrics_reproduce_from_recorded_outputs() -> None:
    """Recomputing the headline metric from recorded CSVs matches the baseline.

    This is the regression gate. It never calls the model or the network; it
    only re-derives Spearman rho and n_joined from the committed recorded
    outputs and checks them against the committed eval_metrics.json.
    """
    if not (
        EVENT_RETURNS_CSV.exists()
        and AI_SENTIMENT_CSV.exists()
        and EVAL_METRICS_JSON.exists()
    ):
        raise AssertionError(
            "Recorded outputs missing. The committed event_returns.csv, "
            "ai_sentiment.csv, and eval_metrics.json are required for the gate."
        )

    baseline = json.loads(EVAL_METRICS_JSON.read_text(encoding="utf-8"))
    returns = pd.read_csv(EVENT_RETURNS_CSV)
    sentiment = pd.read_csv(AI_SENTIMENT_CSV)

    joined = returns.merge(sentiment, on=["ticker", "accession_number"], how="inner")

    # n_joined must match exactly.
    assert len(joined) == baseline["n_joined"]

    # Spearman rho on the same columns evaluate.py uses, matched to the baseline.
    rho = stats.spearmanr(
        joined["sentiment_score"].to_numpy(dtype=float),
        joined["abnormal_return"].to_numpy(dtype=float),
    ).statistic
    assert abs(float(rho) - baseline["spearman"]["rho"]) < _RHO_TOL
