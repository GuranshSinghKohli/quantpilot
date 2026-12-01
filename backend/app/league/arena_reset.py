"""Reset replay_t1 arena books back to starting cash.

Positions and cash are only the current book. A fill does not keep the book
from before that session, so one date cannot be restored on its own. The reset
clears one experiment's replay_t1 cycles, the orders and fills those
cycles wrote, system stop-loss orders on those books, the positions, and the
equity snapshots, then sets that experiment's cash back to starting cash.
Another experiment's books stay.

Bars, daily closes, splits, news, impact events, and the graph stay.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.league.arena_day import ARENA_LEAGUE, arena_database, require_experiment_id
from app.league.config import LeagueSettings
from app.league.models import (
    Agent,
    AgentCycle,
    EquitySnapshot,
    Fill,
    League,
    Order,
    Portfolio,
    Position,
    Rationale,
)

def _reason(experiment_id: str) -> str:
    return (
        f"This resets experiment {experiment_id} only. Portfolios store only the "
        "current cash and positions, so one session cannot be restored. Cash goes "
        "back to starting cash."
    )


@dataclass(frozen=True)
class ArenaResetPlan:
    cycles: int
    rationales: int
    orders: int
    fills: int
    snapshots: int
    positions: int
    cash_resets: int
    cycle_ids: tuple
    order_ids: tuple
    rationale_ids: tuple
    portfolio_ids: tuple
    scope: str = "legacy"
    reason: str = ""


def reset_database_name(url: str) -> str:
    """Dev quantpilot only. A dry run of the arena may use the test database; this may not."""
    return arena_database(url, dry_run=False)


def plan_arena_reset(session: Session, experiment_id: str) -> ArenaResetPlan:
    """Count the rows a confirm would delete for one experiment. This does not write."""
    experiment_id = require_experiment_id(experiment_id)
    league = session.scalar(select(League).where(League.name == ARENA_LEAGUE))
    if league is None:
        return _empty(experiment_id)
    agents = session.scalars(
        select(Agent).where(
            Agent.league_id == league.id,
            Agent.experiment_id == experiment_id,
        )
    ).all()
    agent_ids = [agent.id for agent in agents]
    if not agent_ids:
        return _empty(experiment_id)
    portfolios = session.scalars(
        select(Portfolio).where(
            Portfolio.agent_id.in_(agent_ids),
            Portfolio.kind == "actual",
        )
    ).all()
    portfolio_ids = tuple(portfolio.id for portfolio in portfolios)
    cycles = session.scalars(
        select(AgentCycle).where(
            AgentCycle.agent_id.in_(agent_ids),
            AgentCycle.experiment_id == experiment_id,
            AgentCycle.run_mode == "replay_t1",
        )
    ).all()
    cycle_ids = tuple(cycle.id for cycle in cycles)
    order_ids: set = set()
    if cycle_ids:
        for order_id in session.scalars(select(Order.id).where(Order.cycle_id.in_(cycle_ids))):
            order_ids.add(order_id)
    if portfolio_ids:
        system_orders = session.execute(
            select(Order.id, Order.rationale_id)
            .join(Rationale, Rationale.id == Order.rationale_id)
            .where(
                Order.portfolio_id.in_(portfolio_ids),
                Order.cycle_id.is_(None),
                Rationale.system.is_(True),
            )
        ).all()
        for order_id, _rationale_id in system_orders:
            order_ids.add(order_id)
    rationale_ids: set = set()
    if cycle_ids:
        for rationale_id in session.scalars(
            select(Rationale.id).where(Rationale.cycle_id.in_(cycle_ids))
        ):
            rationale_ids.add(rationale_id)
    if order_ids:
        for rationale_id in session.scalars(
            select(Order.rationale_id).where(
                Order.id.in_(tuple(order_ids)),
                Order.rationale_id.is_not(None),
            )
        ):
            rationale_ids.add(rationale_id)
    fill_count = 0
    if order_ids:
        fill_count = len(
            session.scalars(select(Fill.id).where(Fill.order_id.in_(tuple(order_ids)))).all()
        )
    snapshot_count = 0
    position_count = 0
    if portfolio_ids:
        snapshot_count = len(
            session.scalars(
                select(EquitySnapshot.portfolio_id).where(
                    EquitySnapshot.portfolio_id.in_(portfolio_ids)
                )
            ).all()
        )
        position_count = len(
            session.scalars(
                select(Position.ticker).where(Position.portfolio_id.in_(portfolio_ids))
            ).all()
        )
    return ArenaResetPlan(
        cycles=len(cycle_ids),
        rationales=len(rationale_ids),
        orders=len(order_ids),
        fills=fill_count,
        snapshots=snapshot_count,
        positions=position_count,
        cash_resets=len(portfolio_ids),
        cycle_ids=cycle_ids,
        order_ids=tuple(order_ids),
        rationale_ids=tuple(rationale_ids),
        portfolio_ids=portfolio_ids,
        scope=experiment_id,
        reason=_reason(experiment_id),
    )


def apply_arena_reset(session: Session, plan: ArenaResetPlan) -> None:
    """Delete the planned rows and set arena cash back to starting cash. The caller commits."""
    if plan.order_ids:
        session.execute(delete(Fill).where(Fill.order_id.in_(plan.order_ids)))
        session.execute(delete(Order).where(Order.id.in_(plan.order_ids)))
    if plan.rationale_ids:
        session.execute(delete(Rationale).where(Rationale.id.in_(plan.rationale_ids)))
    if plan.cycle_ids:
        session.execute(delete(AgentCycle).where(AgentCycle.id.in_(plan.cycle_ids)))
    if plan.portfolio_ids:
        session.execute(
            delete(EquitySnapshot).where(EquitySnapshot.portfolio_id.in_(plan.portfolio_ids))
        )
        session.execute(delete(Position).where(Position.portfolio_id.in_(plan.portfolio_ids)))
        session.execute(
            update(Portfolio)
            .where(Portfolio.id.in_(plan.portfolio_ids))
            .values(cash=_starting_cash())
        )
    session.flush()


def render_reset_plan(plan: ArenaResetPlan, *, day: date, database: str, dry_run: bool) -> str:
    lines = [
        f"reset_arena_day {day.isoformat()} experiment={plan.scope} database={database} dry_run={str(dry_run).lower()}",
        f"scope {plan.scope}",
        f"reason {plan.reason}",
        f"cycles {plan.cycles}",
        f"rationales {plan.rationales}",
        f"orders {plan.orders}",
        f"fills {plan.fills}",
        f"snapshots {plan.snapshots}",
        f"positions {plan.positions}",
        f"cash_resets {plan.cash_resets}",
        "kept bars daily_closes splits news impact_events graph",
    ]
    return "\n".join(lines) + "\n"


def _empty(experiment_id: str) -> ArenaResetPlan:
    return ArenaResetPlan(
        0, 0, 0, 0, 0, 0, 0, (), (), (), (), scope=experiment_id, reason=_reason(experiment_id)
    )


def _starting_cash() -> Decimal:
    return LeagueSettings().STARTING_CASH
