"""drop the tables and columns nothing uses

Revision ID: 0006_drop_unused
Revises: 0005_advice_log
Create Date: 2026-12-29

Leftovers of sources and formulas that are gone. The version before this one
already stopped reading and writing them, so it keeps working while this runs.
They were empty, or held only their defaults.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_drop_unused"
down_revision: str | None = "0005_advice_log"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns() -> list[tuple[str, sa.Column]]:
    zero, empty = sa.text("0"), sa.text("''::text")
    return [
        ("players", sa.Column("fbref_id", sa.Text(), nullable=True)),
        ("players", sa.Column("understat_id", sa.Text(), nullable=True)),
        ("players", sa.Column("raw", postgresql.JSONB(astext_type=sa.Text()), nullable=True)),
        ("fixtures", sa.Column("home_xg_est", sa.REAL(), server_default=zero, nullable=False)),
        ("fixtures", sa.Column("away_xg_est", sa.REAL(), server_default=zero, nullable=False)),
        ("player_form", sa.Column("avg_rating", sa.REAL(), server_default=zero, nullable=False)),
        ("player_form", sa.Column("matches_14d", sa.Integer(), server_default=zero, nullable=False)),
        ("player_form", sa.Column("comps", sa.Text(), server_default=empty, nullable=False)),
    ]


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '60s'")  # behind a sync's write, not for ever with the pages waiting behind it
    op.drop_table("set_piece_roles")
    op.drop_table("player_id_overrides")
    for table, column in _columns():
        op.drop_column(table, column.name)
    op.execute("DELETE FROM documents WHERE key = 'ucl.xg_coverage'")


def downgrade() -> None:
    for table, column in _columns():
        op.add_column(table, column)
    op.create_table(
        "player_id_overrides",
        sa.Column("uefa_player_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("fbref_id", sa.Text(), nullable=True),
        sa.Column("understat_id", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), server_default=sa.text("''::text"), nullable=False),
        sa.PrimaryKeyConstraint("uefa_player_id", name=op.f("player_id_overrides_pkey")),
    )
    op.create_table(
        "set_piece_roles",
        sa.Column("player_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("pen_rank", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("fk_rank", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("ck_rank", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("source", sa.Text(), server_default=sa.text("'manual'::text"), nullable=False),
        sa.Column("note", sa.Text(), server_default=sa.text("''::text"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["player_id"], ["players.uefa_player_id"], name="set_piece_roles_player_id_fkey"
        ),
        sa.PrimaryKeyConstraint("player_id", name=op.f("set_piece_roles_pkey")),
    )
