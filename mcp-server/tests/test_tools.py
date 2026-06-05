"""Unit tests for the MCP tool functions in fineventa_mcp.server.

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
from fineventa_mcp.server import (
    get_filing,
    get_filing_classify,
    get_filing_sentiment,
    get_filing_summary,
    get_latest_filings,
    list_filings,
    sources_reference,
)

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


def _json_response(
    payload: object,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    response_headers = {"content-type": "application/json"}
    if headers:
        response_headers.update(headers)
    return httpx.Response(
        status_code=status_code,
        content=json.dumps(payload).encode(),
        headers=response_headers,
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


# ---------------------------------------------------------------------------
# get_filing_summary tests
# ---------------------------------------------------------------------------

_SUMMARY_DONE_ENVELOPE = {
    "data": {
        "notification_id": 7,
        "summary_tr": "Sirket X materyal aciklama yapti.",
        "summary_en": "Company X made a material disclosure.",
        "processed_at": "2025-06-01T12:00:00Z",
    },
    "disclaimer": "Not investment advice.",
}

_PENDING_202_ENVELOPE = {
    "data": {
        "notification_id": 7,
        "status": "processing",
        "message": "Enrichment queued.",
        "retry_after_seconds": 30,
    }
}

_FAILED_502_ENVELOPE = {"error": {"code": "upstream_error", "message": "AI pipeline down."}}


async def test_get_filing_summary_done() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "/v1/filings/7/summary" in str(request.url)
        return _json_response(_SUMMARY_DONE_ENVELOPE)

    async with _patch_client(httpx.MockTransport(handler)):
        result = await get_filing_summary(filing_id=7)

    assert result["status"] == "done"
    data = result["result"]
    assert isinstance(data, dict)
    assert data["summary_en"] == "Company X made a material disclosure."
    assert data["summary_tr"] == "Sirket X materyal aciklama yapti."


async def test_get_filing_summary_pending() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response(_PENDING_202_ENVELOPE, status_code=202)

    async with _patch_client(httpx.MockTransport(handler)):
        result = await get_filing_summary(filing_id=7)

    assert result["status"] == "pending"
    assert result["retry_after_seconds"] == 30
    assert result["message"] == "Enrichment queued."


async def test_get_filing_summary_failed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response(_FAILED_502_ENVELOPE, status_code=502)

    async with _patch_client(httpx.MockTransport(handler)):
        result = await get_filing_summary(filing_id=7)

    assert result["status"] == "failed"
    assert "failed" in str(result["message"]).lower()


# ---------------------------------------------------------------------------
# get_filing_sentiment tests
# ---------------------------------------------------------------------------

_SENTIMENT_DONE_ENVELOPE = {
    "data": {
        "notification_id": 12,
        "sentiment_score": -0.42,
        "processed_at": "2025-06-01T13:00:00Z",
    },
    "disclaimer": "Not investment advice.",
}


async def test_get_filing_sentiment_done() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "/v1/filings/12/sentiment" in str(request.url)
        return _json_response(_SENTIMENT_DONE_ENVELOPE)

    async with _patch_client(httpx.MockTransport(handler)):
        result = await get_filing_sentiment(filing_id=12)

    assert result["status"] == "done"
    data = result["result"]
    assert isinstance(data, dict)
    assert data["sentiment_score"] == -0.42


# ---------------------------------------------------------------------------
# get_filing_classify tests
# ---------------------------------------------------------------------------

_CLASSIFY_DONE_ENVELOPE = {
    "data": {
        "notification_id": 33,
        "category": "material_event",
        "importance": 0.85,
        "processed_at": "2025-06-01T14:00:00Z",
    },
    "disclaimer": "Not investment advice.",
}


async def test_get_filing_classify_done() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "/v1/filings/33/classify" in str(request.url)
        return _json_response(_CLASSIFY_DONE_ENVELOPE)

    async with _patch_client(httpx.MockTransport(handler)):
        result = await get_filing_classify(filing_id=33)

    assert result["status"] == "done"
    data = result["result"]
    assert isinstance(data, dict)
    assert data["category"] == "material_event"
    assert data["importance"] == 0.85


# ---------------------------------------------------------------------------
# sources_reference resource tests
# ---------------------------------------------------------------------------

_EXPECTED_SOURCES = ["kap", "sec_edgar", "tcmb_evds", "tuik"]
_EXPECTED_CATEGORIES = [
    "announcement",
    "dividend",
    "corporate_action",
    "financial_report",
    "material_event",
    "regulatory",
    "merger_acquisition",
    "macro_data",
    "other",
]
_EXPECTED_EVENT_SUBTYPES = [
    "agm_egm",
    "share_buyback",
    "capital_increase",
    "management_change",
    "related_party_transaction",
    "executive_departure",
    "bankruptcy",
    "litigation",
    "regulation_fd",
    "spk_penalty",
    "merger_announcement",
    "tender_offer",
    "inflation_release",
    "policy_rate_decision",
    "fx_reserves",
    "usd_try_rate",
    "employment_report",
    "production_index",
]


def test_sources_reference_lists_all_taxonomy() -> None:
    """Resource content must document all 4 sources, 9 categories, 18 event_subtypes."""
    content = sources_reference()

    for source in _EXPECTED_SOURCES:
        assert source in content, f"Missing source in fineventa://sources: {source}"

    for category in _EXPECTED_CATEGORIES:
        assert category in content, f"Missing category in fineventa://sources: {category}"

    for subtype in _EXPECTED_EVENT_SUBTYPES:
        assert subtype in content, f"Missing event_subtype in fineventa://sources: {subtype}"
