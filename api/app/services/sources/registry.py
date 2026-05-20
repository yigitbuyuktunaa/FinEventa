"""Source adapter registry. Env-driven enable/disable."""

from __future__ import annotations

from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.repositories.kap import KapNotificationRepository
from app.services.sources.base import SourceAdapter
from app.services.sources.kap import KapAdapter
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

    # Reserved adapters: flag set but adapter not yet implemented.
    # Silent ignore is replaced by visible warning log so misconfigured deployments
    # are caught during startup, not at query time.
    if settings.SEC_EDGAR_ENABLED:
        logger.warning(
            "source_adapter_enabled_but_not_implemented",
            source="sec_edgar",
            note="SEC EDGAR adapter ships in Sprint 3 PR-6.",
        )
    if settings.TCMB_EVDS_ENABLED:
        logger.warning(
            "source_adapter_enabled_but_not_implemented",
            source="tcmb_evds",
            note="TCMB EVDS adapter ships in Sprint 3 PR-7.",
        )
    if settings.TUIK_ENABLED:
        logger.warning(
            "source_adapter_enabled_but_not_implemented",
            source="tuik",
            note="TUIK adapter ships in Sprint 3 PR-8.",
        )

    return SourceRegistry(adapters)
