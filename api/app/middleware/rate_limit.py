"""Sliding window rate limiter, Redis-backed.

Two windows per key: per-minute and per-month (rolling 30-day).
Tier limits hardcoded; enterprise bypasses entirely.
Fail-open on Redis errors -- log, capture to Sentry, and allow the request.
"""

import math
import time
import uuid
from typing import Annotated, Any, Final, cast

import sentry_sdk
import structlog
from fastapi import Depends, Request, Response
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.redis import get_redis
from app.exceptions import RateLimitExceeded
from app.middleware.auth import AuthContext, require_api_key

logger = structlog.get_logger(__name__)

# Tier limits. None means unlimited (enterprise bypass).
RATE_LIMITS: Final[dict[str, dict[str, int | None]]] = {
    "free": {"per_minute": 10, "per_month": 1_000},
    "hobby": {"per_minute": 60, "per_month": 10_000},
    "startup": {"per_minute": 300, "per_month": 100_000},
    "pro": {"per_minute": 1000, "per_month": 1_000_000},
    "enterprise": {"per_minute": None, "per_month": None},
}

_MINUTE_WINDOW_S: Final = 60
_MONTH_WINDOW_S: Final = 30 * 24 * 60 * 60  # rolling 30 days

# Monolithic Lua script: checks both windows atomically, commits only when both pass.
# This eliminates the double-ZADD race where minute passes but month rejects, leaving
# a stale entry in the minute ZSET that inflates the counter.
#
# KEYS[1] = minute_key (e.g. rl:minute:{api_key_id})
# KEYS[2] = month_key  (e.g. rl:month:{api_key_id})
# ARGV[1] = minute_window_us  (window size in microseconds)
# ARGV[2] = minute_limit      (max requests per minute)
# ARGV[3] = month_window_us   (window size in microseconds)
# ARGV[4] = month_limit       (max requests per rolling month)
# ARGV[5] = now_us            (current timestamp in microseconds)
# ARGV[6] = member            (unique entry ID for this request)
#
# Returns: {window_idx, minute_count, month_count, oldest_score_us}
#   window_idx 0 = allowed, 1 = minute denied, 2 = month denied
_SLIDING_WINDOW_LUA: Final = """
local now = tonumber(ARGV[5])

-- Minute window: prune expired entries, check count
local minute_cutoff = now - tonumber(ARGV[1])
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, minute_cutoff)
local minute_count = redis.call('ZCARD', KEYS[1])
if minute_count >= tonumber(ARGV[2]) then
    local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
    local oldest_score = oldest[2] and tonumber(oldest[2]) or 0
    return {1, minute_count, 0, oldest_score}
end

-- Month window: prune expired entries, check count
local month_cutoff = now - tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', KEYS[2], 0, month_cutoff)
local month_count = redis.call('ZCARD', KEYS[2])
if month_count >= tonumber(ARGV[4]) then
    local oldest = redis.call('ZRANGE', KEYS[2], 0, 0, 'WITHSCORES')
    local oldest_score = oldest[2] and tonumber(oldest[2]) or 0
    return {2, minute_count, month_count, oldest_score}
end

-- Both windows pass: commit the request to both ZSETs atomically
redis.call('ZADD', KEYS[1], ARGV[5], ARGV[6])
redis.call('EXPIRE', KEYS[1], math.ceil(tonumber(ARGV[1]) / 1e6) + 60)
redis.call('ZADD', KEYS[2], ARGV[5], ARGV[6])
redis.call('EXPIRE', KEYS[2], math.ceil(tonumber(ARGV[3]) / 1e6) + 60)

return {0, minute_count + 1, month_count + 1, 0}
"""


async def _check_both_windows(
    redis: Redis,
    minute_key: str,
    minute_window_s: int,
    minute_limit: int,
    month_key: str,
    month_window_s: int,
    month_limit: int,
    now_us: int,
    member: str,
) -> tuple[int, int, int, int]:
    """Evaluate both sliding windows in a single atomic Lua script.

    Returns (window_idx, minute_count, month_count, oldest_score_us).

    window_idx: 0=allowed, 1=minute denied, 2=month denied.
    Propagates RedisError to the caller.
    """
    minute_window_us = minute_window_s * 1_000_000
    month_window_us = month_window_s * 1_000_000
    raw: Any = await redis.eval(  # type: ignore[misc]
        _SLIDING_WINDOW_LUA,
        2,  # KEYS count
        minute_key,
        month_key,
        str(minute_window_us),
        str(minute_limit),
        str(month_window_us),
        str(month_limit),
        str(now_us),
        member,
    )
    result = cast(list[Any], raw)
    return int(result[0]), int(result[1]), int(result[2]), int(result[3])


def _retry_after_seconds(oldest_score_us: int, window_seconds: int, now_us: int) -> int:
    """Compute seconds until the oldest entry exits the current window."""
    if oldest_score_us == 0:
        return window_seconds
    expiry_us = oldest_score_us + window_seconds * 1_000_000
    delta_us = max(expiry_us - now_us, 0)
    return max(1, math.ceil(delta_us / 1_000_000))


def _set_headers(response: Response, limit: int, remaining: int, reset_epoch: int) -> None:
    """Write the three standard rate limit response headers on a success Response.

    Used only on the 200 path. On the 429 path the dependency raises before the
    Response is returned, so headers are sent via the exception instead -- see
    `_rate_limit_headers` and FinEventaError.headers.
    """
    response.headers["X-RateLimit-Limit"] = str(limit)
    response.headers["X-RateLimit-Remaining"] = str(remaining)
    response.headers["X-RateLimit-Reset"] = str(reset_epoch)


def _rate_limit_headers(limit: int, remaining: int, reset_epoch: int) -> dict[str, str]:
    """Build the standard rate limit header dict, used on 429 responses."""
    return {
        "X-RateLimit-Limit": str(limit),
        "X-RateLimit-Remaining": str(remaining),
        "X-RateLimit-Reset": str(reset_epoch),
    }


async def check_rate_limit(
    request: Request,  # noqa: ARG001  # FastAPI needs this to resolve get_redis
    response: Response,
    ctx: Annotated[AuthContext, Depends(require_api_key)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> AuthContext:
    """Enforce per-minute + per-month sliding window rate limits.

    Unknown tiers fall back to the free tier limits (fail-closed safe default)
    with a warning log. Enterprise tier bypasses all checks.
    On RedisError the dependency is fail-open: the request proceeds without
    rate limit headers so clients are not incorrectly blocked.

    Returns AuthContext on success; raises RateLimitExceeded (429) when a
    window is exhausted.
    """
    limits = RATE_LIMITS.get(ctx.tier)

    if limits is None:
        # Unknown tier: apply free tier limits as a safe default and signal
        # the operator so the misconfiguration can be corrected.
        logger.warning(
            "rate_limit_unknown_tier",
            tier=ctx.tier,
            api_key_id=ctx.api_key_id,
        )
        limits = RATE_LIMITS["free"]

    per_minute = limits["per_minute"]
    per_month = limits["per_month"]

    if per_minute is None:
        # Enterprise tier: bypass entirely.
        return ctx

    # After the enterprise guard above, per_minute and per_month are non-None
    # for every other tier defined in RATE_LIMITS.
    minute_limit: int = per_minute
    month_limit: int = per_month if per_month is not None else per_minute

    # Single wall-clock read: derive both us and s timestamps from the same
    # instant to avoid subtle drift between two separate time.time() calls.
    now_us = time.time_ns() // 1000
    now_s = now_us // 1_000_000

    # Unique member per request; timestamp prefix keeps ZRANGE order stable
    # even when two requests land in the same microsecond.
    member = f"{now_us}:{uuid.uuid4().hex[:8]}"

    minute_key = f"rl:minute:{ctx.api_key_id}"
    month_key = f"rl:month:{ctx.api_key_id}"

    try:
        window_idx, minute_count, month_count, oldest_score = await _check_both_windows(
            redis,
            minute_key,
            _MINUTE_WINDOW_S,
            minute_limit,
            month_key,
            _MONTH_WINDOW_S,
            month_limit,
            now_us,
            member,
        )

        if window_idx == 1:  # minute denied
            retry = _retry_after_seconds(oldest_score, _MINUTE_WINDOW_S, now_us)
            raise RateLimitExceeded(
                message=f"Per-minute rate limit ({minute_limit}/min) exceeded.",
                retry_after=retry,
                rate_limit_headers=_rate_limit_headers(minute_limit, 0, now_s + retry),
            )
        elif window_idx == 2:  # month denied
            retry = _retry_after_seconds(oldest_score, _MONTH_WINDOW_S, now_us)
            raise RateLimitExceeded(
                message=f"Per-month rate limit ({month_limit}/month) exceeded.",
                retry_after=retry,
                rate_limit_headers=_rate_limit_headers(month_limit, 0, now_s + retry),
            )

        # Both windows allowed. Report month window in headers -- longer-term
        # signal is more actionable for API consumers.
        #
        # Sliding window has no true reset; this is the latest possible time the
        # current oldest entry could expire if the user makes no further requests.
        # Approximate but client-friendly.
        reset_epoch = now_s + _MONTH_WINDOW_S
        _set_headers(
            response,
            month_limit,
            max(month_limit - month_count, 0),
            reset_epoch,
        )

    except RateLimitExceeded:
        # Re-raise: do not swallow the limit rejection.
        raise
    except RedisError as exc:
        logger.warning(
            "rate_limit_redis_error",
            api_key_id=ctx.api_key_id,
            error=str(exc),
        )
        sentry_sdk.capture_exception(exc)
        # Fail-open: allow the request, do not set headers.

    return ctx


# Public alias matching the require_api_key naming convention.
require_rate_limit = check_rate_limit
