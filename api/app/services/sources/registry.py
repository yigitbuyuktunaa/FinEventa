"""Source adapter registry. Env-driven enable/disable."""

from __future__ import annotations

from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.repositories.kap import KapNotificationRepository
from app.db.repositories.sec_companies import SecCompanyRepository
from app.services.sources.base import SourceAdapter
from app.services.sources.kap import KapAdapter
from app.services.sources.sec_edgar import SecEdgarAdapter
from app.services.sources.tcmb_evds import TcmbEvdsAdapter
from app.utils.logging import get_logger

logger = get_logger(__name__)


class SourceRegistry:
    """Holds enabled SourceAdapter instances. Not cached; per-call lifecycle."""

    def __init__(self, adapters: list[SourceAdapter]) -> None:
        self._adapters = adapters

    def enabled_adapters(self) -> list[SourceAdapter]:
        """Return all currently enabled adapters."""
        return list(self._adapters)

    def get(self, name: str) -> SourceAdapter | None:
        """Return adapter by name, or None if not found."""
        for adapter in self._adapters:
            if adapter.name == name:
                return adapter
        return None


def get_registry(
    settings: Settings,
    http_client: httpx.AsyncClient,
    session: AsyncSession,
    fixture_dir: Path | None = None,
) -> SourceRegistry:
    """Build a fresh SourceRegistry from current Settings.

    NOT cached: tests change env/config; global cache leaks state across tests.
    Worker creates this once per iteration.
    """
    adapters: list[SourceAdapter] = []

    # Fixture-mode fallback: tests/CI set KAP_FIXTURE_MODE=True without
    # KAP_SCRAPING_ENABLED. Auto-enable but log loudly so prod mistakes are visible.
    kap_enabled = settings.KAP_SCRAPING_ENABLED
    if settings.KAP_FIXTURE_MODE and not kap_enabled:
        logger.warning(
            "kap_scraping_enabled_by_fixture_mode",
            reason="KAP_FIXTURE_MODE=True overrides KAP_SCRAPING_ENABLED=False",
        )
        kap_enabled = True

    if kap_enabled:
        repo = KapNotificationRepository(session)
        adapters.append(KapAdapter(http_client, repo, fixture_dir=fixture_dir))

    if settings.SEC_EDGAR_ENABLED:
        if not settings.SEC_USER_AGENT:
            logger.error(
                "sec_edgar_user_agent_missing",
                note=(
                    "SEC_EDGAR_ENABLED=true but SEC_USER_AGENT is empty. "
                    "Adapter skipped. Set SEC_USER_AGENT='AppName contact@email.com'."
                ),
            )
        else:
            sec_company_repo = SecCompanyRepository(session)
            sec_fixture_dir = (fixture_dir / "sec_edgar") if fixture_dir else None
            adapters.append(
                SecEdgarAdapter(
                    http_client=http_client,
                    company_repo=sec_company_repo,
                    user_agent=settings.SEC_USER_AGENT,
                    fixture_dir=sec_fixture_dir,
                )
            )
    if settings.TCMB_EVDS_ENABLED:
        if not settings.TCMB_EVDS_API_KEY:
            logger.error(
                "tcmb_evds_api_key_missing",
                note=(
                    "TCMB_EVDS_ENABLED=true but TCMB_EVDS_API_KEY is empty. "
                    "Adapter skipped. Register at https://evds2.tcmb.gov.tr."
                ),
            )
        else:
            tcmb_fixture_dir = (fixture_dir / "tcmb_evds") if fixture_dir else None
            adapters.append(
                TcmbEvdsAdapter(
                    http_client=http_client,
                    api_key=settings.TCMB_EVDS_API_KEY,
                    lookback_days=settings.TCMB_EVDS_LOOKBACK_DAYS,
                    fixture_dir=tcmb_fixture_dir,
                )
            )
    if settings.TUIK_ENABLED:
        logger.warning(
            "source_adapter_enabled_but_not_implemented",
            source="tuik",
            note="TUIK adapter ships in Sprint 3 PR-8.",
        )

    return SourceRegistry(adapters)
