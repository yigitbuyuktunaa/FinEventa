"""Integration tests for /v1/kap/notifications endpoints.

Tests hit the real FastAPI app (app.main.app) via httpx ASGI transport.
A real PostgreSQL test DB and real Redis instance are used through
dependency overrides injected by the real_app_client fixture.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey, KapNotification

# ---------------------------------------------------------------------------
# GET /v1/kap/notifications
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_list_notifications_returns_envelope_with_desc_ordering_when_called(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert "data" in body
    assert "pagination" in body
    assert "disclaimer" in body
    assert body["pagination"]["total"] == 8
    assert body["data"][0]["source_url"].startswith("https://www.kap.org.tr/tr/Bildirim/")

    # published_at must be descending
    published_ats = [item["published_at"] for item in body["data"]]
    assert published_ats == sorted(published_ats, reverse=True)


@pytest.mark.integration
async def test_list_notifications_filters_by_ticker_when_provided(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications",
        params={"ticker": "THYAO"},
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 2
    assert all(item["ticker"] == "THYAO" for item in body["data"])


@pytest.mark.integration
async def test_list_notifications_filters_by_half_open_date_range_when_from_and_to_provided(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange -- base_time = 2026-05-01 12:00 UTC; notifications on days 0..4
    # [day1, day3) -> days 1 and 2 included, day 0 and day 3+ excluded
    base_time = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
    from_dt = (base_time + timedelta(days=1)).isoformat()
    to_dt = (base_time + timedelta(days=3)).isoformat()
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications",
        params={"from": from_dt, "to": to_dt},
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    # day1: KAP-002 (AKBNK), KAP-004 (GARAN); day2: KAP-003 (AKBNK), KAP-005 (GARAN) = 4
    assert body["pagination"]["total"] == 4


@pytest.mark.integration
async def test_list_notifications_filters_by_enrichment_status_when_provided(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications",
        params={"enrichment_status": "pending"},
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert -- fixture: KAP-002 (AKBNK pending), KAP-004 (GARAN pending), KAP-007 (THYAO pending)
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 3
    assert all(item["enrichment_status"] == "pending" for item in body["data"])


@pytest.mark.integration
async def test_list_notifications_returns_400_when_enrichment_status_invalid(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications",
        params={"enrichment_status": "superseded"},
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_request"


@pytest.mark.integration
async def test_list_notifications_returns_400_when_from_after_or_equal_to(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange -- from >= to must be rejected
    base_time = datetime(2026, 5, 3, 12, 0, 0, tzinfo=UTC)
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications",
        params={
            "from": base_time.isoformat(),
            "to": (base_time - timedelta(hours=1)).isoformat(),
        },
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_request"


@pytest.mark.integration
async def test_list_notifications_returns_400_when_from_is_naive_datetime(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange -- AwareDatetime rejects naive ISO strings; handler converts 422 -> 400
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications",
        params={"from": "2026-05-01T12:00:00"},  # no timezone offset
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_request"


@pytest.mark.integration
async def test_list_notifications_accepts_tz_aware_iso8601_datetime(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange -- well-formed timezone-aware datetime must succeed
    full_key, _ = seeded_api_key
    base_time = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
    # Use +00:00 suffix (common ISO 8601 alternative to "Z")
    from_param = base_time.strftime("%Y-%m-%dT%H:%M:%S+00:00")
    to_param = (base_time + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%S+00:00")

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications",
        params={"from": from_param, "to": to_param},
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert -- request succeeds; all 8 notifications fall within [day0, day5)
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 8


@pytest.mark.integration
async def test_list_notifications_paginates_with_next_url_preserving_filters(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange -- 3 AKBNK notifications, page of 2; next URL must carry ticker filter
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications",
        params={"ticker": "AKBNK", "limit": 2, "offset": 0},
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    pagination = body["pagination"]
    assert pagination["total"] == 3
    assert len(body["data"]) == 2
    assert pagination["next"] is not None
    assert "AKBNK" in pagination["next"]
    assert "offset=2" in pagination["next"]


# ---------------------------------------------------------------------------
# GET /v1/kap/notifications/{id}
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_get_notification_returns_detail_with_enrichment_when_enrichment_exists(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
    db_session: AsyncSession,
) -> None:
    # Arrange -- KAP-001 (AKBNK, done) has an enrichment record.
    # Capture the id while the identity map is warm, then expire so the HTTP
    # handler hits the DB fresh (selectinload requires a real SELECT to resolve
    # the relationship; if the session cache has the object, SQLAlchemy skips
    # the SELECT and returns the cached shell with enrichment=None).
    full_key, _ = seeded_api_key
    kap_001_id = next(n.id for n in seeded_notifications if n.kap_id == "KAP-001")
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/kap/notifications/{kap_001_id}",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    data = body["data"]
    assert data["id"] == kap_001_id
    assert data["ticker"] == "AKBNK"
    assert data["enrichment"] is not None
    assert data["enrichment"]["summary_tr"] == "Akbank Q1 ozeti."
    assert data["source_url"] == "https://www.kap.org.tr/tr/Bildirim/KAP-001"
    # raw_html must NOT be in the response
    assert "raw_html" not in data
    # detail endpoint excludes pagination field
    assert "pagination" not in body


@pytest.mark.integration
async def test_get_notification_returns_detail_with_null_enrichment_when_absent(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange -- KAP-002 (AKBNK, pending) has no enrichment record
    full_key, _ = seeded_api_key
    kap_002 = next(n for n in seeded_notifications if n.kap_id == "KAP-002")

    # Act
    response = await real_app_client.get(
        f"/v1/kap/notifications/{kap_002.id}",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    data = body["data"]
    assert data["enrichment"] is None
    assert data["enrichment_status"] == "pending"
    assert data["source_url"] == "https://www.kap.org.tr/tr/Bildirim/KAP-002"


# ---------------------------------------------------------------------------
# GET /v1/kap/notifications/latest
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_latest_notifications_returns_done_rows_by_default(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications/latest",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert "pagination" not in body
    assert [item["kap_id"] for item in body["data"]] == ["KAP-001"]
    assert all(item["enrichment_status"] == "done" for item in body["data"])
    assert all(item["enrichment"] is not None for item in body["data"])


@pytest.mark.integration
async def test_latest_notifications_filters_by_category_when_provided(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications/latest",
        params={"category": "financial_report"},
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    assert [item["kap_id"] for item in response.json()["data"]] == ["KAP-001"]


@pytest.mark.integration
async def test_latest_notifications_returns_400_when_category_invalid(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications/latest",
        params={"category": "finansal_sonuc"},
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


@pytest.mark.integration
async def test_get_notification_returns_404_when_id_does_not_exist(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications/999999999",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "not_found"


# ---------------------------------------------------------------------------
# Regression: KAP namespace must not surface non-KAP rows (PR-4 backward compat)
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_kap_list_excludes_sec_rows(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- multi_source_seed inserts 3 KAP + 2 SEC rows; KAP list must only show 3.
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/kap/notifications",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 3
    assert all(item["source"] == "kap" for item in body["data"])


@pytest.mark.integration
async def test_kap_get_by_id_returns_404_for_sec_notification(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- use the first SEC notification's internal id
    full_key, _ = seeded_api_key
    sec_id = multi_source_seed["sec_edgar"][0]

    # Act
    response = await real_app_client.get(
        f"/v1/kap/notifications/{sec_id}",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert -- SEC row must not be accessible via /v1/kap namespace
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
