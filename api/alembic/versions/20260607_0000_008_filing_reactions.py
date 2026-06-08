"""Add filing_reactions table for precomputed market reactions.

Revision ID: 008
Revises: 007
Create Date: 2026-06-07 00:00:00.000000

Stores one row per filing notification with the realized short-term abnormal
return ([0,+1] and [0,0] windows) so a future endpoint can serve historical
base rates without live price fetching.

Upgrade creates:
  - filing_reactions table (PK = notification_id, FK to kap_notifications CASCADE)
  - status CHECK constraint: 'pending' | 'computed' | 'unavailable'
  - partial index ix_filing_reactions_pending (WHERE status = 'pending')
  - plain index ix_filing_reactions_status on (status)

Downgrade drops the table (all indexes are dropped automatically with it).
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import text

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "008"
down_revision: str | None = "007"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

_STATUS_CHECK = "status IN ('pending', 'computed', 'unavailable')"


def upgrade() -> None:
    # ------------------------------------------------------------------
    # Create filing_reactions table
    # ------------------------------------------------------------------
    op.create_table(
        "filing_reactions",
        sa.Column(
            "notification_id",
            sa.BigInteger(),
            sa.ForeignKey("kap_notifications.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(20),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("event_date", sa.Date(), nullable=True),
        sa.Column("prev_trading_date", sa.Date(), nullable=True),
        sa.Column("next_trading_date", sa.Date(), nullable=True),
        sa.Column("benchmark", sa.String(20), nullable=True),
        sa.Column("abnormal_return_0_1", sa.Numeric(12, 6), nullable=True),
        sa.Column("abnormal_return_0_0", sa.Numeric(12, 6), nullable=True),
        sa.Column("unavailable_reason", sa.Text(), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(_STATUS_CHECK, name="ck_filing_reactions_status"),
    )

    # ------------------------------------------------------------------
    # Partial index: price-fetch worker scans pending rows oldest-first.
    # Only a small fraction of rows are pending at any time so this index
    # is small and highly selective.
    # ------------------------------------------------------------------
    op.create_index(
        "ix_filing_reactions_pending",
        "filing_reactions",
        ["notification_id"],
        postgresql_where=text("status = 'pending'"),
    )

    # ------------------------------------------------------------------
    # Plain status index: cohort aggregation filters on status='computed'.
    # The join uses the PK (notification_id) so a narrow status scan is
    # enough; a composite index would only help if the table is very large.
    # ------------------------------------------------------------------
    op.create_index(
        "ix_filing_reactions_status",
        "filing_reactions",
        ["status"],
    )


def downgrade() -> None:
    # Dropping the table removes its indexes automatically in PostgreSQL.
    op.drop_table("filing_reactions")
