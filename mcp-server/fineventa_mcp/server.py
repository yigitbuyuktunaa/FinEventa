"""FinEventa MCP server -- 3 core read tools for AI clients (Claude Desktop, Cursor, etc.).

Each tool calls the user's running FinEventa REST API over HTTP with a Bearer
API key. No database logic lives here. The server speaks stdio transport (MCP
default for local AI clients).

Run: fineventa-mcp  (entry-point defined in pyproject.toml)
Env: FINEVENTA_API_KEY (required), FINEVENTA_API_URL (optional, default http://localhost:8000)
"""

from mcp.server.fastmcp import FastMCP

from fineventa_mcp.client import FineventaClient
from fineventa_mcp.config import load_config

mcp: FastMCP = FastMCP("FinEventa")


def _build_client() -> FineventaClient:
    """Build a fresh FineventaClient from environment config.

    Per-call construction is intentional: stdio transport is single-user and
    short-lived, so connection reuse is not worth the complexity of a shared
    module-level client with lifecycle management.
    """
    return FineventaClient(config=load_config())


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
    assert isinstance(data, list)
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
    assert isinstance(data, dict)
    return data


def main() -> None:
    """Entry point for the fineventa-mcp console script."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
