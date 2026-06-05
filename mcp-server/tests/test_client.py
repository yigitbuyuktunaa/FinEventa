"""Unit tests for FineventaClient.

All tests use httpx.MockTransport -- no real network calls, no new dependencies.
"""

import json

import httpx
import pytest

from fineventa_mcp.client import FineventaClient, FineventaError

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_FAKE_KEY = "bdt_test_key_abc123"
_BASE_URL = "http://localhost:8000"


def _make_client(handler: httpx.MockTransport) -> FineventaClient:
    """Build a FineventaClient backed by a MockTransport (no real HTTP)."""
    http = httpx.AsyncClient(transport=handler, base_url=_BASE_URL)
    return FineventaClient(base_url=_BASE_URL, api_key=_FAKE_KEY, http_client=http)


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


# ---------------------------------------------------------------------------
# get() tests
# ---------------------------------------------------------------------------


async def test_get_returns_envelope_on_200() -> None:
    envelope = {"data": [{"id": 1}], "pagination": {"total": 1}, "disclaimer": "..."}

    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response(envelope)

    async with _make_client(httpx.MockTransport(handler)) as client:
        result = await client.get("/v1/filings")

    assert result == envelope


async def test_get_raises_friendly_on_401() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"error": "unauthorized"}, status_code=401)

    async with _make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(FineventaError) as exc_info:
            await client.get("/v1/filings")

    assert "Authentication failed" in exc_info.value.message
    assert "FINEVENTA_API_KEY" in exc_info.value.message


async def test_get_raises_friendly_on_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"error": "not found"}, status_code=404)

    async with _make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(FineventaError) as exc_info:
            await client.get("/v1/filings/9999")

    assert "Not found" in exc_info.value.message
    assert "/v1/filings/9999" in exc_info.value.message


async def test_get_raises_friendly_on_429() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"error": "rate limit"}, status_code=429)

    async with _make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(FineventaError) as exc_info:
            await client.get("/v1/filings")

    assert "Rate limit" in exc_info.value.message


async def test_get_raises_friendly_on_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timed out")

    async with _make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(FineventaError) as exc_info:
            await client.get("/v1/filings")

    assert "Could not reach" in exc_info.value.message
    assert _BASE_URL in exc_info.value.message


async def test_api_key_never_in_error_message() -> None:
    """Trigger every error path and confirm the raw API key never leaks."""
    error_paths = [
        (401, {}),
        (404, {}),
        (429, {}),
        (500, {}),
    ]

    for status_code, _ in error_paths:

        def make_handler(sc: int) -> httpx.MockTransport:
            def handler(request: httpx.Request) -> httpx.Response:
                return _json_response({"error": "err"}, status_code=sc)

            return httpx.MockTransport(handler)

        http = httpx.AsyncClient(transport=make_handler(status_code), base_url=_BASE_URL)
        client = FineventaClient(base_url=_BASE_URL, api_key=_FAKE_KEY, http_client=http)
        async with client:
            with pytest.raises(FineventaError) as exc_info:
                await client.get("/v1/filings")
        assert _FAKE_KEY not in str(exc_info.value), (
            f"API key leaked in error message for status {status_code}: {exc_info.value}"
        )

    # Also check timeout path
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timed out")

    http = httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler), base_url=_BASE_URL)
    client = FineventaClient(base_url=_BASE_URL, api_key=_FAKE_KEY, http_client=http)
    async with client:
        with pytest.raises(FineventaError) as exc_info:
            await client.get("/v1/filings")
    assert _FAKE_KEY not in str(exc_info.value), (
        f"API key leaked in timeout error message: {exc_info.value}"
    )


# ---------------------------------------------------------------------------
# get_enrichment() tests
# ---------------------------------------------------------------------------

_SUMMARY_200 = {
    "data": {
        "notification_id": 42,
        "summary_tr": "Ozet TR",
        "summary_en": "Summary EN",
        "processed_at": "2025-06-01T10:00:00Z",
    },
    "disclaimer": "Not investment advice.",
}

_PENDING_202_BODY = {
    "data": {
        "notification_id": 42,
        "status": "processing",
        "message": "Enrichment is being processed.",
        "retry_after_seconds": 45,
    }
}

_PENDING_202_NO_BODY_RETRY = {
    "data": {
        "notification_id": 42,
        "status": "pending",
        "message": "Queued.",
    }
}


async def test_get_enrichment_returns_done_on_200() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "/v1/filings/42/summary" in str(request.url)
        return _json_response(_SUMMARY_200)

    async with _make_client(httpx.MockTransport(handler)) as client:
        result = await client.get_enrichment("/v1/filings/42/summary")

    assert result["status"] == "done"
    result_data = result["result"]
    assert isinstance(result_data, dict)
    assert result_data["summary_en"] == "Summary EN"
    assert result_data["notification_id"] == 42


async def test_get_enrichment_returns_pending_with_retry_from_body() -> None:
    """202 response: retry_after_seconds read from the body data field."""

    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response(_PENDING_202_BODY, status_code=202)

    async with _make_client(httpx.MockTransport(handler)) as client:
        result = await client.get_enrichment("/v1/filings/42/summary")

    assert result["status"] == "pending"
    assert result["retry_after_seconds"] == 45
    assert result["message"] == "Enrichment is being processed."


async def test_get_enrichment_returns_pending_with_retry_from_header() -> None:
    """202 response without body retry_after_seconds falls back to Retry-After header."""

    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response(
            _PENDING_202_NO_BODY_RETRY,
            status_code=202,
            headers={"Retry-After": "60"},
        )

    async with _make_client(httpx.MockTransport(handler)) as client:
        result = await client.get_enrichment("/v1/filings/42/summary")

    assert result["status"] == "pending"
    assert result["retry_after_seconds"] == 60
    assert result["message"] == "Queued."


async def test_get_enrichment_returns_failed_on_502() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"error": {"code": "upstream_error"}}, status_code=502)

    async with _make_client(httpx.MockTransport(handler)) as client:
        result = await client.get_enrichment("/v1/filings/42/summary")

    assert result["status"] == "failed"
    assert "failed" in str(result["message"]).lower()


async def test_get_enrichment_raises_on_401() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"error": "unauthorized"}, status_code=401)

    async with _make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(FineventaError) as exc_info:
            await client.get_enrichment("/v1/filings/42/summary")

    assert "Authentication failed" in exc_info.value.message
    assert _FAKE_KEY not in exc_info.value.message


async def test_get_enrichment_raises_on_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response({"error": "not found"}, status_code=404)

    async with _make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(FineventaError) as exc_info:
            await client.get_enrichment("/v1/filings/99/summary")

    assert "Filing not found" in exc_info.value.message


async def test_get_enrichment_api_key_never_in_error_message() -> None:
    """Confirm the API key does not leak through any get_enrichment error path."""
    error_statuses = [401, 404, 429, 503]

    for status_code in error_statuses:

        def make_handler(sc: int) -> httpx.MockTransport:
            def handler(request: httpx.Request) -> httpx.Response:
                return _json_response({"error": "err"}, status_code=sc)

            return httpx.MockTransport(handler)

        http = httpx.AsyncClient(transport=make_handler(status_code), base_url=_BASE_URL)
        client = FineventaClient(base_url=_BASE_URL, api_key=_FAKE_KEY, http_client=http)
        async with client:
            with pytest.raises(FineventaError) as exc_info:
                await client.get_enrichment("/v1/filings/1/summary")
        assert _FAKE_KEY not in str(exc_info.value), (
            f"API key leaked in get_enrichment error for status {status_code}: {exc_info.value}"
        )

    # The timeout path uses the same error template; confirm it also stays clean.
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timed out")

    http = httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler), base_url=_BASE_URL)
    client = FineventaClient(base_url=_BASE_URL, api_key=_FAKE_KEY, http_client=http)
    async with client:
        with pytest.raises(FineventaError) as exc_info:
            await client.get_enrichment("/v1/filings/1/summary")
    assert _FAKE_KEY not in str(exc_info.value)


async def test_get_raises_friendly_on_malformed_json() -> None:
    """A 200 with a non-JSON body raises a clean FineventaError, not a JSONDecodeError."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code=200,
            content=b"not json at all",
            headers={"content-type": "application/json"},
        )

    async with _make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(FineventaError) as exc_info:
            await client.get("/v1/filings")

    assert "malformed JSON" in exc_info.value.message
    assert "/v1/filings" in exc_info.value.message


async def test_get_raises_friendly_on_non_object_json() -> None:
    """A 200 whose top-level JSON is not an object raises a clean FineventaError."""

    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response([1, 2, 3])

    async with _make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(FineventaError) as exc_info:
            await client.get("/v1/filings")

    assert "Unexpected response shape" in exc_info.value.message
