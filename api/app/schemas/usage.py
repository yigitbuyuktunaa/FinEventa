"""Pydantic schemas for usage reporting endpoints."""

from pydantic import BaseModel, ConfigDict


class UsageEndpointBreakdownSchema(BaseModel):
    """Usage aggregate for a single endpoint template."""

    model_config = ConfigDict(frozen=True)

    endpoint: str
    requests: int
    tokens: int


class UsageTodayResponseSchema(BaseModel):
    """Current user's API usage since UTC midnight."""

    model_config = ConfigDict(frozen=True)

    period: str
    requests: int
    tokens: int
    by_endpoint: list[UsageEndpointBreakdownSchema]
