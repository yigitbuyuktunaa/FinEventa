"""Integration tests for GET /v1/filings/{filing_id}/extraction.

Tests hit the real FastAPI app via httpx ASGI transport with a real
PostgreSQL test DB and real Redis instance (injected by real_app_client and
conftest.py fixtures).

The integration harness shares the test's db_session with the app (get_session
is overridden). After seeding we call db_session.expire_all() so the app's
request reads the rows fresh from the DB rather than from the identity map
(which can otherwise hide a just-created extraction row). Object ids are captured
as plain ints BEFORE expire_all so the URLs and assertions never trigger an async
lazy-load on an expired attribute.

Coverage:
  - 200 computed: fields, evidence, confidence, and extraction disclaimer present.
  - 200 not_applicable: null fields with reason.
  - 200 pending: no extraction row at all, reason present.
  - 200 unavailable: unavailable_reason surfaced in reason field.
  - 404 for a missing filing id.
  - disclaimer always present in the data payload (not at the Envelope level).

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey, KapNotification
from app.db.repositories.extractions import FilingExtractionRepository
from app.db.repositories.kap import KapNotificationRepository
from app.schemas.extractions import EXTRACTION_DISCLAIMER


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


async def _seed_notification(
    db_session: AsyncSession,
    *,
    ext_id: str,
    ticker: str = "AAPL",
    subject: str = "Test filing",
    published_at: datetime | None = None,
) -> KapNotification:
    """Insert a minimal SEC EDGAR notification."""
    if published_at is None:
        published_at = datetime(2025, 3, 1, 10, 0, 0, tzinfo=UTC)
    notif_repo = KapNotificationRepository(db_session)
    return await notif_repo.upsert(
        source="sec_edgar",
        external_id=ext_id,
        kap_id=None,
        ticker=ticker,
        subject=subject,
        content="Test content for extraction endpoint test.",
        raw_html=None,
        pdf_urls=[],
        published_at=published_at,
        filing_type="8-K",
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def _base_time() -> datetime:
    return datetime(2025, 3, 1, 10, 0, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_extraction_returns_computed_when_row_is_computed(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
    _base_time: datetime,
) -> None:
    # Arrange: seed a notification with a computed extraction row.
    full_key, _ = seeded_api_key

    filing = await _seed_notification(
        db_session,
        ext_id="0000320193-25-ext-comp-001",
        ticker="AAPL",
        subject="Apple dividend announcement",
        published_at=_base_time,
    )
    await db_session.flush()

    extraction_repo = FilingExtractionRepository(db_session)
    await extraction_repo.upsert(
        notification_id=filing.id,
        status="computed",
        extraction_type="dividend",
        fields={"amount_per_share": 0.25, "currency": "USD", "dividend_kind": "cash"},
        evidence={
            "amount_per_share": "a cash dividend of $0.25 per share",
            "currency": "payable in USD",
        },
        schema_version="v1",
        confidence_score=0.92,
        ai_model="claude-haiku-4-5",
        ai_cost_usd=0.0005,
        prompt_version="v1",
    )

    # Capture id as plain int BEFORE expire_all.
    filing_id: int = filing.id
    await db_session.commit()
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{filing_id}/extraction",
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert "pagination" not in body

    data = body["data"]
    assert data["filing_id"] == filing_id
    assert data["status"] == "computed"
    assert data["extraction_type"] == "dividend"
    assert data["fields"] == {"amount_per_share": 0.25, "currency": "USD", "dividend_kind": "cash"}
    assert "amount_per_share" in data["evidence"]
    assert data["confidence"] is not None
    assert abs(data["confidence"] - 0.92) < 0.001
    assert data["schema_version"] == "v1"
    assert data["reason"] is None
    assert data["disclaimer"] == EXTRACTION_DISCLAIMER


@pytest.mark.integration
async def test_extraction_returns_not_applicable_when_row_status_is_not_applicable(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
    _base_time: datetime,
) -> None:
    # Arrange: seed a notification with a not_applicable extraction row.
    full_key, _ = seeded_api_key

    filing = await _seed_notification(
        db_session,
        ext_id="0000320193-25-ext-na-001",
        ticker="AAPL",
        subject="Apple general announcement",
        published_at=_base_time,
    )
    await db_session.flush()

    extraction_repo = FilingExtractionRepository(db_session)
    await extraction_repo.upsert(
        notification_id=filing.id,
        status="not_applicable",
    )

    filing_id: int = filing.id
    await db_session.commit()
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{filing_id}/extraction",
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["filing_id"] == filing_id
    assert data["status"] == "not_applicable"
    assert data["fields"] is None
    assert data["evidence"] is None
    assert data["confidence"] is None
    assert data["reason"] is not None
    assert len(data["reason"]) > 0
    assert data["disclaimer"] == EXTRACTION_DISCLAIMER


@pytest.mark.integration
async def test_extraction_returns_pending_when_no_extraction_row_exists(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
    _base_time: datetime,
) -> None:
    # Arrange: seed only a notification, no extraction row.
    full_key, _ = seeded_api_key

    filing = await _seed_notification(
        db_session,
        ext_id="0000320193-25-ext-pend-001",
        ticker="MSFT",
        subject="Microsoft pending extraction test",
        published_at=_base_time,
    )

    filing_id: int = filing.id
    await db_session.commit()
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{filing_id}/extraction",
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["filing_id"] == filing_id
    assert data["status"] == "pending"
    assert data["fields"] is None
    assert data["evidence"] is None
    assert data["confidence"] is None
    assert data["reason"] is not None
    assert "extraction" in data["reason"]
    assert data["disclaimer"] == EXTRACTION_DISCLAIMER


@pytest.mark.integration
async def test_extraction_returns_unavailable_with_reason_when_row_status_is_unavailable(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
    _base_time: datetime,
) -> None:
    # Arrange: seed a notification with an unavailable extraction row and a reason.
    full_key, _ = seeded_api_key
    custom_reason = "AI response was not valid JSON after 3 retries"

    filing = await _seed_notification(
        db_session,
        ext_id="0000320193-25-ext-unavail-001",
        ticker="GOOGL",
        subject="Google unavailable extraction test",
        published_at=_base_time,
    )
    await db_session.flush()

    extraction_repo = FilingExtractionRepository(db_session)
    await extraction_repo.upsert(
        notification_id=filing.id,
        status="unavailable",
        unavailable_reason=custom_reason,
    )

    filing_id: int = filing.id
    await db_session.commit()
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{filing_id}/extraction",
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["filing_id"] == filing_id
    assert data["status"] == "unavailable"
    assert data["fields"] is None
    assert data["evidence"] is None
    assert data["reason"] == custom_reason
    assert data["disclaimer"] == EXTRACTION_DISCLAIMER


@pytest.mark.integration
async def test_extraction_returns_404_when_filing_not_found(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key
    nonexistent_id = 999_999_999

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{nonexistent_id}/extraction",
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
