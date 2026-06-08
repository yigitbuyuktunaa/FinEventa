"""Stage 6: human-readable Markdown report.

Reads the metrics and intermediate CSVs and writes reports/eval_report.md.
Pure presentation: no metric is recomputed here, so the report can never
disagree with eval_metrics.json.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from .config import (
    AI_SENTIMENT_CSV,
    EVAL_JOINED_CSV,
    EVAL_METRICS_JSON,
    EVAL_REPORT_MD,
    EVENT_RETURNS_CSV,
    FILINGS_RAW_CSV,
    LABELS,
    get_logger,
    load_eval_config,
    load_tickers,
)

log = get_logger("report")


def _read_csv_len(path: Any) -> int:
    if not path.exists():
        return 0
    try:
        return len(pd.read_csv(path))
    except Exception:
        return 0


def _fmt(value: Any) -> str:
    return "n/a" if value is None else str(value)


def _confusion_table(metrics: dict[str, Any]) -> str:
    labels = metrics.get("confusion_matrix_labels", list(LABELS))
    matrix = metrics.get("confusion_matrix")
    if not matrix:
        return "_No confusion matrix available._"
    header = "| market \\ AI | " + " | ".join(labels) + " |"
    sep = "|" + "---|" * (len(labels) + 1)
    lines = [header, sep]
    for i, row_label in enumerate(labels):
        cells = " | ".join(str(c) for c in matrix[i])
        lines.append(f"| **{row_label}** | {cells} |")
    return "\n".join(lines)


def _dist_line(dist: dict[str, int]) -> str:
    return ", ".join(f"{k}={dist.get(k, 0)}" for k in LABELS)


def generate_report() -> str:
    """Build reports/eval_report.md from the saved artifacts."""
    if not EVAL_METRICS_JSON.exists():
        raise FileNotFoundError(
            f"{EVAL_METRICS_JSON} not found. Run `python -m src.evaluate` first."
        )

    cfg = load_eval_config()
    tickers = load_tickers()
    metrics = json.loads(EVAL_METRICS_JSON.read_text(encoding="utf-8"))

    n_collected = _read_csv_len(FILINGS_RAW_CSV)
    n_priced = _read_csv_len(EVENT_RETURNS_CSV)
    n_scored = _read_csv_len(AI_SENTIMENT_CSV)
    n_eval = metrics.get("n_joined", _read_csv_len(EVAL_JOINED_CSV))

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    mock = metrics.get("mock_results", False)
    mock_banner = (
        "\n> **WARNING: MOCK RESULTS.** Sentiment was generated in mock mode "
        "(deterministic fake outputs). These numbers exercise the pipeline only "
        "and are not a real evaluation.\n"
        if mock
        else ""
    )

    spearman = metrics.get("spearman", {})
    pearson = metrics.get("pearson", {})
    baselines = metrics.get("baselines", {})
    dist = metrics.get("label_distribution", {"ai": {}, "market": {}})

    lines = [
        "# FinEventa - Level 1 MVP Evaluation Report",
        "",
        f"Generated: {generated_at}",
        f"Model: `{metrics.get('model_name', 'unknown')}` | "
        f"Prompt: `{metrics.get('prompt_version', 'n/a')}`",
        mock_banner,
        "## Dataset summary",
        "",
        f"- Filings collected: **{n_collected}**",
        f"- Filings matched with prices: **{n_priced}**",
        f"- Filings scored by LLM: **{n_scored}**",
        f"- Filings evaluated (joined): **{n_eval}**",
        f"- Date range: **{cfg.start_date} to {cfg.end_date}**",
        f"- Tickers: {', '.join(tickers)}",
        f"- Benchmark: {cfg.benchmark} | Form: {cfg.form_type} | "
        f"Event window: [0, +1] | Neutral threshold: {cfg.neutral_threshold}",
        "",
        "## Method (plain English)",
        "",
        "For each SEC 8-K filing we ask an LLM to read only the filing text and "
        "judge the likely short-term market sentiment (a score from -1 to +1 and "
        "a negative/neutral/positive label). Separately, and without the model "
        "seeing any of it, we measure how the stock actually moved over the next "
        "trading day relative to the benchmark (the abnormal return), and turn "
        "that into a negative/neutral/positive label using a fixed threshold. We "
        "then check whether the model's text-only judgement lines up with what "
        "the market did.",
        "",
        "## Leakage warning (the core research rule)",
        "",
        "- The LLM saw **only the filing text**. No prices, no future returns, no "
        "abnormal return, no market label, nothing dated after the filing.",
        "- Price data was used **only after** sentiment generation, to build the "
        "ground-truth labels. The sentiment stage never reads the returns file.",
        "- If this separation is broken the evaluation is invalid.",
        "",
        "## Metrics",
        "",
        f"- Direction accuracy (AI label vs market label): "
        f"**{_fmt(metrics.get('direction_accuracy'))}**",
        f"- Spearman correlation (score vs abnormal return): "
        f"**{_fmt(spearman.get('rho'))}** (p={_fmt(spearman.get('pvalue'))})  _[primary]_",
        f"- Pearson correlation (secondary): "
        f"**{_fmt(pearson.get('r'))}** (p={_fmt(pearson.get('pvalue'))})",
        "",
        "### Baselines (context is mandatory)",
        "",
        f"- Always-neutral accuracy: **{_fmt(baselines.get('always_neutral_accuracy'))}**",
        f"- Majority-class accuracy (always '{baselines.get('majority_class_label')}'): "
        f"**{_fmt(baselines.get('majority_class_accuracy'))}**",
        f"- Random accuracy (seed {baselines.get('random_seed')}): "
        f"**{_fmt(baselines.get('random_accuracy'))}**",
        "",
        "Direction accuracy on a 3-label scheme is unreliable here: the market "
        "neutral_threshold is tiny so the market is almost never neutral, while "
        "the AI labels many filings neutral. The threshold-independent Spearman "
        "is the metric to trust (but it is not immune to event-window choice).",
        "",
        "### Label distribution",
        "",
        f"- AI: {_dist_line(dist.get('ai', {}))}",
        f"- Market: {_dist_line(dist.get('market', {}))}",
        "",
        "### Confusion matrix (rows = market truth, columns = AI prediction)",
        "",
        _confusion_table(metrics),
        "",
        "## Main limitations",
        "",
        "- Abnormal return is a **proxy** for market reaction, not perfect true "
        "sentiment.",
        "- Daily close-to-close data is **noisy**; intraday reaction is lost.",
        "- **Same-day confounding news** (other 8-Ks, earnings, macro) can move "
        "the price independently of the studied filing.",
        "- **Small MVP sample size**: bucket-level estimates are wide.",
        "- **LLM memorization / look-ahead risk**: the model may recall outcomes "
        "of famous events from training data. Prefer filings after the model's "
        "training cutoff, or report this as a validity threat.",
        "- **Market-adjusted** return only (alpha=0, beta=1); no estimation-window "
        "market model yet.",
        "",
        "## Next steps (Level 2/3)",
        "",
        "- Larger N (the draft methodology targets 300-500 events).",
        "- Better 8-K item filtering (exclude/flag item 2.02 earnings, multi-8-K days).",
        "- Market-model normal returns over an estimation window.",
        "- Standardized CAR (SCAR) with fixed-sigma buckets.",
        "- Robustness windows ([0,0], [-1,+1]).",
        "- Permutation test on Spearman rho; kappa > 0 test.",
        "- Quadratic weighted kappa for the 5-bucket ordinal version.",
        "",
        "---",
        "",
        "_Generated by the FinEventa Level 1 MVP evaluation pipeline. See README.md._",
    ]

    report = "\n".join(lines) + "\n"
    EVAL_REPORT_MD.parent.mkdir(parents=True, exist_ok=True)
    EVAL_REPORT_MD.write_text(report, encoding="utf-8")
    log.info("Wrote report to %s", EVAL_REPORT_MD)
    if mock:
        log.warning("Report reflects MOCK results.")
    return report


def main() -> None:
    generate_report()


if __name__ == "__main__":
    main()
