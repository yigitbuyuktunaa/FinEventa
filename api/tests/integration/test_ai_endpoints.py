"""Integration tests for stored AI enrichment result endpoints."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey, KapNotification


def _auth_headers(full_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {full_key}"}


def _notification_id(seed: list[KapNotification], kap_id: str) -> int:
    return next(notification.id for notification in seed if notification.kap_id == kap_id)


@pytest.mark.integration
async def test_get_summary_returns_stored_summary_when_enrichment_exists(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
    db_session: AsyncSession,
) -> None:
    # Arrange
    full_key, _ = seeded_api_key
    notification_id = _notification_id(seeded_notifications, "KAP-001")
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/kap/notifications/{notification_id}/summary",
        headers=_auth_headers(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert "pagination" not in body
    assert body["disclaimer"] != ""

    data = body["data"]
    assert data["notification_id"] == notification_id
    assert data["summary_tr"] == "Akbank Q1 ozeti."
    assert data["summary_en"] == "Akbank Q1 summary."
    assert data["processed_at"] is not None
    assert "prompt_version" not in data
    assert "ai_cost_usd" not in data
    assert "ai_model" not in data


@pytest.mark.integration
async def test_get_sentiment_returns_stored_sentiment_when_enrichment_exists(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
    db_session: AsyncSession,
) -> None:
    # Arrange
    full_key, _ = seeded_api_key
    notification_id = _notification_id(seeded_notifications, "KAP-001")
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/kap/notifications/{notification_id}/sentiment",
        headers=_auth_headers(full_key),
    )

    # Assert
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["notification_id"] == notification_id
    assert data["sentiment_score"] == 0.75
    assert data["processed_at"] is not None
    assert "prompt_version" not in data
    assert "summary_tr" not in data
    assert "category" not in data


@pytest.mark.integration
async def test_get_classify_returns_stored_classification_when_enrichment_exists(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
    db_session: AsyncSession,
) -> None:
    # Arrange
    full_key, _ = seeded_api_key
    notification_id = _notification_id(seeded_notifications, "KAP-001")
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/kap/notifications/{notification_id}/classify",
        headers=_auth_headers(full_key),
    )

    # Assert
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["notification_id"] == notification_id
    assert data["category"] == "financial_report"
    assert data["importance"] == "high"
    assert data["processed_at"] is not None
    assert "prompt_version" not in data
    assert "summary_tr" not in data
    assert "sentiment_score" not in data


@pytest.mark.integration
async def test_get_summary_returns_202_when_enrichment_is_not_ready(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
    db_session: AsyncSession,
) -> None:
    # Arrange -- KAP-002 is pending and has no enrichment row.
    full_key, _ = seeded_api_key
    notification_id = _notification_id(seeded_notifications, "KAP-002")
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/kap/notifications/{notification_id}/summary",
        headers=_auth_headers(full_key),
    )

    # Assert
    assert response.status_code == 202
    body = response.json()
    assert "error" not in body
    assert body["disclaimer"] != ""
    assert "pagination" not in body

    data = body["data"]
    assert data["notification_id"] == notification_id
    assert data["status"] == "pending"
    assert "not ready" in data["message"]
    assert data["retry_after_seconds"] == 30
    assert response.headers["Retry-After"] == "30"


@pytest.mark.integration
async def test_get_summary_returns_502_when_enrichment_failed(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
    db_session: AsyncSession,
) -> None:
    # Arrange -- KAP-003 has failed enrichment status and no enrichment row.
    full_key, _ = seeded_api_key
    notification_id = _notification_id(seeded_notifications, "KAP-003")
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/kap/notifications/{notification_id}/summary",
        headers=_auth_headers(full_key),
    )

    # Assert
    assert response.status_code == 502
    error = response.json()["error"]
    assert error["code"] == "upstream_error"
    assert "failed" in error["message"]


@pytest.mark.integration
async def test_get_sentiment_returns_404_when_notification_does_not_exist(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications/999999999/sentiment",
        headers=_auth_headers(full_key),
    )

    # Assert
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


@pytest.mark.integration
async def test_get_classify_returns_401_when_api_key_missing(
    real_app_client: AsyncClient,
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    notification_id = _notification_id(seeded_notifications, "KAP-001")

    # Act
    response = await real_app_client.get(f"/v1/kap/notifications/{notification_id}/classify")

    # Assert
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"
