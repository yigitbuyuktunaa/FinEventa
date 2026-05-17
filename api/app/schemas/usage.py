"""Pydantic schemas for usage reporting endpoints."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict


class UsageEndpointBreakdownSchema(BaseModel):
    """Usage aggregate for a single endpoint template."""

    model_config = ConfigDict(frozen=True)

    endpoint: str
    requests: int
    tokens: int


class UsageTodayResponseSchema(BaseModel):
    """Current user's API usage since UTC midnight."""

    model_config = ConfigDict(frozen=True)

    period: Literal["today_utc"]
    period_start: AwareDatetime
    period_end: AwareDatetime
    requests: int
    tokens: int
    by_endpoint: list[UsageEndpointBreakdownSchema]
