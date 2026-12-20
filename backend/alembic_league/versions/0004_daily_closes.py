"""Daily closes, split events, and the scheduled-cycle claim.

``daily_closes`` stores unadjusted session closes. Style returns read it.
Minute bars stay the fill and mark source. ``splits`` stores one ratio per
ticker and execution date. ``split_status`` is ``complete`` or ``ambiguous``.
A missing status means the split history is unknown.

``agent_cycles.slot_key`` is the scheduled claim. The partial unique index
covers rows where ``slot_key`` is set. Event rows keep ``event_id`` and leave
``slot_key`` null. A row cannot carry both.

Downgrade drops the index, the check, the column, and the three tables.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-28
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: Union[str, Sequence[str], None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "league"


def upgrade() -> None:
    op.create_table(
        "daily_closes",
        sa.Column("ticker", sa.Text(), nullable=False),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("c", sa.Numeric(14, 4), nullable=False),
        sa.Column("feed", sa.Text(), nullable=False),
        sa.CheckConstraint("c > 0", name="ck_daily_closes_close_positive"),
        sa.CheckConstraint("char_length(ticker) > 0", name="ck_daily_closes_ticker"),
        sa.CheckConstraint("char_length(feed) > 0", name="ck_daily_closes_feed"),
        sa.PrimaryKeyConstraint("ticker", "session_date"),
        schema=SCHEMA,
    )
    op.create_table(
        "splits",
        sa.Column("ticker", sa.Text(), nullable=False),
        sa.Column("execution_date", sa.Date(), nullable=False),
        sa.Column("split_from", sa.Numeric(20, 8), nullable=False),
        sa.Column("split_to", sa.Numeric(20, 8), nullable=False),
        sa.CheckConstraint("split_from > 0", name="ck_splits_from_positive"),
        sa.CheckConstraint("split_to > 0", name="ck_splits_to_positive"),
        sa.CheckConstraint("char_length(ticker) > 0", name="ck_splits_ticker"),
        sa.PrimaryKeyConstraint("ticker", "execution_date"),
        schema=SCHEMA,
    )
    op.create_table(
        "split_status",
        sa.Column("ticker", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "status IN ('complete', 'ambiguous')",
            name="ck_split_status_value",
        ),
        sa.CheckConstraint("char_length(ticker) > 0", name="ck_split_status_ticker"),
        sa.PrimaryKeyConstraint("ticker"),
        schema=SCHEMA,
    )
    op.add_column(
        "agent_cycles",
        sa.Column("slot_key", sa.Text(), nullable=True),
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_agent_cycles_slot_key",
        "agent_cycles",
        "slot_key IS NULL OR (event_id IS NULL AND char_length(slot_key) > 0)",
        schema=SCHEMA,
    )
    op.create_index(
        "uq_agent_cycles_agent_slot",
        "agent_cycles",
        ["agent_id", "slot_key"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("slot_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_agent_cycles_agent_slot", table_name="agent_cycles", schema=SCHEMA)
    op.drop_constraint("ck_agent_cycles_slot_key", "agent_cycles", schema=SCHEMA, type_="check")
    op.drop_column("agent_cycles", "slot_key", schema=SCHEMA)
    op.drop_table("split_status", schema=SCHEMA)
    op.drop_table("splits", schema=SCHEMA)
    op.drop_table("daily_closes", schema=SCHEMA)
