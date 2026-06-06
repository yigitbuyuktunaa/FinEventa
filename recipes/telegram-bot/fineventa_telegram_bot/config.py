"""Configuration loaded from environment variables.

Required variables:
    FINEVENTA_API_KEY       - FinEventa API key (bdt_live_...)
    TELEGRAM_BOT_TOKEN      - Token from @BotFather
    TELEGRAM_CHAT_ID        - Target chat/channel ID (e.g. -1001234567890)

Optional variables:
    FINEVENTA_API_URL       - Base URL of your FinEventa instance (default: http://localhost:8000)
    FILTER_SOURCE           - Only forward filings from this source (e.g. kap, sec)
    FILTER_TICKER           - Only forward filings for this ticker (e.g. AKBNK)

Load via: set -a; source .env; set +a
"""

from __future__ import annotations

import os
from dataclasses import dataclass

# Default points at a local FinEventa instance.
DEFAULT_API_URL = "http://localhost:8000"


class MissingEnvError(RuntimeError):
    """Raised when a required environment variable is absent."""


def _require(name: str) -> str:
    """Return the value of a required environment variable.

    Raises MissingEnvError naming the variable (never its value) when absent or empty.
    """
    value = os.environ.get(name, "").strip()
    if not value:
        raise MissingEnvError(
            f"Required environment variable '{name}' is not set. "
            f"Set it before running: export {name}=<value>"
        )
    return value


def _optional(name: str) -> str | None:
    """Return the value of an optional environment variable, or None when absent/empty."""
    value = os.environ.get(name, "").strip()
    return value if value else None


@dataclass(frozen=True)
class BotConfig:
    """Validated runtime configuration for the Telegram bot."""

    api_url: str
    api_key: str
    bot_token: str
    chat_id: str
    filter_source: str | None
    filter_ticker: str | None


def load_config() -> BotConfig:
    """Read and validate all environment variables.

    Raises MissingEnvError if any required variable is absent.
    The error message names the missing variable but never prints any secret value.
    """
    return BotConfig(
        api_url=os.environ.get("FINEVENTA_API_URL", DEFAULT_API_URL).rstrip("/"),
        api_key=_require("FINEVENTA_API_KEY"),
        bot_token=_require("TELEGRAM_BOT_TOKEN"),
        chat_id=_require("TELEGRAM_CHAT_ID"),
        filter_source=_optional("FILTER_SOURCE"),
        filter_ticker=_optional("FILTER_TICKER"),
    )
