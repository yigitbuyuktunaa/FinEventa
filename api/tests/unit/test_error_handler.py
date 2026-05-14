"""Unit tests for the error handler middleware."""

import json

import pytest

from app.exceptions import (
    BorsaDataError,
    ConflictError,
    InvalidAPIKey,
    NotFoundError,
    RateLimitExceeded,
    ValidationError,
)
from app.middleware.error_handler import (
    _envelope,
    borsadata_error_handler,
    unhandled_exception_handler,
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
        (BorsaDataError("generic"), 500, "internal_error"),
    ],
)
async def test_borsadata_error_handler_maps_each_subclass_to_its_http_status(
    exc: BorsaDataError, expected_status: int, expected_code: str
) -> None:
    response = await borsadata_error_handler(None, exc)  # type: ignore[arg-type]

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
