"""Unit tests for app.core.ws_manager.ConnectionManager.

No Redis required -- dispatch() is called directly.
Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.ws_manager import ConnectionManager

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_UTC_NOW = datetime(2026, 6, 6, 10, 0, 0, tzinfo=UTC)


def _make_filing_payload(
    *,
    source: str = "kap",
    ticker: str = "AKBNK",
    external_id: str = "EXT-001",
) -> str:
    """Return a minimal valid filing JSON string matching FilingResponseSchema fields."""
    return json.dumps(
        {
            "id": 1,
            "kap_id": None,
            "ticker": ticker,
            "subject": "Test",
            "published_at": _UTC_NOW.isoformat(),
            "enrichment_status": "pending",
            "source": source,
            "filing_type": None,
            "external_id": external_id,
            "source_url": "",
        }
    )


def _make_ws_mock() -> MagicMock:
    """Return a minimal WebSocket mock."""
    ws = MagicMock()
    ws.send_text = AsyncMock()
    return ws


def _make_manager(max_queue: int = 10) -> ConnectionManager:
    return ConnectionManager(max_queue_size=max_queue)


# ---------------------------------------------------------------------------
# register / unregister
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_register_adds_connection_to_active_set() -> None:
    # Arrange
    manager = _make_manager()
    ws = _make_ws_mock()

    # Act
    conn = manager.register(ws, source="kap", ticker="AKBNK")

    # Assert
    assert conn in manager._connections
    assert conn.source_filter == "kap"
    assert conn.ticker_filter == "AKBNK"


@pytest.mark.unit
def test_unregister_removes_connection_from_active_set() -> None:
    # Arrange
    manager = _make_manager()
    ws = _make_ws_mock()
    conn = manager.register(ws, source=None, ticker=None)

    # Act
    manager.unregister(conn)

    # Assert
    assert conn not in manager._connections


@pytest.mark.unit
def test_unregister_is_idempotent_when_connection_already_removed() -> None:
    # Arrange
    manager = _make_manager()
    ws = _make_ws_mock()
    conn = manager.register(ws, source=None, ticker=None)
    manager.unregister(conn)

    # Act -- should not raise
    manager.unregister(conn)

    # Assert
    assert conn not in manager._connections


# ---------------------------------------------------------------------------
# dispatch -- routing
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_dispatch_enqueues_matching_message_onto_connection_queue() -> None:
    # Arrange
    manager = _make_manager()
    ws = _make_ws_mock()
    conn = manager.register(ws, source=None, ticker=None)  # no filter = match all
    raw = _make_filing_payload(source="kap", ticker="AKBNK")

    # Act
    await manager.dispatch(raw)

    # Assert
    assert conn.queue.qsize() == 1
    assert conn.queue.get_nowait() == raw


@pytest.mark.unit
async def test_dispatch_source_filter_mismatch_does_not_enqueue() -> None:
    # Arrange -- connection wants "sec_edgar", filing is "kap"
    manager = _make_manager()
    ws = _make_ws_mock()
    conn = manager.register(ws, source="sec_edgar", ticker=None)
    raw = _make_filing_payload(source="kap")

    # Act
    await manager.dispatch(raw)

    # Assert
    assert conn.queue.empty()


@pytest.mark.unit
async def test_dispatch_ticker_filter_mismatch_does_not_enqueue() -> None:
    # Arrange -- connection wants "THYAO", filing is "AKBNK"
    manager = _make_manager()
    ws = _make_ws_mock()
    conn = manager.register(ws, source=None, ticker="THYAO")
    raw = _make_filing_payload(ticker="AKBNK")

    # Act
    await manager.dispatch(raw)

    # Assert
    assert conn.queue.empty()


@pytest.mark.unit
async def test_dispatch_null_filters_match_all_sources_and_tickers() -> None:
    # Arrange -- no filters active
    manager = _make_manager()
    ws = _make_ws_mock()
    conn = manager.register(ws, source=None, ticker=None)
    raw_kap = _make_filing_payload(source="kap", ticker="AKBNK")
    raw_sec = _make_filing_payload(source="sec_edgar", ticker="AAPL", external_id="EXT-002")

    # Act
    await manager.dispatch(raw_kap)
    await manager.dispatch(raw_sec)

    # Assert
    assert conn.queue.qsize() == 2


@pytest.mark.unit
async def test_dispatch_full_queue_drops_message_and_does_not_raise() -> None:
    # Arrange -- queue size 1, already full
    manager = _make_manager(max_queue=1)
    ws = _make_ws_mock()
    conn = manager.register(ws, source=None, ticker=None)

    first_raw = _make_filing_payload(external_id="EXT-001")
    overflow_raw = _make_filing_payload(external_id="EXT-002")

    await manager.dispatch(first_raw)  # fills the queue

    # Act -- overflow must not raise
    await manager.dispatch(overflow_raw)

    # Assert -- queue still holds only the first message
    assert conn.queue.qsize() == 1
    assert conn.queue.get_nowait() == first_raw


@pytest.mark.unit
async def test_dispatch_full_queue_logs_stream_client_queue_full_warning() -> None:
    # Arrange
    import app.core.ws_manager as mgr_module

    manager = _make_manager(max_queue=1)
    ws = _make_ws_mock()
    conn = manager.register(ws, source=None, ticker=None)
    conn.queue.put_nowait(_make_filing_payload(external_id="EXT-FILL"))

    captured: list[dict[str, object]] = []
    original = mgr_module.logger.warning

    def _capture(event: str, **kwargs: object) -> None:
        captured.append({"event": event, **kwargs})
        original(event, **kwargs)

    mgr_module.logger.warning = _capture  # type: ignore[method-assign]
    try:
        await manager.dispatch(_make_filing_payload(external_id="EXT-OVERFLOW"))
    finally:
        mgr_module.logger.warning = original  # type: ignore[method-assign]

    assert any(c["event"] == "stream_client_queue_full" for c in captured), captured


@pytest.mark.unit
async def test_dispatch_malformed_json_does_not_raise() -> None:
    # Arrange
    manager = _make_manager()
    ws = _make_ws_mock()
    manager.register(ws, source=None, ticker=None)

    # Act -- must not raise even with garbage input
    await manager.dispatch("not-valid-json{{")


@pytest.mark.unit
async def test_dispatch_skips_unregistered_connection() -> None:
    # Arrange -- register then immediately unregister
    manager = _make_manager()
    ws = _make_ws_mock()
    conn = manager.register(ws, source=None, ticker=None)
    manager.unregister(conn)

    raw = _make_filing_payload()

    # Act
    await manager.dispatch(raw)

    # Assert -- queue is unmodified (connection was removed before dispatch)
    assert conn.queue.empty()


# ---------------------------------------------------------------------------
# start / stop -- no real Redis
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_start_with_failing_redis_does_not_raise() -> None:
    """start() must be tolerant of a Redis connection failure (e.g. test env)."""
    manager = _make_manager()
    # pubsub() is a sync call on the real redis client; simulate it raising.
    bad_redis = MagicMock()
    bad_redis.pubsub.side_effect = ConnectionError("redis unavailable")

    # Act -- must not raise
    await manager.start(bad_redis)

    # Reader task was not launched because start() caught the error.
    assert manager._reader_task is None


@pytest.mark.unit
async def test_stop_is_safe_when_start_never_called() -> None:
    """stop() must be idempotent even if start() was never called."""
    manager = _make_manager()

    # Act -- must not raise
    await manager.stop()


@pytest.mark.unit
async def test_stop_cancels_reader_task() -> None:
    """stop() must cancel the reader task and await its cancellation."""
    manager = _make_manager()

    # Simulate a running reader task using a real never-ending coroutine.
    async def _never_ending() -> None:
        await asyncio.sleep(9999)

    manager._reader_task = asyncio.create_task(_never_ending())

    # Provide a dummy pubsub to satisfy the stop() cleanup path.
    fake_pubsub = AsyncMock()
    manager._pubsub = fake_pubsub

    # Act
    await manager.stop()

    # Assert -- task is done and pubsub was cleaned up
    assert manager._reader_task is None
    fake_pubsub.unsubscribe.assert_awaited_once()
    fake_pubsub.aclose.assert_awaited_once()


# ---------------------------------------------------------------------------
# dispatch -- source+ticker filter combinations
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_dispatch_source_match_ticker_none_routes_to_connection() -> None:
    # Arrange -- source filter set, ticker filter None
    manager = _make_manager()
    ws = _make_ws_mock()
    conn = manager.register(ws, source="kap", ticker=None)
    raw = _make_filing_payload(source="kap", ticker="EREGL")

    # Act
    await manager.dispatch(raw)

    # Assert
    assert conn.queue.qsize() == 1


@pytest.mark.unit
async def test_dispatch_both_filters_match_routes_to_connection() -> None:
    # Arrange
    manager = _make_manager()
    ws = _make_ws_mock()
    conn = manager.register(ws, source="kap", ticker="AKBNK")
    raw = _make_filing_payload(source="kap", ticker="AKBNK")

    # Act
    await manager.dispatch(raw)

    # Assert
    assert conn.queue.qsize() == 1


@pytest.mark.unit
async def test_dispatch_both_filters_match_but_one_missing_in_payload() -> None:
    """A filing without a ticker field (None) must not route to ticker-filtered connections."""
    manager = _make_manager()
    ws = _make_ws_mock()
    conn = manager.register(ws, source=None, ticker="AKBNK")

    # Payload has ticker=None
    raw = _make_filing_payload(ticker="")
    # Modify to have None ticker in JSON
    data = json.loads(raw)
    data["ticker"] = None
    raw_none_ticker = json.dumps(data)

    # Act
    await manager.dispatch(raw_none_ticker)

    # Assert -- "AKBNK" != None, so should not match
    assert conn.queue.empty()
