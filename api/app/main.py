"""FastAPI application entry point.

This module creates and configures the FastAPI app instance.
Business logic lives in routers/, services/, and workers/.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlparse

import sentry_sdk
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.core.redis import close_redis_pool, create_redis_client
from app.core.ws_manager import ConnectionManager
from app.middleware.error_handler import register_exception_handlers
from app.middleware.usage_tracking import UsageTrackingMiddleware
from app.routers import admin, ai, companies, filings, health, kap, stream, usage
from app.utils.logging import configure_logging, get_logger

settings = get_settings()

# Configure structured logging before anything else
configure_logging(
    json_logs=settings.APP_ENV != "development",
    log_level="DEBUG" if settings.DEBUG else "INFO",
)
logger = get_logger(__name__)

# Initialize Sentry early so it captures startup errors too
if settings.SENTRY_DSN:
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=settings.APP_ENV,
        traces_sample_rate=0.1,
    )
    logger.info("sentry_initialized", environment=settings.APP_ENV)


def _safe_redis_url(raw_url: str) -> str:
    """Strip credentials from a Redis URL before logging."""
    parsed = urlparse(raw_url)
    port = parsed.port or 6379
    path = parsed.path.lstrip("/")
    return f"{parsed.scheme}://{parsed.hostname}:{port}/{path}"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage app-scoped resources: Redis client and WebSocket manager."""
    _settings = get_settings()
    app.state.redis = await create_redis_client(_settings)
    logger.info("redis_pool_created", url=_safe_redis_url(_settings.REDIS_URL))

    ws_manager = ConnectionManager(max_queue_size=_settings.STREAM_MAX_QUEUE)
    app.state.ws_manager = ws_manager
    await ws_manager.start(app.state.redis)

    try:
        yield
    finally:
        await ws_manager.stop()
        await close_redis_pool(app.state.redis)
        logger.info("redis_pool_closed")


app = FastAPI(
    title="FinEventa API",
    description=(
        "Developer-first financial event API. Multi-source ingestion: KAP (BIST), "
        "SEC EDGAR (US), TCMB EVDS (TR macro), TUIK (TR statistics). "
        "Bilingual AI enrichment (TR/EN summary, sentiment, category). "
        "Bu API yatirim tavsiyesi vermez."
    ),
    version="0.4.0",
    docs_url="/docs" if settings.APP_ENV != "production" else None,
    redoc_url="/redoc" if settings.APP_ENV != "production" else None,
    lifespan=lifespan,
)

# CORS -- wildcard is forbidden in production (CLAUDE.md 6.5)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)
app.add_middleware(UsageTrackingMiddleware)

register_exception_handlers(app)

app.include_router(health.router)
app.include_router(admin.router)
app.include_router(ai.router, prefix="/v1")
app.include_router(companies.router, prefix="/v1")
app.include_router(filings.router, prefix="/v1")
app.include_router(kap.router, prefix="/v1")
app.include_router(stream.router, prefix="/v1")
app.include_router(usage.router, prefix="/v1")
