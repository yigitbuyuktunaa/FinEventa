"""Integration tests for the WS /v1/stream/filings endpoint.

Uses FastAPI TestClient's websocket_connect() context manager to test the
WebSocket route without a real Redis subscriber.  The ConnectionManager is
reached directly via app.state.ws_manager to call dispatch() in tests.

The test app overrides get_session with a no-op to avoid a real DB connection.
authenticate_websocket is patched to return a canned AuthContext or None.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.websockets import WebSocketDisconnect

from app.core.ws_manager import ConnectionManager
from app.db.session import get_session
from app.middleware.auth import AuthContext
from app.routers import stream as stream_module

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_UTC_NOW = datetime(2026, 6, 6, 10, 0, 0, tzinfo=UTC)


def _make_auth_context() -> AuthContext:
    return AuthContext(
        api_key_id=1,
        key_prefix="bdt_live_AAAAAAA",
        tier="hobby",
        user_id=1,
        user_email="test@example.com",
        user_status="active",
    )


def _make_filing_payload(
    *,
    source: str = "kap",
    ticker: str = "AKBNK",
    external_id: str = "EXT-001",
) -> str:
    return json.dumps(
        {
            "id": 1,
            "kap_id": None,
            "ticker": ticker,
            "subject": "Test filing",
            "published_at": _UTC_NOW.isoformat(),
            "enrichment_status": "pending",
            "source": source,
            "filing_type": None,
            "external_id": external_id,
            "source_url": "",
        }
    )


# ---------------------------------------------------------------------------
# App fixture
# ---------------------------------------------------------------------------


async def _fake_session() -> AsyncIterator[AsyncSession]:
    """Override get_session in tests -- no real DB needed for WS tests."""
    yield AsyncMock(spec=AsyncSession)


def _make_test_app() -> FastAPI:
    """Build a minimal FastAPI app with a real ConnectionManager but no Redis.

    The manager is created without calling start() so there is no Redis
    subscription.  dispatch() is still fully testable via direct calls.
    """

    @asynccontextmanager
    async def _lifespan(application: FastAPI) -> AsyncIterator[None]:
        manager = ConnectionManager(max_queue_size=100)
        # skip manager.start() -- no Redis in unit tests
        application.state.ws_manager = manager
        yield

    app = FastAPI(lifespan=_lifespan)
    app.dependency_overrides[get_session] = _fake_session
    app.include_router(stream_module.router, prefix="/v1")
    return app


@pytest.fixture()
def test_app() -> FastAPI:
    return _make_test_app()


@pytest.fixture()
def client(test_app: FastAPI) -> Iterator[TestClient]:
    # Use the context manager form so lifespan runs and ws_manager is set.
    with TestClient(test_app, raise_server_exceptions=True) as c:
        yield c


# ---------------------------------------------------------------------------
# Auth failure -- no or invalid key
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_websocket_closes_with_1008_when_no_api_key_provided(
    client: TestClient,
) -> None:
    """Connection without an API key must be closed with code 1008."""
    with (
        patch("app.routers.stream.authenticate_websocket", new_callable=AsyncMock) as mock_auth,
        pytest.raises(WebSocketDisconnect),
    ):
        mock_auth.return_value = None  # simulate auth failure
        with client.websocket_connect("/v1/stream/filings") as ws:
            ws.receive_json()  # should not reach here


# ---------------------------------------------------------------------------
# Happy path -- connected ack
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_websocket_receives_connected_ack_when_authenticated(
    client: TestClient,
) -> None:
    """A valid key must receive a 'connected' ack immediately after opening."""
    ctx = _make_auth_context()

    with patch("app.routers.stream.authenticate_websocket", new_callable=AsyncMock) as mock_auth:
        mock_auth.return_value = ctx

        with client.websocket_connect("/v1/stream/filings") as ws:
            msg = ws.receive_json()

    assert msg["type"] == "connected"
    assert "filters" in msg


@pytest.mark.unit
def test_websocket_connected_ack_reflects_filters_in_query_params(
    client: TestClient,
) -> None:
    """The 'connected' ack must echo the active source and ticker filters."""
    ctx = _make_auth_context()

    with patch("app.routers.stream.authenticate_websocket", new_callable=AsyncMock) as mock_auth:
        mock_auth.return_value = ctx

        with client.websocket_connect("/v1/stream/filings?source=kap&ticker=akbnk") as ws:
            msg = ws.receive_json()

    assert msg["type"] == "connected"
    assert msg["filters"]["source"] == "kap"
    # ticker must be uppercased
    assert msg["filters"]["ticker"] == "AKBNK"


@pytest.mark.unit
def test_websocket_connected_ack_reflects_null_filters_when_none_given(
    client: TestClient,
) -> None:
    """No query params means both filters are None in the ack."""
    ctx = _make_auth_context()

    with patch("app.routers.stream.authenticate_websocket", new_callable=AsyncMock) as mock_auth:
        mock_auth.return_value = ctx

        with client.websocket_connect("/v1/stream/filings") as ws:
            msg = ws.receive_json()

    assert msg["filters"]["source"] is None
    assert msg["filters"]["ticker"] is None


# ---------------------------------------------------------------------------
# dispatch -> filing event delivered to client
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_websocket_receives_filing_event_after_dispatch(
    test_app: FastAPI,
    client: TestClient,
) -> None:
    """After manager.dispatch() with a matching filing, client must receive a filing event."""
    ctx = _make_auth_context()
    raw = _make_filing_payload(source="kap", ticker="AKBNK")

    with patch("app.routers.stream.authenticate_websocket", new_callable=AsyncMock) as mock_auth:
        mock_auth.return_value = ctx

        with client.websocket_connect("/v1/stream/filings") as ws:
            # Consume the connected ack first.
            ack = ws.receive_json()
            assert ack["type"] == "connected"

            # Dispatch a filing on the SAME event loop the WS session runs on.
            # ws.portal is the blocking portal for this connection's loop, so the
            # queue is touched from its owning loop (no cross-loop hazard).
            manager: ConnectionManager = test_app.state.ws_manager
            ws.portal.call(manager.dispatch, raw)

            filing_msg = ws.receive_json()

    assert filing_msg["type"] == "filing"
    assert filing_msg["data"]["ticker"] == "AKBNK"
    assert filing_msg["data"]["external_id"] == "EXT-001"


@pytest.mark.unit
def test_websocket_does_not_receive_filing_when_filter_does_not_match(
    test_app: FastAPI,
    client: TestClient,
) -> None:
    """A filing from a non-matching source must not arrive on a filtered connection."""
    ctx = _make_auth_context()
    # Connection wants sec_edgar only; filing is kap -- should be filtered out.
    raw = _make_filing_payload(source="kap", ticker="AKBNK")

    with patch("app.routers.stream.authenticate_websocket", new_callable=AsyncMock) as mock_auth:
        mock_auth.return_value = ctx

        with client.websocket_connect("/v1/stream/filings?source=sec_edgar") as ws:
            # Consume connected ack.
            ack = ws.receive_json()
            assert ack["type"] == "connected"

            manager: ConnectionManager = test_app.state.ws_manager
            ws.portal.call(manager.dispatch, raw)

            # Verify via the manager that the queue is empty -- no event queued.
            connections = list(manager._connections)
            assert len(connections) == 1
            assert connections[0].queue.empty()


# ---------------------------------------------------------------------------
# Resilience -- capacity cap and malformed payloads
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_websocket_rejected_with_1008_when_at_capacity(
    client: TestClient,
) -> None:
    """A connection beyond STREAM_MAX_CONNECTIONS is closed with 1008."""
    ctx = _make_auth_context()

    with (
        patch("app.routers.stream.authenticate_websocket", new_callable=AsyncMock) as mock_auth,
        patch.object(ConnectionManager, "connection_count", return_value=10_000),
        pytest.raises(WebSocketDisconnect),
    ):
        mock_auth.return_value = ctx
        with client.websocket_connect("/v1/stream/filings") as ws:
            ws.receive_json()  # capacity rejection closes before any ack


@pytest.mark.unit
def test_websocket_survives_malformed_filing_and_delivers_next(
    test_app: FastAPI,
    client: TestClient,
) -> None:
    """A malformed/invalid filing payload is skipped without disconnecting the client."""
    ctx = _make_auth_context()
    # Valid JSON but missing required FilingResponseSchema fields -> validation fails.
    bad = json.dumps({"unexpected": "shape"})
    good = _make_filing_payload(source="kap", ticker="AKBNK")

    with patch("app.routers.stream.authenticate_websocket", new_callable=AsyncMock) as mock_auth:
        mock_auth.return_value = ctx

        with client.websocket_connect("/v1/stream/filings") as ws:
            ack = ws.receive_json()
            assert ack["type"] == "connected"

            manager: ConnectionManager = test_app.state.ws_manager
            # Bad payload first (must be dropped by the sender), then a good one.
            ws.portal.call(manager.dispatch, bad)
            ws.portal.call(manager.dispatch, good)

            msg = ws.receive_json()

    # The connection survived the bad frame and delivered the good one.
    assert msg["type"] == "filing"
    assert msg["data"]["external_id"] == "EXT-001"
