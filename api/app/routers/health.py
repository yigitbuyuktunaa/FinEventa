"""Health check endpoint -- public, unauthenticated.

Returns 200 with a structured payload reporting connectivity to Postgres
and Redis. Used by Railway's health probe and external uptime monitors.
"""

from __future__ import annotations

from typing import Annotated, Literal

import redis.asyncio as redis_async
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.session import get_session

router = APIRouter(tags=["health"])


class DependencyHealth(BaseModel):
    status: Literal["ok", "down"]
    detail: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    environment: str
    dependencies: dict[str, DependencyHealth]


async def _check_postgres(session: AsyncSession) -> DependencyHealth:
    try:
        await session.execute(text("SELECT 1"))
        return DependencyHealth(status="ok")
    except Exception as exc:  # noqa: BLE001 -- health check must not raise
        return DependencyHealth(status="down", detail=type(exc).__name__)


async def _check_redis(redis_url: str) -> DependencyHealth:
    client: redis_async.Redis = redis_async.from_url(redis_url)  # type: ignore[no-untyped-call]
    try:
        await client.ping()
        return DependencyHealth(status="ok")
    except Exception as exc:  # noqa: BLE001
        return DependencyHealth(status="down", detail=type(exc).__name__)
    finally:
        await client.aclose()


@router.get("/v1/health", response_model=HealthResponse)
async def health(
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    postgres = await _check_postgres(session)
    redis_health = await _check_redis(settings.REDIS_URL)
    overall: Literal["ok", "degraded"] = (
        "ok" if postgres.status == "ok" and redis_health.status == "ok" else "degraded"
    )
    return HealthResponse(
        status=overall,
        version="0.4.0",
        environment=settings.APP_ENV,
        dependencies={"postgres": postgres, "redis": redis_health},
    )
