"""Pydantic response schemas for AI enrichment result endpoints."""

from pydantic import AwareDatetime, BaseModel, ConfigDict


class SummaryResponseSchema(BaseModel):
    """Public summary view for a processed KAP notification."""

    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    summary_tr: str | None
    summary_en: str | None
    prompt_version: str | None
    processed_at: AwareDatetime


class SentimentResponseSchema(BaseModel):
    """Public sentiment view for a processed KAP notification."""

    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    sentiment_score: float | None
    prompt_version: str | None
    processed_at: AwareDatetime


class ClassifyResponseSchema(BaseModel):
    """Public classification view for a processed KAP notification."""

    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    category: str | None
    importance: str | None
    prompt_version: str | None
    processed_at: AwareDatetime
