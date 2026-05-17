"""Pydantic response schemas for AI enrichment result endpoints."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict


class EnrichmentPendingResponseSchema(BaseModel):
    """Public pending view for an unprocessed KAP notification."""

    model_config = ConfigDict(frozen=True)

    notification_id: int
    status: Literal["pending", "processing"]
    message: str


class SummaryResponseSchema(BaseModel):
    """Public summary view for a processed KAP notification."""

    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    summary_tr: str | None
    summary_en: str | None
    processed_at: AwareDatetime


class SentimentResponseSchema(BaseModel):
    """Public sentiment view for a processed KAP notification."""

    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    sentiment_score: float | None
    processed_at: AwareDatetime


class ClassifyResponseSchema(BaseModel):
    """Public classification view for a processed KAP notification."""

    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    category: str | None
    importance: str | None
    processed_at: AwareDatetime
