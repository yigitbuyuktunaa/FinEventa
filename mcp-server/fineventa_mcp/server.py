"""FinEventa MCP server -- 6 tools + 1 resource for AI clients (Claude Desktop, Cursor, etc.).

Each tool calls the user's running FinEventa REST API over HTTP with a Bearer
API key. No database logic lives here. The server speaks stdio transport (MCP
default for local AI clients).

Run: fineventa-mcp  (entry-point defined in pyproject.toml)
Env: FINEVENTA_API_KEY (required), FINEVENTA_API_URL (optional, default http://localhost:8000)
"""

from mcp.server.fastmcp import FastMCP

from fineventa_mcp.client import FineventaClient, FineventaError
from fineventa_mcp.config import load_config

mcp: FastMCP = FastMCP("FinEventa")


def _build_client() -> FineventaClient:
    """Build a fresh FineventaClient from environment config.

    Per-call construction is intentional: stdio transport is single-user and
    short-lived, so connection reuse is not worth the complexity of a shared
    module-level client with lifecycle management.
    """
    return FineventaClient(config=load_config())


# ---------------------------------------------------------------------------
# Core read tools
# ---------------------------------------------------------------------------


@mcp.tool()
async def list_filings(
    source: str | None = None,
    ticker: str | None = None,
    category: str | None = None,
    filing_type: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    enrichment_status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, object]:
    """List financial filings from the user's FinEventa instance, with optional filters.

    Queries the /v1/filings endpoint. Returns a page of filings plus pagination
    metadata so the agent can fetch subsequent pages.

    Args:
        source: Data source filter. One of: kap, sec_edgar, tcmb_evds, tuik.
        ticker: Company ticker symbol (e.g. "AKBNK"). Case-insensitive -- uppercased automatically.
        category: Filing category. One of: announcement, dividend, corporate_action,
            financial_report, material_event, regulatory, merger_acquisition,
            macro_data, other.
        filing_type: Free-text filing type filter (e.g. "FR", "8-K").
        from_date: Start datetime in ISO 8601 format (e.g. "2025-01-01T00:00:00Z").
        to_date: End datetime in ISO 8601 format.
        enrichment_status: AI enrichment status filter. One of: pending, processing, done, failed.
        limit: Number of results to return (1-200, default 50).
        offset: Pagination offset (0-100000, default 0).

    Returns:
        Dict with keys "filings" (list of filing objects) and "pagination"
        (dict with total, limit, offset, next).
    """
    params: dict[str, str | int | bool] = {"limit": limit, "offset": offset}
    if source is not None:
        params["source"] = source
    if ticker is not None:
        params["ticker"] = ticker.upper()
    if category is not None:
        params["category"] = category
    if filing_type is not None:
        params["filing_type"] = filing_type
    if from_date is not None:
        # Wire param name is literally "from" (reserved word in Python, mapped here)
        params["from"] = from_date
    if to_date is not None:
        params["to"] = to_date
    if enrichment_status is not None:
        params["enrichment_status"] = enrichment_status

    async with _build_client() as client:
        envelope = await client.get("/v1/filings", params=params)

    return {"filings": envelope["data"], "pagination": envelope["pagination"]}


@mcp.tool()
async def get_latest_filings(
    limit: int = 10,
    source: str | None = None,
    ticker: str | None = None,
    category: str | None = None,
    include_pending: bool = False,
) -> list[object]:
    """Return the most recent filings from the user's FinEventa instance.

    Queries the /v1/filings/latest endpoint. Useful for a quick "what happened
    today?" check without knowing specific tickers or dates.

    Args:
        limit: Number of results to return (1-50, default 10).
        source: Data source filter. One of: kap, sec_edgar, tcmb_evds, tuik.
        ticker: Company ticker symbol. Case-insensitive -- uppercased automatically.
        category: Filing category filter (see list_filings for valid values).
        include_pending: If true, include filings that are still being processed.

    Returns:
        List of filing objects ordered by published_at descending.
    """
    params: dict[str, str | int | bool] = {"limit": limit, "include_pending": include_pending}
    if source is not None:
        params["source"] = source
    if ticker is not None:
        params["ticker"] = ticker.upper()
    if category is not None:
        params["category"] = category

    async with _build_client() as client:
        envelope = await client.get("/v1/filings/latest", params=params)

    data = envelope["data"]
    if not isinstance(data, list):
        raise FineventaError("Unexpected response shape from FinEventa API: /v1/filings/latest.")
    return data


@mcp.tool()
async def get_filing(filing_id: int) -> dict[str, object]:
    """Return full detail of a single filing, including AI enrichment when available.

    Queries /v1/filings/{filing_id}. The "enrichment" field (when present and
    not null) contains: summary_tr (Turkish summary), summary_en (English
    summary), sentiment_score (-1.0 to 1.0), category, event_subtype, and
    importance score produced by the FinEventa AI pipeline.

    Args:
        filing_id: Internal integer ID of the filing (>= 1). Obtain from
            list_filings or get_latest_filings.

    Returns:
        Filing detail dict. Raises FineventaError (user-visible message) if
        the filing does not exist (404).
    """
    async with _build_client() as client:
        envelope = await client.get(f"/v1/filings/{filing_id}")

    data = envelope["data"]
    if not isinstance(data, dict):
        raise FineventaError(
            f"Unexpected response shape from FinEventa API: /v1/filings/{filing_id}."
        )
    return data


# ---------------------------------------------------------------------------
# AI enrichment tools (4-state contract: done / pending / failed / error)
# ---------------------------------------------------------------------------


@mcp.tool()
async def get_filing_summary(filing_id: int) -> dict[str, object]:
    """Return the AI-generated bilingual summary for a filing.

    Queries /v1/filings/{filing_id}/summary. The FinEventa AI pipeline produces
    a Turkish summary (summary_tr) and an English summary (summary_en) for every
    ingested filing. Summaries are generated asynchronously, so the enrichment
    state must be checked on each call.

    The tool returns a tagged dict whose "status" key tells you what to do next:

    - "done": enrichment is complete. "result" contains the payload with
      notification_id, summary_tr, summary_en, and processed_at.
    - "pending": enrichment is still running. "retry_after_seconds" gives the
      server-recommended wait time before retrying; "message" has a human
      description. Do not hammer the endpoint -- wait the recommended interval.
    - "failed": the AI pipeline encountered an unrecoverable error for this
      filing. Surface the message to the user and do not retry automatically.

    Args:
        filing_id: Internal integer ID of the filing (>= 1). Obtain from
            list_filings or get_latest_filings.

    Returns:
        Tagged dict with "status" key ("done" | "pending" | "failed") and
        state-specific fields. Raises FineventaError if the filing does not
        exist (404), the API key is invalid (401), or the API is unreachable.
    """
    async with _build_client() as client:
        return await client.get_enrichment(f"/v1/filings/{filing_id}/summary")


@mcp.tool()
async def get_filing_sentiment(filing_id: int) -> dict[str, object]:
    """Return the AI-generated sentiment score for a filing.

    Queries /v1/filings/{filing_id}/sentiment. The FinEventa AI pipeline scores
    the textual tone of a filing on a continuous scale from -1.0 (strongly
    negative) to 1.0 (strongly positive). A score of 0 is neutral.

    IMPORTANT: the sentiment_score reflects the *textual tone* of the disclosure
    language, not a stock-price forecast. Bearish language in a filing does not
    directly imply a price decline; many regulatory disclosures use cautious
    language by convention regardless of commercial significance.

    The tool returns a tagged dict whose "status" key tells you what to do next:

    - "done": enrichment is complete. "result" contains notification_id,
      sentiment_score (-1.0 to 1.0), and processed_at.
    - "pending": enrichment is still running. Wait retry_after_seconds before
      calling again.
    - "failed": the AI pipeline failed for this filing. Do not retry.

    Args:
        filing_id: Internal integer ID of the filing (>= 1). Obtain from
            list_filings or get_latest_filings.

    Returns:
        Tagged dict with "status" key ("done" | "pending" | "failed") and
        state-specific fields. Raises FineventaError on auth/not-found/network
        errors.
    """
    async with _build_client() as client:
        return await client.get_enrichment(f"/v1/filings/{filing_id}/sentiment")


@mcp.tool()
async def get_filing_classify(filing_id: int) -> dict[str, object]:
    """Return the AI-generated category and importance classification for a filing.

    Queries /v1/filings/{filing_id}/classify. The FinEventa AI pipeline assigns
    each filing a category (e.g. "material_event", "financial_report") and an
    importance score (0.0 to 1.0).

    IMPORTANT: importance reflects workflow-triage priority -- how much this
    disclosure type typically warrants prompt human review -- not expected price
    impact. A high-importance macro_data filing does not imply a larger market
    move than a low-importance one.

    The tool returns a tagged dict whose "status" key tells you what to do next:

    - "done": enrichment is complete. "result" contains notification_id,
      category, importance (0.0-1.0), and processed_at.
    - "pending": enrichment is still running. Wait retry_after_seconds before
      calling again.
    - "failed": the AI pipeline failed for this filing. Do not retry.

    For the full taxonomy of categories and event subtypes, read the
    fineventa://sources resource.

    Args:
        filing_id: Internal integer ID of the filing (>= 1). Obtain from
            list_filings or get_latest_filings.

    Returns:
        Tagged dict with "status" key ("done" | "pending" | "failed") and
        state-specific fields. Raises FineventaError on auth/not-found/network
        errors.
    """
    async with _build_client() as client:
        return await client.get_enrichment(f"/v1/filings/{filing_id}/classify")


# ---------------------------------------------------------------------------
# Sources resource
# ---------------------------------------------------------------------------


@mcp.resource("fineventa://sources")
def sources_reference() -> str:
    """Reference: data sources and the filing taxonomy used by FinEventa."""
    # Source of truth is api/app/schemas/ai.py
    return """\
# FinEventa -- Data Sources and Taxonomy

## Sources

| Source | Description | Notes |
|---|---|---|
| kap | BIST corporate disclosures from kap.org.tr | Self-host only. Commercial redistribution may require MKK (Merkezi Kayit Kurulusu) licensing. Disabled by default; enable with KAP_SCRAPING_ENABLED=true. |
| sec_edgar | US public company 8-K filings from SEC EDGAR | Enable with SEC_EDGAR_ENABLED=true and SEC_USER_AGENT. |
| tcmb_evds | Turkish macro indicators from TCMB EVDS | CPI (TUFE), policy rate, USD/TRY exchange rate, FX reserves. Enable with TCMB_EVDS_ENABLED=true and TCMB_EVDS_API_KEY. |
| tuik | Turkish Statistical Institute data | Placeholder; adapter scaffolded but fetch_latest() returns empty. Planned for a future sprint. |

## Categories

These map to the `category` field on a filing and the `get_filing_classify` result.

| Category | Meaning |
|---|---|
| announcement | General corporate announcement |
| dividend | Dividend declaration or payment |
| corporate_action | Share split, capital change, or other structural corporate action |
| financial_report | Quarterly, annual, or interim financial report |
| material_event | Material event disclosure required by regulation |
| regulatory | Regulatory filing or compliance notice |
| merger_acquisition | Merger, acquisition, or consolidation disclosure |
| macro_data | Macro-economic indicator release (e.g. TCMB EVDS series) |
| other | Filings that do not fit the above categories |

## Event Subtypes

These refine the category and appear in the `event_subtype` field on a filing.

| Event Subtype | Description |
|---|---|
| agm_egm | Annual or extraordinary general meeting notice or outcome |
| share_buyback | Share repurchase programme announcement or update |
| capital_increase | Rights issue, bonus issue, or other capital increase |
| management_change | Board or executive management change disclosure |
| related_party_transaction | Transaction with a related party |
| executive_departure | CEO, CFO, or other senior executive departure |
| bankruptcy | Bankruptcy, insolvency, or restructuring filing |
| litigation | Material litigation or legal proceedings notice |
| regulation_fd | Fair disclosure filing (SEC Regulation FD) |
| spk_penalty | Penalty or sanction by the Turkish Capital Markets Board (SPK) |
| merger_announcement | Initial announcement of a merger or acquisition |
| tender_offer | Tender offer or take-over bid announcement |
| inflation_release | Consumer price index (CPI / TUFE) release |
| policy_rate_decision | Central bank policy rate decision |
| fx_reserves | Foreign exchange reserves data release |
| usd_try_rate | USD/TRY exchange rate data release |
| employment_report | Labour market and employment statistics release |
| production_index | Industrial production index release |
"""


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Entry point for the fineventa-mcp console script."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
