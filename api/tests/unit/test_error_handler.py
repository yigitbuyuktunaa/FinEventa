"""Unit tests for the error handler middleware."""

import json

import pytest
from fastapi.exceptions import RequestValidationError

from app.exceptions import (
    ConflictError,
    FinEventaError,
    InvalidAPIKey,
    NotFoundError,
    RateLimitExceeded,
    ValidationError,
)
from app.middleware.error_handler import (
    _envelope,
    fineventa_error_handler,
    unhandled_exception_handler,
    validation_error_handler,
)


def _decode(response_body: bytes) -> dict[str, object]:
    return json.loads(response_body.decode())


@pytest.mark.unit
def test_envelope_returns_minimal_shape_when_details_omitted() -> None:
    body = _envelope("not_found", "missing")

    assert body == {"error": {"code": "not_found", "message": "missing"}}


@pytest.mark.unit
def test_envelope_includes_details_when_provided() -> None:
    body = _envelope("invalid_request", "bad field", {"field": "ticker"})

    assert body == {
        "error": {
            "code": "invalid_request",
            "message": "bad field",
            "details": {"field": "ticker"},
        }
    }


@pytest.mark.unit
@pytest.mark.parametrize(
    ("exc", "expected_status", "expected_code"),
    [
        (NotFoundError("missing"), 404, "not_found"),
        (RateLimitExceeded("slow down"), 429, "rate_limit_exceeded"),
        (InvalidAPIKey("bad key"), 401, "invalid_api_key"),
        (ConflictError("dup"), 409, "conflict"),
        (ValidationError("bad payload"), 400, "invalid_request"),
        (FinEventaError("generic"), 500, "internal_error"),
    ],
)
async def test_fineventa_error_handler_maps_each_subclass_to_its_http_status(
    exc: FinEventaError, expected_status: int, expected_code: str
) -> None:
    response = await fineventa_error_handler(None, exc)  # type: ignore[arg-type]

    assert response.status_code == expected_status
    body = _decode(response.body)
    assert body == {"error": {"code": expected_code, "message": exc.message}}


@pytest.mark.unit
async def test_unhandled_exception_handler_returns_generic_500_envelope() -> None:
    response = await unhandled_exception_handler(None, RuntimeError("internal detail"))  # type: ignore[arg-type]

    assert response.status_code == 500
    body = _decode(response.body)
    assert body == {"error": {"code": "internal_error", "message": "An internal error occurred."}}
    # The internal exception message must NOT leak into the response body.
    assert "internal detail" not in response.body.decode()


# ---------------------------------------------------------------------------
# RequestValidationError handler (Sprint 1 read endpoints)
# ---------------------------------------------------------------------------


def _make_request_validation_error(errors: list[dict[str, object]]) -> RequestValidationError:
    """Build a RequestValidationError from a list of raw pydantic error dicts.

    FastAPI wraps pydantic errors in RequestValidationError before passing them
    to the exception handler.  We construct the wrapper directly so the unit
    test does not need a running ASGI app or a real HTTP request.
    """
    return RequestValidationError(errors=errors)  # type: ignore[arg-type]


@pytest.mark.unit
async def test_validation_error_handler_returns_400_envelope_with_field_details() -> None:
    # Arrange -- simulate a single query-param validation failure
    exc = _make_request_validation_error(
        [
            {
                "loc": ("query", "search"),
                "msg": "String should have at least 2 characters",
                "type": "string_too_short",
            }
        ]
    )

    # Act
    response = await validation_error_handler(None, exc)  # type: ignore[arg-type]

    # Assert
    assert response.status_code == 400
    body = _decode(response.body)
    assert body["error"]["code"] == "invalid_request"
    assert "Invalid request:" in body["error"]["message"]
    assert body["error"]["details"]["field"] == "query.search"


@pytest.mark.unit
async def test_validation_error_handler_joins_full_loc_path_with_dots_for_nested_body() -> None:
    # Arrange -- nested body field: body -> notification -> ticker
    exc = _make_request_validation_error(
        [
            {
                "loc": ("body", "notification", "ticker"),
                "msg": "Field required",
                "type": "missing",
            }
        ]
    )

    # Act
    response = await validation_error_handler(None, exc)  # type: ignore[arg-type]

    # Assert
    assert response.status_code == 400
    body = _decode(response.body)
    assert body["error"]["details"]["field"] == "body.notification.ticker"


@pytest.mark.unit
async def test_validation_error_handler_returns_unknown_field_when_errors_empty() -> None:
    # Arrange -- RequestValidationError with no errors list (degenerate case)
    exc = _make_request_validation_error([])

    # Act
    response = await validation_error_handler(None, exc)  # type: ignore[arg-type]

    # Assert
    assert response.status_code == 400
    body = _decode(response.body)
    assert body["error"]["code"] == "invalid_request"
    assert body["error"]["details"]["field"] == "unknown"
