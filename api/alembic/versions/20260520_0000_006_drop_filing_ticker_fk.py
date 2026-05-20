"""Drop foreign key from kap_notifications.ticker to companies.ticker.

Revision ID: 006
Revises: 005
Create Date: 2026-05-20 00:00:00.000000

The FK was originally added so that KAP-only rows could reference the BIST
company master. With multi-source ingestion (Sprint 3), non-KAP tickers such
as "AAPL" (SEC EDGAR) would violate the constraint because they are absent from
the companies table (BIST-only). The FK is therefore dropped at the DB level
so that persist_batch never hits an IntegrityError on non-BIST tickers.

Downgrade is lossy: if any kap_notifications row carries a ticker value that
does not exist in companies, the re-created FK will fail. This is expected and
documented; do not downgrade once non-BIST rows are present.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "006"
down_revision: str | None = "005"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

# Constraint name verified against live DB via:
#   SELECT constraint_name FROM information_schema.table_constraints
#   WHERE table_name='kap_notifications' AND constraint_type='FOREIGN KEY';
# Result: kap_notifications_ticker_fkey
_FK_NAME = "kap_notifications_ticker_fkey"
_TABLE = "kap_notifications"
_REF_TABLE = "companies"
_COL = "ticker"
_REF_COL = "ticker"


def upgrade() -> None:
    op.drop_constraint(_FK_NAME, _TABLE, type_="foreignkey")


def downgrade() -> None:
    # Re-creating the FK will fail if non-BIST tickers are present.
    # This is intentional -- see module docstring.
    op.create_foreign_key(
        _FK_NAME,
        _TABLE,
        _REF_TABLE,
        [_COL],
        [_REF_COL],
        ondelete="SET NULL",
    )
