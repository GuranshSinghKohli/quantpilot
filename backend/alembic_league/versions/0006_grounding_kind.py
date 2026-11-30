"""Direct grounding and style drops.

``rationales.grounding_kind`` is ``direct`` when a grounded trade cites the
news ticker itself and stores an empty path, or ``path`` when it cites hops.
Ungrounded and system rows leave it null.

``agent_cycles.style_dropped`` is true when attempt 2 dropped every proposal
for a style rule and the cycle still completed with no order.

Downgrade removes direct rationales (the previous check rejects an empty
grounded path), then drops both columns and restores that check.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-30
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: Union[str, Sequence[str], None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "league"

_GRAPH_CHECK = (
    "system OR (grounding = false AND grounding_kind IS NULL)"
    " OR (grounding = true AND grounding_kind IS NOT NULL"
    " AND ((grounding_kind = 'direct' AND jsonb_array_length(graph_path) = 0)"
    " OR (grounding_kind = 'path' AND jsonb_array_length(graph_path) > 0)))"
)
_OLD_GRAPH_CHECK = "system OR grounding = false OR jsonb_array_length(graph_path) > 0"


def upgrade() -> None:
    op.add_column(
        "rationales",
        sa.Column("grounding_kind", sa.Text(), nullable=True),
        schema=SCHEMA,
    )
    op.execute(
        """
        UPDATE league.rationales
        SET grounding_kind = 'path'
        WHERE system = false
          AND grounding = true
          AND jsonb_typeof(graph_path) = 'array'
          AND jsonb_array_length(graph_path) > 0
        """
    )
    op.drop_constraint("ck_rationales_graph_or_system", "rationales", schema=SCHEMA, type_="check")
    op.create_check_constraint(
        "ck_rationales_graph_or_system",
        "rationales",
        _GRAPH_CHECK,
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_rationales_grounding_kind",
        "rationales",
        "grounding_kind IS NULL OR grounding_kind IN ('direct', 'path')",
        schema=SCHEMA,
    )
    op.add_column(
        "agent_cycles",
        sa.Column(
            "style_dropped",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM league.fills
        WHERE order_id IN (
            SELECT id FROM league.orders
            WHERE rationale_id IN (
                SELECT id FROM league.rationales WHERE grounding_kind = 'direct'
            )
        )
        """
    )
    op.execute(
        """
        DELETE FROM league.orders
        WHERE rationale_id IN (
            SELECT id FROM league.rationales WHERE grounding_kind = 'direct'
        )
        """
    )
    op.execute("DELETE FROM league.rationales WHERE grounding_kind = 'direct'")
    op.drop_constraint(
        "ck_rationales_grounding_kind", "rationales", schema=SCHEMA, type_="check"
    )
    op.drop_constraint(
        "ck_rationales_graph_or_system", "rationales", schema=SCHEMA, type_="check"
    )
    op.drop_column("rationales", "grounding_kind", schema=SCHEMA)
    op.drop_column("agent_cycles", "style_dropped", schema=SCHEMA)
    op.create_check_constraint(
        "ck_rationales_graph_or_system",
        "rationales",
        _OLD_GRAPH_CHECK,
        schema=SCHEMA,
    )
