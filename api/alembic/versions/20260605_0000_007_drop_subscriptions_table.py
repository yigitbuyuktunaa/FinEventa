"""Drop subscriptions table (Stripe billing removed).

Revision ID: 007
Revises: 006
Create Date: 2026-06-05 00:00:00.000000

The project pivoted from SaaS to open-source self-hosted (bring-your-own-keys).
Stripe billing and the Subscription model are now dead code. Rate limiting reads
tier from ApiKey.tier exclusively (see app/middleware/auth.py), so dropping the
subscriptions table has no effect on access control.

Downgrade recreates the subscriptions table from its original definition in
migration 002 so that the 006 -> 007 -> downgrade-to-006 round-trip works.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "007"
down_revision: str | None = "006"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

# Tier constraint mirrored from migration 002 for the downgrade path.
_TIER_CHECK = "tier IN ('free', 'hobby', 'startup', 'pro', 'enterprise')"


def upgrade() -> None:
    # Drop the foreign-key index before dropping the table (PostgreSQL drops
    # constraints automatically with the table, but the explicit index must go
    # first to avoid "index ... does not exist" noise on re-run).
    op.drop_index("idx_subscriptions_user_id", table_name="subscriptions", if_exists=True)
    op.drop_table("subscriptions")


def downgrade() -> None:
    # Recreate the subscriptions table exactly as migration 002 defined it.
    # This restores the schema so that alembic downgrade -1 from 007 leaves
    # the DB in the same state as revision 006.
    op.create_table(
        "subscriptions",
        sa.Column(
            "id",
            sa.BigInteger(),
            primary_key=True,
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("tier", sa.String(20), nullable=False),
        sa.Column("stripe_customer_id", sa.String(100), unique=True, nullable=True),
        sa.Column("stripe_subscription_id", sa.String(100), unique=True, nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "current_period_end",
            sa.DateTime(timezone=True),
            nullable=True,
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
        sa.CheckConstraint(_TIER_CHECK, name="ck_subscriptions_tier"),
        sa.CheckConstraint(
            "status IN ('active', 'canceled', 'past_due', 'incomplete', 'trialing')",
            name="ck_subscriptions_status",
        ),
    )
    op.create_index("idx_subscriptions_user_id", "subscriptions", ["user_id"])
