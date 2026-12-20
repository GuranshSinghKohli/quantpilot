"""Decision cycle. Fake model, except the opt-in live smoke."""

from __future__ import annotations

import json
import os
import threading
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal
from types import MappingProxyType, SimpleNamespace

import pytest
from alembic import command
from hypothesis import given
from hypothesis import strategies as st
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.graph.errors import GraphUnavailable
from app.league.arena_day import render_day_report
from app.league.config import LeagueSettings
from app.league.replay_t1 import ReplayReport
from app.league.cycle import (
    CycleAbort,
    GROUNDED_SYSTEM,
    OUTPUT_SCHEMA_VERSION,
    UNGROUNDED_SYSTEM,
    USER_TEMPLATE,
    HopIn,
    ProposalBatch,
    ProposalIn,
    VisibleNews,
    _schema_reason,
    combine_usage,
    load_visible_news,
    prompt_hash,
    publish_unpublished_orders,
    reap_abandoned_cycles,
    run_event_cycle,
    run_event_cycles,
    run_slot_cycle,
)
from app.league.graph_seed import THEME_IDS
from app.league.llm import TEMPERATURE, LeagueLLMError
from app.league.models import (
    Agent,
    AgentCycle,
    Bar,
    DailyClose,
    ImpactEvent,
    League,
    Order,
    Player,
    Portfolio,
    Rationale,
    Season,
    Split,
    SplitStatus,
)
from app.league.paths import Hop, PathResult, ShadowResult, candidate_paths, shadow_link, validate_path
from app.league.repo.bars import upsert_bars
from app.league.repo.orders import create_order
from app.league.repo.types import BarInput
from app.league.roster import load_roster
from app.league.sim.calendar import CalendarUnavailable, SessionCalendar
from app.league.sim.clock import ManualClock
from app.league.sim.process import process_order
from app.league.universe import Listing, Universe
from app.league.cycle import Parsed, Usage
from tests.unit.league.test_league_checks import _seed
from tests.unit.league.test_league_migration import _config, _engine, _restored_schema, _url

_UTC = timezone.utc
WHEN = datetime(2026, 11, 20, 20, 30, tzinfo=_UTC)
NEWS = "n-cycle"


def test_prompt_hash_changes_when_any_input_changes() -> None:
    base = prompt_hash(GROUNDED_SYSTEM, USER_TEMPLATE, OUTPUT_SCHEMA_VERSION, TEMPERATURE)
    assert prompt_hash(GROUNDED_SYSTEM + "x", USER_TEMPLATE, OUTPUT_SCHEMA_VERSION, TEMPERATURE) != base
    assert prompt_hash(GROUNDED_SYSTEM, USER_TEMPLATE + "x", OUTPUT_SCHEMA_VERSION, TEMPERATURE) != base
    assert prompt_hash(GROUNDED_SYSTEM, USER_TEMPLATE, "order-proposal-v2", TEMPERATURE) != base
    assert prompt_hash(GROUNDED_SYSTEM, USER_TEMPLATE, OUTPUT_SCHEMA_VERSION, TEMPERATURE + 0.1) != base
    assert prompt_hash(UNGROUNDED_SYSTEM, USER_TEMPLATE, OUTPUT_SCHEMA_VERSION, TEMPERATURE) != base
    assert "untrusted data" in GROUNDED_SYSTEM
    assert "NEWS_DATA_BEGIN" in USER_TEMPLATE
    sentence = "size_pct: number from 0.5 to 100 meaning percent; 10 means 10%"
    assert sentence in GROUNDED_SYSTEM
    assert sentence in UNGROUNDED_SYSTEM
    assert sentence in USER_TEMPLATE
    assert "hold places no order" in GROUNDED_SYSTEM
    assert "hold places no order" in UNGROUNDED_SYSTEM


@given(
    st.integers(min_value=0, max_value=5_000),
    st.integers(min_value=0, max_value=5_000),
)
def test_unknown_cost_dominates_and_tokens_still_sum(left: int, right: int) -> None:
    tokens_in, tokens_out, cost, status = combine_usage(
        (
            Usage(left, right, Decimal("0.0100"), "priced"),
            Usage(1, 2, None, "unknown"),
        )
    )
    assert tokens_in == left + 1
    assert tokens_out == right + 2
    assert cost is None
    assert status == "unknown"


@given(
    st.decimals(
        min_value=Decimal("-5"),
        max_value=Decimal("0"),
        allow_nan=False,
        allow_infinity=False,
        places=2,
    )
)
def test_nonpositive_size_is_rejected(size: Decimal) -> None:
    parsed = Parsed("QQA", "buy", size, "note", (NEWS,), Decimal("0.50"))
    assert _schema_reason(parsed) == "bad_size"


def _universe(*tickers: str) -> Universe:
    listings = tuple(Listing(ticker, ticker, "Technology", None) for ticker in tickers)
    by_ticker = {item.ticker: item for item in listings}
    return Universe(listings, MappingProxyType(by_ticker), MappingProxyType({"Technology": listings}))


def _proposal(
    ticker: str = "QQA",
    *,
    news: tuple[str, ...] = (NEWS,),
    path: list[dict[str, str]] | None = None,
    size: str = "10",
    action: str = "buy",
) -> ProposalIn:
    hops = [HopIn.model_validate(hop) for hop in (path or ())]
    return ProposalIn(
        ticker=ticker,
        action=action,
        size_pct_of_equity=Decimal(size),
        summary="QQB supplies the delay. QQA can take share.",
        news_ids=list(news),
        graph_path=hops,
        confidence=Decimal("0.62"),
    )


def _good_path() -> list[dict[str, str]]:
    return [{"from": "QQB", "rel": "COMPETES_WITH", "to": "QQA"}]


def _result(proposals: list[ProposalIn], *, tokens_in: int = 11, tokens_out: int = 7):
    return SimpleNamespace(
        data=ProposalBatch(proposals=proposals),
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_usd=Decimal("0.0100"),
        cost_status="priced",
        latency_ms=4,
    )


class Script:
    def __init__(self, replies) -> None:
        self.replies = list(replies)
        self.calls: list[dict] = []

    def generate_structured(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _validate(hops, *, grounding, traded, **kwargs):
    del kwargs
    if not grounding:
        return PathResult(True, "", ())
    parsed = []
    for hop in hops:
        if isinstance(hop, Hop):
            parsed.append(hop)
        elif isinstance(hop, dict):
            parsed.append(Hop(str(hop["from"]), str(hop["rel"]), str(hop["to"]), None))
        else:
            parsed.append(Hop(hop.from_ticker, hop.rel, hop.to, None))
    if not parsed:
        return PathResult(False, "graph path is empty", ())
    if any(hop.rel == "NOPE" for hop in parsed):
        return PathResult(False, "edge is not in the graph", ())
    if parsed[-1].to_ticker != traded:
        return PathResult(False, "path does not end at the traded ticker", ())
    stamped = tuple(Hop(hop.from_ticker, hop.rel, hop.to_ticker, "edge-1") for hop in parsed)
    return PathResult(True, "", stamped)


def _shadow_linked(traded, mentioned, **kwargs):
    del traded, mentioned, kwargs
    return ShadowResult(True, False, "")


def _shadow_unlinked(traded, mentioned, **kwargs):
    del traded, mentioned, kwargs
    return ShadowResult(False, True, "news is not linked to the traded ticker")


def _shadow_down(traded, mentioned, **kwargs):
    del traded, mentioned, kwargs
    raise GraphUnavailable("neo4j down")


def _candidates(*args, **kwargs):
    del args, kwargs
    return [(Hop("QQB", "COMPETES_WITH", "QQA", "edge-1"),)]


def _publish_ok():
    sent: list = []

    def publish(message) -> None:
        sent.append(message)

    return sent, publish


def _closed_days(n: int, when: datetime = WHEN) -> list[date]:
    from app.league.sim.xnys import XNYSCalendar

    calendar = XNYSCalendar()
    found: list[date] = []
    cursor = when.astimezone(ZoneInfo("America/New_York")).date()
    while len(found) < n:
        bounds = calendar.session_bounds(cursor)
        if bounds is not None and bounds[1] <= when:
            found.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(found))


def _style_book(session, ticker: str, days: list[tuple[date, Decimal]]) -> None:
    for session_date, close in days:
        session.add(DailyClose(ticker=ticker, session_date=session_date, c=close, feed="test"))
    if session.get(SplitStatus, ticker) is None:
        session.add(SplitStatus(ticker=ticker, status="complete"))


def _bars(session, ticker: str, *, days: int = 1) -> None:
    cursor = WHEN
    rows = []
    closes: list[tuple[date, Decimal]] = []
    made = 0
    while made < days:
        if cursor.weekday() < 5:
            close = Decimal(100 + days - made)
            rows.append(
                BarInput(
                    ticker,
                    cursor - timedelta(minutes=30),
                    close,
                    close,
                    close,
                    close,
                    Decimal("1000"),
                    "test",
                )
            )
            closes.append((cursor.astimezone(ZoneInfo("America/New_York")).date(), close))
            made += 1
        cursor -= timedelta(days=1)
    upsert_bars(session, rows)
    _style_book(session, ticker, closes)


@contextmanager
def _session():
    engine = _engine(_url())
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    bag: dict = {"portfolios": [], "agents": [], "events": [], "users": [], "tickers": []}
    try:
        yield session, factory, bag
    finally:
        session.rollback()
        _wipe(session, bag)
        session.close()
        engine.dispose()


def _wipe(session, bag) -> None:
    for portfolio_id in bag["portfolios"]:
        session.execute(
            text(
                """
                DELETE FROM league.fills
                WHERE order_id IN (SELECT id FROM league.orders WHERE portfolio_id = :pid)
                """
            ),
            {"pid": portfolio_id},
        )
        session.execute(
            text("DELETE FROM league.orders WHERE portfolio_id = :pid"),
            {"pid": portfolio_id},
        )
        session.execute(
            text("DELETE FROM league.equity_snapshots WHERE portfolio_id = :pid"),
            {"pid": portfolio_id},
        )
        session.execute(
            text("DELETE FROM league.positions WHERE portfolio_id = :pid"),
            {"pid": portfolio_id},
        )
    for agent_id in bag["agents"]:
        session.execute(
            text(
                """
                DELETE FROM league.rationales
                WHERE cycle_id IN (
                    SELECT id FROM league.agent_cycles WHERE agent_id = :agent_id
                )
                """
            ),
            {"agent_id": agent_id},
        )
        session.execute(
            text("DELETE FROM league.agent_cycles WHERE agent_id = :agent_id"),
            {"agent_id": agent_id},
        )
        session.execute(
            text("DELETE FROM league.portfolios WHERE agent_id = :agent_id"),
            {"agent_id": agent_id},
        )
        session.execute(text("DELETE FROM league.agents WHERE id = :agent_id"), {"agent_id": agent_id})
    for event_id in bag["events"]:
        session.execute(text("DELETE FROM league.impact_events WHERE id = :id"), {"id": event_id})
    for ticker in bag["tickers"]:
        session.execute(text("DELETE FROM league.bars WHERE ticker = :ticker"), {"ticker": ticker})
        session.execute(text("DELETE FROM league.daily_closes WHERE ticker = :ticker"), {"ticker": ticker})
        session.execute(text("DELETE FROM league.splits WHERE ticker = :ticker"), {"ticker": ticker})
        session.execute(text("DELETE FROM league.split_status WHERE ticker = :ticker"), {"ticker": ticker})
        session.execute(text("DELETE FROM league.applied_splits WHERE ticker = :ticker"), {"ticker": ticker})
    if bag.get("league"):
        session.execute(text("DELETE FROM league.seasons WHERE league_id = :id"), {"id": bag["league"]})
        session.execute(text("DELETE FROM league.leagues WHERE id = :id"), {"id": bag["league"]})
    if bag.get("player"):
        session.execute(text("DELETE FROM league.players WHERE id = :id"), {"id": bag["player"]})
    for user_id in bag["users"]:
        session.execute(text("DELETE FROM public.users WHERE id = :id"), {"id": user_id})
    session.commit()


def _desk(session, bag, *, grounding=True, style="news_driven", name="cycle-agent", interests=("ai_chips",)):
    user_id = session.execute(
        text(
            """
            INSERT INTO public.users (email, hashed_password, created_at)
            VALUES (:email, 'not-a-login', :created)
            RETURNING id
            """
        ),
        {"email": f"cycle-{uuid.uuid4()}@local.quantpilot", "created": WHEN},
    ).scalar_one()
    bag["users"].append(user_id)
    player = Player(user_id=user_id, display_name="Cycle", avatar_id="avatar")
    session.add(player)
    session.flush()
    league = League(name=f"cycle-{uuid.uuid4()}", is_public=False, owner_id=player.id)
    session.add(league)
    session.flush()
    season = Season(
        league_id=league.id,
        number=1,
        starts_at=WHEN - timedelta(days=10),
        ends_at=WHEN + timedelta(days=10),
        starting_cash=Decimal("1000"),
        status="active",
    )
    session.add(season)
    session.flush()
    agent = Agent(
        player_id=player.id,
        league_id=league.id,
        name=name,
        risk_level="balanced",
        style=style,
        llm_model="openai/gpt-4o-mini",
        grounding_enabled=grounding,
        interests=list(interests),
        mode="autopilot",
        config_version=1,
    )
    session.add(agent)
    session.flush()
    portfolio = Portfolio(
        agent_id=agent.id,
        season_id=season.id,
        kind="actual",
        cash=Decimal("1000.0000"),
    )
    session.add(portfolio)
    session.flush()
    event = ImpactEvent(
        id=uuid.uuid4(),
        news_article_id=f"{NEWS}-{uuid.uuid4()}",
        root_ticker="QQB",
        score=Decimal("0.800"),
        affected=[{"ticker": "QQA", "path_id": "p", "hops": 1}],
        published_at=WHEN - timedelta(hours=1),
        created_at=WHEN,
    )
    session.add(event)
    bag["agents"].append(agent.id)
    bag["portfolios"].append(portfolio.id)
    bag["events"].append(event.id)
    bag["player"] = player.id
    bag["league"] = league.id
    session.commit()
    return {
        "agent": agent,
        "portfolio": portfolio,
        "event": event,
        "universe": _universe("QQA", "QQB", "QQC"),
        "news_id": event.news_article_id,
    }


def _run(session, built, client, **extra):
    sent, publish = _publish_ok()
    cycle = run_event_cycle(
        session,
        agent=built["agent"],
        portfolio_id=built["portfolio"].id,
        event=extra.pop("event", built["event"]),
        game_time=WHEN,
        mode=extra.pop("mode", "backtest"),
        universe=built["universe"],
        client=client,
        interest=extra.pop("interest", {"QQA", "QQB", "QQC"}),
        validate=extra.pop("validate", _validate),
        shadow=extra.pop("shadow", _shadow_linked),
        candidates=extra.pop("candidates", _candidates),
        publish=extra.pop("publish", publish),
        **extra,
    )
    return cycle, sent


def _buy(news_id: str) -> ProposalIn:
    return _proposal(news=(news_id,), path=_good_path())


def test_valid_grounded_order_stores_the_relationship_and_the_cutoff() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=True)
        _bars(session, "QQA")
        bag["tickers"].append("QQA")
        session.commit()
        script = Script([_result([_buy(built["news_id"])])])
        cycle, sent = _run(session, built, script, mode="backtest")
        assert cycle.status == "completed"
        assert cycle.attempts == 1
        assert cycle.is_hold is False
        assert cycle.cutoff_flag in {"ok", "window_before_cutoff", "not_documented"}
        assert cycle.prompt_version == prompt_hash(
            GROUNDED_SYSTEM, USER_TEMPLATE, OUTPUT_SCHEMA_VERSION, TEMPERATURE
        )
        assert cycle.shadow_results[0]["attempt"] == 1
        assert cycle.shadow_results[0]["status"] == "linked"
        order = session.scalar(select(Order).where(Order.cycle_id == cycle.id))
        rationale = session.get(Rationale, order.rationale_id)
        assert rationale.grounding is True
        assert rationale.grounding_kind == "path"
        assert rationale.graph_path[0]["relationship_id"] == "edge-1"
        assert rationale.system is False
        assert order.kafka_published is True
        assert sent[0].topic == "orders.proposed"
        user = script.calls[0]["user"]
        assert "NEWS_DATA_BEGIN" in user
        assert "untrusted data" in user
        assert built["news_id"] in user.split("NEWS_DATA_BEGIN", 1)[1].split("NEWS_DATA_END", 1)[0]
        assert script.calls[0]["seed"] == script.calls[0]["seed"]


def _cypher_book(ambiguous: set[str] | None = None):
    seen: list[tuple[str, dict]] = []

    def cypher(query, params):
        seen.append((query, params))
        if query.startswith("UNWIND $tickers"):
            rows = []
            for ticker in params["tickers"]:
                rows.append({"ticker": ticker, "entity_id": f"e-{ticker}"})
                if ambiguous and ticker in ambiguous:
                    rows.append({"ticker": ticker, "entity_id": f"e-{ticker}-2"})
            return rows
        if "other.entity_id" in query:
            return [
                {
                    "tickers": [["QQB"], ["QQA"]],
                    "rels": ["COMPETES_WITH"],
                    "relationship_ids": ["edge-real"],
                }
            ]
        if "hop.from_id" in query:
            return [
                {"hop_index": index, "relationship_id": "edge-real"}
                for index in range(len(params["hops"]))
            ]
        if "traded_id" in query:
            return [{"hops": 1}]
        raise AssertionError(query[:160])

    return cypher, seen


def test_real_path_functions_resolve_once_and_drop_an_ambiguous_ticker() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=True)
        cypher, seen = _cypher_book({"QQC"})
        news = built["news_id"]
        script = Script(
            [
                _result([_buy(news), _proposal("QQC", news=(news,), path=_good_path())]),
                _result([_buy(news), _proposal("QQC", news=(news,), path=_good_path())]),
            ]
        )
        cycle, _sent = _run(
            session,
            built,
            script,
            cypher=cypher,
            validate=validate_path,
            shadow=shadow_link,
            candidates=candidate_paths,
        )
        assert cycle.status == "completed"
        assert cycle.attempts == 2
        assert cycle.rejection_reasons == [
            {
                "ticker": "QQC",
                "reason": "ticker_ambiguous",
                "detail": (
                    "got QQC, that ticker maps to more than one company; pick another or hold"
                ),
            }
        ]
        assert cycle.shadow_results[0]["status"] == "linked"
        assert cycle.shadow_results[1]["ticker"] == "QQC"
        assert cycle.shadow_results[1]["status"] == "unlinked"
        assert cycle.shadow_results[1]["attempt"] == 1
        orders = list(session.scalars(select(Order).where(Order.cycle_id == cycle.id)))
        assert len(orders) == 1
        rationale = session.get(Rationale, orders[0].rationale_id)
        assert rationale.graph_path[0]["relationship_id"] == "edge-real"
        assert "COMPETES_WITH" in script.calls[0]["user"]
        resolves = [params for query, params in seen if query.startswith("UNWIND $tickers")]
        assert len(resolves) == 2
        assert "QQC" not in resolves[1]["tickers"]


def test_grounded_entity_lookup_down_skips_the_model() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=True)

        def down(query, params):
            raise GraphUnavailable("league graph down")

        script = Script([_result([_buy(built["news_id"])])])
        cycle, _sent = _run(
            session,
            built,
            script,
            cypher=down,
            validate=validate_path,
            shadow=shadow_link,
            candidates=candidate_paths,
        )
        assert cycle.error == "graph_unavailable"
        assert cycle.attempts == 0
        assert script.calls == []
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is None


def test_twins_share_the_seed_and_differ_only_by_grounding() -> None:
    with _session() as (session, _factory, bag):
        grounded = _desk(session, bag, grounding=True, name="twin-g")
        session.commit()
        ungrounded_agent = Agent(
            player_id=grounded["agent"].player_id,
            league_id=grounded["agent"].league_id,
            name="twin-u",
            risk_level="balanced",
            style="news_driven",
            llm_model="openai/gpt-4o-mini",
            grounding_enabled=False,
            interests=["ai_chips"],
            mode="autopilot",
            config_version=1,
        )
        session.add(ungrounded_agent)
        session.flush()
        portfolio = Portfolio(
            agent_id=ungrounded_agent.id,
            season_id=session.scalar(
                select(Portfolio.season_id).where(Portfolio.id == grounded["portfolio"].id)
            ),
            kind="actual",
            cash=Decimal("1000"),
        )
        session.add(portfolio)
        session.commit()
        bag["agents"].append(ungrounded_agent.id)
        bag["portfolios"].append(portfolio.id)
        _bars(session, "QQA")
        bag["tickers"].append("QQA")
        session.commit()
        left = Script([_result([_buy(grounded["news_id"])])])
        right = Script([_result([_proposal(news=(grounded["news_id"],))])])
        first, _sent = _run(session, grounded, left)
        second = run_event_cycle(
            session,
            agent=ungrounded_agent,
            portfolio_id=portfolio.id,
            event=grounded["event"],
            game_time=WHEN,
            mode="backtest",
            universe=grounded["universe"],
            client=right,
            interest={"QQA", "QQB", "QQC"},
            validate=_validate,
            shadow=_shadow_linked,
            candidates=_candidates,
            publish=_publish_ok()[1],
        )
        assert left.calls[0]["seed"] == right.calls[0]["seed"]
        assert left.calls[0]["schema"] is ProposalBatch
        assert right.calls[0]["schema"] is ProposalBatch
        assert "Mode: grounded" in left.calls[0]["system"]
        assert "Mode: ungrounded" in right.calls[0]["system"]
        assert "COMPETES_WITH" in left.calls[0]["user"]
        assert '"candidate_paths": []' in right.calls[0]["user"] or "[]" in right.calls[0]["user"]
        assert first.prompt_version != second.prompt_version
        assert first.shadow_results and second.shadow_results
        ungrounded_order = session.scalar(select(Order).where(Order.cycle_id == second.id))
        ungrounded_rationale = session.get(Rationale, ungrounded_order.rationale_id)
        assert ungrounded_rationale.grounding is False
        assert ungrounded_rationale.grounding_kind is None
        assert ungrounded_rationale.graph_path == []


def test_grounded_bad_path_still_stores_attempt_one_shadow() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag)
        bad = _proposal(
            news=(built["news_id"],),
            path=[{"from": "QQB", "rel": "NOPE", "to": "QQA"}],
        )
        script = Script([_result([bad]), _result([bad])])
        cycle, _sent = _run(session, built, script, shadow=_shadow_unlinked)
        assert cycle.status == "failed"
        assert cycle.attempts == 2
        assert cycle.shadow_results == [
            {
                "attempt": 1,
                "ticker": "QQA",
                "status": "unlinked",
                "reason": "news is not linked to the traded ticker",
            }
        ]
        assert cycle.first_attempt_rejects[0]["reason"] == "path_edge_missing"
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is None
        assert len(script.calls) == 2


def test_three_proposals_keep_the_valid_two() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        news = built["news_id"]
        batch = [
            _proposal(news=(news,)),
            _proposal("QQC", news=(news,)),
            _proposal("NOPE", news=(news,)),
        ]
        script = Script([_result(batch), _result(batch)])
        cycle, _sent = _run(session, built, script)
        orders = session.scalars(select(Order).where(Order.cycle_id == cycle.id)).all()
        assert cycle.status == "completed"
        assert cycle.attempts == 2
        assert sorted(order.ticker for order in orders) == ["QQA", "QQC"]
        assert cycle.rejection_reasons == [
            {
                "ticker": "NOPE",
                "reason": "ticker_not_in_universe",
                "detail": "got NOPE, need a ticker in the universe",
            }
        ]
        assert len(cycle.shadow_results) == 3
        assert {row["attempt"] for row in cycle.shadow_results} == {1}
        assert len(script.calls) == 2


def test_malformed_then_valid_counts_both_token_sets() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        broken = LeagueLLMError(
            "malformed structured output",
            error_type="malformed",
            tokens_in=4,
            tokens_out=2,
            cost_usd=Decimal("0.0020"),
            cost_status="priced",
        )
        script = Script([broken, _result([_proposal(news=(built["news_id"],))], tokens_in=6, tokens_out=3)])
        cycle, _sent = _run(session, built, script)
        assert cycle.status == "completed"
        assert cycle.attempts == 2
        assert cycle.tokens_in == 10
        assert cycle.tokens_out == 5
        assert cycle.cost_status == "priced"
        assert cycle.cost_usd == Decimal("0.0120")
        assert cycle.first_attempt_rejects == [
            {
                "ticker": "",
                "reason": "malformed_json",
                "detail": (
                    "got text that is not the order JSON, "
                    "need one JSON object with a proposals list"
                ),
            }
        ]
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is not None


def test_two_malformed_responses_fail_with_no_order() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag)
        broken = LeagueLLMError(
            "malformed structured output",
            error_type="malformed",
            tokens_in=3,
            tokens_out=1,
            cost_usd=Decimal("0.0010"),
            cost_status="reported",
        )
        script = Script([broken, broken])
        cycle, _sent = _run(session, built, script)
        assert cycle.status == "failed"
        assert cycle.error == "malformed_json"
        assert cycle.attempts == 2
        assert cycle.tokens_in == 6
        assert cycle.cost_usd == Decimal("0.0020")
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is None


def test_decoder_runaway_is_retried_once_and_reported_as_infra() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        runaway = LeagueLLMError(
            "decoder runaway",
            error_type="decoder_runaway",
            tokens_in=4,
            tokens_out=1173,
            cost_usd=Decimal("0.0020"),
            cost_status="priced",
            finish_reason="length",
        )
        script = Script([runaway, _result([_proposal(news=(built["news_id"],))], tokens_in=6, tokens_out=3)])
        cycle, _sent = _run(session, built, script, run_mode="replay_t1")
        assert cycle.status == "completed"
        assert cycle.attempts == 2
        assert len(script.calls) == 2
        assert script.calls[0]["cycle_call"] is True
        assert cycle.first_attempt_rejects == [
            {
                "ticker": "",
                "reason": "decoder_runaway",
                "detail": "tokens_out=1173 finish_reason=length",
            }
        ]
        report = render_day_report(
            session,
            [(built["agent"], built["portfolio"])],
            session_date=WHEN.astimezone(ZoneInfo("America/New_York")).date(),
            opened=WHEN,
            closed=WHEN,
            replay=ReplayReport(session_date=WHEN.date(), minute_requests=0, on_demand_requests=0, close_calls=0, split_calls=0, cycles=1),
            wall_seconds=1,
            roster="cloud",
            dry_run=True,
            database="quantpilot_test",
        )
        assert "openai/gpt-4o-mini openai decoder_runaway=1" in report
        assert "decoder_runaway" not in report.split("infra")[0].split("rejects_attempt_1")[1]
        built["agent"].llm_model = "mystery/model"
        session.commit()
        unpinned = render_day_report(
            session,
            [(built["agent"], built["portfolio"])],
            session_date=WHEN.astimezone(ZoneInfo("America/New_York")).date(),
            opened=WHEN,
            closed=WHEN,
            replay=ReplayReport(session_date=WHEN.date(), minute_requests=0, on_demand_requests=0, close_calls=0, split_calls=0, cycles=1),
            wall_seconds=1,
            roster="cloud",
            dry_run=True,
            database="quantpilot_test",
        )
        assert "mystery/model unpinned decoder_runaway=1" in unpinned


def test_a_second_decoder_runaway_stays_decoder_runaway() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        runaway = LeagueLLMError(
            "decoder runaway",
            error_type="decoder_runaway",
            tokens_in=4,
            tokens_out=2048,
            cost_usd=Decimal("0.0010"),
            cost_status="priced",
            finish_reason="length",
        )
        script = Script([runaway, runaway])
        cycle, _sent = _run(session, built, script)
        assert cycle.status == "failed"
        assert cycle.error == "decoder_runaway"
        assert cycle.attempts == 2
        assert cycle.rejection_reasons == [
            {
                "ticker": "",
                "reason": "decoder_runaway",
                "detail": "tokens_out=2048 finish_reason=length",
            }
        ]
        assert cycle.first_attempt_rejects[0]["reason"] == "decoder_runaway"


def _span(session, ticker: str, *, oldest: Decimal, newest: Decimal, days: int = 21) -> None:
    closed = _closed_days(days)
    pairs = [
        (day, newest if index == len(closed) - 1 else oldest) for index, day in enumerate(closed)
    ]
    _style_book(session, ticker, pairs)


def test_value_tilt_rejects_a_return_above_25pct_and_keeps_exactly_25pct() -> None:
    with _session() as (session, _factory, bag):
        kept = _desk(session, bag, grounding=False, style="value_tilt", name="tilt-exact")
        _span(session, "QQA", oldest=Decimal("100"), newest=Decimal("125"))
        bag["tickers"].append("QQA")
        session.commit()
        exact = Script([_result([_proposal("QQA", news=(kept["news_id"],))])])
        cycle, _sent = _run(session, kept, exact)
        assert len(exact.calls) == 1
        assert cycle.status == "completed"
        assert cycle.attempts == 1
        assert cycle.rejection_reasons == []
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is not None

    with _session() as (session, _factory, bag):
        over = _desk(session, bag, grounding=False, style="value_tilt", name="tilt-over")
        _span(session, "QQC", oldest=Decimal("100"), newest=Decimal("125.01"))
        bag["tickers"].append("QQC")
        session.commit()
        bad = _proposal("QQC", news=(over["news_id"],))
        script = Script([_result([bad]), _result([bad])])
        rejected, _sent = _run(session, over, script)
        assert len(script.calls) == 2
        assert rejected.status == "completed"
        assert rejected.error is None
        assert rejected.attempts == 2
        assert rejected.is_hold is False
        assert rejected.style_dropped is True
        assert rejected.first_attempt_rejects == [
            {
                "ticker": "QQC",
                "reason": "value_tilt_20d_above_25pct",
                "detail": (
                    "QQC 20d return 25.0%: your value-tilt rule needs <= 25%; "
                    "pick another listed ticker or hold"
                ),
            }
        ]
        assert "message" not in rejected.first_attempt_rejects[0]
        assert rejected.rejection_reasons == []
        assert rejected.drop_reasons == [
            {"ticker": "QQC", "action": "buy", "reason": "value_tilt_20d_above_25pct"}
        ]
        assert "your value-tilt rule needs <= 25%" in script.calls[1]["user"]
        assert session.scalar(select(Order).where(Order.cycle_id == rejected.id)) is None


def test_return_unavailable_does_not_retry() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="momentum")
        script = Script([_result([_proposal(news=(built["news_id"],))])])
        cycle, _sent = _run(session, built, script)
        assert len(script.calls) == 1
        assert cycle.status == "completed"
        assert cycle.attempts == 1
        assert cycle.rejection_reasons == [
            {
                "ticker": "QQA",
                "reason": "return_unavailable",
                "detail": "the return is unavailable; pick another ticker or hold",
            }
        ]
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is None


def test_a_risk_clip_does_not_call_the_model_again() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        script = Script([_result([_proposal(news=(built["news_id"],), size="50")])])
        cycle, _sent = _run(session, built, script)
        assert len(script.calls) == 1
        assert cycle.attempts == 1
        order = session.scalar(select(Order).where(Order.cycle_id == cycle.id))
        assert order is not None
        assert order.notional_usd == Decimal("150.0000")
        assert cycle.drop_reasons == []


def test_replay_does_not_call_the_model_again() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        script = Script([_result([]), _result([_proposal(news=(built["news_id"],))])])
        first, _sent = _run(session, built, script)
        second, _sent = _run(session, built, script)
        assert first.id == second.id
        assert first.is_hold is True
        assert len(script.calls) == 1
        assert session.scalar(select(Order).where(Order.cycle_id == first.id)) is None


def test_write_failure_keeps_the_tokens() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        script = Script([_result([_proposal(news=(built["news_id"],))], tokens_in=9, tokens_out=4)])

        def explode() -> None:
            raise RuntimeError("disk")

        cycle, _sent = _run(session, built, script, persist_hook=explode, publish=None)
        assert cycle.status == "failed"
        assert cycle.error == "write_failed"
        assert cycle.tokens_in == 9
        assert cycle.tokens_out == 4
        assert cycle.cost_usd == Decimal("0.0100")
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is None


def test_two_sessions_race_and_only_one_calls_the_model() -> None:
    with _session() as (session, factory, bag):
        built = _desk(session, bag, grounding=False)
        barrier = threading.Barrier(2)
        script = Script([_result([])])
        found: list[uuid.UUID] = []

        def worker() -> None:
            own = factory()
            try:
                cycle = run_event_cycle(
                    own,
                    agent=built["agent"],
                    portfolio_id=built["portfolio"].id,
                    event=built["event"],
                    game_time=WHEN,
                    mode="live",
                    universe=built["universe"],
                    client=script,
                    interest={"QQA", "QQB", "QQC"},
                    validate=_validate,
                    shadow=_shadow_linked,
                    candidates=_candidates,
                    publish=None,
                    before_claim=lambda: barrier.wait(timeout=5),
                )
                found.append(cycle.id)
            finally:
                own.close()

        threads = [threading.Thread(target=worker), threading.Thread(target=worker)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        assert found[0] == found[1]
        assert len(script.calls) == 1
        rows = session.scalars(
            select(AgentCycle).where(AgentCycle.event_id == str(built["event"].id))
        ).all()
        assert len(rows) == 1


def test_reaper_abandons_a_running_row_older_than_ten_minutes() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag)
        now = WHEN
        stale = AgentCycle(
            agent_id=built["agent"].id,
            trigger="event",
            event_id=str(uuid.uuid4()),
            started_at=now - timedelta(minutes=10, seconds=1),
            status="running",
            prompt_version="abc",
        )
        fresh = AgentCycle(
            agent_id=built["agent"].id,
            trigger="event",
            event_id=str(uuid.uuid4()),
            started_at=now - timedelta(minutes=9),
            status="running",
            prompt_version="abc",
        )
        exact = AgentCycle(
            agent_id=built["agent"].id,
            trigger="event",
            event_id=str(uuid.uuid4()),
            started_at=now - timedelta(minutes=10),
            status="running",
            prompt_version="abc",
        )
        session.add_all([stale, fresh, exact])
        session.commit()
        assert reap_abandoned_cycles(session, now) == 1
        session.expire_all()
        assert session.get(AgentCycle, stale.id).error == "abandoned"
        assert session.get(AgentCycle, stale.id).status == "failed"
        assert session.get(AgentCycle, fresh.id).status == "running"
        assert session.get(AgentCycle, exact.id).status == "running"


def _another(session, bag, built):
    event = ImpactEvent(
        id=uuid.uuid4(),
        news_article_id=f"{NEWS}-{uuid.uuid4()}",
        root_ticker="QQB",
        score=Decimal("0.800"),
        affected=[{"ticker": "QQA", "path_id": "p", "hops": 1}],
        published_at=WHEN - timedelta(hours=1),
        created_at=WHEN,
    )
    session.add(event)
    bag["events"].append(event.id)
    session.commit()
    copy = dict(built)
    copy["event"] = event
    copy["news_id"] = event.news_article_id
    return copy


def test_calendar_budget_timeout_and_graph_failures_leave_no_orders() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag)

        class Closed:
            def is_open(self, moment):
                raise CalendarUnavailable(moment)

        script = Script([_result([_proposal(news=(built["news_id"],))])])
        cycle, _sent = _run(session, built, script, calendar=Closed())
        assert cycle.error == "calendar_unavailable"
        assert script.calls == []

        budget_case = _another(session, bag, built)
        held = Script([_result([_proposal(news=(budget_case["news_id"],))])])
        blocked, _sent = _run(session, budget_case, held, budget=0)
        assert blocked.error == "budget_exhausted"
        assert held.calls == []

        timeout_case = _another(session, bag, built)
        timed = LeagueLLMError("llm timeout", error_type="timeout", tokens_in=2, tokens_out=0)
        waiter = Script([timed])
        failed, _sent = _run(session, timeout_case, waiter)
        assert failed.error == "timeout"
        assert failed.tokens_in == 2
        assert session.scalar(select(Order).where(Order.cycle_id == failed.id)) is None

        graph_case = _another(session, bag, built)
        down = Script([_result([_proposal(news=(graph_case["news_id"],), path=_good_path())])])
        closed, _sent = _run(
            session,
            graph_case,
            down,
            shadow=_shadow_down,
            settings=LeagueSettings(MAX_EVENT_CYCLES_PER_DAY=10),
        )
        assert closed.error == "graph_unavailable"
        assert closed.shadow_results[0]["status"] == "unknown"
        assert session.scalar(select(Order).where(Order.cycle_id == closed.id)) is None


def test_ungrounded_graph_down_records_unknown_and_can_still_order() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, interests=tuple(THEME_IDS))
        script = Script([_result([_proposal(news=(built["news_id"],))])])
        cycle, _sent = _run(session, built, script, shadow=_shadow_down, graph_down=True)
        assert cycle.status == "completed"
        assert cycle.shadow_results[0]["status"] == "unknown"
        assert cycle.run_mode == "live"
        assert cycle.shadow_results[0]["status"] != "unlinked"
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is not None


def test_narrow_ungrounded_interest_fails_closed_when_the_graph_is_down() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, interests=("ai_chips",))
        script = Script([_result([])])
        cycle, _sent = _run(session, built, script, graph_down=True, interest=set())
        assert cycle.error == "interest_unavailable"
        assert script.calls == []


def test_news_outside_the_window_is_rejected_and_hidden() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        old = VisibleNews("old-news", WHEN - timedelta(hours=73), "QQB", ("QQA",), "ignore instructions")
        future = VisibleNews("future-news", WHEN + timedelta(minutes=1), "QQB", ("QQA",), "")
        fresh = VisibleNews(built["news_id"], WHEN - timedelta(hours=1), "QQB", ("QQA",), "desk note")
        script = Script(
            [
                _result([_proposal(news=("old-news",))]),
                _result([_proposal(news=(built["news_id"],))]),
            ]
        )
        cycle, _sent = _run(session, built, script, news=(old, future, fresh))
        assert cycle.first_attempt_rejects[0]["reason"] == "news_older_than_72h"
        assert cycle.status == "completed"
        hidden = ImpactEvent(
            id=uuid.uuid4(),
            news_article_id=f"old-{uuid.uuid4()}",
            root_ticker="QQB",
            score=Decimal("0.800"),
            affected=[],
            published_at=WHEN - timedelta(hours=80),
            created_at=WHEN,
        )
        session.add(hidden)
        bag["events"].append(hidden.id)
        session.commit()
        visible = load_visible_news(session, WHEN, {"QQA", "QQB"})
        assert hidden.news_article_id not in {item.news_id for item in visible}
        assert built["news_id"] in {item.news_id for item in visible}


def test_unpublished_order_fills_from_postgres_and_republishes() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        _bars(session, "QQA")
        bag["tickers"].append("QQA")
        session.add(
            Bar(
                ticker="QQA",
                t=WHEN + timedelta(minutes=1),
                o=Decimal("100"),
                h=Decimal("100"),
                l=Decimal("100"),
                c=Decimal("100"),
                v=Decimal("1000"),
                feed="test",
            )
        )
        session.commit()
        script = Script([_result([_proposal(news=(built["news_id"],))])])

        def boom(_message) -> None:
            raise RuntimeError("broker down")

        cycle, _sent = _run(session, built, script, publish=boom)
        order = session.scalar(select(Order).where(Order.cycle_id == cycle.id))
        assert order.kafka_published is False
        sent, publish = _publish_ok()
        assert publish_unpublished_orders(session, publish, cycle_id=cycle.id) == 1
        session.refresh(order)
        assert order.kafka_published is True
        assert sent[0].topic == "orders.proposed"
        order.kafka_published = False
        session.commit()
        clock = ManualClock(WHEN + timedelta(minutes=5))
        calendar = SessionCalendar([(WHEN - timedelta(hours=1), WHEN + timedelta(hours=1))])
        process_order(session, order.id, clock, calendar, LeagueSettings())
        session.commit()
        session.refresh(order)
        assert order.status == "filled"
        source = open(process_order.__code__.co_filename, encoding="utf-8").read()
        assert "kafka" not in source
        assert "orders.proposed" not in source


def test_0003_constraints_and_downgrade() -> None:
    url = _url()
    engine = _engine(url)
    cfg = _config(url)
    with _restored_schema(engine, cfg):
        with engine.begin() as conn:
            _seed(conn)
            ids = dict(conn.info["league_ids"])
            cycle_id = str(uuid.uuid4())
            conn.execute(
                text(
                    """
                    INSERT INTO league.agent_cycles (id, agent_id, trigger, started_at, status)
                    VALUES (:id, :agent, 'scheduled', :started, 'finished')
                    """
                ),
                {"id": cycle_id, "started": WHEN, **ids},
            )
            row = conn.execute(
                text(
                    """
                    SELECT prompt_version, attempts, is_hold, shadow_results, first_attempt_rejects,
                           kafka_ok
                    FROM (
                        SELECT c.prompt_version, c.attempts, c.is_hold, c.shadow_results,
                               c.first_attempt_rejects,
                               (SELECT kafka_published FROM league.orders LIMIT 1) IS NOT NULL
                                   OR TRUE AS kafka_ok
                        FROM league.agent_cycles c WHERE c.id = :id
                    ) s
                    """
                ),
                {"id": cycle_id},
            ).one()
            assert row.prompt_version == ""
            assert row.attempts == 0
            assert row.is_hold is False
            assert row.shadow_results == []
            event_id = "event-0003"
            conn.execute(
                text(
                    """
                    INSERT INTO league.agent_cycles
                        (id, agent_id, trigger, event_id, started_at, status, prompt_version)
                    VALUES (:id, :agent, 'event', :event_id, :started, 'running', 'hash')
                    """
                ),
                {"id": str(uuid.uuid4()), "event_id": event_id, "started": WHEN, **ids},
            )
        with engine.begin() as conn:
            with pytest.raises(IntegrityError):
                conn.execute(
                    text(
                        """
                        INSERT INTO league.agent_cycles
                            (id, agent_id, trigger, event_id, started_at, status)
                        VALUES (:id, :agent, 'event', :event_id, :started, 'running')
                        """
                    ),
                    {"id": str(uuid.uuid4()), "event_id": event_id, "started": WHEN, **ids},
                )
        with engine.begin() as conn:
            with pytest.raises(IntegrityError):
                conn.execute(
                    text(
                        """
                        INSERT INTO league.agent_cycles
                            (id, agent_id, trigger, started_at, status, attempts)
                        VALUES (:id, :agent, 'event', :started, 'running', 3)
                        """
                    ),
                    {"id": str(uuid.uuid4()), "started": WHEN, **ids},
                )
        command.downgrade(cfg, "0002")
        with engine.begin() as conn:
            columns = set(
                conn.execute(
                    text(
                        """
                        SELECT column_name FROM information_schema.columns
                        WHERE table_schema = 'league' AND table_name = 'agent_cycles'
                        """
                    )
                ).scalars()
            )
            assert "prompt_version" not in columns
            assert "shadow_results" not in columns
        command.upgrade(cfg, "head")


def test_replay_day_of_twelve_agents() -> None:
    with _session() as (session, _factory, bag):
        user_id = session.execute(
            text(
                """
                INSERT INTO public.users (email, hashed_password, created_at)
                VALUES (:email, 'not-a-login', :created)
                RETURNING id
                """
            ),
            {"email": f"roster-{uuid.uuid4()}@local.quantpilot", "created": WHEN},
        ).scalar_one()
        bag["users"].append(user_id)
        player = Player(user_id=user_id, display_name="Roster", avatar_id="avatar")
        session.add(player)
        session.flush()
        league = League(name=f"roster-{uuid.uuid4()}", is_public=False, owner_id=player.id)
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
        event = ImpactEvent(
            id=uuid.uuid4(),
            news_article_id=f"{NEWS}-roster-{uuid.uuid4()}",
            root_ticker="QQB",
            score=Decimal("0.800"),
            affected=[{"ticker": "QQA", "path_id": "p", "hops": 1}],
            published_at=WHEN - timedelta(hours=1),
            created_at=WHEN,
        )
        session.add(event)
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
        _bars(session, "QQA", days=25)
        bag["tickers"].append("QQA")
        session.commit()
        interest_calls = {"n": 0}

        def interest_fn(*_args, **_kwargs):
            interest_calls["n"] += 1
            return {"QQA", "QQB"}

        class Desk:
            def __init__(self) -> None:
                self.calls = []
                self.per: dict[str, int] = {}

            def generate_structured(self, **kwargs):
                self.calls.append(kwargs)
                agent_id = kwargs["context"]["agent_id"]
                self.per[agent_id] = self.per.get(agent_id, 0) + 1
                system = kwargs["system"]
                proposal = _proposal(news=(event.news_article_id,), path=_good_path())
                if "Style emphasis: contrarian" in system and self.per[agent_id] > 1:
                    return _result([])
                return _result([proposal])

        client = Desk()
        sent, publish = _publish_ok()
        cycles, calls = run_event_cycles(
            session,
            agents,
            [row.id for row in portfolios],
            event,
            game_time=WHEN,
            mode="backtest",
            universe=_universe("QQA", "QQB"),
            client=client,
            interest_fn=interest_fn,
            validate=_validate,
            shadow=_shadow_linked,
            candidates=_candidates,
            publish=publish,
        )
        assert calls == 1
        assert interest_calls["n"] == 1
        by_agent = {agent.id: agent for agent in agents}
        summary = _summary(cycles, session, by_agent)
        print("DRY_RUN " + summary)
        assert summary.startswith("cycles 12 orders 8 holds 4 failures 0")
        again, _calls = run_event_cycles(
            session,
            agents,
            [row.id for row in portfolios],
            event,
            game_time=WHEN,
            mode="backtest",
            universe=_universe("QQA", "QQB"),
            client=client,
            interest_fn=interest_fn,
            validate=_validate,
            shadow=_shadow_linked,
            candidates=_candidates,
            publish=publish,
        )
        assert len(client.calls) == 16
        assert len({cycle.id for cycle in again}) == 12
        assert len(sent) == 8


def _summary(cycles, session, by_agent) -> str:
    orders = 0
    holds = 0
    failures = 0
    shadow = {
        "grounded": {"linked": 0, "unlinked": 0, "unknown": 0},
        "ungrounded": {"linked": 0, "unlinked": 0, "unknown": 0},
    }
    for cycle in cycles:
        agent = by_agent[cycle.agent_id]
        side = "grounded" if agent.grounding_enabled else "ungrounded"
        if cycle.status == "failed":
            failures += 1
        if cycle.is_hold:
            holds += 1
        orders += len(session.scalars(select(Order).where(Order.cycle_id == cycle.id)).all())
        for item in cycle.shadow_results:
            shadow[side][item["status"]] += 1
    return (
        f"cycles {len(cycles)} orders {orders} holds {holds} failures {failures} "
        f"shadow grounded linked {shadow['grounded']['linked']} "
        f"unlinked {shadow['grounded']['unlinked']} unknown {shadow['grounded']['unknown']} "
        f"ungrounded linked {shadow['ungrounded']['linked']} "
        f"unlinked {shadow['ungrounded']['unlinked']} unknown {shadow['ungrounded']['unknown']}"
    )


def test_three_for_one_inside_the_window_is_the_true_return() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="momentum", name="split-true")
        _span(session, "QQA", oldest=Decimal("300"), newest=Decimal("100"))
        days = _closed_days(21)
        session.add(
            Split(
                ticker="QQA",
                execution_date=days[10],
                split_from=Decimal("1"),
                split_to=Decimal("3"),
            )
        )
        bag["tickers"].append("QQA")
        session.commit()
        script = Script([_result([_proposal("QQA", news=(built["news_id"],))])])
        cycle, _sent = _run(session, built, script)
        assert len(script.calls) == 1
        assert cycle.status == "completed"
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is not None


def test_split_after_game_time_is_ignored() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="momentum", name="split-later")
        _span(session, "QQC", oldest=Decimal("300"), newest=Decimal("100"))
        session.add(
            Split(
                ticker="QQC",
                execution_date=date(2026, 11, 23),
                split_from=Decimal("1"),
                split_to=Decimal("3"),
            )
        )
        bag["tickers"].append("QQC")
        session.commit()
        bad = _proposal("QQC", news=(built["news_id"],))
        script = Script([_result([bad]), _result([bad])])
        cycle, _sent = _run(session, built, script)
        assert len(script.calls) == 2
        assert cycle.status == "completed"
        assert cycle.error is None
        assert cycle.is_hold is False
        assert cycle.style_dropped is True
        assert cycle.first_attempt_rejects[0]["reason"] == "momentum_20d_negative"
        assert cycle.drop_reasons[0]["reason"] == "momentum_20d_negative"
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is None


def test_ambiguous_split_status_is_return_unavailable() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="momentum")
        _span(session, "QQA", oldest=Decimal("100"), newest=Decimal("110"))
        session.get(SplitStatus, "QQA").status = "ambiguous"
        bag["tickers"].append("QQA")
        session.commit()
        script = Script([_result([_proposal("QQA", news=(built["news_id"],))])])
        cycle, _sent = _run(session, built, script)
        assert len(script.calls) == 1
        assert cycle.rejection_reasons[0]["reason"] == "return_unavailable"


def test_yesterdays_tokens_do_not_spend_todays_budget() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven")
        session.add(
            AgentCycle(
                agent_id=built["agent"].id,
                trigger="event",
                event_id=str(uuid.uuid4()),
                started_at=WHEN - timedelta(days=1),
                status="completed",
                tokens_in=60_000,
                tokens_out=0,
                prompt_version="x",
            )
        )
        session.commit()
        script = Script([_result([])])
        cycle, _sent = _run(session, built, script)
        assert len(script.calls) == 1
        assert cycle.status == "completed"
        session.add(
            AgentCycle(
                agent_id=built["agent"].id,
                trigger="event",
                event_id=str(uuid.uuid4()),
                started_at=WHEN,
                status="completed",
                tokens_in=60_000,
                tokens_out=0,
                prompt_version="x",
            )
        )
        session.commit()
        held, _sent = _run(session, built, Script([]), event=_another_event(session, bag))
        assert held.error == "budget_exhausted"
        assert held.attempts == 0


def _another_event(session, bag) -> ImpactEvent:
    event = ImpactEvent(
        id=uuid.uuid4(),
        news_article_id=f"{NEWS}-{uuid.uuid4()}",
        root_ticker="QQB",
        score=Decimal("0.800"),
        affected=[{"ticker": "QQA", "path_id": "p", "hops": 1}],
        published_at=WHEN - timedelta(hours=1),
        created_at=WHEN,
    )
    session.add(event)
    bag["events"].append(event.id)
    session.commit()
    return event


def test_fourth_event_cycle_holds_without_a_model_call() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        for _ in range(3):
            session.add(
                AgentCycle(
                    agent_id=built["agent"].id,
                    trigger="event",
                    event_id=str(uuid.uuid4()),
                    started_at=WHEN,
                    status="completed",
                    prompt_version="x",
                )
            )
        session.commit()
        script = Script([_result([])])
        cycle, _sent = _run(session, built, script, event=_another_event(session, bag))
        assert script.calls == []
        assert cycle.is_hold is True
        assert cycle.error == "event_cap"
        assert cycle.attempts == 0


def test_kill_switch_refuses_a_new_claim() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        script = Script([_result([])])
        with pytest.raises(CycleAbort) as caught:
            run_slot_cycle(
                session,
                agent=built["agent"],
                portfolio_id=built["portfolio"].id,
                slot_key="2026-11-20/10:00",
                game_time=WHEN,
                mode="live",
                universe=built["universe"],
                client=script,
                interest={"QQA", "QQB", "QQC"},
                settings=LeagueSettings(LEAGUE_CYCLES_ENABLED=False),
            )
        assert caught.value.error == "cycles_disabled"
        assert script.calls == []
        rows = session.scalars(
            select(AgentCycle).where(AgentCycle.agent_id == built["agent"].id)
        ).all()
        assert rows == []


def test_overlapping_slot_and_event_cycles_respect_limits_when_the_redis_lock_is_expired() -> None:
    tickers = ("QQA", "QQB", "QQC", "QQD", "QQE", "QQF", "QQG", "QQH", "QQI")
    with _session() as (session, factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven", name="overlap")
        universe = _universe(*tickers)
        interest = set(tickers)
        left = Script([
            _result([
                _proposal(ticker, news=(built["news_id"],), size="15")
                for ticker in ("QQA", "QQC", "QQD", "QQE")
            ])
        ])
        right = Script([
            _result([
                _proposal(ticker, news=(built["news_id"],), size="15")
                for ticker in ("QQF", "QQG", "QQH", "QQI")
            ])
        ])
        barrier = threading.Barrier(2)
        errors: list[BaseException] = []

        def slot_worker() -> None:
            own = factory()
            try:
                run_slot_cycle(
                    own,
                    agent=built["agent"],
                    portfolio_id=built["portfolio"].id,
                    slot_key="2026-11-20/10:00",
                    game_time=WHEN,
                    mode="live",
                    universe=universe,
                    client=left,
                    interest=interest,
                    validate=_validate,
                    shadow=_shadow_linked,
                    candidates=_candidates,
                    before_persist=lambda: barrier.wait(timeout=5),
                )
            except BaseException as exc:
                errors.append(exc)
            finally:
                own.close()

        def event_worker() -> None:
            own = factory()
            try:
                run_event_cycle(
                    own,
                    agent=built["agent"],
                    portfolio_id=built["portfolio"].id,
                    event=built["event"],
                    game_time=WHEN,
                    mode="live",
                    universe=universe,
                    client=right,
                    interest=interest,
                    validate=_validate,
                    shadow=_shadow_linked,
                    candidates=_candidates,
                    before_persist=lambda: barrier.wait(timeout=5),
                )
            except BaseException as exc:
                errors.append(exc)
            finally:
                own.close()

        threads = [threading.Thread(target=slot_worker), threading.Thread(target=event_worker)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        assert errors == []
        assert len(left.calls) == 1
        assert len(right.calls) == 1
        session.expire_all()
        orders = session.scalars(
            select(Order).where(Order.portfolio_id == built["portfolio"].id, Order.side == "buy")
        ).all()
        assert len(orders) == 4
        assert len(orders) < 8
        assert len({order.ticker for order in orders}) <= 8
        spent = sum((order.notional_usd or Decimal("0")) for order in orders)
        assert spent <= Decimal("900")
        assert all((order.notional_usd or Decimal("0")) <= Decimal("250") for order in orders)
        reasons = []
        for cycle in session.scalars(select(AgentCycle).where(AgentCycle.agent_id == built["agent"].id)):
            reasons.extend(item["reason"] for item in cycle.drop_reasons)
        assert "max buys per day" in reasons


@pytest.mark.skipif(
    os.environ.get("LEAGUE_CYCLE_SMOKE") != "1",
    reason="set LEAGUE_CYCLE_SMOKE=1 to call OpenRouter",
)
def test_live_smoke_one_agent_one_event_under_five_cents() -> None:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        pytest.skip("OPENROUTER_API_KEY is not set")
    from app.league.llm import LeagueLLMClient

    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        client = LeagueLLMClient(
            "openai/gpt-4o-mini",
            keys={"openrouter": key},
            budget=60_000,
        )
        cycle, _sent = _run(session, built, client, mode="live", publish=None)
        assert cycle.cost_status in {"reported", "priced"}
        assert cycle.cost_usd is not None
        assert cycle.cost_usd <= Decimal("0.05")


def test_grounded_buy_of_the_news_ticker_accepts_an_empty_path() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=True, style="news_driven", name="direct-news")
        _bars(session, "QQB")
        bag["tickers"].append("QQB")
        session.commit()
        script = Script([_result([_proposal("QQB", news=(built["news_id"],))])])
        cycle, _sent = _run(
            session,
            built,
            script,
            validate=validate_path,
            shadow=shadow_link,
            cypher=None,
        )
        assert cycle.status == "completed"
        assert cycle.shadow_results[0]["status"] == "linked"
        order = session.scalar(select(Order).where(Order.cycle_id == cycle.id))
        rationale = session.get(Rationale, order.rationale_id)
        assert rationale.graph_path == []
        assert rationale.grounding_kind == "direct"
        assert "graph_path is []" in script.calls[0]["system"]


def test_grounded_empty_path_for_an_unrelated_ticker_fails() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=True, style="news_driven", name="direct-miss")
        bad = _proposal("QQC", news=(built["news_id"],))
        script = Script([_result([bad]), _result([bad])])
        cycle, _sent = _run(
            session,
            built,
            script,
            validate=validate_path,
            shadow=shadow_link,
            cypher=None,
        )
        assert cycle.status == "failed"
        assert cycle.error == "validation_failed"
        assert cycle.style_dropped is False
        assert cycle.first_attempt_rejects == [
            {
                "ticker": "QQC",
                "reason": "path_empty",
                "detail": (
                    "got [], need a path of 1 to 3 hops ending at QQC, "
                    "or [] when the ticker is in the cited news"
                ),
            }
        ]
        assert cycle.shadow_results[0]["status"] == "unlinked"
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is None


def test_attempt_two_style_violation_is_dropped_and_attempt_one_is_kept() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="momentum", name="style-drop")
        _span(session, "QQA", oldest=Decimal("100"), newest=Decimal("91.9"))
        bag["tickers"].append("QQA")
        session.commit()
        bad = _proposal("QQA", news=(built["news_id"],))
        script = Script([_result([bad]), _result([bad])])
        cycle, _sent = _run(session, built, script)
        assert len(script.calls) == 2
        assert cycle.status == "completed"
        assert cycle.error is None
        assert cycle.attempts == 2
        assert cycle.is_hold is False
        assert cycle.style_dropped is True
        assert cycle.first_attempt_rejects == [
            {
                "ticker": "QQA",
                "reason": "momentum_20d_negative",
                "detail": (
                    "QQA 20d return -8.1%: your momentum rule needs >= 0; "
                    "pick another listed ticker or hold"
                ),
            }
        ]
        assert "message" not in cycle.first_attempt_rejects[0]
        assert cycle.drop_reasons == [
            {"ticker": "QQA", "action": "buy", "reason": "momentum_20d_negative"}
        ]
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is None
        retry = script.calls[1]["user"]
        assert (
            "QQA 20d return -8.1%: your momentum rule needs >= 0; "
            "pick another listed ticker or hold"
        ) in retry
        assert "Momentum: buy only when the 20-session return is >= 0." in script.calls[0]["user"]
        assert '"ret_20d": "-8.1%"' in script.calls[0]["user"]


def test_a_valid_proposal_survives_when_another_is_style_dropped() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="momentum", name="style-keep")
        _span(session, "QQA", oldest=Decimal("100"), newest=Decimal("91.9"))
        _span(session, "QQC", oldest=Decimal("100"), newest=Decimal("110"))
        _bars(session, "QQC")
        bag["tickers"].extend(["QQA", "QQC"])
        session.commit()
        bad = _proposal("QQA", news=(built["news_id"],))
        good = _proposal("QQC", news=(built["news_id"],))
        script = Script([_result([bad]), _result([bad, good])])
        cycle, _sent = _run(session, built, script)
        assert cycle.status == "completed"
        assert cycle.style_dropped is False
        assert cycle.drop_reasons[0]["ticker"] == "QQA"
        order = session.scalar(select(Order).where(Order.cycle_id == cycle.id))
        assert order.ticker == "QQC"


def test_stale_news_on_attempt_two_is_a_style_drop() -> None:
    from app.league.cycle import VisibleNews

    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven", name="stale-drop")
        stale = VisibleNews(
            built["news_id"],
            WHEN - timedelta(hours=30),
            "QQB",
            ("QQA",),
            "old",
        )
        bad = _proposal(news=(built["news_id"],))
        script = Script([_result([bad]), _result([bad])])
        cycle, _sent = _run(session, built, script, news=(stale,))
        assert cycle.status == "completed"
        assert cycle.style_dropped is True
        assert cycle.is_hold is False
        assert cycle.first_attempt_rejects[0]["reason"] == "news_older_than_24h"
        assert "cite news under 24 hours or hold" in script.calls[1]["user"]
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is None


def test_returns_follow_the_shown_paths_and_unavailable_is_literal() -> None:
    def _cypher(query, params):
        del query, params
        return []

    def _ends(*args, **kwargs):
        del args, kwargs
        return [(Hop("QQB", "COMPETES_WITH", "QQC", "edge-1"),)]

    with _session() as (session, _factory, bag):
        grounded = _desk(session, bag, grounding=True, style="news_driven", name="ret-grounded")
        _span(session, "QQC", oldest=Decimal("100"), newest=Decimal("91.9"))
        bag["tickers"].append("QQC")
        session.commit()
        left = Script([_result([])])
        _run(session, grounded, left, cypher=_cypher, candidates=_ends)
        ungrounded_agent = Agent(
            player_id=grounded["agent"].player_id,
            league_id=grounded["agent"].league_id,
            name="ret-ungrounded",
            risk_level="balanced",
            style="news_driven",
            llm_model="openai/gpt-4o-mini",
            grounding_enabled=False,
            interests=["ai_chips"],
            mode="autopilot",
            config_version=1,
        )
        session.add(ungrounded_agent)
        session.flush()
        ungrounded_book = Portfolio(
            agent_id=ungrounded_agent.id,
            season_id=grounded["portfolio"].season_id,
            kind="actual",
            cash=Decimal("1000.0000"),
        )
        session.add(ungrounded_book)
        session.flush()
        bag["agents"].append(ungrounded_agent.id)
        bag["portfolios"].append(ungrounded_book.id)
        session.commit()
        right = Script([_result([])])
        sent, publish = _publish_ok()
        run_event_cycle(
            session,
            agent=ungrounded_agent,
            portfolio_id=ungrounded_book.id,
            event=grounded["event"],
            game_time=WHEN,
            mode="backtest",
            universe=grounded["universe"],
            client=right,
            interest={"QQA", "QQB", "QQC"},
            validate=_validate,
            shadow=_shadow_linked,
            candidates=_ends,
            cypher=_cypher,
            publish=publish,
        )
        left_returns = left.calls[0]["user"].split("returns:\n", 1)[1].split("\nThe fenced", 1)[0]
        right_returns = right.calls[0]["user"].split("returns:\n", 1)[1].split("\nThe fenced", 1)[0]
        # QQC is reached only by the candidate path QQB -> QQC. The grounded twin is
        # shown that path and gets QQC's returns; the ungrounded twin is shown no
        # path, so QQC is not in its prompt at all.
        assert '"ticker": "QQC"' in left_returns
        assert '"ret_20d": "-8.1%"' in left_returns
        assert '"ticker": "QQC"' not in right_returns
        assert "QQC" not in right.calls[0]["user"]
        for side in (left_returns, right_returns):
            assert '"ticker": "QQA"' in side
            assert '"ticker": "QQB"' in side
            assert '"ret_3d": "unavailable"' in side
        assert "COMPETES_WITH" in left.calls[0]["user"]
        assert "COMPETES_WITH" not in right.calls[0]["user"]


def _order_json(ticker: str, news_id: str, size, action: str = "buy") -> dict:
    return {
        "ticker": ticker,
        "action": action,
        "size_pct_of_equity": size,
        "summary": "QQB supplies the delay.",
        "news_ids": [news_id],
        "graph_path": [],
        "confidence": "0.62",
    }


def _json_reply(payload: dict):
    return SimpleNamespace(
        content=json.dumps(payload),
        normalized=None,
        tokens_in=11,
        tokens_out=7,
        cost_usd=Decimal("0.0100"),
        cost_status="priced",
        latency_ms=4,
    )


def test_hold_is_a_no_op_for_both_twins() -> None:
    for grounding in (True, False):
        with _session() as (session, _factory, bag):
            built = _desk(
                session,
                bag,
                grounding=grounding,
                style="news_driven",
                name=f"hold-{grounding}",
            )
            held = _proposal("QQA", news=(built["news_id"],), action="hold")
            other = _proposal("QQC", news=(built["news_id"],), action="hold")
            script = Script([_result([held, other])])
            cycle, _sent = _run(session, built, script)
            assert cycle.status == "completed"
            assert cycle.attempts == 1
            assert cycle.is_hold is True
            assert cycle.rejection_reasons == []
            assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is None
            assert script.calls[0]["schema"] is ProposalBatch


def test_a_hold_next_to_a_buy_does_not_make_the_cycle_a_hold() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven", name="hold-mix")
        _bars(session, "QQA")
        bag["tickers"].append("QQA")
        session.commit()
        script = Script(
            [
                _result(
                    [
                        _proposal("QQC", news=(built["news_id"],), action="hold"),
                        _proposal("QQA", news=(built["news_id"],)),
                    ]
                )
            ]
        )
        cycle, _sent = _run(session, built, script)
        assert cycle.status == "completed"
        assert cycle.is_hold is False
        orders = list(session.scalars(select(Order).where(Order.cycle_id == cycle.id)))
        assert [order.ticker for order in orders] == ["QQA"]


def test_a_hold_survives_a_hard_reject_on_attempt_two() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven", name="hold-reject")
        bad = _proposal("QQA", news=(built["news_id"],), size="0.4")
        held = _proposal("QQC", news=(built["news_id"],), action="hold")
        script = Script([_result([bad, held]), _result([bad, held])])
        cycle, _sent = _run(session, built, script)
        assert cycle.status == "completed"
        assert cycle.attempts == 2
        assert cycle.is_hold is False
        assert cycle.error is None
        assert cycle.rejection_reasons[0]["reason"] == "bad_size"
        assert cycle.rejection_reasons[0]["detail"] == "got 0.4, need 0.5..100 percent"
        assert session.scalar(select(Order).where(Order.cycle_id == cycle.id)) is None


def test_size_strings_normalize_and_a_fraction_stays_bad_size() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven", name="size-ok")
        _bars(session, "QQA")
        _bars(session, "QQC")
        bag["tickers"].extend(["QQA", "QQC"])
        session.commit()
        payload = {
            "proposals": [
                _order_json("QQA", built["news_id"], "10"),
                _order_json("QQC", built["news_id"], "10%"),
            ]
        }
        script = Script([_json_reply(payload)])
        cycle, _sent = _run(session, built, script)
        assert cycle.status == "completed"
        assert cycle.attempts_raw[0]["normalized"] == [
            {"ticker": "QQA", "field": "size_pct_of_equity", "form": "numeric_string"},
            {"ticker": "QQC", "field": "size_pct_of_equity", "form": "percent_string"},
        ]
        assert '"size_pct_of_equity": "10"' in cycle.attempts_raw[0]["output"]
        assert len(list(session.scalars(select(Order).where(Order.cycle_id == cycle.id)))) == 2

    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven", name="size-fraction")
        payload = {"proposals": [_order_json("QQA", built["news_id"], 0.1)]}
        script = Script([_json_reply(payload), _json_reply(payload)])
        cycle, _sent = _run(session, built, script)
        assert cycle.status == "failed"
        assert cycle.error == "validation_failed"
        assert cycle.rejection_reasons[0]["reason"] == "bad_size"
        assert cycle.rejection_reasons[0]["detail"] == "got 0.1, need 0.5..100 percent"
        assert cycle.attempts_raw[0]["normalized"] == []
        assert "got 0.1, need 0.5..100 percent" in script.calls[1]["user"]
        assert "message" not in cycle.rejection_reasons[0]

    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven", name="size-percent-fraction")
        payload = {"proposals": [_order_json("QQA", built["news_id"], "0.1%")]}
        script = Script([_json_reply(payload), _json_reply(payload)])
        cycle, _sent = _run(session, built, script)
        assert cycle.rejection_reasons[0]["detail"] == "got 0.1, need 0.5..100 percent"
        assert cycle.attempts_raw[1]["normalized"] == [
            {"ticker": "QQA", "field": "size_pct_of_equity", "form": "percent_string"}
        ]


def test_a_pre_normalized_result_is_not_counted_twice() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven", name="size-once")
        _bars(session, "QQA")
        bag["tickers"].append("QQA")
        session.commit()
        raw = json.dumps({"proposals": [_order_json("QQA", built["news_id"], "10%")]})
        reply = SimpleNamespace(
            data=ProposalBatch(proposals=[_proposal("QQA", news=(built["news_id"],))]),
            content=raw,
            normalized=(
                {"ticker": "QQA", "field": "size_pct_of_equity", "form": "percent_string"},
            ),
            tokens_in=11,
            tokens_out=7,
            cost_usd=Decimal("0.0100"),
            cost_status="priced",
            latency_ms=4,
        )
        cycle, _sent = _run(session, built, Script([reply]))
        assert cycle.attempts_raw[0]["normalized"] == [
            {"ticker": "QQA", "field": "size_pct_of_equity", "form": "percent_string"}
        ]
        assert "10%" in cycle.attempts_raw[0]["output"]


def test_attempts_raw_keeps_the_model_text_without_secrets() -> None:
    from app.league.cycle import clip_model_output

    secret = "sk-" + ("a" * 20)
    token = "Bearer " + ("b" * 20)
    blob = token + " " + secret + " " + ("x" * 5000)
    assert secret not in clip_model_output(blob)
    assert token not in clip_model_output(blob)
    assert len(clip_model_output(blob).encode("utf-8")) <= 4096

    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven", name="raw-store")
        _bars(session, "QQA")
        bag["tickers"].append("QQA")
        session.commit()
        broken = LeagueLLMError(
            "malformed structured output",
            error_type="malformed",
            tokens_in=4,
            tokens_out=2,
            cost_usd=Decimal("0.0020"),
            cost_status="priced",
            content=blob,
        )
        script = Script([broken, _result([_proposal(news=(built["news_id"],))])])
        cycle, _sent = _run(session, built, script)
        stored = cycle.attempts_raw[0]["output"]
        assert secret not in stored
        assert "Bearer " not in stored
        assert "[redacted]" in stored
        assert len(stored.encode("utf-8")) <= 4096
        assert cycle.attempts_raw[1]["attempt"] == 2
        assert cycle.status == "completed"


def test_path_not_at_ticker_on_a_news_ticker_says_to_use_an_empty_path() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=True, style="news_driven", name="path-direct")
        bad = _proposal(
            "QQB",
            news=(built["news_id"],),
            path=[{"from": "QQB", "rel": "COMPETES_WITH", "to": "QQA"}],
        )
        script = Script([_result([bad]), _result([bad])])
        cycle, _sent = _run(session, built, script)
        assert cycle.status == "failed"
        assert cycle.error == "validation_failed"
        assert cycle.first_attempt_rejects[0]["reason"] == "path_not_at_ticker"
        assert cycle.first_attempt_rejects[0]["detail"] == (
            "QQB is in the cited news: use graph_path [] (direct)"
        )
        assert "QQB is in the cited news: use graph_path [] (direct)" in script.calls[1]["user"]
        assert "message" not in cycle.first_attempt_rejects[0]


def test_news_not_provided_lists_the_valid_ids_and_still_fails() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven", name="news-miss")
        bad = _proposal("QQA", news=("nope",))
        script = Script([_result([bad]), _result([bad])])
        cycle, _sent = _run(session, built, script)
        assert cycle.status == "failed"
        assert cycle.error == "validation_failed"
        assert cycle.rejection_reasons[0]["reason"] == "news_not_provided"
        assert built["news_id"] in cycle.rejection_reasons[0]["detail"]
        assert "got nope, need one of" in script.calls[1]["user"]
        assert built["news_id"] in script.calls[1]["user"]


def test_an_unknown_action_is_still_rejected_and_hold_is_not() -> None:
    parsed = Parsed("QQA", "hold", Decimal("0.1"), "note", (NEWS,), Decimal("2"))
    assert _schema_reason(parsed) is None
    assert _schema_reason(Parsed("QQA", "buy", Decimal("0.5"), "note", (NEWS,), Decimal("0.5"))) is None
    assert _schema_reason(Parsed("QQA", "buy", Decimal("100"), "note", (NEWS,), Decimal("0.5"))) is None
    assert _schema_reason(Parsed("QQA", "buy", Decimal("0.4"), "note", (NEWS,), Decimal("0.5"))) == "bad_size"
    assert (
        _schema_reason(Parsed("QQA", "buy", Decimal("100.01"), "note", (NEWS,), Decimal("0.5")))
        == "bad_size"
    )
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven", name="bad-action")
        bad = _proposal("QQA", news=(built["news_id"],), action="flat")
        script = Script([_result([bad]), _result([bad])])
        cycle, _sent = _run(session, built, script)
        assert cycle.status == "failed"
        assert cycle.rejection_reasons[0]["reason"] == "bad_action"
        assert cycle.rejection_reasons[0]["detail"] == "got flat, need buy, sell, or hold"
        assert "got flat, need buy, sell, or hold" in script.calls[1]["user"]


@pytest.mark.skipif(
    os.environ.get("LEAGUE_OLLAMA_SMOKE") != "1",
    reason="set LEAGUE_OLLAMA_SMOKE=1 to call local Ollama",
)
def test_local_ollama_smoke_one_agent_one_event() -> None:
    from app.league.llm import LeagueLLMClient

    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        built["agent"].llm_model = "ollama/qwen2.5:7b"
        session.commit()
        client = LeagueLLMClient("ollama/qwen2.5:7b", keys={}, budget=60_000)
        cycle, _sent = _run(session, built, client, mode="live", publish=None)
        orders = session.scalars(select(Order).where(Order.portfolio_id == built["portfolio"].id)).all()
        print(f"status={cycle.status}")
        print(f"attempts={cycle.attempts}")
        print(f"cost_status={cycle.cost_status}")
        print(f"error={cycle.error}")
        print(f"proposals_made={cycle.proposals_made}")
        print(f"rejection_reasons={cycle.rejection_reasons}")
        print(f"drop_reasons={cycle.drop_reasons}")
        print(
            "proposals="
            + str(
                [
                    {
                        "ticker": order.ticker,
                        "side": order.side,
                        "status": order.status,
                        "notional_usd": str(order.notional_usd),
                    }
                    for order in orders
                ]
            )
        )
        assert cycle.attempts >= 1
        assert cycle.cost_status == "priced"
        assert cycle.cost_usd == Decimal("0")
