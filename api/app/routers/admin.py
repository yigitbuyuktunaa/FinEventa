"""Internal operational status endpoints."""

from fastapi import APIRouter, Depends, Request
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.repositories.kap import ENRICHMENT_STATUSES, KapNotificationRepository
from app.db.session import get_session
from app.middleware.internal_auth import require_internal_admin_token
from app.schemas.admin import AdminStatusSchema, AIConfigStatusSchema, DependencyHealthSchema
from app.schemas.pagination import Envelope
from app.utils.logging import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/internal", tags=["internal"])


async def _redis_status(request: Request) -> str:
    redis = getattr(request.app.state, "redis", None)
    if not isinstance(redis, Redis):
        return "unavailable"
    try:
        await redis.ping()
    except Exception:
        logger.warning("admin_status_redis_ping_failed", exc_info=True)
        return "error"
    return "ok"


@router.get(
    "/status",
    response_model=Envelope[AdminStatusSchema],
    response_model_exclude={"pagination"},
)
async def get_internal_status(
    request: Request,
    _admin: None = Depends(require_internal_admin_token),
    session: AsyncSession = Depends(get_session),
) -> Envelope[AdminStatusSchema]:
    """Return an internal health and pipeline status snapshot."""
    postgres_status = "ok"
    try:
        await session.execute(text("SELECT 1"))
    except Exception:
        logger.warning("admin_status_postgres_ping_failed", exc_info=True)
        postgres_status = "error"

    last_scrape_at = None
    notifications_today = 0
    enrichment_status_counts = dict.fromkeys(ENRICHMENT_STATUSES, 0)
    if postgres_status == "ok":
        repo = KapNotificationRepository(session)
        try:
            last_scrape_at = await repo.last_fetched_at()
            notifications_today = await repo.count_today()
            enrichment_status_counts = await repo.count_by_enrichment_status()
        except Exception:
            logger.warning("admin_status_repository_query_failed", exc_info=True)
            postgres_status = "error"

    settings = get_settings()
    data = AdminStatusSchema(
        last_scrape_at=last_scrape_at,
        notifications_today=notifications_today,
        enrichment_status_counts=enrichment_status_counts,
        dependencies=DependencyHealthSchema(
            postgres=postgres_status,
            redis=await _redis_status(request),
        ),
        ai_config=AIConfigStatusSchema(
            anthropic_key_present=bool(settings.ANTHROPIC_API_KEY),
            openai_key_present=bool(settings.OPENAI_API_KEY),
            primary_model=settings.AI_PRIMARY_MODEL,
        ),
    )
    return Envelope(data=data)
