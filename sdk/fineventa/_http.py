"""Shared HTTP utilities used by both sync and async clients.

Extracted here so FineventaClient and AsyncFineventaClient share
exactly one copy of param-building, envelope parsing, and error mapping.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import httpx

from fineventa.exceptions import FineventaError

if TYPE_CHECKING:
    from fineventa.models import Filing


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


def _parse_stream_message(raw: str) -> Filing | None:
    """Parse one WebSocket text frame from the streaming endpoint.

    Returns a Filing when the frame type is "filing".
    Returns None for "connected" and "heartbeat" frames (no-op, continue looping).
    Raises FineventaError for unknown types or malformed frames.

    The runtime import of Filing is deferred inside the function body to avoid
    a module-level circular import. models -> nothing; _http -> exceptions only.
    The TYPE_CHECKING import at the top satisfies ruff's static name analysis.
    """
    # Runtime import: models does not import _http, so no circular dependency.
    from fineventa.models import Filing as _Filing

    try:
        msg: object = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise FineventaError("Malformed JSON frame from streaming endpoint.") from exc

    if not isinstance(msg, dict):
        raise FineventaError("Unexpected frame shape: top-level value is not an object.")

    frame_type = msg.get("type")
    if frame_type in ("connected", "heartbeat"):
        return None
    if frame_type == "filing":
        data = msg.get("data")
        if not isinstance(data, dict):
            raise FineventaError("Malformed 'filing' frame: 'data' is not an object.")
        return _Filing.model_validate(data)

    raise FineventaError(f"Unknown stream frame type: {frame_type!r}.")


def to_ws_url(api_url: str, path: str, params: dict[str, str]) -> str:
    """Build a WebSocket URL from an HTTP api_url, path, and query params.

    Converts leading http:// to ws:// and https:// to wss://.
    The path is joined directly (api_url must already have trailing slash stripped).
    """
    if api_url.startswith("https://"):
        ws_base = "wss://" + api_url[len("https://") :]
    elif api_url.startswith("http://"):
        ws_base = "ws://" + api_url[len("http://") :]
    else:
        ws_base = api_url

    url = ws_base + path
    if params:
        url = url + "?" + urlencode(params)
    return url
