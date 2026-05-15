"""Unit tests for app.middleware.auth (require_api_key dependency).

All repositories are mocked via unittest.mock.AsyncMock; no DB connection
is required.  Each test covers exactly one observable behavior of the
dependency.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import Request

from app.exceptions import InvalidAPIKey
from app.middleware.auth import AuthContext, require_api_key
from app.utils.api_key_generation import KEY_PREFIX_LENGTH

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_VALID_PREFIX_LENGTH = KEY_PREFIX_LENGTH  # derived, not hardcoded
_VALID_FULL_KEY = "bdt_live_AAAAAAA_secret_part_goes_here"
_VALID_PREFIX = _VALID_FULL_KEY[:_VALID_PREFIX_LENGTH]  # "bdt_live_AAAAAAA"


def _make_request(headers: dict[str, str]) -> Request:
    """Construct a minimal Starlette Request from a header dict."""
    scope: dict[str, Any] = {
        "type": "http",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "state": {},
    }
    return Request(scope=scope)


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


def _make_subscription_mock(
    *,
    id: int = 10,
    status: str = "active",
    tier: str = "hobby",
) -> MagicMock:
    sub = MagicMock()
    sub.id = id
    sub.status = status
    sub.tier = tier
    return sub


async def _call(
    headers: dict[str, str],
    *,
    api_key_row: MagicMock | None = None,
    user_row: MagicMock | None = None,
    subscription_row: MagicMock | None = None,
    verify_result: bool = True,
    session_mock: AsyncMock | None = None,
) -> AuthContext:
    """Invoke require_api_key with patched repositories.

    Patches are applied in the correct import namespace (app.middleware.auth).
    The caller controls what each repository method returns per test.
    """
    request = _make_request(headers)
    if session_mock is None:
        session_mock = AsyncMock()

    with (
        patch("app.middleware.auth.ApiKeyRepository") as mock_api_key_repo_cls,
        patch("app.middleware.auth.UserRepository") as mock_user_repo_cls,
        patch("app.middleware.auth.SubscriptionRepository") as mock_sub_repo_cls,
        patch("app.middleware.auth.verify_api_key", return_value=verify_result),
    ):
        # Wire up repository instance methods.
        mock_api_key_repo_cls.return_value.get_by_prefix = AsyncMock(return_value=api_key_row)
        mock_api_key_repo_cls.return_value.update_last_used = AsyncMock(return_value=None)

        mock_user_repo_cls.return_value.get_by_id = AsyncMock(return_value=user_row)

        mock_sub_repo_cls.return_value.get_active_by_user = AsyncMock(return_value=subscription_row)

        return await require_api_key(request, session_mock)


# ---------------------------------------------------------------------------
# Header parsing
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_missing_authorization_header_raises_invalid_api_key() -> None:
    # Arrange
    headers: dict[str, str] = {}

    # Act / Assert
    with pytest.raises(InvalidAPIKey):
        await _call(headers)


@pytest.mark.unit
async def test_malformed_header_no_bearer_scheme_raises_invalid_api_key() -> None:
    # Arrange -- "Token <key>" is not RFC 6750 Bearer
    headers = {"authorization": f"Token {_VALID_FULL_KEY}"}

    # Act / Assert
    with pytest.raises(InvalidAPIKey):
        await _call(headers)


@pytest.mark.unit
async def test_lowercase_bearer_scheme_accepted() -> None:
    # Arrange -- RFC 6750 allows case-insensitive scheme; "bearer" must work
    api_key = _make_api_key_mock()
    user = _make_user_mock()
    sub = _make_subscription_mock()
    headers = {"authorization": f"bearer {_VALID_FULL_KEY}"}

    # Act -- must not raise
    ctx = await _call(headers, api_key_row=api_key, user_row=user, subscription_row=sub)

    # Assert
    assert ctx.key_prefix == _VALID_PREFIX


@pytest.mark.unit
async def test_empty_token_after_bearer_raises_invalid_api_key() -> None:
    # Arrange -- "Bearer " with trailing whitespace only
    headers = {"authorization": "Bearer   "}

    # Act / Assert
    with pytest.raises(InvalidAPIKey):
        await _call(headers)


# ---------------------------------------------------------------------------
# Format guard (avoids DB round-trip)
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_token_without_bdt_prefix_skips_db_lookup_and_raises() -> None:
    # Arrange -- valid length but wrong product prefix
    headers = {"authorization": "Bearer sk_live_AAAAAAAAAAAAAAAA_extra_stuff_here"}

    with (
        patch("app.middleware.auth.ApiKeyRepository") as mock_api_key_repo_cls,
        patch("app.middleware.auth.UserRepository"),
        patch("app.middleware.auth.SubscriptionRepository"),
        patch("app.middleware.auth.verify_api_key", return_value=True),
    ):
        mock_api_key_repo_cls.return_value.get_by_prefix = AsyncMock(return_value=None)

        # Act / Assert
        with pytest.raises(InvalidAPIKey):
            await require_api_key(_make_request(headers), AsyncMock())

        # DB must not have been consulted
        mock_api_key_repo_cls.return_value.get_by_prefix.assert_not_called()


@pytest.mark.unit
async def test_token_too_short_skips_db_lookup_and_raises() -> None:
    # Arrange -- starts with "bdt_" but is only 7 chars (< 16 required)
    short_key = "bdt_xxx"
    headers = {"authorization": f"Bearer {short_key}"}

    with (
        patch("app.middleware.auth.ApiKeyRepository") as mock_api_key_repo_cls,
        patch("app.middleware.auth.UserRepository"),
        patch("app.middleware.auth.SubscriptionRepository"),
        patch("app.middleware.auth.verify_api_key", return_value=True),
    ):
        mock_api_key_repo_cls.return_value.get_by_prefix = AsyncMock(return_value=None)

        # Act / Assert
        with pytest.raises(InvalidAPIKey):
            await require_api_key(_make_request(headers), AsyncMock())

        mock_api_key_repo_cls.return_value.get_by_prefix.assert_not_called()


# ---------------------------------------------------------------------------
# DB lookup failures
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_unknown_key_prefix_raises_invalid_api_key() -> None:
    # Arrange -- DB returns None (prefix not found or revoked/expired)
    headers = {"authorization": f"Bearer {_VALID_FULL_KEY}"}

    # Act / Assert
    with pytest.raises(InvalidAPIKey):
        await _call(headers, api_key_row=None)


@pytest.mark.unit
async def test_correct_prefix_wrong_secret_raises_invalid_api_key() -> None:
    # Arrange -- key found by prefix, but bcrypt verify fails
    api_key = _make_api_key_mock()
    headers = {"authorization": f"Bearer {_VALID_FULL_KEY}"}

    # Act / Assert
    with pytest.raises(InvalidAPIKey):
        await _call(headers, api_key_row=api_key, verify_result=False)


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_valid_key_attaches_auth_context_to_request_state() -> None:
    # Arrange
    api_key = _make_api_key_mock(id=42, key_prefix=_VALID_PREFIX, tier="hobby", user_id=7)
    user = _make_user_mock(id=7, email="alice@borsadata.io", status="active")
    sub = _make_subscription_mock(id=10, status="active", tier="hobby")
    headers = {"authorization": f"Bearer {_VALID_FULL_KEY}"}
    request = _make_request(headers)
    session_mock = AsyncMock()

    with (
        patch("app.middleware.auth.ApiKeyRepository") as mock_api_key_repo_cls,
        patch("app.middleware.auth.UserRepository") as mock_user_repo_cls,
        patch("app.middleware.auth.SubscriptionRepository") as mock_sub_repo_cls,
        patch("app.middleware.auth.verify_api_key", return_value=True),
    ):
        mock_api_key_repo_cls.return_value.get_by_prefix = AsyncMock(return_value=api_key)
        mock_api_key_repo_cls.return_value.update_last_used = AsyncMock(return_value=None)
        mock_user_repo_cls.return_value.get_by_id = AsyncMock(return_value=user)
        mock_sub_repo_cls.return_value.get_active_by_user = AsyncMock(return_value=sub)

        # Act
        ctx = await require_api_key(request, session_mock)

    # Assert -- all scalar fields must be correctly copied from ORM objects
    assert ctx.api_key_id == 42
    assert ctx.key_prefix == _VALID_PREFIX
    assert ctx.tier == "hobby"
    assert ctx.user_id == 7
    assert ctx.user_email == "alice@borsadata.io"
    assert ctx.user_status == "active"
    assert ctx.subscription_id == 10
    assert ctx.subscription_status == "active"
    assert ctx.subscription_tier == "hobby"
    # Must also be stored on request.state
    assert request.state.auth is ctx


@pytest.mark.unit
async def test_valid_key_without_active_subscription_attaches_none_for_subscription_fields() -> (
    None
):
    # Arrange -- subscription is None (free tier or lapsed); tier still comes from api_key
    api_key = _make_api_key_mock(tier="startup")
    user = _make_user_mock()
    headers = {"authorization": f"Bearer {_VALID_FULL_KEY}"}

    # Act
    ctx = await _call(
        headers,
        api_key_row=api_key,
        user_row=user,
        subscription_row=None,
    )

    # Assert
    assert ctx.subscription_id is None
    assert ctx.subscription_status is None
    assert ctx.subscription_tier is None
    # tier comes from the API key, not the (absent) subscription
    assert ctx.tier == "startup"


# ---------------------------------------------------------------------------
# User status checks
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_user_with_non_active_status_raises_invalid_api_key() -> None:
    # Arrange -- user account is disabled
    api_key = _make_api_key_mock()
    disabled_user = _make_user_mock(status="disabled")
    headers = {"authorization": f"Bearer {_VALID_FULL_KEY}"}

    # Act / Assert -- same 401 regardless of reason (no info leak)
    with pytest.raises(InvalidAPIKey):
        await _call(headers, api_key_row=api_key, user_row=disabled_user)


@pytest.mark.unit
async def test_user_not_found_raises_invalid_api_key() -> None:
    # Arrange -- api_key row exists but referenced user_id has no user row (data integrity gap)
    api_key = _make_api_key_mock()
    headers = {"authorization": f"Bearer {_VALID_FULL_KEY}"}

    # Act / Assert -- must surface the same 401 to avoid leaking whether the user row exists
    with pytest.raises(InvalidAPIKey):
        await _call(headers, api_key_row=api_key, user_row=None)


# ---------------------------------------------------------------------------
# Side effects
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_last_used_at_updated_and_session_committed_on_successful_auth() -> None:
    # Arrange
    api_key = _make_api_key_mock(id=55)
    user = _make_user_mock()
    sub = _make_subscription_mock()
    headers = {"authorization": f"Bearer {_VALID_FULL_KEY}"}
    request = _make_request(headers)
    session_mock = AsyncMock()

    with (
        patch("app.middleware.auth.ApiKeyRepository") as mock_api_key_repo_cls,
        patch("app.middleware.auth.UserRepository") as mock_user_repo_cls,
        patch("app.middleware.auth.SubscriptionRepository") as mock_sub_repo_cls,
        patch("app.middleware.auth.verify_api_key", return_value=True),
    ):
        api_key_repo_instance = mock_api_key_repo_cls.return_value
        api_key_repo_instance.get_by_prefix = AsyncMock(return_value=api_key)
        api_key_repo_instance.update_last_used = AsyncMock(return_value=None)
        mock_user_repo_cls.return_value.get_by_id = AsyncMock(return_value=user)
        mock_sub_repo_cls.return_value.get_active_by_user = AsyncMock(return_value=sub)

        # Act
        await require_api_key(request, session_mock)

    # Assert -- update_last_used called with the api_key's primary key
    api_key_repo_instance.update_last_used.assert_called_once_with(55)
    # session.commit() must be called exactly once to persist the timestamp
    session_mock.commit.assert_called_once()


# ---------------------------------------------------------------------------
# Token length cap (DoS guard)
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_token_exceeds_max_length_raises_invalid_api_key() -> None:
    """A token longer than _MAX_TOKEN_LENGTH must be rejected before hashing."""
    # Arrange: build a token that passes the format guard but exceeds the cap.
    # "bdt_live_" (9) + 200 "a"s = 209 chars, well above the 128-char limit.
    long_token = "bdt_live_" + "a" * 200
    headers = {"Authorization": f"Bearer {long_token}"}
    session_mock = AsyncMock()

    with (
        patch("app.middleware.auth.ApiKeyRepository") as mock_api_key_repo_cls,
        patch("app.middleware.auth.UserRepository"),
        patch("app.middleware.auth.SubscriptionRepository"),
        patch("app.middleware.auth.verify_api_key", return_value=True),
    ):
        mock_api_key_repo_cls.return_value.get_by_prefix = AsyncMock(return_value=None)

        # Act + Assert
        with pytest.raises(InvalidAPIKey):
            await require_api_key(_make_request(headers), session_mock)

        # DB lookup must NOT happen; token was rejected at the length cap.
        mock_api_key_repo_cls.return_value.get_by_prefix.assert_not_called()
