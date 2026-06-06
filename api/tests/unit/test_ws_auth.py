"""Unit tests for authenticate_token and authenticate_websocket.

Tests the refactored auth functions added in Sprint 4E-2.  All repositories
are mocked; no DB connection is required.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import WebSocket

from app.exceptions import InvalidAPIKey
from app.middleware.auth import (
    AuthContext,
    authenticate_token,
    authenticate_websocket,
    require_api_key,
)
from app.utils.api_key_generation import KEY_PREFIX_LENGTH

# ---------------------------------------------------------------------------
# Helpers (mirror test_auth_dependency.py)
# ---------------------------------------------------------------------------

_VALID_PREFIX_LENGTH = KEY_PREFIX_LENGTH
_VALID_FULL_KEY = "bdt_live_AAAAAAA_secret_part_goes_here"
_VALID_PREFIX = _VALID_FULL_KEY[:_VALID_PREFIX_LENGTH]


def _make_api_key_mock(
    *,
    key_prefix: str = _VALID_PREFIX,
    key_hash: str = "$2b$12$fakehash",
    user_id: int = 1,
    tier: str = "hobby",
    id: int = 42,
) -> MagicMock:
    api_key = MagicMock()
    api_key.id = id
    api_key.key_prefix = key_prefix
    api_key.key_hash = key_hash
    api_key.user_id = user_id
    api_key.tier = tier
    return api_key


def _make_user_mock(
    *,
    id: int = 1,
    email: str = "user@borsadata.io",
    status: str = "active",
) -> MagicMock:
    user = MagicMock()
    user.id = id
    user.email = email
    user.status = status
    return user


async def _call_authenticate_token(
    token: str | None,
    *,
    api_key_row: MagicMock | None = None,
    user_row: MagicMock | None = None,
    verify_result: bool = True,
    session_mock: AsyncMock | None = None,
) -> AuthContext:
    if session_mock is None:
        session_mock = AsyncMock()

    with (
        patch("app.middleware.auth.ApiKeyRepository") as mock_api_key_repo_cls,
        patch("app.middleware.auth.UserRepository") as mock_user_repo_cls,
        patch("app.middleware.auth.verify_api_key", return_value=verify_result),
    ):
        mock_api_key_repo_cls.return_value.get_by_prefix = AsyncMock(return_value=api_key_row)
        mock_api_key_repo_cls.return_value.update_last_used = AsyncMock(return_value=None)
        mock_user_repo_cls.return_value.get_by_id = AsyncMock(return_value=user_row)

        return await authenticate_token(token, session_mock)


def _make_ws_mock(
    auth_header: str | None = None,
    api_key_param: str | None = None,
) -> MagicMock:
    """Construct a minimal WebSocket mock with configurable headers and query params."""
    ws = MagicMock(spec=WebSocket)
    ws.headers = MagicMock()
    ws.headers.get = MagicMock(return_value=auth_header)
    ws.query_params = {"api_key": api_key_param} if api_key_param else {}
    return ws


# ---------------------------------------------------------------------------
# authenticate_token -- valid token
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_authenticate_token_returns_auth_context_on_valid_token() -> None:
    # Arrange
    api_key = _make_api_key_mock(id=10, tier="hobby", user_id=5)
    user = _make_user_mock(id=5, email="alice@example.com", status="active")

    # Act
    ctx = await _call_authenticate_token(_VALID_FULL_KEY, api_key_row=api_key, user_row=user)

    # Assert
    assert ctx.api_key_id == 10
    assert ctx.tier == "hobby"
    assert ctx.user_id == 5
    assert ctx.user_email == "alice@example.com"
    assert ctx.user_status == "active"
    assert ctx.key_prefix == _VALID_PREFIX


@pytest.mark.unit
async def test_authenticate_token_raises_when_token_is_none() -> None:
    with pytest.raises(InvalidAPIKey):
        await _call_authenticate_token(None)


@pytest.mark.unit
async def test_authenticate_token_raises_when_token_too_long() -> None:
    long_token = "bdt_live_" + "x" * 200
    with pytest.raises(InvalidAPIKey):
        await _call_authenticate_token(long_token)


@pytest.mark.unit
async def test_authenticate_token_raises_when_wrong_prefix() -> None:
    with pytest.raises(InvalidAPIKey):
        await _call_authenticate_token("sk_live_wrong_prefix_token_here_12345")


@pytest.mark.unit
async def test_authenticate_token_raises_when_key_not_found_in_db() -> None:
    with pytest.raises(InvalidAPIKey):
        await _call_authenticate_token(_VALID_FULL_KEY, api_key_row=None)


@pytest.mark.unit
async def test_authenticate_token_raises_when_hash_verification_fails() -> None:
    api_key = _make_api_key_mock()
    with pytest.raises(InvalidAPIKey):
        await _call_authenticate_token(_VALID_FULL_KEY, api_key_row=api_key, verify_result=False)


@pytest.mark.unit
async def test_authenticate_token_raises_when_user_not_found() -> None:
    api_key = _make_api_key_mock()
    with pytest.raises(InvalidAPIKey):
        await _call_authenticate_token(_VALID_FULL_KEY, api_key_row=api_key, user_row=None)


@pytest.mark.unit
async def test_authenticate_token_raises_when_user_is_suspended() -> None:
    api_key = _make_api_key_mock()
    suspended_user = _make_user_mock(status="suspended")
    with pytest.raises(InvalidAPIKey):
        await _call_authenticate_token(
            _VALID_FULL_KEY, api_key_row=api_key, user_row=suspended_user
        )


# ---------------------------------------------------------------------------
# require_api_key -- HTTP layer unchanged after refactor
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_require_api_key_sets_auth_on_request_state_after_refactor() -> None:
    """After extracting authenticate_token, require_api_key must still set request.state.auth."""
    from fastapi import Request

    scope: dict[str, Any] = {
        "type": "http",
        "headers": [(b"authorization", f"Bearer {_VALID_FULL_KEY}".encode())],
        "state": {},
    }
    request = Request(scope=scope)
    session_mock = AsyncMock()

    api_key = _make_api_key_mock(id=7)
    user = _make_user_mock(id=1)

    with (
        patch("app.middleware.auth.ApiKeyRepository") as mock_api_key_repo_cls,
        patch("app.middleware.auth.UserRepository") as mock_user_repo_cls,
        patch("app.middleware.auth.verify_api_key", return_value=True),
    ):
        mock_api_key_repo_cls.return_value.get_by_prefix = AsyncMock(return_value=api_key)
        mock_api_key_repo_cls.return_value.update_last_used = AsyncMock(return_value=None)
        mock_user_repo_cls.return_value.get_by_id = AsyncMock(return_value=user)

        ctx = await require_api_key(request, session_mock)

    assert ctx.api_key_id == 7
    assert request.state.auth is ctx


# ---------------------------------------------------------------------------
# authenticate_websocket -- header path
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_authenticate_websocket_returns_auth_context_from_bearer_header() -> None:
    # Arrange
    ws = _make_ws_mock(auth_header=f"Bearer {_VALID_FULL_KEY}")
    session_mock = AsyncMock()
    api_key = _make_api_key_mock()
    user = _make_user_mock()

    with (
        patch("app.middleware.auth.ApiKeyRepository") as mock_api_key_repo_cls,
        patch("app.middleware.auth.UserRepository") as mock_user_repo_cls,
        patch("app.middleware.auth.verify_api_key", return_value=True),
    ):
        mock_api_key_repo_cls.return_value.get_by_prefix = AsyncMock(return_value=api_key)
        mock_api_key_repo_cls.return_value.update_last_used = AsyncMock(return_value=None)
        mock_user_repo_cls.return_value.get_by_id = AsyncMock(return_value=user)

        # Act
        ctx = await authenticate_websocket(ws, session_mock)

    # Assert
    assert ctx is not None
    assert ctx.key_prefix == _VALID_PREFIX


@pytest.mark.unit
async def test_authenticate_websocket_returns_none_when_no_token_provided() -> None:
    # Arrange -- no header, no query param
    ws = _make_ws_mock(auth_header=None, api_key_param=None)
    session_mock = AsyncMock()

    # Act
    ctx = await authenticate_websocket(ws, session_mock)

    # Assert -- caller should close the socket
    assert ctx is None


@pytest.mark.unit
async def test_authenticate_websocket_returns_none_when_key_is_invalid() -> None:
    # Arrange -- header present but wrong key
    ws = _make_ws_mock(auth_header="Bearer invalid_key_xyz")
    session_mock = AsyncMock()

    # Act
    ctx = await authenticate_websocket(ws, session_mock)

    # Assert
    assert ctx is None


# ---------------------------------------------------------------------------
# authenticate_websocket -- query-param fallback
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_authenticate_websocket_uses_query_param_when_no_header() -> None:
    """Browser clients cannot set WS headers; ?api_key= must work as fallback."""
    # Arrange -- no Authorization header; api_key in query params
    ws = _make_ws_mock(auth_header=None, api_key_param=_VALID_FULL_KEY)
    session_mock = AsyncMock()
    api_key = _make_api_key_mock()
    user = _make_user_mock()

    with (
        patch("app.middleware.auth.ApiKeyRepository") as mock_api_key_repo_cls,
        patch("app.middleware.auth.UserRepository") as mock_user_repo_cls,
        patch("app.middleware.auth.verify_api_key", return_value=True),
    ):
        mock_api_key_repo_cls.return_value.get_by_prefix = AsyncMock(return_value=api_key)
        mock_api_key_repo_cls.return_value.update_last_used = AsyncMock(return_value=None)
        mock_user_repo_cls.return_value.get_by_id = AsyncMock(return_value=user)

        # Act
        ctx = await authenticate_websocket(ws, session_mock)

    # Assert -- authenticated via query param
    assert ctx is not None
    assert ctx.key_prefix == _VALID_PREFIX


@pytest.mark.unit
async def test_authenticate_websocket_header_takes_precedence_over_query_param() -> None:
    """When both header and query param are present, the header is used."""
    # Arrange -- valid header, garbage query param
    ws = _make_ws_mock(
        auth_header=f"Bearer {_VALID_FULL_KEY}",
        api_key_param="garbage_key_should_be_ignored",
    )
    session_mock = AsyncMock()
    api_key = _make_api_key_mock()
    user = _make_user_mock()

    with (
        patch("app.middleware.auth.ApiKeyRepository") as mock_api_key_repo_cls,
        patch("app.middleware.auth.UserRepository") as mock_user_repo_cls,
        patch("app.middleware.auth.verify_api_key", return_value=True),
    ):
        mock_api_key_repo_cls.return_value.get_by_prefix = AsyncMock(return_value=api_key)
        mock_api_key_repo_cls.return_value.update_last_used = AsyncMock(return_value=None)
        mock_user_repo_cls.return_value.get_by_id = AsyncMock(return_value=user)

        # Act
        ctx = await authenticate_websocket(ws, session_mock)

    assert ctx is not None
    assert ctx.key_prefix == _VALID_PREFIX
