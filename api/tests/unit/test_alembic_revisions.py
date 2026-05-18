"""Static checks for Alembic revision files."""

from pathlib import Path

import pytest

_VERSIONS_DIR = Path(__file__).parent.parent.parent / "alembic" / "versions"


@pytest.mark.unit
def test_sprint_2_hardening_migration_backfills_legacy_processing_rows() -> None:
    text = (_VERSIONS_DIR / "20260519_0002_003_hardening_columns.py").read_text(encoding="utf-8")
    assert "processing_started_at" in text
    assert "legacy_processing_without_timestamp" in text
    assert "WHERE enrichment_status = 'processing'" in text


@pytest.mark.unit
def test_sprint_2_category_migration_maps_legacy_categories_before_constraint() -> None:
    text = (_VERSIONS_DIR / "20260519_0003_004_category_taxonomy.py").read_text(encoding="utf-8")
    assert "finansal_sonuc" in text
    assert "financial_report" in text
    assert "ck_kap_enrichments_category" in text
