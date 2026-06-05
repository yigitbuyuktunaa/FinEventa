"""Unit tests for app.cli (bootstrap admin CLI).

All DB interactions are mocked; no real database connection is required.
capsys is used for stdout/stderr capture because the CLI's contract IS its
printed output -- this is the correct tool for CLI testing (unlike structlog
spy which is for log assertions).

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.cli import _build_parser, _dispatch

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _run(argv: list[str]) -> object:
    """Parse argv and return the awaitable dispatch coroutine.

    Tests are async (asyncio_mode=auto) so they await this directly.
    We do NOT call main() because main() calls asyncio.run(), which cannot
    be called from an already-running event loop (pytest-asyncio's loop).
    Instead, tests call: exit_code = await _run(["create-key", ...])
    """
    args = _build_parser().parse_args(argv)
    return _dispatch(args)


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


def _make_user_mock(*, id: int = 1, email: str = "admin@localhost") -> MagicMock:
    user = MagicMock()
    user.id = id
    user.email = email
    return user


def _make_api_key_mock(
    *,
    id: int = 10,
    key_prefix: str = "bdt_live_xxxxxxx",
    key_hash: str = "$2b$12$fakehashvalue",
    name: str = "default",
    tier: str = "pro",
    status: str = "active",
    created_at: object = None,
) -> MagicMock:
    key = MagicMock()
    key.id = id
    key.key_prefix = key_prefix
    key.key_hash = key_hash
    key.name = name
    key.tier = tier
    key.status = status
    key.user_id = 1
    from datetime import datetime

    key.created_at = created_at or datetime(2026, 1, 1, 12, 0)
    return key


def _make_session_factory_patch(
    *,
    user: MagicMock | None = None,
    create_user_result: MagicMock | None = None,
    api_key_result: MagicMock | None = None,
    list_rows: list[tuple[MagicMock, str]] | None = None,
) -> tuple[AsyncMock, AsyncMock, AsyncMock]:
    """Build mock session, user_repo, and api_key_repo.

    Returns (session_mock, user_repo_mock, api_key_repo_mock).
    """
    session_mock = AsyncMock()
    session_mock.commit = AsyncMock()

    user_repo_mock = AsyncMock()
    user_repo_mock.get_by_email = AsyncMock(return_value=user)
    user_repo_mock.create = AsyncMock(return_value=create_user_result)

    api_key_repo_mock = AsyncMock()
    api_key_repo_mock.create = AsyncMock(return_value=api_key_result)

    # For list-keys: session.execute returns something with .all()
    if list_rows is not None:
        result_mock = MagicMock()
        result_mock.all.return_value = list_rows
        session_mock.execute = AsyncMock(return_value=result_mock)

    return session_mock, user_repo_mock, api_key_repo_mock


# ---------------------------------------------------------------------------
# Test 1: create-key generates a valid key format
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_create_key_generates_valid_key_format(capsys: pytest.CaptureFixture[str]) -> None:
    """create-key must print a key that starts with bdt_live_ and store only the hash."""
    # Arrange
    user_mock = _make_user_mock()
    api_key_mock = _make_api_key_mock()
    session_mock, user_repo_mock, api_key_repo_mock = _make_session_factory_patch(
        user=user_mock,
        api_key_result=api_key_mock,
    )

    @asynccontextmanager
    async def _fake_factory() -> AsyncGenerator[AsyncMock, None]:
        yield session_mock

    captured_key_hash: list[str] = []

    async def _record_create(**kwargs: object) -> MagicMock:
        captured_key_hash.append(str(kwargs.get("key_hash", "")))
        return api_key_mock

    api_key_repo_mock.create = AsyncMock(side_effect=_record_create)

    with (
        patch("app.cli.AsyncSessionFactory", _fake_factory),
        patch("app.cli.UserRepository", return_value=user_repo_mock),
        patch("app.cli.ApiKeyRepository", return_value=api_key_repo_mock),
    ):
        exit_code = await _run(["create-key", "--email", "admin@localhost", "--tier", "pro"])

    captured = capsys.readouterr()

    # Assert exit code
    assert exit_code == 0

    # Assert the plaintext key in stdout starts with the correct product prefix
    assert "bdt_live_" in captured.out

    # Assert the value stored is a bcrypt hash, not plaintext
    assert len(captured_key_hash) == 1
    assert captured_key_hash[0].startswith("$2b$")


# ---------------------------------------------------------------------------
# Test 2: create-key rejects an invalid tier
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_create_key_rejects_invalid_tier(capsys: pytest.CaptureFixture[str]) -> None:
    """--tier nonsense must exit with code 1 without calling ApiKeyRepository.create."""
    # Arrange
    user_mock = _make_user_mock()
    api_key_mock = _make_api_key_mock()
    session_mock, user_repo_mock, api_key_repo_mock = _make_session_factory_patch(
        user=user_mock,
        api_key_result=api_key_mock,
    )

    @asynccontextmanager
    async def _fake_factory() -> AsyncGenerator[AsyncMock, None]:
        yield session_mock

    with (
        patch("app.cli.AsyncSessionFactory", _fake_factory),
        patch("app.cli.UserRepository", return_value=user_repo_mock),
        patch("app.cli.ApiKeyRepository", return_value=api_key_repo_mock),
    ):
        exit_code = await _run(["create-key", "--tier", "nonsense"])

    # Assert
    assert exit_code == 1
    api_key_repo_mock.create.assert_not_called()
    captured = capsys.readouterr()
    assert "nonsense" in captured.err


# ---------------------------------------------------------------------------
# Test 3: plaintext only in stdout, not persisted
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_create_key_plaintext_only_in_stdout_not_persisted(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The value passed to ApiKeyRepository.create must be a bcrypt hash.

    Specifically:
    - key_hash arg starts with '$2b$'
    - key_prefix is exactly 16 chars
    - the plaintext key printed to stdout does NOT equal the stored key_hash
    """
    # Arrange
    user_mock = _make_user_mock()
    api_key_mock = _make_api_key_mock()
    session_mock, user_repo_mock, api_key_repo_mock = _make_session_factory_patch(
        user=user_mock,
        api_key_result=api_key_mock,
    )

    stored_kwargs: dict[str, object] = {}

    async def _capture_create(**kwargs: object) -> MagicMock:
        stored_kwargs.update(kwargs)
        return api_key_mock

    api_key_repo_mock.create = AsyncMock(side_effect=_capture_create)

    @asynccontextmanager
    async def _fake_factory() -> AsyncGenerator[AsyncMock, None]:
        yield session_mock

    with (
        patch("app.cli.AsyncSessionFactory", _fake_factory),
        patch("app.cli.UserRepository", return_value=user_repo_mock),
        patch("app.cli.ApiKeyRepository", return_value=api_key_repo_mock),
    ):
        exit_code = await _run(["create-key"])

    assert exit_code == 0

    stored_hash = str(stored_kwargs.get("key_hash", ""))
    stored_prefix = str(stored_kwargs.get("key_prefix", ""))

    # key_hash in DB must be a bcrypt hash
    assert stored_hash.startswith("$2b$"), f"expected bcrypt hash, got: {stored_hash!r}"

    # key_prefix must be exactly 16 chars (matches ApiKey.key_prefix column width)
    assert len(stored_prefix) == 16, f"expected 16-char prefix, got len={len(stored_prefix)}"

    # The plaintext key printed to stdout must not equal the stored hash
    captured = capsys.readouterr()
    assert stored_hash not in captured.out


# ---------------------------------------------------------------------------
# Test 4: list-keys never prints the bcrypt hash
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_list_keys_never_prints_hash(capsys: pytest.CaptureFixture[str]) -> None:
    """list-keys output must not contain any bcrypt hash strings."""
    # Arrange
    bcrypt_hash = "$2b$12$realHashValueHereThatShouldNeverAppear"
    key_mock = _make_api_key_mock(key_hash=bcrypt_hash)
    user_email = "admin@localhost"

    rows = [(key_mock, user_email)]

    session_mock, user_repo_mock, api_key_repo_mock = _make_session_factory_patch(
        list_rows=rows,
    )

    @asynccontextmanager
    async def _fake_factory() -> AsyncGenerator[AsyncMock, None]:
        yield session_mock

    with patch("app.cli.AsyncSessionFactory", _fake_factory):
        exit_code = await _run(["list-keys"])

    captured = capsys.readouterr()

    assert exit_code == 0
    # The bcrypt hash must never appear in stdout
    assert bcrypt_hash not in captured.out


# ---------------------------------------------------------------------------
# Test 5: create-key reuses existing user when email already exists
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_create_key_reuses_existing_user_when_email_exists(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """If get_by_email returns a user, UserRepository.create must NOT be called."""
    # Arrange -- get_by_email returns an existing user
    existing_user = _make_user_mock(id=99, email="existing@example.com")
    api_key_mock = _make_api_key_mock()
    session_mock, user_repo_mock, api_key_repo_mock = _make_session_factory_patch(
        user=existing_user,  # non-None means user already exists
        api_key_result=api_key_mock,
    )

    @asynccontextmanager
    async def _fake_factory() -> AsyncGenerator[AsyncMock, None]:
        yield session_mock

    with (
        patch("app.cli.AsyncSessionFactory", _fake_factory),
        patch("app.cli.UserRepository", return_value=user_repo_mock),
        patch("app.cli.ApiKeyRepository", return_value=api_key_repo_mock),
    ):
        exit_code = await _run(["create-key", "--email", "existing@example.com"])

    # Assert
    assert exit_code == 0
    # get_by_email was called once
    user_repo_mock.get_by_email.assert_called_once_with("existing@example.com")
    # create was NOT called because the user already existed
    user_repo_mock.create.assert_not_called()
    # The API key was still created for the existing user
    api_key_repo_mock.create.assert_called_once()
