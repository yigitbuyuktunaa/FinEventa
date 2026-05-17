"""Integration tests for the AI enrichment enqueue pipeline.

The scheduler task claims pending/failed notifications, marks them processing,
and dispatches one Celery task per notification.  These tests exercise the
claim/enqueue logic directly with the test DB session and a fake enqueue
function, so no Redis broker or real AI provider is used.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KapNotification
from app.workers.ai_worker import _enqueue_pending_enrichments_for_session


async def _statuses_by_kap_id(
    session: AsyncSession,
) -> dict[str, str]:
    result = await session.execute(
        select(KapNotification.kap_id, KapNotification.enrichment_status)
    )
    return dict(result.all())


@pytest.mark.integration
async def test_enqueue_pending_enrichments_enqueues_pending_and_failed_notifications(
    db_session: AsyncSession,
    seeded_notifications: list[KapNotification],
) -> None:
    # Arrange
    enqueued_ids: list[int] = []
    expected_kap_ids = {"KAP-002", "KAP-003", "KAP-004", "KAP-007"}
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
