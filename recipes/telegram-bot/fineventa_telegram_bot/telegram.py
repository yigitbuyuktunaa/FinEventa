"""Thin async wrapper around the Telegram Bot API sendMessage endpoint.

Only the subset of the API needed for push-only delivery is implemented here.
No command framework, no polling, no persistence.
"""

from __future__ import annotations

import httpx

# Base URL pattern uses {token} in the path so it is never logged as a URL string.
_TELEGRAM_API_BASE = "https://api.telegram.org"

# Telegram HTML is the only parse_mode we use - it is safer than MarkdownV2
# because its escaping rules are simpler and well-defined.
_PARSE_MODE = "HTML"


class TelegramSendError(RuntimeError):
    """Raised when Telegram returns a non-2xx status.

    The error message contains the HTTP status code and the Telegram error
    description, but never the bot token.
    """


async def send_message(
    token: str,
    chat_id: str,
    text: str,
    *,
    http: httpx.AsyncClient | None = None,
) -> None:
    """Post a text message to a Telegram chat using the Bot API.

    Args:
        token:   Bot token from @BotFather. Never logged or included in error messages.
        chat_id: Target chat or channel ID (e.g. "-1001234567890" or "@channelusername").
        text:    Message body. Must be valid Telegram HTML (parse_mode=HTML).
        http:    Optional pre-built httpx.AsyncClient for testing. When None a
                 temporary client is created and closed after the call.

    Raises:
        TelegramSendError: When Telegram returns a non-2xx response.
    """
    # Build the endpoint path locally so the full URL (including token) is
    # never constructed as a loggable string at the call site.
    endpoint = f"{_TELEGRAM_API_BASE}/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": _PARSE_MODE,
        "disable_web_page_preview": False,
    }

    if http is not None:
        await _post(http, endpoint, payload)
    else:
        async with httpx.AsyncClient() as client:
            await _post(client, endpoint, payload)


async def _post(
    client: httpx.AsyncClient,
    endpoint: str,
    payload: dict[str, object],
) -> None:
    """Execute the POST and raise TelegramSendError on failure.

    Separated from send_message so that the token never appears in any
    raised exception or log line produced inside this function.
    """
    response = await client.post(endpoint, json=payload)
    if not response.is_success:
        # Extract Telegram's human-readable description without echoing the token.
        description = _extract_description(response)
        raise TelegramSendError(f"Telegram API returned HTTP {response.status_code}: {description}")


def _extract_description(response: httpx.Response) -> str:
    """Return the 'description' field from a Telegram error response body."""
    try:
        body: object = response.json()
        if isinstance(body, dict):
            desc = body.get("description")
            if isinstance(desc, str):
                return desc
    except Exception:  # noqa: BLE001
        pass
    return "(no description)"
