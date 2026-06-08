"""Pipeline runner: orchestrate all six stages, or a subset.

Examples:
  python -m src.run_pipeline --mock                 # full run, mock sentiment
  python -m src.run_pipeline                         # full run, real LLM if key set
  python -m src.run_pipeline --steps prices evaluate report
  python -m src.run_pipeline --from sentiment_llm --mock

Individual stages can also be run directly:
  python -m src.collect_filings
  python -m src.clean_filing_text
  python -m src.prices
  python -m src.sentiment_llm --mock
  python -m src.evaluate
  python -m src.report
"""

from __future__ import annotations

import argparse

from . import (
    clean_filing_text,
    collect_filings,
    evaluate,
    prices,
    report,
    sentiment_llm,
)
from .config import get_logger

log = get_logger("run_pipeline")

# Ordered stage registry. Each entry: (name, callable). sentiment_llm takes the
# mock flag; the rest ignore kwargs.
STEP_ORDER = [
    "collect_filings",
    "clean_filing_text",
    "prices",
    "sentiment_llm",
    "evaluate",
    "report",
]


def _run_step(name: str, force_mock: bool) -> None:
    log.info("=== STEP: %s ===", name)
    if name == "collect_filings":
        collect_filings.collect_filings()
    elif name == "clean_filing_text":
        clean_filing_text.clean_filings()
    elif name == "prices":
        prices.compute_event_returns()
    elif name == "sentiment_llm":
        sentiment_llm.run_sentiment(force_mock=force_mock)
    elif name == "evaluate":
        evaluate.evaluate()
    elif name == "report":
        report.generate_report()
    else:
        raise ValueError(f"Unknown step: {name}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="FinEventa Level 1 MVP evaluation pipeline runner."
    )
    parser.add_argument(
        "--mock", action="store_true", help="Use deterministic mock sentiment."
    )
    parser.add_argument(
        "--steps",
        nargs="+",
        choices=STEP_ORDER,
        help="Run only these steps (in pipeline order).",
    )
    parser.add_argument(
        "--from",
        dest="from_step",
        choices=STEP_ORDER,
        help="Run from this step to the end.",
    )
    args = parser.parse_args()

    if args.steps:
        steps = [s for s in STEP_ORDER if s in set(args.steps)]
    elif args.from_step:
        steps = STEP_ORDER[STEP_ORDER.index(args.from_step) :]
    else:
        steps = list(STEP_ORDER)

    log.info("Running steps: %s (mock=%s)", steps, args.mock)
    for name in steps:
        _run_step(name, force_mock=args.mock)
    log.info("Pipeline complete.")


if __name__ == "__main__":
    main()
