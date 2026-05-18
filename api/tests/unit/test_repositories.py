"""Unit/integration tests for CompanyRepository and KapNotificationRepository.

These tests require a live test PostgreSQL database (TEST_DATABASE_URL env var).
They are marked @pytest.mark.integration and are skipped automatically when
the database is unreachable.

Each test receives a fresh schema via the db_session fixture (drop_all +
create_all before every test), so there is no inter-test state.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Company, KapNotification
from app.db.repositories.companies import CompanyRepository
from app.db.repositories.kap import (
    ENRICHMENT_STATUSES,
    KapEnrichmentRepository,
    KapNotificationRepository,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _utc_now() -> datetime:
    return datetime.now(UTC)


async def _insert_company(session: AsyncSession, ticker: str = "AKBNK") -> Company:
    """Upsert a company row and commit."""
    repo = CompanyRepository(session)
    company = await repo.upsert(
        ticker=ticker,
        name=f"{ticker} Test Company",
        sector="Banking",
        market="BIST100",
    )
    await session.commit()
    return company


async def _insert_notification(
    session: AsyncSession,
    kap_id: str = "KAP001",
    ticker: str | None = None,
) -> KapNotification:
    """Upsert a notification row and commit.

    When ticker is provided, the company row is inserted first to satisfy the
    FK constraint on kap_notifications.ticker -> companies.ticker.
    """
    if ticker is not None:
        company_repo = CompanyRepository(session)
        await company_repo.upsert(
            ticker=ticker,
            name=f"{ticker} Test Company",
            sector="Finance",
            market="BIST",
        )
        await session.commit()

    repo = KapNotificationRepository(session)
    notif = await repo.upsert(
        kap_id=kap_id,
        ticker=ticker,
        subject="Test subject",
        content="Test content",
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
    )
    await session.commit()
    return notif


# ---------------------------------------------------------------------------
# CompanyRepository
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_company_repository_upsert_inserts_new_company(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = CompanyRepository(db_session)

    # Act
    await repo.upsert(
        ticker="THYAO",
        name="Türk Hava Yolları A.O.",
        sector="Aviation",
        market="BIST100",
    )
    await db_session.commit()

    # Assert
    fetched = await repo.get_by_ticker("THYAO")
    assert fetched is not None
    assert fetched.ticker == "THYAO"
    assert fetched.name == "Türk Hava Yolları A.O."
    assert fetched.sector == "Aviation"


@pytest.mark.integration
async def test_company_repository_upsert_updates_existing_company(
    db_session: AsyncSession,
) -> None:
    # Arrange -- insert initial record
    repo = CompanyRepository(db_session)
    await repo.upsert(ticker="EREGL", name="Old Name", sector="Steel", market="BIST100")
    await db_session.commit()

    # Act -- upsert with new name (same ticker)
    await repo.upsert(
        ticker="EREGL", name="Ereğli Demir ve Çelik", sector="Steel", market="BIST100"
    )
    await db_session.commit()

    # Assert
    fetched = await repo.get_by_ticker("EREGL")
    assert fetched is not None
    assert fetched.name == "Ereğli Demir ve Çelik"


@pytest.mark.integration
async def test_company_repository_get_by_ticker_returns_none_when_not_found(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = CompanyRepository(db_session)

    # Act
    result = await repo.get_by_ticker("NONEXISTENT")

    # Assert
    assert result is None


@pytest.mark.integration
async def test_company_repository_list_all_returns_companies_ordered_by_ticker(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = CompanyRepository(db_session)
    for ticker in ["THYAO", "AKBNK", "EREGL"]:
        await repo.upsert(ticker=ticker, name=f"{ticker} Inc", sector="Finance", market="BIST")
    await db_session.commit()

    # Act
    companies = await repo.list_all()

    # Assert
    tickers = [c.ticker for c in companies]
    assert tickers == sorted(tickers)


@pytest.mark.integration
async def test_company_repository_list_by_sector_filters_correctly(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = CompanyRepository(db_session)
    await repo.upsert(ticker="AKBNK", name="Akbank", sector="Banking", market="BIST100")
    await repo.upsert(ticker="THYAO", name="THY", sector="Aviation", market="BIST100")
    await db_session.commit()

    # Act
    banking = await repo.list_by_sector("Banking")

    # Assert
    assert len(banking) == 1
    assert banking[0].ticker == "AKBNK"


# ---------------------------------------------------------------------------
# KapNotificationRepository
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_kap_notification_repository_upsert_creates_with_pending_status(
    db_session: AsyncSession,
) -> None:
    # Arrange -- insert company first to satisfy FK constraint
    company_repo = CompanyRepository(db_session)
    await company_repo.upsert(ticker="AKBNK", name="Akbank", sector="Banking", market="BIST100")
    await db_session.commit()

    repo = KapNotificationRepository(db_session)

    # Act
    notif = await repo.upsert(
        kap_id="736501",
        ticker="AKBNK",
        subject="Finansal Tablolar",
        content="Q1 2026 sonuçları",
        raw_html=None,
        pdf_urls=["https://example.com/file.pdf"],
        published_at=_utc_now(),
    )
    await db_session.commit()

    # Assert
    assert notif.kap_id == "736501"
    assert notif.enrichment_status == "pending"
    assert notif.ticker == "AKBNK"


@pytest.mark.integration
async def test_kap_notification_repository_upsert_does_not_reset_enrichment_status(
    db_session: AsyncSession,
) -> None:
    # Arrange -- insert company first to satisfy FK constraint
    company_repo = CompanyRepository(db_session)
    await company_repo.upsert(
        ticker="THYAO", name="Turk Hava Yollari", sector="Aviation", market="BIST100"
    )
    await db_session.commit()

    # Arrange -- insert and then manually mark as done
    repo = KapNotificationRepository(db_session)
    notif = await repo.upsert(
        kap_id="736502",
        ticker="THYAO",
        subject="Özel Durum",
        content="Yönetim kararı",
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
    )
    await db_session.commit()

    await repo.mark_enrichment_status(notif.id, "done")
    await db_session.commit()

    # Act -- re-scrape the same kap_id (simulates re-polling)
    await repo.upsert(
        kap_id="736502",
        ticker="THYAO",
        subject="Özel Durum (güncellendi)",
        content="Yönetim kararı - güncelleme",
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
    )
    await db_session.commit()

    # Assert -- critical invariant: enrichment_status must still be 'done'
    refreshed = await repo.get_by_kap_id("736502")
    assert refreshed is not None
    assert refreshed.enrichment_status == "done", (
        "Re-scraping must not reset enrichment_status from 'done' to 'pending'"
    )


@pytest.mark.integration
async def test_kap_notification_repository_get_by_kap_id_returns_none_when_not_found(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = KapNotificationRepository(db_session)

    # Act
    result = await repo.get_by_kap_id("NONEXISTENT-KAP-ID")

    # Assert
    assert result is None


@pytest.mark.integration
async def test_kap_notification_repository_list_recent_returns_most_recent_first(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = KapNotificationRepository(db_session)
    older = datetime(2026, 5, 9, 8, 0, 0, tzinfo=UTC)
    newer = datetime(2026, 5, 9, 10, 0, 0, tzinfo=UTC)

    await repo.upsert(
        kap_id="T001",
        ticker=None,
        subject="Old",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=older,
    )
    await repo.upsert(
        kap_id="T002",
        ticker=None,
        subject="New",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=newer,
    )
    await db_session.commit()

    # Act
    results = await repo.list_recent(ticker=None, limit=10, offset=0)

    # Assert -- newer notification must come first
    assert results[0].kap_id == "T002"
    assert results[1].kap_id == "T001"


@pytest.mark.integration
async def test_kap_notification_repository_list_recent_filters_by_ticker(
    db_session: AsyncSession,
) -> None:
    # Arrange -- insert companies first to satisfy FK constraint
    company_repo = CompanyRepository(db_session)
    await company_repo.upsert(ticker="AKBNK", name="Akbank", sector="Banking", market="BIST100")
    await company_repo.upsert(ticker="THYAO", name="THY", sector="Aviation", market="BIST100")
    await db_session.commit()

    repo = KapNotificationRepository(db_session)
    await repo.upsert(
        kap_id="T003",
        ticker="AKBNK",
        subject="A",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
    )
    await repo.upsert(
        kap_id="T004",
        ticker="THYAO",
        subject="B",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
    )
    await db_session.commit()

    # Act
    akbnk_results = await repo.list_recent(ticker="AKBNK", limit=10, offset=0)

    # Assert
    assert all(n.ticker == "AKBNK" for n in akbnk_results)
    assert len(akbnk_results) == 1


@pytest.mark.integration
async def test_kap_notification_repository_list_pending_enrichment_excludes_done(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = KapNotificationRepository(db_session)
    pending_notif = await repo.upsert(
        kap_id="T005",
        ticker=None,
        subject="Pending",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
    )
    done_notif = await repo.upsert(
        kap_id="T006",
        ticker=None,
        subject="Done",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
    )
    await db_session.commit()

    await repo.mark_enrichment_status(done_notif.id, "done")
    await db_session.commit()

    # Act
    pending = await repo.list_pending_enrichment(limit=10)

    # Assert
    pending_ids = [n.id for n in pending]
    assert pending_notif.id in pending_ids
    assert done_notif.id not in pending_ids


@pytest.mark.integration
async def test_kap_notification_repository_mark_enrichment_status_raises_on_invalid_status(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif = await _insert_notification(db_session, kap_id="T007")
    repo = KapNotificationRepository(db_session)

    # Act / Assert
    with pytest.raises(ValueError, match="Invalid enrichment_status"):
        await repo.mark_enrichment_status(notif.id, "invalid_status_xyz")


@pytest.mark.integration
async def test_kap_notification_repository_mark_enrichment_status_accepts_all_valid_statuses(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = KapNotificationRepository(db_session)
    notif = await _insert_notification(db_session, kap_id="T008")

    # Act / Assert -- each valid status should not raise
    for status in ENRICHMENT_STATUSES:
        await repo.mark_enrichment_status(notif.id, status)
        await db_session.commit()

    # Assert -- last status is persisted
    refreshed = await repo.get_by_id(notif.id)
    assert refreshed is not None
    assert refreshed.enrichment_status in ENRICHMENT_STATUSES


# ---------------------------------------------------------------------------
# KapEnrichmentRepository
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_kap_enrichment_repository_create_inserts_enrichment_record(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif = await _insert_notification(db_session, kap_id="E001")
    repo = KapEnrichmentRepository(db_session)

    # Act
    await repo.create(
        notification_id=notif.id,
        summary_tr="Özet Türkçe",
        summary_en="Summary English",
        sentiment_score=0.50,
        category="financial_report",
        importance="high",
        ai_model="claude-haiku-4-5",
        ai_cost_usd=0.0028,
        prompt_version="v1",
    )
    await db_session.commit()

    # Assert
    fetched = await repo.get_by_notification_id(notif.id)
    assert fetched is not None
    assert fetched.summary_tr == "Özet Türkçe"
    assert fetched.summary_en == "Summary English"
    assert fetched.category == "financial_report"
    assert fetched.importance == "high"


@pytest.mark.integration
async def test_kap_enrichment_repository_create_raises_on_duplicate_notification_id(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif = await _insert_notification(db_session, kap_id="E002")
    repo = KapEnrichmentRepository(db_session)

    await repo.create(
        notification_id=notif.id,
        summary_tr="First",
        summary_en="First EN",
        sentiment_score=0.0,
        category="other",
        importance="low",
        ai_model="claude-haiku-4-5",
        ai_cost_usd=0.001,
        prompt_version="v1",
    )
    await db_session.commit()

    # Act / Assert -- second create for same notification_id must fail
    with pytest.raises(IntegrityError):
        await repo.create(
            notification_id=notif.id,
            summary_tr="Duplicate",
            summary_en="Duplicate EN",
            sentiment_score=0.0,
            category="other",
            importance="low",
            ai_model="claude-haiku-4-5",
            ai_cost_usd=0.001,
            prompt_version="v1",
        )
        await db_session.commit()


@pytest.mark.integration
async def test_kap_enrichment_repository_get_by_notification_id_returns_none_when_not_found(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = KapEnrichmentRepository(db_session)

    # Act
    result = await repo.get_by_notification_id(999_999_999)

    # Assert
    assert result is None


@pytest.mark.integration
async def test_kap_enrichment_repository_create_allows_null_optional_fields(
    db_session: AsyncSession,
) -> None:
    # Arrange -- sentiment_score and category are optional in the schema
    notif = await _insert_notification(db_session, kap_id="E003")
    repo = KapEnrichmentRepository(db_session)

    # Act
    await repo.create(
        notification_id=notif.id,
        summary_tr=None,
        summary_en=None,
        sentiment_score=None,
        category=None,
        importance=None,
        ai_model="claude-haiku-4-5",
        ai_cost_usd=0.0,
        prompt_version="v1",
    )
    await db_session.commit()

    # Assert
    fetched = await repo.get_by_notification_id(notif.id)
    assert fetched is not None
    assert fetched.summary_tr is None
    assert fetched.sentiment_score is None
