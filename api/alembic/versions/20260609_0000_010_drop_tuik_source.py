"""Drop tuik from the filings source CHECK constraint.

Revision ID: 010
Revises: 009
Create Date: 2026-06-09 00:00:00.000000

The TUIK source was an unimplemented placeholder adapter that never produced
rows; it has been removed from the codebase. This migration tightens the
ck_filings_source CHECK constraint to the three live sources. No data migration
is needed because no tuik rows exist (the adapter always returned an empty list).

Upgrade: recreate ck_filings_source without 'tuik'.
Downgrade: restore ck_filings_source with 'tuik'.
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "010"
down_revision: str | None = "009"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

_SOURCE_CHECK_NEW = "source IN ('kap', 'sec_edgar', 'tcmb_evds')"
_SOURCE_CHECK_OLD = "source IN ('kap', 'sec_edgar', 'tcmb_evds', 'tuik')"


def upgrade() -> None:
    op.drop_constraint("ck_filings_source", "kap_notifications", type_="check")
    op.create_check_constraint(
        "ck_filings_source",
        "kap_notifications",
        _SOURCE_CHECK_NEW,
    )


def downgrade() -> None:
    op.drop_constraint("ck_filings_source", "kap_notifications", type_="check")
    op.create_check_constraint(
        "ck_filings_source",
        "kap_notifications",
        _SOURCE_CHECK_OLD,
    )
