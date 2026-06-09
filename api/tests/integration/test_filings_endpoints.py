"""Integration tests for /v1/filings endpoints.

Tests hit the real FastAPI app (app.main.app) via httpx ASGI transport.
A real PostgreSQL test DB and real Redis instance are required; both are
injected by real_app_client and multi_source_seed fixtures.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


# ---------------------------------------------------------------------------
# GET /v1/filings
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_list_filings_returns_all_sources_by_default(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- 3 KAP + 2 SEC rows seeded
    full_key, _ = seeded_api_key
    # Envelope assertion: disclaimer must be present in public API responses.
    # Single check at the top covers the contract for this endpoint family.

    # Act
    response = await real_app_client.get(
        "/v1/filings",
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert "data" in body
    assert "pagination" in body
    assert "disclaimer" in body
    assert body["pagination"]["total"] == 5
    sources = {item["source"] for item in body["data"]}
    assert "kap" in sources
    assert "sec_edgar" in sources
    # external_id must always be present (source-agnostic dedup key).
    for item in body["data"]:
        assert item["external_id"], f"external_id missing on item: {item}"


@pytest.mark.integration
async def test_list_filings_source_kap_filter_returns_only_kap(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/filings",
        params={"source": "kap"},
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 3
    assert all(item["source"] == "kap" for item in body["data"])


@pytest.mark.integration
async def test_list_filings_source_sec_edgar_filter_returns_only_sec(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/filings",
        params={"source": "sec_edgar"},
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 2
    assert all(item["source"] == "sec_edgar" for item in body["data"])


@pytest.mark.integration
async def test_list_filings_invalid_source_returns_400(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- "bloomberg" is not in the Literal union; project's error
    # handler maps FastAPI/Pydantic 422 to the domain 400 envelope.
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/filings",
        params={"source": "bloomberg"},
        headers=_auth(full_key),
    )

    # Assert -- project envelope translates Pydantic validation errors to 400.
    assert response.status_code == 400


@pytest.mark.integration
async def test_list_filings_filing_type_filter_returns_matching_rows(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- only the Apple 8-K SEC row has filing_type="8-K"
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/filings",
        params={"filing_type": "8-K"},
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 1
    assert body["data"][0]["filing_type"] == "8-K"


@pytest.mark.integration
async def test_list_filings_category_filter_inner_join_returns_enriched_rows(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- KAP-S1 has enrichment with category=financial_report
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/filings",
        params={"category": "financial_report"},
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 1
    assert body["data"][0]["source"] == "kap"


@pytest.mark.integration
async def test_list_filings_category_filter_excludes_unenriched_rows(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- KAP-S2, KAP-S3, and both SEC rows have no enrichment; they must not appear.
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/filings",
        params={"category": "dividend"},
        headers=_auth(full_key),
    )

    # Assert -- no filings enriched with "dividend" category exist
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 0
    assert body["data"] == []


@pytest.mark.integration
async def test_list_filings_combined_filters_source_and_category(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- source=kap + category=financial_report should return exactly KAP-S1
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/filings",
        params={"source": "kap", "category": "financial_report"},
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 1
    assert body["data"][0]["source"] == "kap"


@pytest.mark.integration
async def test_list_filings_pagination_total_count_accurate(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- request page of 2 from 5 total; total must stay 5
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/filings",
        params={"limit": 2, "offset": 0},
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 5
    assert len(body["data"]) == 2
    assert body["pagination"]["next"] is not None
    assert "offset=2" in body["pagination"]["next"]


@pytest.mark.integration
async def test_list_filings_from_to_validation_rejects_from_ge_to(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- from >= to must be rejected with 400
    full_key, _ = seeded_api_key
    ts = datetime(2026, 5, 12, 0, 0, 0, tzinfo=UTC)

    # Act
    response = await real_app_client.get(
        "/v1/filings",
        params={
            "from": ts.isoformat(),
            "to": (ts - timedelta(hours=1)).isoformat(),
        },
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


# ---------------------------------------------------------------------------
# GET /v1/filings/latest
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_filings_latest_endpoint_default_returns_enriched_only(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- only KAP-S1 has enrichment_status=done
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/filings/latest",
        params={"limit": 5},
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert "pagination" not in body
    assert len(body["data"]) == 1
    assert body["data"][0]["enrichment_status"] == "done"


@pytest.mark.integration
async def test_filings_latest_source_filter_returns_correct_subset(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- include_pending=True so all SEC rows are visible
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/filings/latest",
        params={"source": "sec_edgar", "include_pending": "true", "limit": 3},
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert all(item["source"] == "sec_edgar" for item in body["data"])
    assert len(body["data"]) == 2


@pytest.mark.integration
async def test_filings_latest_route_takes_precedence_over_id_route(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- /v1/filings/latest must NOT be treated as /{filing_id}=latest (422/404).
    # Route ordering bug would produce a 422 (FastAPI tries to cast "latest" to int).
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/filings/latest",
        headers=_auth(full_key),
    )

    # Assert -- must be a valid response, NOT a 422 or 404
    assert response.status_code == 200
    assert "data" in response.json()


# ---------------------------------------------------------------------------
# GET /v1/filings/{id}
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_get_filing_by_id_returns_detail_with_enrichment(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
    db_session: AsyncSession,
) -> None:
    # Arrange -- KAP-S1 (id index 0 in kap list) has a financial_report enrichment
    full_key, _ = seeded_api_key
    filing_id = multi_source_seed["kap"][0]
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{filing_id}",
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert "pagination" not in body
    data = body["data"]
    assert data["id"] == filing_id
    assert data["enrichment"] is not None
    assert data["enrichment"]["category"] == "financial_report"
    assert "raw_html" not in data


@pytest.mark.integration
async def test_get_filing_by_id_returns_sec_filing_detail(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange -- SEC row from multi_source_seed
    full_key, _ = seeded_api_key
    sec_filing_id = multi_source_seed["sec_edgar"][0]

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{sec_filing_id}",
        headers=_auth(full_key),
    )

    # Assert -- SEC filing accessible via /v1/filings (unlike /v1/kap which would 404)
    assert response.status_code == 200
    body = response.json()
    data = body["data"]
    assert data["id"] == sec_filing_id
    assert data["source"] == "sec_edgar"
    assert data["filing_type"] == "8-K"
    assert data["external_id"], "SEC filing must expose external_id (accession number)"
    # PR-6: SEC source_url is now built from accession number (CIK extract + EDGAR archive URL).
    assert data["source_url"].startswith("https://www.sec.gov/Archives/edgar/data/")
    assert data["source_url"].endswith("-index.htm")


@pytest.mark.integration
async def test_get_filing_returns_404_when_not_found(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key

    # Act
    response = await real_app_client.get(
        "/v1/filings/999999999",
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


@pytest.mark.integration
async def test_get_filing_summary_payload_parity_with_kap_endpoint(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    multi_source_seed: dict[str, list[int]],
    db_session: AsyncSession,
) -> None:
    # Arrange -- same enriched notification accessed via both namespaces
    full_key, _ = seeded_api_key
    filing_id = multi_source_seed["kap"][0]
    db_session.expire_all()

    # Act
    filings_response = await real_app_client.get(
        f"/v1/filings/{filing_id}/summary",
        headers=_auth(full_key),
    )
    db_session.expire_all()
    kap_response = await real_app_client.get(
        f"/v1/kap/notifications/{filing_id}/summary",
        headers=_auth(full_key),
    )

    # Assert -- both must return 200 and identical data payloads
    assert filings_response.status_code == 200
    assert kap_response.status_code == 200
    assert filings_response.json()["data"] == kap_response.json()["data"]
