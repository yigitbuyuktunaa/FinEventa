"""Repository for SecCompany model.

All methods are async and use SQLAlchemy 2.0 Core/ORM style.
No session.commit() here -- callers (service or worker) own the transaction.

Follows the same patterns as app/db/repositories/kap.py.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SecCompany
from app.utils.logging import get_logger

logger = get_logger(__name__)


class SecCompanyRepository:
    """Data access layer for the sec_companies table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_cik(self, cik: str) -> SecCompany | None:
        """Return a company by CIK (zero-padded to 10 digits), or None."""
        stmt = select(SecCompany).where(SecCompany.cik == cik)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_ticker(self, ticker: str) -> SecCompany | None:
        """Return a company by ticker symbol, or None.

        Ticker lookup is case-sensitive (SEC data is uppercase).
        """
        stmt = select(SecCompany).where(SecCompany.ticker == ticker)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_cik_batch(self, ciks: list[str]) -> dict[str, SecCompany]:
        """Return a {cik: SecCompany} dict for a list of CIKs.

        Single query regardless of list size -- avoids N+1 in fetch_latest.
        CIKs not found in the DB are absent from the returned dict.
        Returns empty dict for empty input.
        """
        if not ciks:
            return {}
        unique_ciks = list(set(ciks))
        stmt = select(SecCompany).where(SecCompany.cik.in_(unique_ciks))
        result = await self._session.execute(stmt)
        companies = list(result.scalars().all())
        return {company.cik: company for company in companies}

    async def list_stale(self, threshold_days: int = 7) -> list[SecCompany]:
        """Return companies whose last_synced_at is older than threshold_days.

        Used by the weekly refresh worker to identify records that need updating.
        Results are ordered by last_synced_at ASC (oldest first).
        """
        cutoff = datetime.now(UTC) - timedelta(days=threshold_days)
        stmt = (
            select(SecCompany)
            .where(SecCompany.last_synced_at < cutoff)
            .order_by(SecCompany.last_synced_at.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def upsert(
        self,
        cik: str,
        ticker: str | None,
        name: str,
        exchange: str | None = None,
        sic_code: str | None = None,
    ) -> SecCompany:
        """Insert or update a company record, keyed on CIK.

        On conflict (duplicate CIK), updates all mutable fields and refreshes
        last_synced_at to the current time. The caller must commit the session.
        """
        now = datetime.now(UTC)
        stmt = (
            pg_insert(SecCompany)
            .values(
                cik=cik,
                ticker=ticker if ticker else None,
                name=name,
                exchange=exchange,
                sic_code=sic_code,
                last_synced_at=now,
            )
            .on_conflict_do_update(
                index_elements=["cik"],
                set_={
                    "ticker": ticker if ticker else None,
                    "name": name,
                    "exchange": exchange,
                    "sic_code": sic_code,
                    "last_synced_at": now,
                },
            )
            .returning(SecCompany)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one()

    async def bulk_upsert(
        self,
        companies: list[dict[str, str]],
    ) -> tuple[int, int]:
        """Batch upsert company records from company_tickers.json payload.

        Each dict must contain: cik (str), name (str). ticker is optional.
        exchange and sic_code are not available from company_tickers.json.

        Returns (inserted_count, updated_count).

        Uses PostgreSQL xmax trick to distinguish inserts from updates:
        xmax = 0 means no previous transaction held a row lock, which in
        an ON CONFLICT DO UPDATE context reliably indicates a new insert.
        For updates, xmax holds the transaction ID of the UPDATE, which is
        always > 0 after the conflict triggers.

        This is a well-known PostgreSQL pattern. It works correctly within
        a single statement, which this bulk upsert is.

        The caller must commit the session.
        """
        if not companies:
            return 0, 0

        now = datetime.now(UTC)
        rows: list[dict[str, object]] = [
            {
                "cik": c["cik"],
                "ticker": c.get("ticker") or None,
                "name": c["name"],
                "exchange": c.get("exchange") or None,
                "sic_code": c.get("sic_code") or None,
                "last_synced_at": now,
            }
            for c in companies
        ]

        stmt = (
            pg_insert(SecCompany)
            .values(rows)
            .on_conflict_do_update(
                index_elements=["cik"],
                set_={
                    "ticker": pg_insert(SecCompany).excluded.ticker,
                    "name": pg_insert(SecCompany).excluded.name,
                    "exchange": pg_insert(SecCompany).excluded.exchange,
                    "sic_code": pg_insert(SecCompany).excluded.sic_code,
                    "last_synced_at": pg_insert(SecCompany).excluded.last_synced_at,
                },
            )
            .returning(
                SecCompany.id,
                text("(xmax = 0)::int AS is_insert"),
            )
        )
        result = await self._session.execute(stmt)
        rows_returned = result.all()
        inserted = sum(1 for _, is_insert in rows_returned if is_insert == 1)
        updated = len(rows_returned) - inserted

        logger.info(
            "sec_companies_bulk_upsert_completed",
            inserted=inserted,
            updated=updated,
            total=len(rows_returned),
        )
        return inserted, updated
