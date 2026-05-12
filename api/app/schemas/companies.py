"""Pydantic response schemas for Company resources."""

from pydantic import BaseModel, ConfigDict


class CompanyResponseSchema(BaseModel):
    """Serialized view of a Company record returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    ticker: str
    name: str
    sector: str | None
    market: str | None
