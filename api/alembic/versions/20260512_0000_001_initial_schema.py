"""Initial schema: companies, kap_notifications, kap_enrichments.

Revision ID: 001
Revises:
Create Date: 2026-05-12 00:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "001"
down_revision: str | None = None
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    # ------------------------------------------------------------------
    # companies
    # ------------------------------------------------------------------
    op.create_table(
        "companies",
        sa.Column("ticker", sa.String(10), primary_key=True, nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("sector", sa.String(100), nullable=True),
        sa.Column("market", sa.String(50), nullable=True),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("idx_companies_sector", "companies", ["sector"])

    # ------------------------------------------------------------------
    # kap_notifications
    # ------------------------------------------------------------------
    op.create_table(
        "kap_notifications",
        sa.Column(
            "id",
            sa.BigInteger(),
            primary_key=True,
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("kap_id", sa.String(50), unique=True, nullable=False),
        sa.Column(
            "ticker",
            sa.String(10),
            sa.ForeignKey("companies.ticker", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("subject", sa.String(500), nullable=True),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("raw_html", sa.Text(), nullable=True),
        sa.Column(
            "pdf_urls",
            postgresql.ARRAY(sa.String()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "enrichment_status",
            sa.String(20),
            nullable=False,
            server_default="pending",
        ),
        sa.CheckConstraint(
            "enrichment_status IN ('pending', 'processing', 'done', 'failed')",
            name="ck_kap_notifications_enrichment_status",
        ),
    )
    op.create_index("idx_kap_ticker_date", "kap_notifications", ["ticker", "published_at"])
    op.create_index("idx_kap_published", "kap_notifications", ["published_at"])
    # Partial index: only rows the AI worker needs to scan.
    op.create_index(
        "idx_kap_enrichment",
        "kap_notifications",
        ["enrichment_status"],
        postgresql_where=sa.text("enrichment_status IN ('pending', 'failed')"),
    )

    # ------------------------------------------------------------------
    # kap_enrichments
    # ------------------------------------------------------------------
    op.create_table(
        "kap_enrichments",
        sa.Column(
            "notification_id",
            sa.BigInteger(),
            sa.ForeignKey("kap_notifications.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("summary_tr", sa.Text(), nullable=True),
        sa.Column("summary_en", sa.Text(), nullable=True),
        sa.Column("sentiment_score", sa.Numeric(3, 2), nullable=True),
        sa.Column("category", sa.String(50), nullable=True),
        sa.Column("importance", sa.String(10), nullable=True),
        sa.Column("ai_model", sa.String(50), nullable=True),
        sa.Column("ai_cost_usd", sa.Numeric(10, 6), nullable=True),
        sa.Column("prompt_version", sa.String(20), nullable=True),
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "sentiment_score IS NULL OR (sentiment_score >= -1.0 AND sentiment_score <= 1.0)",
            name="ck_kap_enrichments_sentiment_score",
        ),
        sa.CheckConstraint(
            "importance IS NULL OR importance IN ('low', 'medium', 'high')",
            name="ck_kap_enrichments_importance",
        ),
    )


def downgrade() -> None:
    # Drop in reverse dependency order.
    op.drop_table("kap_enrichments")
    op.drop_index("idx_kap_enrichment", table_name="kap_notifications")
    op.drop_index("idx_kap_published", table_name="kap_notifications")
    op.drop_index("idx_kap_ticker_date", table_name="kap_notifications")
    op.drop_table("kap_notifications")
    op.drop_index("idx_companies_sector", table_name="companies")
    op.drop_table("companies")
