"""Async run loop: consume the FinEventa filing stream and post to Telegram.

Design decisions:
- AuthError propagates immediately with a clear log message (but without the key).
- Telegram send failures are caught, logged, and skipped - one bad message
  does not kill the stream loop.
- The loop itself does not implement reconnect logic; that lives in the SDK's
  stream() method which already handles exponential backoff.
"""

from __future__ import annotations

import logging

from fineventa import AsyncFineventaClient, AuthError

from fineventa_telegram_bot.config import BotConfig
from fineventa_telegram_bot.format import format_filing
from fineventa_telegram_bot.telegram import TelegramSendError, send_message

logger = logging.getLogger(__name__)


async def run(cfg: BotConfig) -> None:
    """Connect to FinEventa, stream filings, and post each one to Telegram.

    Propagates AuthError when the API key is rejected (caller should log
    "check FINEVENTA_API_KEY" and exit). Any transient Telegram send failure
    is logged and skipped so the stream loop continues.
    """
    logger.info(
        "Starting FinEventa Telegram bot",
        extra={
            "api_url": cfg.api_url,
            "chat_id": cfg.chat_id,
            "filter_source": cfg.filter_source,
            "filter_ticker": cfg.filter_ticker,
        },
    )

    try:
        await _stream_loop(cfg)
    except AuthError:
        # Do not log the key - just name the variable the user must fix.
        logger.error(
            "Authentication failed. Check FINEVENTA_API_KEY and restart.",
        )
        raise


async def _stream_loop(cfg: BotConfig) -> None:
    """Inner loop: open the WebSocket stream and forward each filing."""
    async with AsyncFineventaClient(
        api_url=cfg.api_url,
        api_key=cfg.api_key,
    ) as client:
        async for filing in client.filings.stream(
            source=cfg.filter_source,
            ticker=cfg.filter_ticker,
        ):
            text = format_filing(filing)
            await _forward(cfg.bot_token, cfg.chat_id, text, filing_id=filing.id)


async def _forward(
    token: str,
    chat_id: str,
    text: str,
    *,
    filing_id: int,
) -> None:
    """Send a single message to Telegram, swallowing transient send errors."""
    try:
        await send_message(token, chat_id, text)
        logger.info("Filing forwarded to Telegram", extra={"filing_id": filing_id})
    except TelegramSendError as exc:
        # Log the error description (which does not contain the token) and
        # continue - the stream should not die because of one failed delivery.
        logger.warning(
            "Failed to send filing to Telegram - skipping",
            extra={"filing_id": filing_id, "error": str(exc)},
        )
