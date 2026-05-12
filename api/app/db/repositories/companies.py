"""Repository for Company model.

All methods are async and use SQLAlchemy 2.0 Core/ORM style.
No session.commit() here -- callers (service or router) own the transaction.
"""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Company


class CompanyRepository:
    """Data access layer for the companies table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_ticker(self, ticker: str) -> Company | None:
        """Return the Company with the given ticker, or None if not found."""
        stmt = select(Company).where(Company.ticker == ticker)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_all(self) -> list[Company]:
        """Return all companies ordered by ticker."""
        stmt = select(Company).order_by(Company.ticker)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_by_sector(self, sector: str) -> list[Company]:
        """Return all companies in the given sector, ordered by ticker."""
        stmt = select(Company).where(Company.sector == sector).order_by(Company.ticker)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def upsert(
        self,
        ticker: str,
        name: str,
        sector: str | None,
        market: str | None,
    ) -> Company:
        """Insert or update a company record.

        Uses PostgreSQL INSERT ... ON CONFLICT DO UPDATE so the operation is
        idempotent.  The caller must commit the session.
        """
        stmt = (
            pg_insert(Company)
            .values(
                ticker=ticker,
                name=name,
                sector=sector,
                market=market,
            )
            .on_conflict_do_update(
                index_elements=["ticker"],
                set_={
                    "name": name,
                    "sector": sector,
                    "market": market,
                },
            )
            .returning(Company)
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one()
        return row
