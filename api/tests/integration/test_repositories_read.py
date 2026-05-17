"""Integration tests for Sprint 1 read-endpoint repositories.

Covers:
  - CompanyRepository.list_filtered (filtering, searching, ordering, pagination,
    wildcard escaping, total count accuracy)
  - KapNotificationRepository.list_filtered (ticker filter, half-open date range,
    enrichment_status filter, ordering, total count accuracy)
  - KapNotificationRepository.get_by_id_with_enrichment (eager load, missing id)

All tests are @pytest.mark.integration and require a live test PostgreSQL database.
The db_session fixture drops and recreates the schema before each test.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Company, KapNotification
from app.db.repositories.companies import CompanyRepository
from app.db.repositories.kap import KapNotificationRepository

# ---------------------------------------------------------------------------
# CompanyRepository
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_list_filtered_returns_all_companies_when_no_filters_provided(
    db_session: AsyncSession,
    seeded_companies: list[Company],
) -> None:
    # Arrange
    repo = CompanyRepository(db_session)

    # Act
    companies, total = await repo.list_filtered(sector=None, search=None, limit=100, offset=0)

    # Assert
    assert total == 5
    assert len(companies) == 5


@pytest.mark.integration
async def test_list_filtered_filters_by_sector_exact_match_when_sector_provided(
    db_session: AsyncSession,
    seeded_companies: list[Company],
) -> None:
    # Arrange
    repo = CompanyRepository(db_session)

    # Act
    companies, total = await repo.list_filtered(sector="Banking", search=None, limit=100, offset=0)

    # Assert -- only AKBNK and GARAN are Banking
    assert total == 2
    assert len(companies) == 2
    tickers = {c.ticker for c in companies}
    assert tickers == {"AKBNK", "GARAN"}


@pytest.mark.integration
async def test_list_filtered_searches_ticker_and_name_with_ilike_when_search_provided(
    db_session: AsyncSession,
    seeded_companies: list[Company],
) -> None:
    # Arrange -- "ak" matches AKBNK (ticker) and "Akbank" (name)
    repo = CompanyRepository(db_session)

    # Act
    companies, total = await repo.list_filtered(sector=None, search="ak", limit=100, offset=0)

    # Assert -- AKBNK matches both ticker and name; only one row returned
    assert total == 1
    assert companies[0].ticker == "AKBNK"


@pytest.mark.integration
async def test_list_filtered_orders_by_ticker_ascending_consistently(
    db_session: AsyncSession,
    seeded_companies: list[Company],
) -> None:
    # Arrange
    repo = CompanyRepository(db_session)

    # Act
    companies, _ = await repo.list_filtered(sector=None, search=None, limit=100, offset=0)

    # Assert -- tickers must be in alphabetical order
    tickers = [c.ticker for c in companies]
    assert tickers == sorted(tickers)


@pytest.mark.integration
async def test_list_filtered_returns_correct_total_count_in_tuple_when_limit_paginates(
    db_session: AsyncSession,
    seeded_companies: list[Company],
) -> None:
    # Arrange -- request only 2 rows from 5 total
    repo = CompanyRepository(db_session)

    # Act
    companies, total = await repo.list_filtered(sector=None, search=None, limit=2, offset=0)

    # Assert -- page is limited but total reflects full result set
    assert total == 5
    assert len(companies) == 2


@pytest.mark.integration
async def test_list_filtered_treats_percent_as_literal_when_search_contains_wildcard(
    db_session: AsyncSession,
    seeded_companies: list[Company],
) -> None:
    # Arrange -- "%" is a LIKE metacharacter; must match zero rows (no ticker/name has %)
    repo = CompanyRepository(db_session)

    # Act
    companies, total = await repo.list_filtered(sector=None, search="%", limit=100, offset=0)

    # Assert -- literal "%" is not a wildcard here; no company has "%" in ticker or name
    assert total == 0
    assert companies == []


@pytest.mark.integration
async def test_list_filtered_treats_underscore_as_literal_when_search_contains_wildcard(
    db_session: AsyncSession,
    seeded_companies: list[Company],
) -> None:
    # Arrange -- "_" is a LIKE metacharacter; must match zero rows
    repo = CompanyRepository(db_session)

    # Act
    companies, total = await repo.list_filtered(sector=None, search="_", limit=100, offset=0)

    # Assert -- literal "_" should not act as a single-char wildcard
    assert total == 0
    assert companies == []


# ---------------------------------------------------------------------------
# KapNotificationRepository
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_list_filtered_filters_by_ticker_when_provided(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    repo = KapNotificationRepository(db_session)

    # Act
    notifications, total = await repo.list_filtered(
        ticker="AKBNK",
        from_date=None,
        to_date=None,
        enrichment_status=None,
        limit=100,
        offset=0,
    )

    # Assert -- fixture seeds 3 AKBNK notifications
    assert total == 3
    assert len(notifications) == 3
    assert all(n.ticker == "AKBNK" for n in notifications)


@pytest.mark.integration
async def test_list_filtered_applies_half_open_date_range_when_from_and_to_provided(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange -- base_time=2026-05-01 12:00 UTC; notifications on days 0..4.
    # Range [day 1, day 3) should include days 1 and 2, exclude day 0 and day 3+.
    base_time = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
    from_dt = base_time + timedelta(days=1)
    to_dt = base_time + timedelta(days=3)
    repo = KapNotificationRepository(db_session)

    # Act
    notifications, total = await repo.list_filtered(
        ticker=None,
        from_date=from_dt,
        to_date=to_dt,
        enrichment_status=None,
        limit=100,
        offset=0,
    )

    # Assert -- KAP-002 (day1), KAP-003 (day2), KAP-004 (day1), KAP-005 (day2) = 4 rows
    assert total == 4
    for n in notifications:
        assert n.published_at >= from_dt
        assert n.published_at < to_dt


@pytest.mark.integration
async def test_list_filtered_filters_by_enrichment_status_when_provided(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    repo = KapNotificationRepository(db_session)

    # Act
    notifications, total = await repo.list_filtered(
        ticker=None,
        from_date=None,
        to_date=None,
        enrichment_status="done",
        limit=100,
        offset=0,
    )

    # Assert -- fixture has 4 "done" notifications: KAP-001, KAP-006, KAP-008, KAP-003 is failed
    # done: KAP-001 (AKBNK), KAP-006 (GARAN), KAP-008 (THYAO)
    assert total == 3
    assert all(n.enrichment_status == "done" for n in notifications)


@pytest.mark.integration
async def test_list_filtered_orders_by_published_at_desc_with_id_tiebreak(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    repo = KapNotificationRepository(db_session)

    # Act
    notifications, _ = await repo.list_filtered(
        ticker=None,
        from_date=None,
        to_date=None,
        enrichment_status=None,
        limit=100,
        offset=0,
    )

    # Assert -- published_at DESC; when equal, id DESC
    for i in range(len(notifications) - 1):
        a = notifications[i]
        b = notifications[i + 1]
        assert a.published_at >= b.published_at
        if a.published_at == b.published_at:
            assert a.id >= b.id


@pytest.mark.integration
async def test_list_filtered_total_count_matches_unpaginated_query_results(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange -- paginate to 2 rows; total should still reflect all AKBNK notifications
    repo = KapNotificationRepository(db_session)

    # Act
    first_page, total = await repo.list_filtered(
        ticker="AKBNK",
        from_date=None,
        to_date=None,
        enrichment_status=None,
        limit=2,
        offset=0,
    )

    # Assert
    assert total == 3
    assert len(first_page) == 2


@pytest.mark.integration
async def test_get_by_id_with_enrichment_returns_eager_loaded_enrichment_when_present(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange -- KAP-001 (first notification, AKBNK done) has an enrichment record.
    # Capture the id while the session identity map is still warm.
    kap_001_id = next(n.id for n in seeded_notifications if n.kap_id == "KAP-001")
    repo = KapNotificationRepository(db_session)

    # Expire the identity map so get_by_id_with_enrichment must hit the DB and
    # execute the selectinload query; without this, SQLAlchemy returns the cached
    # KapNotification whose enrichment relationship was in noload state before the
    # enrichment row was inserted.
    db_session.expire_all()

    # Act
    result = await repo.get_by_id_with_enrichment(kap_001_id)

    # Assert
    assert result is not None
    assert result.id == kap_001_id
    assert result.enrichment is not None
    assert result.enrichment.summary_tr == "Akbank Q1 ozeti."
    assert result.enrichment.summary_en == "Akbank Q1 summary."
    assert result.enrichment.sentiment_score == pytest.approx(0.75, abs=0.01)


@pytest.mark.integration
async def test_get_by_id_with_enrichment_returns_none_when_id_does_not_exist(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    repo = KapNotificationRepository(db_session)

    # Act
    result = await repo.get_by_id_with_enrichment(999_999_999)

    # Assert
    assert result is None
