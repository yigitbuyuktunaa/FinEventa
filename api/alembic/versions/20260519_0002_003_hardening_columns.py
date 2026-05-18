"""Hardening columns for enrichment processing.

Revision ID: 003
Revises: 002
Create Date: 2026-05-19 00:02:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "003"
down_revision: str | None = "002"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.drop_index("idx_kap_enrichment", table_name="kap_notifications")
    op.create_index(
        "idx_kap_enrichment",
        "kap_notifications",
        ["enrichment_status"],
        postgresql_where=sa.text("enrichment_status = 'pending'"),
    )
    op.add_column(
        "kap_notifications",
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "kap_notifications",
        sa.Column(
            "processing_attempts",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "kap_notifications",
        sa.Column("last_error", sa.Text(), nullable=True),
    )
    op.execute(
        """
        UPDATE kap_notifications
        SET processing_started_at = now() - interval '11 minutes',
            last_error = 'legacy_processing_without_timestamp'
        WHERE enrichment_status = 'processing'
          AND processing_started_at IS NULL
        """
    )

    op.add_column(
        "kap_enrichments",
        sa.Column("input_tokens", sa.Integer(), nullable=True),
    )
    op.add_column(
        "kap_enrichments",
        sa.Column("output_tokens", sa.Integer(), nullable=True),
    )
    op.add_column(
        "kap_enrichments",
        sa.Column("latency_ms", sa.Integer(), nullable=True),
    )
    op.add_column(
        "kap_enrichments",
        sa.Column("confidence_score", sa.Numeric(4, 3), nullable=True),
    )
    op.create_check_constraint(
        "ck_kap_enrichments_confidence_score",
        "kap_enrichments",
        "confidence_score IS NULL OR (confidence_score >= 0.0 AND confidence_score <= 1.0)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_kap_enrichments_confidence_score",
        "kap_enrichments",
        type_="check",
    )
    op.drop_column("kap_enrichments", "confidence_score")
    op.drop_column("kap_enrichments", "latency_ms")
    op.drop_column("kap_enrichments", "output_tokens")
    op.drop_column("kap_enrichments", "input_tokens")

    op.drop_column("kap_notifications", "last_error")
    op.drop_column("kap_notifications", "processing_attempts")
    op.drop_column("kap_notifications", "processing_started_at")
    op.drop_index("idx_kap_enrichment", table_name="kap_notifications")
    op.create_index(
        "idx_kap_enrichment",
        "kap_notifications",
        ["enrichment_status"],
        postgresql_where=sa.text("enrichment_status IN ('pending', 'failed')"),
    )
