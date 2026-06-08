"""Integration tests for the AI enrichment enqueue pipeline.

The scheduler task claims pending notifications, marks them processing,
and dispatches one Celery task per notification.  These tests exercise the
claim/enqueue logic directly with the test DB session and a fake enqueue
function, so no Redis broker or real AI provider is used.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import FilingExtraction, KapEnrichment, KapNotification
from app.workers.ai_worker import (
    _enqueue_pending_enrichments_for_session,
    _enrich_async,
    _rescue_orphan_processing_async,
)


class RetryRequestedError(Exception):
    """Raised by the fake Celery task when retry() is requested."""


class _FakeRetryTask:
    max_retries = 3

    def __init__(self, retries: int) -> None:
        self.request = type("Request", (), {"retries": retries})()
        self.retry_exc: Exception | None = None

    def retry(self, *, exc: Exception) -> None:
        self.retry_exc = exc
        raise RetryRequestedError from exc


class _FailingEnricher:
    async def enrich(self, _text: str, source: str | None = None, **kwargs: object) -> object:
        raise RuntimeError("ai provider down")

    async def summarize(self, _text: str) -> object:
        raise AssertionError("summarize should not be called in single-call path")

    async def sentiment(self, _text: str) -> object:
        raise AssertionError("sentiment should not be called after summarize fails")

    async def classify(self, _text: str) -> object:
        raise AssertionError("classify should not be called after summarize fails")


async def _statuses_by_kap_id(
    session: AsyncSession,
) -> dict[str, str]:
    result = await session.execute(
        select(KapNotification.kap_id, KapNotification.enrichment_status)
    )
    return dict(result.all())


async def _status_by_notification_id(
    session: AsyncSession,
    notification_id: int,
) -> str:
    session.expire_all()
    result = await session.execute(
        select(KapNotification.enrichment_status).where(KapNotification.id == notification_id)
    )
    return result.scalar_one()


@pytest.mark.integration
async def test_enqueue_pending_enrichments_enqueues_pending_notifications_only(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    enqueued_ids: list[int] = []
    expected_kap_ids = {"KAP-002", "KAP-004", "KAP-007"}
    expected_ids = {
        notification.id
        for notification in seeded_notifications
        if notification.kap_id in expected_kap_ids
    }

    # Act
    claimed_ids = await _enqueue_pending_enrichments_for_session(
        session=db_session,
        limit=10,
        enqueue_notification=enqueued_ids.append,
    )

    # Assert
    assert set(claimed_ids) == expected_ids
    assert enqueued_ids == claimed_ids

    statuses = await _statuses_by_kap_id(db_session)
    for kap_id in expected_kap_ids:
        assert statuses[kap_id] == "processing"
    assert statuses["KAP-001"] == "done"
    assert statuses["KAP-003"] == "failed"
    assert statuses["KAP-005"] == "processing"
    assert statuses["KAP-006"] == "done"
    assert statuses["KAP-008"] == "done"


@pytest.mark.integration
async def test_enqueue_pending_enrichments_respects_limit_when_claiming_notifications(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    enqueued_ids: list[int] = []

    # Act
    claimed_ids = await _enqueue_pending_enrichments_for_session(
        session=db_session,
        limit=2,
        enqueue_notification=enqueued_ids.append,
    )

    # Assert
    assert len(claimed_ids) == 2
    assert enqueued_ids == claimed_ids

    result = await db_session.execute(
        select(KapNotification).where(KapNotification.id.in_(claimed_ids))
    )
    claimed_rows = list(result.scalars().all())
    assert all(row.enrichment_status == "processing" for row in claimed_rows)
    assert all(row.processing_attempts == 1 for row in claimed_rows)


@pytest.mark.integration
async def test_enqueue_pending_enrichments_rolls_back_claim_when_enqueue_fails(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    before = await _statuses_by_kap_id(db_session)

    def fail_enqueue(_notification_id: int) -> None:
        raise RuntimeError("broker down")

    # Act / Assert
    with pytest.raises(RuntimeError, match="broker down"):
        await _enqueue_pending_enrichments_for_session(
            session=db_session,
            limit=10,
            enqueue_notification=fail_enqueue,
        )

    after = await _statuses_by_kap_id(db_session)
    assert after == before


@pytest.mark.integration
async def test_rescue_orphan_processing_resets_stale_processing_without_incrementing_attempts(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    notification = next(row for row in seeded_notifications if row.kap_id == "KAP-005")
    notification_id = notification.id
    await db_session.execute(
        update(KapNotification)
        .where(KapNotification.id == notification_id)
        .values(
            enrichment_status="processing",
            processing_started_at=datetime.now(UTC) - timedelta(minutes=11),
            processing_attempts=2,
        )
    )
    await db_session.commit()
    session_factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    monkeypatch.setattr("app.workers.ai_worker.AsyncSessionFactory", session_factory)

    # Act
    result = await _rescue_orphan_processing_async(timeout_minutes=10, limit=50)

    # Assert
    assert result.notification_ids == [notification_id]
    db_session.expire_all()
    refreshed = await db_session.get(KapNotification, notification_id)
    assert refreshed is not None
    assert refreshed.enrichment_status == "pending"
    assert refreshed.processing_attempts == 2
    assert refreshed.processing_started_at is None
    assert refreshed.last_error == "orphan_recovered"


@pytest.mark.integration
async def test_rescue_orphan_processing_resets_legacy_processing_with_null_started_at(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    notification = next(row for row in seeded_notifications if row.kap_id == "KAP-005")
    notification_id = notification.id
    await db_session.execute(
        update(KapNotification)
        .where(KapNotification.id == notification_id)
        .values(
            enrichment_status="processing",
            processing_started_at=None,
            processing_attempts=1,
        )
    )
    await db_session.commit()
    session_factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    monkeypatch.setattr("app.workers.ai_worker.AsyncSessionFactory", session_factory)

    # Act
    result = await _rescue_orphan_processing_async(timeout_minutes=10, limit=50)

    # Assert
    assert result.notification_ids == [notification_id]
    db_session.expire_all()
    refreshed = await db_session.get(KapNotification, notification_id)
    assert refreshed is not None
    assert refreshed.enrichment_status == "pending"
    assert refreshed.processing_attempts == 1
    assert refreshed.processing_started_at is None
    assert refreshed.last_error == "orphan_recovered"


@pytest.mark.integration
async def test_enrich_async_keeps_processing_status_when_retry_remains(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    notification_id = next(row.id for row in seeded_notifications if row.kap_id == "KAP-002")
    session_factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    monkeypatch.setattr("app.workers.ai_worker.AsyncSessionFactory", session_factory)
    monkeypatch.setattr(
        "app.workers.ai_worker.build_enricher_from_settings",
        lambda: _FailingEnricher(),
    )
    task = _FakeRetryTask(retries=0)

    # Act / Assert
    with pytest.raises(RetryRequestedError):
        await _enrich_async(task, notification_id)

    assert isinstance(task.retry_exc, RuntimeError)
    assert await _status_by_notification_id(db_session, notification_id) == "processing"


@pytest.mark.integration
async def test_enrich_async_marks_failed_when_final_retry_fails(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When retries are exhausted, the task returns terminally instead of
    calling task.retry() again. The row is marked 'failed' with the
    exception class as last_error.
    """
    # Arrange
    notification_id = next(row.id for row in seeded_notifications if row.kap_id == "KAP-002")
    session_factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    monkeypatch.setattr("app.workers.ai_worker.AsyncSessionFactory", session_factory)
    monkeypatch.setattr(
        "app.workers.ai_worker.build_enricher_from_settings",
        lambda: _FailingEnricher(),
    )
    task = _FakeRetryTask(retries=3)

    # Act
    result = await _enrich_async(task, notification_id)

    # Assert
    assert result == {"status": "failed", "reason": "RuntimeError"}
    assert task.retry_exc is None  # No retry attempt -- terminal failure path
    assert await _status_by_notification_id(db_session, notification_id) == "failed"


# ---------------------------------------------------------------------------
# PR-5: Source-aware AI prompt routing + event_subtype persistence
# ---------------------------------------------------------------------------


def _build_mock_enricher_for_source(
    expected_source: str,
    event_subtype: str | None = None,
) -> MagicMock:
    """Return a mock enricher that captures the source argument and returns a
    pre-built AIEnrichmentResult with optional event_subtype.

    The captured source is stored on .last_called_source so the test can assert
    that the worker forwarded the notification.source value correctly.
    """
    from app.services.ai_enricher import AIEnrichmentResult, AIExtractionResult

    _valid_result = AIEnrichmentResult(
        summary_tr="Test ozeti on birden fazla karakter.",
        summary_en="Test summary with more than ten characters.",
        sentiment_score=0.5,
        category="announcement",
        event_subtype=event_subtype,
        importance="medium",
        confidence_score=0.9,
        tokens_input=100,
        tokens_output=50,
        latency_ms=200,
        cost_usd=0.0005,
        model="claude-haiku-4-5-20251001",
        prompt_version="kap_v1",
    )

    class _CapturingEnricher:
        last_called_source: str | None = None

        async def enrich(  # type: ignore[return]
            self, text: str, source: str | None = None, **kwargs: object
        ) -> object:
            _CapturingEnricher.last_called_source = source
            return _valid_result

        async def extract(  # type: ignore[return]
            self, content: str, *, extraction_type: str, prompt_version: str | None = None
        ) -> object:
            # The worker calls extract() for extractable categories/subtypes.
            return AIExtractionResult(
                extraction_type=extraction_type,
                fields={},
                evidence={},
                confidence=0.9,
                schema_version="v1",
                tokens_input=80,
                tokens_output=40,
                latency_ms=150,
                cost_usd=0.0003,
                model="claude-haiku-4-5-20251001",
                prompt_version=f"{extraction_type}_v1",
            )

    return _CapturingEnricher()


@pytest.mark.integration
async def test_worker_passes_source_to_enricher_for_kap_notification(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Worker must pass notification.source to enricher.enrich() so source-aware
    prompt routing selects the correct prompt file.
    """
    # Arrange
    notification_id = next(row.id for row in seeded_notifications if row.kap_id == "KAP-002")
    session_factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    monkeypatch.setattr("app.workers.ai_worker.AsyncSessionFactory", session_factory)

    mock_enricher = _build_mock_enricher_for_source("kap")

    monkeypatch.setattr(
        "app.workers.ai_worker.build_enricher_from_settings",
        lambda: mock_enricher,
    )
    task = _FakeRetryTask(retries=0)

    # Act
    result = await _enrich_async(task, notification_id)

    # Assert
    assert result["status"] == "done"
    # The worker must have forwarded source="kap" (all seeded notifications default to "kap")
    assert mock_enricher.last_called_source == "kap"


@pytest.mark.integration
async def test_worker_persists_event_subtype_from_enrichment(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """event_subtype returned by the enricher must be written to kap_enrichments."""
    # Arrange
    notification_id = next(row.id for row in seeded_notifications if row.kap_id == "KAP-002")
    session_factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    monkeypatch.setattr("app.workers.ai_worker.AsyncSessionFactory", session_factory)

    mock_enricher = _build_mock_enricher_for_source("kap", event_subtype="share_buyback")
    monkeypatch.setattr(
        "app.workers.ai_worker.build_enricher_from_settings",
        lambda: mock_enricher,
    )
    task = _FakeRetryTask(retries=0)

    # Act
    result = await _enrich_async(task, notification_id)
    assert result["status"] == "done"

    # Assert -- query DB to verify event_subtype was persisted
    db_session.expire_all()
    enrichment_result = await db_session.execute(
        select(KapEnrichment).where(KapEnrichment.notification_id == notification_id)
    )
    enrichment = enrichment_result.scalar_one()
    assert enrichment.event_subtype == "share_buyback"

    # The extraction step runs after enrichment and gates on event_subtype.
    # "share_buyback" maps to extraction_type "buyback", so the worker must have
    # written a computed extraction row in the same run.
    extraction_result = await db_session.execute(
        select(FilingExtraction).where(FilingExtraction.notification_id == notification_id)
    )
    extraction = extraction_result.scalar_one()
    assert extraction.status == "computed"
    assert extraction.extraction_type == "buyback"
