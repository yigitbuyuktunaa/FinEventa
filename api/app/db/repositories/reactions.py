"""Repository for the filing_reactions table.

All methods are async and use SQLAlchemy 2.0 Core/ORM style.
No session.commit() here -- callers (service or router) own the transaction.

cohort_stats() uses sqlalchemy.text() with bound parameters for the
percentile_cont aggregate because SQLAlchemy ORM does not express
WITHIN GROUP syntax. The column name (basis_column) is validated against
a hard-coded allowlist before interpolation -- it is never a user-supplied
free-text string, but a constant from one of two known values.
"""

from datetime import date, datetime
from typing import Any

from sqlalchemy import outerjoin, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import FilingReaction, KapNotification

# Valid reaction status values -- matches the DB CHECK constraint.
REACTION_STATUSES = frozenset({"pending", "computed", "unavailable"})

# Allowlist for the cohort_stats basis_column parameter.
# Only these two column names may be interpolated into the raw SQL.
_COHORT_BASIS_COLUMNS = frozenset({"event_subtype", "category"})


class FilingReactionRepository:
    """Data access layer for the filing_reactions table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_notification_id(self, notification_id: int) -> FilingReaction | None:
        """Return the reaction row for a notification, or None when absent."""
        stmt = select(FilingReaction).where(FilingReaction.notification_id == notification_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def upsert(
        self,
        *,
        notification_id: int,
        status: str,
        event_date: date | None = None,
        prev_trading_date: date | None = None,
        next_trading_date: date | None = None,
        benchmark: str | None = None,
        abnormal_return_0_1: float | None = None,
        abnormal_return_0_0: float | None = None,
        unavailable_reason: str | None = None,
        computed_at: datetime | None = None,
    ) -> FilingReaction:
        """Insert or update a filing reaction row keyed on notification_id.

        On conflict (same notification_id) all mutable fields are replaced.
        The caller must commit the session.

        Raises ValueError for unknown status values.
        """
        if status not in REACTION_STATUSES:
            raise ValueError(
                f"Invalid reaction status '{status}'. Must be one of: {sorted(REACTION_STATUSES)}"
            )

        stmt = (
            pg_insert(FilingReaction)
            .values(
                notification_id=notification_id,
                status=status,
                event_date=event_date,
                prev_trading_date=prev_trading_date,
                next_trading_date=next_trading_date,
                benchmark=benchmark,
                abnormal_return_0_1=abnormal_return_0_1,
                abnormal_return_0_0=abnormal_return_0_0,
                unavailable_reason=unavailable_reason,
                computed_at=computed_at,
            )
            .on_conflict_do_update(
                index_elements=["notification_id"],
                set_={
                    "status": status,
                    "event_date": event_date,
                    "prev_trading_date": prev_trading_date,
                    "next_trading_date": next_trading_date,
                    "benchmark": benchmark,
                    "abnormal_return_0_1": abnormal_return_0_1,
                    "abnormal_return_0_0": abnormal_return_0_0,
                    "unavailable_reason": unavailable_reason,
                    "computed_at": computed_at,
                },
            )
            .returning(FilingReaction)
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one()
        return row

    async def list_pending(
        self,
        *,
        source: str = "sec_edgar",
        older_than: date,
        limit: int = 200,
    ) -> list[KapNotification]:
        """Return filings with no reaction row that are old enough to compute.

        Uses a LEFT JOIN to find notifications without a filing_reactions row.
        Only notifications whose published_at date is before older_than are
        returned (the caller controls the trading-day cutoff logic).

        Results are ordered oldest-first so the worker processes in
        chronological order.
        """
        if limit <= 0:
            raise ValueError(f"limit must be positive, got {limit}")

        # LEFT JOIN filing_reactions; WHERE reaction.notification_id IS NULL
        # selects only notifications that have no reaction row yet.
        join_target = outerjoin(
            KapNotification,
            FilingReaction,
            KapNotification.id == FilingReaction.notification_id,
        )
        stmt = (
            select(KapNotification)
            .select_from(join_target)
            .where(FilingReaction.notification_id.is_(None))
            .where(KapNotification.source == source)
            .where(KapNotification.published_at < older_than)
            .order_by(KapNotification.published_at.asc(), KapNotification.id.asc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def cohort_stats(
        self,
        *,
        source: str,
        basis_column: str,
        basis_value: str,
        ticker: str | None = None,
        min_n: int = 1,
    ) -> dict[str, Any]:
        """Aggregate abnormal_return_0_1 for a cohort defined by a kap_enrichments column.

        basis_column must be one of {"event_subtype", "category"} -- this is
        validated against an allowlist before it is interpolated into SQL.
        It cannot be a bound parameter because it is a column name, not a value.
        basis_value IS a bound parameter (safe against injection).

        Returns a plain dict with:
          count          -- number of computed reactions in the cohort
          mean           -- arithmetic mean of abnormal_return_0_1
          stddev         -- sample standard deviation (NULL when count < 2)
          p10, p25, p50, p75, p90 -- percentiles via percentile_cont
          share_positive -- fraction where abnormal_return_0_1 > 0
          share_negative -- fraction where abnormal_return_0_1 < 0

        Returns an empty dict (count=0) when fewer than min_n rows exist.

        Raises ValueError when basis_column is not in the allowlist.
        """
        if basis_column not in _COHORT_BASIS_COLUMNS:
            raise ValueError(
                f"Invalid basis_column '{basis_column}'. "
                f"Must be one of: {sorted(_COHORT_BASIS_COLUMNS)}"
            )

        # basis_column is validated above; safe to interpolate as a column name.
        # All user-supplied values (basis_value, source, ticker) use bound params.
        ticker_clause = "AND kn.ticker = :ticker" if ticker is not None else ""

        raw_sql = text(
            f"""
            SELECT
                COUNT(*)::int                                      AS count,
                AVG(fr.abnormal_return_0_1)                        AS mean,
                STDDEV_SAMP(fr.abnormal_return_0_1)                AS stddev,
                percentile_cont(ARRAY[0.1, 0.25, 0.5, 0.75, 0.9])
                    WITHIN GROUP (ORDER BY fr.abnormal_return_0_1) AS percentiles,
                AVG(CASE WHEN fr.abnormal_return_0_1 > 0 THEN 1.0 ELSE 0.0 END)
                                                                   AS share_positive,
                AVG(CASE WHEN fr.abnormal_return_0_1 < 0 THEN 1.0 ELSE 0.0 END)
                                                                   AS share_negative
            FROM filing_reactions fr
            JOIN kap_notifications kn ON kn.id = fr.notification_id
            JOIN kap_enrichments   ke ON ke.notification_id = fr.notification_id
            WHERE fr.status        = 'computed'
              AND kn.source        = :source
              AND ke.{basis_column} = :basis_value
              {ticker_clause}
            """
        )

        params: dict[str, Any] = {"source": source, "basis_value": basis_value}
        if ticker is not None:
            params["ticker"] = ticker

        result = await self._session.execute(raw_sql, params)
        row = result.mappings().one()

        count = int(row["count"])
        if count < min_n:
            return {"count": 0}

        percentiles: list[float] | None = row["percentiles"]
        p10, p25, p50, p75, p90 = (
            (percentiles[0], percentiles[1], percentiles[2], percentiles[3], percentiles[4])
            if percentiles is not None
            else (None, None, None, None, None)
        )

        return {
            "count": count,
            "mean": float(row["mean"]) if row["mean"] is not None else None,
            "stddev": float(row["stddev"]) if row["stddev"] is not None else None,
            "p10": float(p10) if p10 is not None else None,
            "p25": float(p25) if p25 is not None else None,
            "p50": float(p50) if p50 is not None else None,
            "p75": float(p75) if p75 is not None else None,
            "p90": float(p90) if p90 is not None else None,
            "share_positive": float(row["share_positive"])
            if row["share_positive"] is not None
            else None,
            "share_negative": float(row["share_negative"])
            if row["share_negative"] is not None
            else None,
        }
