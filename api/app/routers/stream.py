"""WebSocket router for real-time filing event streaming.

Endpoint: WS /v1/stream/filings?source=&ticker=

The API process holds one Redis subscriber (in app.state.ws_manager) that fans
out to all connected WebSocket clients.  Per-connection filters (source, ticker)
are applied in-process so the Redis channel carries unfiltered events.

Event flow:
1. Client connects and authenticates (Bearer header or ?api_key= query param).
2. Server sends a "connected" ack with the active filters.
3. Server pushes "filing" events for each new ingested filing that matches.
4. Server sends "heartbeat" events every HEARTBEAT_SECONDS if no filing is
   received, to keep proxies from closing idle connections.
5. Client disconnect or send-error causes cleanup; the connection is always
   unregistered in the finally block.
"""

import asyncio
import contextlib
import json
from typing import Annotated

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from app.config import get_settings
from app.core.ws_manager import Connection, ConnectionManager
from app.db.session import AsyncSessionFactory
from app.middleware.auth import AuthContext, authenticate_websocket
from app.schemas.stream import (
    ConnectedEventSchema,
    FilingEventSchema,
    FiltersSchema,
    HeartbeatEventSchema,
)
from app.utils.logging import get_logger

router = APIRouter(tags=["stream"])

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_HEARTBEAT_EVENT = HeartbeatEventSchema().model_dump_json()


def _wrap_as_filing_event(raw_filing_json: str) -> str | None:
    """Parse a raw filing JSON string and re-wrap it as a FilingEvent JSON string.

    The raw message is the payload published to Redis by stream_publisher.
    We parse it and re-emit via FilingEventSchema so the consumer always sees
    the typed envelope.

    Returns None when the payload is malformed or fails validation. A bad
    payload (e.g. a publisher bug emitting an incomplete object) must not crash
    the sender and disconnect an otherwise-healthy client; it is logged and the
    frame is skipped.
    """
    try:
        data = json.loads(raw_filing_json)
        event = FilingEventSchema.model_validate({"type": "filing", "data": data})
    except (json.JSONDecodeError, ValidationError):
        logger.warning("ws_filing_event_invalid", raw_prefix=raw_filing_json[:80])
        return None
    return event.model_dump_json()


async def _sender(
    conn: Connection,
    websocket: WebSocket,
    heartbeat_seconds: int,
) -> None:
    """Drain the connection queue, sending filing events or heartbeats to the client.

    Runs until the websocket is closed or an error occurs.
    """
    while True:
        try:
            raw = await asyncio.wait_for(conn.queue.get(), timeout=float(heartbeat_seconds))
        except TimeoutError:
            await websocket.send_text(_HEARTBEAT_EVENT)
            continue
        event_json = _wrap_as_filing_event(raw)
        if event_json is not None:
            await websocket.send_text(event_json)


async def _receiver(websocket: WebSocket) -> None:
    """Consume incoming frames purely to detect client disconnect.

    The stream protocol is server-push only; client messages are reserved for
    future protocol extensions (e.g. re-filtering).  Any text received is
    silently discarded.  The coroutine exits when the client disconnects, which
    raises WebSocketDisconnect and surfaces to the caller.
    """
    while True:
        await websocket.receive_text()


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


@router.websocket("/stream/filings")
async def stream_filings(
    websocket: WebSocket,
    source: Annotated[str | None, Query(max_length=64)] = None,
    ticker: Annotated[str | None, Query(max_length=64)] = None,
) -> None:
    """Stream newly ingested filings to a connected WebSocket client.

    Query params:
        source  -- filter by source identifier (e.g. "kap", "sec_edgar").
                   Omit to receive from all sources.
        ticker  -- filter by ticker symbol (case-insensitive; stored uppercase).
                   Omit to receive all tickers.

    Authentication:
        Pass the API key as "Authorization: Bearer <key>" or ?api_key=<key>.
        On failure, the connection is closed with code 1008 (policy violation).
        Prefer the Authorization header for programmatic clients: a key passed
        as the ?api_key= query param can be captured by reverse-proxy access
        logs. Use the query param only when the client cannot set headers (e.g.
        browser WebSocket) and the deployment controls its proxy logs.

    The event stream is at-least-once on external_id.  Consumers should dedup
    by external_id if exact-once delivery is required.
    """
    # Accept before close so the client receives the 1008 close code in the
    # handshake response rather than a raw TCP reset.
    await websocket.accept()

    # Use a short-lived session for auth only. A WebSocket connection can stay
    # open for hours; holding a pooled DB connection for its whole lifetime would
    # exhaust the pool under many concurrent streams. The session is released
    # immediately after the (sub-second) auth check.
    async with AsyncSessionFactory() as session:
        ctx: AuthContext | None = await authenticate_websocket(websocket, session)
    if ctx is None:
        await websocket.close(code=1008)
        return

    settings = get_settings()
    heartbeat_seconds: int = settings.STREAM_HEARTBEAT_SECONDS

    # Normalize ticker to uppercase so filter matching is case-agnostic.
    normalized_ticker = ticker.upper() if ticker is not None else None

    manager: ConnectionManager = websocket.app.state.ws_manager

    # Bound concurrent connections per process: protects memory and per-event
    # fan-out cost from connection flooding by an authenticated client. No await
    # between the count check and register(), so this is atomic on the loop.
    if manager.connection_count() >= settings.STREAM_MAX_CONNECTIONS:
        logger.warning("ws_stream_rejected_at_capacity", key_prefix=ctx.key_prefix)
        await websocket.close(code=1008)
        return

    conn = manager.register(
        websocket, source=source, ticker=normalized_ticker, key_prefix=ctx.key_prefix
    )

    logger.info(
        "ws_stream_connected",
        key_prefix=ctx.key_prefix,
        source_filter=source,
        ticker_filter=normalized_ticker,
    )

    try:
        ack = ConnectedEventSchema(filters=FiltersSchema(source=source, ticker=normalized_ticker))
        await websocket.send_text(ack.model_dump_json())

        sender_task = asyncio.create_task(
            _sender(conn, websocket, heartbeat_seconds), name="ws_sender"
        )
        receiver_task = asyncio.create_task(_receiver(websocket), name="ws_receiver")

        done, pending = await asyncio.wait(
            {sender_task, receiver_task},
            return_when=asyncio.FIRST_COMPLETED,
        )

        for task in pending:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, Exception):
                await task

        # Re-raise if the completed task holds an exception (other than disconnect).
        for task in done:
            exc = task.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect):
                raise exc

    except WebSocketDisconnect:
        logger.info(
            "ws_stream_disconnected",
            key_prefix=ctx.key_prefix,
            source_filter=source,
            ticker_filter=normalized_ticker,
        )
    except Exception:
        logger.warning(
            "ws_stream_error",
            key_prefix=ctx.key_prefix,
            source_filter=source,
            ticker_filter=normalized_ticker,
        )
    finally:
        manager.unregister(conn)
