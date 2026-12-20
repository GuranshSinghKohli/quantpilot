"""Week 3: evaluation slots, no_news holds, experiment capacity, history window,
lab metrics view, paired bootstrap, and the batch runner.

No Massive or model call: every market and model client here is a fake.
Database tests use quantpilot_test only.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from hypothesis import given, settings as hyp_settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text
from sqlalchemy.orm import sessionmaker

from app.graph.errors import GraphUnavailable
from app.league.arena_batch import (
    BATCH_MAX_USD,
    DayResult,
    batch_sessions,
    is_finished,
    report_path,
    run_batch,
    write_report,
)
from app.league.arena_day import ARENA_LEAGUE, ensure_roster
from app.league.config import LeagueSettings
from app.league.cycle import SLOT_EVENT_LIMIT, load_slot_events, run_slot_cycle
from app.league.lab_metrics import (
    CAVEATS,
    HEADLINE,
    TwinDay,
    block_bootstrap,
    load_twin_days,
    pair_days,
    rate,
    render_summary,
)
from app.league.llm import RunSpend
from app.league.market.daily_closes import plan_backfill, sessions_before
from app.league.models import (
    Agent,
    AgentCycle,
    EquitySnapshot,
    ImpactEvent,
    League,
    LeagueMember,
    Order,
    Portfolio,
)
from app.league.replay_t1 import (
    cycle_moments,
    eval_slots,
    mode_line,
    required_close_dates,
    run_replay_t1,
)
from app.league.roster import CLOUD_ROSTER_PATH, load_roster
from app.league.schedule import EVAL_SLOT_TIMES, SLOT_TIMES, slot_key_at
from app.league.sim.xnys import XNYSCalendar
from tests.unit.league.test_cycle import (
    WHEN,
    Script,
    _bars,
    _candidates,
    _desk,
    _proposal,
    _result,
    _session,
    _shadow_linked,
    _validate,
)
from tests.unit.league.test_fills import league_session
from tests.unit.league.test_league_migration import _config, _engine, _restored_schema, _url

_ = league_session
_NY = ZoneInfo("America/New_York")
_UTC = timezone.utc
CALENDAR = XNYSCalendar()
ROOT = Path(__file__).resolve().parents[4]
SLOT_MARKER = "slot_events (top impact since the previous slot):\n"


def _et(day: date, hour: int, minute: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=_NY)


def _slot_block(user: str):
    if SLOT_MARKER not in user:
        return None
    return json.loads(user.split(SLOT_MARKER, 1)[1].split("\n", 1)[0])


def _event(session, *, published: datetime, score: str, event_id: uuid.UUID | None = None, news: str | None = None):
    row = ImpactEvent(
        id=event_id or uuid.uuid4(),
        news_article_id=news or f"w3-{uuid.uuid4()}",
        root_ticker="QQB",
        score=Decimal(score),
        affected=[{"ticker": "QQA", "path_id": "p", "hops": 1}],
        published_at=published,
        created_at=published,
    )
    session.add(row)
    session.flush()
    return row


# --- 3. Evaluation slots -----------------------------------------------------


class _FakeCalendar:
    """One session with a chosen close; is_open uses [open, close)."""

    def __init__(self, day: date, close: datetime) -> None:
        self.day = day
        self.open = _et(day, 9, 30)
        self.close = close

    def session_bounds(self, day: date):
        return (self.open, self.close) if day == self.day else None

    def is_open(self, when: datetime) -> bool:
        return self.open <= when < self.close


def test_eval_slots_are_five_and_chain_the_previous_slot() -> None:
    day = date(2026, 11, 20)
    slots = eval_slots(CALENDAR, day)
    assert [key for _when, key, _after in slots] == [
        "2026-11-20/10:00",
        "2026-11-20/11:15",
        "2026-11-20/12:30",
        "2026-11-20/14:15",
        "2026-11-20/15:30",
    ]
    opened, _closed = CALENDAR.session_bounds(day)
    assert slots[0][2] == opened
    for previous, current in zip(slots, slots[1:]):
        assert current[2] == previous[0]
    assert len(EVAL_SLOT_TIMES) == 5
    assert SLOT_TIMES == tuple(t for t in SLOT_TIMES)
    assert len(SLOT_TIMES) == 3


def test_eval_slots_drop_at_or_after_an_early_close() -> None:
    early = [key for _w, key, _a in eval_slots(CALENDAR, date(2026, 11, 27))]
    assert early == ["2026-11-27/10:00", "2026-11-27/11:15", "2026-11-27/12:30"]
    day = date(2026, 1, 6)
    at_close = _FakeCalendar(day, _et(day, 14, 15))
    keys = [key for _w, key, _a in eval_slots(at_close, day)]
    assert keys == ["2026-01-06/10:00", "2026-01-06/11:15", "2026-01-06/12:30"]
    assert eval_slots(CALENDAR, date(2026, 11, 26)) == []


def test_eval_schedule_has_no_event_moments_and_game_keeps_them() -> None:
    day = date(2026, 11, 20)
    event = SimpleNamespace(published_at=_et(day, 14, 30))
    eval_kinds = {kind for _w, kind, _p in cycle_moments(CALENDAR, day, [event], "eval")}
    game_kinds = [kind for _w, kind, _p in cycle_moments(CALENDAR, day, [event], "game")]
    assert eval_kinds == {"eval_slot"}
    assert "event" in game_kinds
    assert [kind for kind in game_kinds if kind == "slot"] == ["slot", "slot", "slot"]
    with pytest.raises(ValueError, match="schedule"):
        cycle_moments(CALENDAR, day, [], "nightly")


def test_live_slot_keys_ignore_the_eval_only_times() -> None:
    day = date(2026, 11, 20)
    assert slot_key_at(CALENDAR, _et(day, 11, 15)) is None
    assert slot_key_at(CALENDAR, _et(day, 11, 15), EVAL_SLOT_TIMES) == "2026-11-20/11:15"


def test_slot_events_window_bounds_rank_and_limit(league_session) -> None:
    session, _seed, _engine = league_session
    day = date(2026, 11, 18)
    after = _et(day, 10, 0)
    game = _et(day, 11, 15)
    _event(session, published=_et(day, 11, 16), score="0.990")  # after game_time
    _event(session, published=_et(day, 9, 59), score="0.990")  # before the previous slot
    _event(session, published=after, score="0.980")  # at the previous slot: excluded
    at_game = _event(session, published=game, score="0.950")  # at game_time: included
    late_tie = _event(session, published=_et(day, 10, 30), score="0.700")
    early_tie = _event(session, published=_et(day, 10, 20), score="0.700")
    high_id = uuid.UUID("ffffffff-0000-0000-0000-000000000002")
    low_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    same_high = _event(session, published=_et(day, 10, 40), score="0.600", event_id=high_id)
    same_low = _event(session, published=_et(day, 10, 40), score="0.600", event_id=low_id)
    _event(session, published=_et(day, 10, 50), score="0.100")
    found = load_slot_events(session, after=after, game_time=game)
    assert len(found) == SLOT_EVENT_LIMIT == 5
    assert [item.event_id for item in found] == [
        str(at_game.id),
        str(early_tie.id),
        str(late_tie.id),
        str(same_low.id),
        str(same_high.id),
    ]
    for item in found:
        assert after < item.news.published_at <= game
    with pytest.raises(ValueError):
        load_slot_events(session, after=after.replace(tzinfo=None), game_time=game)


# --- 0. no_news hold ----------------------------------------------------------


def _twin(session, bag, built, *, grounding: bool, name: str):
    first = built["agent"]
    agent = Agent(
        player_id=first.player_id,
        league_id=first.league_id,
        name=name,
        risk_level="balanced",
        style=first.style,
        llm_model=first.llm_model,
        grounding_enabled=grounding,
        interests=list(first.interests),
        mode="autopilot",
        config_version=1,
    )
    session.add(agent)
    session.flush()
    book = Portfolio(
        agent_id=agent.id,
        season_id=built["portfolio"].season_id,
        kind="actual",
        cash=Decimal("1000.0000"),
    )
    session.add(book)
    session.flush()
    bag["agents"].append(agent.id)
    bag["portfolios"].append(book.id)
    session.commit()
    return agent, book


def _slot(session, built, agent, book, client, *, game_time, key, **extra):
    return run_slot_cycle(
        session,
        agent=agent,
        portfolio_id=book.id,
        slot_key=key,
        game_time=game_time,
        mode="live",
        universe=built["universe"],
        client=client,
        interest={"QQA", "QQB", "QQC"},
        validate=_validate,
        shadow=_shadow_linked,
        candidates=_candidates,
        run_mode="replay_t1",
        **extra,
    )


def test_no_news_eval_slot_is_a_hold_without_a_model_call_for_both_twins() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=True)
        other, other_book = _twin(session, bag, built, grounding=False, name="no-news-ungrounded")
        quiet = datetime(2026, 11, 10, 15, 0, tzinfo=_UTC)
        script = Script([])
        rows = []
        for agent, book in ((built["agent"], built["portfolio"]), (other, other_book)):
            rows.append(
                _slot(session, built, agent, book, script, game_time=quiet, key="2026-11-10/10:00", slot_events=())
            )
        assert script.calls == []
        for row in rows:
            assert row.status == "completed"
            assert row.error == "no_news"
            assert row.is_hold is True
            assert row.attempts == 0
            assert row.tokens_in == 0
            assert row.shadow_results == []
            assert row.first_attempt_rejects == []
        assert session.scalar(
            select(func.count()).select_from(Order).where(Order.cycle_id.in_([row.id for row in rows]))
        ) == 0


def test_empty_eval_slot_is_no_news_for_both_twins_before_any_graph_call() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=True)
        other, other_book = _twin(session, bag, built, grounding=False, name="empty-slot-ungrounded")
        quiet = datetime(2026, 11, 10, 15, 0, tzinfo=_UTC)
        script = Script([])
        graph_calls: list[str] = []

        def cypher(*_args, **_kwargs):
            graph_calls.append("cypher")
            raise GraphUnavailable("graph down")

        def candidates(*_args, **_kwargs):
            graph_calls.append("candidates")
            raise GraphUnavailable("graph down")

        rows = []
        for graph_down in (False, True):
            for agent, book in ((built["agent"], built["portfolio"]), (other, other_book)):
                rows.append(
                    run_slot_cycle(
                        session,
                        agent=agent,
                        portfolio_id=book.id,
                        slot_key=f"2026-11-10/10:00/{graph_down}",
                        game_time=quiet,
                        mode="live",
                        universe=built["universe"],
                        client=script,
                        graph_down=graph_down,
                        cypher=cypher,
                        candidates=candidates,
                        run_mode="replay_t1",
                        slot_events=(),
                    )
                )
        assert graph_calls == []
        assert script.calls == []
        assert [(row.status, row.error, row.is_hold, row.attempts) for row in rows] == [
            ("completed", "no_news", True, 0)
        ] * 4


def test_live_slot_without_news_still_calls_the_model() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        quiet = datetime(2026, 11, 10, 15, 0, tzinfo=_UTC)
        script = Script([_result([])])
        row = _slot(
            session, built, built["agent"], built["portfolio"], script, game_time=quiet, key="2026-11-10/10:00"
        )
        assert len(script.calls) == 1
        assert row.error is None
        assert row.is_hold is True
        assert row.attempts == 1
        assert _slot_block(script.calls[0]["user"]) is None


def test_window_event_is_in_the_prompt_and_citable_and_identical_for_twins() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        other, other_book = _twin(session, bag, built, grounding=True, name="window-grounded")
        _bars(session, "QQA")
        bag["tickers"].append("QQA")
        session.commit()
        window = load_slot_events(session, after=WHEN - timedelta(hours=2), game_time=WHEN)
        assert [item.news.news_id for item in window] == [built["news_id"]]
        buy = _proposal("QQA", news=(built["news_id"],))
        script = Script([_result([buy]), _result([])])
        row = _slot(
            session,
            built,
            built["agent"],
            built["portfolio"],
            script,
            game_time=WHEN,
            key="2026-11-20/15:30",
            news=(),
            slot_events=window,
        )
        twin = _slot(
            session, built, other, other_book, script, game_time=WHEN, key="2026-11-20/15:30", news=(), slot_events=window
        )
        assert row.first_attempt_rejects == []
        assert row.status == "completed"
        assert session.scalar(select(Order).where(Order.cycle_id == row.id)) is not None
        first, second = (_slot_block(call["user"]) for call in script.calls)
        assert first == second
        assert first[0]["news_id"] == built["news_id"]
        assert first[0]["impact_score"] == "0.800"
        fenced = script.calls[0]["user"].split("NEWS_DATA_BEGIN", 1)[1].split("NEWS_DATA_END", 1)[0]
        assert SLOT_MARKER in fenced
        assert twin.error is None


def test_without_the_window_the_same_citation_is_news_not_provided() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        _bars(session, "QQA")
        bag["tickers"].append("QQA")
        session.commit()
        buy = _proposal("QQA", news=(built["news_id"],))
        script = Script([_result([buy]), _result([buy])])
        row = _slot(
            session, built, built["agent"], built["portfolio"], script, game_time=WHEN, key="2026-11-20/15:30", news=()
        )
        assert [item["reason"] for item in row.first_attempt_rejects] == ["news_not_provided"]


def test_eval_replay_runs_five_slots_and_no_event_cycle() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        bag["tickers"].extend(["QQA", "QQB", "QQC"])
        script = Script([_result([])])
        report = run_replay_t1(
            session,
            now=datetime(2026, 11, 21, 0, 30, tzinfo=_NY),
            calendar=CALENDAR,
            market=None,
            universe=built["universe"],
            agents=(built["agent"],),
            portfolio_ids=(built["portfolio"].id,),
            base_url="https://api.massive.com",
            settings=LeagueSettings(SLIPPAGE_BPS=0),
            on=date(2026, 11, 20),
            fetch=False,
            schedule="eval",
            client=script,
            interest={"QQA", "QQB", "QQC"},
            validate=_validate,
            shadow=_shadow_linked,
            candidates=_candidates,
        )
        cycles = session.scalars(
            select(AgentCycle).where(AgentCycle.agent_id == built["agent"].id).order_by(AgentCycle.started_at)
        ).all()
        assert report.cycles == 5
        assert {row.trigger for row in cycles} == {"scheduled"}
        assert [row.slot_key for row in cycles] == [
            "2026-11-20/10:00",
            "2026-11-20/11:15",
            "2026-11-20/12:30",
            "2026-11-20/14:15",
            "2026-11-20/15:30",
        ]
        # The only event is published at 14:30 ET. Before it, no prompt holds news,
        # so 10:00..14:15 are no_news holds and only 15:30 calls the model.
        assert [row.error for row in cycles] == ["no_news"] * 4 + [None]
        assert [row.attempts for row in cycles] == [0, 0, 0, 0, 1]
        assert len(script.calls) == 1
        block = _slot_block(script.calls[0]["user"])
        assert [item["news_id"] for item in block] == [built["news_id"]]
        with pytest.raises(ValueError, match="schedule"):
            run_replay_t1(
                session,
                now=datetime(2026, 11, 21, 0, 30, tzinfo=_NY),
                calendar=CALENDAR,
                market=None,
                universe=built["universe"],
                agents=(),
                portfolio_ids=(),
                base_url="https://api.massive.com",
                on=date(2026, 11, 20),
                fetch=False,
                schedule="hourly",
            )


# --- 1. Experiments do not count against max_members -------------------------


def test_six_experiments_coexist_and_books_are_not_members(league_session) -> None:
    session, _seed, _engine = league_session
    rows = load_roster(ROOT / CLOUD_ROSTER_PATH)
    assert len(rows) == 12
    now = datetime(2026, 12, 11, 16, 0, tzinfo=_UTC)
    existing = session.scalar(select(League).where(League.name == ARENA_LEAGUE))
    before = 0
    if existing is not None:
        before = session.scalar(
            select(func.count()).select_from(LeagueMember).where(LeagueMember.league_id == existing.id)
        )
    books = []
    for index in range(6):
        books.extend(
            ensure_roster(
                session, rows, now=now, starting_cash=Decimal("1000.0000"), experiment_id=f"cap-test-{index}"
            )
        )
    league = session.scalar(select(League).where(League.name == ARENA_LEAGUE))
    members = session.scalar(
        select(func.count()).select_from(LeagueMember).where(LeagueMember.league_id == league.id)
    )
    assert len(books) == 72
    assert len({portfolio.id for _agent, portfolio in books}) == 72
    assert len({agent.experiment_id for agent, _portfolio in books}) == 6
    assert members - before <= 1
    assert members <= league.max_members
    assert len(books) > league.max_members


# --- 2. History window ---------------------------------------------------------


def test_sixty_sessions_before_the_first_replay_day_cover_ret_20d() -> None:
    now = datetime(2026, 12, 11, 12, 0, tzinfo=_UTC)
    found = sessions_before(CALENDAR, date(2026, 10, 16), 60, now)
    assert len(found) == 60
    assert list(found) == sorted(found)
    assert found[-1] == date(2026, 10, 15)
    assert all(CALENDAR.session_bounds(day) is not None for day in found)
    assert all(day < date(2026, 10, 16) for day in found)
    needed = required_close_dates(CALENDAR, date(2026, 10, 16)) - {date(2026, 10, 16)}
    assert needed <= set(found)


def test_sessions_before_keeps_the_eod_gate_and_rejects_bad_input() -> None:
    evening = datetime(2026, 10, 15, 20, 0, tzinfo=_NY)
    found = sessions_before(CALENDAR, date(2026, 10, 16), 3, evening)
    assert date(2026, 10, 15) not in found
    assert found[-1] == date(2026, 10, 14)
    with pytest.raises(ValueError):
        sessions_before(CALENDAR, date(2026, 10, 16), 0, evening)
    with pytest.raises(ValueError):
        sessions_before(CALENDAR, date(2026, 10, 16), 3, evening.replace(tzinfo=None))


def _load_script(name: str):
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _History:
    def __init__(self, ticker: str) -> None:
        self.ticker = ticker
        self.calls: list[str] = []
        self.closed = False

    def get_json(self, target, params=None, *, operation):
        del params
        self.calls.append(operation)
        if operation == "league.grouped_daily":
            return {"status": "OK", "adjusted": False, "results": [{"T": self.ticker, "c": 100}]}, {}
        return {"status": "OK", "results": []}, {}

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def test_db_session():
    url = _url()
    engine = _engine(url)
    command.upgrade(_config(url), "head")
    connection = engine.connect()
    outer = connection.begin()
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    try:
        yield url, factory
    finally:
        outer.rollback()
        connection.close()
        engine.dispose()


def test_backfill_before_is_resumable_and_prints_the_request_count(test_db_session, monkeypatch, capsys) -> None:
    url, factory = test_db_session
    module = _load_script("backfill_daily_closes")
    ticker = module.resolve_tickers((), "config/universe.csv")[0]
    client = _History(ticker)
    settings = SimpleNamespace(DATABASE_URL=url, MARKET_BASE_URL="https://api.massive.com")
    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(module, "get_settings", lambda: settings)
    monkeypatch.setattr(module, "SessionLocal", factory)
    monkeypatch.setattr(module, "build_massive_client", lambda _s: client)
    argv = ["--before", "2025-03-20", "--sessions", "3", "--as-of", "2026-12-11"]
    assert module.main(argv) == 0
    first = capsys.readouterr().out
    assert "sessions: 2025-03-17 .. 2025-03-19 (3)" in first
    assert "planned requests: 4 (grouped 3" in first
    assert "calls: 4 (grouped 3, splits 1)" in first
    assert client.calls.count("league.grouped_daily") == 3
    assert module.main(argv) == 0
    second = capsys.readouterr().out
    assert "planned requests: 1 (grouped 0" in second
    assert "2025-03-17 skipped" in second
    assert "calls: 1 (grouped 0, splits 1)" in second
    assert client.calls.count("league.grouped_daily") == 3
    assert client.calls.count("league.splits") == 2


def test_backfill_plan_makes_no_request(test_db_session, monkeypatch, capsys) -> None:
    url, factory = test_db_session
    module = _load_script("backfill_daily_closes")

    def explode(_settings):
        raise AssertionError("plan built a client")

    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(DATABASE_URL=url, MARKET_BASE_URL="https://api.massive.com"))
    monkeypatch.setattr(module, "SessionLocal", factory)
    monkeypatch.setattr(module, "build_massive_client", explode)
    code = module.main(["--before", "2025-03-20", "--sessions", "2", "--as-of", "2026-12-11", "--plan"])
    out = capsys.readouterr().out
    assert code == 0
    assert "planned requests: 3 (grouped 2" in out
    session = factory()
    assert plan_backfill(session, (date(2025, 3, 18), date(2025, 3, 19))).planned_requests == 3
    session.close()


def test_backfill_refuses_a_bad_before_date(monkeypatch, capsys) -> None:
    module = _load_script("backfill_daily_closes")

    def explode(*_args, **_kwargs):
        raise AssertionError("touched the database")

    monkeypatch.setattr(module, "get_settings", explode)
    assert module.main(["--before", "2025-13-01"]) == 2
    assert "before must be YYYY-MM-DD" in capsys.readouterr().err


# --- 7. Migration 0009 view ----------------------------------------------------


def _lab_agent(session, seed, *, name: str, grounded: bool, experiment: str, model: str = "openai/gpt-4o-mini"):
    template = session.scalar(select(Agent))
    agent = Agent(
        player_id=template.player_id,
        league_id=template.league_id,
        name=name,
        risk_level="balanced",
        style="momentum",
        llm_model=model,
        grounding_enabled=grounded,
        mode="autopilot",
        config_version=1,
        experiment_id=experiment,
    )
    session.add(agent)
    session.flush()
    book = Portfolio(
        agent_id=agent.id,
        season_id=session.get(Portfolio, seed.portfolio_id).season_id,
        kind="actual",
        cash=Decimal("1000"),
        experiment_id=experiment,
    )
    session.add(book)
    session.flush()
    return agent, book


def _cycle(agent, key: str, **values) -> AgentCycle:
    day = date.fromisoformat(key.split("/")[0])
    hour, minute = (int(part) for part in key.split("/")[1].split(":"))
    base = dict(
        agent_id=agent.id,
        trigger="scheduled",
        slot_key=key,
        started_at=_et(day, hour, minute),
        status="completed",
        run_mode="replay_t1",
        prompt_version="p",
        attempts=1,
        experiment_id=agent.experiment_id,
    )
    base.update(values)
    return AgentCycle(**base)


def _shadow(*statuses: str) -> list[dict]:
    return [{"attempt": 1, "ticker": "QQA", "status": status, "reason": ""} for status in statuses]


def test_lab_view_counts_attempt1_and_separates_infra_and_no_news(league_session) -> None:
    session, seed, _engine = league_session
    agent, book = _lab_agent(session, seed, name="lab-g", grounded=True, experiment="lab-view")
    other, _other_book = _lab_agent(session, seed, name="lab-x", grounded=True, experiment="lab-other")
    day = "2026-11-20"
    session.add_all(
        [
            _cycle(
                agent,
                f"{day}/10:00",
                shadow_results=_shadow("linked", "unlinked", "unknown"),
                first_attempt_rejects=[{"ticker": "QQB", "reason": "sell_not_held", "detail": ""}],
                attempts_raw=[{"attempt": 1, "output": "", "normalized": [], "actions": ["buy", "sell", "hold"]}],
                cost_usd=Decimal("0.010000"),
                cost_status="priced",
            ),
            _cycle(
                agent,
                f"{day}/11:15",
                attempts=2,
                first_attempt_rejects=[{"ticker": "", "reason": "malformed_json", "detail": ""}],
            ),
            _cycle(agent, f"{day}/12:30", attempts=0, error="no_news", is_hold=True),
            _cycle(agent, f"{day}/14:15", status="failed", error="timeout"),
            _cycle(
                agent,
                f"{day}/15:30",
                attempts=2,
                first_attempt_rejects=[{"ticker": "", "reason": "decoder_runaway", "detail": ""}],
            ),
            _cycle(agent, "2026-11-23/10:00", is_hold=True),
            _cycle(agent, "2026-11-23/11:15", run_mode="live"),
            _cycle(agent, "2026-11-23/12:30", status="failed", error="price_unavailable", attempts=0),
            _cycle(other, f"{day}/10:00", shadow_results=_shadow("linked")),
        ]
    )
    session.add(
        EquitySnapshot(
            portfolio_id=book.id,
            t=_et(date(2026, 11, 20), 16, 0),
            equity=Decimal("1012.5000"),
            cash=Decimal("500.0000"),
            experiment_id="lab-view",
        )
    )
    session.flush()
    rows = {row.session_date: row for row in load_twin_days(session, "lab-view")}
    assert set(rows) == {date(2026, 11, 20), date(2026, 11, 23)}
    first = rows[date(2026, 11, 20)]
    assert (first.cycles, first.no_news, first.infra, first.no_call, first.eligible) == (5, 1, 2, 0, 2)
    assert (first.proposals1, first.passed1) == (4, 2)
    assert (first.linked1, first.unlinked1, first.unknown1) == (1, 1, 1)
    assert (first.sell_not_held1, first.format1, first.holds1) == (1, 1, 1)
    assert (first.retried, first.recovered) == (1, 1)
    assert first.cost_usd == Decimal("0.010000")
    assert first.equity_close == Decimal("1012.5000")
    second = rows[date(2026, 11, 23)]
    assert (second.cycles, second.eligible, second.no_call, second.proposals1, second.holds1) == (2, 1, 1, 1, 1)
    assert second.equity_close is None
    assert all(row.experiment_id == "lab-view" for row in rows.values())
    assert rate([first], "validity") == Decimal(2) / Decimal(4)
    assert rate([first], "unsupported_claim_rate") == Decimal("0.5")


def test_0009_view_downgrades_and_upgrades() -> None:
    url = _url()
    engine = _engine(url)
    cfg = _config(url)
    with _restored_schema(engine, cfg):
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('league.lab_twin_days')")).scalar() is not None
        command.downgrade(cfg, "0008")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('league.lab_twin_days')")).scalar() is None
            assert conn.execute(text("SELECT to_regclass('league.agent_cycles')")).scalar() is not None
            assert conn.execute(text("SELECT to_regclass('league.bars')")).scalar() is not None
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('league.lab_twin_days')")).scalar() is not None


# --- 4/5. Metrics and paired bootstrap -----------------------------------------


def _twin_day(day: date, grounded: bool, *, model="m", style="momentum", **counts) -> TwinDay:
    return TwinDay(
        experiment_id="eval-v1",
        session_date=day,
        agent_name=f"{model}-{style}-{'g' if grounded else 'u'}",
        llm_model=model,
        style=style,
        risk_level="balanced",
        grounding_enabled=grounded,
        **counts,
    )


def test_rates_are_none_on_a_zero_denominator_and_unknown_is_left_out() -> None:
    row = _twin_day(date(2026, 11, 20), True, unknown1=4)
    assert rate([row], "validity") is None
    assert rate([row], "unsupported_claim_rate") is None
    assert rate([row], "retry_recovery") is None


def test_pairs_need_both_twins_and_a_duplicate_twin_is_refused() -> None:
    day = date(2026, 11, 20)
    lonely = _twin_day(day, True, proposals1=3, passed1=3)
    assert pair_days([lonely]) == []
    with pytest.raises(ValueError, match="two grounded"):
        pair_days([lonely, lonely, _twin_day(day, False)])


def test_paired_difference_and_a_constant_series_has_a_point_ci() -> None:
    rows = []
    for offset in range(4):
        day = date(2026, 11, 16) + timedelta(days=offset)
        rows.append(_twin_day(day, True, linked1=3, unlinked1=1, proposals1=4, passed1=4))
        rows.append(_twin_day(day, False, linked1=1, unlinked1=3, proposals1=4, passed1=2))
    blocks = pair_days(rows)
    claim = block_bootstrap(blocks, "unsupported_claim_rate", resamples=500, seed=7)
    assert claim.estimate == pytest.approx(-0.5)
    assert claim.low == pytest.approx(-0.5)
    assert claim.high == pytest.approx(-0.5)
    validity = block_bootstrap(blocks, "validity", resamples=500, seed=7)
    assert validity.estimate == pytest.approx(0.5)
    assert block_bootstrap([], "validity").estimate is None
    with pytest.raises(ValueError):
        block_bootstrap(blocks, "validity", resamples=0)


def test_bootstrap_is_seeded_and_resamples_whole_days() -> None:
    rows = []
    for offset, (gu, uu) in enumerate([(0, 4), (4, 0), (1, 3), (2, 2), (3, 1)]):
        day = date(2026, 11, 16) + timedelta(days=offset)
        rows.append(_twin_day(day, True, linked1=4 - gu, unlinked1=gu, model="a"))
        rows.append(_twin_day(day, False, linked1=4 - uu, unlinked1=uu, model="a"))
        rows.append(_twin_day(day, True, linked1=2, unlinked1=2, model="b"))
        rows.append(_twin_day(day, False, linked1=2, unlinked1=2, model="b"))
    blocks = pair_days(rows)
    assert len(blocks) == 5
    assert blocks[0].grounded["unlinked1"] == 0 + 2
    one = block_bootstrap(blocks, "unsupported_claim_rate", resamples=2000, seed=11)
    two = block_bootstrap(blocks, "unsupported_claim_rate", resamples=2000, seed=11)
    assert one == two
    assert one.low < one.high
    assert one.resamples == 2000


@hyp_settings(max_examples=40, deadline=None)
@given(
    st.lists(
        st.tuples(*(st.integers(min_value=0, max_value=6) for _ in range(4))),
        min_size=1,
        max_size=8,
    ),
    st.integers(min_value=0, max_value=2**31),
)
def test_bootstrap_bounds_property(days, seed) -> None:
    rows = []
    for offset, (gl, gu, ul, uu) in enumerate(days):
        day = date(2026, 1, 1) + timedelta(days=offset)
        rows.append(_twin_day(day, True, linked1=gl, unlinked1=gu))
        rows.append(_twin_day(day, False, linked1=ul, unlinked1=uu))
    result = block_bootstrap(pair_days(rows), "unsupported_claim_rate", resamples=200, seed=seed)
    assert 0 <= result.undefined <= 200
    if result.low is not None:
        assert -1.0 <= result.low <= result.high <= 1.0
    if result.estimate is not None:
        assert -1.0 <= result.estimate <= 1.0


def test_summary_prints_tables_ci_counts_cost_and_every_caveat() -> None:
    day = date(2026, 11, 20)
    rows = [
        _twin_day(day, True, linked1=3, unlinked1=1, proposals1=4, passed1=3, no_news=2, infra=1,
                  cost_usd=Decimal("0.0125"), equity_close=Decimal("1010")),
        _twin_day(day, False, linked1=1, unlinked1=3, proposals1=4, passed1=2, no_news=2,
                  cost_usd=Decimal("0.0100"), equity_close=Decimal("990")),
    ]
    text_out = render_summary(rows, "eval-v1", resamples=100, seed=1)
    assert "per_twin" in text_out and "per_model" in text_out
    assert "excluded no_news=4 infra=1" in text_out
    for metric in HEADLINE:
        assert f"    {metric} diff=" in text_out
    assert "pnl (path-dependent, descriptive only, no CI)" in text_out
    assert "grounded_minus_ungrounded=20.0000" in text_out
    assert "cumulative_cost_usd 0.022500" in text_out
    for caveat in CAVEATS:
        assert caveat in text_out
    for needle in ("survivorship", "GICS", "direct citation", "2023-10", "small, cheap",
                   "T+1 replay", "not a determinism guarantee", "Gemma", "0008"):
        assert needle in text_out


def test_lab_summary_script_refuses_a_remote_database(capsys) -> None:
    module = _load_script("print_lab_summary")
    code = module.main(["--experiment", "eval-v1", "--database-url", "postgresql://u:p@db.example.com:5432/quantpilot"])
    assert code == 2
    assert capsys.readouterr().out == ""
    assert module.main(["--experiment", "Bad Name"]) == 2


def test_lab_summary_refuses_mixed_prompt_versions_and_prints_them(league_session, monkeypatch, capsys) -> None:
    session, seed, _engine = league_session
    module = _load_script("print_lab_summary")
    mixed_g, _ = _lab_agent(session, seed, name="mix-g", grounded=True, experiment="lab-mixed")
    mixed_u, _ = _lab_agent(session, seed, name="mix-u", grounded=False, experiment="lab-mixed")
    clean_g, _ = _lab_agent(session, seed, name="clean-g", grounded=True, experiment="lab-clean")
    clean_u, _ = _lab_agent(session, seed, name="clean-u", grounded=False, experiment="lab-clean")
    session.add_all(
        [
            _cycle(mixed_g, "2026-11-20/10:00", prompt_version="v-old", shadow_results=_shadow("linked")),
            _cycle(mixed_g, "2026-11-23/10:00", prompt_version="v-new", shadow_results=_shadow("linked")),
            _cycle(mixed_u, "2026-11-20/10:00", prompt_version="v-u", shadow_results=_shadow("unlinked")),
            _cycle(clean_g, "2026-11-20/10:00", prompt_version="v-g", shadow_results=_shadow("linked")),
            _cycle(clean_g, "2026-11-23/10:00", prompt_version="v-g", shadow_results=_shadow("linked")),
            _cycle(clean_u, "2026-11-20/10:00", prompt_version="v-u", shadow_results=_shadow("unlinked")),
            _cycle(clean_u, "2026-11-23/11:15", prompt_version="v-live", run_mode="live"),
        ]
    )
    session.flush()
    monkeypatch.setattr(module, "create_engine", lambda _url: SimpleNamespace(dispose=lambda: None))
    monkeypatch.setattr(module, "Session", lambda _engine: contextlib.nullcontext(session))
    base = ["--database-url", _url(), "--resamples", "50"]
    assert module.main(["--experiment", "lab-mixed", *base]) == 3
    out = capsys.readouterr()
    assert out.out == ""
    assert "MIXED PROMPTS: experiment lab-mixed" in out.err
    assert "  mix-g: v-new, v-old" in out.err
    assert "mix-u" not in out.err
    assert module.main(["--experiment", "lab-clean", *base]) == 0
    clean = capsys.readouterr()
    assert clean.out.splitlines()[0] == "prompt_versions (one per twin): v-g, v-u"
    assert clean.err == ""


# --- 6. Batch runner ------------------------------------------------------------


def test_batch_sessions_follow_xnys() -> None:
    assert batch_sessions(CALENDAR, date(2026, 11, 26), date(2026, 11, 30)) == (
        date(2026, 11, 27),
        date(2026, 11, 30),
    )
    with pytest.raises(ValueError):
        batch_sessions(CALENDAR, date(2026, 11, 30), date(2026, 11, 26))


class _Days:
    def __init__(self, spend, *, stop_on: date | None = None) -> None:
        self.spend = spend
        self.stop_on = stop_on
        self.ran: list[date] = []

    def __call__(self, day: date) -> DayResult:
        self.ran.append(day)
        self.spend.spent += Decimal("0.25")
        if day == self.stop_on:
            self.spend.stopped = True
        return DayResult(report=f"arena_day {day.isoformat()}\n", stopped=day == self.stop_on)


def test_batch_prints_the_cap_resets_once_and_resumes(tmp_path) -> None:
    days = (date(2026, 11, 23), date(2026, 11, 24), date(2026, 11, 25))
    spend = RunSpend(BATCH_MAX_USD)
    lines: list[str] = []
    resets: list[int] = []
    runner = _Days(spend)
    outcome = run_batch(
        days, log_root=tmp_path, experiment_id="eval-v1", run_day=runner, spend=spend,
        reset=lambda: resets.append(1), echo=lines.append,
    )
    assert lines[0] == "run_cap_usd 2.00"
    assert resets == [1]
    assert outcome.ran == days
    assert any("cumulative_usd 0.75 cap 2.00" in line for line in lines)
    assert all(is_finished(report_path(tmp_path, "eval-v1", day), day) for day in days)
    assert report_path(tmp_path, "eval-v1", days[0]) == tmp_path / "arena" / "eval-v1" / "2026-11-23.txt"
    again_spend = RunSpend(BATCH_MAX_USD)
    again = _Days(again_spend)
    second = run_batch(
        days, log_root=tmp_path, experiment_id="eval-v1", run_day=again, spend=again_spend,
        reset=lambda: resets.append(2), echo=lines.append,
    )
    assert again.ran == []
    assert second.skipped == days
    assert resets == [1]


def test_batch_stops_at_the_cap_and_the_partial_day_is_not_finished(tmp_path) -> None:
    days = (date(2026, 11, 23), date(2026, 11, 24), date(2026, 11, 25))
    spend = RunSpend(Decimal("2.00"))
    runner = _Days(spend, stop_on=days[1])
    lines: list[str] = []
    outcome = run_batch(days, log_root=tmp_path, experiment_id="eval-v1", run_day=runner, spend=spend, echo=lines.append)
    assert runner.ran == [days[0], days[1]]
    assert outcome.stopped_on == days[1]
    assert not is_finished(report_path(tmp_path, "eval-v1", days[1]), days[1])
    assert "batch_day_incomplete" in report_path(tmp_path, "eval-v1", days[1]).read_text(encoding="utf-8")
    resume_spend = RunSpend(Decimal("2.00"))
    resume = _Days(resume_spend)
    run_batch(days, log_root=tmp_path, experiment_id="eval-v1", run_day=resume, spend=resume_spend, echo=lines.append)
    assert resume.ran == [days[1], days[2]]


def test_a_report_without_the_marker_is_not_finished(tmp_path) -> None:
    day = date(2026, 11, 23)
    path = report_path(tmp_path, "eval-v1", day)
    path.parent.mkdir(parents=True)
    path.write_text("arena_day 2026-11-23\n", encoding="utf-8")
    assert not is_finished(path, day)
    write_report(path, "arena_day 2026-11-23", day, complete=True)
    assert is_finished(path, day)
    assert not is_finished(path, date(2026, 11, 24))


def test_batch_script_requires_experiment_and_prints_the_two_dollar_default(monkeypatch, capsys) -> None:
    module = _load_script("run_arena_batch")
    with pytest.raises(SystemExit):
        module.parse_args(["--start", "2026-10-16", "--end", "2026-10-20"])
    assert module.parse_cap("2.00") == Decimal("2.00")
    for bad in ("0", "-1", "abc", "NaN"):
        with pytest.raises(ValueError):
            module.parse_cap(bad)
    monkeypatch.setattr(
        module, "get_settings", lambda: SimpleNamespace(DATABASE_URL="postgresql://u:p@127.0.0.1:5433/roadsafety")
    )
    code = module.main(["--experiment", "eval-v1", "--start", "2026-10-16", "--end", "2026-10-20"])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out.splitlines()[0] == mode_line("eval")
    assert captured.out.splitlines()[1].startswith("run_cap_usd 2.00")
    code = module.main(["--experiment", "eval-v1", "--start", "2026-10-16", "--end", "2026-10-20", "--max-usd", "5"])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == mode_line("eval")
    assert lines[1].startswith("run_cap_usd 5")


def test_arena_day_prints_the_mode_on_the_first_line(capsys) -> None:
    module = _load_script("run_arena_day")
    assert module.main(["--experiment", "Bad Name"]) == 2
    assert capsys.readouterr().out.splitlines()[0] == mode_line("eval")
    assert module.main(["--experiment", "Bad Name", "--schedule", "game"]) == 2
    assert capsys.readouterr().out.splitlines()[0] == mode_line("game")
    assert mode_line("eval").startswith("mode eval (run_mode=replay_t1; slots 10:00 11:15 12:30 14:15 15:30 ET")
    assert "event-triggered" in mode_line("game")
    with pytest.raises(ValueError):
        mode_line("nightly")


def test_batch_without_confirm_prints_the_plan_and_writes_nothing(test_db_session, monkeypatch, capsys, tmp_path) -> None:
    url, factory = test_db_session
    module = _load_script("run_arena_batch")
    monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(DATABASE_URL=url))
    monkeypatch.setattr(module, "SessionLocal", factory)

    def explode(*_args, **_kwargs):
        raise AssertionError("plan wrote books")

    monkeypatch.setattr(module, "ensure_roster", explode)
    code = module.main(
        [
            "--experiment", "eval-v1", "--roster", "cloud", "--start", "2026-11-23", "--end", "2026-11-25",
            "--dry-run", "--log-root", str(tmp_path),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "sessions=3 finished=0" in out
    assert "plan only: pass --confirm" in out
    assert "experiment=eval-v1" in out
    assert not (tmp_path / "arena").exists()
