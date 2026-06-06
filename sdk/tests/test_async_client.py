"""Unit tests for AsyncFineventaClient.

All tests use httpx.MockTransport -- no real network calls, no new dependencies.
pytest-asyncio asyncio_mode="auto" (set in pyproject.toml) handles the event loop.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from fineventa.async_client import AsyncFineventaClient
from fineventa.exceptions import (
    AuthError,
    FineventaError,
    NotFoundError,
    RateLimitError,
    ServerError,
    ValidationError,
)
from fineventa.models import FilingDetail, FilingsPage, Health

# ---------------------------------------------------------------------------
# Shared test fixtures
# ---------------------------------------------------------------------------

_FAKE_KEY = "bdt_test_key_abc123"
_BASE_URL = "http://localhost:8000"


def _make_client(transport: httpx.MockTransport) -> AsyncFineventaClient:
    """Build an AsyncFineventaClient backed by a MockTransport (no real HTTP)."""
    http = httpx.AsyncClient(transport=transport, base_url=_BASE_URL)
    return AsyncFineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY, http_client=http)


def _json_response(
    payload: object,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    merged = {"content-type": "application/json"}
    if headers:
        merged.update(headers)
    return httpx.Response(
        status_code=status_code,
        content=json.dumps(payload).encode(),
        headers=merged,
    )


def _noop_handler(_request: httpx.Request) -> httpx.Response:
    """Handler that returns an empty 200 -- used when the response is irrelevant."""
    return _json_response({})


# ---------------------------------------------------------------------------
# Shared envelope fixtures (mirrors test_client.py)
# ---------------------------------------------------------------------------

_FILING = {
    "id": 10,
    "kap_id": None,
    "ticker": "GARAN",
    "subject": "Temettue",
    "published_at": "2025-06-01T09:00:00Z",
    "enrichment_status": "done",
    "source": "kap",
    "filing_type": "bildirim",
    "external_id": "ext-10",
    "source_url": "https://kap.org.tr/tr/bildirim/10",
}

_PAGINATION = {"total": 1, "limit": 50, "offset": 0, "next": None}

_FILING_DETAIL = {
    **_FILING,
    "content": "Full content.",
    "pdf_urls": ["https://kap.org.tr/tr/pdf/10.pdf"],
    "fetched_at": "2025-06-01T09:05:00Z",
    "enrichment": {
        "notification_id": 10,
        "summary_tr": "Ozet",
        "summary_en": "Summary",
        "sentiment_score": 0.6,
        "category": "dividend",
        "event_subtype": None,
        "importance": "medium",
    },
}

_LIST_ENVELOPE = {
    "data": [_FILING],
    "pagination": _PAGINATION,
    "disclaimer": "Not investment advice.",
}

_DETAIL_ENVELOPE = {
    "data": _FILING_DETAIL,
    "disclaimer": "Not investment advice.",
}

_HEALTH_ENVELOPE = {"status": "ok", "checks": {"db": "ok"}}

_LATEST_ENVELOPE = {
    "data": [_FILING_DETAIL],
    "pagination": None,
    "disclaimer": "Not investment advice.",
}


# ---------------------------------------------------------------------------
# filings.list() -- happy path
# ---------------------------------------------------------------------------


async def test_async_filings_list_returns_filings_page() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return _json_response(_LIST_ENVELOPE)

    async with _make_client(httpx.MockTransport(handler)) as client:
        page = await client.filings.list()

    assert isinstance(page, FilingsPage)
    assert len(page.items) == 1
    assert page.items[0].id == 10
    assert page.pagination.total == 1


async def test_async_filings_list_ticker_uppercased() -> None:
    captured_params: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.update(dict(request.url.params))
        return _json_response(_LIST_ENVELOPE)

    async with _make_client(httpx.MockTransport(handler)) as client:
        await client.filings.list(ticker="garan")

    assert captured_params["ticker"] == "GARAN"


async def test_async_filings_list_none_params_omitted() -> None:
    captured_params: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.update(dict(request.url.params))
        return _json_response(_LIST_ENVELOPE)

    async with _make_client(httpx.MockTransport(handler)) as client:
        await client.filings.list(source=None, ticker=None, limit=20, offset=5)

    assert "source" not in captured_params
    assert "ticker" not in captured_params
    assert captured_params["limit"] == "20"
    assert captured_params["offset"] == "5"


async def test_async_filings_list_from_to_sent_correctly() -> None:
    captured_params: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.update(dict(request.url.params))
        return _json_response(_LIST_ENVELOPE)

    from_dt = datetime(2025, 1, 1, tzinfo=UTC)
    to_str = "2025-12-31T23:59:59+00:00"

    async with _make_client(httpx.MockTransport(handler)) as client:
        await client.filings.list(from_=from_dt, to=to_str)

    assert "from" in captured_params
    assert "to" in captured_params
    assert "2025-01-01" in captured_params["from"]
    assert captured_params["to"] == to_str


async def test_async_filings_list_bearer_header_sent() -> None:
    captured_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_auth.append(request.headers.get("authorization", ""))
        return _json_response(_LIST_ENVELOPE)

    async with _make_client(httpx.MockTransport(handler)) as client:
        await client.filings.list()

    assert captured_auth[0] == f"Bearer {_FAKE_KEY}"


# ---------------------------------------------------------------------------
# filings.latest() -- happy path
# ---------------------------------------------------------------------------


async def test_async_filings_latest_returns_filing_detail_list() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return _json_response(_LATEST_ENVELOPE)

    async with _make_client(httpx.MockTransport(handler)) as client:
        results = await client.filings.latest()

    assert isinstance(results, list)
    assert len(results) == 1
    detail = results[0]
    assert isinstance(detail, FilingDetail)
    assert detail.enrichment is not None
    assert detail.enrichment.summary_en == "Summary"


async def test_async_filings_latest_ticker_uppercased() -> None:
    captured_params: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.update(dict(request.url.params))
        return _json_response(_LATEST_ENVELOPE)

    async with _make_client(httpx.MockTransport(handler)) as client:
        await client.filings.latest(ticker="garan")

    assert captured_params["ticker"] == "GARAN"


# ---------------------------------------------------------------------------
# filings.get() -- happy path and 404
# ---------------------------------------------------------------------------


async def test_async_filings_get_returns_filing_detail() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "/v1/filings/10" in str(request.url)
        return _json_response(_DETAIL_ENVELOPE)

    async with _make_client(httpx.MockTransport(handler)) as client:
        detail = await client.filings.get(10)

    assert isinstance(detail, FilingDetail)
    assert detail.id == 10
    assert detail.enrichment is not None
    assert detail.enrichment.sentiment_score == pytest.approx(0.6)


async def test_async_filings_get_404_raises_not_found_error() -> None:
    error_envelope = {
        "error": {"code": "not_found", "message": "Filing not found.", "details": None}
    }

    def handler(_request: httpx.Request) -> httpx.Response:
        return _json_response(error_envelope, status_code=404)

    with pytest.raises(NotFoundError) as exc_info:
        async with _make_client(httpx.MockTransport(handler)) as client:
            await client.filings.get(9999)

    assert exc_info.value.status_code == 404
    assert "Filing not found" in exc_info.value.message


# ---------------------------------------------------------------------------
# health()
# ---------------------------------------------------------------------------


async def test_async_health_returns_health_model() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return _json_response(_HEALTH_ENVELOPE)

    async with _make_client(httpx.MockTransport(handler)) as client:
        result = await client.health()

    assert isinstance(result, Health)
    assert result.status == "ok"


# ---------------------------------------------------------------------------
# Error mapping
# ---------------------------------------------------------------------------


async def test_async_401_raises_auth_error() -> None:
    error_envelope = {"error": {"code": "invalid_api_key", "message": "Invalid API key."}}

    def handler(_request: httpx.Request) -> httpx.Response:
        return _json_response(error_envelope, status_code=401)

    with pytest.raises(AuthError) as exc_info:
        async with _make_client(httpx.MockTransport(handler)) as client:
            await client.filings.list()

    assert exc_info.value.status_code == 401
    assert exc_info.value.code == "invalid_api_key"
    assert "Invalid API key" in exc_info.value.message


async def test_async_429_raises_rate_limit_error() -> None:
    error_envelope = {"error": {"code": "rate_limit_exceeded", "message": "Too many requests."}}

    def handler(_request: httpx.Request) -> httpx.Response:
        return _json_response(error_envelope, status_code=429)

    with pytest.raises(RateLimitError) as exc_info:
        async with _make_client(httpx.MockTransport(handler)) as client:
            await client.filings.list()

    assert exc_info.value.status_code == 429


async def test_async_400_raises_validation_error() -> None:
    error_envelope = {"error": {"code": "invalid_request", "message": "Bad ticker format."}}

    def handler(_request: httpx.Request) -> httpx.Response:
        return _json_response(error_envelope, status_code=400)

    with pytest.raises(ValidationError) as exc_info:
        async with _make_client(httpx.MockTransport(handler)) as client:
            await client.filings.list(ticker="!!")

    assert exc_info.value.status_code == 400
    assert "Bad ticker format" in exc_info.value.message


async def test_async_503_raises_server_error() -> None:
    error_envelope = {"error": {"code": "service_unavailable", "message": "Service down."}}

    def handler(_request: httpx.Request) -> httpx.Response:
        return _json_response(error_envelope, status_code=503)

    with pytest.raises(ServerError) as exc_info:
        async with _make_client(httpx.MockTransport(handler)) as client:
            await client.filings.list()

    assert exc_info.value.status_code == 503


async def test_async_error_message_pulled_from_envelope() -> None:
    """Error messages from the API error envelope are surfaced to the caller."""
    envelope = {"error": {"code": "not_found", "message": "Filing 999 does not exist."}}

    def handler(_request: httpx.Request) -> httpx.Response:
        return _json_response(envelope, status_code=404)

    with pytest.raises(NotFoundError) as exc_info:
        async with _make_client(httpx.MockTransport(handler)) as client:
            await client.filings.get(999)

    assert "Filing 999 does not exist" in exc_info.value.message


# ---------------------------------------------------------------------------
# api_key never leaked
# ---------------------------------------------------------------------------


async def test_async_api_key_never_in_error_messages() -> None:
    """The raw api_key must not appear in any exception message across all error paths."""
    error_statuses = [400, 401, 404, 429, 500, 503]

    for status_code in error_statuses:

        def make_transport(sc: int) -> httpx.MockTransport:
            def handler(_request: httpx.Request) -> httpx.Response:
                return _json_response(
                    {"error": {"code": "err", "message": f"Error {sc}."}}, status_code=sc
                )

            return httpx.MockTransport(handler)

        http = httpx.AsyncClient(transport=make_transport(status_code), base_url=_BASE_URL)
        client = AsyncFineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY, http_client=http)
        with pytest.raises(FineventaError) as exc_info:
            async with client:
                await client.filings.list()

        assert _FAKE_KEY not in str(exc_info.value), (
            f"API key leaked in exception for status {status_code}: {exc_info.value}"
        )

    # Also assert the key is not in __repr__
    http = httpx.AsyncClient(transport=httpx.MockTransport(_noop_handler), base_url=_BASE_URL)
    client = AsyncFineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY, http_client=http)
    assert _FAKE_KEY not in repr(client)
    await client.aclose()


async def test_async_api_key_not_in_repr() -> None:
    """AsyncFineventaClient.__repr__ must not expose the raw api_key."""
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(_noop_handler),
        base_url=_BASE_URL,
    )
    client = AsyncFineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY, http_client=http)
    assert _FAKE_KEY not in repr(client)
    assert "***" in repr(client)
    await client.aclose()


# ---------------------------------------------------------------------------
# Transport failure
# ---------------------------------------------------------------------------


async def test_async_transport_error_raises_fineventa_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.TransportError("connection refused")

    with pytest.raises(FineventaError) as exc_info:
        async with _make_client(httpx.MockTransport(handler)) as client:
            await client.health()

    assert "Could not reach" in exc_info.value.message
    assert _FAKE_KEY not in exc_info.value.message


async def test_async_timeout_raises_fineventa_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timeout")

    with pytest.raises(FineventaError) as exc_info:
        async with _make_client(httpx.MockTransport(handler)) as client:
            await client.health()

    assert "Could not reach" in exc_info.value.message


# ---------------------------------------------------------------------------
# Context manager and lifecycle
# ---------------------------------------------------------------------------


async def test_async_context_manager_closes_owned_client() -> None:
    """Using AsyncFineventaClient as an async context manager closes the internal AsyncClient."""
    client = AsyncFineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY)
    async with client:
        pass
    # After exiting the context manager the owned async client should be closed.
    assert client._http.is_closed


async def test_async_injected_client_not_closed_on_exit() -> None:
    """When http_client is injected, we do NOT close it on aclose."""
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(_noop_handler),
        base_url=_BASE_URL,
    )
    client = AsyncFineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY, http_client=http)
    async with client:
        pass
    # External client must still be open.
    assert not http.is_closed
    await http.aclose()


# ---------------------------------------------------------------------------
# No api_key: no auth header sent
# ---------------------------------------------------------------------------


async def test_async_no_api_key_no_auth_header_sent() -> None:
    captured_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.update(dict(request.headers))
        return _json_response(_HEALTH_ENVELOPE)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url=_BASE_URL)
    client = AsyncFineventaClient(api_url=_BASE_URL, api_key=None, http_client=http)
    async with client:
        await client.health()

    assert "authorization" not in captured_headers


async def test_async_malformed_json_on_2xx_raises_fineventa_error() -> None:
    """A 200 with a non-JSON body raises FineventaError, not a raw JSONDecodeError."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code=200,
            content=b"not json at all",
            headers={"content-type": "application/json"},
        )

    async with _make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(FineventaError) as exc_info:
            await client.filings.list()

    assert "malformed JSON" in exc_info.value.message
