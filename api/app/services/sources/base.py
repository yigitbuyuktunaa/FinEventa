"""Source adapter abstractions for multi-source filing ingestion.

ParsedFiling is the source-agnostic intermediate dataclass that every adapter
returns. The persistence layer maps it onto KapNotification (legacy table name,
kept for backward compat).
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, ClassVar

from app.utils.logging import get_logger

if TYPE_CHECKING:
    from app.db.repositories.kap import KapNotificationRepository
    from app.schemas.kap import FilingResponseSchema

logger = get_logger(__name__)


@dataclass(frozen=True)
class ParsedFiling:
    """Source-agnostic representation of a single filing/disclosure/indicator."""

    source: str  # 'kap', 'sec_edgar', 'tcmb_evds', 'tuik'
    external_id: str  # unique within (source); upsert dedup key
    ticker: str | None
    subject: str | None
    content: str | None
    raw_html: str | None
    published_at: datetime
    filing_type: str | None = None
    pdf_urls: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        # Naive datetime rejected here -- Sprint 1 datetime debt must not
        # propagate into this new abstraction layer.
        if self.published_at.tzinfo is None:
            raise ValueError(
                f"ParsedFiling.published_at must be timezone-aware; "
                f"got naive datetime {self.published_at!r}"
            )


@dataclass(frozen=True)
class SourcePersistResult:
    """Outcome of persisting a batch of filings. Source-agnostic.

    Replaces the legacy KAP-specific ScraperRunResult at the adapter boundary.
    KapScraper still uses ScraperRunResult internally; KapAdapter maps to this.

    inserted_filings holds the serialized FilingResponseSchema for each newly
    inserted row (not updates). Serialized while the session is still open so
    ORM attribute access is safe. Used by workers to publish to Redis pub/sub.
    """

    source: str
    fetched: int
    inserted: int
    updated: int
    failed: int
    duration_ms: int
    inserted_filings: list[FilingResponseSchema] = field(default_factory=list)


class SourceAdapter(ABC):
    """Abstract base for source adapters (KAP, SEC EDGAR, TCMB EVDS, TUIK)."""

    # Registry key. Subclasses set this as a class attribute.
    name: ClassVar[str]

    @abstractmethod
    async def fetch_latest(self, limit: int = 50) -> list[ParsedFiling]:
        """Return up to `limit` ParsedFiling objects from this source.

        Adapter handles HTTP, retries, parsing. Should not persist.
        """
        raise NotImplementedError

    async def persist_batch(
        self,
        filings: list[ParsedFiling],
        repo: KapNotificationRepository,
    ) -> SourcePersistResult:
        """Persist filings via repo.upsert() using (source, external_id) dedup.

        Concrete on the base class so all adapters share the same upsert path
        (PR-2 refactored upsert to ON CONFLICT (source, external_id) with
        kap_id fallback for backward compat).

        Caller must commit the session.

        Publish semantics note: insert-vs-update is decided by a pre-check SELECT
        (get_by_source_external_id) followed by an upsert, which is not atomic. If
        two workers ever poll the same source concurrently, a row could be counted
        as "inserted" by both and published twice. Single-worker-per-source is the
        current deployment, so this is benign; downstream stream consumers must be
        idempotent regardless (treat publish as at-least-once on external_id).
        """
        # This local import is load-bearing, not optional: `from __future__ import
        # annotations` at the top of this module turns the TYPE_CHECKING-guarded
        # FilingResponseSchema import into a string annotation only, so the name is
        # NOT available at runtime. We call model_validate() below, so we must
        # import the real class here. (schemas/kap.py does not import this module,
        # so there is no actual cycle; the import simply needs to be runtime-visible.)
        from app.schemas.kap import FilingResponseSchema

        start = time.monotonic()
        inserted = 0
        updated = 0
        failed = 0
        inserted_filings: list[FilingResponseSchema] = []

        for filing in filings:
            try:
                # Check existence to count insert vs update.
                existing = await repo.get_by_source_external_id(
                    source=filing.source,
                    external_id=filing.external_id,
                )
                row = await repo.upsert(
                    kap_id=filing.external_id if filing.source == "kap" else None,
                    ticker=filing.ticker,
                    subject=filing.subject,
                    content=filing.content,
                    raw_html=filing.raw_html,
                    pdf_urls=filing.pdf_urls,
                    published_at=filing.published_at,
                    source=filing.source,
                    external_id=filing.external_id,
                    filing_type=filing.filing_type,
                )
                if existing is None:
                    inserted += 1
                    # Serialize while the session is still open; avoids
                    # post-commit lazy-load / expire errors on ORM attributes.
                    inserted_filings.append(FilingResponseSchema.model_validate(row))
                else:
                    updated += 1
            except Exception as exc:
                failed += 1
                logger.warning(
                    "filing_persist_failed",
                    source=filing.source,
                    external_id=filing.external_id,
                    error_type=type(exc).__name__,
                    error_message=str(exc)[:200],  # truncate; avoids leaking HTML/URLs
                )

        duration_ms = int((time.monotonic() - start) * 1000)
        return SourcePersistResult(
            source=self.name,
            fetched=len(filings),
            inserted=inserted,
            updated=updated,
            failed=failed,
            duration_ms=duration_ms,
            inserted_filings=inserted_filings,
        )
