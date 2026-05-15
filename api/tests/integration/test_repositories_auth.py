"""Unit/integration tests for Sprint 1 auth repositories.

Covers: UserRepository, ApiKeyRepository, SubscriptionRepository, ApiUsageRepository.

These tests require a live test PostgreSQL database (TEST_DATABASE_URL env var).
They are marked @pytest.mark.integration and are skipped automatically when
the database is unreachable.

Each test receives a fresh schema via the db_session fixture (drop_all +
create_all before every test), so there is no inter-test state.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.db.repositories.api_keys import ApiKeyRepository
from app.db.repositories.api_usage import ApiUsageRepository
from app.db.repositories.subscriptions import SubscriptionRepository
from app.db.repositories.users import UserRepository
from app.exceptions import NotFoundError

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _utc_now() -> datetime:
    return datetime.now(UTC)


# A syntactically valid bcrypt hash (cost 4, 60 chars) used across all tests.
# Never used to actually verify a password -- just to satisfy the NOT NULL + length constraint.
_FAKE_HASH = "$2b$04$TOdKFViOlOlADUBv.itYb.F5uaVnnj4vwUPxrqNBo//yebvzFHosi"


async def _insert_user(
    session: AsyncSession,
    email: str = "test@example.com",
    hashed_password: str = _FAKE_HASH,
) -> User:
    """Insert a user row, flush, and return the ORM object."""
    repo = UserRepository(session)
    user = await repo.create(email=email, hashed_password=hashed_password)
    await session.commit()
    return user


# ---------------------------------------------------------------------------
# UserRepository
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_create_user_returns_user_with_assigned_id(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = UserRepository(db_session)
    email = "alice@example.com"
    hashed_pw = _FAKE_HASH

    # Act
    user = await repo.create(email=email, hashed_password=hashed_pw)
    await db_session.commit()

    # Assert
    assert user.id is not None
    assert user.id > 0
    assert user.email == email
    assert user.hashed_password == hashed_pw


@pytest.mark.integration
async def test_get_by_id_returns_user_when_id_exists(
    db_session: AsyncSession,
) -> None:
    # Arrange
    created = await _insert_user(db_session, email="bob@example.com")
    repo = UserRepository(db_session)

    # Act
    result = await repo.get_by_id(created.id)

    # Assert
    assert result is not None
    assert result.id == created.id
    assert result.email == "bob@example.com"


@pytest.mark.integration
async def test_get_by_id_returns_none_when_id_does_not_exist(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = UserRepository(db_session)

    # Act
    result = await repo.get_by_id(999_999_999)

    # Assert
    assert result is None


@pytest.mark.integration
async def test_get_by_email_returns_user_when_email_exists(
    db_session: AsyncSession,
) -> None:
    # Arrange
    await _insert_user(db_session, email="carol@example.com")
    repo = UserRepository(db_session)

    # Act
    result = await repo.get_by_email("carol@example.com")

    # Assert
    assert result is not None
    assert result.email == "carol@example.com"


@pytest.mark.integration
async def test_get_by_email_returns_none_when_email_does_not_exist(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = UserRepository(db_session)

    # Act
    result = await repo.get_by_email("ghost@nowhere.com")

    # Assert
    assert result is None


@pytest.mark.integration
async def test_create_user_raises_integrity_error_when_email_already_exists(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = UserRepository(db_session)
    await repo.create(
        email="duplicate@example.com",
        hashed_password=_FAKE_HASH,
    )
    await db_session.commit()

    # Act / Assert -- second insert with the same email must violate the unique constraint.
    # repo.create() flushes internally; the outer flush is dead code and removed.
    with pytest.raises(IntegrityError):
        await repo.create(
            email="duplicate@example.com",
            hashed_password=_FAKE_HASH,
        )


@pytest.mark.integration
async def test_update_last_login_sets_last_login_at_to_current_time(
    db_session: AsyncSession,
) -> None:
    # Arrange
    user = await _insert_user(db_session, email="dave@example.com")
    repo = UserRepository(db_session)
    before = _utc_now()

    # Act
    await repo.update_last_login(user.id)
    await db_session.commit()

    # Assert
    refreshed = await repo.get_by_id(user.id)
    assert refreshed is not None
    assert refreshed.last_login_at is not None
    # last_login_at is stored TZ-naive; compare as naive
    after = _utc_now().replace(tzinfo=None)
    naive_before = before.replace(tzinfo=None)
    assert naive_before <= refreshed.last_login_at <= after


# ---------------------------------------------------------------------------
# ApiKeyRepository
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_create_api_key_returns_key_with_assigned_id(
    db_session: AsyncSession,
) -> None:
    # Arrange
    user = await _insert_user(db_session)
    repo = ApiKeyRepository(db_session)

    # Act
    api_key = await repo.create(
        user_id=user.id,
        key_prefix="bdt_abc12345000",
        key_hash=_FAKE_HASH,
        name="Test Key",
        tier="free",
    )
    await db_session.commit()

    # Assert
    assert api_key.id is not None
    assert api_key.id > 0
    assert api_key.user_id == user.id
    assert api_key.key_prefix == "bdt_abc12345000"
    assert api_key.status == "active"


@pytest.mark.integration
async def test_get_by_id_returns_api_key_when_id_exists(
    db_session: AsyncSession,
) -> None:
    # Arrange
    user = await _insert_user(db_session)
    key_repo = ApiKeyRepository(db_session)
    created = await key_repo.create(
        user_id=user.id,
        key_prefix="bdt_xxx00000000",
        key_hash=_FAKE_HASH,
        name="My Key",
        tier="hobby",
    )
    await db_session.commit()

    # Act
    result = await key_repo.get_by_id(created.id)

    # Assert
    assert result is not None
    assert result.id == created.id
    assert result.name == "My Key"


@pytest.mark.integration
async def test_get_by_prefix_returns_active_key_when_prefix_matches(
    db_session: AsyncSession,
) -> None:
    # Arrange
    user = await _insert_user(db_session)
    repo = ApiKeyRepository(db_session)
    await repo.create(
        user_id=user.id,
        key_prefix="bdt_prefix000OK",
        key_hash=_FAKE_HASH,
        name="Active Key",
        tier="startup",
    )
    await db_session.commit()

    # Act
    result = await repo.get_by_prefix("bdt_prefix000OK")

    # Assert
    assert result is not None
    assert result.key_prefix == "bdt_prefix000OK"
    assert result.status == "active"


@pytest.mark.integration
async def test_get_by_prefix_returns_none_when_key_is_revoked(
    db_session: AsyncSession,
) -> None:
    # Arrange -- create key then revoke it
    user = await _insert_user(db_session)
    repo = ApiKeyRepository(db_session)
    created = await repo.create(
        user_id=user.id,
        key_prefix="bdt_revoked0000",
        key_hash=_FAKE_HASH,
        name="Revoked Key",
        tier="free",
    )
    await db_session.commit()
    await repo.revoke(created.id)
    await db_session.commit()

    # Act -- auth middleware path: prefix lookup after revocation
    result = await repo.get_by_prefix("bdt_revoked0000")

    # Assert -- revoked key must be invisible; same result as unknown prefix
    assert result is None


@pytest.mark.integration
async def test_get_by_prefix_returns_none_when_prefix_does_not_exist(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = ApiKeyRepository(db_session)

    # Act
    result = await repo.get_by_prefix("nonexistentprefix")

    # Assert
    assert result is None


@pytest.mark.integration
async def test_create_api_key_raises_integrity_error_when_prefix_already_exists(
    db_session: AsyncSession,
) -> None:
    # Arrange -- insert a key with a known prefix
    user = await _insert_user(db_session)
    repo = ApiKeyRepository(db_session)
    await repo.create(
        user_id=user.id,
        key_prefix="bdt_duprefix000",
        key_hash=_FAKE_HASH,
        name="First Key",
        tier="free",
    )
    await db_session.commit()

    # Act / Assert -- second key with identical prefix must fail on the unique constraint.
    # repo.create() flushes internally; the outer flush is dead code and removed.
    with pytest.raises(IntegrityError):
        await repo.create(
            user_id=user.id,
            key_prefix="bdt_duprefix000",
            key_hash=_FAKE_HASH,
            name="Duplicate Prefix Key",
            tier="free",
        )


@pytest.mark.integration
async def test_list_by_user_returns_all_keys_including_revoked(
    db_session: AsyncSession,
) -> None:
    # Arrange -- create one active and one revoked key for the same user
    user = await _insert_user(db_session)
    repo = ApiKeyRepository(db_session)
    active_key = await repo.create(
        user_id=user.id,
        key_prefix="bdt_active00000",
        key_hash=_FAKE_HASH,
        name="Active Key",
        tier="free",
    )
    revoked_key = await repo.create(
        user_id=user.id,
        key_prefix="bdt_oldrevoked0",
        key_hash=_FAKE_HASH,
        name="Old Key",
        tier="free",
    )
    await db_session.commit()
    await repo.revoke(revoked_key.id)
    await db_session.commit()

    # Act
    all_keys = await repo.list_by_user(user.id)

    # Assert -- user UI must show all keys including revoked history
    returned_ids = {k.id for k in all_keys}
    assert active_key.id in returned_ids
    assert revoked_key.id in returned_ids
    assert len(all_keys) == 2


@pytest.mark.integration
async def test_list_by_user_returns_empty_list_when_user_has_no_keys(
    db_session: AsyncSession,
) -> None:
    # Arrange
    user = await _insert_user(db_session)
    repo = ApiKeyRepository(db_session)

    # Act
    result = await repo.list_by_user(user.id)

    # Assert
    assert result == []


@pytest.mark.integration
async def test_revoke_changes_status_from_active_to_revoked(
    db_session: AsyncSession,
) -> None:
    # Arrange
    user = await _insert_user(db_session)
    repo = ApiKeyRepository(db_session)
    created = await repo.create(
        user_id=user.id,
        key_prefix="bdt_torevoke000",
        key_hash=_FAKE_HASH,
        name="To Revoke",
        tier="free",
    )
    await db_session.commit()
    assert created.status == "active"

    # Act
    await repo.revoke(created.id)
    await db_session.commit()

    # Assert
    refreshed = await repo.get_by_id(created.id)
    assert refreshed is not None
    assert refreshed.status == "revoked"


@pytest.mark.integration
async def test_update_last_used_sets_timestamp_to_current_time(
    db_session: AsyncSession,
) -> None:
    # Arrange
    user = await _insert_user(db_session)
    repo = ApiKeyRepository(db_session)
    created = await repo.create(
        user_id=user.id,
        key_prefix="bdt_lastused000",
        key_hash=_FAKE_HASH,
        name="Usage Key",
        tier="free",
    )
    await db_session.commit()
    api_key_id = created.id
    before = _utc_now()

    # Act
    await repo.update_last_used(api_key_id)
    await db_session.commit()

    # Assert -- expire identity map so the read hits the DB, not the cache.
    db_session.expire_all()
    refreshed = await repo.get_by_id(api_key_id)
    assert refreshed is not None
    assert refreshed.last_used_at is not None
    # last_used_at is stored TZ-aware (TIMESTAMPTZ); compare against an aware window.
    assert refreshed.last_used_at.tzinfo is not None
    after = _utc_now()
    assert before <= refreshed.last_used_at <= after


# ---------------------------------------------------------------------------
# SubscriptionRepository
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_create_subscription_returns_subscription_with_assigned_id(
    db_session: AsyncSession,
) -> None:
    # Arrange
    user = await _insert_user(db_session)
    repo = SubscriptionRepository(db_session)

    # Act
    sub = await repo.create(user_id=user.id, tier="free", status="trialing")
    await db_session.commit()

    # Assert
    assert sub.id is not None
    assert sub.id > 0
    assert sub.user_id == user.id
    assert sub.tier == "free"
    assert sub.status == "trialing"


@pytest.mark.integration
async def test_get_by_id_returns_subscription_when_id_exists(
    db_session: AsyncSession,
) -> None:
    # Arrange
    user = await _insert_user(db_session)
    repo = SubscriptionRepository(db_session)
    created = await repo.create(user_id=user.id, tier="hobby", status="active")
    await db_session.commit()

    # Act
    result = await repo.get_by_id(created.id)

    # Assert
    assert result is not None
    assert result.id == created.id
    assert result.tier == "hobby"


@pytest.mark.integration
async def test_get_active_by_user_returns_active_subscription(
    db_session: AsyncSession,
) -> None:
    # Arrange
    user = await _insert_user(db_session)
    repo = SubscriptionRepository(db_session)
    created = await repo.create(user_id=user.id, tier="startup", status="active")
    await db_session.commit()

    # Act
    result = await repo.get_active_by_user(user.id)

    # Assert
    assert result is not None
    assert result.id == created.id
    assert result.status == "active"


@pytest.mark.integration
async def test_get_active_by_user_returns_trialing_subscription(
    db_session: AsyncSession,
) -> None:
    # Arrange -- trialing counts as active for access purposes
    user = await _insert_user(db_session)
    repo = SubscriptionRepository(db_session)
    created = await repo.create(user_id=user.id, tier="pro", status="trialing")
    await db_session.commit()

    # Act
    result = await repo.get_active_by_user(user.id)

    # Assert
    assert result is not None
    assert result.id == created.id
    assert result.status == "trialing"


@pytest.mark.integration
async def test_get_active_by_user_returns_none_when_only_canceled_exists(
    db_session: AsyncSession,
) -> None:
    # Arrange -- a canceled subscription must not grant access
    user = await _insert_user(db_session)
    repo = SubscriptionRepository(db_session)
    await repo.create(user_id=user.id, tier="hobby", status="canceled")
    await db_session.commit()

    # Act
    result = await repo.get_active_by_user(user.id)

    # Assert
    assert result is None


@pytest.mark.integration
async def test_get_by_stripe_subscription_id_returns_subscription_when_id_matches(
    db_session: AsyncSession,
) -> None:
    # Arrange -- simulate a Stripe webhook backfilling the stripe_subscription_id
    user = await _insert_user(db_session)
    sub_repo = SubscriptionRepository(db_session)
    sub = await sub_repo.create(user_id=user.id, tier="startup", status="active")
    await db_session.commit()

    # Backfill stripe_subscription_id directly on the ORM object
    sub.stripe_subscription_id = "sub_stripe_abc123"
    await db_session.flush()
    await db_session.commit()

    # Act
    result = await sub_repo.get_by_stripe_subscription_id("sub_stripe_abc123")

    # Assert -- webhook idempotency depends on this lookup returning the correct row
    assert result is not None
    assert result.id == sub.id
    assert result.stripe_subscription_id == "sub_stripe_abc123"


@pytest.mark.integration
async def test_get_by_stripe_subscription_id_returns_none_when_stripe_id_unknown(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = SubscriptionRepository(db_session)

    # Act
    result = await repo.get_by_stripe_subscription_id("sub_doesnotexist")

    # Assert
    assert result is None


@pytest.mark.integration
async def test_update_from_stripe_updates_status_and_period_end(
    db_session: AsyncSession,
) -> None:
    # Arrange
    user = await _insert_user(db_session)
    repo = SubscriptionRepository(db_session)
    sub = await repo.create(user_id=user.id, tier="free", status="trialing")
    sub.stripe_subscription_id = "sub_update_test_1"
    await db_session.flush()
    await db_session.commit()

    new_period_end = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)

    # Act
    await repo.update_from_stripe(
        stripe_id="sub_update_test_1",
        status="active",
        current_period_end=new_period_end,
    )
    await db_session.commit()

    # Assert
    refreshed = await repo.get_by_id(sub.id)
    assert refreshed is not None
    assert refreshed.status == "active"
    assert refreshed.current_period_end is not None


@pytest.mark.integration
async def test_update_from_stripe_updates_tier_when_provided(
    db_session: AsyncSession,
) -> None:
    # Arrange -- tier upgrade via a plan-change webhook event
    user = await _insert_user(db_session)
    repo = SubscriptionRepository(db_session)
    sub = await repo.create(user_id=user.id, tier="hobby", status="active")
    sub.stripe_subscription_id = "sub_tier_upgrade_1"
    await db_session.flush()
    await db_session.commit()

    # Act
    await repo.update_from_stripe(
        stripe_id="sub_tier_upgrade_1",
        status="active",
        current_period_end=None,
        tier="startup",
    )
    await db_session.commit()

    # Assert -- tier must have changed; status must remain active
    refreshed = await repo.get_by_id(sub.id)
    assert refreshed is not None
    assert refreshed.tier == "startup"
    assert refreshed.status == "active"


@pytest.mark.integration
async def test_update_from_stripe_raises_not_found_when_stripe_id_unknown(
    db_session: AsyncSession,
) -> None:
    # Arrange
    repo = SubscriptionRepository(db_session)

    # Act / Assert
    with pytest.raises(NotFoundError, match="stripe_subscription_id=sub_nonexistent"):
        await repo.update_from_stripe(
            stripe_id="sub_nonexistent",
            status="canceled",
            current_period_end=None,
        )


# ---------------------------------------------------------------------------
# ApiUsageRepository
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_record_inserts_usage_row(
    db_session: AsyncSession,
) -> None:
    # Arrange
    user = await _insert_user(db_session)
    key_repo = ApiKeyRepository(db_session)
    key = await key_repo.create(
        user_id=user.id,
        key_prefix="bdt_rectest0000",
        key_hash=_FAKE_HASH,
        name="Record Test Key",
        tier="free",
    )
    await db_session.commit()
    usage_repo = ApiUsageRepository(db_session)

    count_before = await usage_repo.count_by_key_in_window(key.id, window_seconds=60)

    # Act
    await usage_repo.record(
        api_key_id=key.id,
        endpoint="/v1/kap/notifications",
        status_code=200,
        latency_ms=45,
    )
    await db_session.commit()

    # Assert -- exactly one new row inserted
    count_after = await usage_repo.count_by_key_in_window(key.id, window_seconds=60)
    assert count_after == count_before + 1


@pytest.mark.integration
async def test_count_by_key_in_window_returns_count_within_window(
    db_session: AsyncSession,
) -> None:
    # Arrange
    user = await _insert_user(db_session)
    key_repo = ApiKeyRepository(db_session)
    key = await key_repo.create(
        user_id=user.id,
        key_prefix="bdt_wintest0000",
        key_hash=_FAKE_HASH,
        name="Window Test Key",
        tier="free",
    )
    await db_session.commit()
    usage_repo = ApiUsageRepository(db_session)

    # Insert 3 records within the window
    for _ in range(3):
        await usage_repo.record(
            api_key_id=key.id,
            endpoint="/v1/kap/notifications",
            status_code=200,
            latency_ms=20,
        )
    await db_session.commit()

    # Act
    count = await usage_repo.count_by_key_in_window(key.id, window_seconds=60)

    # Assert
    assert count == 3


@pytest.mark.integration
async def test_count_by_key_in_window_excludes_records_outside_window(
    db_session: AsyncSession,
) -> None:
    # Arrange -- insert a row with called_at in the past (beyond window)
    from sqlalchemy import update

    from app.db.models import ApiUsage

    user = await _insert_user(db_session)
    key_repo = ApiKeyRepository(db_session)
    key = await key_repo.create(
        user_id=user.id,
        key_prefix="bdt_oldtest0000",
        key_hash=_FAKE_HASH,
        name="Old Record Key",
        tier="free",
    )
    await db_session.commit()
    usage_repo = ApiUsageRepository(db_session)

    # Insert one record and then backdate it to 2 minutes ago (> 60s window)
    await usage_repo.record(
        api_key_id=key.id,
        endpoint="/v1/kap/notifications",
        status_code=200,
        latency_ms=10,
    )
    await db_session.flush()
    two_minutes_ago = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=120)
    await db_session.execute(
        update(ApiUsage).where(ApiUsage.api_key_id == key.id).values(called_at=two_minutes_ago)
    )
    await db_session.commit()

    # Act -- 60-second window should not include the 2-minute-old row
    count = await usage_repo.count_by_key_in_window(key.id, window_seconds=60)

    # Assert
    assert count == 0


@pytest.mark.integration
async def test_count_by_key_in_window_returns_zero_when_no_calls_in_window(
    db_session: AsyncSession,
) -> None:
    # Arrange -- a key that has never been used
    user = await _insert_user(db_session)
    key_repo = ApiKeyRepository(db_session)
    key = await key_repo.create(
        user_id=user.id,
        key_prefix="bdt_unused00000",
        key_hash=_FAKE_HASH,
        name="Unused Key",
        tier="free",
    )
    await db_session.commit()
    usage_repo = ApiUsageRepository(db_session)

    # Act
    count = await usage_repo.count_by_key_in_window(key.id, window_seconds=60)

    # Assert
    assert count == 0


@pytest.mark.integration
async def test_aggregate_cost_by_user_today_returns_request_and_token_totals(
    db_session: AsyncSession,
) -> None:
    # Arrange -- one user with two separate API keys, usage under each
    user = await _insert_user(db_session)
    key_repo = ApiKeyRepository(db_session)
    usage_repo = ApiUsageRepository(db_session)

    key_a = await key_repo.create(
        user_id=user.id,
        key_prefix="bdt_keya0000000",
        key_hash=_FAKE_HASH,
        name="Key A",
        tier="startup",
    )
    key_b = await key_repo.create(
        user_id=user.id,
        key_prefix="bdt_keyb0000000",
        key_hash=_FAKE_HASH,
        name="Key B",
        tier="startup",
    )
    await db_session.commit()

    # Key A: 2 requests, 100 tokens each
    await usage_repo.record(
        api_key_id=key_a.id,
        endpoint="/v1/kap/notifications",
        status_code=200,
        latency_ms=30,
        tokens_consumed=100,
    )
    await usage_repo.record(
        api_key_id=key_a.id,
        endpoint="/v1/kap/notifications",
        status_code=200,
        latency_ms=30,
        tokens_consumed=100,
    )
    # Key B: 1 request, 50 tokens
    await usage_repo.record(
        api_key_id=key_b.id,
        endpoint="/v1/kap/enrich",
        status_code=200,
        latency_ms=200,
        tokens_consumed=50,
    )
    await db_session.commit()

    # Act
    result = await usage_repo.aggregate_cost_by_user_today(user.id)

    # Assert -- 3 requests total, 250 tokens total
    assert result["requests"] == 3
    assert result["tokens"] == 250


@pytest.mark.integration
async def test_aggregate_cost_by_user_today_returns_zero_when_user_has_no_calls(
    db_session: AsyncSession,
) -> None:
    # Arrange -- user with no usage records
    user = await _insert_user(db_session)
    usage_repo = ApiUsageRepository(db_session)

    # Act
    result = await usage_repo.aggregate_cost_by_user_today(user.id)

    # Assert
    assert result["requests"] == 0
    assert result["tokens"] == 0
