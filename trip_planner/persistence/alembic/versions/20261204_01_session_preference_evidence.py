"""Persist leisure preference evidence on the trip planning session."""

import sqlalchemy as sa
from alembic import op

revision = "20261204_01"
down_revision = "20261014_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "persisted_planning_session_states",
        sa.Column("preference_evidence", sa.JSON(), nullable=False, server_default="[]"),
    )


def downgrade() -> None:
    op.drop_column("persisted_planning_session_states", "preference_evidence")
