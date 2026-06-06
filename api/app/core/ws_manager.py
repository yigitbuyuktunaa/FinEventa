"""WebSocket connection manager for real-time filing event streaming.

A single ConnectionManager is created per API process in lifespan and stored
on app.state.ws_manager.  It holds one Redis subscriber and fans out to all
connected WebSocket clients in-process.

Publishing is at-least-once: the same filing CAN be published twice under
concurrent worker runs.  Consumer code should treat events as at-least-once
on the ``external_id`` field and dedup client-side if exact-once semantics
are required.
"""

import asyncio
import contextlib
import json
from dataclasses import dataclass
from typing import Any

from fastapi import WebSocket

from app.services.stream_publisher import FILINGS_NEW_CHANNEL
from app.utils.logging import get_logger

logger = get_logger(__name__)


@dataclass(eq=False)
class Connection:
    """State for a single connected WebSocket client.

    eq=False keeps identity-based hashing (id(self)) so Connection objects
    are usable in a set even though asyncio.Queue is not hashable by value.
    """

    websocket: WebSocket
    # Filters are already normalized by the caller (ticker uppercased, None = match all).
    source_filter: str | None
    ticker_filter: str | None
    # Bounded queue: put_nowait drops instead of blocking the fan-out loop.
    queue: asyncio.Queue[str]
    # API key prefix of the connected client, for observability logs only. Never
    # the full key. Optional so manager unit tests can register without auth.
    key_prefix: str | None = None


class ConnectionManager:
    """Fan-out hub: one Redis subscriber, N in-process WebSocket connections.

    Design:
    - start() subscribes to FILINGS_NEW_CHANNEL and launches a reader task.
    - stop() cancels the reader task and cleans up pub/sub.
    - dispatch() parses a raw JSON message and enqueues it onto matching
      connections.  It is the only writer to connection queues, so queue
      ordering is FIFO per-connection.
    - register() / unregister() are O(1) set operations; both are called from
      the same event loop so no locking is needed.

    All public methods are safe to call from asyncio coroutines.  dispatch()
    is also unit-testable without Redis by calling it directly with a JSON string.
    """

    def __init__(self, max_queue_size: int = 100) -> None:
        self._max_queue_size = max_queue_size
        self._connections: set[Connection] = set()
        self._reader_task: asyncio.Task[None] | None = None
        # redis.asyncio PubSub type is not exposed in public stubs; use Any.
        self._pubsub: Any = None

    def connection_count(self) -> int:
        """Return the number of currently active connections."""
        return len(self._connections)

    def register(
        self,
        websocket: WebSocket,
        source: str | None,
        ticker: str | None,
        key_prefix: str | None = None,
    ) -> Connection:
        """Create and register a new connection.  Returns the Connection object.

        The caller must store the returned Connection to pass to unregister().
        key_prefix is for observability logs only and is never the full key.
        """
        conn = Connection(
            websocket=websocket,
            source_filter=source,
            ticker_filter=ticker,
            queue=asyncio.Queue(maxsize=self._max_queue_size),
            key_prefix=key_prefix,
        )
        self._connections.add(conn)
        logger.info(
            "ws_client_connected",
            source_filter=source,
            ticker_filter=ticker,
            active_connections=len(self._connections),
        )
        return conn

    def unregister(self, conn: Connection) -> None:
        """Remove a connection from the active set.  Idempotent."""
        self._connections.discard(conn)
        logger.info(
            "ws_client_disconnected",
            source_filter=conn.source_filter,
            ticker_filter=conn.ticker_filter,
            active_connections=len(self._connections),
        )

    def _matches(self, conn: Connection, source: str | None, ticker: str | None) -> bool:
        """Return True when the connection filters match the filing's source/ticker."""
        if conn.source_filter is not None and conn.source_filter != source:
            return False
        return not (conn.ticker_filter is not None and conn.ticker_filter != ticker)

    async def dispatch(self, raw_message: str) -> None:
        """Parse raw JSON and enqueue onto all matching connection queues.

        A malformed JSON message is logged and silently dropped -- it must not
        crash the reader loop.  A slow consumer whose queue is full receives a
        warning log and the message is dropped for that client only.  Other
        clients are not affected.

        This method is safe to call directly in tests without a Redis connection.
        """
        try:
            data = json.loads(raw_message)
        except json.JSONDecodeError:
            logger.warning("ws_dispatch_invalid_json", raw_prefix=raw_message[:80])
            return

        source: str | None = data.get("source")
        ticker: str | None = data.get("ticker")

        for conn in list(self._connections):
            if not self._matches(conn, source, ticker):
                continue
            try:
                conn.queue.put_nowait(raw_message)
            except asyncio.QueueFull:
                logger.warning(
                    "stream_client_queue_full",
                    key_prefix=conn.key_prefix,
                    source_filter=conn.source_filter,
                    ticker_filter=conn.ticker_filter,
                )

    async def _reader_loop(self, pubsub: Any) -> None:
        """Consume messages from the Redis pub/sub channel and call dispatch().

        Runs until the task is cancelled.  A bad message causes a log and
        continue -- the loop must never die from a single malformed payload.
        """
        # redis.asyncio PubSub.listen() is an async generator.
        async for message in pubsub.listen():
            if message.get("type") != "message":
                continue
            raw: str = message["data"]
            try:
                await self.dispatch(raw)
            except Exception:
                logger.warning(
                    "ws_dispatch_error",
                    raw_prefix=raw[:80] if isinstance(raw, str) else repr(raw)[:80],
                )

    async def start(self, redis: Any) -> None:
        """Subscribe to FILINGS_NEW_CHANNEL and start the background reader task.

        If Redis is unavailable at startup (e.g. test env without a real broker)
        the error is logged and start() returns without crashing the app.  The
        dispatch() path is still testable directly without Redis.

        Args:
            redis: A redis.asyncio.Redis client instance (typed as Any because
                   the redis package stubs mark the module ignore_missing_imports
                   in pyproject.toml).
        """
        try:
            pubsub = redis.pubsub()
            await pubsub.subscribe(FILINGS_NEW_CHANNEL)
            self._pubsub = pubsub
            self._reader_task = asyncio.create_task(
                self._reader_loop(pubsub), name="ws_manager_reader"
            )
            logger.info("ws_manager_started", channel=FILINGS_NEW_CHANNEL)
        except Exception as exc:
            logger.warning(
                "ws_manager_start_failed",
                error_type=type(exc).__name__,
                channel=FILINGS_NEW_CHANNEL,
            )

    async def stop(self) -> None:
        """Cancel the reader task and unsubscribe.  Idempotent and safe."""
        if self._reader_task is not None and not self._reader_task.done():
            self._reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reader_task
            self._reader_task = None

        if self._pubsub is not None:
            try:
                await self._pubsub.unsubscribe(FILINGS_NEW_CHANNEL)
                await self._pubsub.aclose()
            except Exception as exc:
                logger.warning("ws_manager_stop_error", error_type=type(exc).__name__)
            self._pubsub = None

        logger.info("ws_manager_stopped")
