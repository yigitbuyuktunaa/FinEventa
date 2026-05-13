"""Integration tests for the KapScraper end-to-end flow.

These tests exercise the full path:
  fixture file -> parse -> upsert -> live PostgreSQL

They are marked @pytest.mark.integration and skipped automatically when the
test database is unreachable.

Design note: The kap_notifications table has a FK on ticker -> companies.ticker
(ON DELETE SET NULL).  In production the companies seed script runs before the
scraper.  In tests we seed the companies that appear in the fixture file before
every scraper test.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from pathlib import Path

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KapNotification
from app.db.repositories.companies import CompanyRepository
from app.db.repositories.kap import KapNotificationRepository
from app.services.kap_scraper import KapScraper

# Tickers that appear in the JSON and HTML fixtures.
# Must be seeded into the companies table before any scraper test.
_FIXTURE_TICKERS = ["AKBNK", "THYAO", "EREGL", "GARAN", "BIMAS"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_scraper(fixture_dir: Path, session: AsyncSession) -> KapScraper:
    """Return a KapScraper in fixture mode backed by a real DB session."""
    mock_client = httpx.AsyncClient()
    repo = KapNotificationRepository(session)
    return KapScraper(mock_client, repo, fixture_dir=fixture_dir)


async def _seed_companies(session: AsyncSession) -> None:
    """Insert the companies referenced by the fixture notifications."""
    repo = CompanyRepository(session)
    for ticker in _FIXTURE_TICKERS:
        await repo.upsert(
            ticker=ticker,
            name=f"{ticker} Test Company",
            sector="Finance",
            market="BIST100",
        )
    await session.commit()


# ---------------------------------------------------------------------------
# Scraper flow integration
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_scraper_run_once_in_fixture_mode_inserts_notifications(
    db_session: AsyncSession,
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    await _seed_companies(db_session)
    scraper = _make_scraper(kap_fixture_dir, db_session)

    # Act
    result = await scraper.run_once(limit=50)
    await db_session.commit()

    # Assert -- the JSON fixture has 5 notifications
    all_notifs_result = await db_session.execute(select(KapNotification))
    all_notifs = list(all_notifs_result.scalars().all())

    assert result.fetched == 5
    assert result.inserted == 5
    assert result.updated == 0
    assert result.failed == 0
    assert len(all_notifs) == 5


@pytest.mark.integration
async def test_scraper_run_once_is_idempotent_when_run_twice(
    db_session: AsyncSession,
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    await _seed_companies(db_session)
    scraper = _make_scraper(kap_fixture_dir, db_session)

    # Act -- first run inserts
    first = await scraper.run_once(limit=50)
    await db_session.commit()

    # Act -- second run sees existing rows
    second = await scraper.run_once(limit=50)
    await db_session.commit()

    # Assert -- second run must update, not insert
    assert first.inserted == 5
    assert second.inserted == 0
    assert second.updated == 5
    assert second.failed == 0

    # Assert -- row count must not have doubled
    all_notifs_result = await db_session.execute(select(KapNotification))
    all_notifs = list(all_notifs_result.scalars().all())
    assert len(all_notifs) == 5


@pytest.mark.integration
async def test_scraper_run_once_sets_pending_enrichment_status(
    db_session: AsyncSession,
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    await _seed_companies(db_session)
    scraper = _make_scraper(kap_fixture_dir, db_session)

    # Act
    await scraper.run_once(limit=50)
    await db_session.commit()

    # Assert -- every inserted notification starts with 'pending' enrichment
    all_notifs_result = await db_session.execute(select(KapNotification))
    all_notifs = list(all_notifs_result.scalars().all())

    assert all_notifs, "Expected at least one notification"
    for notif in all_notifs:
        assert notif.enrichment_status == "pending", (
            f"Expected 'pending', got '{notif.enrichment_status}' for {notif.kap_id}"
        )


@pytest.mark.integration
async def test_scraper_run_once_stores_notification_fields_correctly(
    db_session: AsyncSession,
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    await _seed_companies(db_session)
    scraper = _make_scraper(kap_fixture_dir, db_session)

    # Act
    await scraper.run_once(limit=50)
    await db_session.commit()

    # Assert -- spot-check the first fixture notification (AKBNK kap_id 736584)
    repo = KapNotificationRepository(db_session)
    notif = await repo.get_by_kap_id("736584")

    assert notif is not None
    assert notif.ticker == "AKBNK"
    assert notif.subject is not None and len(notif.subject) > 0
    assert notif.published_at.tzinfo is not None  # must be timezone-aware


@pytest.mark.integration
async def test_scraper_run_once_duration_ms_is_positive(
    db_session: AsyncSession,
    kap_fixture_dir: Path,
) -> None:
    # Arrange
    scraper = _make_scraper(kap_fixture_dir, db_session)

    # Act
    result = await scraper.run_once(limit=50)

    # Assert
    assert result.duration_ms >= 0, "duration_ms must be non-negative"


@pytest.mark.integration
async def test_scraper_html_fixture_mode_inserts_notifications(
    db_session: AsyncSession,
    tmp_path: Path,
    kap_fixture_dir: Path,
) -> None:
    # Arrange -- copy only the HTML fixture (no JSON) to force the HTML parse path
    html_content = (kap_fixture_dir / "kap_sample_list.html").read_text(encoding="utf-8")
    (tmp_path / "kap_sample_list.html").write_text(html_content, encoding="utf-8")

    await _seed_companies(db_session)
    scraper = _make_scraper(tmp_path, db_session)

    # Act
    result = await scraper.run_once(limit=50)
    await db_session.commit()

    # Assert -- HTML fixture also has 5 rows
    assert result.fetched == 5
    assert result.inserted == 5
    assert result.failed == 0
