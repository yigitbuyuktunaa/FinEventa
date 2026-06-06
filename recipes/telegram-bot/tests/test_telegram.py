"""Unit tests for fineventa_telegram_bot.telegram.

All tests are network-free. httpx is mocked via respx so no real HTTP
requests leave the process. The bot token is never asserted to appear in
any log output or exception message produced by our code.
"""

from __future__ import annotations

import json
import logging

import httpx
import pytest
import respx

from fineventa_telegram_bot.telegram import TelegramSendError, send_message

_TOKEN = "1234567890:AAFakeTokenForTestingOnly"
_CHAT_ID = "-1001234567890"
_TEXT = "Hello, <b>world</b>"
_ENDPOINT = f"https://api.telegram.org/bot{_TOKEN}/sendMessage"

# Our package logger - scopes log capture away from httpx internals.
_OUR_LOGGER = "fineventa_telegram_bot"

_OK_RESPONSE = httpx.Response(200, json={"ok": True, "result": {}})


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_send_message_posts_to_correct_url() -> None:
    """send_message must POST to the correct Telegram endpoint."""
    with respx.MockRouter(assert_all_called=False) as router:
        router.post(_ENDPOINT).mock(return_value=_OK_RESPONSE)

        async with httpx.AsyncClient() as http:
            await send_message(_TOKEN, _CHAT_ID, _TEXT, http=http)

        assert router.calls.call_count == 1
        request = router.calls.last.request
        assert request.method == "POST"
        assert _TOKEN in str(request.url)


@pytest.mark.unit
async def test_send_message_payload_has_required_fields() -> None:
    """The JSON payload must contain chat_id, text, and parse_mode=HTML."""
    with respx.MockRouter(assert_all_called=False) as router:
        router.post(_ENDPOINT).mock(return_value=_OK_RESPONSE)

        async with httpx.AsyncClient() as http:
            await send_message(_TOKEN, _CHAT_ID, _TEXT, http=http)

        request = router.calls.last.request
        body: dict[str, object] = json.loads(request.content)

    assert body["chat_id"] == _CHAT_ID
    assert body["text"] == _TEXT
    assert body["parse_mode"] == "HTML"
    assert "disable_web_page_preview" in body


@pytest.mark.unit
async def test_send_message_raises_on_non_2xx() -> None:
    """A non-2xx Telegram response must raise TelegramSendError."""
    error_response = httpx.Response(
        400,
        json={"ok": False, "description": "Bad Request: chat not found"},
    )
    with respx.MockRouter(assert_all_called=False) as router:
        router.post(_ENDPOINT).mock(return_value=error_response)

        async with httpx.AsyncClient() as http:
            with pytest.raises(TelegramSendError) as exc_info:
                await send_message(_TOKEN, _CHAT_ID, _TEXT, http=http)

    error_msg = str(exc_info.value)
    assert "400" in error_msg
    assert "chat not found" in error_msg


@pytest.mark.unit
async def test_send_message_token_not_in_exception_message() -> None:
    """The bot token must never appear in any raised TelegramSendError message."""
    error_response = httpx.Response(
        403,
        json={"ok": False, "description": "Forbidden: bot was blocked by the user"},
    )
    with respx.MockRouter(assert_all_called=False) as router:
        router.post(_ENDPOINT).mock(return_value=error_response)

        async with httpx.AsyncClient() as http:
            with pytest.raises(TelegramSendError) as exc_info:
                await send_message(_TOKEN, _CHAT_ID, _TEXT, http=http)

    # The full token must not leak into the TelegramSendError message.
    assert _TOKEN not in str(exc_info.value)


@pytest.mark.unit
async def test_send_message_token_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    """The bot token must not appear in log records produced by our own code.

    httpx itself may log the request URL (which contains the token). We scope
    caplog to the fineventa_telegram_bot logger so third-party library records
    are not checked - the requirement is that OUR code does not emit the token.
    """
    with (
        caplog.at_level(logging.DEBUG, logger=_OUR_LOGGER),
        respx.MockRouter(assert_all_called=False) as router,
    ):
        router.post(_ENDPOINT).mock(return_value=_OK_RESPONSE)

        async with httpx.AsyncClient() as http:
            await send_message(_TOKEN, _CHAT_ID, _TEXT, http=http)

    our_records = [r for r in caplog.records if r.name.startswith(_OUR_LOGGER)]
    for record in our_records:
        assert _TOKEN not in record.getMessage()


@pytest.mark.unit
async def test_send_message_succeeds_without_injected_client() -> None:
    """send_message must also work when no http client is injected (uses its own)."""
    with respx.mock:
        respx.post(_ENDPOINT).mock(return_value=_OK_RESPONSE)
        await send_message(_TOKEN, _CHAT_ID, _TEXT)
