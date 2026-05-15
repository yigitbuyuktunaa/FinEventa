"""Integration tests for the auth middleware end-to-end flow.

These tests use a real PostgreSQL test database (seeded via fixtures) and hit
the FastAPI test app over httpx's ASGI transport.  They verify that
require_api_key integrates correctly with the repositories, the error handler,
and the HTTP layer.

Tests are marked @pytest.mark.integration and are skipped automatically when
the test database is unreachable (handled by the db_session fixture in
tests/conftest.py).

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey  # noqa: F401 -- used as type in fixture signature
from app.db.repositories.api_keys import ApiKeyRepository

# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_valid_key_returns_200_with_auth_context(
    async_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
) -> None:
    # Arrange
    full_key, api_key = seeded_api_key

    # Act
    response = await async_client.get(
        "/__test/protected",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert body["tier"] == "hobby"
    assert body["key_prefix"] == api_key.key_prefix
    assert isinstance(body["user_id"], int)
    assert body["user_id"] > 0


# ---------------------------------------------------------------------------
# Revoked / expired key
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_revoked_key_returns_401(
    async_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
) -> None:
    # Arrange -- revoke the seeded key directly in the DB
    full_key, api_key = seeded_api_key
    repo = ApiKeyRepository(db_session)
    await repo.revoke(api_key.id)
    await db_session.commit()

    # Act
    response = await async_client.get(
        "/__test/protected",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 401
    error = response.json()["error"]
    assert error["code"] == "invalid_api_key"


@pytest.mark.integration
async def test_expired_key_returns_401(
    async_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
) -> None:
    # Arrange -- backdate expires_at to one day ago
    full_key, api_key = seeded_api_key
    api_key.expires_at = datetime.now(UTC) - timedelta(days=1)
    await db_session.flush()
    await db_session.commit()

    # Act
    response = await async_client.get(
        "/__test/protected",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 401
    error = response.json()["error"]
    assert error["code"] == "invalid_api_key"


# ---------------------------------------------------------------------------
# last_used_at persistence
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_last_used_at_persisted_after_authenticated_request(
    async_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
) -> None:
    # Arrange
    full_key, api_key = seeded_api_key
    assert api_key.last_used_at is None, "last_used_at should be null before first request"

    # Act
    response = await async_client.get(
        "/__test/protected",
        headers={"Authorization": f"Bearer {full_key}"},
    )
    assert response.status_code == 200

    # Assert -- expire identity map so the next read hits the DB, not the cache.
    # Capture the PK before expiry; accessing an expired attribute would trigger
    # a sync lazy-load which raises MissingGreenlet in an async context.
    api_key_id = api_key.id
    # expire_all() is synchronous on AsyncSession; no await needed.
    db_session.expire_all()
    repo = ApiKeyRepository(db_session)
    refreshed = await repo.get_by_id(api_key_id)
    assert refreshed is not None

    assert refreshed.last_used_at is not None
    # The stamped value must be a real UTC timestamp recently in the past, not
    # a session-timezone-shifted artifact.  Compare against a fresh aware
    # window with a generous tolerance for clock skew between the test process
    # and the DB server.
    now = datetime.now(UTC)
    assert refreshed.last_used_at.tzinfo is not None, (
        "last_used_at must be timezone-aware (TIMESTAMPTZ column)"
    )
    delta = abs((now - refreshed.last_used_at).total_seconds())
    assert delta < 60, f"last_used_at drift too large: {delta}s"


# ---------------------------------------------------------------------------
# Suspended / disabled user
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_disabled_user_returns_401(
    async_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
) -> None:
    # Arrange -- mark the user as disabled
    from app.db.repositories.users import UserRepository

    full_key, api_key = seeded_api_key
    user_repo = UserRepository(db_session)
    user = await user_repo.get_by_id(api_key.user_id)
    assert user is not None
    user.status = "disabled"
    await db_session.flush()
    await db_session.commit()

    # Act
    response = await async_client.get(
        "/__test/protected",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 401
    error = response.json()["error"]
    assert error["code"] == "invalid_api_key"
