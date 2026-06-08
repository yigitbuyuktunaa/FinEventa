"""SQLAlchemy 2.0 async ORM models.

All models use Mapped[]/mapped_column() syntax (SQLAlchemy 2.0 style).
Relationships are defined with Mapped[] type annotations.

Sprint 0 scope: Company, KapNotification, KapEnrichment.
Sprint 1 scope: User, ApiKey, ApiUsage.
Sprint 3 scope: SecCompany.

Refer to README.md Section 6 (Veri Modeli) for the canonical DDL.
"""

from datetime import UTC, date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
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

    __table_args__ = (Index("idx_companies_sector", "sector"),)


class KapNotification(Base):
    """Raw filing notification fetched by an ingestion adapter.

    source identifies the data provider (kap, sec_edgar, tcmb_evds, tuik).
    external_id is the provider-scoped unique identifier for this filing.
    The composite (source, external_id) is the natural dedup key (unique index
    uq_filings_source_external in the DB).

    kap_id is retained for KAP-origin rows and is nullable so that non-KAP
    sources (SEC, TCMB, TuIK) do not need to populate it.
    """

    __tablename__ = "kap_notifications"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # kap_id is nullable: non-KAP sources do not have a KAP identifier.
    # The DB-level UNIQUE constraint on kap_id was dropped in migration 005;
    # deduplication now uses the (source, external_id) composite index.
    kap_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # FK to companies.ticker was dropped in migration 006: non-BIST tickers
    # (e.g. "AAPL" from SEC EDGAR) would violate the constraint.
    ticker: Mapped[str | None] = mapped_column(String(10), nullable=True)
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
    # Multi-source fields added in migration 005.
    source: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="kap",
    )
    filing_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # external_id is NOT NULL at the DB level (enforced after backfill in migration 005).
    # The model declares it nullable=True because SQLAlchemy autogenerate is not used
    # for this migration; the DB constraint is managed exclusively by Alembic.
    external_id: Mapped[str | None] = mapped_column(String(100), nullable=True)

    enrichment: Mapped["KapEnrichment | None"] = relationship(
        "KapEnrichment",
        back_populates="notification",
        uselist=False,
        lazy="noload",
        cascade="all, delete-orphan",
    )
    reaction: Mapped["FilingReaction | None"] = relationship(
        "FilingReaction",
        back_populates="notification",
        uselist=False,
        lazy="noload",
        cascade="all, delete-orphan",
    )
    extraction: Mapped["FilingExtraction | None"] = relationship(
        "FilingExtraction",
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
        CheckConstraint(
            "source IN ('kap', 'sec_edgar', 'tcmb_evds', 'tuik')",
            name="ck_filings_source",
        ),
        Index("idx_kap_ticker_date", "ticker", "published_at"),
        Index("idx_kap_published", "published_at"),
        # Partial index: pending rows are the worker's primary scan target.
        Index(
            "idx_kap_enrichment",
            "enrichment_status",
            postgresql_where="enrichment_status = 'pending'",
        ),
        # Dedup key for multi-source ingestion (migration 005).
        UniqueConstraint("source", "external_id", name="uq_filings_source_external"),
        # Multi-source query indexes added in migration 005.
        Index("idx_filings_source_ticker_date", "source", "ticker", "published_at"),
        Index("idx_filings_source_type_date", "source", "filing_type", "published_at"),
    )


class KapEnrichment(Base):
    """AI-generated enrichment for a single filing notification."""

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
    # event_subtype captures fine-grain sub-category for corporate_action rows.
    # e.g. 'agm_egm', 'share_buyback', 'capital_increase', 'management_change',
    # 'related_party_transaction'. Other categories leave this NULL.
    event_subtype: Mapped[str | None] = mapped_column(String(50), nullable=True)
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
        # Category v2 (migration 005): 9 values. agm_egm/share_buyback/capital_increase/
        # management_change/related_party are now captured as event_subtype under
        # the corporate_action umbrella.
        CheckConstraint(
            "category IS NULL OR category IN ("
            "'announcement', 'dividend', 'corporate_action', 'financial_report', "
            "'material_event', 'regulatory', 'merger_acquisition', 'macro_data', 'other'"
            ")",
            name="ck_kap_enrichments_category_v2",
        ),
        CheckConstraint(
            "confidence_score IS NULL OR (confidence_score >= 0.0 AND confidence_score <= 1.0)",
            name="ck_kap_enrichments_confidence_score",
        ),
        UniqueConstraint("notification_id", name="uq_kap_enrichments_notification_id"),
    )


class SecCompany(TimestampMixin, Base):
    """SEC EDGAR company record, keyed by CIK.

    exchange and sic_code are nullable because company_tickers.json (the bulk
    download used for initial sync) does not include them. They are populated
    later from the company submissions detail endpoint.
    """

    __tablename__ = "sec_companies"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # CIK is zero-padded to 10 digits by SEC convention.
    cik: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)
    ticker: Mapped[str | None] = mapped_column(String(10), nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    exchange: Mapped[str | None] = mapped_column(String(50), nullable=True)
    sic_code: Mapped[str | None] = mapped_column(String(10), nullable=True)
    last_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        # Partial index: NULL tickers are excluded (no useful lookup target).
        Index(
            "idx_sec_companies_ticker",
            "ticker",
            postgresql_where="ticker IS NOT NULL",
        ),
        Index("idx_sec_companies_synced", "last_synced_at"),
    )


# ---------------------------------------------------------------------------
# Sprint 1: Auth foundation
# ---------------------------------------------------------------------------

# Tier values used by ApiKey.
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


# ---------------------------------------------------------------------------
# Sprint 5-6a: Filing market reactions
# ---------------------------------------------------------------------------


# Valid reaction status values -- must match the DB CHECK constraint.
REACTION_STATUSES = frozenset({"pending", "computed", "unavailable"})

# ---------------------------------------------------------------------------
# Sprint 5-5a: Filing AI extractions
# ---------------------------------------------------------------------------


# Valid extraction status values -- must match the DB CHECK constraint.
EXTRACTION_STATUSES = frozenset({"pending", "computed", "not_applicable", "unavailable"})


class FilingReaction(Base):
    """Precomputed short-term market reaction for a single filing.

    Stores the realized [0,+1] abnormal return (close[t-1] -> close[t+1],
    market-adjusted) for each filing so future endpoints can serve historical
    base rates without live price fetching.

    status lifecycle:
      pending     -- inserted at creation; the price-fetch worker has not run yet.
      computed    -- abnormal_return_0_1 and abnormal_return_0_0 are populated.
      unavailable -- price data could not be obtained; see unavailable_reason.

    The PK is notification_id (one reaction row per filing), mirroring the
    KapEnrichment one-to-one pattern.
    """

    __tablename__ = "filing_reactions"

    notification_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("kap_notifications.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # "pending" | "computed" | "unavailable"
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="pending",
    )
    # Calendar date of the filing event (published_at date in exchange TZ).
    event_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The trading day immediately before event_date (close[t-1] anchor).
    prev_trading_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The first trading day after event_date (close[t+1] for the [0,+1] window).
    next_trading_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Benchmark ticker used for market adjustment (e.g. "SPY").
    benchmark: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # [0,+1] window: close[t-1] -> close[t+1], market-adjusted.
    abnormal_return_0_1: Mapped[float | None] = mapped_column(Numeric(12, 6), nullable=True)
    # [0,0] window: close[t-1] -> close[t], event-day-only (robustness check).
    abnormal_return_0_0: Mapped[float | None] = mapped_column(Numeric(12, 6), nullable=True)
    # Human-readable reason when status='unavailable'.
    unavailable_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Set when status transitions to 'computed' or 'unavailable'.
    computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    notification: Mapped["KapNotification"] = relationship(
        "KapNotification",
        back_populates="reaction",
        lazy="noload",
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'computed', 'unavailable')",
            name="ck_filing_reactions_status",
        ),
        # Partial index: the price-fetch worker scans for pending rows.
        Index(
            "ix_filing_reactions_pending",
            "notification_id",
            postgresql_where="status = 'pending'",
        ),
        # Plain status index: cohort aggregation joins on status='computed'.
        Index("ix_filing_reactions_status", "status"),
    )


_EXTRACTION_STATUS_SQL = (
    "status IN (" + ", ".join(f"'{s}'" for s in sorted(EXTRACTION_STATUSES)) + ")"
)


class FilingExtraction(Base):
    """AI-extracted typed facts for a single filing notification.

    Stores structured data pulled from the filing text (dividend amount,
    buyback size, deal value, guidance ranges, relevant dates) so that
    downstream endpoints can serve typed facts without re-calling the AI.

    status lifecycle:
      pending         -- row inserted; extraction worker has not run yet.
      computed        -- fields/evidence are populated with extracted data.
      not_applicable  -- filing type does not yield structured facts.
      unavailable     -- extraction failed; see unavailable_reason.

    The PK is notification_id (one extraction row per filing), mirroring
    the KapEnrichment / FilingReaction one-to-one pattern.
    extraction_type is set for 'computed' rows; NULL for not_applicable/unavailable.
    """

    __tablename__ = "filing_extractions"

    notification_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("kap_notifications.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # "pending" | "computed" | "not_applicable" | "unavailable"
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    # Extraction type label, e.g. "dividend", "buyback", "capital_increase",
    # "m_and_a", "financial_result". NULL when status is not_applicable/unavailable.
    extraction_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # Validated typed payload (field-name -> typed value).
    fields: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # type: ignore[type-arg]
    # Verbatim snippet map (field-name -> source text).
    evidence: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # type: ignore[type-arg]
    schema_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    confidence_score: Mapped[float | None] = mapped_column(Numeric(4, 3), nullable=True)
    ai_model: Mapped[str | None] = mapped_column(String(50), nullable=True)
    ai_cost_usd: Mapped[float | None] = mapped_column(Numeric(10, 6), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Human-readable reason when status='unavailable'.
    unavailable_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Set when status transitions to 'computed', 'not_applicable', or 'unavailable'.
    computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    notification: Mapped["KapNotification"] = relationship(
        "KapNotification",
        back_populates="extraction",
        lazy="noload",
    )

    __table_args__ = (
        CheckConstraint(
            _EXTRACTION_STATUS_SQL,
            name="ck_filing_extractions_status",
        ),
        # GIN index: JSONB containment queries on fields.
        Index(
            "idx_filing_extractions_fields_gin",
            "fields",
            postgresql_using="gin",
        ),
        # Btree index: filter/group by extraction_type.
        Index("idx_filing_extractions_type", "extraction_type"),
    )
