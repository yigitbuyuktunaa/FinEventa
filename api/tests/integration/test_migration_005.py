"""Integration tests for Sprint 3 PR-2: migration 005, category v2, sec_companies.

Test catalogue:
  1. New columns exist on kap_notifications and kap_enrichments tables.
  2. external_id is backfilled from kap_id for existing rows.
  3. Category v2 CHECK constraint rejects old values (e.g. 'agm_egm').
  4. source CHECK constraint rejects unknown sources (e.g. 'bloomberg').
  5. SecCompany ORM insert happy path with nullable exchange/sic_code.
  6. AIEnrichmentOutput Pydantic validation: v2 enum accepts 'macro_data',
     rejects old 'agm_egm'.
  7. Round-trip: downgrade to 004 -> seed v1 rows -> upgrade to 005 -> assert
     category mapping -> downgrade to 004 -> upgrade to 005 (idempotent).
  8. Legacy GET /v1/kap/notifications returns 200 with 'source' and
     'filing_type' fields present in response.

Tests 1-6 and 8 use the standard db_session fixture (schema from ORM models).
Test 7 (round-trip) uses a separate sync fixture driven by alembic Python API.
"""

import contextlib
import os
from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SecCompany
from app.db.repositories.kap import KapNotificationRepository
from app.schemas.ai import AIEnrichmentOutput

if TYPE_CHECKING:
    from redis.asyncio import Redis

# ---------------------------------------------------------------------------
# Test 1: New columns exist in information_schema
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_005_new_columns_exist(
    db_session: AsyncSession,
) -> None:
    """New columns from migration 005 must be present in information_schema."""
    # Arrange
    expected_notification_cols = {"source", "filing_type", "external_id"}
    expected_enrichment_cols = {"event_subtype"}

    # Act
    result = await db_session.execute(
        text(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name IN ('kap_notifications', 'kap_enrichments')
            """
        )
    )
    present: dict[str, set[str]] = {}
    for table_name, column_name in result.fetchall():
        present.setdefault(table_name, set()).add(column_name)

    # Assert
    assert expected_notification_cols <= present.get("kap_notifications", set()), (
        f"Missing columns in kap_notifications: "
        f"{expected_notification_cols - present.get('kap_notifications', set())}"
    )
    assert expected_enrichment_cols <= present.get("kap_enrichments", set()), (
        f"Missing columns in kap_enrichments: "
        f"{expected_enrichment_cols - present.get('kap_enrichments', set())}"
    )


# ---------------------------------------------------------------------------
# Test 2: external_id backfill from kap_id
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_005_external_id_defaults_to_kap_id(
    db_session: AsyncSession,
) -> None:
    """When a KAP notification is inserted with kap_id, external_id should match."""
    # Arrange
    repo = KapNotificationRepository(db_session)
    from datetime import UTC, datetime

    # Act
    notif = await repo.upsert(
        kap_id="BACKFILL-001",
        ticker=None,
        subject="Backfill test",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=datetime(2026, 5, 19, 12, 0, 0, tzinfo=UTC),
    )
    await db_session.commit()

    # Assert -- external_id must equal kap_id (upsert() uses kap_id as fallback)
    assert notif.external_id == "BACKFILL-001", (
        f"expected external_id='BACKFILL-001', got {notif.external_id!r}"
    )
    assert notif.source == "kap"


# ---------------------------------------------------------------------------
# Test 3: Category v2 CHECK constraint rejects old enum values
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_005_category_v2_check_rejects_agm_egm(
    db_session: AsyncSession,
) -> None:
    """category='agm_egm' must be rejected by the v2 CHECK constraint."""
    # Arrange -- insert a notification first
    from datetime import UTC, datetime

    repo = KapNotificationRepository(db_session)
    notif = await repo.upsert(
        kap_id="CAT-CHECK-001",
        ticker=None,
        subject="Category check test",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=datetime(2026, 5, 19, 12, 0, 0, tzinfo=UTC),
    )
    await db_session.commit()

    # Act / Assert -- insert enrichment with old category value must raise immediately
    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                "INSERT INTO kap_enrichments (notification_id, category)"
                " VALUES (:nid, 'agm_egm')"
            ).bindparams(nid=notif.id)
        )


# ---------------------------------------------------------------------------
# Test 4: source CHECK constraint rejects unknown providers
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_005_source_check_rejects_bloomberg(
    db_session: AsyncSession,
) -> None:
    """source='bloomberg' must be rejected by the ck_filings_source CHECK constraint."""
    # Act / Assert
    from datetime import UTC, datetime

    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                "INSERT INTO kap_notifications"
                " (source, external_id, published_at, pdf_urls)"
                " VALUES ('bloomberg', 'EXT-001', :pub, '{}')"
            ).bindparams(pub=datetime(2026, 5, 19, 12, 0, 0, tzinfo=UTC))
        )


# ---------------------------------------------------------------------------
# Test 5: SecCompany ORM insert happy path
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_005_sec_company_insert_happy_path(
    db_session: AsyncSession,
) -> None:
    """SecCompany rows can be inserted with nullable exchange and sic_code."""
    # Arrange
    company = SecCompany(
        cik="0000320193",
        ticker="AAPL",
        name="Apple Inc.",
        exchange=None,   # nullable: not available from company_tickers.json
        sic_code=None,   # nullable: populated later from submissions detail
    )

    # Act
    db_session.add(company)
    await db_session.flush()
    await db_session.commit()

    # Assert
    result = await db_session.execute(
        text("SELECT cik, ticker, name, exchange, sic_code FROM sec_companies WHERE cik = :cik")
        .bindparams(cik="0000320193")
    )
    row = result.fetchone()
    assert row is not None
    assert row[0] == "0000320193"
    assert row[1] == "AAPL"
    assert row[2] == "Apple Inc."
    assert row[3] is None
    assert row[4] is None


# ---------------------------------------------------------------------------
# Test 6: AIEnrichmentOutput Pydantic v2 enum validation
# ---------------------------------------------------------------------------


def test_migration_005_ai_enrichment_output_accepts_macro_data() -> None:
    """AIEnrichmentOutput must accept 'macro_data' (new in v2 enum)."""
    # Arrange / Act
    output = AIEnrichmentOutput(
        summary_tr="Merkez bankasi faiz karari acikladi.",
        summary_en="Central bank announced interest rate decision.",
        sentiment_score=0.0,
        category="macro_data",
        importance="high",
        confidence=0.9,
    )

    # Assert
    assert output.category == "macro_data"


def test_migration_005_ai_enrichment_output_rejects_agm_egm() -> None:
    """AIEnrichmentOutput must reject 'agm_egm' (removed in v2 enum)."""
    # Act / Assert
    with pytest.raises(PydanticValidationError):
        AIEnrichmentOutput(
            summary_tr="Genel kurul toplantisi.",
            summary_en="General assembly meeting.",
            sentiment_score=0.0,
            category="agm_egm",  # type: ignore[arg-type]  -- intentionally invalid
            importance="medium",
            confidence=0.8,
        )


# ---------------------------------------------------------------------------
# Test 7: Migration round-trip using alembic Python API
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_migration_005_round_trip() -> None:
    """Alembic downgrade 004 -> seed v1 data -> upgrade 005 -> assert mapping
    -> downgrade 004 -> upgrade 005 (idempotent).

    Uses a synchronous psycopg2 engine because alembic.command is synchronous.
    The TEST_DATABASE_URL env var is used; the asyncpg prefix is converted to
    psycopg2 so alembic can connect.

    Skips automatically when the test DB is unreachable.
    """
    import subprocess
    from pathlib import Path

    import sqlalchemy as sa

    # Build sync DSN from environment.
    async_url = os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+asyncpg://borsadata:borsadata@localhost:5432/borsadata_test",
    )
    sync_url = async_url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)

    # Verify DB reachability before spending time on alembic operations.
    try:
        engine = sa.create_engine(sync_url, poolclass=sa.pool.NullPool)
        with engine.connect():
            pass
    except Exception as exc:
        pytest.skip(f"Test DB unreachable ({exc}); skipping round-trip migration test")
        return

    # Locate api/ directory (contains alembic.ini and alembic/).
    api_dir = Path(__file__).resolve().parents[2]  # api/
    if not (api_dir / "alembic.ini").exists():
        pytest.skip(f"alembic.ini not found under {api_dir}")
        return

    # Use subprocess to invoke alembic CLI so that env.py module-level code
    # does not run twice in the same Python process (which causes double-migration).
    alembic_env = {
        **os.environ,
        "DATABASE_URL_SYNC": sync_url,
    }

    def _run_cli(direction: str, target: str) -> None:
        """Run alembic upgrade/downgrade via subprocess."""
        cmd = ["python3", "-m", "alembic", direction, target]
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

    try:
        # Step 1: Drop all ORM tables and alembic tracking, then migrate fresh.
        from app.db.models import Base as _Base

        _Base.metadata.drop_all(engine)
        with engine.begin() as conn:
            conn.execute(sa.text("DROP TABLE IF EXISTS alembic_version"))

        # Run full migration chain: 001 -> 005 via CLI subprocess.
        _run_cli("upgrade", "005")

        # Step 2: Downgrade to 004 so we can seed v1 category data.
        _run_cli("downgrade", "004")

        # Step 3: Seed v1 enrichment rows with old category values.
        #   At revision 004, ck_kap_enrichments_category enforces 11 v1 values.
        #   We must seed rows that match those values.
        with engine.begin() as conn:
            # Insert a parent notification (no FK to companies required).
            conn.execute(
                sa.text(
                    "INSERT INTO kap_notifications"
                    " (kap_id, published_at, pdf_urls)"
                    " VALUES ('ROUND-TRIP-001', '2026-01-01T00:00:00Z', '{}')"
                    " ON CONFLICT (kap_id) DO NOTHING"
                )
            )
            notif_row = conn.execute(
                sa.text(
                    "SELECT id FROM kap_notifications WHERE kap_id = 'ROUND-TRIP-001'"
                )
            ).fetchone()
            assert notif_row is not None
            notif_id = notif_row[0]

            # Insert enrichment with v1 category 'agm_egm'.
            conn.execute(
                sa.text(
                    "INSERT INTO kap_enrichments"
                    " (notification_id, category, ai_model, ai_cost_usd, prompt_version,"
                    "  processed_at)"
                    " VALUES (:nid, 'agm_egm', 'test', 0.0, 'v1', now())"
                    " ON CONFLICT DO NOTHING"
                ).bindparams(nid=notif_id)
            )

            # Insert a second notification + enrichment with 'capital_increase'.
            conn.execute(
                sa.text(
                    "INSERT INTO kap_notifications"
                    " (kap_id, published_at, pdf_urls)"
                    " VALUES ('ROUND-TRIP-002', '2026-01-02T00:00:00Z', '{}')"
                    " ON CONFLICT (kap_id) DO NOTHING"
                )
            )
            notif_row2 = conn.execute(
                sa.text(
                    "SELECT id FROM kap_notifications WHERE kap_id = 'ROUND-TRIP-002'"
                )
            ).fetchone()
            assert notif_row2 is not None
            notif_id2 = notif_row2[0]

            conn.execute(
                sa.text(
                    "INSERT INTO kap_enrichments"
                    " (notification_id, category, ai_model, ai_cost_usd, prompt_version,"
                    "  processed_at)"
                    " VALUES (:nid, 'capital_increase', 'test', 0.0, 'v1', now())"
                    " ON CONFLICT DO NOTHING"
                ).bindparams(nid=notif_id2)
            )

        # Step 4: Upgrade to 005 -- migration must map old categories.
        _run_cli("upgrade", "005")

        # Step 5: Assert category mapping is correct.
        with engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT e.category, e.event_subtype"
                    " FROM kap_enrichments e"
                    " JOIN kap_notifications n ON n.id = e.notification_id"
                    " WHERE n.kap_id IN ('ROUND-TRIP-001', 'ROUND-TRIP-002')"
                    " ORDER BY n.kap_id"
                )
            ).fetchall()

        assert len(rows) == 2, f"Expected 2 enrichment rows, got {len(rows)}"
        # ROUND-TRIP-001: agm_egm -> corporate_action + event_subtype='agm_egm'
        cat1, sub1 = rows[0]
        assert cat1 == "corporate_action", f"Expected corporate_action, got {cat1!r}"
        assert sub1 == "agm_egm", f"Expected event_subtype=agm_egm, got {sub1!r}"
        # ROUND-TRIP-002: capital_increase -> corporate_action + event_subtype='capital_increase'
        cat2, sub2 = rows[1]
        assert cat2 == "corporate_action", f"Expected corporate_action, got {cat2!r}"
        assert sub2 == "capital_increase", f"Expected event_subtype=capital_increase, got {sub2!r}"

        # Step 6: Downgrade back to 004.
        _run_cli("downgrade", "004")

        # Step 7: Upgrade to 005 again (idempotent -- must not fail).
        _run_cli("upgrade", "005")

    finally:
        # Restore to head so subsequent tests see a consistent DB state.
        with contextlib.suppress(Exception):
            _run_cli("upgrade", "head")
        engine.dispose()


# ---------------------------------------------------------------------------
# Test 8: GET /v1/kap/notifications returns source and filing_type fields
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_migration_005_notifications_endpoint_has_source_and_filing_type(
    db_session: AsyncSession,
    real_redis: "Redis",  # type: ignore[name-defined]  -- imported below
) -> None:
    """GET /v1/kap/notifications must include source and filing_type in response."""
    from collections.abc import AsyncGenerator, AsyncIterator
    from contextlib import asynccontextmanager
    from datetime import UTC, datetime

    from httpx import ASGITransport, AsyncClient

    from app.db.repositories.api_keys import ApiKeyRepository
    from app.db.repositories.subscriptions import SubscriptionRepository
    from app.db.repositories.users import UserRepository
    from app.db.session import get_session
    from app.main import app as _app
    from app.utils.api_key_generation import generate_api_key
    from app.utils.security import hash_api_key

    _fake_pw = "$2b$04$TOdKFViOlOlADUBv.itYb.F5uaVnnj4vwUPxrqNBo//yebvzFHosi"
    user_repo = UserRepository(db_session)
    user = await user_repo.create(email="t8user@fineventa.io", hashed_password=_fake_pw)
    sub_repo = SubscriptionRepository(db_session)
    await sub_repo.create(user_id=user.id, tier="hobby", status="active")
    full_key, prefix = generate_api_key(env="test")
    key_repo = ApiKeyRepository(db_session)
    await key_repo.create(
        user_id=user.id,
        key_prefix=prefix,
        key_hash=hash_api_key(full_key),
        name="Test Key",
        tier="hobby",
        expires_at=None,
    )
    await db_session.commit()

    # Seed a notification.
    notif_repo = KapNotificationRepository(db_session)
    await notif_repo.upsert(
        kap_id="T8-001",
        source="kap",
        ticker=None,
        subject="Test filing",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=datetime(2026, 5, 19, 12, 0, 0, tzinfo=UTC),
    )
    await db_session.commit()

    # Wire app with test session and Redis.
    async def _override_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    @asynccontextmanager
    async def _usage_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    _app.dependency_overrides[get_session] = _override_session
    _app.state.usage_session_factory = _usage_session
    _app.state.redis = real_redis

    try:
        async with AsyncClient(
            transport=ASGITransport(app=_app),
            base_url="http://test",
        ) as client:
            response = await client.get(
                "/v1/kap/notifications",
                headers={"Authorization": f"Bearer {full_key}"},
            )
    finally:
        _app.dependency_overrides.clear()
        with contextlib.suppress(AttributeError):
            del _app.state.usage_session_factory

    # Assert
    assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
    data = response.json()
    assert "data" in data
    items = data["data"]
    assert len(items) >= 1, "Expected at least one notification in response"
    first = items[0]
    assert "source" in first, f"'source' field missing from response item: {first.keys()}"
    assert "filing_type" in first, f"'filing_type' field missing from response item: {first.keys()}"
    assert first["source"] == "kap"
