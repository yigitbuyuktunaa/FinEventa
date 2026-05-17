"""Integration tests for usage tracking and /v1/usage."""

from datetime import datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey, ApiUsage, Company
from app.db.repositories.api_usage import ApiUsageRepository


def _auth_headers(full_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {full_key}"}


@pytest.mark.integration
async def test_usage_tracking_records_authenticated_request_when_endpoint_succeeds(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_companies: list[Company],
    db_session: AsyncSession,
) -> None:
    # Arrange
    full_key, api_key = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/companies",
        headers=_auth_headers(full_key),
    )

    # Assert
    assert response.status_code == 200
    result = await db_session.execute(select(ApiUsage).where(ApiUsage.api_key_id == api_key.id))
    rows = list(result.scalars().all())
    assert len(rows) == 1
    assert rows[0].endpoint == "/v1/companies"
    assert rows[0].status_code == 200
    assert rows[0].latency_ms >= 0
    assert rows[0].tokens_consumed is None


@pytest.mark.integration
async def test_usage_tracking_skips_unauthenticated_request(
    real_app_client: AsyncClient,
    seeded_companies: list[Company],
    db_session: AsyncSession,
) -> None:
    # Act
    response = await real_app_client.get("/v1/companies")

    # Assert
    assert response.status_code == 401
    result = await db_session.execute(select(ApiUsage))
    assert list(result.scalars().all()) == []


@pytest.mark.integration
async def test_get_usage_returns_today_aggregate_for_authenticated_user(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
) -> None:
    # Arrange
    full_key, api_key = seeded_api_key
    repo = ApiUsageRepository(db_session)
    await repo.record(
        api_key_id=api_key.id,
        endpoint="/v1/kap/notifications",
        status_code=200,
        latency_ms=12,
        tokens_consumed=None,
    )
    await repo.record(
        api_key_id=api_key.id,
        endpoint="/v1/kap/notifications/{notification_id}/summary",
        status_code=200,
        latency_ms=24,
        tokens_consumed=123,
    )
    await db_session.commit()

    # Act
    response = await real_app_client.get(
        "/v1/usage",
        headers=_auth_headers(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert "pagination" not in body
    data = body["data"]
    assert data["period"] == "today_utc"
    period_start = datetime.fromisoformat(data["period_start"].replace("Z", "+00:00"))
    period_end = datetime.fromisoformat(data["period_end"].replace("Z", "+00:00"))
    assert period_start.hour == 0
    assert period_start.minute == 0
    assert period_start.second == 0
    assert (period_end - period_start).total_seconds() == 86_400
    assert data["requests"] == 2
    assert data["tokens"] == 123

    by_endpoint = {row["endpoint"]: row for row in data["by_endpoint"]}
    assert by_endpoint["/v1/kap/notifications"]["requests"] == 1
    assert by_endpoint["/v1/kap/notifications"]["tokens"] == 0
    summary = by_endpoint["/v1/kap/notifications/{notification_id}/summary"]
    assert summary["requests"] == 1
    assert summary["tokens"] == 123


@pytest.mark.integration
async def test_get_usage_returns_401_when_api_key_missing(
    real_app_client: AsyncClient,
) -> None:
    # Act
    response = await real_app_client.get("/v1/usage")

    # Assert
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"
