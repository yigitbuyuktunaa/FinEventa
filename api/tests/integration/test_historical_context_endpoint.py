"""Integration tests for GET /v1/filings/{filing_id}/historical-context.

Tests hit the real FastAPI app via httpx ASGI transport with a real
PostgreSQL test DB and real Redis instance (injected by real_app_client and
conftest.py fixtures).

The integration harness shares the test's db_session with the app (get_session
is overridden). After seeding we call db_session.expire_all() so the app's
request reads the rows fresh from the DB rather than from the identity map
(which can otherwise hide a just-created enrichment). Object ids are captured as
plain ints BEFORE expire_all so the URLs and assertions never trigger an async
lazy-load on an expired attribute.

Coverage:
  - 200 full stats for a SEC filing whose cohort has enough computed reactions.
  - low-sample cohorts hide stats even when reactions exist.
  - low_confidence True/False by cohort size.
  - ticker_cut present only when the broad cohort is reliable.
  - insufficient-data (200) for a KAP filing (non-SEC, has a cohort key).
  - insufficient-data (200) for a filing with no enrichment.
  - 404 for a missing filing id.
  - disclaimer always present in the data payload.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey, KapNotification
from app.db.repositories.kap import KapEnrichmentRepository, KapNotificationRepository
from app.db.repositories.reactions import FilingReactionRepository
from app.schemas.reactions import HISTORICAL_CONTEXT_DISCLAIMER, LOW_CONFIDENCE_THRESHOLD


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


async def _seed_sec_filing_with_enrichment(
    db_session: AsyncSession,
    *,
    ticker: str,
    ext_id: str,
    event_subtype: str,
    published_at: datetime,
) -> KapNotification:
    """Insert one SEC filing with a done enrichment containing event_subtype."""
    notif_repo = KapNotificationRepository(db_session)
    enrich_repo = KapEnrichmentRepository(db_session)

    filing = await notif_repo.upsert(
        source="sec_edgar",
        external_id=ext_id,
        kap_id=None,
        ticker=ticker,
        subject=f"Test {event_subtype} filing",
        content="Test content",
        raw_html=None,
        pdf_urls=[],
        published_at=published_at,
        filing_type="8-K",
    )
    await db_session.flush()
    # Mark as enrichment=done.
    await db_session.execute(
        update(KapNotification)
        .where(KapNotification.id == filing.id)
        .values(enrichment_status="done")
    )
    await db_session.flush()
    await db_session.refresh(filing)

    await enrich_repo.create(
        notification_id=filing.id,
        summary_tr=None,
        summary_en=None,
        sentiment_score=None,
        category="corporate_action",
        event_subtype=event_subtype,
        importance="medium",
        ai_model="claude-haiku-4-5",
        ai_cost_usd=0.001,
        prompt_version="v1",
    )
    return filing


async def _seed_reaction(
    db_session: AsyncSession,
    *,
    notification_id: int,
    abnormal_return: float,
    event_date: date,
) -> None:
    """Insert a computed filing_reaction row."""
    reaction_repo = FilingReactionRepository(db_session)
    await reaction_repo.upsert(
        notification_id=notification_id,
        status="computed",
        event_date=event_date,
        prev_trading_date=event_date,
        next_trading_date=event_date + timedelta(days=1),
        benchmark="SPY",
        abnormal_return_0_1=abnormal_return,
        abnormal_return_0_0=abnormal_return * 0.5,
        unavailable_reason=None,
        computed_at=datetime.now(UTC),
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def _base_time() -> datetime:
    return datetime(2025, 1, 10, 10, 0, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_historical_context_hides_stats_when_sec_cohort_below_threshold(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
    _base_time: datetime,
) -> None:
    # Arrange: seed 5 SEC filings with the same event_subtype, all with reactions.
    # 5 < LOW_CONFIDENCE_THRESHOLD (20), so stats must stay hidden.
    full_key, _ = seeded_api_key
    event_subtype = "agm_egm"

    pivot_id: int | None = None
    for i in range(5):
        filing = await _seed_sec_filing_with_enrichment(
            db_session,
            ticker="AAPL",
            ext_id=f"0000320193-25-00{i:04d}",
            event_subtype=event_subtype,
            published_at=_base_time + timedelta(days=i),
        )
        if i == 0:
            pivot_id = filing.id
        await _seed_reaction(
            db_session,
            notification_id=filing.id,
            abnormal_return=0.01 * (i + 1),
            event_date=(_base_time + timedelta(days=i)).date(),
        )

    assert pivot_id is not None
    await db_session.commit()
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{pivot_id}/historical-context",
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    body = response.json()
    assert "pagination" not in body

    data = body["data"]
    assert data["filing_id"] == pivot_id
    assert data["window"] == "0_1"
    assert data["sample_size"] == 5
    assert data["stats"] is None
    assert data["ticker_cut"] is None
    assert data["low_confidence"] is True
    assert data["reason"] == "cohort sample size below reliability threshold"
    assert data["disclaimer"] == HISTORICAL_CONTEXT_DISCLAIMER
    # Cohort should reflect event_subtype basis
    assert data["cohort"]["basis"] == "event_subtype"
    assert data["cohort"]["value"] == event_subtype
    assert data["cohort"]["source"] == "sec_edgar"


@pytest.mark.integration
async def test_historical_context_low_confidence_false_when_large_cohort(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
    _base_time: datetime,
) -> None:
    # Arrange: seed LOW_CONFIDENCE_THRESHOLD filings to make low_confidence=False.
    full_key, _ = seeded_api_key
    event_subtype = "share_buyback"

    pivot_id: int | None = None
    for i in range(LOW_CONFIDENCE_THRESHOLD):
        filing = await _seed_sec_filing_with_enrichment(
            db_session,
            ticker="MSFT",
            ext_id=f"0000789019-25-{i:05d}",
            event_subtype=event_subtype,
            published_at=_base_time + timedelta(days=i),
        )
        if i == 0:
            pivot_id = filing.id
        await _seed_reaction(
            db_session,
            notification_id=filing.id,
            abnormal_return=0.005 * (i + 1),
            event_date=(_base_time + timedelta(days=i)).date(),
        )

    assert pivot_id is not None
    await db_session.commit()
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{pivot_id}/historical-context",
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["sample_size"] == LOW_CONFIDENCE_THRESHOLD
    assert data["stats"] is not None
    assert data["stats"]["mean"] is not None
    assert data["low_confidence"] is False
    assert data["reason"] is None


@pytest.mark.integration
async def test_historical_context_ticker_cut_present_when_reliable_cohort_has_ticker_reactions(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
    _base_time: datetime,
) -> None:
    # Arrange: 20 filings of the same event_subtype, with 10 AAPL reactions.
    # ticker_cut for the pivot (AAPL) should be present once the broad cohort is reliable.
    full_key, _ = seeded_api_key
    event_subtype = "capital_increase"

    pivot_id: int | None = None
    for i in range(LOW_CONFIDENCE_THRESHOLD):
        ticker = "AAPL" if i < 10 else "MSFT"
        filing = await _seed_sec_filing_with_enrichment(
            db_session,
            ticker=ticker,
            ext_id=f"0000000000-25-{i:05d}",
            event_subtype=event_subtype,
            published_at=_base_time + timedelta(days=i),
        )
        if i == 0:
            pivot_id = filing.id
        await _seed_reaction(
            db_session,
            notification_id=filing.id,
            abnormal_return=0.01 * (i + 1),
            event_date=(_base_time + timedelta(days=i)).date(),
        )

    assert pivot_id is not None
    await db_session.commit()
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{pivot_id}/historical-context",
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["sample_size"] == LOW_CONFIDENCE_THRESHOLD
    assert data["stats"] is not None
    assert data["low_confidence"] is False
    # ticker_cut is non-null because AAPL has reactions in a reliable broad cohort.
    assert data["ticker_cut"] is not None
    assert data["ticker_cut"]["mean"] is not None


@pytest.mark.integration
async def test_historical_context_insufficient_data_when_kap_filing(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
    _base_time: datetime,
) -> None:
    # Arrange: a KAP filing WITH an enrichment (so it has a cohort key), but
    # reactions only exist for sec_edgar -> empty cohort -> non-SEC-source reason.
    full_key, _ = seeded_api_key
    notif_repo = KapNotificationRepository(db_session)
    enrich_repo = KapEnrichmentRepository(db_session)

    kap_filing = await notif_repo.upsert(
        source="kap",
        kap_id="KAP-HC-001",
        ticker="AKBNK",
        subject="KAP historical context test",
        content="Content",
        raw_html=None,
        pdf_urls=[],
        published_at=_base_time,
    )
    await db_session.flush()
    await db_session.execute(
        update(KapNotification)
        .where(KapNotification.id == kap_filing.id)
        .values(enrichment_status="done")
    )
    await db_session.flush()
    await db_session.refresh(kap_filing)

    await enrich_repo.create(
        notification_id=kap_filing.id,
        summary_tr=None,
        summary_en=None,
        sentiment_score=None,
        category="financial_report",
        event_subtype=None,
        importance="high",
        ai_model="claude-haiku-4-5",
        ai_cost_usd=0.001,
        prompt_version="v1",
    )
    kap_id = kap_filing.id
    await db_session.commit()
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{kap_id}/historical-context",
        headers=_auth(full_key),
    )

    # Assert: 200 with sample_size=0 and reason mentioning source
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["sample_size"] == 0
    assert data["stats"] is None
    assert data["ticker_cut"] is None
    assert data["reason"] is not None
    assert "source" in data["reason"]
    assert data["disclaimer"] == HISTORICAL_CONTEXT_DISCLAIMER
    assert data["low_confidence"] is True


@pytest.mark.integration
async def test_historical_context_insufficient_data_when_no_enrichment(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
    _base_time: datetime,
) -> None:
    # Arrange: a SEC filing with no enrichment record at all.
    full_key, _ = seeded_api_key
    notif_repo = KapNotificationRepository(db_session)

    filing = await notif_repo.upsert(
        source="sec_edgar",
        external_id="0000320193-25-999999",
        kap_id=None,
        ticker="AAPL",
        subject="No enrichment SEC test",
        content="Content",
        raw_html=None,
        pdf_urls=[],
        published_at=_base_time,
        filing_type="10-K",
    )
    filing_id = filing.id
    await db_session.commit()
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{filing_id}/historical-context",
        headers=_auth(full_key),
    )

    # Assert: 200 with sample_size=0, reason mentions enrichment pending
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["sample_size"] == 0
    assert data["stats"] is None
    assert data["reason"] is not None
    assert "enrichment" in data["reason"]
    assert data["disclaimer"] == HISTORICAL_CONTEXT_DISCLAIMER


@pytest.mark.integration
async def test_historical_context_returns_404_when_filing_not_found(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
) -> None:
    # Arrange
    full_key, _ = seeded_api_key
    nonexistent_id = 999_999_999

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{nonexistent_id}/historical-context",
        headers=_auth(full_key),
    )

    # Assert
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


@pytest.mark.integration
async def test_historical_context_disclaimer_always_present_in_data(
    real_app_client: AsyncClient,
    seeded_api_key: tuple[str, ApiKey],
    db_session: AsyncSession,
    _base_time: datetime,
) -> None:
    # Arrange: minimal full-stats scenario (1 SEC filing with 1 reaction).
    full_key, _ = seeded_api_key

    filing = await _seed_sec_filing_with_enrichment(
        db_session,
        ticker="GOOGL",
        ext_id="0001652044-25-000001",
        event_subtype="management_change",
        published_at=_base_time,
    )
    await _seed_reaction(
        db_session,
        notification_id=filing.id,
        abnormal_return=0.02,
        event_date=_base_time.date(),
    )
    filing_id = filing.id
    await db_session.commit()
    db_session.expire_all()

    # Act
    response = await real_app_client.get(
        f"/v1/filings/{filing_id}/historical-context",
        headers=_auth(full_key),
    )

    # Assert: the historical-context disclaimer lives in the data payload.
    # (The Envelope's top-level disclaimer is the global API disclaimer, a
    # different string, so we assert on data.disclaimer specifically.)
    assert response.status_code == 200
    body = response.json()
    assert body["data"]["disclaimer"] == HISTORICAL_CONTEXT_DISCLAIMER
