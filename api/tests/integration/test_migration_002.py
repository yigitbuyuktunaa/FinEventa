"""Integration tests for migration 002: Auth foundation.

Verifies that the migration creates all expected tables, constraints, and
indexes in the live test database.  Uses the db_session fixture (drop_all +
create_all from SQLAlchemy models) so the schema is always fresh.

Covered scenarios:
  1. All four auth tables are present.
  2. Unique constraints on email, key_prefix, stripe IDs.
  3. Check constraints on status and tier columns.
  4. Composite indexes on api_usage are present.
  5. ON DELETE CASCADE foreign keys work end-to-end.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey, User
from app.db.repositories.api_keys import ApiKeyRepository
from app.db.repositories.api_usage import ApiUsageRepository
from app.db.repositories.subscriptions import SubscriptionRepository
from app.db.repositories.users import UserRepository

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_FAKE_HASH = "$2b$04$TOdKFViOlOlADUBv.itYb.F5uaVnnj4vwUPxrqNBo//yebvzFHosi"


async def _make_user(session: AsyncSession, email: str = "seed@example.com") -> User:
    repo = UserRepository(session)
    user = await repo.create(email=email, hashed_password=_FAKE_HASH)
    await session.commit()
    return user


async def _make_key(session: AsyncSession, user_id: int, prefix: str = "bdt_seed0000000") -> ApiKey:
    repo = ApiKeyRepository(session)
    key = await repo.create(
        user_id=user_id,
        key_prefix=prefix,
        key_hash=_FAKE_HASH,
        name="Seed Key",
        tier="free",
    )
    await session.commit()
    return key


# ---------------------------------------------------------------------------
# Table existence
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_002_creates_all_four_tables(
    db_session: AsyncSession,
) -> None:
    # Arrange
    expected_tables = {"users", "api_keys", "subscriptions", "api_usage"}

    # Act -- query information_schema for tables visible to the current user
    result = await db_session.execute(
        text(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
        )
    )
    present_tables = {row[0] for row in result.fetchall()}

    # Assert
    missing = expected_tables - present_tables
    assert not missing, f"Tables missing after schema creation: {missing}"


# ---------------------------------------------------------------------------
# Unique constraints
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_002_creates_unique_constraints(
    db_session: AsyncSession,
) -> None:
    # Arrange -- collect all UNIQUE indexes from pg_indexes.
    # SQLAlchemy emits unique=True columns as unique indexes (ix_<table>_<col>)
    # rather than named UNIQUE constraints, so we query pg_indexes which covers
    # both implementation styles.
    result = await db_session.execute(
        text(
            """
            SELECT tablename, indexname
            FROM pg_indexes
            WHERE schemaname = 'public'
              AND tablename IN ('users', 'api_keys', 'subscriptions')
              AND indexdef ILIKE '%CREATE UNIQUE INDEX%'
            """
        )
    )
    unique_index_names: set[str] = {row[1] for row in result.fetchall()}

    # Act / Assert -- each column must have a unique index (naming may vary by style)
    assert any("email" in name for name in unique_index_names), (
        f"users.email unique index missing; found: {unique_index_names}"
    )
    assert any("key_prefix" in name for name in unique_index_names), (
        f"api_keys.key_prefix unique index missing; found: {unique_index_names}"
    )
    assert any("stripe_customer_id" in name for name in unique_index_names), (
        f"subscriptions.stripe_customer_id unique index missing; found: {unique_index_names}"
    )
    assert any("stripe_subscription_id" in name for name in unique_index_names), (
        f"subscriptions.stripe_subscription_id unique index missing; found: {unique_index_names}"
    )


# ---------------------------------------------------------------------------
# Check constraints
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_002_creates_check_constraints(
    db_session: AsyncSession,
) -> None:
    # Arrange -- collect check constraint names from information_schema
    result = await db_session.execute(
        text(
            """
            SELECT cc.constraint_name
            FROM information_schema.check_constraints cc
            JOIN information_schema.table_constraints tc
              ON cc.constraint_name = tc.constraint_name
              AND cc.constraint_schema = tc.table_schema
            WHERE tc.table_schema = 'public'
              AND tc.table_name IN ('users', 'api_keys', 'subscriptions')
            """
        )
    )
    constraint_names = {row[0] for row in result.fetchall()}

    # Act / Assert -- all five named check constraints must exist
    expected_constraints = {
        "ck_users_status",
        "ck_api_keys_tier",
        "ck_api_keys_status",
        "ck_subscriptions_tier",
        "ck_subscriptions_status",
    }
    missing = expected_constraints - constraint_names
    assert not missing, f"Check constraints missing: {missing}"


# ---------------------------------------------------------------------------
# Indexes
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_002_creates_api_usage_indexes(
    db_session: AsyncSession,
) -> None:
    # Arrange -- query pg_indexes for indexes on the api_usage table
    result = await db_session.execute(
        text(
            "SELECT indexname FROM pg_indexes "
            "WHERE schemaname = 'public' AND tablename = 'api_usage'"
        )
    )
    index_names = {row[0] for row in result.fetchall()}

    # Act / Assert -- the three composite indexes defined in the migration must exist
    expected_indexes = {
        "idx_api_usage_key_called",
        "idx_api_usage_called",
        "idx_api_usage_key_status",
    }
    missing = expected_indexes - index_names
    assert not missing, f"api_usage indexes missing: {missing}"


# ---------------------------------------------------------------------------
# ON DELETE CASCADE foreign keys
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_002_foreign_keys_cascade_on_delete_user_removes_keys_and_subscriptions(
    db_session: AsyncSession,
) -> None:
    # Arrange -- create user with one api_key and one subscription
    user = await _make_user(db_session, email="cascade_user@example.com")
    key = await _make_key(db_session, user_id=user.id, prefix="bdt_csctest0000")
    sub_repo = SubscriptionRepository(db_session)
    sub = await sub_repo.create(user_id=user.id, tier="free", status="active")
    await db_session.commit()

    key_id = key.id
    sub_id = sub.id

    # Act -- delete the parent user; CASCADE should remove api_key and subscription
    await db_session.delete(user)
    await db_session.commit()

    # Assert -- api_key gone
    result_key = await db_session.execute(
        text("SELECT id FROM api_keys WHERE id = :id").bindparams(id=key_id)
    )
    assert result_key.fetchone() is None, "ApiKey was not cascaded on user delete"

    # Assert -- subscription gone
    result_sub = await db_session.execute(
        text("SELECT id FROM subscriptions WHERE id = :id").bindparams(id=sub_id)
    )
    assert result_sub.fetchone() is None, "Subscription was not cascaded on user delete"


@pytest.mark.integration
async def test_migration_002_foreign_keys_cascade_on_delete_key_removes_usage(
    db_session: AsyncSession,
) -> None:
    # Arrange -- create user -> api_key -> usage record
    user = await _make_user(db_session, email="cascade_key@example.com")
    key = await _make_key(db_session, user_id=user.id, prefix="bdt_keycscd0000")
    usage_repo = ApiUsageRepository(db_session)
    await usage_repo.record(
        api_key_id=key.id,
        endpoint="/v1/kap/notifications",
        status_code=200,
        latency_ms=10,
    )
    await db_session.commit()

    key_id = key.id

    # Act -- delete the api_key; CASCADE should remove the usage record
    await db_session.execute(text("DELETE FROM api_keys WHERE id = :id").bindparams(id=key_id))
    await db_session.commit()

    # Assert -- usage row is gone
    result = await db_session.execute(
        text("SELECT id FROM api_usage WHERE api_key_id = :kid").bindparams(kid=key_id)
    )
    assert result.fetchone() is None, "ApiUsage was not cascaded on api_key delete"
