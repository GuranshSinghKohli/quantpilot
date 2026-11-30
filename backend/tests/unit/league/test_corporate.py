"""Split adjustments. Cash for the dropped fraction is rounded down."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_EVEN, ROUND_HALF_UP
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sqlalchemy import select

from app.league.corporate import adjust_for_split, apply_due_splits, previous_session
from app.league.models import AppliedSplit, DailyClose, Order, Portfolio, Position, Split
from app.league.repo.orders import create_order
from app.league.sim.risk import check_stop_losses
from app.league.sim.risk import PositionSnapshot
from app.league.sim.xnys import XNYSCalendar
from tests.unit.league.test_fills import league_session

_ = league_session
_NY = ZoneInfo("America/New_York")
CALENDAR = XNYSCalendar()
DAY = datetime(2026, 11, 20, 9, 30, tzinfo=_NY)


def _open() -> datetime:
    return CALENDAR.session_bounds(DAY.date())[0]


def _close() -> datetime:
    return CALENDAR.session_bounds(DAY.date())[1]


def _hold(session, portfolio_id, ticker, qty, avg, basis, cash) -> None:
    portfolio = session.get(Portfolio, portfolio_id)
    portfolio.cash = cash
    session.add(
        Position(
            portfolio_id=portfolio_id,
            ticker=ticker,
            qty=qty,
            avg_cost=avg,
            cost_basis=basis,
        )
    )
    prior = previous_session(CALENDAR, DAY.date())
    session.add(DailyClose(ticker=ticker, session_date=prior, c=avg if ticker == "QQA" else Decimal("123.4567"), feed="test"))
    session.add(
        Split(ticker=ticker, execution_date=DAY.date(), split_from=Decimal("1"), split_to=Decimal("4"))
    )
    session.flush()


def test_four_for_one_keeps_equity_and_a_second_apply_changes_nothing(league_session) -> None:
    session, seed, _engine = league_session
    _hold(session, seed.portfolio_id, "QQA", Decimal("10"), Decimal("100"), Decimal("1000"), Decimal("500"))
    session.add(
        create_order(
            session,
            portfolio_id=seed.portfolio_id,
            ticker="QQA",
            side="sell",
            source="player",
            status="accepted",
            game_time=_open(),
            qty=Decimal("2"),
        )
    )
    session.add(
        create_order(
            session,
            portfolio_id=seed.portfolio_id,
            ticker="QQA",
            side="buy",
            source="player",
            status="accepted",
            game_time=_open(),
            notional_usd=Decimal("25"),
        )
    )
    # The close stored above used avg as the price. Restate it at 100, which matches avg.
    before = Decimal("500") + Decimal("10") * Decimal("100")
    changed = apply_due_splits(session, _open(), CALENDAR)
    session.expire_all()
    position = session.get(Position, (seed.portfolio_id, "QQA"))
    portfolio = session.get(Portfolio, seed.portfolio_id)
    assert changed == 1
    assert position.qty == Decimal("40.000000")
    assert position.avg_cost == Decimal("25.0000")
    assert position.cost_basis == Decimal("1000.0000000000")
    assert portfolio.cash == Decimal("500.0000")
    after = portfolio.cash + position.qty * (Decimal("100") / Decimal("4"))
    assert after == before
    share = session.scalar(select(Order).where(Order.qty.is_not(None), Order.ticker == "QQA"))
    notion = session.scalar(select(Order).where(Order.notional_usd.is_not(None), Order.ticker == "QQA"))
    assert share.status == "cancelled"
    assert share.reject_reason == "split"
    assert notion.status == "accepted"
    mark = Decimal("24")
    stops = check_stop_losses(
        (PositionSnapshot("QQA", position.qty, position.avg_cost),),
        {"QQA": mark},
        "balanced",
    )
    assert stops == ()
    assert mark > position.avg_cost * Decimal("0.88")
    again = apply_due_splits(session, _open() + timedelta(minutes=5), CALENDAR)
    session.expire_all()
    assert again == 0
    assert session.get(Position, (seed.portfolio_id, "QQA")).qty == Decimal("40.000000")
    assert session.get(AppliedSplit, ("QQA", DAY.date())) is not None


def test_reverse_split_credits_the_floored_dust_and_a_zero_quantity_is_removed(league_session) -> None:
    session, seed, _engine = league_session
    portfolio = session.get(Portfolio, seed.portfolio_id)
    portfolio.cash = Decimal("100")
    prior = previous_session(CALENDAR, DAY.date())
    session.add(DailyClose(ticker="QQD", session_date=prior, c=Decimal("123.4567"), feed="test"))
    session.add(DailyClose(ticker="QQZ", session_date=prior, c=Decimal("100"), feed="test"))
    session.add(Split(ticker="QQD", execution_date=DAY.date(), split_from=Decimal("10"), split_to=Decimal("1")))
    session.add(Split(ticker="QQZ", execution_date=DAY.date(), split_from=Decimal("10"), split_to=Decimal("1")))
    session.add(
        Position(
            portfolio_id=seed.portfolio_id,
            ticker="QQD",
            qty=Decimal("1.000001"),
            avg_cost=Decimal("50"),
            cost_basis=Decimal("50"),
        )
    )
    session.add(
        Position(
            portfolio_id=seed.portfolio_id,
            ticker="QQZ",
            qty=Decimal("0.000001"),
            avg_cost=Decimal("100"),
            cost_basis=Decimal("0.0001"),
        )
    )
    session.flush()
    apply_due_splits(session, _open(), CALENDAR)
    session.expire_all()
    dust = session.get(Position, (seed.portfolio_id, "QQD"))
    assert dust.qty == Decimal("0.100000")
    assert dust.avg_cost == Decimal("500.0000")
    assert dust.cost_basis == Decimal("50.0000000000")
    assert session.get(Position, (seed.portfolio_id, "QQZ")) is None
    # 0.0000001 shares * 1234.567, floored to 4dp, plus 0.0001 for the vanished QQZ share.
    assert session.get(Portfolio, seed.portfolio_id).cash == Decimal("100.0002")


def test_no_position_records_the_split_and_does_not_resize_a_later_buy(league_session) -> None:
    session, seed, _engine = league_session
    prior = previous_session(CALENDAR, DAY.date())
    session.add(DailyClose(ticker="QQN", session_date=prior, c=Decimal("40"), feed="test"))
    session.add(Split(ticker="QQN", execution_date=DAY.date(), split_from=Decimal("1"), split_to=Decimal("4")))
    session.flush()
    cash = session.get(Portfolio, seed.portfolio_id).cash
    assert apply_due_splits(session, _open(), CALENDAR) == 0
    session.expire_all()
    assert session.get(Portfolio, seed.portfolio_id).cash == cash
    assert session.get(AppliedSplit, ("QQN", DAY.date())) is not None
    session.add(
        Position(
            portfolio_id=seed.portfolio_id,
            ticker="QQN",
            qty=Decimal("8"),
            avg_cost=Decimal("10"),
            cost_basis=Decimal("80"),
        )
    )
    session.flush()
    assert apply_due_splits(session, _open() + timedelta(minutes=1), CALENDAR) == 0
    session.expire_all()
    assert session.get(Position, (seed.portfolio_id, "QQN")).qty == Decimal("8.000000")


def test_a_split_before_the_open_or_without_a_close_is_not_applied(league_session) -> None:
    session, seed, _engine = league_session
    prior = previous_session(CALENDAR, DAY.date())
    session.add(DailyClose(ticker="QQE", session_date=prior, c=Decimal("80"), feed="test"))
    session.add(Split(ticker="QQE", execution_date=DAY.date(), split_from=Decimal("1"), split_to=Decimal("2")))
    session.add(Split(ticker="QQM", execution_date=DAY.date(), split_from=Decimal("1"), split_to=Decimal("2")))
    session.add(
        Position(
            portfolio_id=seed.portfolio_id,
            ticker="QQE",
            qty=Decimal("4"),
            avg_cost=Decimal("80"),
            cost_basis=Decimal("320"),
        )
    )
    session.add(
        Position(
            portfolio_id=seed.portfolio_id,
            ticker="QQM",
            qty=Decimal("4"),
            avg_cost=Decimal("80"),
            cost_basis=Decimal("320"),
        )
    )
    session.flush()
    assert apply_due_splits(session, _open() - timedelta(seconds=1), CALENDAR) == 0
    assert session.get(AppliedSplit, ("QQE", DAY.date())) is None
    assert apply_due_splits(session, _close(), CALENDAR) == 0
    assert session.get(Position, (seed.portfolio_id, "QQE")).qty == Decimal("4.000000")
    assert apply_due_splits(session, _open(), CALENDAR) == 1
    session.expire_all()
    assert session.get(Position, (seed.portfolio_id, "QQE")).qty == Decimal("8.000000")
    assert session.get(Position, (seed.portfolio_id, "QQM")).qty == Decimal("4.000000")
    assert session.get(AppliedSplit, ("QQM", DAY.date())) is None


def test_three_for_two_avg_cost_is_half_even_at_four_dp(league_session) -> None:
    """15.000075 * 2 / 3 is 10.00005. Half-even at 4 dp keeps 10.0000. Half-up would be 10.0001.

    ``avg_cost`` is Numeric(14, 4), so the row cannot hold 15.000075. The
    stored split uses the 4 dp value the column kept, through the same function.
    """
    session, seed, _engine = league_session
    portfolio = session.get(Portfolio, seed.portfolio_id)
    portfolio.cash = Decimal("500")
    avg = Decimal("15.000075")
    basis = Decimal("30.0002")
    exact = avg * Decimal("2") / Decimal("3")
    assert exact == Decimal("10.00005")
    assert exact.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) == Decimal("10.0001")
    assert exact.quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN) == Decimal("10.0000")
    adjustment = adjust_for_split(
        Decimal("2"), avg, basis, Decimal("2"), Decimal("3"), Decimal("30")
    )
    assert adjustment.avg_cost == Decimal("10.0000")
    assert adjustment.qty == Decimal("3.000000")
    assert adjustment.cost_basis == basis
    session.add(
        Position(
            portfolio_id=seed.portfolio_id,
            ticker="QQ3",
            qty=Decimal("2"),
            avg_cost=avg,
            cost_basis=basis,
        )
    )
    prior = previous_session(CALENDAR, DAY.date())
    session.add(DailyClose(ticker="QQ3", session_date=prior, c=Decimal("30"), feed="test"))
    session.add(
        Split(
            ticker="QQ3",
            execution_date=DAY.date(),
            split_from=Decimal("2"),
            split_to=Decimal("3"),
        )
    )
    session.flush()
    session.expire_all()
    held = session.get(Position, (seed.portfolio_id, "QQ3"))
    assert held.avg_cost == Decimal("15.0001")
    from_column = adjust_for_split(
        held.qty, held.avg_cost, held.cost_basis, Decimal("2"), Decimal("3"), Decimal("30")
    )
    assert from_column.avg_cost == Decimal("10.0001")
    assert apply_due_splits(session, _open(), CALENDAR) == 1
    session.expire_all()
    stored = session.get(Position, (seed.portfolio_id, "QQ3"))
    assert stored.qty == Decimal("3.000000")
    assert stored.avg_cost == from_column.avg_cost
    assert stored.cost_basis == basis


@given(
    st.decimals(min_value=Decimal("0.000001"), max_value=Decimal("1000"), places=6, allow_nan=False, allow_infinity=False),
    st.decimals(min_value=Decimal("0.0001"), max_value=Decimal("500"), places=4, allow_nan=False, allow_infinity=False),
    st.decimals(min_value=Decimal("0.0001"), max_value=Decimal("500"), places=4, allow_nan=False, allow_infinity=False),
    st.integers(min_value=1, max_value=12),
    st.integers(min_value=1, max_value=12),
)
@settings(max_examples=20)
def test_split_cash_never_increases_marked_equity(qty, avg, close, split_from, split_to) -> None:
    basis = Decimal("10")
    cash = Decimal("1000")
    adjustment = adjust_for_split(
        qty, avg, basis, Decimal(split_from), Decimal(split_to), close
    )
    before = cash + qty * close
    after = cash + adjustment.cash_credit + adjustment.qty * adjustment.adjusted_close
    assert adjustment.cost_basis == basis
    assert adjustment.qty <= qty * Decimal(split_to) / Decimal(split_from)
    assert after <= before
    assert before - after < Decimal("0.0001")
