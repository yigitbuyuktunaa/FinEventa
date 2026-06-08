"""Application configuration via Pydantic Settings.

All settings are read from environment variables (or a .env file in development).
No secrets are hardcoded here.  Production secrets live in Railway's secret manager.
"""

import json
from datetime import time
from functools import lru_cache
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration object.  Instantiate once and reuse via get_settings()."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # ------------------------------------------------------------------
    # Database
    # ------------------------------------------------------------------
    DATABASE_URL: str = Field(
        ...,
        description="Async PostgreSQL DSN. Example: postgresql+asyncpg://user:pass@host/db",
    )
    DATABASE_URL_SYNC: str | None = Field(
        default=None,
        description=(
            "Sync PostgreSQL DSN used by Alembic migrations only. "
            "Example: postgresql+psycopg2://user:pass@host/db"
        ),
    )

    # ------------------------------------------------------------------
    # Redis
    # ------------------------------------------------------------------
    REDIS_URL: str = Field(
        ...,
        description="Redis DSN. Example: redis://localhost:6379/0",
    )
    REDIS_MAX_CONNECTIONS: int = Field(
        default=20,
        description=(
            "Maximum connections in the Redis connection pool. "
            "Override with REDIS_MAX_CONNECTIONS env var."
        ),
    )

    # ------------------------------------------------------------------
    # AI providers
    # ------------------------------------------------------------------
    ANTHROPIC_API_KEY: str | None = Field(
        default=None,
        description="Anthropic API key. Required in production for AI enrichment.",
    )
    AI_PRIMARY_MODEL: str = Field(
        default="claude-haiku-4-5-20251001",
        description=(
            "Anthropic model identifier used as the primary enrichment model. "
            "Must be a key in app.utils.costs.MODEL_PRICING_PER_MTOK so the "
            "cost calculator can price its responses."
        ),
    )
    AI_FAILOVER_MODEL: str = Field(
        default="claude-sonnet-4-6",
        description=(
            "Anthropic model used as failover when the primary model call fails. "
            "Must be registered in MODEL_PRICING_PER_MTOK."
        ),
    )

    # ------------------------------------------------------------------
    # Email
    # ------------------------------------------------------------------
    RESEND_API_KEY: str | None = Field(
        default=None,
        description="Resend API key for transactional email.",
    )

    # ------------------------------------------------------------------
    # App
    # ------------------------------------------------------------------
    APP_ENV: str = Field(
        default="development",
        description="One of: development, staging, production.",
    )
    APP_SECRET_KEY: str = Field(
        ...,
        description="Secret key used for signing tokens. Generate with: secrets.token_hex(32)",
    )
    DEBUG: bool = Field(
        default=False,
        description="Enable debug mode. Must be False in production.",
    )
    INTERNAL_ADMIN_TOKEN: str | None = Field(
        default=None,
        description=(
            "Bearer token for /internal/* endpoints. When unset, internal "
            "endpoints return 404 to avoid exposing their existence."
        ),
    )

    # ------------------------------------------------------------------
    # CORS
    # ------------------------------------------------------------------
    CORS_ALLOWED_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default=["http://localhost:3000", "http://localhost:5173"],
        description=(
            "Comma-separated list of allowed CORS origins. "
            "Set to production domains only in non-development environments."
        ),
    )

    @field_validator("CORS_ALLOWED_ORIGINS", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                return json.loads(stripped)
            return [origin.strip() for origin in stripped.split(",") if origin.strip()]
        return value

    # ------------------------------------------------------------------
    # Monitoring
    # ------------------------------------------------------------------
    SENTRY_DSN: str | None = Field(
        default=None,
        description="Sentry DSN for error tracking. Leave empty to disable.",
    )

    # ------------------------------------------------------------------
    # Validators
    # ------------------------------------------------------------------

    @model_validator(mode="after")
    def _validate_redis_tls_in_production(self) -> "Settings":
        if self.APP_ENV == "production" and not self.REDIS_URL.startswith("rediss://"):
            raise ValueError("REDIS_URL must use TLS in production (rediss:// scheme required)")
        return self

    @model_validator(mode="after")
    def _validate_ai_primary_model_registered(self) -> "Settings":
        from app.utils.costs import MODEL_PRICING_PER_MTOK

        if self.AI_PRIMARY_MODEL not in MODEL_PRICING_PER_MTOK:
            raise ValueError(
                f"AI_PRIMARY_MODEL '{self.AI_PRIMARY_MODEL}' is not registered in "
                "MODEL_PRICING_PER_MTOK. Add pricing in app/utils/costs.py first."
            )
        return self

    @model_validator(mode="after")
    def _validate_ai_failover_model_registered(self) -> "Settings":
        from app.utils.costs import MODEL_PRICING_PER_MTOK

        if self.AI_FAILOVER_MODEL not in MODEL_PRICING_PER_MTOK:
            raise ValueError(
                f"AI_FAILOVER_MODEL '{self.AI_FAILOVER_MODEL}' is not registered in "
                "MODEL_PRICING_PER_MTOK. Add pricing in app/utils/costs.py first."
            )
        return self

    @model_validator(mode="after")
    def _validate_internal_admin_token_entropy(self) -> "Settings":
        # Only enforced in production. Lower envs may use short tokens for
        # convenience; production must use a high-entropy secret to keep
        # the timing-safe comparison meaningful at scale.
        if (
            self.APP_ENV == "production"
            and self.INTERNAL_ADMIN_TOKEN is not None
            and len(self.INTERNAL_ADMIN_TOKEN) < 32
        ):
            raise ValueError(
                "INTERNAL_ADMIN_TOKEN must be at least 32 characters in production. "
                'Generate with: python -c "import secrets; print(secrets.token_urlsafe(32))"'
            )
        return self

    # ------------------------------------------------------------------
    # WebSocket streaming (Sprint 4E-2)
    # ------------------------------------------------------------------
    STREAM_HEARTBEAT_SECONDS: int = Field(
        default=30,
        gt=0,
        description=(
            "How many seconds of queue inactivity trigger a heartbeat frame. "
            "Keeps proxies from closing idle WebSocket connections."
        ),
    )
    STREAM_MAX_QUEUE: int = Field(
        default=100,
        gt=0,
        description=(
            "Maximum pending messages per WebSocket connection queue. "
            "Excess messages are dropped and logged as stream_client_queue_full."
        ),
    )
    STREAM_MAX_CONNECTIONS: int = Field(
        default=1000,
        gt=0,
        description=(
            "Maximum concurrent WebSocket stream connections per API process. "
            "New connections beyond this are rejected with close code 1008 to "
            "bound memory and per-event fan-out cost."
        ),
    )

    # ------------------------------------------------------------------
    # KAP Scraper
    # ------------------------------------------------------------------
    KAP_FIXTURE_MODE: bool = Field(
        default=False,
        description=(
            "When True, the scraper reads from tests/fixtures/ instead of "
            "hitting the live KAP website. Set KAP_FIXTURE_MODE=1 in CI."
        ),
    )
    KAP_SCRAPER_INTERVAL_SECONDS: int = Field(
        default=30,
        description="Polling interval for the scraper worker (seconds).",
    )

    # ------------------------------------------------------------------
    # Source Adapters (Sprint 3)
    # ------------------------------------------------------------------
    KAP_SCRAPING_ENABLED: bool = Field(
        default=False,
        description=(
            "Master enable flag for the KAP source adapter. Default False per "
            "Sprint 3 risk note: MKK licensing required for commercial use. "
            "KAP_FIXTURE_MODE=True auto-enables this (test/CI backward compat) "
            "with a visible warning log."
        ),
    )
    SEC_EDGAR_ENABLED: bool = Field(
        default=False,
        description="Reserved for Sprint 3 PR-6 (SEC EDGAR 8-K adapter).",
    )
    TCMB_EVDS_ENABLED: bool = Field(
        default=False,
        description="Reserved for Sprint 3 PR-7 (TCMB EVDS macro indicator adapter).",
    )
    TUIK_ENABLED: bool = Field(
        default=False,
        description="Reserved for Sprint 3 PR-8 (TUIK statistical bulletin placeholder).",
    )
    SEC_USER_AGENT: str | None = Field(
        default=None,
        description=(
            "Required by SEC EDGAR. Format: 'AppName contact@email.com'. "
            "Without a valid User-Agent, SEC will rate-limit or ban requests. "
            "Production validator enforces non-empty when SEC_EDGAR_ENABLED=true "
            "and APP_ENV=production."
        ),
    )
    TCMB_EVDS_API_KEY: str | None = Field(
        default=None,
        description=(
            "TCMB EVDS API key. Register at https://evds2.tcmb.gov.tr. "
            "Required when TCMB_EVDS_ENABLED=true in production. Never logged."
        ),
    )
    TCMB_EVDS_LOOKBACK_DAYS: int = Field(
        default=7,
        gt=0,
        le=365,
        description=(
            "Days back to query each TCMB series per beat run. "
            "Default 7 gives revision-catch overlap for weekly indicators. "
            "Bounded 1-365 to prevent runaway lookback windows."
        ),
    )

    @model_validator(mode="after")
    def _validate_sec_user_agent_in_production(self) -> "Settings":
        if self.APP_ENV == "production" and self.SEC_EDGAR_ENABLED and not self.SEC_USER_AGENT:
            raise ValueError(
                "SEC_USER_AGENT is required when SEC_EDGAR_ENABLED=true in production. "
                "Format: 'AppName contact@email.com'. "
                "Set this in Railway's secret manager as SEC_USER_AGENT."
            )
        return self

    @model_validator(mode="after")
    def _validate_tcmb_evds_api_key_in_production(self) -> "Settings":
        if self.APP_ENV == "production" and self.TCMB_EVDS_ENABLED and not self.TCMB_EVDS_API_KEY:
            raise ValueError(
                "TCMB_EVDS_API_KEY is required when TCMB_EVDS_ENABLED=true in production. "
                "Register at https://evds2.tcmb.gov.tr and set the key in Railway's secret manager."
            )
        return self

    # ------------------------------------------------------------------
    # AI extraction (Sprint 5-5b)
    # ------------------------------------------------------------------
    EXTRACTION_ENABLED: bool = Field(
        default=True,
        description=(
            "When False, the AI extraction worker skips all extraction logic and writes "
            "no filing_extractions row. Filings remain eligible for a later backfill once "
            "re-enabled. Set EXTRACTION_ENABLED=0 to pause extraction without losing data."
        ),
    )
    EXTRACTION_EVIDENCE_MAX_CHARS: int = Field(
        default=240,
        gt=0,
        description=(
            "Maximum characters kept for each evidence snippet before persisting to DB. "
            "Longer verbatim quotes are truncated to this length to bound storage cost."
        ),
    )

    # ------------------------------------------------------------------
    # Filing market-reaction computation (Sprint 5-6b)
    # ------------------------------------------------------------------
    REACTION_BENCHMARK: str = Field(
        default="SPY",
        description=(
            "Benchmark ticker used for market-adjusted abnormal return computation. "
            "SPY (S&P 500 ETF) is the default for SEC EDGAR (US) filings."
        ),
    )
    REACTION_AFTER_CLOSE_CUTOFF_ET: time = Field(
        default=time(16, 0),
        description=(
            "ET wall-clock cutoff for the after-close rule. Filings published at or "
            "after this time are attributed to the NEXT calendar day. Default 16:00 "
            "matches the NYSE regular-session close. Accepts HH:MM string from env."
        ),
    )
    REACTION_MIN_TRADING_DAYS: int = Field(
        default=2,
        gt=0,
        description=(
            "Minimum calendar days a filing must be in the past before the reaction "
            "worker attempts computation. Ensures t+1 price exists. Default 2."
        ),
    )
    REACTION_PRICE_BUFFER_DAYS: int = Field(
        default=15,
        gt=0,
        description=(
            "Calendar days added around the event date when downloading prices. "
            "Mirrored from fineventa-eval PRICE_BUFFER_DAYS=15 to ensure t-1 and "
            "t+1 exist even near weekends/holidays at the window edges."
        ),
    )

    @field_validator("REACTION_AFTER_CLOSE_CUTOFF_ET", mode="before")
    @classmethod
    def _parse_cutoff_et(cls, value: object) -> object:
        """Accept 'HH:MM' strings from environment variables."""
        if isinstance(value, str):
            parts = value.strip().split(":")
            if len(parts) == 2:  # noqa: PLR2004
                return time(int(parts[0]), int(parts[1]))
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance.

    Cached so FastAPI dependency injection does not re-parse env vars on every
    request. Tests that need to override settings should call
    `get_settings.cache_clear()` after monkeypatching the environment.

    Usage in FastAPI dependency injection:
        from app.config import get_settings
        from typing import Annotated
        from fastapi import Depends

        SettingsDep = Annotated[Settings, Depends(get_settings)]
    """
    return Settings()  # type: ignore[call-arg]
