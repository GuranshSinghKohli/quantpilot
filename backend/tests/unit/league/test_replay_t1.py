"""T+1 replay. The fake client is the only market source."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from app.league.arena_day import render_day_report
from app.league.config import LeagueSettings
from app.league.cycle import _check_run_mode
from app.league.locks import MemoryLock
from app.league.market.refresh import MarketDataUnavailable, refresh_market
from app.league.models import AgentCycle, AppliedSplit, Bar, DailyClose, EquitySnapshot, Fill, Order, Position, Split
from app.league.replay_t1 import ReplayNotReady, cycle_moments, replay_ready, run_replay_t1
from app.league.replay_t1 import _ensure_bars
from app.pipeline.sources.http import PermanentSourceError, SourceFailure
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
    assert _ensure_bars(
        session,
        client,
        ("QQC",),
        date(2026, 11, 20),
        CALENDAR,
        "https://api.massive.com",
        datetime(2026, 11, 21, 0, 31, tzinfo=_NY),
    ) == 0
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
    assert blocked.skipped_not_available == 0


def _early_data(message: str = "HTTP 403: today's data before end of day") -> PermanentSourceError:
    return PermanentSourceError(SourceFailure.AUTH, message, provider="massive", status=403)


class _Grouped:
    """Records grouped calls. ``refuse`` maps a session date inside the path to an exception."""

    def __init__(
        self,
        refuse: dict[str, BaseException] | None = None,
        bodies: dict[str, dict] | None = None,
    ) -> None:
        self.refuse = {} if refuse is None else refuse
        self.bodies = {} if bodies is None else bodies
        self.calls: list[tuple[str, str]] = []

    def get_json(self, target, params=None, *, operation):
        del params
        self.calls.append((operation, str(target)))
        if operation == "league.grouped_daily":
            for day, exc in self.refuse.items():
                if day in str(target):
                    raise exc
            for day, body in self.bodies.items():
                if day in str(target):
                    return body, {}
            return {"status": "OK", "adjusted": False, "results": []}, {}
        if operation == "league.splits":
            return {"status": "OK", "results": []}, {}
        return {"status": "OK", "adjusted": False, "results": []}, {}


def _grouped(calls: list[tuple[str, str]]) -> list[str]:
    return [target for operation, target in calls if operation == "league.grouped_daily"]


def _replay(session, bag, now, client, *, on):
    built = _desk(session, bag, grounding=False, style="news_driven")
    bag["tickers"].extend(["QQA", "QQB", "QQC"])
    script = Script([_result([]), _result([])])
    report = run_replay_t1(
        session,
        now=now,
        calendar=CALENDAR,
        market=client,
        universe=built["universe"],
        agents=(built["agent"],),
        portfolio_ids=(built["portfolio"].id,),
        base_url="https://api.massive.com",
        settings=LeagueSettings(SLIPPAGE_BPS=0, SPLIT_LOOKBACK_DAYS=7),
        on=on,
        client=script,
        interest={"QQA", "QQB", "QQC"},
        validate=_validate,
        shadow=_shadow_linked,
        candidates=_candidates,
        news=(),
    )
    return built, report


def test_eod_available_is_the_only_request_gate() -> None:
    daily = (ROOT / "backend/app/league/market/daily_closes.py").read_text(encoding="utf-8")
    refresh = (ROOT / "backend/app/league/market/refresh.py").read_text(encoding="utf-8")
    replay = (ROOT / "backend/app/league/replay_t1.py").read_text(encoding="utf-8")
    closes = (ROOT / "scripts/backfill_daily_closes.py").read_text(encoding="utf-8")
    bars = (ROOT / "scripts/backfill_bars.py").read_text(encoding="utf-8")
    arena = (ROOT / "scripts/run_arena_day.py").read_text(encoding="utf-8")
    assert daily.count("def eod_available") == 1
    assert "def ready_sessions" in daily
    assert "eod_available" in daily.split("def ready_sessions", 1)[1]
    assert "eod_available" in refresh
    assert "REPLAY_START_HOUR_ET" not in refresh
    assert "eod_available" in replay
    body = replay.split("def session_ready", 1)[1].split("\ndef ", 1)[0]
    assert "eod_available" in body
    assert "REPLAY_START" not in body
    assert "eod_available" in closes
    assert "ready_sessions" in closes
    assert "eod_available" in bars
    assert "ready_sessions" in arena


def test_minute_bars_are_not_requested_before_00_30_the_next_day() -> None:
    client = _Market()
    assert (
        _ensure_bars(
            None,
            client,
            ("QQA",),
            date(2026, 11, 30),
            CALENDAR,
            "https://api.massive.com",
            datetime(2026, 11, 30, 18, 6, tzinfo=_NY),
        )
        == 0
    )
    assert client.calls == []


def test_at_18_06_et_the_refresh_skips_today_and_an_earlier_replay_runs() -> None:
    with _session() as (session, _factory, bag):
        client = _Grouped()
        _built, report = _replay(
            session,
            bag,
            datetime(2026, 11, 30, 18, 6, tzinfo=_NY),
            client,
            on=date(2026, 11, 27),
        )
        grouped = _grouped(client.calls)
        assert grouped
        assert all("2026-11-30" not in target for target in grouped)
        assert any("2026-11-27" in target for target in grouped)
        assert report.session_date == date(2026, 11, 27)
        assert report.cycles == 2
        assert report.skipped_not_available == 0


def test_at_00_31_et_the_next_day_the_refresh_requests_the_session(league_session) -> None:
    session, _seed, _engine = league_session
    client = _Grouped()
    report = refresh_market(
        session,
        client,
        ("QQA",),
        datetime(2026, 12, 1, 0, 31, tzinfo=_NY),
        CALENDAR,
        base_url="https://api.massive.com",
        settings=LeagueSettings(SPLIT_LOOKBACK_DAYS=7),
    )
    assert any("2026-11-30" in target for target in _grouped(client.calls))
    assert date(2026, 11, 30) in report.close_dates
    assert report.skipped_not_available == 0


def test_a_403_on_an_optional_date_is_skipped_and_reported() -> None:
    with _session() as (session, _factory, bag):
        client = _Grouped(refuse={"2026-11-30": _early_data()})
        built, report = _replay(
            session,
            bag,
            datetime(2026, 12, 1, 0, 31, tzinfo=_NY),
            client,
            on=date(2026, 11, 27),
        )
        assert any("2026-11-30" in target for target in _grouped(client.calls))
        assert report.skipped_not_available == 1
        assert report.session_date == date(2026, 11, 27)
        assert report.cycles == 2
        opened, closed = CALENDAR.session_bounds(date(2026, 11, 27))
        text = render_day_report(
            session,
            [(built["agent"], built["portfolio"])],
            session_date=date(2026, 11, 27),
            opened=opened,
            closed=closed,
            replay=report,
            wall_seconds=0.1,
            roster="free",
            dry_run=True,
            database="quantpilot_test",
        )
        assert "skipped_not_available 1" in text


def test_a_403_on_the_replay_session_stops_the_run() -> None:
    with _session() as (session, _factory, bag):
        client = _Grouped(refuse={"2026-11-27": _early_data()})
        with pytest.raises(MarketDataUnavailable, match="2026-11-27") as raised:
            _replay(
                session,
                bag,
                datetime(2026, 11, 30, 18, 6, tzinfo=_NY),
                client,
                on=date(2026, 11, 27),
            )
        assert "style-window" in str(raised.value)
        assert "end of day" in str(raised.value)


def test_a_403_on_a_style_window_close_stops_the_run() -> None:
    with _session() as (session, _factory, bag):
        client = _Grouped(refuse={"2026-11-25": _early_data()})
        with pytest.raises(MarketDataUnavailable, match="2026-11-25") as raised:
            _replay(
                session,
                bag,
                datetime(2026, 11, 30, 18, 6, tzinfo=_NY),
                client,
                on=date(2026, 11, 27),
            )
        assert "required" in str(raised.value)


def test_a_non_early_error_on_an_optional_date_is_not_skipped() -> None:
    with _session() as (session, _factory, bag):
        client = _Grouped(refuse={"2026-11-30": RuntimeError("provider down")})
        with pytest.raises(RuntimeError, match="provider down"):
            _replay(
                session,
                bag,
                datetime(2026, 12, 1, 0, 31, tzinfo=_NY),
                client,
                on=date(2026, 11, 27),
            )


def test_a_401_on_an_optional_date_is_not_skipped(league_session) -> None:
    session, _seed, _engine = league_session
    client = _Grouped(
        refuse={
            "2026-11-30": PermanentSourceError(
                SourceFailure.AUTH, "HTTP 401: unauthorized", provider="massive", status=401
            )
        }
    )
    from app.league.replay_t1 import required_close_dates

    with pytest.raises(PermanentSourceError, match="401"):
        refresh_market(
            session,
            client,
            ("QQA",),
            datetime(2026, 12, 1, 0, 31, tzinfo=_NY),
            CALENDAR,
            base_url="https://api.massive.com",
            settings=LeagueSettings(SPLIT_LOOKBACK_DAYS=7),
            required=required_close_dates(CALENDAR, date(2026, 11, 27)),
        )


def _delayed_body() -> dict:
    return {
        "status": "DELAYED",
        "request_id": "req-9",
        "apiKey": "do-not-print",
        "adjusted": False,
        "results": [{"T": "QQA", "c": 10}],
    }


def test_an_optional_non_ok_status_is_skipped_and_the_replay_continues() -> None:
    with _session() as (session, _factory, bag):
        client = _Grouped(bodies={"2026-11-30": _delayed_body()})
        built, report = _replay(
            session,
            bag,
            datetime(2026, 12, 1, 0, 31, tzinfo=_NY),
            client,
            on=date(2026, 11, 27),
        )
        assert report.skipped_not_available == 1
        assert report.skipped == ((date(2026, 11, 30), "DELAYED"),)
        assert report.cycles == 2
        stored = session.scalar(
            select(DailyClose).where(
                DailyClose.ticker == "QQA",
                DailyClose.session_date == date(2026, 11, 30),
            )
        )
        assert stored is None
        opened, closed = CALENDAR.session_bounds(date(2026, 11, 27))
        text = render_day_report(
            session,
            [(built["agent"], built["portfolio"])],
            session_date=date(2026, 11, 27),
            opened=opened,
            closed=closed,
            replay=report,
            wall_seconds=0.1,
            roster="free",
            dry_run=True,
            database="quantpilot_test",
        )
        assert "skipped_not_available 1" in text
        assert "2026-11-30 DELAYED" in text
        assert "do-not-print" not in text


def test_a_required_non_ok_status_stops_the_run_and_names_the_status() -> None:
    with _session() as (session, _factory, bag):
        client = _Grouped(bodies={"2026-11-27": _delayed_body()})
        with pytest.raises(MarketDataUnavailable, match="2026-11-27") as raised:
            _replay(
                session,
                bag,
                datetime(2026, 11, 30, 18, 6, tzinfo=_NY),
                client,
                on=date(2026, 11, 27),
            )
        message = str(raised.value)
        assert "DELAYED" in message
        assert "req-9" in message
        assert "do-not-print" not in message
        stored = session.scalar(
            select(DailyClose).where(
                DailyClose.ticker == "QQA",
                DailyClose.session_date == date(2026, 11, 27),
            )
        )
        assert stored is None


def test_a_stopped_run_does_not_start_another_cycle() -> None:
    from app.league.llm import RunSpend
    from app.league.replay_t1 import _run_moment

    spend = RunSpend(Decimal("0.50"))
    spend.stopped = True

    class Boom:
        def generate_structured(self, **kwargs):
            raise AssertionError("model call")

    ran = _run_moment(
        None,
        kind="slot",
        payload="2026-11-27/10:00",
        game_time=datetime(2026, 11, 27, 15, 0, tzinfo=_NY),
        agents=(object(), object()),
        portfolio_ids=(object(), object()),
        universe=None,
        interest=None,
        cycle_kwargs={"client": Boom()},
        settings=LeagueSettings(),
        calendar=None,
        run_spend=spend,
    )
    assert ran == 0
