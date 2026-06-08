"""Configuration loaded from environment variables.

Required variables:
    FINEVENTA_BASE_URL   - Base URL of your FinEventa instance
    FINEVENTA_API_KEY    - FinEventa API key (bdt_live_...)
    OPENAI_API_KEY       - OpenAI API key for embeddings and chat completions

Optional variables:
    CHROMA_PATH          - Local path for the persistent Chroma DB (default: ./chroma_db)
    EMBEDDING_MODEL      - OpenAI embedding model name (default: text-embedding-3-small)
    CHAT_MODEL           - OpenAI chat model name (default: gpt-4o-mini)
    COLLECTION_NAME      - Chroma collection name (default: filings)

Load via: set -a; source .env; set +a
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

# Defaults
DEFAULT_API_URL = "http://localhost:8000"
DEFAULT_CHROMA_PATH = "./chroma_db"
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_CHAT_MODEL = "gpt-4o-mini"
DEFAULT_COLLECTION_NAME = "filings"


class MissingEnvError(RuntimeError):
    """Raised when one or more required environment variables are absent."""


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


def _optional(name: str, default: str) -> str:
    """Return the value of an optional environment variable, falling back to default."""
    value = os.environ.get(name, "").strip()
    return value if value else default


@dataclass(frozen=True)
class Config:
    """Validated runtime configuration for the RAG recipe."""

    fineventa_base_url: str
    fineventa_api_key: str
    openai_api_key: str
    chroma_path: str = field(default=DEFAULT_CHROMA_PATH)
    embedding_model: str = field(default=DEFAULT_EMBEDDING_MODEL)
    chat_model: str = field(default=DEFAULT_CHAT_MODEL)
    collection_name: str = field(default=DEFAULT_COLLECTION_NAME)


def load_config() -> Config:
    """Read and validate all environment variables.

    Raises MissingEnvError if any required variable is absent.
    The error message names the missing variable but never prints any secret value.
    """
    missing: list[str] = []
    values: dict[str, str] = {}

    for name in ("FINEVENTA_BASE_URL", "FINEVENTA_API_KEY", "OPENAI_API_KEY"):
        raw = os.environ.get(name, "").strip()
        if not raw:
            missing.append(name)
        else:
            values[name] = raw

    if missing:
        names = ", ".join(missing)
        raise MissingEnvError(
            f"Required environment variable(s) not set: {names}. "
            f"Set them before running: export <NAME>=<value>"
        )

    return Config(
        fineventa_base_url=values["FINEVENTA_BASE_URL"].rstrip("/"),
        fineventa_api_key=values["FINEVENTA_API_KEY"],
        openai_api_key=values["OPENAI_API_KEY"],
        chroma_path=_optional("CHROMA_PATH", DEFAULT_CHROMA_PATH),
        embedding_model=_optional("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL),
        chat_model=_optional("CHAT_MODEL", DEFAULT_CHAT_MODEL),
        collection_name=_optional("COLLECTION_NAME", DEFAULT_COLLECTION_NAME),
    )
