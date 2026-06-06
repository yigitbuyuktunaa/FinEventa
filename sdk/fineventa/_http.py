"""Shared HTTP utilities used by both sync and async clients.

Extracted here so FineventaClient and AsyncFineventaClient share
exactly one copy of param-building, envelope parsing, and error mapping.
"""

from __future__ import annotations

from datetime import datetime

import httpx

from fineventa.exceptions import FineventaError


def to_iso(value: str | datetime) -> str:
    """Convert a datetime or an already-formatted string to ISO 8601."""
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def build_filings_list_params(
    *,
    source: str | None,
    ticker: str | None,
    filing_type: str | None,
    category: str | None,
    enrichment_status: str | None,
    from_: str | datetime | None,
    to: str | datetime | None,
    limit: int,
    offset: int,
) -> dict[str, str | int | bool]:
    """Build the query-param dict for GET /v1/filings."""
    params: dict[str, str | int | bool] = {"limit": limit, "offset": offset}

    if source is not None:
        params["source"] = source
    if ticker is not None:
        params["ticker"] = ticker.upper()
    if filing_type is not None:
        params["filing_type"] = filing_type
    if category is not None:
        params["category"] = category
    if enrichment_status is not None:
        params["enrichment_status"] = enrichment_status
    if from_ is not None:
        params["from"] = to_iso(from_)
    if to is not None:
        params["to"] = to_iso(to)

    return params


def build_filings_latest_params(
    *,
    limit: int,
    source: str | None,
    ticker: str | None,
    category: str | None,
    include_pending: bool,
) -> dict[str, str | int | bool]:
    """Build the query-param dict for GET /v1/filings/latest."""
    params: dict[str, str | int | bool] = {
        "limit": limit,
        "include_pending": include_pending,
    }

    if source is not None:
        params["source"] = source
    if ticker is not None:
        params["ticker"] = ticker.upper()
    if category is not None:
        params["category"] = category

    return params


def parse_envelope(response: httpx.Response, path: str) -> dict[str, object]:
    """Parse a 2xx response body as a JSON envelope dict."""
    try:
        payload: object = response.json()
    except (ValueError, httpx.DecodingError) as exc:
        raise FineventaError(f"FinEventa API returned malformed JSON for {path}.") from exc

    if not isinstance(payload, dict):
        raise FineventaError(f"Unexpected response shape from FinEventa API: {path}.")

    return payload


def transport_error_to_fineventa(api_url: str) -> FineventaError:
    """Wrap a transport-level failure in a FineventaError without leaking credentials."""
    return FineventaError(f"Could not reach FinEventa API at {api_url}. Is it running?")
