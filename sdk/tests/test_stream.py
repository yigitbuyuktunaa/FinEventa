"""Unit tests for stream functionality.

Covers:
- to_ws_url: URL scheme conversion and query param encoding.
- _parse_stream_message: frame parsing (filing, connected, heartbeat, unknown, malformed).
- FilingsAPI.stream (sync): connect loop via mocked websockets.sync.client.connect.
- AsyncFilingsAPI.stream (async): connect loop via mocked websockets.connect.

No real network connections are made.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from websockets.exceptions import ConnectionClosed
from websockets.frames import Close, CloseCode

from fineventa._http import _parse_stream_message, to_ws_url
from fineventa.async_client import AsyncFineventaClient
from fineventa.client import FineventaClient
from fineventa.exceptions import AuthError, FineventaError
from fineventa.models import Filing

# ---------------------------------------------------------------------------
# Shared test data
# ---------------------------------------------------------------------------

_FAKE_KEY = "bdt_test_stream_key"
_BASE_URL = "http://localhost:8000"
_BASE_URL_TLS = "https://api.fineventa.io"

_FILING_DICT: dict[str, Any] = {
    "id": 42,
    "kap_id": "kap-42",
    "ticker": "AKBNK",
    "subject": "Temettue bildirimi",
    "published_at": "2025-06-01T10:00:00Z",
    "enrichment_status": "done",
    "source": "kap",
    "filing_type": "bildirim",
    "external_id": "ext-42",
    "source_url": "https://kap.org.tr/tr/bildirim/42",
}

_CONNECTED_FRAME = json.dumps({"type": "connected", "filters": {"source": "kap", "ticker": None}})
_HEARTBEAT_FRAME = json.dumps({"type": "heartbeat"})
_FILING_FRAME = json.dumps({"type": "filing", "data": _FILING_DICT})


# ---------------------------------------------------------------------------
# to_ws_url tests
# ---------------------------------------------------------------------------


def test_to_ws_url_converts_http_to_ws() -> None:
    url = to_ws_url("http://localhost:8000", "/v1/stream/filings", {})
    assert url == "ws://localhost:8000/v1/stream/filings"


def test_to_ws_url_converts_https_to_wss() -> None:
    url = to_ws_url("https://api.fineventa.io", "/v1/stream/filings", {})
    assert url == "wss://api.fineventa.io/v1/stream/filings"


def test_to_ws_url_encodes_params() -> None:
    url = to_ws_url(
        "http://localhost:8000", "/v1/stream/filings", {"source": "kap", "ticker": "GARAN"}
    )
    assert "source=kap" in url
    assert "ticker=GARAN" in url
    assert url.startswith("ws://localhost:8000/v1/stream/filings?")


def test_to_ws_url_no_params_no_question_mark() -> None:
    url = to_ws_url("http://localhost:8000", "/v1/stream/filings", {})
    assert "?" not in url


def test_to_ws_url_ticker_passthrough() -> None:
    # to_ws_url is pure: uppercasing is done by the caller (stream method), not here.
    url = to_ws_url("http://localhost:8000", "/v1/stream/filings", {"ticker": "AKBNK"})
    assert "ticker=AKBNK" in url


# ---------------------------------------------------------------------------
# _parse_stream_message tests
# ---------------------------------------------------------------------------


def test_parse_filing_frame_returns_filing() -> None:
    result = _parse_stream_message(_FILING_FRAME)
    assert isinstance(result, Filing)
    assert result.id == 42
    assert result.ticker == "AKBNK"
    assert result.external_id == "ext-42"


def test_parse_connected_frame_returns_none() -> None:
    assert _parse_stream_message(_CONNECTED_FRAME) is None


def test_parse_heartbeat_frame_returns_none() -> None:
    assert _parse_stream_message(_HEARTBEAT_FRAME) is None


def test_parse_unknown_type_raises_fineventa_error() -> None:
    raw = json.dumps({"type": "unknown_future_type"})
    with pytest.raises(FineventaError) as exc_info:
        _parse_stream_message(raw)
    assert "unknown_future_type" in exc_info.value.message


def test_parse_malformed_json_raises_fineventa_error() -> None:
    with pytest.raises(FineventaError) as exc_info:
        _parse_stream_message("{not valid json")
    assert "Malformed JSON" in exc_info.value.message


def test_parse_non_object_frame_raises_fineventa_error() -> None:
    with pytest.raises(FineventaError):
        _parse_stream_message(json.dumps([1, 2, 3]))


def test_parse_filing_frame_missing_data_raises_fineventa_error() -> None:
    raw = json.dumps({"type": "filing"})  # no "data" key
    with pytest.raises(FineventaError) as exc_info:
        _parse_stream_message(raw)
    assert "'data'" in exc_info.value.message


def test_parse_filing_ignores_extra_fields() -> None:
    extra = {**_FILING_DICT, "new_future_field": "ignored"}
    raw = json.dumps({"type": "filing", "data": extra})
    result = _parse_stream_message(raw)
    assert isinstance(result, Filing)
    assert result.id == 42


# ---------------------------------------------------------------------------
# Helpers for building fake WebSocket context managers
# ---------------------------------------------------------------------------


def _make_close_exc(code: int) -> ConnectionClosed:
    """Build a ConnectionClosed with the given close code."""
    return ConnectionClosed(rcvd=Close(code=code, reason=""), sent=None)


class _FakeSyncWS:
    """Fake synchronous WebSocket connection returned by the context manager."""

    def __init__(self, frames: list[str], raise_after: ConnectionClosed | None = None) -> None:
        self._frames = frames
        self._raise_after = raise_after

    def __iter__(self) -> Any:
        yield from self._frames
        if self._raise_after is not None:
            raise self._raise_after


class _FakeSyncConnect:
    """Fake synchronous websockets.sync.client.connect context manager."""

    def __init__(self, frames: list[str], raise_after: ConnectionClosed | None = None) -> None:
        self._frames = frames
        self._raise_after = raise_after

    def __enter__(self) -> _FakeSyncWS:
        return _FakeSyncWS(self._frames, self._raise_after)

    def __exit__(self, *args: object) -> None:
        pass


# ---------------------------------------------------------------------------
# FilingsAPI.stream (sync) tests
# ---------------------------------------------------------------------------


def test_sync_stream_yields_filings() -> None:
    frames = [_CONNECTED_FRAME, _FILING_FRAME, _HEARTBEAT_FRAME]
    fake_connect = _FakeSyncConnect(frames)

    with patch("fineventa.client.websockets.sync.client.connect", return_value=fake_connect):
        client = FineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY)
        results = list(client.filings.stream(source="kap", reconnect=False))

    assert len(results) == 1
    assert isinstance(results[0], Filing)
    assert results[0].id == 42


def test_sync_stream_ticker_uppercased() -> None:
    captured_urls: list[str] = []

    class _CapturingConnect:
        def __init__(self, url: str, **_kwargs: object) -> None:
            captured_urls.append(url)

        def __enter__(self) -> _FakeSyncWS:
            return _FakeSyncWS([])

        def __exit__(self, *args: object) -> None:
            pass

    with patch("fineventa.client.websockets.sync.client.connect", side_effect=_CapturingConnect):
        client = FineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY)
        list(client.filings.stream(ticker="akbnk", reconnect=False))

    assert "ticker=AKBNK" in captured_urls[0]


def test_sync_stream_1008_raises_auth_error() -> None:
    exc_1008 = _make_close_exc(CloseCode.POLICY_VIOLATION)
    fake_connect = _FakeSyncConnect(frames=[], raise_after=exc_1008)

    with patch("fineventa.client.websockets.sync.client.connect", return_value=fake_connect):
        client = FineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY)
        with pytest.raises(AuthError):
            list(client.filings.stream(reconnect=True))


def test_sync_stream_non_1008_close_stops_when_reconnect_false() -> None:
    exc_1000 = _make_close_exc(1000)
    fake_connect = _FakeSyncConnect(frames=[_FILING_FRAME], raise_after=exc_1000)

    with patch("fineventa.client.websockets.sync.client.connect", return_value=fake_connect):
        client = FineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY)
        results = list(client.filings.stream(reconnect=False))

    assert len(results) == 1


def test_sync_stream_api_key_in_auth_header() -> None:
    captured_headers: list[dict[str, str]] = []

    class _HeaderCapture:
        def __init__(self, _url: str, additional_headers: dict[str, str], **_kw: object) -> None:
            captured_headers.append(dict(additional_headers))

        def __enter__(self) -> _FakeSyncWS:
            return _FakeSyncWS([])

        def __exit__(self, *args: object) -> None:
            pass

    with patch("fineventa.client.websockets.sync.client.connect", side_effect=_HeaderCapture):
        client = FineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY)
        list(client.filings.stream(reconnect=False))

    assert captured_headers[0]["Authorization"] == f"Bearer {_FAKE_KEY}"


def test_sync_stream_no_api_key_no_auth_header() -> None:
    captured_headers: list[dict[str, str]] = []

    class _HeaderCapture:
        def __init__(self, _url: str, additional_headers: dict[str, str], **_kw: object) -> None:
            captured_headers.append(dict(additional_headers))

        def __enter__(self) -> _FakeSyncWS:
            return _FakeSyncWS([])

        def __exit__(self, *args: object) -> None:
            pass

    with patch("fineventa.client.websockets.sync.client.connect", side_effect=_HeaderCapture):
        client = FineventaClient(api_url=_BASE_URL, api_key=None)
        list(client.filings.stream(reconnect=False))

    assert "Authorization" not in captured_headers[0]


def test_sync_stream_reconnects_on_drop() -> None:
    """After a non-auth drop, stream reconnects and yields from the second connection."""
    call_count = 0
    exc_1001 = _make_close_exc(1001)

    class _ReconnectFakeConnect:
        def __enter__(self) -> _FakeSyncWS:
            nonlocal call_count
            call_count += 1
            # Every connection: yield one filing then drop with a non-auth code.
            # The consumer breaks after receiving 2 filings.
            return _FakeSyncWS([_FILING_FRAME], raise_after=exc_1001)

        def __exit__(self, *args: object) -> None:
            pass

    with (
        patch(
            "fineventa.client.websockets.sync.client.connect", return_value=_ReconnectFakeConnect()
        ),
        patch("fineventa.client.time.sleep"),  # skip actual sleep
    ):
        client = FineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY)
        results: list[Filing] = []
        for filing in client.filings.stream(reconnect=True):
            results.append(filing)
            if len(results) == 2:
                break

    assert len(results) == 2
    assert results[0].id == 42
    assert results[1].id == 42
    # At least 2 connections were established (one drop -> one reconnect).
    assert call_count >= 2


# ---------------------------------------------------------------------------
# AsyncFilingsAPI.stream (async) tests
# ---------------------------------------------------------------------------


class _FakeAsyncWS:
    """Fake async WebSocket connection returned by the async context manager."""

    def __init__(self, frames: list[str], raise_after: ConnectionClosed | None = None) -> None:
        self._frames = frames
        self._raise_after = raise_after

    def __aiter__(self) -> _FakeAsyncWS:
        self._idx = 0
        return self

    async def __anext__(self) -> str:
        if self._idx < len(self._frames):
            val = self._frames[self._idx]
            self._idx += 1
            return val
        if self._raise_after is not None:
            raise self._raise_after
        raise StopAsyncIteration


class _FakeAsyncConnect:
    """Fake async websockets.connect context manager."""

    def __init__(self, frames: list[str], raise_after: ConnectionClosed | None = None) -> None:
        self._frames = frames
        self._raise_after = raise_after

    async def __aenter__(self) -> _FakeAsyncWS:
        return _FakeAsyncWS(self._frames, self._raise_after)

    async def __aexit__(self, *args: object) -> None:
        pass


async def test_async_stream_yields_filings() -> None:
    frames = [_CONNECTED_FRAME, _FILING_FRAME, _HEARTBEAT_FRAME]
    fake_connect = _FakeAsyncConnect(frames)

    with patch("fineventa.async_client.websockets.connect", return_value=fake_connect):
        client = AsyncFineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY)
        results: list[Filing] = []
        async for f in client.filings.stream(source="kap", reconnect=False):
            results.append(f)

    assert len(results) == 1
    assert isinstance(results[0], Filing)
    assert results[0].id == 42


async def test_async_stream_1008_raises_auth_error() -> None:
    exc_1008 = _make_close_exc(CloseCode.POLICY_VIOLATION)
    fake_connect = _FakeAsyncConnect(frames=[], raise_after=exc_1008)

    with (
        patch("fineventa.async_client.websockets.connect", return_value=fake_connect),
        pytest.raises(AuthError),
    ):
        client = AsyncFineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY)
        async for _ in client.filings.stream(reconnect=True):
            pass


async def test_async_stream_non_1008_close_stops_when_reconnect_false() -> None:
    exc_1000 = _make_close_exc(1000)
    fake_connect = _FakeAsyncConnect(frames=[_FILING_FRAME], raise_after=exc_1000)

    with patch("fineventa.async_client.websockets.connect", return_value=fake_connect):
        client = AsyncFineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY)
        results: list[Filing] = []
        async for f in client.filings.stream(reconnect=False):
            results.append(f)

    assert len(results) == 1


async def test_async_stream_ticker_uppercased() -> None:
    captured_urls: list[str] = []

    class _CapturingConnect:
        def __init__(self, url: str, **_kwargs: object) -> None:
            captured_urls.append(url)

        async def __aenter__(self) -> _FakeAsyncWS:
            return _FakeAsyncWS([])

        async def __aexit__(self, *args: object) -> None:
            pass

    with patch("fineventa.async_client.websockets.connect", side_effect=_CapturingConnect):
        client = AsyncFineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY)
        async for _ in client.filings.stream(ticker="garan", reconnect=False):
            pass

    assert "ticker=GARAN" in captured_urls[0]


async def test_async_stream_api_key_in_auth_header() -> None:
    captured_headers: list[dict[str, str]] = []

    class _HeaderCapture:
        def __init__(self, _url: str, additional_headers: dict[str, str], **_kw: object) -> None:
            captured_headers.append(dict(additional_headers))

        async def __aenter__(self) -> _FakeAsyncWS:
            return _FakeAsyncWS([])

        async def __aexit__(self, *args: object) -> None:
            pass

    with patch("fineventa.async_client.websockets.connect", side_effect=_HeaderCapture):
        client = AsyncFineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY)
        async for _ in client.filings.stream(reconnect=False):
            pass

    assert captured_headers[0]["Authorization"] == f"Bearer {_FAKE_KEY}"


async def test_async_stream_reconnects_on_drop() -> None:
    """After a non-auth drop, async stream reconnects and yields from second connection."""
    call_count = 0
    exc_1001 = _make_close_exc(1001)

    class _ReconnectFakeConnect:
        async def __aenter__(self) -> _FakeAsyncWS:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return _FakeAsyncWS([_FILING_FRAME], raise_after=exc_1001)
            return _FakeAsyncWS([_FILING_FRAME])

        async def __aexit__(self, *args: object) -> None:
            pass

    with (
        patch("fineventa.async_client.websockets.connect", return_value=_ReconnectFakeConnect()),
        patch("fineventa.async_client.asyncio.sleep", new_callable=AsyncMock),
    ):
        client = AsyncFineventaClient(api_url=_BASE_URL, api_key=_FAKE_KEY)
        results: list[Filing] = []
        async for f in client.filings.stream(reconnect=True):
            results.append(f)
            if len(results) == 2:
                break

    assert len(results) == 2
    assert call_count == 2
