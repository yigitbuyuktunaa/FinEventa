"""Stage 2: clean raw 8-K filing text for LLM consumption.

Reads data/raw/filings.csv, produces data/processed/filings_clean.csv.

Cleaning is deliberately conservative: strip HTML if present, collapse runs of
whitespace, and optionally truncate very long filings (with a flag) so the LLM
prompt stays bounded. We do NOT try to extract specific 8-K items here; that is
a Level 2 improvement (item-aware filtering).
"""

from __future__ import annotations

import re

import pandas as pd
from bs4 import BeautifulSoup

from .config import (
    FILINGS_CLEAN_CSV,
    FILINGS_RAW_CSV,
    get_logger,
    load_eval_config,
)

log = get_logger("clean_filing_text")

_WHITESPACE_RE = re.compile(r"\s+")
_HTML_HINT_RE = re.compile(r"<[a-zA-Z/!][^>]*>")


def _looks_like_html(text: str) -> bool:
    return bool(_HTML_HINT_RE.search(text))


def clean_text(raw: str) -> str:
    """Strip HTML/scripts and normalize whitespace without destroying content."""
    if not isinstance(raw, str) or not raw.strip():
        return ""

    text = raw
    if _looks_like_html(text):
        soup = BeautifulSoup(text, "html.parser")
        # Drop non-content nodes entirely so their text does not leak in.
        for tag in soup(["script", "style", "head", "title", "meta", "link"]):
            tag.decompose()
        text = soup.get_text(separator=" ")

    # Normalize unicode spaces and collapse runs of whitespace.
    text = text.replace("\xa0", " ").replace("​", "")
    text = _WHITESPACE_RE.sub(" ", text).strip()
    return text


def clean_filings() -> pd.DataFrame:
    """Clean every filing and write data/processed/filings_clean.csv."""
    cfg = load_eval_config()
    if not FILINGS_RAW_CSV.exists():
        raise FileNotFoundError(
            f"{FILINGS_RAW_CSV} not found. Run `python -m src.collect_filings` first."
        )

    df = pd.read_csv(FILINGS_RAW_CSV, dtype=str).fillna("")
    log.info("Cleaning %s filings (max_filing_chars=%s)", len(df), cfg.max_filing_chars)

    clean_texts: list[str] = []
    char_counts: list[int] = []
    truncated_flags: list[bool] = []

    for raw in df.get("raw_text", pd.Series([], dtype=str)):
        cleaned = clean_text(raw)
        was_truncated = False
        if cfg.max_filing_chars > 0 and len(cleaned) > cfg.max_filing_chars:
            cleaned = cleaned[: cfg.max_filing_chars]
            was_truncated = True
        clean_texts.append(cleaned)
        char_counts.append(len(cleaned))
        truncated_flags.append(was_truncated)

    out = df.drop(columns=["raw_text"], errors="ignore").copy()
    out["clean_text"] = clean_texts
    out["clean_text_char_count"] = char_counts
    out["was_truncated"] = truncated_flags

    empty = int((out["clean_text_char_count"] == 0).sum())
    if empty:
        log.warning("%s filings produced empty clean_text", empty)

    FILINGS_CLEAN_CSV.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(FILINGS_CLEAN_CSV, index=False)
    log.info(
        "Wrote %s cleaned filings to %s (%s truncated)",
        len(out),
        FILINGS_CLEAN_CSV,
        int(sum(truncated_flags)),
    )
    return out


def main() -> None:
    clean_filings()


if __name__ == "__main__":
    main()
