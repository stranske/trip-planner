"""Preserve transport classification and independent comparison evidence."""

import sqlalchemy as sa
from alembic import op

revision = "20261212_01"
down_revision = "20261014_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("persisted_trip_prices", sa.Column("transport_category", sa.String(16)))
    op.add_column("persisted_trip_prices", sa.Column("flight_amount", sa.Float()))
    op.add_column("persisted_trip_prices", sa.Column("lowest_evidence_url", sa.String(500)))


def downgrade() -> None:
    op.drop_column("persisted_trip_prices", "lowest_evidence_url")
    op.drop_column("persisted_trip_prices", "flight_amount")
    op.drop_column("persisted_trip_prices", "transport_category")
