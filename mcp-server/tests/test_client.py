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


def _json_response(payload: object, status_code: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        content=json.dumps(payload).encode(),
        headers={"content-type": "application/json"},
    )


# ---------------------------------------------------------------------------
# Tests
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
