"""TUiK (Turkish Statistical Institute) placeholder adapter.

This adapter satisfies the SourceAdapter ABC contract so the registry can
register a TUiK source without the worker crashing. The real HTTP fetch
against TUiK's open-data API ships in Sprint 4 (see SPRINT.md). For now,
fetch_latest() returns an empty list and logs a warning each call so it
is visible in monitoring that the adapter is registered but not yet active.
"""

from __future__ import annotations

from typing import ClassVar

from app.services.sources.base import ParsedFiling, SourceAdapter
from app.utils.logging import get_logger

logger = get_logger(__name__)


class TuikAdapter(SourceAdapter):
    name: ClassVar[str] = "tuik"

    async def fetch_latest(self, limit: int = 50) -> list[ParsedFiling]:  # noqa: ARG002
        logger.warning(
            "tuik_adapter_placeholder",
            note=(
                "TUiK adapter is a Sprint 3 PR-8 placeholder. "
                "Real HTTP fetch ships in Sprint 4. Returning no filings."
            ),
        )
        return []
