"""Entry point: fineventa-telegram-bot.

Reads config from environment, configures structured logging, then runs
the async bot loop.
"""

from __future__ import annotations

import asyncio
import logging
import sys

from fineventa import AuthError

from fineventa_telegram_bot.bot import run
from fineventa_telegram_bot.config import MissingEnvError, load_config

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    stream=sys.stdout,
)

# httpx logs every request line at INFO, including the full URL. The Telegram
# Bot API URL embeds the bot token, so leaving httpx at INFO would leak the
# token into stdout. Raise its level to WARNING so request URLs are never logged.
logging.getLogger("httpx").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Read config and start the bot. Exit with a non-zero code on fatal errors."""
    try:
        cfg = load_config()
    except MissingEnvError as exc:
        # exc.args[0] names the missing variable but never its value.
        logger.error("Configuration error: %s", exc.args[0])
        sys.exit(1)

    try:
        asyncio.run(run(cfg))
    except AuthError:
        # bot.run() already logged the actionable message.
        sys.exit(1)
    except KeyboardInterrupt:
        logger.info("Interrupted by user. Shutting down.")
        sys.exit(0)


if __name__ == "__main__":
    main()
