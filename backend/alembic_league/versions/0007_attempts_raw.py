"""Raw model output on each decision-cycle attempt.

``agent_cycles.attempts_raw`` is a JSON array. Each element is one attempt:
the raw model text, truncated by the cycle writer, and which size fields
were normalized. Downgrade drops the check and the column. Stored text does
not survive the downgrade.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-30
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: Union[str, Sequence[str], None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "league"


def upgrade() -> None:
    op.add_column(
        "agent_cycles",
        sa.Column(
            "attempts_raw",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_agent_cycles_attempts_raw_array",
        "agent_cycles",
        "jsonb_typeof(attempts_raw) = 'array'",
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_agent_cycles_attempts_raw_array",
        "agent_cycles",
        schema=SCHEMA,
        type_="check",
    )
    op.drop_column("agent_cycles", "attempts_raw", schema=SCHEMA)
