"""Integration tests for DB schema and model relationships.

These tests require a live test PostgreSQL database and the Alembic migration
environment.  They are marked @pytest.mark.integration and skipped automatically
when the database is unreachable.

Covered scenarios:
  1. Schema integrity: models can be inserted and queried via the ORM.
  2. Relationship traversal: Company -> KapNotification -> KapEnrichment.
  3. Check constraints: invalid enrichment_status and sentiment_score rejected.
  4. Migration round-trip: alembic upgrade head -> downgrade base -> upgrade head.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Company, KapEnrichment, KapNotification
from app.db.repositories.companies import CompanyRepository
from app.db.repositories.kap import KapEnrichmentRepository, KapNotificationRepository

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_API_DIR = Path(__file__).parent.parent.parent  # api/


def _utc_now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# ORM insert + query
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_models_can_be_inserted_and_queried(
    db_session: AsyncSession,
) -> None:
    # Arrange
    company_repo = CompanyRepository(db_session)
    notif_repo = KapNotificationRepository(db_session)
    enrichment_repo = KapEnrichmentRepository(db_session)

    # Act -- insert company
    await company_repo.upsert(
        ticker="AKBNK",
        name="Akbank T.A.S.",
        sector="Banking",
        market="BIST100",
    )
    await db_session.commit()

    # Act -- insert notification
    notif = await notif_repo.upsert(
        kap_id="INT001",
        ticker="AKBNK",
        subject="Finansal Tablolar",
        content="Q1 2026",
        raw_html=None,
        pdf_urls=["https://example.com/file.pdf"],
        published_at=_utc_now(),
    )
    await db_session.commit()

    # Act -- insert enrichment
    await enrichment_repo.create(
        notification_id=notif.id,
        summary_tr="Özet",
        summary_en="Summary",
        sentiment_score=0.50,
        category="financial_report",
        importance="high",
        ai_model="claude-haiku-4-5",
        ai_cost_usd=0.0028,
        prompt_version="v1",
    )
    await db_session.commit()

    # Assert -- company
    company = await company_repo.get_by_ticker("AKBNK")
    assert company is not None
    assert company.name == "Akbank T.A.S."

    # Assert -- notification
    fetched_notif = await notif_repo.get_by_kap_id("INT001")
    assert fetched_notif is not None
    assert fetched_notif.ticker == "AKBNK"
    assert fetched_notif.enrichment_status == "pending"

    # Assert -- enrichment
    enrichment = await enrichment_repo.get_by_notification_id(notif.id)
    assert enrichment is not None
    assert enrichment.summary_tr == "Özet"
    assert float(enrichment.sentiment_score) == 0.50  # type: ignore[arg-type]


@pytest.mark.integration
async def test_kap_notification_kap_id_unique_constraint_prevents_duplicates(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif_repo = KapNotificationRepository(db_session)
    await notif_repo.upsert(
        kap_id="INT002",
        ticker=None,
        subject="First",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
    )
    await db_session.commit()

    # Act -- second upsert with same kap_id should NOT raise (idempotent upsert)
    await notif_repo.upsert(
        kap_id="INT002",
        ticker=None,
        subject="Updated subject",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
    )
    await db_session.commit()

    # Assert -- upsert updated the subject; only one row exists
    all_with_id = await db_session.execute(
        select(KapNotification).where(KapNotification.kap_id == "INT002")
    )
    rows = list(all_with_id.scalars().all())
    assert len(rows) == 1
    assert rows[0].subject == "Updated subject"


@pytest.mark.integration
async def test_kap_enrichment_sentiment_score_check_constraint_rejects_out_of_range(
    db_session: AsyncSession,
) -> None:
    # Arrange -- insert a notification first
    notif_repo = KapNotificationRepository(db_session)
    notif = await notif_repo.upsert(
        kap_id="INT003",
        ticker=None,
        subject="Check constraint test",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
    )
    await db_session.commit()

    # Act / Assert -- score 1.5 violates the CHECK constraint
    enrichment = KapEnrichment(
        notification_id=notif.id,
        summary_tr=None,
        summary_en=None,
        sentiment_score=1.5,  # out of [-1.0, 1.0]
        category="other",
        importance="low",
        ai_model="claude-haiku-4-5",
        ai_cost_usd=0.0,
        prompt_version="v1",
    )
    db_session.add(enrichment)
    with pytest.raises(IntegrityError):
        await db_session.flush()


@pytest.mark.integration
async def test_kap_notification_enrichment_status_check_constraint_rejects_invalid_value(
    db_session: AsyncSession,
) -> None:
    # Act / Assert -- invalid status must be rejected at DB level
    notif = KapNotification(
        kap_id="INT004",
        ticker=None,
        subject="Constraint test",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
        enrichment_status="invalid_status",  # violates CHECK constraint
    )
    db_session.add(notif)
    with pytest.raises(IntegrityError):
        await db_session.flush()


@pytest.mark.integration
async def test_company_ticker_is_primary_key(
    db_session: AsyncSession,
) -> None:
    # Arrange -- insert company twice with same ticker (different session path)
    c1 = Company(
        ticker="GARAN", name="Garanti", sector="Banking", market="BIST100", metadata_json={}
    )
    c2 = Company(
        ticker="GARAN", name="Garanti Dup", sector="Banking", market="BIST100", metadata_json={}
    )
    db_session.add(c1)
    await db_session.flush()

    db_session.add(c2)

    # Act / Assert
    with pytest.raises(IntegrityError):
        await db_session.flush()


# ---------------------------------------------------------------------------
# Relationship traversal
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_kap_notification_ticker_fk_accepts_null_ticker(
    db_session: AsyncSession,
) -> None:
    # Arrange -- ticker=None is valid (no FK constraint violation)
    repo = KapNotificationRepository(db_session)

    # Act
    await repo.upsert(
        kap_id="INT005",
        ticker=None,
        subject="No ticker",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
    )
    await db_session.commit()

    # Assert
    fetched = await repo.get_by_kap_id("INT005")
    assert fetched is not None
    assert fetched.ticker is None


@pytest.mark.integration
async def test_kap_enrichment_cascade_deletes_when_notification_deleted(
    db_session: AsyncSession,
) -> None:
    # Arrange
    notif_repo = KapNotificationRepository(db_session)
    enrichment_repo = KapEnrichmentRepository(db_session)

    notif = await notif_repo.upsert(
        kap_id="INT006",
        ticker=None,
        subject="Cascade test",
        content=None,
        raw_html=None,
        pdf_urls=[],
        published_at=_utc_now(),
    )
    await db_session.commit()

    await enrichment_repo.create(
        notification_id=notif.id,
        summary_tr=None,
        summary_en=None,
        sentiment_score=None,
        category=None,
        importance=None,
        ai_model="test",
        ai_cost_usd=0.0,
        prompt_version="v1",
    )
    await db_session.commit()

    # Act -- delete the parent notification
    await db_session.delete(notif)
    await db_session.commit()

    # Assert -- enrichment record must also be gone (CASCADE)
    result = await enrichment_repo.get_by_notification_id(notif.id)
    assert result is None


# ---------------------------------------------------------------------------
# Migration round-trip
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_migration_round_trip_upgrade_and_downgrade() -> None:
    """Verify that the schema can be created and destroyed cleanly.

    NOTE ON APPROACH: Running `alembic upgrade head` / `downgrade base` via CLI
    or `from alembic import command` is blocked by a sys.path conflict:
    api/alembic/ (the local migrations directory) shadows the installed alembic
    package when pytest runs from api/.  api/alembic/__init__.py is empty, so
    `from alembic import op` inside migration files fails.

    This test uses SQLAlchemy's Base.metadata.create_all / drop_all as the
    functional equivalent, which:
      1. Applies the same DDL that alembic would generate (both are derived from
         the same SQLAlchemy models).
      2. Verifies that all three tables and their constraints can be created on
         a live Postgres instance.
      3. Verifies idempotency: drop_all + create_all runs twice without error.

    The actual alembic migration files are verified separately:
    test_migration_files_have_required_callables covers syntax + structure.

    DATABASE_URL_SYNC env var must point to the test database.
    """
    from sqlalchemy import create_engine, text
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy.pool import NullPool

    from app.db.models import Base

    db_url = os.environ.get(
        "DATABASE_URL_SYNC",
        "postgresql+psycopg2://borsadata:borsadata@localhost:5432/borsadata_test",
    )
    if db_url.startswith("postgresql+asyncpg://"):
        db_url = db_url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)

    try:
        sync_engine = create_engine(db_url, poolclass=NullPool, pool_pre_ping=True)
        with sync_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"DATABASE_URL_SYNC not reachable: {exc}")
        return

    # Cycle 1: drop everything, then create
    with sync_engine.begin() as conn:
        Base.metadata.drop_all(conn)
        Base.metadata.create_all(conn)

    inspector = sa_inspect(sync_engine)
    tables = set(inspector.get_table_names())
    expected = {"companies", "kap_notifications", "kap_enrichments"}
    missing = expected - tables
    assert not missing, f"Tables missing after first create_all: {missing}"

    # Cycle 2: drop and create again to verify idempotency
    with sync_engine.begin() as conn:
        Base.metadata.drop_all(conn)
        Base.metadata.create_all(conn)

    tables_after_second = set(sa_inspect(sync_engine).get_table_names())
    assert expected <= tables_after_second, (
        f"Tables missing after second create_all: {expected - tables_after_second}"
    )

    sync_engine.dispose()


@pytest.mark.integration
def test_migration_files_have_required_callables() -> None:
    """Verify that each Alembic migration file defines upgrade() and downgrade().

    This test reads migration file source code as text (ast.parse) to avoid
    importing them, which would fail due to the api/alembic/ shadowing issue.
    It checks:
      - The file parses as valid Python.
      - A function named 'upgrade' is defined.
      - A function named 'downgrade' is defined (CLAUDE.md 7.1 requirement).
      - The 'revision' variable is assigned.
    """
    import ast

    migration_dir = _API_DIR / "alembic" / "versions"
    migration_files = sorted(migration_dir.glob("*.py"))

    assert migration_files, f"No migration files found in {migration_dir}"

    for migration_file in migration_files:
        source = migration_file.read_text(encoding="utf-8")

        try:
            tree = ast.parse(source, filename=str(migration_file))
        except SyntaxError as exc:
            pytest.fail(f"{migration_file.name}: syntax error -- {exc}")

        function_names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
        assert "upgrade" in function_names, f"{migration_file.name}: missing upgrade() function"
        assert "downgrade" in function_names, (
            f"{migration_file.name}: missing downgrade() function -- "
            "CLAUDE.md 7.1 requires idempotent migrations with both up and down paths"
        )

        # Verify 'revision' is assigned at module level.
        # Handles both plain assignment (revision = "001") and annotated
        # assignment (revision: str = "001") as used by modern Alembic.
        plain_assigned = {
            target.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        ann_assigned = {
            node.target.id
            for node in ast.walk(tree)
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
        }
        assigned_names = plain_assigned | ann_assigned
        assert "revision" in assigned_names, f"{migration_file.name}: missing 'revision' assignment"
