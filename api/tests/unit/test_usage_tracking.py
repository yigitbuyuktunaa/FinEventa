"""Unit tests for usage tracking helper behavior."""

from typing import Any

import pytest
from fastapi import Request

from app.middleware.usage_tracking import _route_template, _tokens_consumed


def _request_with_state(route_path: str | None = None) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/v1/concrete/path",
        "headers": [],
        "state": {},
    }
    if route_path is not None:
        scope["route"] = type("RouteStub", (), {"path": route_path})()
    return Request(scope)


@pytest.mark.unit
def test_route_template_returns_matched_route_path_when_available() -> None:
    # Arrange
    request = _request_with_state("/v1/kap/notifications/{notification_id}")

    # Act / Assert
    assert _route_template(request) == "/v1/kap/notifications/{notification_id}"


@pytest.mark.unit
def test_route_template_falls_back_to_concrete_path_when_route_missing() -> None:
    # Arrange
    request = _request_with_state()

    # Act / Assert
    assert _route_template(request) == "/v1/concrete/path"


@pytest.mark.unit
def test_tokens_consumed_returns_non_negative_integer_when_set() -> None:
    # Arrange
    request = _request_with_state()
    request.state.tokens_consumed = 42

    # Act / Assert
    assert _tokens_consumed(request) == 42


@pytest.mark.unit
def test_tokens_consumed_returns_none_for_invalid_values() -> None:
    # Arrange
    request = _request_with_state()
    request.state.tokens_consumed = -1

    # Act / Assert
    assert _tokens_consumed(request) is None
