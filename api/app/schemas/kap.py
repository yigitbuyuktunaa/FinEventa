"""Pydantic response schemas for KAP notification and enrichment resources."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class KapNotificationResponseSchema(BaseModel):
    """Serialized view of a KapNotification record returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kap_id: str
    ticker: str | None
    subject: str | None
    published_at: datetime
    enrichment_status: str


class KapEnrichmentResponseSchema(BaseModel):
    """Serialized view of a KapEnrichment record returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    summary_tr: str | None
    summary_en: str | None
    sentiment_score: float | None
    category: str | None
    importance: str | None
