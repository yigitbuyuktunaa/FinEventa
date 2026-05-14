"""Integration tests for GET /v1/health.

Hits the FastAPI app via httpx ASGITransport (no real network). Real DB and
Redis are reached through the app's dependencies; the endpoint itself is the
unit under test, not the dependencies.
"""

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest_asyncio.fixture
async def async_client() -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.mark.integration
async def test_health_endpoint_returns_200_with_expected_schema(
    async_client: AsyncClient,
) -> None:
    response = await async_client.get("/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] in {"ok", "degraded"}
    assert body["version"] == "0.1.0"
    assert "environment" in body
    assert set(body["dependencies"].keys()) == {"postgres", "redis"}
    for name, dep in body["dependencies"].items():
        assert dep["status"] in {"ok", "down"}, f"{name} status invalid: {dep}"


@pytest.mark.integration
async def test_health_endpoint_marks_overall_degraded_when_any_dependency_down(
    async_client: AsyncClient,
) -> None:
    response = await async_client.get("/v1/health")
    body = response.json()

    statuses = [dep["status"] for dep in body["dependencies"].values()]
    if "down" in statuses:
        assert body["status"] == "degraded"
    else:
        assert body["status"] == "ok"
