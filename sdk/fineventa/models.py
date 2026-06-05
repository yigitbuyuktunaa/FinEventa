"""Pydantic v2 models for the FinEventa API response envelope."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class Enrichment(BaseModel):
    """AI enrichment result attached to a FilingDetail."""

    model_config = ConfigDict(extra="ignore")

    notification_id: int
    summary_tr: str | None = None
    summary_en: str | None = None
    sentiment_score: float | None = None
    category: str | None = None
    event_subtype: str | None = None
    importance: str | None = None


class Filing(BaseModel):
    """A single filing from the list or detail endpoint."""

    model_config = ConfigDict(extra="ignore")

    id: int
    kap_id: str | None = None
    ticker: str | None = None
    subject: str | None = None
    published_at: datetime
    enrichment_status: str
    source: str
    filing_type: str | None = None
    external_id: str
    source_url: str


class FilingDetail(Filing):
    """A filing with full content and enrichment fields.

    Returned by GET /v1/filings/{id} and GET /v1/filings/latest.
    """

    content: str | None = None
    pdf_urls: list[str]
    fetched_at: datetime
    enrichment: Enrichment | None = None


class Pagination(BaseModel):
    """Offset-based pagination metadata returned in list responses."""

    model_config = ConfigDict(extra="ignore")

    total: int
    limit: int
    offset: int
    next: str | None = None


class FilingsPage(BaseModel):
    """Wrapper for a paginated filings list response."""

    items: list[Filing]
    pagination: Pagination


class Health(BaseModel):
    """Health endpoint response; allows extra fields because the shape may vary."""

    model_config = ConfigDict(extra="allow")

    status: str
