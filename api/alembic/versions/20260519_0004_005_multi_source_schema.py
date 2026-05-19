"""Multi-source schema: category v2, sec_companies, source/external_id on filings.

Revision ID: 005
Revises: 004
Create Date: 2026-05-19 00:04:00.000000

Upgrade steps (in order):
  1-3.  Add source, filing_type, external_id columns to kap_notifications.
  4.    Backfill external_id = COALESCE(kap_id, id::text).
  5.    Set external_id NOT NULL.
  6.    Drop NOT NULL from kap_id.
  7.    Add event_subtype column to kap_enrichments.
  8.    Map old 5-value categories to corporate_action; set event_subtype.
  9-10. Replace category CHECK constraint (v1 11-value -> v2 9-value).
  11.   Add source CHECK constraint.
  12.   Drop kap_id UNIQUE constraint.
  13.   Create partial unique index on (source, external_id).
  14-15.Create composite indexes for source+ticker+date, source+type+date.
  16.   Create sec_companies table.
  17-18.Create indexes on sec_companies.

Downgrade is lossy (best-effort): corporate_action rows are reverse-mapped
via event_subtype; merger_acquisition rows fall back to 'other'. kap_id NOT
NULL is re-applied, which will fail if any row has kap_id = NULL.
"""

import sqlalchemy as sa
from sqlalchemy import text

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "005"
down_revision: str | None = "004"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

_CATEGORY_CHECK_V1 = (
    "category IS NULL OR category IN ("
    "'announcement', 'dividend', 'agm_egm', 'management_change', "
    "'capital_increase', 'financial_report', 'material_event', "
    "'share_buyback', 'related_party', 'regulatory', 'other'"
    ")"
)

_CATEGORY_CHECK_V2 = (
    "category IS NULL OR category IN ("
    "'announcement', 'dividend', 'corporate_action', 'financial_report', "
    "'material_event', 'regulatory', 'merger_acquisition', 'macro_data', 'other'"
    ")"
)

_SOURCE_CHECK = "source IN ('kap', 'sec_edgar', 'tcmb_evds', 'tuik')"


def upgrade() -> None:
    # ------------------------------------------------------------------
    # 1. Add source column (NOT NULL with server default 'kap')
    # ------------------------------------------------------------------
    op.add_column(
        "kap_notifications",
        sa.Column(
            "source",
            sa.String(20),
            nullable=False,
            server_default="kap",
        ),
    )

    # ------------------------------------------------------------------
    # 2. Add filing_type column (nullable)
    # ------------------------------------------------------------------
    op.add_column(
        "kap_notifications",
        sa.Column("filing_type", sa.String(50), nullable=True),
    )

    # ------------------------------------------------------------------
    # 3. Add external_id column (nullable first; backfill then set NOT NULL)
    # ------------------------------------------------------------------
    op.add_column(
        "kap_notifications",
        sa.Column("external_id", sa.String(100), nullable=True),
    )

    # ------------------------------------------------------------------
    # 4. Backfill external_id from kap_id, fall back to row id as text
    # ------------------------------------------------------------------
    op.execute(
        text(
            "UPDATE kap_notifications"
            " SET external_id = COALESCE(kap_id, id::text)"
            " WHERE external_id IS NULL"
        )
    )

    # ------------------------------------------------------------------
    # 5. Enforce NOT NULL on external_id now that backfill is complete
    # ------------------------------------------------------------------
    op.execute(
        text("ALTER TABLE kap_notifications ALTER COLUMN external_id SET NOT NULL")
    )

    # ------------------------------------------------------------------
    # 6. Drop NOT NULL from kap_id (Decision #1)
    # ------------------------------------------------------------------
    op.execute(
        text("ALTER TABLE kap_notifications ALTER COLUMN kap_id DROP NOT NULL")
    )

    # ------------------------------------------------------------------
    # 7. Add event_subtype column to kap_enrichments (nullable)
    # ------------------------------------------------------------------
    op.add_column(
        "kap_enrichments",
        sa.Column("event_subtype", sa.String(50), nullable=True),
    )

    # ------------------------------------------------------------------
    # 8. Drop old category CHECK constraint (v1, 11 values) FIRST.
    #    The constraint must be removed before the UPDATE so that
    #    'corporate_action' (not in v1) can be written without violation.
    # ------------------------------------------------------------------
    op.drop_constraint(
        "ck_kap_enrichments_category",
        "kap_enrichments",
        type_="check",
    )

    # ------------------------------------------------------------------
    # 9. Map old 5-value categories -> corporate_action; capture subtype.
    #    Only rows with one of the 5 old values are touched.
    #    No CHECK constraint is active during this UPDATE.
    # ------------------------------------------------------------------
    op.execute(
        text(
            """
            UPDATE kap_enrichments
            SET
                event_subtype = CASE category
                    WHEN 'agm_egm'           THEN 'agm_egm'
                    WHEN 'share_buyback'     THEN 'share_buyback'
                    WHEN 'capital_increase'  THEN 'capital_increase'
                    WHEN 'management_change' THEN 'management_change'
                    WHEN 'related_party'     THEN 'related_party_transaction'
                    ELSE NULL
                END,
                category = CASE category
                    WHEN 'agm_egm'           THEN 'corporate_action'
                    WHEN 'share_buyback'     THEN 'corporate_action'
                    WHEN 'capital_increase'  THEN 'corporate_action'
                    WHEN 'management_change' THEN 'corporate_action'
                    WHEN 'related_party'     THEN 'corporate_action'
                    ELSE category
                END
            WHERE category IN (
                'agm_egm', 'share_buyback', 'capital_increase',
                'management_change', 'related_party'
            )
            """
        )
    )

    # ------------------------------------------------------------------
    # 10. Add new category CHECK constraint (v2, 9 values).
    #     All rows must comply before this constraint is applied.
    # ------------------------------------------------------------------
    op.create_check_constraint(
        "ck_kap_enrichments_category_v2",
        "kap_enrichments",
        _CATEGORY_CHECK_V2,
    )

    # ------------------------------------------------------------------
    # 11. Add source CHECK constraint on kap_notifications
    # ------------------------------------------------------------------
    op.create_check_constraint(
        "ck_filings_source",
        "kap_notifications",
        _SOURCE_CHECK,
    )

    # ------------------------------------------------------------------
    # 12. Drop old kap_id UNIQUE constraint (Decision #2)
    # ------------------------------------------------------------------
    op.drop_constraint(
        "kap_notifications_kap_id_key",
        "kap_notifications",
        type_="unique",
    )

    # ------------------------------------------------------------------
    # 13. Create UNIQUE CONSTRAINT on (source, external_id).
    #     This is the new dedup key for multi-source ingestion.
    #     A standard unique constraint is used (not a partial index) so that
    #     ON CONFLICT (source, external_id) works in the upsert() method
    #     and Base.metadata.create_all (test schema) produces identical
    #     semantics to the migration-managed schema.
    # ------------------------------------------------------------------
    op.create_unique_constraint(
        "uq_filings_source_external",
        "kap_notifications",
        ["source", "external_id"],
    )

    # ------------------------------------------------------------------
    # 14. Composite index: source + ticker + published_at DESC
    # ------------------------------------------------------------------
    op.create_index(
        "idx_filings_source_ticker_date",
        "kap_notifications",
        ["source", "ticker", sa.text("published_at DESC")],
    )

    # ------------------------------------------------------------------
    # 15. Composite index: source + filing_type + published_at DESC
    # ------------------------------------------------------------------
    op.create_index(
        "idx_filings_source_type_date",
        "kap_notifications",
        ["source", "filing_type", sa.text("published_at DESC")],
    )

    # ------------------------------------------------------------------
    # 16. Create sec_companies table
    # ------------------------------------------------------------------
    op.create_table(
        "sec_companies",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("cik", sa.String(10), nullable=False),
        sa.Column("ticker", sa.String(10), nullable=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("exchange", sa.String(50), nullable=True),
        sa.Column("sic_code", sa.String(10), nullable=True),
        sa.Column(
            "last_synced_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("cik", name="uq_sec_companies_cik"),
    )

    # ------------------------------------------------------------------
    # 17. Index on sec_companies.ticker (partial: where ticker IS NOT NULL)
    # ------------------------------------------------------------------
    op.create_index(
        "idx_sec_companies_ticker",
        "sec_companies",
        ["ticker"],
        postgresql_where=text("ticker IS NOT NULL"),
    )

    # ------------------------------------------------------------------
    # 18. Index on sec_companies.last_synced_at
    # ------------------------------------------------------------------
    op.create_index(
        "idx_sec_companies_synced",
        "sec_companies",
        ["last_synced_at"],
    )


def downgrade() -> None:
    # ------------------------------------------------------------------
    # Downgrade is lossy. Order matters: drop dependents before parents.
    # ------------------------------------------------------------------

    # 1. Drop sec_companies table and its indexes
    #    if_exists=True: the round-trip test stamps an ORM-created schema where
    #    these indexes exist under the same names; both paths are safe.
    op.drop_index("idx_sec_companies_synced", table_name="sec_companies", if_exists=True)
    op.drop_index("idx_sec_companies_ticker", table_name="sec_companies", if_exists=True)
    op.drop_table("sec_companies")

    # 2. Drop new indexes and constraints on kap_notifications
    op.drop_index(
        "idx_filings_source_type_date", table_name="kap_notifications", if_exists=True
    )
    op.drop_index(
        "idx_filings_source_ticker_date", table_name="kap_notifications", if_exists=True
    )
    op.drop_constraint("uq_filings_source_external", "kap_notifications", type_="unique")

    # 3. Drop source CHECK constraint
    op.drop_constraint(
        "ck_filings_source",
        "kap_notifications",
        type_="check",
    )

    # 4. Drop new category CHECK constraint (v2)
    op.drop_constraint(
        "ck_kap_enrichments_category_v2",
        "kap_enrichments",
        type_="check",
    )

    # 5. Handle merger_acquisition (did not exist in v1 enum; map to 'other')
    op.execute(
        text(
            "UPDATE kap_enrichments"
            " SET category = 'other'"
            " WHERE category = 'merger_acquisition'"
        )
    )

    # 6. Reverse-map corporate_action back to original 5 categories
    #    Uses event_subtype to determine the original value.
    #    Rows without a matching event_subtype fall back to 'announcement'.
    op.execute(
        text(
            """
            UPDATE kap_enrichments
            SET category = CASE event_subtype
                WHEN 'agm_egm'                 THEN 'agm_egm'
                WHEN 'share_buyback'           THEN 'share_buyback'
                WHEN 'capital_increase'        THEN 'capital_increase'
                WHEN 'management_change'       THEN 'management_change'
                WHEN 'related_party_transaction' THEN 'related_party'
                ELSE 'announcement'
            END
            WHERE category = 'corporate_action'
            """
        )
    )

    # 7. Restore v1 category CHECK constraint (11 values)
    op.create_check_constraint(
        "ck_kap_enrichments_category",
        "kap_enrichments",
        _CATEGORY_CHECK_V1,
    )

    # 8. Re-apply NOT NULL on kap_id
    #    Will fail if any row has kap_id = NULL -- intentional.
    op.execute(
        text("ALTER TABLE kap_notifications ALTER COLUMN kap_id SET NOT NULL")
    )

    # 9. Restore kap_id UNIQUE constraint
    op.create_unique_constraint(
        "kap_notifications_kap_id_key",
        "kap_notifications",
        ["kap_id"],
    )

    # 10-13. Drop new columns (order: external_id, filing_type, source, event_subtype)
    op.drop_column("kap_notifications", "external_id")
    op.drop_column("kap_notifications", "filing_type")
    op.drop_column("kap_notifications", "source")
    op.drop_column("kap_enrichments", "event_subtype")
