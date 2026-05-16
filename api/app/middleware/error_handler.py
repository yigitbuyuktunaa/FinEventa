"""Global exception handlers that emit the standard JSON error envelope.

CLAUDE.md 5.1 mandates the shape:

    {
      "error": {
        "code": "not_found",
        "message": "...",
        "details": { ... }   # optional
      }
    }

Two handlers are installed:
  - BorsaDataError -> structured response, http_status from the exception
  - Exception (catch-all) -> 500, code="internal_error", message scrubbed
    so internal stack traces never leak to API clients. Sentry still
    receives the full exception via sentry_sdk.capture_exception().
"""

from __future__ import annotations

from typing import Any

import sentry_sdk
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.exceptions import BorsaDataError, RateLimitExceeded
from app.utils.logging import get_logger

logger = get_logger(__name__)


def _envelope(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    return body


async def borsadata_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, BorsaDataError)
    logger.warning(
        "domain_error",
        code=exc.code,
        http_status=exc.http_status,
        message=exc.message,
    )
    headers: dict[str, str] | None = None
    if isinstance(exc, RateLimitExceeded) and exc.retry_after is not None:
        headers = {"Retry-After": str(exc.retry_after)}
    return JSONResponse(
        status_code=exc.http_status,
        content=_envelope(exc.code, exc.message),
        headers=headers,
    )


async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    sentry_sdk.capture_exception(exc)
    logger.error(
        "unhandled_exception",
        exc_class=type(exc).__name__,
        exc_message=str(exc),
        exc_info=True,
    )
    return JSONResponse(
        status_code=500,
        content=_envelope("internal_error", "An internal error occurred."),
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach the two handlers to a FastAPI instance."""
    app.add_exception_handler(BorsaDataError, borsadata_error_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
