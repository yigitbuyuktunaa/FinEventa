"""Integration tests for /v1/companies endpoints.

Tests hit the real FastAPI app (app.main.app) via httpx ASGI transport.
A real PostgreSQL test DB and real Redis instance are used through
dependency overrides injected by the real_app_client fixture.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

import pytest
from httpx import AsyncClient

from app.db.models import ApiKey, Company

# ---------------------------------------------------------------------------
# GET /v1/companies
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_list_companies_returns_envelope_with_data_and_pagination_when_called(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_companies: list[Company],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/companies",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert "data" in body
    assert "pagination" in body
    assert "disclaimer" in body
    pagination = body["pagination"]
    assert pagination["total"] == 5
    assert pagination["limit"] == 50
    assert pagination["offset"] == 0
    assert len(body["data"]) == 5


@pytest.mark.integration
async def test_list_companies_filters_by_sector_when_query_param_provided(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_companies: list[Company],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/companies",
        params={"sector": "Banking"},
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 2
    returned_tickers = {c["ticker"] for c in body["data"]}
    assert returned_tickers == {"AKBNK", "GARAN"}


@pytest.mark.integration
async def test_list_companies_filters_by_search_substring_when_query_param_provided(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_companies: list[Company],
) -> None:
    # Arrange -- "koc" case-insensitive matches "Koc Holding"
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/companies",
        params={"search": "koc"},
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 1
    assert body["data"][0]["ticker"] == "KCHOL"


@pytest.mark.integration
async def test_list_companies_paginates_with_next_url_preserving_filters_when_limit_offset_provided(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_companies: list[Company],
) -> None:
    # Arrange -- 5 companies, Banking=2; page of 1 should have next URL
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/companies",
        params={"sector": "Banking", "limit": 1, "offset": 0},
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    pagination = body["pagination"]
    assert pagination["total"] == 2
    assert len(body["data"]) == 1
    assert pagination["next"] is not None
    # next URL must carry the sector filter
    assert "sector=Banking" in pagination["next"]
    assert "offset=1" in pagination["next"]


@pytest.mark.integration
async def test_list_companies_returns_400_envelope_when_search_below_min_length(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_companies: list[Company],
) -> None:
    # Arrange -- search param requires min_length=2; single char should fail
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/companies",
        params={"search": "a"},
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_request"


@pytest.mark.integration
async def test_list_companies_returns_400_when_offset_above_upper_cap(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_companies: list[Company],
) -> None:
    # Arrange -- offset max=100_000; 100_001 must fail
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/companies",
        params={"offset": 100_001},
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_request"


@pytest.mark.integration
async def test_list_companies_returns_401_when_api_key_missing(
    real_app_client: AsyncClient,
    seeded_companies: list[Company],
) -> None:
    # Arrange -- no Authorization header

    # Act
    response = await real_app_client.get("/v1/companies")

    # Assert
    assert response.status_code == 401
    error = response.json()["error"]
    assert error["code"] == "invalid_api_key"


# ---------------------------------------------------------------------------
# GET /v1/companies/{ticker}
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_get_company_returns_envelope_without_pagination_field_when_ticker_exists(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_companies: list[Company],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/companies/AKBNK",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert body["data"]["ticker"] == "AKBNK"
    assert body["data"]["name"] == "Akbank T.A.S."
    assert body["data"]["sector"] == "Banking"
    # detail endpoint excludes pagination field
    assert "pagination" not in body


@pytest.mark.integration
async def test_get_company_returns_404_envelope_when_ticker_not_found(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_companies: list[Company],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/companies/XXXXXX",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "not_found"


@pytest.mark.integration
async def test_get_company_returns_400_envelope_when_ticker_has_invalid_chars(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    seeded_companies: list[Company],
) -> None:
    # Arrange -- ticker pattern ^[A-Z0-9]+$; lowercase must fail at FastAPI validation
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/companies/akbnk",
        headers={"Authorization": f"Bearer {full_key}"},
    )

    # Assert
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
