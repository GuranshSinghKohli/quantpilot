"""Apply a split to open positions once the execution session has opened.

Quantity is multiplied by ``split_to / split_from`` and rounded down to 6
decimal places. Average cost is multiplied by ``split_from / split_to`` and
rounded half-even to 4 decimal places. Cost basis is not recomputed. The
shares that rounding drops are credited as cash at the previous session's
close, restated on the new share basis (``close * split_from / split_to``),
and that cash is rounded down to 4 decimal places.

The job runs at the session open and not before it. A later session does not
apply a split that was missed: the shares trading then are already post-split.
A missing previous close is not invented, and that ticker is left for a later
call on the same session. ``league.applied_splits`` makes a second call a no-op,
including when nobody held the ticker.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_EVEN, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.league.models import AppliedSplit, DailyClose, Order, Portfolio, Position, Split
from app.league.repo.orders import set_order_status

_QTY = Decimal("0.000001")
_CASH = Decimal("0.0001")
_NY_DATES = 14


@dataclass(frozen=True)
class SplitAdjustment:
    qty: Decimal
    avg_cost: Decimal
    cost_basis: Decimal
    cash_credit: Decimal
    dropped_qty: Decimal
    adjusted_close: Decimal


def adjust_for_split(
    qty: Decimal,
    avg_cost: Decimal,
    cost_basis: Decimal,
    split_from: Decimal,
    split_to: Decimal,
    previous_close: Decimal,
) -> SplitAdjustment:
    """The new position and the cash paid for the dropped fraction."""
    if (
        not isinstance(qty, Decimal)
        or not isinstance(avg_cost, Decimal)
        or not isinstance(cost_basis, Decimal)
        or not isinstance(split_from, Decimal)
        or not isinstance(split_to, Decimal)
        or not isinstance(previous_close, Decimal)
    ):
        raise ValueError("split inputs must be Decimal")
    if qty <= 0 or split_from <= 0 or split_to <= 0 or previous_close <= 0 or avg_cost < 0:
        raise ValueError("split inputs must be positive")
    exact = qty * split_to / split_from
    new_qty = exact.quantize(_QTY, rounding=ROUND_DOWN)
    dropped = exact - new_qty
    adjusted = previous_close * split_from / split_to
    credit = (dropped * adjusted).quantize(_CASH, rounding=ROUND_FLOOR)
    new_avg = (avg_cost * split_from / split_to).quantize(_CASH, rounding=ROUND_HALF_EVEN)
    return SplitAdjustment(new_qty, new_avg, cost_basis, credit, dropped, adjusted)


def previous_session(calendar, day: date) -> date | None:
    """The session before ``day``. None when the loaded calendar has none."""
    cursor = day - timedelta(days=1)
    for _ in range(_NY_DATES):
        if calendar.session_bounds(cursor) is not None:
            return cursor
        cursor -= timedelta(days=1)
    return None


def apply_due_splits(session: Session, now: datetime, calendar) -> int:
    """Adjust every open position in a split whose session is underway.

    Returns the number of positions changed. A ticker with no position still
    records the application, so a purchase later that session is not resized.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    applied = 0
    rows = session.scalars(select(Split).order_by(Split.execution_date.asc(), Split.ticker.asc())).all()
    for split in rows:
        if _already(session, split.ticker, split.execution_date):
            continue
        bounds = calendar.session_bounds(split.execution_date)
        if bounds is None or now < bounds[0] or now >= bounds[1]:
            continue
        prior = previous_session(calendar, split.execution_date)
        close = None
        if prior is not None:
            close = session.scalar(
                select(DailyClose.c).where(
                    DailyClose.ticker == split.ticker,
                    DailyClose.session_date == prior,
                )
            )
        if close is None:
            continue
        try:
            applied += _apply_one(session, split, now, close)
            session.add(
                AppliedSplit(
                    ticker=split.ticker,
                    execution_date=split.execution_date,
                    applied_at=now,
                )
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
    return applied


def _already(session: Session, ticker: str, execution_date: date) -> bool:
    return (
        session.get(AppliedSplit, (ticker, execution_date)) is not None
    )


def _apply_one(session: Session, split: Split, now: datetime, previous_close: Decimal) -> int:
    positions = session.scalars(
        select(Position).where(Position.ticker == split.ticker).with_for_update()
    ).all()
    orders = session.scalars(
        select(Order)
        .where(
            Order.ticker == split.ticker,
            Order.qty.is_not(None),
            Order.status.in_(("accepted", "queued")),
        )
        .with_for_update()
    ).all()
    for order in orders:
        set_order_status(session, order.id, "cancelled", reject_reason="split")
    changed = 0
    for position in positions:
        portfolio = session.scalar(
            select(Portfolio).where(Portfolio.id == position.portfolio_id).with_for_update()
        )
        adjustment = adjust_for_split(
            position.qty,
            position.avg_cost,
            position.cost_basis,
            split.split_from,
            split.split_to,
            previous_close,
        )
        portfolio.cash = portfolio.cash + adjustment.cash_credit
        if adjustment.qty == 0:
            session.delete(position)
        else:
            position.qty = adjustment.qty
            position.avg_cost = adjustment.avg_cost
            position.updated_at = now
        changed += 1
    return changed
