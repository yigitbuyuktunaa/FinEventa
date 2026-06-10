"""Integration tests for the rate limit middleware end-to-end flow.

These tests use a real PostgreSQL test database and a real Redis instance.
They hit the FastAPI test app over httpx's ASGI transport and verify that
require_rate_limit integrates correctly with Redis, the auth middleware, and
the error handler.

Tests are marked @pytest.mark.integration and are skipped automatically when
the test database or Redis is unreachable.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey
from app.db.repositories.api_keys import ApiKeyRepository
from app.middleware.rate_limit import RATE_LIMITS

# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_under_limit_returns_200_with_rate_limit_headers(
    rate_limited_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
) -> None:
    # Arrange -- hobby tier: 60/min, 10000/month; 5 requests well under limit
    full_key, _api_key = seeded_api_key

    # Act
    responses = [
        await rate_limited_client.get(
            "/__test/rate_limited",
            headers={"Authorization": f"Bearer {full_key}"},
        )
        for _ in range(5)
    ]

    # Assert -- all succeed and carry rate limit headers
    for resp in responses:
        assert resp.status_code == 200, resp.text

    last = responses[-1]
    assert "X-RateLimit-Limit" in last.headers
    assert "X-RateLimit-Remaining" in last.headers
    assert "X-RateLimit-Reset" in last.headers

    # Remaining decreases as requests are consumed; after 5 requests on a
    # 10000/month limit, remaining must be <= 9995.
    remaining = int(last.headers["X-RateLimit-Remaining"])
    assert remaining <= 9995


# ---------------------------------------------------------------------------
# Exceeding the per-minute limit
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_exceeds_minute_limit_returns_429_with_retry_after(
    rate_limited_client: AsyncClient,
    seeded_free_api_key: tuple[str, ApiKey],
) -> None:
    # Arrange -- free tier: 10/min; send 11 rapid requests
    full_key, _api_key = seeded_free_api_key
    headers = {"Authorization": f"Bearer {full_key}"}

    last_response = None
    for _ in range(11):
        last_response = await rate_limited_client.get("/__test/rate_limited", headers=headers)

    assert last_response is not None

    # Assert -- 11th request is blocked
    assert last_response.status_code == 429
    body = last_response.json()
    assert body["error"]["code"] == "rate_limit_exceeded"
    assert "Retry-After" in last_response.headers
    assert int(last_response.headers["Retry-After"]) > 0
    # Regression: 429 must also carry the standard X-RateLimit-* triplet so
    # clients can render "0 of N remaining, resets at T" without a separate
    # success request. Header set is emitted via FinEventaError.headers.
    assert "X-RateLimit-Limit" in last_response.headers
    assert last_response.headers["X-RateLimit-Remaining"] == "0"
    assert int(last_response.headers["X-RateLimit-Reset"]) > 0


# ---------------------------------------------------------------------------
# Auth runs before rate limit: revoked key blocked with 401
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_revoked_key_returns_401_before_rate_limit_is_checked(
    rate_limited_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
) -> None:
    # Arrange -- revoke the key; rate limit should never be reached
    full_key, api_key = seeded_api_key
    repo = ApiKeyRepository(db_session)
    await repo.revoke(api_key.id)
    await db_session.commit()

    # Act
    response = await rate_limited_client.get(
        "/__test/rate_limited",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert -- 401 from auth layer, not 429 from rate limit
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"


# ---------------------------------------------------------------------------
# Sliding window Lua script works on real Redis
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_real_redis_lua_sliding_window_blocks_at_limit(
    rate_limited_client: AsyncClient,
    seeded_free_api_key: tuple[str, ApiKey],
) -> None:
    # Arrange -- free tier: 10/min
    full_key, _api_key = seeded_free_api_key
    headers = {"Authorization": f"Bearer {full_key}"}

    # Act -- send exactly 10 (should all succeed) then 1 more (should block)
    for i in range(10):
        resp = await rate_limited_client.get("/__test/rate_limited", headers=headers)
        assert resp.status_code == 200, f"Request {i + 1} failed unexpectedly: {resp.text}"

    over_limit = await rate_limited_client.get("/__test/rate_limited", headers=headers)

    # Assert -- 11th request is blocked by the Lua sliding window
    assert over_limit.status_code == 429
    assert over_limit.json()["error"]["code"] == "rate_limit_exceeded"


# ---------------------------------------------------------------------------
# Redis unreachable: fail-open (200, no headers)
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_redis_unreachable_fails_open_and_returns_200(
    rate_limited_client: AsyncClient,
    rate_limited_test_app: object,
    seeded_api_key: tuple[str, ApiKey],
) -> None:
    # Arrange -- patch the Lua eval to raise RedisError
    full_key, _api_key = seeded_api_key

    broken_redis: AsyncMock = AsyncMock(spec=Redis)
    broken_redis.eval.side_effect = RedisError("simulated connection failure")

    # Override app.state.redis at the app level for this one request
    from fastapi import FastAPI

    assert isinstance(rate_limited_test_app, FastAPI)
    original_redis = rate_limited_test_app.state.redis
    rate_limited_test_app.state.redis = broken_redis

    try:
        # Act
        response = await rate_limited_client.get(
            "/__test/rate_limited",
            headers={"Authorization": f"Bearer {full_key}"},
        )
    finally:
        rate_limited_test_app.state.redis = original_redis

    # Assert -- fail-open: request proceeds, no rate limit headers
    assert response.status_code == 200
    assert "X-RateLimit-Remaining" not in response.headers
    assert "X-RateLimit-Limit" not in response.headers


# ---------------------------------------------------------------------------
# Sanity: RATE_LIMITS constant is consistent with what tests expect
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_rate_limits_constant_has_expected_free_tier_values() -> None:
    # This test documents and guards the tier values the integration tests
    # rely on.  If these change, the request counts in other tests must change.
    assert RATE_LIMITS["free"]["per_minute"] == 10
    assert RATE_LIMITS["free"]["per_month"] == 1_000
    assert RATE_LIMITS["hobby"]["per_minute"] == 60
    assert RATE_LIMITS["hobby"]["per_month"] == 10_000
    assert RATE_LIMITS["enterprise"]["per_minute"] is None
    assert RATE_LIMITS["enterprise"]["per_month"] is None
