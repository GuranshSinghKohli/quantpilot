"""Scope arena books by experiment.

``experiment_id`` labels one arena run. Existing rows become ``legacy``.
Agents are unique on ``(league_id, experiment_id, name)``. Two experiments
can use the same twin name and each keeps its own book.

Downgrade deletes every row whose experiment is not ``legacy`` before it
restores the old ``(league_id, name)`` unique constraint. A name shared by
two experiments cannot exist in the previous schema. ``legacy`` rows stay.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-01
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, Sequence[str], None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "league"
_CHECK = "experiment_id ~ '^[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?$'"
_TABLES = (
    "agents",
    "portfolios",
    "agent_cycles",
    "orders",
    "fills",
    "equity_snapshots",
)


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(
            table,
            sa.Column(
                "experiment_id",
                sa.Text(),
                server_default=sa.text("'legacy'"),
                nullable=False,
            ),
            schema=SCHEMA,
        )
        op.create_check_constraint(
            f"ck_{table}_experiment_id",
            table,
            _CHECK,
            schema=SCHEMA,
        )
    op.drop_constraint("uq_agents_league_name", "agents", schema=SCHEMA, type_="unique")
    op.create_unique_constraint(
        "uq_agents_league_experiment_name",
        "agents",
        ["league_id", "experiment_id", "name"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM league.fills
        WHERE experiment_id <> 'legacy'
           OR order_id IN (
                SELECT id FROM league.orders
                WHERE experiment_id <> 'legacy'
                   OR portfolio_id IN (
                        SELECT id FROM league.portfolios WHERE experiment_id <> 'legacy'
                   )
           );
        DELETE FROM league.orders
        WHERE experiment_id <> 'legacy'
           OR portfolio_id IN (
                SELECT id FROM league.portfolios WHERE experiment_id <> 'legacy'
           );
        DELETE FROM league.equity_snapshots
        WHERE experiment_id <> 'legacy'
           OR portfolio_id IN (
                SELECT id FROM league.portfolios WHERE experiment_id <> 'legacy'
           );
        DELETE FROM league.positions
        WHERE portfolio_id IN (
            SELECT id FROM league.portfolios WHERE experiment_id <> 'legacy'
        );
        DELETE FROM league.rationales
        WHERE cycle_id IN (
            SELECT id FROM league.agent_cycles WHERE experiment_id <> 'legacy'
        );
        DELETE FROM league.agent_cycles WHERE experiment_id <> 'legacy';
        DELETE FROM league.portfolios WHERE experiment_id <> 'legacy';
        DELETE FROM league.agent_config_history
        WHERE agent_id IN (
            SELECT id FROM league.agents WHERE experiment_id <> 'legacy'
        );
        DELETE FROM league.agents WHERE experiment_id <> 'legacy';
        """
    )
    op.drop_constraint(
        "uq_agents_league_experiment_name", "agents", schema=SCHEMA, type_="unique"
    )
    op.create_unique_constraint(
        "uq_agents_league_name",
        "agents",
        ["league_id", "name"],
        schema=SCHEMA,
    )
    for table in reversed(_TABLES):
        op.drop_constraint(
            f"ck_{table}_experiment_id", table, schema=SCHEMA, type_="check"
        )
        op.drop_column(table, "experiment_id", schema=SCHEMA)
