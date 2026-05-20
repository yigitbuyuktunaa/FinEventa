"""Integration tests for Sprint 3 PR-3.5: migration 006, FK drop.

Test catalogue:
  1. After migration 006, no FK constraint named '%ticker%' exists on
     kap_notifications.
  2. Inserting a KapNotification with ticker='AAPL' (absent from companies)
     succeeds -- no FK violation.
  3. Round-trip: downgrade to 005 -> verify FK restored -> upgrade to 006 ->
     verify FK gone (idempotent).

Tests 1-2 use the standard db_session fixture (schema from ORM models, which
already omits the FK). Test 3 uses a synchronous subprocess pattern identical
to test_migration_005.py for alembic CLI isolation.
"""

import os

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# ---------------------------------------------------------------------------
# Test 1: No FK constraint on kap_notifications.ticker after migration
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_006_no_ticker_fk_constraint(
    db_session: AsyncSession,
) -> None:
    """information_schema must show zero FK constraints with 'ticker' in name
    on kap_notifications after schema is created from current ORM models."""
    # Act
    result = await db_session.execute(
        text(
            "SELECT constraint_name "
            "FROM information_schema.table_constraints "
            "WHERE table_name = 'kap_notifications' "
            "  AND constraint_type = 'FOREIGN KEY' "
            "  AND constraint_name LIKE '%ticker%'"
        )
    )
    rows = result.fetchall()

    # Assert
    assert rows == [], f"Expected no ticker FK on kap_notifications, found: {[r[0] for r in rows]}"


# ---------------------------------------------------------------------------
# Test 2: Non-BIST ticker inserts without FK violation
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_006_non_bist_ticker_insert_succeeds(
    db_session: AsyncSession,
) -> None:
    """Inserting a KapNotification with ticker='AAPL' (not in companies) must
    succeed. Without migration 006 this would raise an IntegrityError."""
    # Arrange -- 'AAPL' is deliberately absent from companies table.
    # Act
    await db_session.execute(
        text(
            "INSERT INTO kap_notifications "
            "(ticker, subject, published_at, source, external_id, pdf_urls) "
            "VALUES (:ticker, :subject, now(), 'sec_edgar', 'AAPL-TEST-001', '{}')"
        ),
        {"ticker": "AAPL", "subject": "SEC 10-K filing"},
    )
    await db_session.flush()

    # Assert -- verify the row actually landed
    result = await db_session.execute(
        text(
            "SELECT ticker FROM kap_notifications "
            "WHERE external_id = 'AAPL-TEST-001' AND source = 'sec_edgar'"
        )
    )
    row = result.fetchone()
    assert row is not None
    assert row[0] == "AAPL"


# ---------------------------------------------------------------------------
# Test 3: Round-trip downgrade 005 -> verify FK -> upgrade 006 -> verify gone
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_migration_006_round_trip() -> None:
    """Downgrade to 005 (FK present) -> upgrade to 006 (FK dropped) -> assert
    idempotent by running upgrade 006 again.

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
        "postgresql+asyncpg://borsadata:borsadata@localhost:5432/borsadata_test",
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

    def _ticker_fk_exists(conn: sa.engine.Connection) -> bool:
        row = conn.execute(
            sa.text(
                "SELECT COUNT(*) FROM information_schema.table_constraints "
                "WHERE table_name = 'kap_notifications' "
                "  AND constraint_type = 'FOREIGN KEY' "
                "  AND constraint_name LIKE '%ticker%'"
            )
        ).scalar()
        return bool(row and row > 0)

    try:
        from app.db.models import Base as _Base

        _Base.metadata.drop_all(engine)
        with engine.begin() as conn:
            conn.execute(sa.text("DROP TABLE IF EXISTS alembic_version"))

        # Step 1: Migrate to 005 (FK still present at that revision).
        _run_cli("upgrade", "005")

        with engine.connect() as conn:
            assert _ticker_fk_exists(conn), "Expected ticker FK at revision 005"

        # Step 2: Upgrade to 006 -- FK must be dropped.
        _run_cli("upgrade", "006")

        with engine.connect() as conn:
            assert not _ticker_fk_exists(conn), "Expected no ticker FK after upgrade 006"

        # Step 3: Downgrade to 005 -- FK must be restored.
        _run_cli("downgrade", "005")

        with engine.connect() as conn:
            assert _ticker_fk_exists(conn), "Expected ticker FK restored after downgrade to 005"

        # Step 4: Upgrade 006 again -- idempotent.
        _run_cli("upgrade", "006")

        with engine.connect() as conn:
            assert not _ticker_fk_exists(conn), "Expected no ticker FK after second upgrade 006"

    finally:
        engine.dispose()
