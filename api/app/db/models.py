"""SQLAlchemy 2.0 async ORM models.

All models use Mapped[]/mapped_column() syntax (SQLAlchemy 2.0 style).
Relationships are defined with Mapped[] type annotations.

Sprint 0 scope: Company, KapNotification, KapEnrichment.
Sprint 1 scope: User, ApiKey, Subscription, ApiUsage.
Sprint 1+ scope: FinancialAnalysis.

Refer to README.md Section 6 (Veri Modeli) for the canonical DDL.
"""

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, MappedColumn, mapped_column, relationship


def _utcnow() -> datetime:
    """Return a timezone-naive UTC datetime for DB writes.

    asyncpg cannot write timezone-aware datetimes to TIMESTAMP WITHOUT TIME ZONE columns.
    All server_default columns are handled by the DB itself; this is only used for
    Python-side defaults on non-server-defaulted columns.
    """
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    """Declarative base for all models."""


class TimestampMixin:
    """Adds created_at / updated_at columns managed by the DB server."""

    created_at: MappedColumn[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: MappedColumn[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class Company(TimestampMixin, Base):
    """BIST company master record.

    ticker is the primary key (e.g. "AKBNK").
    metadata_json maps to the DB column named "metadata" (reserved word in SQLAlchemy).
    """

    __tablename__ = "companies"

    ticker: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    sector: Mapped[str | None] = mapped_column(String(100), nullable=True)
    market: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # "metadata" is a reserved attribute name on DeclarativeBase; use column() override.
    metadata_json: Mapped[dict] = mapped_column(  # type: ignore[type-arg]
        "metadata",
        JSONB,
        nullable=False,
        server_default="{}",
    )

    notifications: Mapped[list["KapNotification"]] = relationship(
        "KapNotification",
        back_populates="company",
        lazy="noload",
    )

    __table_args__ = (Index("idx_companies_sector", "sector"),)


class KapNotification(Base):
    """Raw KAP disclosure notification fetched by the scraper."""

    __tablename__ = "kap_notifications"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kap_id: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    ticker: Mapped[str | None] = mapped_column(
        String(10),
        ForeignKey("companies.ticker", ondelete="SET NULL"),
        nullable=True,
    )
    subject: Mapped[str | None] = mapped_column(String(500), nullable=True)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    pdf_urls: Mapped[list[str]] = mapped_column(
        ARRAY(String),
        nullable=False,
        server_default="{}",
    )
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    enrichment_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="pending",
    )
    processing_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    processing_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    company: Mapped["Company | None"] = relationship(
        "Company",
        back_populates="notifications",
        lazy="noload",
    )
    enrichment: Mapped["KapEnrichment | None"] = relationship(
        "KapEnrichment",
        back_populates="notification",
        uselist=False,
        lazy="noload",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint(
            "enrichment_status IN ('pending', 'processing', 'done', 'failed')",
            name="ck_kap_notifications_enrichment_status",
        ),
        Index("idx_kap_ticker_date", "ticker", "published_at"),
        Index("idx_kap_published", "published_at"),
        # Partial index: pending rows are the worker's primary scan target.
        Index(
            "idx_kap_enrichment",
            "enrichment_status",
            postgresql_where="enrichment_status = 'pending'",
        ),
    )


class KapEnrichment(Base):
    """AI-generated enrichment for a single KAP notification."""

    __tablename__ = "kap_enrichments"

    notification_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("kap_notifications.id", ondelete="CASCADE"),
        primary_key=True,
    )
    summary_tr: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    sentiment_score: Mapped[float | None] = mapped_column(
        Numeric(3, 2),
        nullable=True,
    )
    category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    importance: Mapped[str | None] = mapped_column(String(10), nullable=True)
    ai_model: Mapped[str | None] = mapped_column(String(50), nullable=True)
    ai_cost_usd: Mapped[float | None] = mapped_column(Numeric(10, 6), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence_score: Mapped[float | None] = mapped_column(Numeric(4, 3), nullable=True)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    notification: Mapped["KapNotification"] = relationship(
        "KapNotification",
        back_populates="enrichment",
        lazy="noload",
    )

    __table_args__ = (
        CheckConstraint(
            "sentiment_score IS NULL OR (sentiment_score >= -1.0 AND sentiment_score <= 1.0)",
            name="ck_kap_enrichments_sentiment_score",
        ),
        CheckConstraint(
            "importance IS NULL OR importance IN ('low', 'medium', 'high')",
            name="ck_kap_enrichments_importance",
        ),
        CheckConstraint(
            "category IS NULL OR category IN ('announcement', 'dividend', 'agm_egm', "
            "'management_change', 'capital_increase', 'financial_report', "
            "'material_event', 'share_buyback', 'related_party', 'regulatory', 'other')",
            name="ck_kap_enrichments_category",
        ),
        CheckConstraint(
            "confidence_score IS NULL OR (confidence_score >= 0.0 AND confidence_score <= 1.0)",
            name="ck_kap_enrichments_confidence_score",
        ),
        UniqueConstraint("notification_id", name="uq_kap_enrichments_notification_id"),
    )


# ---------------------------------------------------------------------------
# Sprint 1: Auth foundation
# ---------------------------------------------------------------------------

# Tier values shared between ApiKey and Subscription.
# Kept as a module-level constant so the CheckConstraint SQL is written once.
_TIER_CHECK = "tier IN ('free', 'hobby', 'startup', 'pro', 'enterprise')"


class User(TimestampMixin, Base):
    """Registered API user.

    Passwords are stored as bcrypt hashes (60 chars).  Plaintext is never
    persisted.  status='disabled' blocks all authentication without deleting
    the account.
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # unique=True creates the btree index; no separate index=True needed.
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    # String(255) leaves room for future argon2/scrypt migration (bcrypt = 60 chars).
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="active",
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    api_keys: Mapped[list["ApiKey"]] = relationship(
        "ApiKey",
        back_populates="user",
        lazy="noload",
    )
    subscriptions: Mapped[list["Subscription"]] = relationship(
        "Subscription",
        back_populates="user",
        lazy="noload",
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'disabled')",
            name="ck_users_status",
        ),
    )


class ApiKey(TimestampMixin, Base):
    """API key issued to a user.

    key_prefix (first 16 chars of the raw key) is stored in plaintext for
    fast lookup by the auth middleware.  key_hash is the bcrypt hash of the
    full raw key -- the plaintext is never stored.

    status='revoked' is a soft delete: the row is kept for audit history but
    get_by_prefix only returns active keys.
    """

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # index=True kept; unique=True on key_prefix already creates its own index.
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # unique=True creates the btree index; no separate index=True needed.
    key_prefix: Mapped[str] = mapped_column(
        String(16),
        unique=True,
        nullable=False,
    )
    # String(255) leaves room for future argon2/scrypt migration (bcrypt = 60 chars).
    key_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    tier: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="active",
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user: Mapped["User"] = relationship(
        "User",
        back_populates="api_keys",
        lazy="noload",
    )
    usage_records: Mapped[list["ApiUsage"]] = relationship(
        "ApiUsage",
        back_populates="api_key",
        lazy="noload",
    )

    __table_args__ = (
        CheckConstraint(_TIER_CHECK, name="ck_api_keys_tier"),
        CheckConstraint(
            "status IN ('active', 'revoked')",
            name="ck_api_keys_status",
        ),
    )


class Subscription(TimestampMixin, Base):
    """Stripe-backed subscription for a user.

    stripe_customer_id and stripe_subscription_id are nullable on creation
    because the row is opened before the Stripe API call completes.  They are
    backfilled by the webhook handler on the first invoice.succeeded event.
    """

    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tier: Mapped[str] = mapped_column(String(20), nullable=False)
    # NOTE: Do not include in structured logs. Stripe IDs are not PII per
    # se, but Stripe's docs recommend treating them as sensitive identifiers.
    # nullable=True + unique=True: PostgreSQL allows multiple NULLs because
    # NULLs are not equal under uniqueness. Intentional: signup creates the
    # row, Stripe IDs are populated later by webhook.
    stripe_customer_id: Mapped[str | None] = mapped_column(
        String(100),
        unique=True,
        nullable=True,
    )
    # NOTE: Do not include in structured logs. Stripe IDs are not PII per
    # se, but Stripe's docs recommend treating them as sensitive identifiers.
    # nullable=True + unique=True: PostgreSQL allows multiple NULLs because
    # NULLs are not equal under uniqueness. Intentional: signup creates the
    # row, Stripe IDs are populated later by webhook.
    stripe_subscription_id: Mapped[str | None] = mapped_column(
        String(100),
        unique=True,
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    current_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user: Mapped["User"] = relationship(
        "User",
        back_populates="subscriptions",
        lazy="noload",
    )

    __table_args__ = (
        CheckConstraint(_TIER_CHECK, name="ck_subscriptions_tier"),
        CheckConstraint(
            "status IN ('active', 'canceled', 'past_due', 'incomplete', 'trialing')",
            name="ck_subscriptions_status",
        ),
    )


class ApiUsage(Base):
    """One row per API request.  Used for rate limiting, billing, and dashboards.

    No TimestampMixin: called_at serves as the single creation timestamp.
    updated_at would never be written so the column would just waste space.

    tokens_consumed is null for non-AI endpoints.  The AI enricher sets it
    from the provider's usage.input_tokens + usage.output_tokens.
    """

    __tablename__ = "api_usage"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # No index=True: composite idx_api_usage_key_called already covers (api_key_id, called_at).
    api_key_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("api_keys.id", ondelete="CASCADE"),
        nullable=False,
    )
    endpoint: Mapped[str] = mapped_column(String(100), nullable=False)
    status_code: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    tokens_consumed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # No index=True: idx_api_usage_called in __table_args__ covers this column.
    called_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    api_key: Mapped["ApiKey"] = relationship(
        "ApiKey",
        back_populates="usage_records",
        lazy="noload",
    )

    __table_args__ = (
        # Per-key timeline: rate limiting and per-key dashboards.
        Index("idx_api_usage_key_called", "api_key_id", "called_at"),
        # Global timeline: cost dashboard across all keys.
        Index("idx_api_usage_called", "called_at"),
        # Per-key error rate: error-rate dashboards.
        Index("idx_api_usage_key_status", "api_key_id", "status_code"),
    )
