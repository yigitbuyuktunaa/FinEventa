"""pytest configuration and shared fixtures.

TODO(qa-tester): Implement the following fixtures for Sprint 1:

  - async_client: httpx.AsyncClient against the FastAPI test app
  - db_session: AsyncSession connected to a test database (separate from dev DB)
  - auth_headers: dict with a valid test API key Authorization header
  - mock_anthropic: unittest.mock.AsyncMock patching the Anthropic client
  - mock_stripe: unittest.mock.MagicMock patching the Stripe client

Notes:
  - Use pytest-asyncio with asyncio_mode = "auto" (set in pyproject.toml).
  - The test DB URL should come from TEST_DATABASE_URL env var, defaulting to
    a local Docker Postgres instance so CI and local match.
  - AI mocks should return canned responses from tests/fixtures/.
  - Each test must be fully isolated: tables truncated between tests via
    a transaction rollback, not a full DROP/CREATE cycle (too slow).
"""

import pytest


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    """Tell anyio (used by pytest-asyncio) to use asyncio."""
    return "asyncio"
