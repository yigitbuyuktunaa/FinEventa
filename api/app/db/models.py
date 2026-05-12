"""SQLAlchemy 2.0 async ORM models.

All models use mapped_column() syntax (2.0 style).
Relationships are defined with Mapped[] type annotations.

TODO(backend-dev): Implement full model definitions for:
  - Company
  - KapNotification
  - KapEnrichment
  - FinancialAnalysis
  - User
  - ApiKey
  - Subscription
  - ApiUsage

Refer to README.md Section 6 (Veri Modeli) for the full schema SQL.
Each model maps 1:1 to a DB table.  All datetime columns are timezone-aware
(TIMESTAMPTZ in Postgres).
"""

from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import DeclarativeBase, MappedColumn, mapped_column


class Base(DeclarativeBase):
    """Declarative base for all models."""


class TimestampMixin:
    """Adds created_at / updated_at columns to any model.

    Both columns are set automatically by the DB (server_default=func.now()).
    updated_at should be set via an onupdate trigger or explicit assignment.
    """

    created_at: MappedColumn[datetime] = mapped_column(
        server_default=func.now(),
        nullable=False,
    )
    updated_at: MappedColumn[datetime] = mapped_column(
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
