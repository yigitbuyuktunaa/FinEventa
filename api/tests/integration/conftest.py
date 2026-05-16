"""Integration-level fixtures for auth middleware tests.

Provides:
  - seeded_api_key: inserts a User + active Subscription + ApiKey into the
    test DB and returns (plain_full_key, api_key_row).
  - seeded_free_api_key: same but tier="free" (10/min, 1000/month).
  - test_app: a minimal FastAPI app with one protected endpoint and the
    production error handlers registered; get_session is overridden to use
    the same db_session as the test fixture.
  - rate_limited_test_app: extends test_app with a /__test/rate_limited
    endpoint that depends on require_rate_limit, and wires app.state.redis.
  - async_client: an httpx.AsyncClient wired to test_app via ASGI transport.
  - rate_limited_client: an httpx.AsyncClient wired to rate_limited_test_app.

The db_session fixture (function scope, fresh schema per test) is inherited
from tests/conftest.py.  All fixtures here that depend on db_session are
also function-scoped.
"""

import os
from collections.abc import AsyncGenerator, AsyncIterator

import pytest
import pytest_asyncio
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey
from app.db.repositories.api_keys import ApiKeyRepository
from app.db.repositories.subscriptions import SubscriptionRepository
from app.db.repositories.users import UserRepository
from app.db.session import get_session
from app.middleware.auth import AuthContext, require_api_key
from app.middleware.error_handler import register_exception_handlers
from app.middleware.rate_limit import require_rate_limit
from app.utils.api_key_generation import generate_api_key
from app.utils.security import hash_api_key

# A syntactically valid bcrypt hash (cost 4) used as the user's hashed password.
# Never used to verify a password; it just satisfies the NOT NULL constraint.
_FAKE_PASSWORD_HASH = "$2b$04$TOdKFViOlOlADUBv.itYb.F5uaVnnj4vwUPxrqNBo//yebvzFHosi"

_DEFAULT_REDIS_URL = "redis://localhost:6379/0"


@pytest_asyncio.fixture
async def seeded_api_key(db_session: AsyncSession) -> tuple[str, ApiKey]:
    """Seed a User + active Subscription + ApiKey (tier=hobby).

    Returns (plain_full_key, api_key_row).  The plain key is what a client
    would send in the Authorization header.  The api_key_row gives the test
    access to the database primary key and prefix for assertions.

    The session is committed inside this fixture so that require_api_key (which
    uses the same session via dependency override) sees the committed rows.
    """
    user_repo = UserRepository(db_session)
    user = await user_repo.create(
        email="testuser@borsadata.io",
        hashed_password=_FAKE_PASSWORD_HASH,
    )

    sub_repo = SubscriptionRepository(db_session)
    await sub_repo.create(user_id=user.id, tier="hobby", status="active")

    full_key, prefix = generate_api_key(env="test")
    api_key_repo = ApiKeyRepository(db_session)
    api_key = await api_key_repo.create(
        user_id=user.id,
        key_prefix=prefix,
        key_hash=hash_api_key(full_key),
        name="Integration Test Key",
        tier="hobby",
        expires_at=None,
    )
    await db_session.commit()

    return full_key, api_key


@pytest_asyncio.fixture
async def seeded_free_api_key(db_session: AsyncSession) -> tuple[str, ApiKey]:
    """Seed a User + active Subscription + ApiKey (tier=free, 10/min, 1000/month).

    Used by rate limit integration tests that need to reach the minute limit
    with a small number of requests.
    """
    user_repo = UserRepository(db_session)
    user = await user_repo.create(
        email="freeuser@borsadata.io",
        hashed_password=_FAKE_PASSWORD_HASH,
    )

    sub_repo = SubscriptionRepository(db_session)
    await sub_repo.create(user_id=user.id, tier="free", status="active")

    full_key, prefix = generate_api_key(env="test")
    api_key_repo = ApiKeyRepository(db_session)
    api_key = await api_key_repo.create(
        user_id=user.id,
        key_prefix=prefix,
        key_hash=hash_api_key(full_key),
        name="Free Integration Test Key",
        tier="free",
        expires_at=None,
    )
    await db_session.commit()

    return full_key, api_key


@pytest_asyncio.fixture
async def test_app(db_session: AsyncSession) -> AsyncGenerator[FastAPI, None]:
    """Return a FastAPI app with a single protected endpoint for auth tests.

    The get_session dependency is overridden to inject the same db_session
    used by the test, ensuring that seeded rows are visible to require_api_key
    without a separate DB connection.

    dependency_overrides is cleared in a finally block so that scope promotion
    cannot leak overrides into subsequent tests.

    The error handlers from production code are registered so that
    InvalidAPIKey -> 401 JSON conversion works identically to the real app.
    """
    app = FastAPI()
    register_exception_handlers(app)

    async def _override_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_session] = _override_session

    @app.get("/__test/protected")
    async def protected(ctx: AuthContext = Depends(require_api_key)) -> dict[str, object]:
        return {
            "user_id": ctx.user_id,
            "tier": ctx.tier,
            "key_prefix": ctx.key_prefix,
        }

    try:
        yield app
    finally:
        app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def real_redis() -> AsyncIterator[Redis]:
    """Yield a real Redis client for integration tests.

    Skips the test automatically when Redis is unreachable so that unit tests
    can run without a local Redis instance (CI always has one).

    Rate limit keys (rl:*) are flushed after each test so that auto-increment
    api_key_id collisions across tests do not carry stale window state forward.
    """
    redis_url = os.environ.get("REDIS_URL", _DEFAULT_REDIS_URL)
    client: Redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        await client.ping()
    except Exception as exc:
        await client.aclose()
        pytest.skip(f"Redis unavailable ({exc}); requires a running Redis for integration tests")
        return

    yield client

    # Clean up rate limit keys so subsequent tests start with a clean window.
    # The test DB drops+recreates schema per test, making api_key_id restart at 1;
    # without this flush, window state from one test bleeds into the next.
    # scan_iter is used instead of keys() to avoid blocking Redis on large keyspaces.
    keys_to_delete = [key async for key in client.scan_iter("rl:*")]
    if keys_to_delete:
        await client.delete(*keys_to_delete)

    await client.aclose()


@pytest_asyncio.fixture
async def rate_limited_test_app(
    db_session: AsyncSession,
    real_redis: Redis,
) -> AsyncGenerator[FastAPI, None]:
    """FastAPI app with a /__test/rate_limited endpoint that enforces rate limits.

    app.state.redis is set to the real_redis fixture client so that
    get_redis (which reads request.app.state.redis) resolves correctly.

    The session override and error handlers mirror the test_app fixture.
    dependency_overrides is always cleared on teardown.
    """
    app = FastAPI()
    register_exception_handlers(app)

    # Provide the real Redis client through app.state so get_redis works.
    app.state.redis = real_redis

    async def _override_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_session] = _override_session

    @app.get("/__test/rate_limited")
    async def rate_limited(
        ctx: AuthContext = Depends(require_rate_limit),
    ) -> dict[str, object]:
        return {"user_id": ctx.user_id, "tier": ctx.tier}

    try:
        yield app
    finally:
        app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def async_client(test_app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Yield an httpx.AsyncClient bound to test_app via ASGI transport."""
    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://test",
    ) as client:
        yield client


@pytest_asyncio.fixture
async def rate_limited_client(
    rate_limited_test_app: FastAPI,
) -> AsyncIterator[AsyncClient]:
    """Yield an httpx.AsyncClient bound to rate_limited_test_app via ASGI transport."""
    async with AsyncClient(
        transport=ASGITransport(app=rate_limited_test_app),
        base_url="http://test",
    ) as client:
        yield client
