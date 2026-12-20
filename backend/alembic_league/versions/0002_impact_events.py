"""Impact events, and a real cost status on agent cycles.

``league.impact_events`` stores one publication-time score per news id.
``agent_cycles.cost_usd`` is null when the cost was not measured.
``cost_status`` is ``reported``, ``priced``, or ``unknown``, and unknown is
the only status that pairs with a null amount. Rows left by revision 0001
at the default ``cost_usd`` of 0 become unknown/null, because that 0 was the
column default and not a measured cost. A non-zero amount is kept and marked
``priced``. Downgrade writes 0 back into a null cost, because 0001 cannot
store the distinction.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-28
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: Union[str, Sequence[str], None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "league"


def upgrade() -> None:
    op.create_table(
        "impact_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("news_article_id", sa.Text(), nullable=False),
        sa.Column("root_ticker", sa.Text(), nullable=False),
        sa.Column("score", sa.Numeric(precision=4, scale=3), nullable=False),
        sa.Column("affected", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "kafka_published",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "jsonb_typeof(affected) = 'array'",
            name="ck_impact_events_affected_array",
        ),
        sa.CheckConstraint(
            "char_length(news_article_id) > 0",
            name="ck_impact_events_news_article_id_present",
        ),
        sa.CheckConstraint(
            "char_length(root_ticker) > 0",
            name="ck_impact_events_root_ticker_present",
        ),
        sa.CheckConstraint("score >= 0 AND score <= 1", name="ck_impact_events_score"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("news_article_id", name="uq_impact_events_news_article_id"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_impact_events_root_published",
        "impact_events",
        ["root_ticker", "published_at"],
        unique=False,
        schema=SCHEMA,
    )
    op.add_column(
        "agent_cycles",
        sa.Column("cost_status", sa.Text(), nullable=True),
        schema=SCHEMA,
    )
    op.execute("ALTER TABLE league.agent_cycles ALTER COLUMN cost_usd DROP DEFAULT")
    op.execute("ALTER TABLE league.agent_cycles ALTER COLUMN cost_usd DROP NOT NULL")
    op.execute(
        """
        UPDATE league.agent_cycles
        SET cost_usd = NULL, cost_status = 'unknown'
        WHERE cost_usd = 0
        """
    )
    op.execute(
        """
        UPDATE league.agent_cycles
        SET cost_status = 'priced'
        WHERE cost_usd IS NOT NULL AND cost_status IS NULL
        """
    )
    op.alter_column(
        "agent_cycles",
        "cost_status",
        nullable=False,
        server_default=sa.text("'unknown'"),
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_agent_cycles_cost_status",
        "agent_cycles",
        "cost_status IN ('reported', 'priced', 'unknown')",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_agent_cycles_cost_known",
        "agent_cycles",
        "(cost_status = 'unknown' AND cost_usd IS NULL)"
        " OR (cost_status IN ('reported', 'priced') AND cost_usd IS NOT NULL)",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_agent_cycles_cost_nonnegative",
        "agent_cycles",
        "cost_usd IS NULL OR cost_usd >= 0",
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_agent_cycles_cost_nonnegative", "agent_cycles", schema=SCHEMA, type_="check"
    )
    op.drop_constraint(
        "ck_agent_cycles_cost_known", "agent_cycles", schema=SCHEMA, type_="check"
    )
    op.drop_constraint(
        "ck_agent_cycles_cost_status", "agent_cycles", schema=SCHEMA, type_="check"
    )
    op.execute("ALTER TABLE league.agent_cycles ALTER COLUMN cost_status DROP DEFAULT")
    op.execute(
        """
        UPDATE league.agent_cycles
        SET cost_usd = 0
        WHERE cost_usd IS NULL
        """
    )
    op.execute("ALTER TABLE league.agent_cycles ALTER COLUMN cost_usd SET DEFAULT 0")
    op.execute("ALTER TABLE league.agent_cycles ALTER COLUMN cost_usd SET NOT NULL")
    op.drop_column("agent_cycles", "cost_status", schema=SCHEMA)
    op.drop_index(
        "ix_impact_events_root_published", table_name="impact_events", schema=SCHEMA
    )
    op.drop_table("impact_events", schema=SCHEMA)
