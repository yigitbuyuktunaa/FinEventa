"""Integration checks for Sprint 2 hardening/category schema."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.integration
async def test_sprint_2_columns_exist_on_notification_and_enrichment_tables(
    db_session: AsyncSession,
) -> None:
    # Arrange
    expected = {
        ("kap_notifications", "processing_started_at"),
        ("kap_notifications", "processing_attempts"),
        ("kap_notifications", "last_error"),
        ("kap_enrichments", "input_tokens"),
        ("kap_enrichments", "output_tokens"),
        ("kap_enrichments", "latency_ms"),
        ("kap_enrichments", "confidence_score"),
    }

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
    present = {(row[0], row[1]) for row in result.fetchall()}

    # Assert
    assert expected <= present


@pytest.mark.integration
async def test_sprint_2_category_and_confidence_constraints_exist(
    db_session: AsyncSession,
) -> None:
    # Act
    result = await db_session.execute(
        text(
            """
            SELECT cc.constraint_name
            FROM information_schema.check_constraints cc
            JOIN information_schema.table_constraints tc
              ON cc.constraint_name = tc.constraint_name
              AND cc.constraint_schema = tc.table_schema
            WHERE tc.table_schema = 'public'
              AND tc.table_name = 'kap_enrichments'
            """
        )
    )
    constraint_names = {row[0] for row in result.fetchall()}

    # Assert
    # ck_kap_enrichments_category was renamed to ck_kap_enrichments_category_v2
    # in migration 005 (Sprint 3 PR-2, category taxonomy v2).
    assert "ck_kap_enrichments_category_v2" in constraint_names
    assert "ck_kap_enrichments_confidence_score" in constraint_names
