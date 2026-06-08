"""Stage 4: LLM sentiment enrichment from filing text only.

Reads data/processed/filings_clean.csv and, for each filing, sends ONLY the
clean_text to an LLM together with the instruction in prompts/sentiment_prompt.md.

LEAKAGE CONTRACT (critical):
  - The model receives only the cleaned filing text.
  - No price, no abnormal return, no market label, nothing dated after the
    filing is ever placed in the prompt.
  - event_returns.csv is never opened by this module.

Provider selection (auto unless --mock):
  - Anthropic if ANTHROPIC_API_KEY is set
  - else OpenAI if OPENAI_API_KEY is set
  - else mock mode (deterministic fake outputs, clearly labelled)

Mock outputs are for exercising the pipeline plumbing only. They are tagged with
model_name="mock" so downstream evaluation marks results as mock_results=true.

Output: data/outputs/ai_sentiment.csv
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from typing import Any, Protocol

import pandas as pd

from .config import (
    AI_SENTIMENT_CSV,
    FILINGS_CLEAN_CSV,
    PROMPTS_DIR,
    get_logger,
    load_eval_config,
)

log = get_logger("sentiment_llm")

PROMPT_VERSION = "v1"
PROMPT_FILE = PROMPTS_DIR / "sentiment_prompt.md"

ANTHROPIC_MODEL = "claude-haiku-4-5-20251001"
OPENAI_MODEL = "gpt-4o-mini"

# Per-call timeout and retry budget. Fail fast so one bad call cannot stall the
# whole batch (the SDK default read timeout is 600s).
REQUEST_TIMEOUT_SECONDS = 45.0
REQUEST_MAX_RETRIES = 2

# Score thresholds used when we must derive a label from a numeric score.
_POS_THRESHOLD = 0.15
_NEG_THRESHOLD = -0.15

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


# --------------------------------------------------------------------------- #
# Output parsing helpers
# --------------------------------------------------------------------------- #
def _label_from_score(score: float) -> str:
    if score > _POS_THRESHOLD:
        return "positive"
    if score < _NEG_THRESHOLD:
        return "negative"
    return "neutral"


def _coerce_result(parsed: dict[str, Any]) -> dict[str, Any]:
    """Validate/normalize a raw model JSON dict into our schema."""
    try:
        score = float(parsed.get("sentiment_score", 0.0))
    except (TypeError, ValueError):
        score = 0.0
    score = max(-1.0, min(1.0, score))

    label = str(parsed.get("sentiment_label", "")).strip().lower()
    if label not in ("negative", "neutral", "positive"):
        label = _label_from_score(score)

    try:
        confidence = float(parsed.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = max(0.0, min(1.0, confidence))

    rationale = str(parsed.get("rationale", "")).strip()
    return {
        "sentiment_score": round(score, 4),
        "sentiment_label": label,
        "confidence": round(confidence, 4),
        "rationale": rationale,
    }


def parse_model_json(text: str) -> dict[str, Any]:
    """Extract the JSON object from a model response, tolerating fences/prose."""
    candidate = text.strip()
    fence = _JSON_FENCE_RE.search(candidate)
    if fence:
        candidate = fence.group(1)
    else:
        obj = _JSON_OBJECT_RE.search(candidate)
        if obj:
            candidate = obj.group(0)
    parsed = json.loads(candidate)
    if not isinstance(parsed, dict):
        raise ValueError("Model JSON was not an object")
    return _coerce_result(parsed)


# --------------------------------------------------------------------------- #
# Providers
# --------------------------------------------------------------------------- #
class SentimentProvider(Protocol):
    name: str
    model_name: str

    def score(self, system_prompt: str, filing_text: str) -> dict[str, Any]: ...


class MockProvider:
    """Deterministic fake outputs for testing the pipeline plumbing only."""

    name = "mock"
    model_name = "mock"

    def score(self, system_prompt: str, filing_text: str) -> dict[str, Any]:
        digest = hashlib.sha256(filing_text.encode("utf-8")).hexdigest()
        # Map the hash deterministically into [-1, 1].
        raw = int(digest[:8], 16) / 0xFFFFFFFF  # [0, 1]
        score = round(raw * 2 - 1, 4)
        return {
            "sentiment_score": score,
            "sentiment_label": _label_from_score(score),
            "confidence": 0.5,
            "rationale": "MOCK deterministic output (not a real evaluation).",
        }


class AnthropicProvider:
    name = "anthropic"
    model_name = ANTHROPIC_MODEL

    def __init__(self) -> None:
        import anthropic

        # Tight timeout + retries: the SDK default read timeout is 600s, which
        # lets a single hung call freeze the whole batch for 10+ minutes. A 45s
        # cap with a couple of retries fails fast and recovers from transients.
        self._client = anthropic.Anthropic(
            api_key=os.environ["ANTHROPIC_API_KEY"],
            timeout=REQUEST_TIMEOUT_SECONDS,
            max_retries=REQUEST_MAX_RETRIES,
        )

    def score(self, system_prompt: str, filing_text: str) -> dict[str, Any]:
        resp = self._client.messages.create(
            model=self.model_name,
            max_tokens=400,
            system=system_prompt,
            messages=[{"role": "user", "content": f"FILING TEXT:\n{filing_text}"}],
        )
        text = "".join(
            block.text for block in resp.content if getattr(block, "type", "") == "text"
        )
        return parse_model_json(text)


class OpenAIProvider:
    name = "openai"
    model_name = OPENAI_MODEL

    def __init__(self) -> None:
        from openai import OpenAI

        self._client = OpenAI(
            api_key=os.environ["OPENAI_API_KEY"],
            timeout=REQUEST_TIMEOUT_SECONDS,
            max_retries=REQUEST_MAX_RETRIES,
        )

    def score(self, system_prompt: str, filing_text: str) -> dict[str, Any]:
        resp = self._client.chat.completions.create(
            model=self.model_name,
            max_tokens=400,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"FILING TEXT:\n{filing_text}"},
            ],
        )
        return parse_model_json(resp.choices[0].message.content or "")


def select_provider(force_mock: bool) -> SentimentProvider:
    """Choose a provider following the mock / Anthropic / OpenAI precedence."""
    if force_mock:
        log.info("Using MOCK provider (deterministic, not a real evaluation).")
        return MockProvider()
    if os.environ.get("ANTHROPIC_API_KEY"):
        log.info("Using Anthropic provider (%s).", ANTHROPIC_MODEL)
        return AnthropicProvider()
    if os.environ.get("OPENAI_API_KEY"):
        log.info("Using OpenAI provider (%s).", OPENAI_MODEL)
        return OpenAIProvider()
    log.warning("No API key found; falling back to MOCK provider.")
    return MockProvider()


# --------------------------------------------------------------------------- #
# Stage entry point
# --------------------------------------------------------------------------- #
def _load_prompt() -> str:
    return PROMPT_FILE.read_text(encoding="utf-8").strip()


CSV_COLUMNS = [
    "ticker",
    "accession_number",
    "sentiment_score",
    "sentiment_label",
    "confidence",
    "rationale",
    "model_name",
    "prompt_version",
]


def _load_done_keys() -> set[tuple[str, str]]:
    """Return (ticker, accession_number) pairs already scored on disk."""
    if not AI_SENTIMENT_CSV.exists():
        return set()
    prev = pd.read_csv(AI_SENTIMENT_CSV, dtype=str).fillna("")
    return {(r["ticker"], r["accession_number"]) for _, r in prev.iterrows()}


def _append_row(row: dict[str, Any]) -> None:
    """Append a single scored row to the CSV immediately (checkpoint)."""
    write_header = not AI_SENTIMENT_CSV.exists()
    pd.DataFrame([row], columns=CSV_COLUMNS).to_csv(
        AI_SENTIMENT_CSV, mode="a", header=write_header, index=False
    )


def run_sentiment(force_mock: bool = False) -> pd.DataFrame:
    """Score filings and write data/outputs/ai_sentiment.csv incrementally.

    Resumable: each row is checkpointed to disk as soon as it is scored, and a
    re-run skips filings already present in the output. Delete the CSV first for
    a clean run (e.g. after re-collecting different filing content).
    """
    load_eval_config()  # validates config presence early
    if not FILINGS_CLEAN_CSV.exists():
        raise FileNotFoundError(
            f"{FILINGS_CLEAN_CSV} not found. Run `python -m src.clean_filing_text` first."
        )

    filings = pd.read_csv(FILINGS_CLEAN_CSV, dtype=str).fillna("")
    system_prompt = _load_prompt()
    provider = select_provider(force_mock)

    AI_SENTIMENT_CSV.parent.mkdir(parents=True, exist_ok=True)
    done = _load_done_keys()
    if done:
        log.info("Resuming: %s filings already scored, skipping them", len(done))

    scored = 0
    for _, f in filings.iterrows():
        ticker = f["ticker"]
        accession = f["accession_number"]
        if (ticker, accession) in done:
            continue
        filing_text = f.get("clean_text", "")
        if not filing_text.strip():
            log.warning("Empty clean_text for %s %s, skipping", ticker, accession)
            continue
        try:
            result = provider.score(system_prompt, filing_text)
        except Exception as exc:  # one bad call should not kill the batch
            log.warning("Sentiment call failed for %s %s: %s", ticker, accession, exc)
            continue

        _append_row(
            {
                "ticker": ticker,
                "accession_number": accession,
                "sentiment_score": result["sentiment_score"],
                "sentiment_label": result["sentiment_label"],
                "confidence": result["confidence"],
                "rationale": result["rationale"],
                "model_name": provider.model_name,
                "prompt_version": PROMPT_VERSION,
            }
        )
        scored += 1
        log.info(
            "Scored %s %s -> %s (%s)",
            ticker,
            accession,
            result["sentiment_label"],
            provider.name,
        )

    df = (
        pd.read_csv(AI_SENTIMENT_CSV)
        if AI_SENTIMENT_CSV.exists()
        else pd.DataFrame(columns=CSV_COLUMNS)
    )
    log.info("Scored %s new rows; %s total in %s", scored, len(df), AI_SENTIMENT_CSV)
    if provider.name == "mock":
        log.warning("These are MOCK results. Do not present them as a real evaluation.")
    return df


def main() -> None:
    parser = argparse.ArgumentParser(
        description="LLM sentiment enrichment for 8-K filings."
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Force deterministic mock outputs (no API call).",
    )
    args = parser.parse_args()
    run_sentiment(force_mock=args.mock)


if __name__ == "__main__":
    main()
