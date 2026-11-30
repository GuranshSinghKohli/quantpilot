"""T+1 replay. The fake client is the only market source."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from app.league.config import LeagueSettings
from app.league.cycle import _check_run_mode
from app.league.locks import MemoryLock
from app.league.market.refresh import refresh_market
from app.league.models import AgentCycle, AppliedSplit, Bar, DailyClose, EquitySnapshot, Fill, Order, Position, Split
from app.league.replay_t1 import ReplayNotReady, cycle_moments, replay_ready, run_replay_t1
from app.league.replay_t1 import _ensure_bars
from app.league.sim.clock import ManualClock
from app.league.sim.process import process_order
from app.league.sim.xnys import XNYSCalendar
from tests.unit.league.test_cycle import (
    Script,
    VisibleNews,
    _candidates,
    _desk,
    _proposal,
    _result,
    _session,
    _shadow_linked,
    _validate,
)
from tests.unit.league.test_fills import _order, league_session

_NY = ZoneInfo("America/New_York")
CALENDAR = XNYSCalendar()
ROOT = Path(__file__).resolve().parents[4]


def _millis(moment: datetime) -> int:
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    return int((moment.astimezone(timezone.utc) - epoch).total_seconds() * 1000)


def _bar(moment: datetime, price: str) -> dict:
    return {"o": price, "h": price, "l": price, "c": price, "v": 1000, "t": _millis(moment)}


class _Market:
    def __init__(self, *, fail: set[str] | None = None, splits: list | None = None) -> None:
        self.fail = fail or set()
        self.splits = [] if splits is None else splits
        self.calls: list[tuple[str, str]] = []

    def get_json(self, target, params=None, *, operation):
        self.calls.append((operation, target))
        if operation == "league.grouped_daily":
            return {"status": "OK", "adjusted": False, "results": [{"T": "QQA", "c": 110}, {"T": "QQB", "c": 50}]}, {}
        if operation == "league.splits":
            return {"status": "OK", "results": self.splits}, {}
        ticker = target.split("/")[4]
        if ticker in self.fail:
            raise RuntimeError("minute fetch failed")
        if ticker == "QQC":
            moment = datetime(2026, 11, 20, 14, 31, tzinfo=_NY)
            return {"status": "OK", "adjusted": False, "ticker": ticker, "results": [_bar(moment, "10")]}, {}
        moment = datetime(2026, 11, 20, 9, 35, tzinfo=_NY)
        price = "25" if ticker == "QQA" else "50"
        return {"status": "OK", "adjusted": False, "ticker": ticker, "results": [_bar(moment, price)]}, {}


def _counts(session, agent_id, portfolio_id) -> tuple:
    bars = session.scalar(
        select(func.count()).select_from(Bar).where(Bar.ticker.in_(("QQA", "QQB", "QQC")))
    )
    cycles = session.scalar(
        select(func.count()).select_from(AgentCycle).where(AgentCycle.agent_id == agent_id)
    )
    orders = session.scalar(
        select(func.count()).select_from(Order).where(Order.portfolio_id == portfolio_id)
    )
    snaps = session.scalar(
        select(func.count()).select_from(EquitySnapshot).where(EquitySnapshot.portfolio_id == portfolio_id)
    )
    return int(cycles or 0), int(orders or 0), int(bars or 0), int(snaps or 0)


def test_replay_waits_until_00_30_and_an_early_close_drops_15_30() -> None:
    early = datetime(2026, 11, 21, 0, 29, tzinfo=_NY)
    ready = datetime(2026, 11, 21, 0, 30, tzinfo=_NY)
    assert replay_ready(early) is False
    assert replay_ready(ready) is True
    client = _Market()
    with pytest.raises(ReplayNotReady):
        run_replay_t1(
            None,
            now=early,
            calendar=CALENDAR,
            market=client,
            universe=None,
            agents=(),
            portfolio_ids=(),
            base_url="https://api.massive.com",
        )
    assert client.calls == []
    early_close = cycle_moments(CALENDAR, date(2026, 11, 27), [])
    keys = [item[2] for item in early_close if item[1] == "slot"]
    assert keys == ["2026-11-27/10:00", "2026-11-27/12:30"]
    regular = [item[2] for item in cycle_moments(CALENDAR, date(2026, 11, 20), []) if item[1] == "slot"]
    assert regular == ["2026-11-20/10:00", "2026-11-20/12:30", "2026-11-20/15:30"]
    with pytest.raises(ValueError, match="run_mode"):
        _check_run_mode("paper")


def test_replay_walks_the_session_once_and_fetches_a_proposed_ticker() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven")
        bag["tickers"].extend(["QQA", "QQB", "QQC"])
        session.add(
            Position(
                portfolio_id=built["portfolio"].id,
                ticker="QQA",
                qty=Decimal("10"),
                avg_cost=Decimal("100"),
                cost_basis=Decimal("1000"),
            )
        )
        session.add(
            DailyClose(ticker="QQA", session_date=date(2026, 11, 19), c=Decimal("100"), feed="test")
        )
        session.commit()
        news = (
            VisibleNews(
                built["news_id"],
                built["event"].published_at,
                "QQB",
                ("QQA",),
                "desk note",
            ),
        )
        script = Script([_result([]), _result([]), _result([_proposal("QQC", news=(built["news_id"],))]), _result([])])
        client = _Market(
            splits=[
                {
                    "ticker": "QQA",
                    "execution_date": "2026-11-20",
                    "split_from": 1,
                    "split_to": 4,
                }
            ]
        )
        desk = LeagueSettings(SLIPPAGE_BPS=0, SPLIT_LOOKBACK_DAYS=1, SPLIT_LOOKAHEAD_DAYS=30)
        kwargs = dict(
            client=script,
            interest={"QQA", "QQB", "QQC"},
            validate=_validate,
            shadow=_shadow_linked,
            candidates=_candidates,
            news=news,
        )
        report = run_replay_t1(
            session,
            now=datetime(2026, 11, 21, 0, 30, tzinfo=_NY),
            calendar=CALENDAR,
            market=client,
            universe=built["universe"],
            agents=(built["agent"],),
            portfolio_ids=(built["portfolio"].id,),
            base_url="https://api.massive.com",
            settings=desk,
            **kwargs,
        )
        session.expire_all()
        assert report.session_date == date(2026, 11, 20)
        assert report.close_calls == 1
        assert report.news_requests == 0
        assert report.split_calls == 1
        assert report.minute_requests == 2
        cycles = session.scalars(select(AgentCycle).where(AgentCycle.agent_id == built["agent"].id)).all()
        assert report.on_demand_requests == 1
        assert len(cycles) == 4
        assert {row.run_mode for row in cycles} == {"replay_t1"}
        position = session.get(Position, (built["portfolio"].id, "QQA"))
        assert position.qty == Decimal("40.000000")
        assert position.avg_cost == Decimal("25.0000")
        assert position.cost_basis == Decimal("1000.0000000000")
        assert session.get(AppliedSplit, ("QQA", date(2026, 11, 20))) is not None
        order = session.scalar(
            select(Order).where(Order.portfolio_id == built["portfolio"].id, Order.ticker == "QQC")
        )
        assert order.status == "filled"
        fill = session.scalar(select(Fill).where(Fill.order_id == order.id))
        assert fill.bar_time.astimezone(_NY) == datetime(2026, 11, 20, 14, 31, tzinfo=_NY)
        assert session.scalar(
            select(func.count()).select_from(Order).where(
                Order.portfolio_id == built["portfolio"].id, Order.side == "sell"
            )
        ) == 0
        first = _counts(session, built["agent"].id, built["portfolio"].id)
        calls = len(script.calls)
        minute_calls = sum(1 for operation, _target in client.calls if operation == "aggs")
        run_replay_t1(
            session,
            now=datetime(2026, 11, 21, 0, 31, tzinfo=_NY),
            calendar=CALENDAR,
            market=client,
            universe=built["universe"],
            agents=(built["agent"],),
            portfolio_ids=(built["portfolio"].id,),
            base_url="https://api.massive.com",
            settings=desk,
            **kwargs,
        )
        session.expire_all()
        assert _counts(session, built["agent"].id, built["portfolio"].id) == first
        assert len(script.calls) == calls
        assert sum(1 for operation, _target in client.calls if operation == "aggs") == minute_calls


def test_a_failed_minute_fetch_expires_under_the_existing_timeout(league_session) -> None:
    session, seed, _engine = league_session
    accepted = datetime(2026, 11, 20, 10, 0, tzinfo=_NY)
    order = _order(session, seed.portfolio_id, ticker="QQC", game_time=accepted)
    client = _Market(fail={"QQC"})
    assert _ensure_bars(session, client, ("QQC",), date(2026, 11, 20), CALENDAR, "https://api.massive.com") == 0
    clock = ManualClock(accepted + timedelta(minutes=31))
    decision = process_order(session, order.id, clock, CALENDAR, LeagueSettings(FILL_TIMEOUT_MINUTES=30))
    session.commit()
    assert decision.reason == "timeout"
    assert session.get(Order, order.id).status == "expired"


def test_refresh_keeps_requesting_splits_and_skips_a_stored_close(league_session) -> None:
    session, _seed, _engine = league_session
    session.add(DailyClose(ticker="QQA", session_date=date(2026, 11, 20), c=Decimal("10"), feed="test"))
    session.commit()
    client = _Market()
    as_of = datetime(2026, 11, 21, 0, 30, tzinfo=_NY)
    desk = LeagueSettings(SPLIT_LOOKBACK_DAYS=7, SPLIT_LOOKAHEAD_DAYS=30)
    first = refresh_market(
        session, client, ("QQA",), as_of, CALENDAR, base_url="https://api.massive.com", settings=desk
    )
    assert date(2026, 11, 20) not in first.close_dates
    assert first.split_calls == 1
    client.splits = [
        {"ticker": "QQA", "execution_date": "2026-11-25", "split_from": 1, "split_to": 4}
    ]
    second = refresh_market(
        session, client, ("QQA",), as_of, CALENDAR, base_url="https://api.massive.com", settings=desk
    )
    assert second.close_calls == 0
    assert second.split_calls == 1
    stored = session.get(Split, ("QQA", date(2026, 11, 25)))
    assert stored is not None
    assert stored.split_to == Decimal("4")
    split_calls = [target for operation, target in client.calls if operation == "league.splits"]
    assert len(split_calls) == 2
    text = (ROOT / "scripts" / "backfill_daily_closes.py").read_text(encoding="utf-8")
    assert "splits_are_loaded" not in text
    assert "fetch_splits" in text
    # The lock wrapper returns an empty report when the lock is already held.
    from app.league.jobs import refresh_closes_and_splits

    lock = MemoryLock()
    assert lock.acquire("market-refresh", "held", timedelta(minutes=15), as_of) is True
    blocked = refresh_closes_and_splits(
        session,
        lock,
        as_of,
        client,
        ("QQA",),
        CALENDAR,
        base_url="https://api.massive.com",
        settings=desk,
    )
    assert blocked.close_calls == 0
    assert blocked.split_calls == 0
