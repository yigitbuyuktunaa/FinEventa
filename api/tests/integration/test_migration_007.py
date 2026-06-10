"""Integration tests for migration 007: drop subscriptions table.

Test catalogue:
  1. After schema creation from current ORM models, subscriptions table does NOT exist.
  2. Round-trip: upgrade 007 (drop) -> verify gone -> downgrade 006 (restore) ->
     verify present -> upgrade 007 again (idempotent drop).

Test 1 uses the standard db_session fixture (schema from ORM models).
Test 2 uses a synchronous subprocess pattern identical to test_migration_006.py.
"""

import os

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# ---------------------------------------------------------------------------
# Test 1: subscriptions table must NOT exist in current ORM schema
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_007_subscriptions_table_absent_in_current_schema(
    db_session: AsyncSession,
) -> None:
    """The subscriptions table must not exist after create_all from current ORM models.

    Migration 007 drops the table permanently. The ORM model was also removed,
    so Base.metadata.create_all will not recreate it.
    """
    result = await db_session.execute(
        text(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = 'public' "
            "  AND table_name = 'subscriptions'"
        )
    )
    count = result.scalar_one()
    assert count == 0, (
        "subscriptions table must not exist in the current schema; "
        "Subscription model was removed in Sprint 4A-2."
    )


# ---------------------------------------------------------------------------
# Test 2: Round-trip upgrade 007 -> downgrade 006 -> upgrade 007 (idempotent)
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_migration_007_round_trip() -> None:
    """Upgrade to 007 (drop subscriptions) -> downgrade to 006 (restore) ->
    upgrade to 007 again. Asserts:
      - After upgrade 007: subscriptions table absent.
      - After downgrade to 006: subscriptions table present with expected columns.
      - After re-upgrade 007: subscriptions table absent again (idempotent).

    Uses subprocess so alembic env.py module-level code does not run twice in
    the same Python process.

    Skips automatically when the test DB is unreachable or alembic.ini absent.
    """
    import subprocess
    import sys
    from pathlib import Path

    import sqlalchemy as sa

    async_url = os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+asyncpg://fineventa:fineventa@localhost:5432/fineventa_test",
    )
    sync_url = async_url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)

    try:
        engine = sa.create_engine(sync_url, poolclass=sa.pool.NullPool)
        with engine.connect():
            pass
    except Exception as exc:
        pytest.skip(f"Test DB unreachable ({exc}); skipping round-trip migration test")
        return

    api_dir = Path(__file__).resolve().parents[2]  # api/
    if not (api_dir / "alembic.ini").exists():
        pytest.skip(f"alembic.ini not found under {api_dir}")
        return

    alembic_env = {
        **os.environ,
        "DATABASE_URL_SYNC": sync_url,
    }

    def _run_cli(direction: str, target: str) -> None:
        cmd = [sys.executable, "-m", "alembic", direction, target]
        result = subprocess.run(
            cmd,
            cwd=str(api_dir),
            env=alembic_env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"alembic {direction} {target} failed:\n"
                f"stdout: {result.stdout}\n"
                f"stderr: {result.stderr}"
            )

    def _subscriptions_table_exists(conn: sa.engine.Connection) -> bool:
        row = conn.execute(
            sa.text(
                "SELECT COUNT(*) FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'subscriptions'"
            )
        ).scalar()
        return bool(row and row > 0)

    try:
        # Drop everything and migrate fresh to head.
        from app.db.models import Base as _Base

        _Base.metadata.drop_all(engine)
        with engine.begin() as conn:
            conn.execute(sa.text("DROP TABLE IF EXISTS alembic_version"))
            # Ensure subscriptions table is gone (ORM model was removed).
            conn.execute(sa.text("DROP TABLE IF EXISTS subscriptions CASCADE"))

        # Step 1: Migrate up to 006 (subscriptions still exists at this revision).
        _run_cli("upgrade", "006")

        # Manually create subscriptions table to simulate pre-007 state.
        # (Migration 002 created it; we skipped that in drop_all since ORM no longer has it.)
        with engine.begin() as conn:
            exists = _subscriptions_table_exists(conn)
            if not exists:
                conn.execute(
                    sa.text(
                        """
                        CREATE TABLE IF NOT EXISTS subscriptions (
                            id BIGSERIAL PRIMARY KEY,
                            user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                            tier VARCHAR(20) NOT NULL,
                            external_customer_id VARCHAR(100) UNIQUE,
                            external_subscription_id VARCHAR(100) UNIQUE,
                            status VARCHAR(20) NOT NULL,
                            current_period_end TIMESTAMPTZ,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                            CONSTRAINT ck_subscriptions_tier
                                CHECK (tier IN ('free','hobby','startup','pro','enterprise')),
                            CONSTRAINT ck_subscriptions_status
                                CHECK (status IN ('active','canceled','past_due','incomplete','trialing'))
                        )
                        """
                    )
                )
                conn.execute(
                    sa.text(
                        "CREATE INDEX IF NOT EXISTS idx_subscriptions_user_id "
                        "ON subscriptions(user_id)"
                    )
                )

        with engine.connect() as conn:
            assert _subscriptions_table_exists(conn), (
                "subscriptions table must exist before upgrade 007"
            )

        # Step 2: Upgrade to 007 -- subscriptions must be dropped.
        _run_cli("upgrade", "007")

        with engine.connect() as conn:
            assert not _subscriptions_table_exists(conn), (
                "subscriptions table must be absent after upgrade to 007"
            )

        # Step 3: Downgrade to 006 -- subscriptions must be restored.
        _run_cli("downgrade", "006")

        with engine.connect() as conn:
            assert _subscriptions_table_exists(conn), (
                "subscriptions table must be present after downgrade to 006"
            )
            # Verify key columns exist in the restored table.
            result = conn.execute(
                sa.text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'subscriptions' AND table_schema = 'public'"
                )
            )
            cols = {row[0] for row in result.fetchall()}
            for expected_col in ("id", "user_id", "tier", "status"):
                assert expected_col in cols, (
                    f"Column '{expected_col}' missing from restored subscriptions table"
                )

        # Step 4: Upgrade to 007 again -- idempotent drop.
        _run_cli("upgrade", "007")

        with engine.connect() as conn:
            assert not _subscriptions_table_exists(conn), (
                "subscriptions table must be absent after second upgrade to 007"
            )

    finally:
        engine.dispose()
