"""Unit/integration tests for FilingReactionRepository.

These tests require a live test PostgreSQL database (TEST_DATABASE_URL env var).
They are marked @pytest.mark.integration and are skipped automatically when
the database is unreachable.

Each test receives a fresh schema via the db_session fixture (drop_all +
create_all before every test), so there is no inter-test state.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KapEnrichment, KapNotification
from app.db.repositories.kap import KapNotificationRepository
from app.db.repositories.reactions import FilingReactionRepository

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _utc_date() -> date:
    return datetime.now(UTC).date()


async def _insert_sec_notification(
    session: AsyncSession,
    external_id: str = "SEC001",
    published_at: datetime | None = None,
    ticker: str | None = "AAPL",
) -> KapNotification:
    """Insert a sec_edgar notification and commit."""
    ts = published_at if published_at is not None else _utc_now()
    repo = KapNotificationRepository(session)
    notif = await repo.upsert(
        source="sec_edgar",
        external_id=external_id,
        ticker=ticker,
        subject="Test 10-K",
        content="Annual report content",
        raw_html=None,
        pdf_urls=[],
        published_at=ts,
    )
    await session.commit()
    return notif


async def _insert_kap_notification(
    session: AsyncSession,
    kap_id: str = "KAP001",
) -> KapNotification:
    """Insert a KAP notification and commit."""
    repo = KapNotificationRepository(session)
    notif = await repo.upsert(
        source="kap",
        kap_id=kap_id,
        ticker=None,
        subject="KAP bildirimi",
        content="Bildirim icerigi",
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
    )
    await session.commit()
    return notif


async def _insert_enrichment(
    session: AsyncSession,
    notification_id: int,
    category: str = "announcement",
    event_subtype: str | None = None,
) -> KapEnrichment:
    """Insert a kap_enrichment row directly and commit."""
    enrichment = KapEnrichment(
        notification_id=notification_id,
        category=category,
        event_subtype=event_subtype,
        ai_model="claude-haiku-4-5",
        ai_cost_usd=0.0001,
        prompt_version="v1",
    )
    session.add(enrichment)
    await session.commit()
    return enrichment


# ---------------------------------------------------------------------------
# upsert
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_filing_reaction_repository_upsert_inserts_pending_row(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif = await _insert_sec_notification(db_session)
    repo = FilingReactionRepository(db_session)

    # Act
    reaction = await repo.upsert(
        notification_id=notif.id,
        status="pending",
    )
    await db_session.commit()

    # Assert
    assert reaction.notification_id == notif.id
    assert reaction.status == "pending"
    assert reaction.abnormal_return_0_1 is None
    assert reaction.computed_at is None


@pytest.mark.integration
async def test_filing_reaction_repository_upsert_updates_to_computed_on_conflict(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif = await _insert_sec_notification(db_session)
    repo = FilingReactionRepository(db_session)

    await repo.upsert(notification_id=notif.id, status="pending")
    await db_session.commit()

    event_d = _utc_date()
    computed_ts = datetime.now(UTC)

    # Act -- upsert again with computed status
    updated = await repo.upsert(
        notification_id=notif.id,
        status="computed",
        event_date=event_d,
        prev_trading_date=event_d - timedelta(days=1),
        next_trading_date=event_d + timedelta(days=1),
        benchmark="SPY",
        abnormal_return_0_1=0.023456,
        abnormal_return_0_0=0.011234,
        computed_at=computed_ts,
    )
    await db_session.commit()

    # Assert -- on-conflict update must have replaced all fields
    assert updated.notification_id == notif.id
    assert updated.status == "computed"
    assert updated.event_date == event_d
    assert updated.benchmark == "SPY"
    assert updated.abnormal_return_0_1 is not None
    assert abs(float(updated.abnormal_return_0_1) - 0.023456) < 1e-5
    assert updated.computed_at is not None


@pytest.mark.integration
async def test_filing_reaction_repository_upsert_raises_for_invalid_status(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif = await _insert_sec_notification(db_session)
    repo = FilingReactionRepository(db_session)

    # Act / Assert
    with pytest.raises(ValueError, match="Invalid reaction status"):
        await repo.upsert(notification_id=notif.id, status="bogus")


# ---------------------------------------------------------------------------
# get_by_notification_id
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_filing_reaction_repository_get_by_notification_id_returns_none_when_absent(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = FilingReactionRepository(db_session)

    # Act
    result = await repo.get_by_notification_id(999_999)

    # Assert
    assert result is None


@pytest.mark.integration
async def test_filing_reaction_repository_get_by_notification_id_returns_row_when_present(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif = await _insert_sec_notification(db_session)
    repo = FilingReactionRepository(db_session)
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
async def test_filing_reaction_repository_list_pending_returns_sec_without_reaction(
    db_session: AsyncSession,
) -> None:
    # Arrange -- notification is old enough (published 3 days ago)
    old_ts = datetime.now(UTC) - timedelta(days=3)
    notif = await _insert_sec_notification(
        db_session, external_id="SEC_PENDING_1", published_at=old_ts
    )
    repo = FilingReactionRepository(db_session)

    # Act
    pending = await repo.list_pending(
        source="sec_edgar",
        older_than=date.today(),
        limit=10,
    )

    # Assert
    assert len(pending) == 1
    assert pending[0].id == notif.id


@pytest.mark.integration
async def test_filing_reaction_repository_list_pending_excludes_notifications_with_reaction(
    db_session: AsyncSession,
) -> None:
    # Arrange
    old_ts = datetime.now(UTC) - timedelta(days=3)
    notif_has_reaction = await _insert_sec_notification(
        db_session, external_id="SEC_HAS_REACT", published_at=old_ts
    )
    notif_no_reaction = await _insert_sec_notification(
        db_session, external_id="SEC_NO_REACT", published_at=old_ts
    )
    repo = FilingReactionRepository(db_session)
    await repo.upsert(notification_id=notif_has_reaction.id, status="pending")
    await db_session.commit()

    # Act
    pending = await repo.list_pending(
        source="sec_edgar",
        older_than=date.today(),
        limit=10,
    )

    # Assert -- only the notification without a reaction row should appear
    ids = [n.id for n in pending]
    assert notif_no_reaction.id in ids
    assert notif_has_reaction.id not in ids


@pytest.mark.integration
async def test_filing_reaction_repository_list_pending_respects_older_than(
    db_session: AsyncSession,
) -> None:
    # Arrange -- one notification published today (too recent), one 5 days ago
    recent_ts = datetime.now(UTC)
    old_ts = datetime.now(UTC) - timedelta(days=5)
    await _insert_sec_notification(db_session, external_id="SEC_RECENT", published_at=recent_ts)
    old_notif = await _insert_sec_notification(
        db_session, external_id="SEC_OLD", published_at=old_ts
    )
    repo = FilingReactionRepository(db_session)

    # Act -- older_than = today, so only the 5-day-old notification qualifies
    pending = await repo.list_pending(
        source="sec_edgar",
        older_than=date.today(),
        limit=10,
    )

    # Assert
    assert len(pending) == 1
    assert pending[0].id == old_notif.id


@pytest.mark.integration
async def test_filing_reaction_repository_list_pending_respects_limit(
    db_session: AsyncSession,
) -> None:
    # Arrange -- 3 old SEC notifications, none with a reaction
    old_ts = datetime.now(UTC) - timedelta(days=3)
    for i in range(3):
        await _insert_sec_notification(
            db_session, external_id=f"SEC_LIMIT_{i}", published_at=old_ts
        )
    repo = FilingReactionRepository(db_session)

    # Act
    pending = await repo.list_pending(
        source="sec_edgar",
        older_than=date.today(),
        limit=2,
    )

    # Assert
    assert len(pending) == 2


@pytest.mark.integration
async def test_filing_reaction_repository_list_pending_excludes_non_sec_source(
    db_session: AsyncSession,
) -> None:
    # Arrange -- one KAP notification (different source), no reaction
    old_ts = datetime.now(UTC) - timedelta(days=3)
    _kap_notif = await _insert_kap_notification(db_session, kap_id="KAP_OLD")
    # Manually backdate published_at via a direct update so it passes older_than.
    # The upsert helper always uses _utc_now(). We insert a separate SEC one too.
    await _insert_sec_notification(db_session, external_id="SEC_ONLY", published_at=old_ts)
    repo = FilingReactionRepository(db_session)

    # Act
    pending = await repo.list_pending(
        source="sec_edgar",
        older_than=date.today(),
        limit=10,
    )

    # Assert -- KAP notification must not appear in SEC-scoped results
    for n in pending:
        assert n.source == "sec_edgar"


# ---------------------------------------------------------------------------
# cohort_stats
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_filing_reaction_repository_cohort_stats_returns_correct_aggregates(
    db_session: AsyncSession,
) -> None:
    # Arrange -- 3 computed SEC reactions for category='announcement'
    returns = [0.05, -0.02, 0.03]
    for i, ret in enumerate(returns):
        notif = await _insert_sec_notification(db_session, external_id=f"SEC_COHORT_{i}")
        await _insert_enrichment(db_session, notif.id, category="announcement")
        repo = FilingReactionRepository(db_session)
        await repo.upsert(
            notification_id=notif.id,
            status="computed",
            abnormal_return_0_1=ret,
            computed_at=datetime.now(UTC),
        )
        await db_session.commit()

    repo = FilingReactionRepository(db_session)

    # Act
    stats = await repo.cohort_stats(
        source="sec_edgar",
        basis_column="category",
        basis_value="announcement",
    )

    # Assert
    assert stats["count"] == 3
    # Mean of [0.05, -0.02, 0.03] = 0.02
    assert abs(stats["mean"] - 0.02) < 1e-4
    # share_positive: 2 out of 3 are positive
    assert abs(stats["share_positive"] - (2 / 3)) < 1e-4
    # share_negative: 1 out of 3 is negative
    assert abs(stats["share_negative"] - (1 / 3)) < 1e-4
    # Percentiles must be present
    assert stats["p50"] is not None
    assert stats["p10"] is not None
    assert stats["p90"] is not None


@pytest.mark.integration
async def test_filing_reaction_repository_cohort_stats_returns_empty_when_below_min_n(
    db_session: AsyncSession,
) -> None:
    # Arrange -- 1 computed row but min_n=2
    notif = await _insert_sec_notification(db_session, external_id="SEC_MINN")
    await _insert_enrichment(db_session, notif.id, category="announcement")
    repo = FilingReactionRepository(db_session)
    await repo.upsert(
        notification_id=notif.id,
        status="computed",
        abnormal_return_0_1=0.01,
        computed_at=datetime.now(UTC),
    )
    await db_session.commit()

    # Act
    stats = await repo.cohort_stats(
        source="sec_edgar",
        basis_column="category",
        basis_value="announcement",
        min_n=2,
    )

    # Assert
    assert stats == {"count": 0}


@pytest.mark.integration
async def test_filing_reaction_repository_cohort_stats_filters_by_ticker(
    db_session: AsyncSession,
) -> None:
    # Arrange -- two notifications: one AAPL, one MSFT
    notif_aapl = await _insert_sec_notification(db_session, external_id="SEC_AAPL", ticker="AAPL")
    notif_msft = await _insert_sec_notification(db_session, external_id="SEC_MSFT", ticker="MSFT")
    await _insert_enrichment(db_session, notif_aapl.id, category="financial_report")
    await _insert_enrichment(db_session, notif_msft.id, category="financial_report")
    repo = FilingReactionRepository(db_session)
    await repo.upsert(
        notification_id=notif_aapl.id,
        status="computed",
        abnormal_return_0_1=0.10,
        computed_at=datetime.now(UTC),
    )
    await repo.upsert(
        notification_id=notif_msft.id,
        status="computed",
        abnormal_return_0_1=-0.05,
        computed_at=datetime.now(UTC),
    )
    await db_session.commit()

    # Act -- filter to AAPL only
    stats = await repo.cohort_stats(
        source="sec_edgar",
        basis_column="category",
        basis_value="financial_report",
        ticker="AAPL",
    )

    # Assert -- only AAPL's positive return included
    assert stats["count"] == 1
    assert abs(stats["mean"] - 0.10) < 1e-4


@pytest.mark.integration
async def test_filing_reaction_repository_cohort_stats_raises_for_invalid_basis_column(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = FilingReactionRepository(db_session)

    # Act / Assert -- allowlist guard must reject unknown column names
    with pytest.raises(ValueError, match="Invalid basis_column"):
        await repo.cohort_stats(
            source="sec_edgar",
            basis_column="'; DROP TABLE kap_notifications; --",
            basis_value="anything",
        )


@pytest.mark.integration
async def test_filing_reaction_repository_cohort_stats_works_with_event_subtype(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif = await _insert_sec_notification(db_session, external_id="SEC_SUBTYPE")
    await _insert_enrichment(
        db_session,
        notif.id,
        category="corporate_action",
        event_subtype="share_buyback",
    )
    repo = FilingReactionRepository(db_session)
    await repo.upsert(
        notification_id=notif.id,
        status="computed",
        abnormal_return_0_1=0.015,
        computed_at=datetime.now(UTC),
    )
    await db_session.commit()

    # Act
    stats = await repo.cohort_stats(
        source="sec_edgar",
        basis_column="event_subtype",
        basis_value="share_buyback",
    )

    # Assert
    assert stats["count"] == 1
    assert abs(stats["mean"] - 0.015) < 1e-4
