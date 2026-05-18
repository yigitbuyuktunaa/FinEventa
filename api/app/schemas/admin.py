"""Schemas for internal operational endpoints."""

from pydantic import AwareDatetime, BaseModel, ConfigDict


class DependencyHealthSchema(BaseModel):
    """Health snapshot for service dependencies."""

    model_config = ConfigDict(frozen=True)

    postgres: str
    redis: str


class AIConfigStatusSchema(BaseModel):
    """Non-secret AI configuration visibility for operators."""

    model_config = ConfigDict(frozen=True)

    anthropic_key_present: bool
    openai_key_present: bool
    primary_model: str


class AdminStatusSchema(BaseModel):
    """Internal status payload used by runbooks and demos."""

    model_config = ConfigDict(frozen=True)

    last_scrape_at: AwareDatetime | None
    notifications_today: int
    enrichment_status_counts: dict[str, int]
    dependencies: DependencyHealthSchema
    ai_config: AIConfigStatusSchema
