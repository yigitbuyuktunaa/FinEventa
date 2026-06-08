"""Add filing_extractions table for AI-extracted typed facts.

Revision ID: 009
Revises: 008
Create Date: 2026-06-08 00:00:00.000000

Stores one row per filing notification with the AI-extracted typed facts
(dividend amount, buyback size, deal value, guidance, dates) keyed on
notification_id (PK + FK to kap_notifications CASCADE).

Upgrade creates:
  - filing_extractions table (PK = notification_id, FK CASCADE)
  - status CHECK constraint: 'computed' | 'not_applicable' | 'pending' | 'unavailable'
  - GIN index idx_filing_extractions_fields_gin on fields (JSONB containment)
  - btree index idx_filing_extractions_type on extraction_type

Downgrade drops the indexes then the table.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "009"
down_revision: str | None = "008"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

# Status values match EXTRACTION_STATUSES in app/db/models.py.
_STATUS_CHECK = "status IN ('computed', 'not_applicable', 'pending', 'unavailable')"


def upgrade() -> None:
    # ------------------------------------------------------------------
    # Create filing_extractions table
    # ------------------------------------------------------------------
    op.create_table(
        "filing_extractions",
        sa.Column(
            "notification_id",
            sa.BigInteger(),
            sa.ForeignKey("kap_notifications.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("extraction_type", sa.String(40), nullable=True),
        sa.Column("fields", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("schema_version", sa.String(20), nullable=True),
        sa.Column("confidence_score", sa.Numeric(4, 3), nullable=True),
        sa.Column("ai_model", sa.String(50), nullable=True),
        sa.Column("ai_cost_usd", sa.Numeric(10, 6), nullable=True),
        sa.Column("prompt_version", sa.String(20), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("unavailable_reason", sa.Text(), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(_STATUS_CHECK, name="ck_filing_extractions_status"),
    )

    # ------------------------------------------------------------------
    # GIN index on fields: supports JSONB containment queries (@>) that
    # filter extractions by specific field values (e.g. dividend amount
    # range). GIN is the correct index type for JSONB containment.
    # ------------------------------------------------------------------
    op.create_index(
        "idx_filing_extractions_fields_gin",
        "filing_extractions",
        ["fields"],
        postgresql_using="gin",
    )

    # ------------------------------------------------------------------
    # Btree index on extraction_type: filter and GROUP BY queries on
    # extraction_type (e.g. all dividend extractions across filings).
    # ------------------------------------------------------------------
    op.create_index(
        "idx_filing_extractions_type",
        "filing_extractions",
        ["extraction_type"],
    )


def downgrade() -> None:
    # Drop indexes explicitly before the table for clarity, though
    # PostgreSQL drops table-owned indexes automatically with the table.
    op.drop_index("idx_filing_extractions_type", table_name="filing_extractions")
    op.drop_index(
        "idx_filing_extractions_fields_gin",
        table_name="filing_extractions",
        postgresql_using="gin",
    )
    op.drop_table("filing_extractions")
