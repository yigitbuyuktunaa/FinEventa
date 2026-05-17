"""Repository for Company model.

All methods are async and use SQLAlchemy 2.0 Core/ORM style.
No session.commit() here -- callers (service or router) own the transaction.
"""

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Company


def _escape_like(value: str) -> str:
    """Escape SQL LIKE wildcards so user input is treated as a literal substring."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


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

    async def _count_only(
        self,
        *,
        sector: str | None,
        search: str | None,
    ) -> int:
        """Return count for the given filters without a LIMIT/OFFSET.

        Private helper used by list_filtered when the page falls outside the
        result set so we can still return the correct total.
        """
        return await self.count_filtered(sector=sector, search=search)

    async def list_filtered(
        self,
        *,
        sector: str | None,
        search: str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Company], int]:
        """Return (companies, total) atomically using a single window-function query.

        search matches against ticker and name using a case-insensitive ILIKE.
        Wildcards in user input are escaped so they are treated as literals.
        Results are ordered by ticker ascending.  Pagination is offset-based.
        When the requested page is past the end of the result set, a separate
        count query runs to return the correct total -- that case is rare so
        the extra round-trip is acceptable.
        """
        stmt = select(Company, func.count().over().label("total_count"))
        if sector is not None:
            stmt = stmt.where(Company.sector == sector)
        if search is not None:
            pattern = f"%{_escape_like(search)}%"
            stmt = stmt.where(
                or_(
                    Company.ticker.ilike(pattern, escape="\\"),
                    Company.name.ilike(pattern, escape="\\"),
                )
            )
        stmt = stmt.order_by(Company.ticker.asc()).limit(limit).offset(offset)
        result = await self._session.execute(stmt)
        rows = result.all()
        if not rows:
            total = await self._count_only(sector=sector, search=search)
            return [], total
        companies = [r[0] for r in rows]
        total = int(rows[0][1])
        return companies, total

    async def count_filtered(
        self,
        *,
        sector: str | None,
        search: str | None,
    ) -> int:
        """Return the total number of companies matching the given filters.

        Uses the same WHERE composition as list_filtered so the count is always
        consistent with the page results.
        """
        stmt = select(func.count()).select_from(Company)
        if sector is not None:
            stmt = stmt.where(Company.sector == sector)
        if search is not None:
            pattern = f"%{_escape_like(search)}%"
            stmt = stmt.where(
                or_(
                    Company.ticker.ilike(pattern, escape="\\"),
                    Company.name.ilike(pattern, escape="\\"),
                )
            )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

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
