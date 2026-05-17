"""API usage tracking middleware."""

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import sentry_sdk
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.db.repositories.api_usage import ApiUsageRepository
from app.db.session import AsyncSessionFactory, get_session
from app.middleware.auth import AuthContext
from app.utils.logging import get_logger

logger = get_logger(__name__)


def _route_template(request: Request) -> str:
    """Return the matched route template, falling back to the concrete path."""
    route: Any = request.scope.get("route")
    path = getattr(route, "path", request.url.path)
    if not isinstance(path, str):
        return request.url.path[:100]
    return path[:100]


def _tokens_consumed(request: Request) -> int | None:
    """Read optional token usage stamped by route handlers or services."""
    value = getattr(request.state, "tokens_consumed", None)
    return value if isinstance(value, int) and value >= 0 else None


@asynccontextmanager
async def _usage_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a DB session, honoring test overrides for get_session when present."""
    overrides = getattr(request.app, "dependency_overrides", {})
    provider = overrides.get(get_session)
    if provider is not None:
        generator = provider()
        session = await anext(generator)
        try:
            yield session
        finally:
            await generator.aclose()
        return

    async with AsyncSessionFactory() as session:
        yield session


async def record_usage(
    *,
    request: Request,
    status_code: int,
    latency_ms: int,
) -> None:
    """Persist a usage row when the request has an authenticated context."""
    ctx = getattr(request.state, "auth", None)
    if not isinstance(ctx, AuthContext):
        return

    endpoint = _route_template(request)
    tokens_consumed = _tokens_consumed(request)

    try:
        async with _usage_session(request) as session:
            repo = ApiUsageRepository(session)
            await repo.record(
                api_key_id=ctx.api_key_id,
                endpoint=endpoint,
                status_code=status_code,
                latency_ms=latency_ms,
                tokens_consumed=tokens_consumed,
            )
            await session.commit()
    except Exception as exc:
        logger.warning(
            "usage_tracking_record_failed",
            api_key_id=ctx.api_key_id,
            endpoint=endpoint,
            status_code=status_code,
            error_type=type(exc).__name__,
        )
        sentry_sdk.capture_exception(exc)


class UsageTrackingMiddleware(BaseHTTPMiddleware):
    """Record one ApiUsage row after authenticated requests complete."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        start = time.perf_counter()
        response = await call_next(request)
        latency_ms = max(0, int((time.perf_counter() - start) * 1000))
        await record_usage(
            request=request,
            status_code=response.status_code,
            latency_ms=latency_ms,
        )
        return response
