"""Unit tests for app.middleware.rate_limit.

All I/O is replaced by fakeredis.aioredis.FakeRedis; no real Redis or DB
connection is required.  Time is controlled via monkeypatch on time.time_ns
and time.time so tests are deterministic.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import fakeredis.aioredis
import pytest
from fastapi import Request, Response
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.exceptions import RateLimitExceeded
from app.middleware.auth import AuthContext
from app.middleware.rate_limit import RATE_LIMITS, check_rate_limit

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_BASE_TIME_S: float = 1_700_000_000.0  # arbitrary fixed wall-clock second
_BASE_TIME_NS: int = int(_BASE_TIME_S * 1_000_000_000)


def _make_auth_ctx(
    api_key_id: int = 1,
    tier: str = "free",
) -> AuthContext:
    return AuthContext(
        api_key_id=api_key_id,
        key_prefix="bdt_test_x12",
        tier=tier,
        user_id=1,
        user_email="t@b.io",
        user_status="active",
        subscription_id=None,
        subscription_status=None,
        subscription_tier=None,
    )


def _make_request_response() -> tuple[Request, Response]:
    scope: dict[str, Any] = {
        "type": "http",
        "headers": [],
        "state": {},
        "app": None,
    }
    return Request(scope=scope), Response()


@pytest.fixture
def fake_redis() -> fakeredis.aioredis.FakeRedis:
    return fakeredis.aioredis.FakeRedis(decode_responses=True)


# ---------------------------------------------------------------------------
# Helpers: call check_rate_limit with controlled time
# ---------------------------------------------------------------------------


async def _call(
    redis: Redis,
    ctx: AuthContext,
    *,
    time_ns: int = _BASE_TIME_NS,
    time_s: float = _BASE_TIME_S,
) -> Response:
    """Invoke check_rate_limit once with frozen time. Returns the Response object."""
    req, resp = _make_request_response()
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=time_ns),
        patch("app.middleware.rate_limit.time.time", return_value=time_s),
    ):
        await check_rate_limit(req, resp, ctx, redis)
    return resp


# ---------------------------------------------------------------------------
# Test 1: under-limit requests succeed and set month-based headers
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_under_limit_allows_and_sets_month_headers(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # Arrange -- free tier: 10/min, 1000/month
    ctx = _make_auth_ctx(tier="free")

    # Act -- send 5 requests
    responses: list[Response] = []
    for _ in range(5):
        responses.append(await _call(fake_redis, ctx))

    # Assert -- all succeed, headers reflect month window
    last_resp = responses[-1]
    assert last_resp.headers["X-RateLimit-Limit"] == "1000"
    # After 5 requests the month count is 5; remaining = 1000 - 5 = 995
    assert last_resp.headers["X-RateLimit-Remaining"] == "995"
    assert "X-RateLimit-Reset" in last_resp.headers


# ---------------------------------------------------------------------------
# Test 2: 11th request on free tier (minute limit = 10) raises 429
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_at_per_minute_limit_raises_429(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # Arrange -- free tier, exhaust the minute window
    ctx = _make_auth_ctx(tier="free")
    for _ in range(10):
        await _call(fake_redis, ctx)

    req, resp = _make_request_response()

    # Act / Assert
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
        patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
        pytest.raises(RateLimitExceeded) as exc_info,
    ):
        await check_rate_limit(req, resp, ctx, fake_redis)

    exc = exc_info.value
    assert exc.retry_after is not None
    assert exc.retry_after > 0
    # Regression: the rate limit headers travel on the exception so the
    # global error handler can copy them onto the 429 JSONResponse.
    # Setting them on the injected Response object is a dead write because
    # FastAPI discards that Response when the dependency raises.
    assert exc.headers is not None
    assert exc.headers["X-RateLimit-Limit"] == "10"
    assert exc.headers["X-RateLimit-Remaining"] == "0"
    assert "X-RateLimit-Reset" in exc.headers
    assert exc.headers["Retry-After"] == str(exc.retry_after)


# ---------------------------------------------------------------------------
# Test 3: per-month limit raises 429 when month is exhausted
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_at_per_month_limit_raises_429(
    monkeypatch: pytest.MonkeyPatch,
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # Arrange -- inject a test-only tier with a tiny monthly cap
    test_limits: dict[str, dict[str, int | None]] = {
        **RATE_LIMITS,
        "test_month": {"per_minute": 100_000, "per_month": 3},
    }
    monkeypatch.setattr("app.middleware.rate_limit.RATE_LIMITS", test_limits)

    ctx = _make_auth_ctx(tier="test_month")

    # Exhaust the month cap (3 allowed)
    for _ in range(3):
        await _call(fake_redis, ctx)

    req, resp = _make_request_response()

    # Act / Assert -- 4th request should hit per-month limit
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
        patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
        pytest.raises(RateLimitExceeded) as exc_info,
    ):
        await check_rate_limit(req, resp, ctx, fake_redis)

    assert "month" in exc_info.value.message.lower()


# ---------------------------------------------------------------------------
# Test 4: after one minute elapses, a previously exhausted window clears
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_window_slide_allows_after_minute(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # Arrange -- free tier, fill minute window at t=0
    ctx = _make_auth_ctx(tier="free")
    for _ in range(10):
        await _call(fake_redis, ctx)

    # Advance time by 61 seconds
    advanced_ns = _BASE_TIME_NS + 61 * 1_000_000_000
    advanced_s = _BASE_TIME_S + 61.0

    # Act -- 11th request should succeed because the window has slid
    req, resp = _make_request_response()
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=advanced_ns),
        patch("app.middleware.rate_limit.time.time", return_value=advanced_s),
    ):
        result = await check_rate_limit(req, resp, ctx, fake_redis)

    # Assert
    assert result is ctx
    assert resp.headers.get("X-RateLimit-Remaining") is not None


# ---------------------------------------------------------------------------
# Test 5: minute limit hits before month limit when both are at threshold
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_minute_hit_before_month_when_both_at_limit(
    monkeypatch: pytest.MonkeyPatch,
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # Arrange -- both limits at 2 so we can exhaust both quickly
    test_limits: dict[str, dict[str, int | None]] = {
        **RATE_LIMITS,
        "test_dual": {"per_minute": 2, "per_month": 2},
    }
    monkeypatch.setattr("app.middleware.rate_limit.RATE_LIMITS", test_limits)
    ctx = _make_auth_ctx(tier="test_dual")

    # Exhaust both windows simultaneously
    for _ in range(2):
        await _call(fake_redis, ctx)

    req, resp = _make_request_response()

    # Act / Assert -- 3rd request should hit minute (checked first)
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
        patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
        pytest.raises(RateLimitExceeded) as exc_info,
    ):
        await check_rate_limit(req, resp, ctx, fake_redis)

    assert "minute" in exc_info.value.message.lower()


# ---------------------------------------------------------------------------
# Test 6: enterprise tier bypasses all checks without setting headers
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_enterprise_tier_bypasses_completely(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # Arrange -- enterprise tier has None limits
    ctx = _make_auth_ctx(tier="enterprise")

    # Act -- send many requests; none should be blocked
    for _ in range(50):
        resp = await _call(fake_redis, ctx)

    # Assert -- no rate limit headers on last response
    assert "X-RateLimit-Limit" not in resp.headers
    assert "X-RateLimit-Remaining" not in resp.headers
    assert "X-RateLimit-Reset" not in resp.headers


# ---------------------------------------------------------------------------
# Test 7: unknown tier applies free-tier limits (fail-closed safe default)
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_unknown_tier_applies_free_tier_limits(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # Arrange -- tier not in RATE_LIMITS; free tier is used as a safe default
    ctx = _make_auth_ctx(tier="ghost_tier")
    req, resp = _make_request_response()

    # Act -- first request must succeed and set rate limit headers
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
        patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
    ):
        result = await check_rate_limit(req, resp, ctx, fake_redis)

    # Assert -- request proceeds, and rate limit headers reflect free tier limits
    assert result is ctx
    # Free tier month limit = 1000; 1 request consumed -> remaining = 999
    assert resp.headers.get("X-RateLimit-Limit") == "1000"
    assert resp.headers.get("X-RateLimit-Remaining") == "999"


# ---------------------------------------------------------------------------
# Test 8: two API keys have independent counters
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_separate_api_keys_have_independent_counters(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # Arrange -- two distinct keys, both free tier
    ctx_a = _make_auth_ctx(api_key_id=1, tier="free")
    ctx_b = _make_auth_ctx(api_key_id=2, tier="free")

    # Exhaust key A's minute window
    for _ in range(10):
        await _call(fake_redis, ctx_a)

    # Act -- key B must still succeed
    req, resp = _make_request_response()
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
        patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
    ):
        result = await check_rate_limit(req, resp, ctx_b, fake_redis)

    # Assert
    assert result is ctx_b
    assert resp.headers.get("X-RateLimit-Remaining") == "999"


# ---------------------------------------------------------------------------
# Test 9: Redis error causes fail-open (no exception, no headers)
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_redis_error_fails_open_without_setting_headers() -> None:
    # Arrange -- redis that always raises
    broken_redis: AsyncMock = AsyncMock(spec=Redis)
    broken_redis.eval.side_effect = RedisError("connection refused")

    ctx = _make_auth_ctx(tier="free")
    req, resp = _make_request_response()

    # Act -- must not propagate RedisError
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
        patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
    ):
        result = await check_rate_limit(req, resp, ctx, broken_redis)

    # Assert -- request proceeds, no headers
    assert result is ctx
    assert "X-RateLimit-Remaining" not in resp.headers
    assert "X-RateLimit-Limit" not in resp.headers


# ---------------------------------------------------------------------------
# Test 10: concurrent requests -- Lua atomicity allows exactly limit successes
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_concurrent_requests_atomic_limit_enforcement(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # Arrange -- free tier (10/min), 20 concurrent requests
    ctx = _make_auth_ctx(tier="free")
    results: list[bool] = []

    async def single_request() -> None:
        req, resp = _make_request_response()
        with (
            patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
            patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
        ):
            try:
                await check_rate_limit(req, resp, ctx, fake_redis)
                results.append(True)
            except RateLimitExceeded:
                results.append(False)

    # Act
    await asyncio.gather(*(single_request() for _ in range(20)))

    # Assert -- exactly 10 succeeded (Lua script is atomic)
    successes = sum(1 for r in results if r)
    failures = sum(1 for r in results if not r)
    assert successes == 10, f"Expected 10 successes, got {successes}"
    assert failures == 10, f"Expected 10 failures, got {failures}"


# ---------------------------------------------------------------------------
# Test 11: retry_after value is mathematically correct
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_retry_after_value_reflects_oldest_entry_expiry(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # Arrange -- free tier, fill minute window at t=0
    ctx = _make_auth_ctx(tier="free")
    for _ in range(10):
        await _call(fake_redis, ctx)

    # Advance time by 20 seconds; oldest entry expires at t=60
    # retry_after should be ceil((oldest + 60s - now)) = ceil(60-20) = 40
    advanced_ns = _BASE_TIME_NS + 20 * 1_000_000_000
    advanced_s = _BASE_TIME_S + 20.0

    req, resp = _make_request_response()

    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=advanced_ns),
        patch("app.middleware.rate_limit.time.time", return_value=advanced_s),
        pytest.raises(RateLimitExceeded) as exc_info,
    ):
        await check_rate_limit(req, resp, ctx, fake_redis)

    retry = exc_info.value.retry_after
    assert retry is not None
    # The oldest entry was added at t=0; it expires at t=60; now=t+20; delta=40s.
    # Allow ±2 s tolerance for sub-second timing noise in fake timestamps.
    assert 38 <= retry <= 42, f"retry_after={retry} outside expected window [38, 42]"


# ---------------------------------------------------------------------------
# Test 12 (CRITICAL-2 regression): minute denial must NOT inflate month counter
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_minute_denial_does_not_inflate_month_counter(
    monkeypatch: pytest.MonkeyPatch,
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # Arrange -- tight minute limit (2/min) but generous month limit (100/month)
    test_limits: dict[str, dict[str, int | None]] = {
        **RATE_LIMITS,
        "test_min_deny": {"per_minute": 2, "per_month": 100},
    }
    monkeypatch.setattr("app.middleware.rate_limit.RATE_LIMITS", test_limits)
    ctx = _make_auth_ctx(tier="test_min_deny")

    # Exhaust the minute window (2 requests)
    for _ in range(2):
        await _call(fake_redis, ctx)

    # The month counter must still show only 2 (the two allowed requests).
    # fakeredis evaluates TTL with the real system clock, so we check inside
    # the same time-patch block used by check_rate_limit to avoid premature expiry.
    month_key = f"rl:month:{ctx.api_key_id}"

    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
        patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
    ):
        month_count_before_denial = await fake_redis.zcard(month_key)

    # Trigger a minute denial (3rd request -- blocked)
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
        patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
        pytest.raises(RateLimitExceeded) as exc_info,
    ):
        req, resp = _make_request_response()
        await check_rate_limit(req, resp, ctx, fake_redis)

    assert "minute" in exc_info.value.message.lower()

    # The atomic Lua script must not have written to the month ZSET on denial.
    # Check count inside the time-patch so fakeredis TTL evaluation uses the
    # same frozen clock (avoiding premature expiry on a historical base time).
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
        patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
    ):
        month_count_after_denial = await fake_redis.zcard(month_key)

    assert month_count_before_denial == 2, (
        f"Expected 2 month entries before denial, got {month_count_before_denial}"
    )
    assert month_count_after_denial == 2, (
        f"Month ZSET inflated to {month_count_after_denial}; expected 2. "
        "Minute denial must not commit to the month window."
    )

    # After the minute window clears, the next request must succeed and the
    # month counter must advance to 3 (2 old + 1 new), not 4.
    advanced_ns = _BASE_TIME_NS + 61 * 1_000_000_000
    advanced_s = _BASE_TIME_S + 61.0

    req2, resp2 = _make_request_response()
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=advanced_ns),
        patch("app.middleware.rate_limit.time.time", return_value=advanced_s),
    ):
        result = await check_rate_limit(req2, resp2, ctx, fake_redis)

    assert result is ctx
    remaining = int(resp2.headers["X-RateLimit-Remaining"])
    # Month limit = 100, 3 consumed (2 original + 1 after advance)
    assert remaining == 97, f"Expected remaining=97, got {remaining}"


# ---------------------------------------------------------------------------
# Test 13 (CRITICAL-2 regression): month denial must NOT inflate minute counter
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_month_denial_does_not_inflate_minute_counter(
    monkeypatch: pytest.MonkeyPatch,
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # Arrange -- generous minute limit (100/min) but tight month limit (2/month)
    test_limits: dict[str, dict[str, int | None]] = {
        **RATE_LIMITS,
        "test_mon_deny": {"per_minute": 100, "per_month": 2},
    }
    monkeypatch.setattr("app.middleware.rate_limit.RATE_LIMITS", test_limits)
    ctx = _make_auth_ctx(tier="test_mon_deny")

    # Exhaust the month window (2 requests)
    for _ in range(2):
        await _call(fake_redis, ctx)

    # Capture minute count before the denial attempt.
    # Check inside time-patch so fakeredis TTL evaluation uses the frozen clock.
    minute_key = f"rl:minute:{ctx.api_key_id}"
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
        patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
    ):
        minute_count_before = await fake_redis.zcard(minute_key)

    # Trigger a month denial (3rd request -- blocked)
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
        patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
        pytest.raises(RateLimitExceeded) as exc_info,
    ):
        req, resp = _make_request_response()
        await check_rate_limit(req, resp, ctx, fake_redis)

    assert "month" in exc_info.value.message.lower()

    # The minute ZSET must not have grown -- atomic denial commits nothing.
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
        patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
    ):
        minute_count_after = await fake_redis.zcard(minute_key)

    assert minute_count_after == minute_count_before, (
        f"Minute ZSET grew from {minute_count_before} to {minute_count_after}; "
        "month denial must not commit to the minute window."
    )


# ---------------------------------------------------------------------------
# Test 14 (HIGH-1 regression): unknown tier falls back to free tier limits
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_unknown_tier_falls_back_to_free_tier(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # Arrange -- tier not in RATE_LIMITS; free tier is 10/min, 1000/month
    ctx = _make_auth_ctx(tier="ghost_tier")

    # Act -- send exactly free-tier minute limit (10) requests; all should pass
    for _ in range(10):
        await _call(fake_redis, ctx)

    # The 11th request must be blocked (free tier minute limit applied)
    req, resp = _make_request_response()
    with (
        patch("app.middleware.rate_limit.time.time_ns", return_value=_BASE_TIME_NS),
        patch("app.middleware.rate_limit.time.time", return_value=_BASE_TIME_S),
        pytest.raises(RateLimitExceeded) as exc_info,
    ):
        await check_rate_limit(req, resp, ctx, fake_redis)

    # Unknown tier should be blocked at the per-minute limit of the free tier
    assert "minute" in exc_info.value.message.lower()
    assert exc_info.value.retry_after is not None and exc_info.value.retry_after > 0
