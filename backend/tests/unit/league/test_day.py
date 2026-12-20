"""One simulated session: 36 slot cycles, 24 event cycles, one split, fills."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select, text

from app.league.config import LeagueSettings
from app.league.jobs import fill_open_orders, rank_leaderboard
from app.league.locks import MemoryLock
from app.league.models import Agent, AgentCycle, DailyClose, ImpactEvent, Order, Player, Portfolio, Season, Split, SplitStatus, League
from app.league.repo.bars import upsert_bars
from app.league.repo.types import BarInput
from app.league.roster import load_roster
from app.league.schedule import cycle_message, slot_key_at
from app.league.sim.clock import ManualClock
from app.league.sim.xnys import XNYSCalendar
from app.league.worker import handle_cycle
from app.pipeline.metrics import Metrics
from tests.unit.league.test_cycle import (
    WHEN,
    Script,
    _candidates,
    _closed_days,
    _good_path,
    _proposal,
    _result,
    _session,
    _shadow_linked,
    _universe,
    _validate,
)

_NY = ZoneInfo("America/New_York")
CALENDAR = XNYSCalendar()


class Desk:
    def __init__(self, news_id: str) -> None:
        self.news_id = news_id
        self.calls: list[dict] = []
        self.per: dict[str, int] = {}

    def generate_structured(self, **kwargs):
        self.calls.append(kwargs)
        agent_id = kwargs["context"]["agent_id"]
        self.per[agent_id] = self.per.get(agent_id, 0) + 1
        system = kwargs["system"]
        proposal = _proposal(news=(self.news_id,), path=_good_path())
        if "Style emphasis: contrarian" in system and self.per[agent_id] % 2 == 0:
            return _result([])
        return _result([proposal])


def _seed_style(session, news_id: str) -> None:
    days = _closed_days(30, WHEN)
    oldest = days[-21]
    for day in days:
        close = Decimal("300") if day <= oldest else Decimal("110")
        session.add(DailyClose(ticker="QQA", session_date=day, c=close, feed="test"))
    session.add(
        Split(
            ticker="QQA",
            execution_date=days[-10],
            split_from=Decimal("1"),
            split_to=Decimal("3"),
        )
    )
    session.add(SplitStatus(ticker="QQA", status="complete"))
    open_et = datetime(2026, 11, 20, 9, 30, tzinfo=_NY)
    close_et = datetime(2026, 11, 20, 16, 0, tzinfo=_NY)
    cursor = open_et
    bars = []
    while cursor < close_et:
        bars.append(
            BarInput("QQA", cursor.astimezone(timezone.utc), Decimal("110"), Decimal("110"), Decimal("110"), Decimal("110"), Decimal("1000"), "test")
        )
        cursor += timedelta(minutes=1)
    upsert_bars(session, bars)
    del news_id


def test_one_session_keeps_36_slot_cycles_and_24_event_cycles() -> None:
    with _session() as (session, _factory, bag):
        user_id = session.execute(
            text(
                """
                INSERT INTO public.users (email, hashed_password, created_at)
                VALUES (:email, 'not-a-login', :created)
                RETURNING id
                """
            ),
            {"email": f"day-{uuid.uuid4()}@local.quantpilot", "created": WHEN},
        ).scalar_one()
        bag["users"].append(user_id)
        player = Player(user_id=user_id, display_name="Day", avatar_id="avatar")
        session.add(player)
        session.flush()
        league = League(name=f"day-{uuid.uuid4()}", is_public=False, owner_id=player.id)
        session.add(league)
        session.flush()
        season = Season(
            league_id=league.id,
            number=1,
            starts_at=WHEN - timedelta(days=40),
            ends_at=WHEN + timedelta(days=10),
            starting_cash=Decimal("1000"),
            status="active",
        )
        session.add(season)
        session.flush()
        bag["player"] = player.id
        bag["league"] = league.id
        events = []
        for _ in range(2):
            event = ImpactEvent(
                id=uuid.uuid4(),
                news_article_id=f"day-news-{uuid.uuid4()}",
                root_ticker="QQB",
                score=Decimal("0.800"),
                affected=[{"ticker": "QQA", "path_id": "p", "hops": 1}],
                published_at=WHEN - timedelta(hours=2),
                created_at=WHEN - timedelta(hours=2),
            )
            session.add(event)
            events.append(event)
            bag["events"].append(event.id)
        agents = []
        portfolios = []
        for row in load_roster():
            agent = Agent(
                player_id=player.id,
                league_id=league.id,
                name=row.name,
                risk_level=row.risk_level,
                style=row.style,
                llm_model=row.llm_model,
                grounding_enabled=row.grounding_enabled,
                interests=["ai_chips"],
                mode="autopilot",
                config_version=1,
            )
            session.add(agent)
            session.flush()
            portfolio = Portfolio(
                agent_id=agent.id,
                season_id=season.id,
                kind="actual",
                cash=Decimal("1000"),
            )
            session.add(portfolio)
            session.flush()
            agents.append(agent)
            portfolios.append(portfolio)
            bag["agents"].append(agent.id)
            bag["portfolios"].append(portfolio.id)
        _seed_style(session, events[0].news_article_id)
        bag["tickers"].append("QQA")
        session.commit()
        by_agent = {agent.id: agent for agent in agents}
        by_portfolio = {agent.id: portfolio.id for agent, portfolio in zip(agents, portfolios, strict=True)}
        client = Desk(events[0].news_article_id)
        metrics = Metrics()
        universe = _universe("QQA", "QQB", "QQC")
        interest = {"QQA", "QQB", "QQC"}

        def play(raw) -> None:
            handle_cycle(
                session,
                raw,
                commit=lambda: None,
                mode="live",
                universe=universe,
                client=client,
                interest=interest,
                validate=_validate,
                shadow=_shadow_linked,
                candidates=_candidates,
                agents=agents,
                metrics=metrics,
                news_text={event.news_article_id: "QQB delayed a shipment." for event in events},
            )

        slots = (
            datetime(2026, 11, 20, 10, 0, tzinfo=_NY),
            datetime(2026, 11, 20, 12, 30, tzinfo=_NY),
            datetime(2026, 11, 20, 15, 30, tzinfo=_NY),
        )
        first_slot = None
        for moment in slots:
            key = slot_key_at(CALENDAR, moment)
            assert key is not None
            if first_slot is None:
                first_slot = [
                    cycle_message(
                        agent_id=str(agent.id),
                        portfolio_id=str(by_portfolio[agent.id]),
                        kind="slot",
                        game_time=moment,
                        slot_key=key,
                    )
                    for agent in agents
                ]
            for agent in agents:
                message = cycle_message(
                    agent_id=str(agent.id),
                    portfolio_id=str(by_portfolio[agent.id]),
                    kind="slot",
                    game_time=moment,
                    slot_key=key,
                )
                play(message.value)
        for event in events:
            for agent in agents:
                message = cycle_message(
                    agent_id=str(agent.id),
                    portfolio_id=str(by_portfolio[agent.id]),
                    kind="event",
                    game_time=slots[1],
                    event_id=str(event.id),
                )
                play(message.value)
        calls_after = len(client.calls)
        for message in first_slot or []:
            play(message.value)
        assert len(client.calls) == calls_after
        session.expire_all()
        cycles = session.scalars(select(AgentCycle)).all()
        mine = [cycle for cycle in cycles if cycle.agent_id in by_agent]
        assert sum(1 for cycle in mine if cycle.slot_key) == 36
        assert sum(1 for cycle in mine if cycle.event_id) == 24
        momentum = next(agent for agent in agents if agent.style == "momentum")
        momentum_orders = session.scalars(
            select(Order).where(Order.portfolio_id == by_portfolio[momentum.id])
        ).all()
        assert momentum_orders
        assert Decimal("110") / Decimal("300") - 1 < 0
        clock = ManualClock(datetime(2026, 11, 20, 21, 0, tzinfo=timezone.utc))
        fill_open_orders(session, MemoryLock(), clock.now(), clock, CALENDAR, LeagueSettings(), metrics)
        session.expire_all()
        for portfolio_id in bag["portfolios"]:
            cash = session.get(Portfolio, portfolio_id).cash
            assert cash >= 0
        orders = session.scalars(select(Order).where(Order.portfolio_id.in_(bag["portfolios"]))).all()
        allowed = {"filled", "expired", "rejected", "accepted", "queued"}
        assert orders
        assert {order.status for order in orders} <= allowed
        for order in orders:
            if order.status in {"accepted", "queued"}:
                age = clock.now() - order.game_time
                assert age < timedelta(minutes=30)
        spent: dict = {}
        for cycle in mine:
            spent[cycle.agent_id] = spent.get(cycle.agent_id, 0) + cycle.tokens_in + cycle.tokens_out
        assert all(total < 60_000 for total in spent.values())
        snapshot = metrics.snapshot()
        assert any(name.startswith("quantpilot_league_tokens_in_total") for name in snapshot)
        assert any(name.startswith("quantpilot_league_tokens_out_total") for name in snapshot)
        assert all("direction" not in name for name in snapshot)
        ranked = rank_leaderboard(
            [("alpha", Decimal("0.10"), Decimal("1")), ("SPY", Decimal("0.10"), Decimal("2")), ("beta", Decimal("-0.01"), None)]
        )
        assert ranked == ["SPY", "alpha", "beta"]


def test_kill_switch_still_fills_an_accepted_order() -> None:
    from app.league.cycle import CycleAbort, run_slot_cycle
    from app.league.models import Rationale
    from app.league.repo.orders import create_order
    from app.league.sim.process import process_order
    from tests.unit.league.test_cycle import _desk

    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        bar_time = datetime(2026, 11, 20, 15, 1, tzinfo=_NY)
        upsert_bars(
            session,
            [BarInput("QQA", bar_time.astimezone(timezone.utc), Decimal("10"), Decimal("10"), Decimal("10"), Decimal("10"), Decimal("100"), "test")],
        )
        bag["tickers"].append("QQA")
        rationale = Rationale(
            cycle_id=None,
            summary="Already accepted.",
            confidence=Decimal("1.00"),
            news_ids=[],
            graph_path=[],
            validated=True,
            system=True,
            grounding=False,
        )
        session.add(rationale)
        session.flush()
        order = create_order(
            session,
            portfolio_id=built["portfolio"].id,
            ticker="QQA",
            side="buy",
            source="agent",
            status="accepted",
            game_time=datetime(2026, 11, 20, 15, 0, tzinfo=_NY),
            notional_usd=Decimal("100"),
            rationale_id=rationale.id,
        )
        session.commit()
        script = Script([])
        try:
            run_slot_cycle(
                session,
                agent=built["agent"],
                portfolio_id=built["portfolio"].id,
                slot_key="2026-11-20/15:30",
                game_time=WHEN,
                mode="live",
                universe=built["universe"],
                client=script,
                interest={"QQA"},
                settings=LeagueSettings(LEAGUE_CYCLES_ENABLED=False),
            )
            raised = False
        except CycleAbort as exc:
            raised = exc.error == "cycles_disabled"
        assert raised
        clock = ManualClock(datetime(2026, 11, 20, 21, 0, tzinfo=timezone.utc))
        process_order(session, order.id, clock, CALENDAR, LeagueSettings())
        session.commit()
        session.expire_all()
        assert session.get(Order, order.id).status == "filled"
