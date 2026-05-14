"""Auth foundation: users, api_keys, subscriptions, api_usage.

Revision ID: 002
Revises: 001
Create Date: 2026-05-14 00:01:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "002"
down_revision: str | None = "001"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

# Tier list used in two CHECK constraints -- defined once to stay in sync.
_TIER_CHECK = "tier IN ('free', 'hobby', 'startup', 'pro', 'enterprise')"


def upgrade() -> None:
    # ------------------------------------------------------------------
    # users
    # ------------------------------------------------------------------
    op.create_table(
        "users",
        sa.Column(
            "id",
            sa.BigInteger(),
            primary_key=True,
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("email", sa.String(255), unique=True, nullable=False),
        # String(255) leaves room for future argon2/scrypt migration (bcrypt = 60 chars).
        sa.Column("hashed_password", sa.String(255), nullable=False),
        sa.Column(
            "status",
            sa.String(20),
            nullable=False,
            server_default="active",
        ),
        sa.Column(
            "last_login_at",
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
        sa.CheckConstraint(
            "status IN ('active', 'disabled')",
            name="ck_users_status",
        ),
    )
    # unique=True on email already creates a btree index; no separate create_index needed.

    # ------------------------------------------------------------------
    # api_keys
    # ------------------------------------------------------------------
    op.create_table(
        "api_keys",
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
        sa.Column("key_prefix", sa.String(16), unique=True, nullable=False),
        # String(255) leaves room for future argon2/scrypt migration (bcrypt = 60 chars).
        sa.Column("key_hash", sa.String(255), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("tier", sa.String(20), nullable=False),
        sa.Column(
            "status",
            sa.String(20),
            nullable=False,
            server_default="active",
        ),
        sa.Column(
            "last_used_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "expires_at",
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
        sa.CheckConstraint(_TIER_CHECK, name="ck_api_keys_tier"),
        sa.CheckConstraint(
            "status IN ('active', 'revoked')",
            name="ck_api_keys_status",
        ),
    )
    op.create_index("idx_api_keys_user_id", "api_keys", ["user_id"])
    # unique=True on key_prefix already creates a btree index; no separate create_index needed.

    # ------------------------------------------------------------------
    # subscriptions
    # ------------------------------------------------------------------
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

    # ------------------------------------------------------------------
    # api_usage
    # ------------------------------------------------------------------
    op.create_table(
        "api_usage",
        sa.Column(
            "id",
            sa.BigInteger(),
            primary_key=True,
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "api_key_id",
            sa.BigInteger(),
            sa.ForeignKey("api_keys.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("endpoint", sa.String(100), nullable=False),
        sa.Column("status_code", sa.SmallInteger(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("tokens_consumed", sa.Integer(), nullable=True),
        sa.Column(
            "called_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    # Composite indexes for the three main query patterns on api_usage.
    op.create_index(
        "idx_api_usage_key_called",
        "api_usage",
        ["api_key_id", "called_at"],
    )
    op.create_index(
        "idx_api_usage_called",
        "api_usage",
        ["called_at"],
    )
    op.create_index(
        "idx_api_usage_key_status",
        "api_usage",
        ["api_key_id", "status_code"],
    )


def downgrade() -> None:
    # Drop in reverse dependency order (api_usage references api_keys,
    # api_keys and subscriptions reference users).
    op.drop_index("idx_api_usage_key_status", table_name="api_usage")
    op.drop_index("idx_api_usage_called", table_name="api_usage")
    op.drop_index("idx_api_usage_key_called", table_name="api_usage")
    op.drop_table("api_usage")

    op.drop_index("idx_subscriptions_user_id", table_name="subscriptions")
    op.drop_table("subscriptions")

    op.drop_index("idx_api_keys_user_id", table_name="api_keys")
    # idx_api_keys_key_prefix was not created explicitly (unique=True handles it).
    op.drop_table("api_keys")

    # idx_users_email was not created explicitly (unique=True handles it).
    op.drop_table("users")
