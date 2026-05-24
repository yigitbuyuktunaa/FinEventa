"""Unit tests for SecCompanyRepository.

All tests use the real test database via db_session fixture.
No mocking of the DB layer -- per project convention, repositories are tested
against a real (test) database, not mocks.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SecCompany
from app.db.repositories.sec_companies import SecCompanyRepository

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _insert_company(
    session: AsyncSession,
    *,
    cik: str,
    ticker: str | None = "AAPL",
    name: str = "Apple Inc.",
    last_synced_at: datetime | None = None,
) -> SecCompany:
    """Insert a SecCompany directly via SQLAlchemy for test arrangement."""
    company = SecCompany(
        cik=cik,
        ticker=ticker,
        name=name,
        last_synced_at=last_synced_at or datetime.now(UTC),
    )
    session.add(company)
    await session.flush()
    return company


# ---------------------------------------------------------------------------
# get_by_cik
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_get_by_cik_returns_none_when_not_found(db_session: AsyncSession) -> None:
    # Arrange
    repo = SecCompanyRepository(db_session)

    # Act
    result = await repo.get_by_cik("0000000001")

    # Assert
    assert result is None


@pytest.mark.integration
async def test_get_by_cik_returns_company_when_exists(db_session: AsyncSession) -> None:
    # Arrange
    await _insert_company(db_session, cik="0000320193", ticker="AAPL", name="Apple Inc.")
    repo = SecCompanyRepository(db_session)

    # Act
    result = await repo.get_by_cik("0000320193")

    # Assert
    assert result is not None
    assert result.cik == "0000320193"
    assert result.ticker == "AAPL"
    assert result.name == "Apple Inc."


# ---------------------------------------------------------------------------
# get_by_ticker
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_get_by_ticker_returns_none_when_not_found(db_session: AsyncSession) -> None:
    # Arrange
    repo = SecCompanyRepository(db_session)

    # Act
    result = await repo.get_by_ticker("NONEXISTENT")

    # Assert
    assert result is None


@pytest.mark.integration
async def test_get_by_ticker_returns_company_when_exists(db_session: AsyncSession) -> None:
    # Arrange
    await _insert_company(db_session, cik="0000789019", ticker="MSFT", name="MICROSOFT CORP")
    repo = SecCompanyRepository(db_session)

    # Act
    result = await repo.get_by_ticker("MSFT")

    # Assert
    assert result is not None
    assert result.ticker == "MSFT"
    assert result.cik == "0000789019"


# ---------------------------------------------------------------------------
# get_by_cik_batch
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_get_by_cik_batch_returns_empty_dict_for_empty_input(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = SecCompanyRepository(db_session)

    # Act
    result = await repo.get_by_cik_batch([])

    # Assert
    assert result == {}


@pytest.mark.integration
async def test_get_by_cik_batch_returns_dict_keyed_by_cik(db_session: AsyncSession) -> None:
    # Arrange
    await _insert_company(db_session, cik="0000320193", ticker="AAPL", name="Apple Inc.")
    await _insert_company(db_session, cik="0000789019", ticker="MSFT", name="MICROSOFT CORP")
    repo = SecCompanyRepository(db_session)

    # Act
    result = await repo.get_by_cik_batch(["0000320193", "0000789019", "0000000001"])

    # Assert -- found 2, missing CIK absent from dict
    assert len(result) == 2
    assert "0000320193" in result
    assert "0000789019" in result
    assert "0000000001" not in result
    assert result["0000320193"].ticker == "AAPL"
    assert result["0000789019"].ticker == "MSFT"


# ---------------------------------------------------------------------------
# list_stale
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_list_stale_returns_companies_older_than_threshold(
    db_session: AsyncSession,
) -> None:
    # Arrange -- one stale (10 days old), one fresh (today)
    stale_time = datetime.now(UTC) - timedelta(days=10)
    await _insert_company(
        db_session,
        cik="0000000010",
        ticker="STALE",
        name="Stale Corp",
        last_synced_at=stale_time,
    )
    await _insert_company(
        db_session,
        cik="0000000011",
        ticker="FRESH",
        name="Fresh Corp",
        last_synced_at=datetime.now(UTC),
    )
    repo = SecCompanyRepository(db_session)

    # Act
    stale = await repo.list_stale(threshold_days=7)

    # Assert -- only the 10-day-old company is returned
    ciks = {c.cik for c in stale}
    assert "0000000010" in ciks
    assert "0000000011" not in ciks


# ---------------------------------------------------------------------------
# upsert
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_upsert_creates_new_company_when_cik_not_exists(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = SecCompanyRepository(db_session)

    # Act
    company = await repo.upsert(
        cik="0001045810",
        ticker="NVDA",
        name="NVIDIA CORP",
    )

    # Assert
    assert company.cik == "0001045810"
    assert company.ticker == "NVDA"
    assert company.name == "NVIDIA CORP"


@pytest.mark.integration
async def test_upsert_updates_last_synced_at_on_existing_cik(
    db_session: AsyncSession,
) -> None:
    # Arrange -- insert a stale record
    old_time = datetime.now(UTC) - timedelta(days=30)
    await _insert_company(
        db_session,
        cik="0001318605",
        ticker="TSLA",
        name="Tesla, Inc.",
        last_synced_at=old_time,
    )
    await db_session.flush()

    repo = SecCompanyRepository(db_session)

    # Act -- upsert the same CIK with updated name
    updated = await repo.upsert(
        cik="0001318605",
        ticker="TSLA",
        name="Tesla Inc. (Updated)",
    )

    # Assert -- name updated, last_synced_at refreshed
    assert updated.name == "Tesla Inc. (Updated)"
    assert updated.last_synced_at > old_time


# ---------------------------------------------------------------------------
# bulk_upsert
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_bulk_upsert_handles_50_companies_and_returns_counts(
    db_session: AsyncSession,
) -> None:
    # Arrange -- 50 unique companies (none pre-exist)
    companies = [
        {"cik": str(i).zfill(10), "ticker": f"TK{i:04d}", "name": f"Company {i}"}
        for i in range(1, 51)
    ]
    repo = SecCompanyRepository(db_session)

    # Act
    inserted, updated = await repo.bulk_upsert(companies)

    # Assert -- all 50 are new inserts
    assert inserted == 50
    assert updated == 0
    assert inserted + updated == 50
