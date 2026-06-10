"""pytest configuration and shared fixtures.

Sprint 0 fixtures:
  - db_session:      AsyncSession backed by a real test PostgreSQL database.
                     Schema is dropped and re-created before every test; this
                     keeps tests fully isolated without relying on transaction
                     rollbacks (which do not work with DDL-heavy test setups).
  - kap_fixture_dir: Path pointing to tests/fixtures/ for HTML/JSON fixtures.
  - mock_anthropic:  Preconfigured MagicMock of AsyncAnthropic with a canned
                     JSON response.  Tests can override mock_anthropic.messages.create
                     return_value per-test for edge-case scenarios.

Sprint 1+ (not yet implemented):
  - async_client: httpx.AsyncClient against the FastAPI test app.
  - auth_headers: dict with a valid test API key Authorization header.

Design notes:
  - asyncio_mode = "auto" is set in pyproject.toml, so @pytest.mark.asyncio
    is not required on individual tests.
  - db_session uses scope="function" (the default) so every test starts with
    a fresh schema -- no state bleeds between tests.
  - The TEST_DATABASE_URL env var defaults to the local Docker Postgres
    fineventa_test database so CI and local both work with the same URL.
"""

import asyncio
import os
from collections.abc import AsyncIterator, Generator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Base

# ---------------------------------------------------------------------------
# Event loop (session-scoped so all async fixtures share one loop)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def event_loop() -> Generator[asyncio.AbstractEventLoop, None, None]:
    """Provide a single event loop for the entire test session.

    pytest-asyncio creates a new loop per test by default, which causes
    ``ScopeMismatch`` when session-scoped fixtures use ``async for``.
    A session-scoped loop avoids that while still keeping test isolation
    (each test gets its own fresh DB schema via db_session).
    """
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

_DEFAULT_TEST_DB_URL = "postgresql+asyncpg://fineventa:fineventa@localhost:5432/fineventa_test"


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """Yield an AsyncSession connected to a freshly-created test schema.

    The full schema is dropped and re-created before each test.  This is
    slightly slower than transaction rollback but avoids subtle edge cases
    with SQLAlchemy ORM state caches and PostgreSQL advisory locks.

    Skips the test automatically when the test DB is unreachable so unit
    tests still run in environments without Postgres.

    Callers do NOT need to commit; the fixture handles teardown.
    """
    test_db_url = os.environ.get("TEST_DATABASE_URL", _DEFAULT_TEST_DB_URL)

    try:
        engine = create_async_engine(test_db_url, echo=False, pool_pre_ping=True)

        # Verify connection before spending time on schema setup.
        async with engine.connect():
            pass

    except Exception as exc:
        pytest.skip(f"Test DB unavailable ({exc}); mark test as @pytest.mark.integration")
        return  # unreachable; satisfies type-checker

    # Drop every table in the public schema (CASCADE clears FKs), including
    # orphans left by migration-based tests (e.g. a `subscriptions` table the
    # ORM no longer models after Sprint 4A-2) that drop_all would miss. Dropping
    # tables one by one - rather than DROP SCHEMA - means we never need to own
    # the public schema, so a contributor whose local Postgres public schema is
    # owned by a different role can still run the suite. It also avoids the
    # DROP OWNED pitfall where, when the role owns the schema/database, Postgres
    # refuses with "objects required by the database system". Models use
    # String + CheckConstraint (no native ENUM types), so there are no stray
    # type objects to clean up separately.
    _drop_all_public_tables = """
    DO $$
    DECLARE
        r RECORD;
    BEGIN
        FOR r IN SELECT tablename FROM pg_tables WHERE schemaname = 'public'
        LOOP
            EXECUTE 'DROP TABLE IF EXISTS public.' || quote_ident(r.tablename) || ' CASCADE';
        END LOOP;
    END $$;
    """
    async with engine.begin() as conn:
        await conn.execute(text(_drop_all_public_tables))
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        yield session

    await engine.dispose()


# ---------------------------------------------------------------------------
# Fixtures path
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def kap_fixture_dir() -> Path:
    """Return the absolute path to tests/fixtures/."""
    return Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------------------
# Mock Anthropic client
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_anthropic() -> MagicMock:
    """Return a MagicMock mimicking AsyncAnthropic with a valid JSON response.

    The default response encodes a summarize payload.  Tests that exercise
    sentiment or classify paths should replace mock_anthropic.messages.create
    with a new AsyncMock(return_value=...) configured for the relevant JSON.

    Token counts are intentionally non-zero so cost calculations can be
    verified against expected values.

    Important: text_block must use spec=anthropic.types.TextBlock so that the
    isinstance() check in _call_anthropic_with_retry passes correctly.
    """
    import anthropic as _anthropic

    client = MagicMock()

    text_block = MagicMock(spec=_anthropic.types.TextBlock)
    text_block.text = '{"summary_tr": "Test özet", "summary_en": "Test summary"}'

    message_response = MagicMock()
    message_response.content = [text_block]
    message_response.usage = MagicMock(input_tokens=100, output_tokens=50)

    client.messages.create = AsyncMock(return_value=message_response)
    return client
