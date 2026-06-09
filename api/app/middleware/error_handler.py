"""Global exception handlers that emit the standard JSON error envelope.

The public API contract mandates the shape:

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

from typing import Any

import sentry_sdk
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.exceptions import BorsaDataError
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
    return JSONResponse(
        status_code=exc.http_status,
        content=_envelope(exc.code, exc.message),
        headers=exc.headers,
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


async def validation_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    """Convert Pydantic/FastAPI RequestValidationError into the standard error envelope."""
    assert isinstance(exc, RequestValidationError)
    errors = exc.errors()
    if errors:
        first = errors[0]
        field = ".".join(str(p) for p in first["loc"])
        msg = first["msg"]
    else:
        field = "unknown"
        msg = "Invalid request."
    logger.warning("validation_error", field=field, msg=msg)
    return JSONResponse(
        status_code=400,
        content=_envelope("invalid_request", f"Invalid request: {msg}", {"field": field}),
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach all exception handlers to a FastAPI instance."""
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(BorsaDataError, borsadata_error_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
