"""Applied splits, and the cycle run mode.

``applied_splits`` records that a split's positions were adjusted. The job
reads it and does not adjust the same ticker and execution date again.

``agent_cycles.run_mode`` is ``live`` or ``replay_t1``. Existing rows become
``live``. Look-ahead stays on the cycle's game time either way.

Downgrade drops the table, the check, and the column.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-29
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, Sequence[str], None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "league"


def upgrade() -> None:
    op.create_table(
        "applied_splits",
        sa.Column("ticker", sa.Text(), nullable=False),
        sa.Column("execution_date", sa.Date(), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("char_length(ticker) > 0", name="ck_applied_splits_ticker"),
        sa.PrimaryKeyConstraint("ticker", "execution_date"),
        schema=SCHEMA,
    )
    op.add_column(
        "agent_cycles",
        sa.Column(
            "run_mode",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'live'"),
        ),
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_agent_cycles_run_mode",
        "agent_cycles",
        "run_mode IN ('live', 'replay_t1')",
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_constraint("ck_agent_cycles_run_mode", "agent_cycles", schema=SCHEMA, type_="check")
    op.drop_column("agent_cycles", "run_mode", schema=SCHEMA)
    op.drop_table("applied_splits", schema=SCHEMA)
