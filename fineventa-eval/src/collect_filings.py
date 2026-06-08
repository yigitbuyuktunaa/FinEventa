"""Stage 1: collect SEC EDGAR 8-K filings for the configured tickers.

Uses the official SEC JSON endpoints (no scraping of HTML index pages for
metadata):
  - https://www.sec.gov/files/company_tickers.json   (ticker -> CIK)
  - https://data.sec.gov/submissions/CIK##########.json  (per-company filings)

Then fetches the primary filing document (raw HTML/text) for each 8-K.

SEC fair-access rules require a descriptive User-Agent with contact info and
ask clients to stay under ~10 requests/second. We send the UA on every request
and pace ourselves with a small sleep.

Output: data/raw/filings.csv
"""

from __future__ import annotations

import re
import time
from typing import Any

import pandas as pd
import requests

from .config import (
    FILINGS_RAW_CSV,
    EvalConfig,
    get_logger,
    load_eval_config,
    load_tickers,
    resolve_sec_user_agent,
)

log = get_logger("collect_filings")

COMPANY_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik10}.json"
ARCHIVE_DOC_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc_nodash}/{doc}"
ARCHIVE_INDEX_URL = (
    "https://www.sec.gov/Archives/edgar/data/{cik}/{acc_nodash}/{accession}-index.htm"
)
ARCHIVE_INDEX_JSON_URL = (
    "https://www.sec.gov/Archives/edgar/data/{cik}/{acc_nodash}/index.json"
)

# Be polite to SEC. 0.2s between requests keeps us well under the 10 req/s limit.
REQUEST_SLEEP_SECONDS = 0.2
REQUEST_TIMEOUT_SECONDS = 30

# Many 8-Ks (especially item 2.02 earnings) are a cover page that incorporates
# the real news by reference into an attached exhibit (the press release). The
# substance is NOT in the primary document, so we must also fetch the exhibits
# or the LLM only sees an empty shell.
#
# Exhibit filenames are wildly inconsistent across filers (ex99_1.htm, ex991.htm,
# q1fy27pr.htm, cfocommentary.htm, ...) and the index.json `type` field is
# unreliable, so we cannot match by name alone. Instead we fetch every content
# document and only exclude the known non-narrative ones: index/header files,
# the full-submission .txt, XBRL render files (R1.htm), and the primary doc.
TEXT_DOC_EXTENSIONS = (".htm", ".html", ".txt")
MAX_EXHIBITS_PER_FILING = 5
# XBRL viewer render files (R1.htm, R2.htm, ...) carry no narrative content.
_XBRL_RENDER_RE = re.compile(r"^R\d+\.htm", re.IGNORECASE)
# Names that suggest the actual news. Fetched first so they survive truncation.
_PRIORITY_DOC_RE = re.compile(
    r"(press|release|earning|result|commentary|financial|ex.?-?99|pr\.htm)",
    re.IGNORECASE,
)


def _sec_get(url: str, user_agent: str, *, as_json: bool = False) -> Any:
    """GET a SEC URL with the required headers and basic retry handling."""
    headers = {
        "User-Agent": user_agent,
        "Accept-Encoding": "gzip, deflate",
        "Host": url.split("/")[2],
    }
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            resp = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS)
            time.sleep(REQUEST_SLEEP_SECONDS)
            if resp.status_code == 200:
                return resp.json() if as_json else resp.text
            if resp.status_code in (403, 429):
                wait = 2 * (attempt + 1)
                log.warning(
                    "SEC returned %s for %s, backing off %ss",
                    resp.status_code,
                    url,
                    wait,
                )
                time.sleep(wait)
                continue
            log.warning("SEC returned %s for %s", resp.status_code, url)
            return None
        except requests.RequestException as exc:  # network hiccup, retry
            last_exc = exc
            log.warning("Request error for %s (attempt %s): %s", url, attempt + 1, exc)
            time.sleep(1 + attempt)
    if last_exc is not None:
        log.error("Giving up on %s: %s", url, last_exc)
    return None


def _build_ticker_cik_map(user_agent: str) -> dict[str, dict[str, str]]:
    """Map upper-case ticker -> {cik (zero-padded 10), title}."""
    data = _sec_get(COMPANY_TICKERS_URL, user_agent, as_json=True)
    if not data:
        return {}
    mapping: dict[str, dict[str, str]] = {}
    for row in data.values():
        ticker = str(row.get("ticker", "")).upper()
        cik = int(row.get("cik_str", 0))
        if ticker and cik:
            mapping[ticker] = {
                "cik10": f"{cik:010d}",
                "title": str(row.get("title", "")),
            }
    return mapping


def _is_content_document(name: str, accession: str, primary_doc: str) -> bool:
    """True if a filing-folder document carries narrative content worth reading.

    Excludes the primary doc (fetched separately), the index/header files and
    full-submission .txt (all prefixed with the accession number), and XBRL
    render files. Everything else (press release, CFO commentary, exhibits) is
    treated as content regardless of its filename.
    """
    low = name.lower()
    if not low.endswith(TEXT_DOC_EXTENSIONS):
        return False
    if name == primary_doc:
        return False
    if name.startswith(accession):  # full-submission .txt + index/header files
        return False
    if "-index" in low or "index-headers" in low:
        return False
    if _XBRL_RENDER_RE.match(name):
        return False
    return True


def _fetch_exhibit_text(
    cik: str, acc_nodash: str, accession: str, primary_doc: str, user_agent: str
) -> str:
    """Fetch the filing's content exhibits and return their concatenated text.

    Reads the accession folder's index.json, keeps the content documents,
    fetches the news-bearing ones first (so they survive downstream truncation),
    and stitches them together with markers so the LLM sees the actual news.
    """
    index = _sec_get(
        ARCHIVE_INDEX_JSON_URL.format(cik=cik, acc_nodash=acc_nodash),
        user_agent,
        as_json=True,
    )
    if not index:
        return ""
    items = index.get("directory", {}).get("item", [])
    names = [str(item.get("name", "")) for item in items]
    content = [n for n in names if _is_content_document(n, accession, primary_doc)]
    # Stable sort: news-bearing documents first, otherwise keep folder order.
    content.sort(key=lambda n: 0 if _PRIORITY_DOC_RE.search(n) else 1)

    parts: list[str] = []
    for name in content[:MAX_EXHIBITS_PER_FILING]:
        text = _sec_get(
            ARCHIVE_DOC_URL.format(cik=cik, acc_nodash=acc_nodash, doc=name), user_agent
        )
        if text:
            parts.append(f"\n\n--- EXHIBIT {name} ---\n\n{text}")
    return "".join(parts)


def _collect_for_ticker(
    ticker: str,
    meta: dict[str, str],
    cfg: EvalConfig,
    user_agent: str,
) -> list[dict[str, Any]]:
    """Collect up to max_filings_per_ticker 8-K filings for one ticker."""
    cik10 = meta["cik10"]
    cik = str(int(cik10))  # un-padded for archive URLs
    subs = _sec_get(SUBMISSIONS_URL.format(cik10=cik10), user_agent, as_json=True)
    if not subs:
        log.warning("No submissions JSON for %s (CIK %s)", ticker, cik10)
        return []

    company_name = subs.get("name", meta.get("title", ""))
    recent = subs.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    accession_numbers = recent.get("accessionNumber", [])
    filing_dates = recent.get("filingDate", [])
    acceptance_dts = recent.get("acceptanceDateTime", [])
    primary_docs = recent.get("primaryDocument", [])

    rows: list[dict[str, Any]] = []
    for i, form in enumerate(forms):
        if len(rows) >= cfg.max_filings_per_ticker:
            break
        if form != cfg.form_type:
            continue
        filing_date = filing_dates[i] if i < len(filing_dates) else ""
        if not (cfg.start_date <= filing_date <= cfg.end_date):
            continue

        accession = accession_numbers[i]
        acc_nodash = accession.replace("-", "")
        primary_doc = primary_docs[i] if i < len(primary_docs) else ""
        acceptance_dt = acceptance_dts[i] if i < len(acceptance_dts) else ""

        doc_url = ARCHIVE_DOC_URL.format(
            cik=cik, acc_nodash=acc_nodash, doc=primary_doc
        )
        index_url = ARCHIVE_INDEX_URL.format(
            cik=cik, acc_nodash=acc_nodash, accession=accession
        )

        primary_html = _sec_get(doc_url, user_agent) if primary_doc else None
        if primary_html is None:
            log.warning("Could not fetch primary doc for %s %s", ticker, accession)
            primary_html = ""

        # Pull the EX-99 press release(s) so earnings/news 8-Ks are not empty shells.
        # Lead with the exhibit: it carries the actual news (revenue, guidance,
        # management quote), so it must survive the downstream length truncation.
        # The cover page (item numbers, XBRL boilerplate) follows and may be cut.
        exhibit_text = _fetch_exhibit_text(
            cik, acc_nodash, accession, primary_doc, user_agent
        )
        raw_text = f"{exhibit_text}\n\n{primary_html}" if exhibit_text else primary_html

        rows.append(
            {
                "ticker": ticker,
                "company_name": company_name,
                "cik": cik10,
                "accession_number": accession,
                "filing_date": filing_date,
                "acceptance_datetime": acceptance_dt,
                "filing_url": index_url,
                "raw_text": raw_text,
                "form_type": form,
            }
        )
        log.info(
            "Collected %s %s (%s) | %s chars%s",
            ticker,
            accession,
            filing_date,
            len(raw_text),
            " +EX99" if exhibit_text else "",
        )

    log.info("Ticker %s: %s 8-K filings in window", ticker, len(rows))
    return rows


def collect_filings() -> pd.DataFrame:
    """Run the full collection and write data/raw/filings.csv."""
    cfg = load_eval_config()
    tickers = load_tickers()
    user_agent = resolve_sec_user_agent(cfg)

    if "contact@example.com" in user_agent:
        log.warning(
            "SEC_USER_AGENT still uses the placeholder contact address. "
            "Replace it with your own (env SEC_USER_AGENT or config) before heavy use."
        )

    log.info("Building ticker -> CIK map from SEC")
    ticker_map = _build_ticker_cik_map(user_agent)

    all_rows: list[dict[str, Any]] = []
    for ticker in tickers:
        meta = ticker_map.get(ticker)
        if meta is None:
            log.warning(
                "Ticker %s not found in SEC company_tickers.json, skipping", ticker
            )
            continue
        all_rows.extend(_collect_for_ticker(ticker, meta, cfg, user_agent))

    df = pd.DataFrame(all_rows)
    FILINGS_RAW_CSV.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(FILINGS_RAW_CSV, index=False)
    log.info("Wrote %s filings to %s", len(df), FILINGS_RAW_CSV)
    return df


def main() -> None:
    collect_filings()


if __name__ == "__main__":
    main()
