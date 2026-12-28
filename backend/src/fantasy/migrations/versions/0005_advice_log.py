"""advice log: what the app advised, what you did, and how each turned out

Revision ID: 0005_advice_log
Revises: 0004_drop_legacy_settings
Create Date: 2026-12-27

Only adds an empty table: nothing that exists is read, changed or removed, so
the app and the syncs of the version before keep working beside it.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_advice_log"
down_revision: str | None = "0004_drop_legacy_settings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "advice_log",
        sa.Column("season", sa.Integer(), nullable=False),
        sa.Column("sport", sa.Text(), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("advice", postgresql.JSONB(), nullable=False),
        sa.Column("choice", postgresql.JSONB(), nullable=True),
        sa.Column("predicted_gain", sa.REAL(), nullable=True),
        sa.Column("actual_gain", sa.REAL(), nullable=True),
        sa.Column("advised_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("season", "sport", "round", "kind", name="advice_log_pkey"),
    )


def downgrade() -> None:
    op.drop_table("advice_log")
