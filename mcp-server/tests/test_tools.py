"""Unit tests for the 3 MCP tool functions in fineventa_mcp.server.

Tools are tested by injecting a FineventaClient backed by httpx.MockTransport,
then monkeypatching server._build_client to return the fake client. This
exercises the real tool logic (param mapping, envelope unwrapping) without any
real network calls.
"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import patch

import httpx
import pytest

from fineventa_mcp.client import FineventaClient, FineventaError
from fineventa_mcp.server import get_filing, get_latest_filings, list_filings

_FAKE_KEY = "bdt_test_tool_key"
_BASE_URL = "http://localhost:8000"

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def set_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure FINEVENTA_API_KEY is always set so load_config() does not raise."""
    monkeypatch.setenv("FINEVENTA_API_KEY", _FAKE_KEY)
    monkeypatch.setenv("FINEVENTA_API_URL", _BASE_URL)


def _json_response(payload: object, status_code: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        content=json.dumps(payload).encode(),
        headers={"content-type": "application/json"},
    )


def _make_client(handler: httpx.MockTransport) -> FineventaClient:
    http = httpx.AsyncClient(transport=handler, base_url=_BASE_URL)
    return FineventaClient(base_url=_BASE_URL, api_key=_FAKE_KEY, http_client=http)


@asynccontextmanager
async def _patch_client(handler: httpx.MockTransport) -> AsyncIterator[None]:
    """Context manager: replace _build_client in server with a fake-transport client."""
    client = _make_client(handler)

    def fake_build() -> FineventaClient:
        return client

    with patch("fineventa_mcp.server._build_client", side_effect=fake_build):
        yield


# ---------------------------------------------------------------------------
# list_filings tests
# ---------------------------------------------------------------------------

_FILINGS_ENVELOPE = {
    "data": [{"id": 1, "ticker": "AKBNK", "subject": "Q1 results"}],
    "pagination": {"total": 1, "limit": 50, "offset": 0, "next": None},
    "disclaimer": "Not investment advice.",
}


async def test_list_filings_unwraps_envelope_and_passes_filters() -> None:
    """Verify ticker is uppercased and from_date/to_date map to wire names from/to."""
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        # Capture the raw query string for assertion
        for key, value in request.url.params.items():
            captured[key] = value
        return _json_response(_FILINGS_ENVELOPE)

    async with _patch_client(httpx.MockTransport(handler)):
        result = await list_filings(
            ticker="akbnk",
            from_date="2025-01-01T00:00:00Z",
            to_date="2025-12-31T23:59:59Z",
            category="financial_report",
            limit=10,
            offset=5,
        )

    assert result["filings"] == _FILINGS_ENVELOPE["data"]
    assert result["pagination"] == _FILINGS_ENVELOPE["pagination"]
    # Ticker must be uppercased on the wire
    assert captured["ticker"] == "AKBNK"
    # Python reserved word "from" must map to "from" on the wire
    assert captured["from"] == "2025-01-01T00:00:00Z"
    assert captured["to"] == "2025-12-31T23:59:59Z"
    assert captured["category"] == "financial_report"
    assert captured["limit"] == "10"
    assert captured["offset"] == "5"


async def test_list_filings_omits_none_params() -> None:
    """Params left as None should not appear in the HTTP request."""
    captured_keys: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_keys.extend(request.url.params.keys())
        return _json_response(_FILINGS_ENVELOPE)

    async with _patch_client(httpx.MockTransport(handler)):
        await list_filings()  # all optional params default to None

    # Only limit and offset (the non-None defaults) should be sent
    assert "source" not in captured_keys
    assert "ticker" not in captured_keys
    assert "category" not in captured_keys
    assert "from" not in captured_keys
    assert "to" not in captured_keys
    assert "enrichment_status" not in captured_keys
    assert "limit" in captured_keys
    assert "offset" in captured_keys


# ---------------------------------------------------------------------------
# get_latest_filings tests
# ---------------------------------------------------------------------------

_LATEST_ENVELOPE = {
    "data": [{"id": 5, "ticker": "THYAO", "subject": "Traffic data"}],
    "pagination": None,
    "disclaimer": "Not investment advice.",
}


async def test_get_latest_filings_returns_data_list() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "/v1/filings/latest" in str(request.url)
        return _json_response(_LATEST_ENVELOPE)

    async with _patch_client(httpx.MockTransport(handler)):
        result = await get_latest_filings(limit=5, ticker="THYAO")

    assert result == _LATEST_ENVELOPE["data"]
    assert isinstance(result, list)


# ---------------------------------------------------------------------------
# get_filing tests
# ---------------------------------------------------------------------------

_DETAIL_ENVELOPE = {
    "data": {
        "id": 42,
        "ticker": "SISE",
        "subject": "Material disclosure",
        "enrichment": {
            "summary_tr": "Cam sektoru aciklamasi",
            "summary_en": "Glass sector disclosure",
            "sentiment_score": 0.35,
            "category": "material_event",
            "event_subtype": "press_release",
            "importance": 0.72,
        },
    },
    "pagination": None,
    "disclaimer": "Not investment advice.",
}


async def test_get_filing_returns_detail_with_enrichment() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "/v1/filings/42" in str(request.url)
        return _json_response(_DETAIL_ENVELOPE)

    async with _patch_client(httpx.MockTransport(handler)):
        result = await get_filing(filing_id=42)

    assert result["id"] == 42
    enrichment = result.get("enrichment")
    assert isinstance(enrichment, dict)
    assert enrichment["sentiment_score"] == 0.35
    assert enrichment["summary_en"] == "Glass sector disclosure"


async def test_get_filing_raises_friendly_when_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"error": "not found"}, status_code=404)

    async with _patch_client(httpx.MockTransport(handler)):
        with pytest.raises(FineventaError) as exc_info:
            await get_filing(filing_id=9999)

    assert "Not found" in exc_info.value.message
