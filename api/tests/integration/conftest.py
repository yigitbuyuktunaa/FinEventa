"""Integration-level fixtures for auth middleware tests.

Provides:
  - seeded_api_key: inserts a User + active Subscription + ApiKey into the
    test DB and returns (plain_full_key, api_key_row).
  - test_app: a minimal FastAPI app with one protected endpoint and the
    production error handlers registered; get_session is overridden to use
    the same db_session as the test fixture.
  - async_client: an httpx.AsyncClient wired to test_app via ASGI transport.

The db_session fixture (function scope, fresh schema per test) is inherited
from tests/conftest.py.  All fixtures here that depend on db_session are
also function-scoped.
"""

from collections.abc import AsyncGenerator, AsyncIterator

import pytest_asyncio
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey
from app.db.repositories.api_keys import ApiKeyRepository
from app.db.repositories.subscriptions import SubscriptionRepository
from app.db.repositories.users import UserRepository
from app.db.session import get_session
from app.middleware.auth import AuthContext, require_api_key
from app.middleware.error_handler import register_exception_handlers
from app.utils.api_key_generation import generate_api_key
from app.utils.security import hash_api_key

# A syntactically valid bcrypt hash (cost 4) used as the user's hashed password.
# Never used to verify a password; it just satisfies the NOT NULL constraint.
_FAKE_PASSWORD_HASH = "$2b$04$TOdKFViOlOlADUBv.itYb.F5uaVnnj4vwUPxrqNBo//yebvzFHosi"


@pytest_asyncio.fixture
async def seeded_api_key(db_session: AsyncSession) -> tuple[str, ApiKey]:
    """Seed a User + active Subscription + ApiKey.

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
async def async_client(test_app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Yield an httpx.AsyncClient bound to test_app via ASGI transport."""
    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://test",
    ) as client:
        yield client
