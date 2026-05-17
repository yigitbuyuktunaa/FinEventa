"""Routers for /v1/companies endpoints.

All endpoints use offset-based pagination and require a valid API key
with rate limit headroom (via require_rate_limit).
"""

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.companies import CompanyRepository
from app.db.session import get_session
from app.exceptions import NotFoundError
from app.middleware.auth import AuthContext
from app.middleware.rate_limit import require_rate_limit
from app.schemas.companies import CompanyResponseSchema
from app.schemas.pagination import Envelope, build_pagination

router = APIRouter(prefix="/companies", tags=["companies"])


@router.get("", response_model=Envelope[list[CompanyResponseSchema]])
async def list_companies(
    sector: str | None = Query(None, max_length=100),
    search: str | None = Query(None, min_length=2, max_length=100),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100_000),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[list[CompanyResponseSchema]]:
    """List companies with optional sector filter and substring search.

    search matches against ticker and name (case-insensitive).
    Pagination: offset-based, max 200 per page.
    """
    repo = CompanyRepository(session)
    rows, total = await repo.list_filtered(sector=sector, search=search, limit=limit, offset=offset)
    return Envelope(
        data=[CompanyResponseSchema.model_validate(r) for r in rows],
        pagination=build_pagination(
            total=total,
            limit=limit,
            offset=offset,
            base_path="/v1/companies",
            query_params={"sector": sector, "search": search},
        ),
    )


@router.get(
    "/{ticker}",
    response_model=Envelope[CompanyResponseSchema],
    response_model_exclude={"pagination"},
)
async def get_company(
    ticker: str = Path(..., min_length=2, max_length=10, pattern=r"^[A-Z0-9]+$"),
    _ctx: AuthContext = Depends(require_rate_limit),
    session: AsyncSession = Depends(get_session),
) -> Envelope[CompanyResponseSchema]:
    """Fetch a single company by ticker symbol.

    ticker must be uppercase alphanumeric (e.g. AKBNK, THYAO).
    Returns 404 if the ticker is not in the database.
    """
    row = await CompanyRepository(session).get_by_ticker(ticker.upper())
    if row is None:
        raise NotFoundError(f"Company '{ticker}' not found.")
    return Envelope(data=CompanyResponseSchema.model_validate(row))
