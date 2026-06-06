"""Unit tests for app.services.stream_publisher.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.schemas.kap import FilingResponseSchema
from app.services.stream_publisher import (
    FILINGS_NEW_CHANNEL,
    publish_new_filings,
    publish_new_filings_via_new_client,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_UTC_NOW = datetime(2026, 6, 6, 10, 0, 0, tzinfo=UTC)


def _make_filing_schema(**overrides: object) -> FilingResponseSchema:
    """Return a minimal FilingResponseSchema built from a plain namespace row."""
    defaults: dict[str, object] = {
        "id": 1,
        "kap_id": None,
        "ticker": "AKBNK",
        "subject": "Test filing",
        "published_at": _UTC_NOW,
        "enrichment_status": "pending",
        "source": "kap",
        "filing_type": None,
        "external_id": "EXT-001",
    }
    defaults.update(overrides)
    row = SimpleNamespace(**defaults)
    return FilingResponseSchema.model_validate(row)


# ---------------------------------------------------------------------------
# publish_new_filings -- happy path
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_publish_new_filings_calls_redis_publish_for_each_filing() -> None:
    """publish_new_filings must call redis.publish once per filing."""
    # Arrange
    redis = AsyncMock()
    filings = [
        _make_filing_schema(id=1, external_id="EXT-001"),
        _make_filing_schema(id=2, external_id="EXT-002"),
    ]

    # Act
    count = await publish_new_filings(redis, filings)

    # Assert
    assert count == 2
    assert redis.publish.call_count == 2


@pytest.mark.unit
async def test_publish_new_filings_uses_correct_channel_and_json_payload() -> None:
    """Each publish call must target FILINGS_NEW_CHANNEL with valid JSON."""
    # Arrange
    redis = AsyncMock()
    filing = _make_filing_schema(id=42, external_id="SEC-0001-12345678")

    # Act
    await publish_new_filings(redis, [filing])

    # Assert - channel is FILINGS_NEW_CHANNEL
    channel_arg = redis.publish.call_args[0][0]
    assert channel_arg == FILINGS_NEW_CHANNEL

    # Assert - payload is valid JSON with expected fields
    payload_arg = redis.publish.call_args[0][1]
    data = json.loads(payload_arg)
    assert data["id"] == 42
    assert data["external_id"] == "SEC-0001-12345678"
    assert data["source"] == "kap"


@pytest.mark.unit
async def test_publish_new_filings_returns_zero_when_list_is_empty() -> None:
    """publish_new_filings must return 0 and never call redis when list is empty."""
    # Arrange
    redis = AsyncMock()

    # Act
    count = await publish_new_filings(redis, [])

    # Assert
    assert count == 0
    redis.publish.assert_not_called()


# ---------------------------------------------------------------------------
# publish_new_filings -- failure isolation
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_publish_new_filings_continues_after_one_filing_publish_fails() -> None:
    """A redis.publish failure on one filing must not abort the remaining filings."""
    # Arrange
    redis = AsyncMock()
    # First call raises; second call succeeds.
    redis.publish.side_effect = [RuntimeError("connection refused"), None]
    filings = [
        _make_filing_schema(id=1, external_id="EXT-FAIL"),
        _make_filing_schema(id=2, external_id="EXT-OK"),
    ]

    # Act
    count = await publish_new_filings(redis, filings)

    # Assert - only the successful one counted
    assert count == 1
    assert redis.publish.call_count == 2


@pytest.mark.unit
async def test_publish_new_filings_logs_warning_on_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A publish failure must emit a 'filing_publish_failed' warning."""

    import app.services.stream_publisher as pub_module

    # Arrange
    redis = AsyncMock()
    redis.publish.side_effect = ConnectionError("redis down")
    filing = _make_filing_schema(id=99, external_id="EXT-ERR")

    captured_calls: list[dict[str, object]] = []
    original_warning = pub_module.logger.warning

    def _capture_warning(event: str, **kwargs: object) -> None:
        captured_calls.append({"event": event, **kwargs})
        original_warning(event, **kwargs)

    pub_module.logger.warning = _capture_warning  # type: ignore[method-assign]
    try:
        await publish_new_filings(redis, [filing])
    finally:
        pub_module.logger.warning = original_warning  # type: ignore[method-assign]

    # Assert - warning was emitted with required keys
    assert len(captured_calls) == 1
    w = captured_calls[0]
    assert w["event"] == "filing_publish_failed", (
        f"Expected filing_publish_failed, got {captured_calls}"
    )
    assert w["source"] == filing.source
    assert w["external_id"] == filing.external_id


# ---------------------------------------------------------------------------
# publish_new_filings_via_new_client -- client lifecycle and error swallowing
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_via_new_client_returns_zero_and_skips_client_when_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No filings means no Redis client is ever created."""
    import app.services.stream_publisher as pub_module

    create_mock = AsyncMock()
    monkeypatch.setattr(pub_module, "create_redis_client", create_mock)

    count = await publish_new_filings_via_new_client([], settings=SimpleNamespace())  # type: ignore[arg-type]

    assert count == 0
    create_mock.assert_not_called()


@pytest.mark.unit
async def test_via_new_client_creates_publishes_and_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Happy path: create client, publish all filings, then close it."""
    import app.services.stream_publisher as pub_module

    redis = AsyncMock()
    create_mock = AsyncMock(return_value=redis)
    close_mock = AsyncMock()
    monkeypatch.setattr(pub_module, "create_redis_client", create_mock)
    monkeypatch.setattr(pub_module, "close_redis_pool", close_mock)

    filings = [_make_filing_schema(id=1), _make_filing_schema(id=2)]
    count = await publish_new_filings_via_new_client(filings, settings=SimpleNamespace())  # type: ignore[arg-type]

    assert count == 2
    create_mock.assert_awaited_once()
    close_mock.assert_awaited_once_with(redis)


@pytest.mark.unit
async def test_via_new_client_swallows_connect_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failure to even create the client must not raise and returns 0."""
    import app.services.stream_publisher as pub_module

    create_mock = AsyncMock(side_effect=ConnectionError("redis down"))
    close_mock = AsyncMock()
    monkeypatch.setattr(pub_module, "create_redis_client", create_mock)
    monkeypatch.setattr(pub_module, "close_redis_pool", close_mock)

    count = await publish_new_filings_via_new_client(
        [_make_filing_schema(id=1)],
        settings=SimpleNamespace(),  # type: ignore[arg-type]
    )

    assert count == 0
    # Client was never created, so close must not be called.
    close_mock.assert_not_called()


# ---------------------------------------------------------------------------
# FILINGS_NEW_CHANNEL -- constant value
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_filings_new_channel_constant_value() -> None:
    """Channel name must match the agreed value used by all workers."""
    assert FILINGS_NEW_CHANNEL == "fineventa:filings:new"
