"""Shared configuration, paths, and logging for the evaluation pipeline.

Everything resolves relative to the project root (the directory that contains
this `src/` package), so the scripts work regardless of the current working
directory.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

# Load a local .env (if present) so SEC_USER_AGENT / ANTHROPIC_API_KEY etc. can
# live in a file instead of being exported every shell session. Optional: if
# python-dotenv is not installed we silently fall back to real env vars.
try:
    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env")
except ImportError:
    pass

CONFIG_DIR = PROJECT_ROOT / "config"
PROMPTS_DIR = PROJECT_ROOT / "prompts"
REPORTS_DIR = PROJECT_ROOT / "reports"

DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
OUTPUTS_DIR = DATA_DIR / "outputs"

# Canonical intermediate file locations. Every stage reads/writes these so a
# human can inspect each step independently.
FILINGS_RAW_CSV = RAW_DIR / "filings.csv"
FILINGS_CLEAN_CSV = PROCESSED_DIR / "filings_clean.csv"
EVENT_RETURNS_CSV = PROCESSED_DIR / "event_returns.csv"
AI_SENTIMENT_CSV = OUTPUTS_DIR / "ai_sentiment.csv"
EVAL_METRICS_JSON = OUTPUTS_DIR / "eval_metrics.json"
CONFUSION_MATRIX_CSV = OUTPUTS_DIR / "confusion_matrix.csv"
EVAL_JOINED_CSV = OUTPUTS_DIR / "eval_joined.csv"
EVAL_REPORT_MD = REPORTS_DIR / "eval_report.md"

# Ordinal label space shared across the whole pipeline.
LABELS: tuple[str, str, str] = ("negative", "neutral", "positive")

_LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"


def get_logger(name: str) -> logging.Logger:
    """Return a module logger with a sensible default handler."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(_LOG_FORMAT))
        logger.addHandler(handler)
        logger.setLevel(os.environ.get("FINEVENTA_EVAL_LOG_LEVEL", "INFO"))
        logger.propagate = False
    return logger


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Expected a mapping in {path}, got {type(data).__name__}")
    return data


def load_tickers() -> list[str]:
    """Load the ticker universe from config/tickers.yaml."""
    data = _load_yaml(CONFIG_DIR / "tickers.yaml")
    tickers = data.get("tickers") or []
    return [str(t).strip().upper() for t in tickers if str(t).strip()]


@dataclass(frozen=True)
class EvalConfig:
    """Typed view over config/eval_config.yaml."""

    start_date: str
    end_date: str
    benchmark: str
    form_type: str
    max_filings_per_ticker: int
    event_window: tuple[int, int]
    after_close_cutoff_et: str
    neutral_threshold: float
    sec_user_agent: str
    max_filing_chars: int

    @property
    def cutoff_hour(self) -> int:
        return int(self.after_close_cutoff_et.split(":")[0])

    @property
    def cutoff_minute(self) -> int:
        return int(self.after_close_cutoff_et.split(":")[1])


def load_eval_config() -> EvalConfig:
    """Load and normalize config/eval_config.yaml."""
    data = _load_yaml(CONFIG_DIR / "eval_config.yaml")
    window = data.get("event_window", [0, 1])
    return EvalConfig(
        start_date=str(data["start_date"]),
        end_date=str(data["end_date"]),
        benchmark=str(data["benchmark"]).upper(),
        form_type=str(data["form_type"]),
        max_filings_per_ticker=int(data["max_filings_per_ticker"]),
        event_window=(int(window[0]), int(window[1])),
        after_close_cutoff_et=str(data["after_close_cutoff_et"]),
        neutral_threshold=float(data["neutral_threshold"]),
        sec_user_agent=str(
            data.get("sec_user_agent", "FinEventa research contact@example.com")
        ),
        max_filing_chars=int(data.get("max_filing_chars", 20000)),
    )


def resolve_sec_user_agent(cfg: EvalConfig) -> str:
    """Prefer the SEC_USER_AGENT env var, fall back to the config value.

    SEC requires a descriptive User-Agent that includes contact info. Replace
    the placeholder before doing real collection.
    """
    return os.environ.get("SEC_USER_AGENT", cfg.sec_user_agent).strip()
