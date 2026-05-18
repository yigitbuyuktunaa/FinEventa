"""Normalize KAP enrichment categories.

Revision ID: 004
Revises: 003
Create Date: 2026-05-19 00:03:00.000000
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "004"
down_revision: str | None = "003"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

_CATEGORY_CHECK = (
    "category IS NULL OR category IN ("
    "'announcement', 'dividend', 'agm_egm', 'management_change', "
    "'capital_increase', 'financial_report', 'material_event', "
    "'share_buyback', 'related_party', 'regulatory', 'other'"
    ")"
)


def upgrade() -> None:
    op.execute(
        """
        UPDATE kap_enrichments
        SET category = CASE
            WHEN category IS NULL THEN NULL
            WHEN lower(category) IN ('announcement', 'duyuru', 'aciklama', 'açıklama') THEN 'announcement'
            WHEN lower(category) IN ('dividend', 'temettu', 'temettü') THEN 'dividend'
            WHEN lower(category) IN ('agm_egm', 'genel_kurul', 'olagan_genel_kurul', 'olağan_genel_kurul') THEN 'agm_egm'
            WHEN lower(category) IN ('management_change', 'yonetim', 'yönetim', 'board_change') THEN 'management_change'
            WHEN lower(category) IN ('capital_increase', 'sermaye_artirimi', 'sermaye_artırımı') THEN 'capital_increase'
            WHEN lower(category) IN ('financial_report', 'financial_results', 'finansal_sonuc', 'finansal_sonuç') THEN 'financial_report'
            WHEN lower(category) IN ('material_event', 'ozel_durum', 'özel_durum') THEN 'material_event'
            WHEN lower(category) IN ('share_buyback', 'geri_alim', 'geri_alım') THEN 'share_buyback'
            WHEN lower(category) IN ('related_party', 'iliski_taraf', 'ilişkili_taraf') THEN 'related_party'
            WHEN lower(category) IN ('regulatory', 'duzenleyici', 'düzenleyici') THEN 'regulatory'
            WHEN lower(category) IN ('other', 'diger', 'diğer') THEN 'other'
            ELSE 'other'
        END
        """
    )
    op.create_check_constraint(
        "ck_kap_enrichments_category",
        "kap_enrichments",
        _CATEGORY_CHECK,
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_kap_enrichments_category",
        "kap_enrichments",
        type_="check",
    )
