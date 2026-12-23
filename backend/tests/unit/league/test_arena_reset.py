"""Replay reset and the day report. No Massive call and no model call."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.league.arena_day import render_day_report
from app.league.arena_reset import (
    apply_arena_reset,
    plan_arena_reset,
    render_reset_plan,
    reset_database_name,
)
from app.league.config import LeagueSettings
from app.league.local_url import LeagueDatabaseRefused
from app.league.models import (
    Agent,
    AgentCycle,
    AppliedSplit,
    Bar,
    DailyClose,
    EquitySnapshot,
    Fill,
    ImpactEvent,
    League,
    Order,
    Portfolio,
    Position,
    Rationale,
    Season,
    Split,
)
from app.league.replay_t1 import ReplayReport
from tests.unit.league.test_fills import league_session

_ = league_session
_UTC = timezone.utc
DAY = date(2026, 11, 27)
WHEN = datetime(2026, 11, 27, 15, 0, tzinfo=_UTC)


def test_reset_refuses_every_database_except_dev_quantpilot() -> None:
    assert (
        reset_database_name("postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot")
        == "quantpilot"
    )
    with pytest.raises(LeagueDatabaseRefused):
        reset_database_name("postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test")
    with pytest.raises(LeagueDatabaseRefused):
        reset_database_name("postgresql://quantpilot:quantpilot@127.0.0.1:5433/roadsafety")


def test_reset_restores_arena_cash_and_keeps_market_rows(league_session, monkeypatch) -> None:
    session, seed, _engine = league_session
    player_id = session.scalar(select(Portfolio).where(Portfolio.id == seed.portfolio_id)).agent_id
    owner = session.get(Agent, player_id).player_id
    # The README dry run may already own the default arena. Use a separate
    # namespace so a name lookup cannot select that book instead of this one.
    arena = League(name=f"reset-{uuid.uuid4()}", is_public=False, owner_id=owner, max_members=50)
    monkeypatch.setattr("app.league.arena_reset.ARENA_LEAGUE", arena.name)
    session.add(arena)
    session.flush()
    season = Season(
        league_id=arena.id,
        number=1,
        starts_at=datetime(2026, 11, 1, tzinfo=_UTC),
        ends_at=datetime(2026, 12, 1, tzinfo=_UTC),
        status="active",
    )
    session.add(season)
    session.flush()
    agent = Agent(
        player_id=owner,
        league_id=arena.id,
        name="reset-agent",
        risk_level="balanced",
        style="momentum",
        llm_model="ollama/llama3.1:8b",
        mode="autopilot",
        config_version=1,
    )
    session.add(agent)
    session.flush()
    book = Portfolio(
        agent_id=agent.id,
        season_id=season.id,
        kind="actual",
        cash=Decimal("640.0000"),
    )
    session.add(book)
    session.flush()
    session.add(
        Position(
            portfolio_id=book.id,
            ticker="QQA",
            qty=Decimal("2"),
            avg_cost=Decimal("10"),
            cost_basis=Decimal("20"),
        )
    )
    replay = AgentCycle(
        agent_id=agent.id,
        trigger="scheduled",
        slot_key="2026-11-27/10:00",
        started_at=WHEN,
        status="completed",
        run_mode="replay_t1",
        prompt_version="p",
    )
    live = AgentCycle(
        agent_id=agent.id,
        trigger="event",
        event_id=str(uuid.uuid4()),
        started_at=WHEN,
        status="completed",
        run_mode="live",
        prompt_version="p",
    )
    outsider = AgentCycle(
        agent_id=player_id,
        trigger="scheduled",
        slot_key="2026-11-27/10:00",
        started_at=WHEN,
        status="completed",
        run_mode="replay_t1",
        prompt_version="p",
    )
    session.add_all([replay, live, outsider])
    session.flush()
    rationale = Rationale(
        cycle_id=replay.id,
        summary="because",
        confidence=Decimal("0.50"),
        news_ids=["n1"],
        graph_path=[{"from": "QQB", "rel": "COMPETES_WITH", "to": "QQA", "relationship_id": "e"}],
        validated=True,
        system=False,
        grounding=True,
        grounding_kind="path",
    )
    stop = Rationale(
        cycle_id=None,
        summary="Stop-loss",
        confidence=Decimal("1.00"),
        news_ids=[],
        graph_path=[],
        validated=True,
        system=True,
        grounding=False,
    )
    session.add_all([rationale, stop])
    session.flush()
    order = Order(
        portfolio_id=book.id,
        ticker="QQA",
        side="buy",
        notional_usd=Decimal("10"),
        source="agent",
        status="filled",
        rationale_id=rationale.id,
        cycle_id=replay.id,
        game_time=WHEN,
    )
    stop_order = Order(
        portfolio_id=book.id,
        ticker="QQA",
        side="sell",
        qty=Decimal("1"),
        source="agent",
        status="accepted",
        rationale_id=stop.id,
        cycle_id=None,
        game_time=WHEN,
    )
    session.add_all([order, stop_order])
    session.flush()
    session.add(
        Fill(
            order_id=order.id,
            price=Decimal("10"),
            qty=Decimal("1"),
            slippage_bps=Decimal("0"),
            bar_time=WHEN,
        )
    )
    session.add(
        EquitySnapshot(portfolio_id=book.id, t=WHEN, equity=Decimal("640"), cash=Decimal("640"))
    )
    session.add(Bar(ticker="QQA", t=WHEN, o=Decimal("10"), h=Decimal("10"), l=Decimal("10"), c=Decimal("10"), v=Decimal("1"), feed="test"))
    session.add(DailyClose(ticker="QQA", session_date=DAY, c=Decimal("10"), feed="test"))
    session.add(Split(ticker="QQA", execution_date=DAY, split_from=Decimal("1"), split_to=Decimal("2")))
    session.add(AppliedSplit(ticker="QQA", execution_date=DAY, applied_at=WHEN))
    session.add(
        ImpactEvent(
            id=uuid.uuid4(),
            news_article_id=f"reset-{uuid.uuid4()}",
            root_ticker="QQA",
            score=Decimal("0.800"),
            affected=[],
            published_at=WHEN,
            created_at=WHEN,
        )
    )
    other = session.get(Portfolio, seed.portfolio_id)
    other.cash = Decimal("800.0000")
    session.add(
        Position(
            portfolio_id=other.id,
            ticker="QQB",
            qty=Decimal("1"),
            avg_cost=Decimal("5"),
            cost_basis=Decimal("5"),
        )
    )
    session.flush()
    before = _market_counts(session)
    plan = plan_arena_reset(session, "legacy")
    assert plan.scope == "legacy"
    assert plan.cycles == 1
    assert plan.orders == 2
    assert plan.fills == 1
    assert plan.positions == 1
    assert plan.cash_resets == 1
    assert session.get(AgentCycle, replay.id) is not None
    text = render_reset_plan(plan, day=DAY, database="quantpilot_test", dry_run=True)
    assert "dry_run=true" in text
    assert "experiment=legacy" in text
    assert "2026-11-27" in text
    assert "kept bars daily_closes splits news impact_events graph" in text
    apply_arena_reset(session, plan)
    session.expire_all()
    assert session.get(AgentCycle, replay.id) is None
    assert session.get(AgentCycle, live.id) is not None
    assert session.get(AgentCycle, outsider.id) is not None
    assert session.get(Portfolio, book.id).cash == LeagueSettings().STARTING_CASH
    assert session.scalar(select(Position).where(Position.portfolio_id == book.id)) is None
    assert session.scalar(select(Order).where(Order.portfolio_id == book.id)) is None
    assert session.get(EquitySnapshot, (book.id, WHEN)) is None
    assert session.get(Portfolio, other.id).cash == Decimal("800.0000")
    assert session.scalar(select(Position).where(Position.portfolio_id == other.id)).ticker == "QQB"
    assert _market_counts(session) == before
    assert before["bars"] >= 1
    assert before["closes"] >= 1
    assert before["splits"] >= 1
    assert before["applied"] >= 1
    assert before["impact"] >= 1


def test_report_lists_rejects_style_drops_grounding_and_p50(league_session) -> None:
    session, seed, _engine = league_session
    # The report infers its experiment from the first agent. Pair the seeded
    # portfolio with its own agent, never an arbitrary agent left by the demo.
    book = session.get(Portfolio, seed.portfolio_id)
    agent = session.get(Agent, book.agent_id)
    agent.llm_model = "ollama/llama3.1:8b"
    agent.style = "momentum"
    agent.grounding_enabled = True
    other = Agent(
        player_id=agent.player_id,
        league_id=agent.league_id,
        name="report-other",
        risk_level="balanced",
        style="momentum",
        llm_model="ollama/qwen2.5:7b",
        grounding_enabled=False,
        mode="autopilot",
        config_version=1,
    )
    session.add(other)
    session.flush()
    other_book = Portfolio(
        agent_id=other.id,
        season_id=book.season_id,
        kind="actual",
        cash=Decimal("1000"),
    )
    session.add(other_book)
    session.flush()
    first = _cycle(agent, "2026-11-27/10:00", 32000, dropped=True)
    second = _cycle(agent, "2026-11-27/12:30", 113000, dropped=False)
    third = _cycle(agent, "2026-11-27/15:30", 72000, dropped=False)
    quiet = _cycle(other, "2026-11-27/10:00", 1000, dropped=False)
    session.add_all([first, second, third, quiet])
    session.flush()
    session.add(
        Rationale(
            cycle_id=first.id,
            summary="direct",
            confidence=Decimal("0.50"),
            news_ids=["n1"],
            graph_path=[],
            validated=True,
            system=False,
            grounding=True,
            grounding_kind="direct",
        )
    )
    session.add(
        Rationale(
            cycle_id=second.id,
            summary="path",
            confidence=Decimal("0.50"),
            news_ids=["n1"],
            graph_path=[{"from": "QQB", "rel": "COMPETES_WITH", "to": "QQA", "relationship_id": "e"}],
            validated=True,
            system=False,
            grounding=True,
            grounding_kind="path",
        )
    )
    first.rejection_reasons = [
        {"ticker": "BE", "reason": "bad_size", "detail": "got 0.1, need 0.5..100 percent"}
    ]
    first.attempts_raw = [
        {
            "attempt": 1,
            "output": "raw",
            "normalized": [
                {"ticker": "BE", "field": "size_pct_of_equity", "form": "percent_string"},
                {"ticker": "BE", "field": "size_pct_of_equity", "form": "numeric_string"},
            ],
        }
    ]
    quiet.rejection_reasons = [
        {"ticker": "EMR", "reason": "news_not_provided", "detail": "got nope, need one of n1"}
    ]
    quiet.attempts_raw = [
        {
            "attempt": 1,
            "output": "x",
            "normalized": [
                {"ticker": "EMR", "field": "size_pct_of_equity", "form": "percent_string"},
            ],
        }
    ]
    session.flush()
    opened = datetime(2026, 11, 27, 14, 30, tzinfo=_UTC)
    closed = datetime(2026, 11, 27, 21, 0, tzinfo=_UTC)
    report = render_day_report(
        session,
        [(agent, book), (other, other_book)],
        session_date=DAY,
        opened=opened,
        closed=closed,
        replay=ReplayReport(DAY, 0, 0, 0, 0, 0),
        wall_seconds=1,
        roster="free",
        dry_run=True,
        database="quantpilot_test",
    )
    assert "rejects_attempt_1" in report
    assert "momentum_20d_negative=1" in report
    assert "rejects_final" in report
    assert "style_dropped 1" in report
    assert "grounding_kind direct=1 path=1" in report
    assert "ollama/llama3.1:8b 72000" in report
    assert "ollama/qwen2.5:7b 1000" in report
    assert "top_rejects_by_twin" in report
    assert "bad_size=1 momentum_20d_negative=1" in report
    assert "news_not_provided=1" in report
    assert "top_rejects_by_model" in report
    assert "normalized_fields 3" in report
    assert "run_cap_usd unset" in report
    assert "numeric_string=1" in report
    assert "percent_string=2" in report


def _cycle(agent, slot: str, latency: int, *, dropped: bool) -> AgentCycle:
    return AgentCycle(
        agent_id=agent.id,
        trigger="scheduled",
        slot_key=slot,
        started_at=WHEN,
        status="completed",
        run_mode="replay_t1",
        attempts=2,
        is_hold=False,
        style_dropped=dropped,
        latency_ms=latency,
        first_attempt_rejects=[{"ticker": "BE", "reason": "momentum_20d_negative"}] if dropped else [],
        rejection_reasons=[],
        drop_reasons=(
            [{"ticker": "BE", "action": "buy", "reason": "momentum_20d_negative"}] if dropped else []
        ),
        shadow_results=[],
        prompt_version="p",
    )


def test_two_experiments_keep_separate_books_and_a_reset_clears_one(league_session) -> None:
    from app.league.arena_day import ensure_roster
    from app.league.roster import RosterRow

    session, _seed, _engine = league_session
    row = RosterRow("twin", "momentum", "balanced", "ollama/llama3.1:8b", True, ())
    now = datetime(2026, 12, 1, 16, 0, tzinfo=_UTC)
    cash = Decimal("1000.0000")
    local_books = ensure_roster(
        session, (row,), now=now, starting_cash=cash, experiment_id="local-2026-11-27"
    )
    cloud_books = ensure_roster(
        session, (row,), now=now, starting_cash=cash, experiment_id="cloud-pilot"
    )
    local_agent, local_book = local_books[0]
    cloud_agent, cloud_book = cloud_books[0]
    assert local_agent.id != cloud_agent.id
    assert local_book.id != cloud_book.id
    assert local_book.cash == cash
    assert cloud_book.cash == cash
    local_book.cash = Decimal("640.0000")
    cloud_book.cash = Decimal("700.0000")
    local_cycle = _cycle(local_agent, "2026-11-27/10:00", 1, dropped=False)
    local_cycle.experiment_id = "local-2026-11-27"
    local_cycle.rejection_reasons = [{"reason": "local_marker"}]
    cloud_cycle = _cycle(cloud_agent, "2026-11-27/10:00", 1, dropped=False)
    cloud_cycle.experiment_id = "cloud-pilot"
    cloud_cycle.rejection_reasons = [{"reason": "cloud_marker"}]
    session.add_all([local_cycle, cloud_cycle])
    session.flush()
    opened = datetime(2026, 11, 27, 14, 30, tzinfo=_UTC)
    closed = datetime(2026, 11, 27, 21, 0, tzinfo=_UTC)
    report = render_day_report(
        session,
        local_books,
        session_date=DAY,
        opened=opened,
        closed=closed,
        replay=ReplayReport(DAY, 0, 0, 0, 0, 0),
        wall_seconds=0.1,
        roster="free",
        dry_run=True,
        database="quantpilot_test",
        experiment_id="local-2026-11-27",
    )
    assert "experiment=local-2026-11-27" in report
    assert "local_marker" in report
    assert "cloud_marker" not in report
    plan = plan_arena_reset(session, "cloud-pilot")
    text = render_reset_plan(plan, day=DAY, database="quantpilot", dry_run=True)
    assert "experiment=cloud-pilot" in text
    assert plan.cycles == 1
    assert plan.cash_resets == 1
    apply_arena_reset(session, plan)
    session.expire_all()
    assert session.get(AgentCycle, local_cycle.id) is not None
    assert session.get(AgentCycle, cloud_cycle.id) is None
    assert session.get(Portfolio, local_book.id).cash == Decimal("640.0000")
    assert session.get(Portfolio, cloud_book.id).cash == LeagueSettings().STARTING_CASH


def _market_counts(session) -> dict[str, int]:
    return {
        "bars": int(session.scalar(select(func.count()).select_from(Bar)) or 0),
        "closes": int(session.scalar(select(func.count()).select_from(DailyClose)) or 0),
        "splits": int(session.scalar(select(func.count()).select_from(Split)) or 0),
        "applied": int(session.scalar(select(func.count()).select_from(AppliedSplit)) or 0),
        "impact": int(session.scalar(select(func.count()).select_from(ImpactEvent)) or 0),
    }
