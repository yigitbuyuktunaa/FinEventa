"""SQLAlchemy 2.0 async ORM models.

All models use Mapped[]/mapped_column() syntax (SQLAlchemy 2.0 style).
Relationships are defined with Mapped[] type annotations.

Sprint 0 scope: Company, KapNotification, KapEnrichment.
Sprint 1+ scope: FinancialAnalysis, User, ApiKey, Subscription, ApiUsage.

Refer to README.md Section 6 (Veri Modeli) for the canonical DDL.
"""

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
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
        # Partial index: only pending/failed rows, the worker's primary scan target.
        Index(
            "idx_kap_enrichment",
            "enrichment_status",
            postgresql_where="enrichment_status IN ('pending', 'failed')",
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
        UniqueConstraint("notification_id", name="uq_kap_enrichments_notification_id"),
    )
