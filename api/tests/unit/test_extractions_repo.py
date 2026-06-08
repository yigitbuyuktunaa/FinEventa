"""Unit/integration tests for FilingExtractionRepository.

These tests require a live test PostgreSQL database (TEST_DATABASE_URL env var).
They are marked @pytest.mark.integration and are skipped automatically when
the database is unreachable.

Each test receives a fresh schema via the db_session fixture (drop_all +
create_all before every test), so there is no inter-test state.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KapNotification
from app.db.repositories.extractions import FilingExtractionRepository
from app.db.repositories.kap import KapNotificationRepository

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _utc_now() -> datetime:
    return datetime.now(UTC)


async def _insert_notification(
    session: AsyncSession,
    external_id: str = "EXT001",
    source: str = "kap",
    enrichment_status: str = "done",
    published_at: datetime | None = None,
    ticker: str | None = "AKBNK",
) -> KapNotification:
    """Insert a notification, set enrichment_status, and commit."""
    ts = published_at if published_at is not None else _utc_now()
    repo = KapNotificationRepository(session)
    notif = await repo.upsert(
        source=source,
        external_id=external_id,
        ticker=ticker,
        subject="Test filing",
        content="Filing content",
        raw_html=None,
        pdf_urls=[],
        published_at=ts,
    )
    # Directly update enrichment_status because KapNotificationRepository.upsert
    # always sets it to "pending" on new rows.
    if enrichment_status != "pending":
        from sqlalchemy import update

        from app.db.models import KapNotification as KapNotif

        await session.execute(
            update(KapNotif)
            .where(KapNotif.id == notif.id)
            .values(enrichment_status=enrichment_status)
        )
        await session.commit()
        # Expire the cached instance so the refreshed status is visible.
        session.expunge(notif)
        from sqlalchemy import select

        result = await session.execute(select(KapNotif).where(KapNotif.id == notif.id))
        notif = result.scalar_one()
    else:
        await session.commit()
    return notif


# ---------------------------------------------------------------------------
# upsert
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_filing_extraction_repository_upsert_inserts_pending_row(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif = await _insert_notification(db_session)
    repo = FilingExtractionRepository(db_session)

    # Act
    extraction = await repo.upsert(
        notification_id=notif.id,
        status="pending",
    )
    await db_session.commit()

    # Assert
    assert extraction.notification_id == notif.id
    assert extraction.status == "pending"
    assert extraction.fields is None
    assert extraction.evidence is None
    assert extraction.computed_at is None
    assert extraction.extraction_type is None


@pytest.mark.integration
async def test_filing_extraction_repository_upsert_updates_to_computed_on_conflict(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif = await _insert_notification(db_session)
    repo = FilingExtractionRepository(db_session)

    await repo.upsert(notification_id=notif.id, status="pending")
    await db_session.commit()

    computed_ts = datetime.now(UTC)
    payload = {"amount_try": 1.5, "currency": "TRY"}
    ev = {"amount_try": "Hisse basina 1.5 TL temettue odenmesine karar verilmistir."}

    # Act -- upsert again with computed status and full payload
    updated = await repo.upsert(
        notification_id=notif.id,
        status="computed",
        extraction_type="dividend",
        fields=payload,
        evidence=ev,
        schema_version="v1",
        confidence_score=0.95,
        ai_model="claude-haiku-4-5",
        ai_cost_usd=0.0002,
        prompt_version="v1",
        input_tokens=500,
        output_tokens=120,
        latency_ms=840,
        computed_at=computed_ts,
    )
    await db_session.commit()

    # Assert -- on-conflict update must have replaced all fields
    assert updated.notification_id == notif.id
    assert updated.status == "computed"
    assert updated.extraction_type == "dividend"
    assert updated.fields is not None
    assert updated.fields["amount_try"] == 1.5
    assert updated.evidence is not None
    assert updated.schema_version == "v1"
    assert updated.confidence_score is not None
    assert abs(float(updated.confidence_score) - 0.95) < 1e-5
    assert updated.ai_model == "claude-haiku-4-5"
    assert updated.input_tokens == 500
    assert updated.output_tokens == 120
    assert updated.latency_ms == 840
    assert updated.computed_at is not None


@pytest.mark.integration
async def test_filing_extraction_repository_upsert_raises_for_invalid_status(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif = await _insert_notification(db_session)
    repo = FilingExtractionRepository(db_session)

    # Act / Assert
    with pytest.raises(ValueError, match="Invalid extraction status"):
        await repo.upsert(notification_id=notif.id, status="bogus")


@pytest.mark.integration
async def test_filing_extraction_repository_upsert_accepts_not_applicable_status(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif = await _insert_notification(db_session)
    repo = FilingExtractionRepository(db_session)

    # Act
    extraction = await repo.upsert(
        notification_id=notif.id,
        status="not_applicable",
        computed_at=datetime.now(UTC),
    )
    await db_session.commit()

    # Assert
    assert extraction.status == "not_applicable"
    assert extraction.extraction_type is None
    assert extraction.fields is None


# ---------------------------------------------------------------------------
# get_by_notification_id
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_filing_extraction_repository_get_by_notification_id_returns_none_when_absent(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = FilingExtractionRepository(db_session)

    # Act
    result = await repo.get_by_notification_id(999_999)

    # Assert
    assert result is None


@pytest.mark.integration
async def test_filing_extraction_repository_get_by_notification_id_returns_row_when_present(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif = await _insert_notification(db_session)
    repo = FilingExtractionRepository(db_session)
    await repo.upsert(notification_id=notif.id, status="pending")
    await db_session.commit()

    # Act
    result = await repo.get_by_notification_id(notif.id)

    # Assert
    assert result is not None
    assert result.notification_id == notif.id
    assert result.status == "pending"


# ---------------------------------------------------------------------------
# list_pending
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_filing_extraction_repository_list_pending_returns_done_enrichment_without_extraction(
    db_session: AsyncSession,
) -> None:
    # Arrange -- enrichment_status='done', no extraction row
    notif = await _insert_notification(db_session, external_id="EXT_DONE_1")
    repo = FilingExtractionRepository(db_session)

    # Act
    pending = await repo.list_pending(limit=10)

    # Assert
    assert len(pending) == 1
    assert pending[0].id == notif.id


@pytest.mark.integration
async def test_filing_extraction_repository_list_pending_excludes_notifications_with_extraction(
    db_session: AsyncSession,
) -> None:
    # Arrange -- two done notifications; one already has an extraction row
    notif_has = await _insert_notification(db_session, external_id="EXT_HAS")
    notif_none = await _insert_notification(db_session, external_id="EXT_NONE")
    repo = FilingExtractionRepository(db_session)
    await repo.upsert(notification_id=notif_has.id, status="computed")
    await db_session.commit()

    # Act
    pending = await repo.list_pending(limit=10)

    # Assert -- only the notification without an extraction row should appear
    ids = [n.id for n in pending]
    assert notif_none.id in ids
    assert notif_has.id not in ids


@pytest.mark.integration
async def test_filing_extraction_repository_list_pending_excludes_pending_enrichment(
    db_session: AsyncSession,
) -> None:
    # Arrange -- one notification with enrichment_status='pending' (not yet done)
    # and one with enrichment_status='done'
    await _insert_notification(
        db_session,
        external_id="EXT_ENRICH_PENDING",
        enrichment_status="pending",
    )
    notif_done = await _insert_notification(
        db_session,
        external_id="EXT_ENRICH_DONE",
        enrichment_status="done",
    )
    repo = FilingExtractionRepository(db_session)

    # Act
    pending = await repo.list_pending(limit=10)

    # Assert -- only the done-enrichment notification appears
    ids = [n.id for n in pending]
    assert notif_done.id in ids
    for n in pending:
        assert n.enrichment_status == "done"


@pytest.mark.integration
async def test_filing_extraction_repository_list_pending_respects_older_than(
    db_session: AsyncSession,
) -> None:
    # Arrange -- one recent notification (today), one 5 days old
    recent_ts = datetime.now(UTC)
    old_ts = datetime.now(UTC) - timedelta(days=5)
    await _insert_notification(db_session, external_id="EXT_RECENT", published_at=recent_ts)
    old_notif = await _insert_notification(db_session, external_id="EXT_OLD", published_at=old_ts)
    repo = FilingExtractionRepository(db_session)

    # Act -- older_than = yesterday, so only the 5-day-old notification qualifies
    yesterday = (datetime.now(UTC) - timedelta(days=1)).date()
    pending = await repo.list_pending(older_than=yesterday, limit=10)

    # Assert
    assert len(pending) == 1
    assert pending[0].id == old_notif.id


@pytest.mark.integration
async def test_filing_extraction_repository_list_pending_respects_limit(
    db_session: AsyncSession,
) -> None:
    # Arrange -- 3 done notifications, none with an extraction
    for i in range(3):
        await _insert_notification(db_session, external_id=f"EXT_LIMIT_{i}")
    repo = FilingExtractionRepository(db_session)

    # Act
    pending = await repo.list_pending(limit=2)

    # Assert
    assert len(pending) == 2


@pytest.mark.integration
async def test_filing_extraction_repository_list_pending_raises_for_non_positive_limit(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = FilingExtractionRepository(db_session)

    # Act / Assert
    with pytest.raises(ValueError, match="limit must be positive"):
        await repo.list_pending(limit=0)
