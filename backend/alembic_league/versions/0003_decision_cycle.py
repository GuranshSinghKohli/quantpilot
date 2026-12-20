"""Decision-cycle claim, shadow yardstick, and the orders outbox.

``agent_cycles`` gains the prompt hash, the backtest cutoff flag, the
attempt-1 shadow results, the attempt count, the first-attempt reject
reasons, and the hold flag. A partial unique index on ``(agent_id, event_id)``
is the claim: a replayed event does not insert a second row. ``event_id``
null stays outside the index, so scheduled cycles are not part of this key.

``orders.kafka_published`` is the ``orders.proposed`` outbox flag. It starts
false. A successful publish sets it true. Downgrade drops the index, the
checks, and the columns. A stored hash does not survive the downgrade.

``status`` stays unconstrained. ``running`` is already a legal value, and
the replay writer uses ``finished``.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-28
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: Union[str, Sequence[str], None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "league"


def upgrade() -> None:
    op.add_column(
        "agent_cycles",
        sa.Column("prompt_version", sa.Text(), server_default=sa.text("''"), nullable=False),
        schema=SCHEMA,
    )
    op.add_column(
        "agent_cycles",
        sa.Column("cutoff_flag", sa.Text(), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "agent_cycles",
        sa.Column(
            "shadow_results",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "agent_cycles",
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        schema=SCHEMA,
    )
    op.add_column(
        "agent_cycles",
        sa.Column(
            "first_attempt_rejects",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "agent_cycles",
        sa.Column("is_hold", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_agent_cycles_attempts",
        "agent_cycles",
        "attempts >= 0 AND attempts <= 2",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_agent_cycles_cutoff_flag",
        "agent_cycles",
        "cutoff_flag IS NULL OR cutoff_flag IN "
        "('ok', 'window_before_cutoff', 'not_documented')",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_agent_cycles_shadow_results_array",
        "agent_cycles",
        "jsonb_typeof(shadow_results) = 'array'",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_agent_cycles_first_rejects_array",
        "agent_cycles",
        "jsonb_typeof(first_attempt_rejects) = 'array'",
        schema=SCHEMA,
    )
    op.create_index(
        "uq_agent_cycles_agent_event",
        "agent_cycles",
        ["agent_id", "event_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("event_id IS NOT NULL"),
    )
    op.add_column(
        "orders",
        sa.Column(
            "kafka_published",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("orders", "kafka_published", schema=SCHEMA)
    op.drop_index("uq_agent_cycles_agent_event", table_name="agent_cycles", schema=SCHEMA)
    op.drop_constraint(
        "ck_agent_cycles_first_rejects_array", "agent_cycles", schema=SCHEMA, type_="check"
    )
    op.drop_constraint(
        "ck_agent_cycles_shadow_results_array", "agent_cycles", schema=SCHEMA, type_="check"
    )
    op.drop_constraint(
        "ck_agent_cycles_cutoff_flag", "agent_cycles", schema=SCHEMA, type_="check"
    )
    op.drop_constraint(
        "ck_agent_cycles_attempts", "agent_cycles", schema=SCHEMA, type_="check"
    )
    op.drop_column("agent_cycles", "is_hold", schema=SCHEMA)
    op.drop_column("agent_cycles", "first_attempt_rejects", schema=SCHEMA)
    op.drop_column("agent_cycles", "attempts", schema=SCHEMA)
    op.drop_column("agent_cycles", "shadow_results", schema=SCHEMA)
    op.drop_column("agent_cycles", "cutoff_flag", schema=SCHEMA)
    op.drop_column("agent_cycles", "prompt_version", schema=SCHEMA)
