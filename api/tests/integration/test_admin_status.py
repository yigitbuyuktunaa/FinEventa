"""Integration tests for /internal/status."""

from collections.abc import AsyncGenerator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import get_session
from app.middleware.error_handler import register_exception_handlers
from app.routers import admin


async def _client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(admin.router)

    async def _override_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_session] = _override_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.mark.integration
async def test_internal_status_returns_404_when_admin_token_not_configured(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    monkeypatch.delenv("INTERNAL_ADMIN_TOKEN", raising=False)
    get_settings.cache_clear()

    # Act
    async for client in _client(db_session):
        response = await client.get("/internal/status")

    # Assert
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


@pytest.mark.integration
async def test_internal_status_returns_401_when_admin_token_wrong(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    monkeypatch.setenv("INTERNAL_ADMIN_TOKEN", "correct-token")
    get_settings.cache_clear()

    # Act
    async for client in _client(db_session):
        response = await client.get(
            "/internal/status",
            headers={"Authorization": "Bearer wrong-token"},
        )

    # Assert
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"


@pytest.mark.integration
async def test_internal_status_returns_status_when_admin_token_valid(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    monkeypatch.setenv("INTERNAL_ADMIN_TOKEN", "correct-token")
    get_settings.cache_clear()

    # Act
    async for client in _client(db_session):
        response = await client.get(
            "/internal/status",
            headers={"Authorization": "Bearer correct-token"},
        )

    # Assert
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["dependencies"]["postgres"] == "ok"
    assert data["dependencies"]["redis"] == "unavailable"
    assert set(data["enrichment_status_counts"]) == {"pending", "processing", "done", "failed"}
    assert "primary_model" in data["ai_config"]
