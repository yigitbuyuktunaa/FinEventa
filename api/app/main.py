"""FastAPI application entry point.

This module creates and configures the FastAPI app instance.
Business logic lives in routers/, services/, and workers/.
"""

from __future__ import annotations

import sentry_sdk
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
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

app = FastAPI(
    title="BorsaData API",
    description=(
        "BIST KAP notification feed with AI enrichment and financial analysis. "
        "Bu API yatirm tavsiyesi vermez."
    ),
    version="0.1.0",
    docs_url="/docs" if settings.APP_ENV != "production" else None,
    redoc_url="/redoc" if settings.APP_ENV != "production" else None,
)

# CORS -- wildcard is forbidden in production (CLAUDE.md 6.5)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

# TODO(backend-dev): register routers here once implemented
# from app.routers import health, kap, companies, financials, auth, usage
# app.include_router(health.router)
# app.include_router(kap.router, prefix="/v1")
# ...

# TODO(backend-dev): register error handler middleware
# from app.middleware.error_handler import add_exception_handlers
# add_exception_handlers(app)


@app.get("/v1/health", tags=["health"])
async def health_check() -> dict[str, str]:
    """Basic liveness probe.

    Returns HTTP 200 as long as the process is running.
    Does NOT check DB or Redis connectivity (use /v1/health/ready for that).
    """
    return {"status": "ok", "version": "0.1.0", "env": settings.APP_ENV}
