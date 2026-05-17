"""Pagination envelope and meta types for list endpoints."""

from collections.abc import Mapping
from typing import Generic, TypeVar
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict

DISCLAIMER: str = "Bu API yatirim tavsiyesi degildir."

T = TypeVar("T")


class PaginationMeta(BaseModel):
    model_config = ConfigDict(frozen=True)

    total: int
    limit: int
    offset: int
    next: str | None


class Envelope(BaseModel, Generic[T]):
    data: T
    pagination: PaginationMeta | None = None
    disclaimer: str = DISCLAIMER


def build_pagination(
    *,
    total: int,
    limit: int,
    offset: int,
    base_path: str,
    query_params: Mapping[str, str | int | None],
) -> PaginationMeta:
    """Construct PaginationMeta with optional next URL preserving filter params."""
    next_offset = offset + limit
    has_next = next_offset < total
    next_url: str | None = None
    if has_next:
        clean: dict[str, str] = {
            k: str(v)
            for k, v in query_params.items()
            if v is not None and k not in {"offset", "limit"}
        }
        clean["limit"] = str(limit)
        clean["offset"] = str(next_offset)
        next_url = f"{base_path}?{urlencode(clean)}"
    return PaginationMeta(total=total, limit=limit, offset=offset, next=next_url)
