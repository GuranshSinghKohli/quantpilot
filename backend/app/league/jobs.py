"""Background jobs. Each one takes a lock whose TTL is shorter than its interval.

The caller passes ``now``. Nothing in this module reads the wall clock.
The fill loop and the stop-loss check run in the simulator process. The
reaper and the outbox republishers run in the scheduler. Fills do not stop
when ``LEAGUE_CYCLES_ENABLED`` is off.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Callable
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.league.config import LeagueSettings
from app.league.cycle import publish_unpublished_orders, reap_abandoned_cycles
from app.league.impact import republish_unpublished_impacts
from app.league.locks import JobLock, lock_token
from app.league.models import EquitySnapshot, ImpactEvent, Order, Portfolio, Position, Rationale
from app.league.repo.bars import latest_known_prices
from app.league.repo.orders import create_order
from app.league.sim.fills import Fill
from app.league.sim.process import process_order
from app.league.sim.risk import PortfolioSnapshot, PositionSnapshot, check_stop_losses
from app.pipeline.kafka.producer import OutboundMessage
from app.pipeline.metrics import Metrics

REAPER_TTL = timedelta(seconds=50)
OUTBOX_TTL = timedelta(seconds=25)
FILL_TTL = timedelta(seconds=10)
STOP_TTL = timedelta(seconds=60)
SNAPSHOT_TTL = timedelta(seconds=60)
BOARD_TTL = timedelta(seconds=60)


def run_locked(lock: JobLock, name: str, ttl: timedelta, now: datetime, body: Callable[[], int]) -> int:
    token = lock_token()
    if not lock.acquire(name, token, ttl, now):
        return 0
    try:
        return body()
    finally:
        lock.release(name, token)


def reap(session: Session, lock: JobLock, now: datetime) -> int:
    return run_locked(
        lock, "reaper", REAPER_TTL, now, lambda: reap_abandoned_cycles(session, now)
    )


def republish_orders(session: Session, lock: JobLock, now: datetime, publish: Callable[[OutboundMessage], None]) -> int:
    return run_locked(
        lock,
        "orders-outbox",
        OUTBOX_TTL,
        now,
        lambda: publish_unpublished_orders(session, publish),
    )


def republish_impacts(session: Session, lock: JobLock, now: datetime, publish: Callable[[OutboundMessage], None]) -> int:
    return run_locked(
        lock,
        "impact-outbox",
        OUTBOX_TTL,
        now,
        lambda: republish_unpublished_impacts(session, publish),
    )


def fill_open_orders(session, lock: JobLock, now: datetime, clock, calendar, settings: LeagueSettings, metrics: Metrics | None = None) -> int:
    def body() -> int:
        orders = session.scalars(
            select(Order).where(Order.status.in_(("accepted", "queued"))).order_by(Order.game_time.asc())
        ).all()
        filled = 0
        for order in orders:
            started = order.game_time
            decision = process_order(session, order.id, clock, calendar, settings)
            session.commit()
            if isinstance(decision, Fill):
                filled += 1
                if metrics is not None:
                    metrics.observe(
                        "league_fill_latency_seconds",
                        (decision.bar_time - started).total_seconds(),
                    )
        return filled

    return run_locked(lock, "fills", FILL_TTL, now, body)


def system_sell_pending(session: Session, portfolio_id, ticker: str) -> bool:
    orders = session.scalars(
        select(Order).where(
            Order.portfolio_id == portfolio_id,
            Order.ticker == ticker,
            Order.side == "sell",
            Order.status.in_(("accepted", "queued")),
        )
    ).all()
    for order in orders:
        if order.rationale_id is None:
            continue
        rationale = session.get(Rationale, order.rationale_id)
        if rationale is not None and rationale.system:
            return True
    return False


def submit_stop_losses(session: Session, lock: JobLock, now: datetime, calendar, risk_level: str) -> int:
    """Insert stop-loss sells. A ticker that already has a pending system sell is skipped."""

    def body() -> int:
        if not calendar.is_open(now):
            return 0
        wrote = 0
        portfolios = session.scalars(select(Portfolio)).all()
        for portfolio in portfolios:
            positions = session.scalars(
                select(Position).where(Position.portfolio_id == portfolio.id)
            ).all()
            if not positions:
                continue
            snapshot = PortfolioSnapshot(
                cash=portfolio.cash,
                positions=tuple(
                    PositionSnapshot(row.ticker, row.qty, row.avg_cost) for row in positions
                ),
            )
            prices = latest_known_prices(session, [row.ticker for row in positions], now)
            for order in check_stop_losses(snapshot.positions, prices, risk_level):
                if system_sell_pending(session, portfolio.id, order.ticker):
                    continue
                rationale = Rationale(
                    cycle_id=None,
                    summary=order.summary or "Stop-loss",
                    confidence=Decimal("1.00"),
                    news_ids=[],
                    graph_path=[],
                    validated=True,
                    system=True,
                    grounding=False,
                )
                session.add(rationale)
                session.flush()
                create_order(
                    session,
                    portfolio_id=portfolio.id,
                    ticker=order.ticker,
                    side="sell",
                    source="agent",
                    status="accepted",
                    game_time=now,
                    qty=order.qty,
                    rationale_id=rationale.id,
                    cycle_id=None,
                )
                wrote += 1
        session.commit()
        return wrote

    return run_locked(lock, "stops", STOP_TTL, now, body)


def write_equity_snapshot(session: Session, lock: JobLock, now: datetime, calendar) -> int:
    """One row per portfolio at a session close, including an early close."""

    def body() -> int:
        local_day = now.astimezone(ZoneInfo("America/New_York")).date()
        bounds = calendar.session_bounds(local_day)
        if bounds is None or now < bounds[1]:
            return 0
        wrote = 0
        for portfolio in session.scalars(select(Portfolio)).all():
            positions = session.scalars(
                select(Position).where(Position.portfolio_id == portfolio.id)
            ).all()
            prices = latest_known_prices(session, [row.ticker for row in positions], now)
            equity = portfolio.cash
            for row in positions:
                if row.ticker not in prices:
                    continue
                equity += row.qty * prices[row.ticker]
            existing = session.get(EquitySnapshot, (portfolio.id, bounds[1]))
            if existing is not None:
                continue
            session.add(
                EquitySnapshot(
                    portfolio_id=portfolio.id,
                    t=bounds[1],
                    equity=equity,
                    cash=portfolio.cash,
                )
            )
            wrote += 1
        session.commit()
        return wrote

    return run_locked(lock, "equity", SNAPSHOT_TTL, now, body)


def rank_leaderboard(rows: list[tuple[str, Decimal, Decimal | None]]) -> list[str]:
    """Return names sorted by return, then Sharpe, then name. SPY is a row, not an agent."""

    def key(item: tuple[str, Decimal, Decimal | None]) -> tuple:
        name, ret, sharpe = item
        sharpe_key = -(sharpe if sharpe is not None else Decimal("-1000000"))
        return (-ret, sharpe_key, name)

    return [name for name, _ret, _sharpe in sorted(rows, key=key)]


def write_leaderboard(store: dict, rows: list[tuple[str, Decimal, Decimal | None]]) -> list[str]:
    ranked = rank_leaderboard(rows)
    store.clear()
    for index, name in enumerate(ranked):
        ret = next(item[1] for item in rows if item[0] == name)
        store[name] = (index, ret)
    return ranked


def set_outbox_gauges(session: Session, metrics: Metrics) -> None:
    orders = session.scalar(
        select(func.count())
        .select_from(Order)
        .where(
            Order.kafka_published.is_(False),
            Order.source == "agent",
            Order.status == "accepted",
        )
    )
    impacts = session.scalar(
        select(func.count()).select_from(ImpactEvent).where(ImpactEvent.kafka_published.is_(False))
    )
    metrics.set("league_unpublished_orders", int(orders or 0))
    metrics.set("league_unpublished_impact_events", int(impacts or 0))
