"""eval-v2 engine: eval token budget, output_truncated, 429 backoff, parallel slots, CI note.

No Massive or model call: every model client and transport here is a fake.
Database tests use quantpilot_test only.
"""

from __future__ import annotations

import email.message
import io
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from hypothesis import given, settings as hyp_settings
from hypothesis import strategies as st
from sqlalchemy import select, text

from app.league.arena_day import (
    AgentLine,
    _infra_lines,
    _retries_by_model,
    _token_lines,
    nearest_rank,
    render_day_report,
)
from app.league.config import LeagueSettings
from app.league.cycle import run_slot_cycle
from app.league.lab_metrics import (
    INFRA_ERRORS,
    MIN_CI_DAYS,
    ci_note,
    load_twin_days,
    render_summary,
)
from app.league.llm import (
    RATE_LIMIT_MAX_WAIT,
    RATE_LIMIT_TRIES,
    HTTPResult,
    LeagueLLMError,
    RunCostCap,
    RunSpend,
    output_truncated,
    rate_limit_wait,
    urllib_transport,
    Outbound,
)
from app.league.models import Agent, AgentCycle, Fill, Order, Portfolio, Position
from app.league.replay_t1 import ModelLanes, ReplayReport, model_limits, run_replay_t1
from app.league.repo.bars import upsert_bars
from app.league.repo.types import BarInput
from app.league.sim.xnys import XNYSCalendar
from tests.unit.league.test_cycle import (
    WHEN,
    Script,
    _candidates,
    _desk,
    _proposal,
    _result,
    _run,
    _session,
    _shadow_linked,
    _validate,
)
from tests.unit.league.test_fills import league_session
from tests.unit.league.test_league_migration import _config, _engine, _restored_schema, _url
from tests.unit.league.test_llm import Answer, _client, _payload
from tests.unit.league.test_llm import Script as Transport
from tests.unit.league.test_week3_eval import _cycle, _lab_agent, _twin_day

_ = league_session
_NY = ZoneInfo("America/New_York")
CALENDAR = XNYSCalendar()
DAY = date(2026, 11, 20)
ROOT = Path(__file__).resolve().parents[4]
GPT = "openai/gpt-4o-mini"
MISTRAL = "mistralai/mistral-small-24b-instruct-2501"


def _et(hour: int, minute: int) -> datetime:
    return datetime(DAY.year, DAY.month, DAY.day, hour, minute, tzinfo=_NY)


def _replay(session, built, agents, books, client, **extra):
    return run_replay_t1(
        session,
        now=datetime(2026, 11, 21, 0, 30, tzinfo=_NY),
        calendar=CALENDAR,
        market=None,
        universe=built["universe"],
        agents=tuple(agents),
        portfolio_ids=tuple(book.id for book in books),
        base_url="https://api.massive.com",
        on=DAY,
        fetch=False,
        schedule="eval",
        client=client,
        interest={"QQA", "QQB", "QQC"},
        validate=_validate,
        shadow=_shadow_linked,
        candidates=_candidates,
        **extra,
    )


# --- 1. Eval token budget --------------------------------------------------------


def _prior_tokens(session, agent, tokens: int) -> None:
    session.add(
        AgentCycle(
            agent_id=agent.id,
            trigger="event",
            event_id=f"prior-{uuid.uuid4()}",
            started_at=_et(9, 45),
            status="completed",
            tokens_in=tokens,
            tokens_out=0,
            attempts=1,
            run_mode="replay_t1",
            experiment_id=agent.experiment_id,
        )
    )
    session.commit()


def test_eval_budget_defaults_and_live_keeps_sixty_thousand(monkeypatch) -> None:
    for name in ("LEAGUE_EVAL_DAILY_TOKEN_BUDGET", "AGENT_DAILY_TOKEN_BUDGET", "LEAGUE_REPLAY_WORKERS",
                 "LEAGUE_MODEL_CONCURRENCY", "LEAGUE_CYCLE_MAX_TOKENS"):
        monkeypatch.delenv(name, raising=False)
    desk = LeagueSettings()
    assert desk.LEAGUE_EVAL_DAILY_TOKEN_BUDGET == 300_000
    assert desk.AGENT_DAILY_TOKEN_BUDGET == 60_000
    assert desk.LEAGUE_CYCLE_MAX_TOKENS == 1000
    assert desk.LEAGUE_REPLAY_WORKERS == 4
    assert model_limits(desk.LEAGUE_MODEL_CONCURRENCY) == {MISTRAL: 2, GPT: 4}
    with pytest.raises(ValueError):
        LeagueSettings(LEAGUE_EVAL_DAILY_TOKEN_BUDGET=0)


def test_replay_uses_the_eval_budget_where_live_holds_at_sixty_thousand() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        _prior_tokens(session, built["agent"], 70_000)
        script = Script([_result([])])
        _replay(session, built, [built["agent"]], [built["portfolio"]], script, settings=LeagueSettings(SLIPPAGE_BPS=0))
        last = session.scalar(
            select(AgentCycle).where(AgentCycle.agent_id == built["agent"].id, AgentCycle.slot_key == "2026-11-20/15:30")
        )
        assert last.error is None and last.attempts == 1
        assert len(script.calls) == 1
        live = run_slot_cycle(
            session,
            agent=built["agent"],
            portfolio_id=built["portfolio"].id,
            slot_key="2026-11-20/live-check",
            game_time=WHEN,
            mode="live",
            universe=built["universe"],
            client=Script([]),
            interest={"QQA", "QQB", "QQC"},
            validate=_validate,
            shadow=_shadow_linked,
            candidates=_candidates,
        )
        assert live.error == "budget_exhausted"


def test_a_lower_eval_budget_is_still_enforced_in_replay() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        _prior_tokens(session, built["agent"], 70_000)
        script = Script([])
        _replay(
            session, built, [built["agent"]], [built["portfolio"]], script,
            settings=LeagueSettings(SLIPPAGE_BPS=0, LEAGUE_EVAL_DAILY_TOKEN_BUDGET=50_000),
        )
        last = session.scalar(
            select(AgentCycle).where(AgentCycle.agent_id == built["agent"].id, AgentCycle.slot_key == "2026-11-20/15:30")
        )
        assert last.error == "budget_exhausted"
        assert script.calls == []


def test_arena_scripts_build_clients_with_the_eval_budget_and_a_session_factory() -> None:
    for name in ("run_arena_day.py", "run_arena_batch.py"):
        source = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert "budget=desk.LEAGUE_EVAL_DAILY_TOKEN_BUDGET" in source
        assert "session_factory=SessionLocal" in source


@hyp_settings(max_examples=60, deadline=None)
@given(st.lists(st.integers(min_value=0, max_value=50_000), min_size=1, max_size=40), st.integers(1, 100))
def test_nearest_rank_property(values, percent) -> None:
    found = nearest_rank(values, percent)
    assert found in values
    at_or_below = sum(1 for value in values if value <= found)
    assert at_or_below * 100 >= percent * len(values)
    below = sum(1 for value in values if value < found)
    assert below * 100 < percent * len(values)


def test_token_and_retry_lines_per_model() -> None:
    gpt = AgentLine(name="g", grounding=True, style="momentum", risk_level="balanced", model=GPT)
    gpt.called_tokens_in.extend([100, 200, 300, 400])
    gpt.called_tokens_out.extend([10, 20, 30, 1000])
    gpt.transport_retries, gpt.rate_limit_retries = 3, 2
    mistral = AgentLine(name="m", grounding=False, style="momentum", risk_level="balanced", model=MISTRAL)
    idle = AgentLine(name="i", grounding=False, style="momentum", risk_level="balanced", model="idle/model")
    lines = _token_lines([gpt, mistral, idle])
    assert lines == [f"  {GPT} cycles=4 in_p50=200 in_p95=400 out_p50=20 out_p95=1000"]
    assert _retries_by_model([gpt, mistral]) == [(MISTRAL, (0, 0)), (GPT, (3, 2))]
    with pytest.raises(ValueError):
        nearest_rank([], 50)
    with pytest.raises(ValueError):
        nearest_rank([1], 0)


# --- 2. output_truncated ---------------------------------------------------------

_CUT = '{"proposals": [{"ticker": "QQA", "summary": "QQB supplies the del'


def _cycle_call(client):
    return client.generate_structured(
        system="sys",
        user="user",
        schema=Answer,
        prompt_name="propose",
        prompt_version="v1",
        context={"tokens_used": 0},
        cycle_call=True,
    )


def test_cut_off_reply_at_the_cap_is_output_truncated(monkeypatch) -> None:
    monkeypatch.delenv("LEAGUE_CYCLE_MAX_TOKENS", raising=False)
    script = Transport([HTTPResult(200, _payload(content=_CUT, tokens_out=1000))])
    client, _tracer = _client(GPT, script)
    with pytest.raises(LeagueLLMError) as caught:
        _cycle_call(client)
    assert script.calls[0].body["max_tokens"] == 1000
    error = caught.value
    assert error.error_type == "output_truncated"
    assert error.tokens_out == 1000
    assert error.max_tokens == 1000


def test_length_finish_is_truncated_and_below_the_cap_without_length_is_malformed() -> None:
    script = Transport([HTTPResult(200, _payload(content=_CUT, finish_reason="length", tokens_out=40))])
    client, _tracer = _client(GPT, script)
    with pytest.raises(LeagueLLMError) as caught:
        _cycle_call(client)
    assert caught.value.error_type == "output_truncated"
    assert caught.value.finish_reason == "length"
    below = Transport([HTTPResult(200, _payload(content=_CUT, finish_reason="stop", tokens_out=999))])
    client, _tracer = _client(GPT, below)
    with pytest.raises(LeagueLLMError) as caught:
        _cycle_call(client)
    assert caught.value.error_type == "malformed"


def test_a_complete_reply_at_the_cap_is_not_truncated_and_bad_schema_stays_malformed() -> None:
    whole = Transport([HTTPResult(200, _payload(content='{"action":"hold"}', tokens_out=1000))])
    client, _tracer = _client(GPT, whole)
    assert _cycle_call(client).data.action == "hold"
    wrong = Transport([HTTPResult(200, _payload(content='{"nope": 1}', tokens_out=1000))])
    client, _tracer = _client(GPT, wrong)
    with pytest.raises(LeagueLLMError) as caught:
        _cycle_call(client)
    assert caught.value.error_type == "malformed"


def test_output_truncated_rule_edges() -> None:
    assert output_truncated(_CUT, None, 1000, 1000) is True
    assert output_truncated(_CUT, "length", 3, 1000) is True
    assert output_truncated(_CUT, "stop", 999, 1000) is False
    assert output_truncated(_CUT + "\n", "length", 1000, 1000) is False
    assert output_truncated("", "length", 1000, 1000) is False
    assert output_truncated("   ", None, 1000, 1000) is False
    assert output_truncated(_CUT, None, 0, 0) is False


def test_truncated_cycle_is_retried_once_reported_as_infra_and_counts_retries() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        cut = LeagueLLMError(
            "output truncated at the token cap",
            error_type="output_truncated",
            tokens_in=9000,
            tokens_out=1000,
            cost_usd=Decimal("0.0020"),
            cost_status="priced",
            content=_CUT,
        )
        cut.max_tokens = 1000
        cut.retries, cut.rate_limit_retries = 3, 2
        good = _result([_proposal(news=(built["news_id"],))], tokens_in=9100, tokens_out=300)
        script = Script([cut, good])
        cycle, _sent = _run(session, built, script, run_mode="replay_t1")
        assert cycle.status == "completed"
        assert cycle.attempts == 2
        assert cycle.first_attempt_rejects == [
            {"ticker": "", "reason": "output_truncated", "detail": "tokens_out=1000 max_tokens=1000 finish_reason=missing"}
        ]
        assert cycle.attempts_raw[0]["retries"] == 3
        assert cycle.attempts_raw[0]["rate_limit_retries"] == 2
        assert "retries" not in cycle.attempts_raw[1]
        assert "output_truncated" in script.calls[1]["user"]
        report = render_day_report(
            session,
            [(built["agent"], built["portfolio"])],
            session_date=WHEN.astimezone(_NY).date(),
            opened=WHEN,
            closed=WHEN,
            replay=ReplayReport(session_date=WHEN.date(), minute_requests=0, on_demand_requests=0, close_calls=0, split_calls=0, cycles=1),
            wall_seconds=1,
            roster="cloud",
            dry_run=True,
            database="quantpilot_test",
        )
        assert f"{GPT} openai output_truncated=1" in report
        assert "output_truncated" not in report.split("infra")[0].split("rejects_attempt_1")[1]
        assert "transport_retries total=3 rate_limit=2" in report
        assert f"  {GPT} retries=3 rate_limit=2" in report
        assert f"  {GPT} cycles=1 in_p50=18100 in_p95=18100 out_p50=1300 out_p95=1300" in report


def test_two_truncated_replies_end_output_truncated() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        cut = LeagueLLMError("cut", error_type="output_truncated", tokens_out=1000, content=_CUT, finish_reason="length")
        cut.max_tokens = 1000
        cycle, _sent = _run(session, built, Script([cut, cut]))
        assert cycle.status == "failed"
        assert cycle.error == "output_truncated"
        assert cycle.rejection_reasons[0]["reason"] == "output_truncated"


def test_lab_view_puts_output_truncated_in_infra(league_session) -> None:
    session, seed, _engine_ = league_session
    agent, _book = _lab_agent(session, seed, name="trunc-g", grounded=True, experiment="lab-trunc")
    session.add_all(
        [
            _cycle(agent, "2026-11-20/10:00", attempts=2, error="output_truncated", status="failed",
                   first_attempt_rejects=[{"ticker": "", "reason": "output_truncated", "detail": ""}]),
            _cycle(agent, "2026-11-20/11:15", attempts=2,
                   first_attempt_rejects=[{"ticker": "", "reason": "output_truncated", "detail": ""}],
                   shadow_results=[{"attempt": 2, "ticker": "QQA", "status": "linked", "reason": ""}]),
            _cycle(agent, "2026-11-20/12:30", attempts=2,
                   first_attempt_rejects=[{"ticker": "", "reason": "malformed_json", "detail": ""}]),
        ]
    )
    session.flush()
    [row] = load_twin_days(session, "lab-trunc")
    assert (row.cycles, row.infra, row.eligible) == (3, 2, 1)
    assert (row.proposals1, row.format1) == (1, 1)
    assert "output_truncated" in INFRA_ERRORS


def test_0010_downgrade_restores_the_0009_view_and_upgrade_returns() -> None:
    url = _url()
    engine = _engine(url)
    cfg = _config(url)

    def definition() -> str:
        with engine.connect() as conn:
            return conn.execute(text("SELECT pg_get_viewdef('league.lab_twin_days'::regclass)")).scalar()

    with _restored_schema(engine, cfg):
        command.upgrade(cfg, "head")
        assert "output_truncated" in definition()
        command.downgrade(cfg, "0009")
        assert "output_truncated" not in definition()
        assert "decoder_runaway" in definition()
        with engine.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('league.bars')")).scalar() is not None
        command.upgrade(cfg, "head")
        assert "output_truncated" in definition()


# --- 3. 429 backoff -------------------------------------------------------------


def _ok_answer() -> HTTPResult:
    return HTTPResult(200, _payload())


def _plain_call(client):
    return client.generate_structured(
        system="sys", user="user", schema=Answer, prompt_name="p", prompt_version="v1", context={"tokens_used": 0}
    )


def test_429_honours_retry_after_and_counts_waits() -> None:
    slept: list[float] = []
    script = Transport([HTTPResult(429, {}, {"Retry-After": "7"}), HTTPResult(429, {}, {"retry-after": "120"}), _ok_answer()])
    client, _tracer = _client(GPT, script, sleep=slept.append, max_retries=None)
    result = _plain_call(client)
    assert slept == [7.0, RATE_LIMIT_MAX_WAIT]
    assert result.retries == 2
    assert result.rate_limit_retries == 2


def test_429_without_a_usable_retry_after_backs_off_exponentially_and_stops_after_four_tries() -> None:
    slept: list[float] = []
    script = Transport(
        [
            HTTPResult(429, {}),
            HTTPResult(429, {}, {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}),
            HTTPResult(429, {}, {"Retry-After": "-3"}),
            HTTPResult(429, {}),
        ]
    )
    client, _tracer = _client(GPT, script, sleep=slept.append, max_retries=None)
    with pytest.raises(LeagueLLMError) as caught:
        _plain_call(client)
    assert RATE_LIMIT_TRIES == 4
    assert len(script.calls) == 4
    assert slept == [1.0, 2.0, 4.0]
    assert caught.value.error_type == "rate_limit"
    assert caught.value.rate_limit_retries == 3
    assert caught.value.retries == 3


def test_5xx_keeps_its_three_tries_and_an_explicit_max_retries_caps_429() -> None:
    slept: list[float] = []
    server = Transport([HTTPResult(503, {}), HTTPResult(502, {}), HTTPResult(500, {})])
    client, _tracer = _client(GPT, server, sleep=slept.append, max_retries=None)
    with pytest.raises(LeagueLLMError) as caught:
        _plain_call(client)
    assert caught.value.error_type == "provider"
    assert len(server.calls) == 3
    assert slept == [1, 2]
    capped = Transport([HTTPResult(429, {}), HTTPResult(429, {})])
    client, _tracer = _client(GPT, capped, sleep=lambda _s: None, max_retries=1)
    with pytest.raises(LeagueLLMError):
        _plain_call(client)
    assert len(capped.calls) == 2


@hyp_settings(max_examples=60, deadline=None)
@given(st.one_of(st.none(), st.text(max_size=12), st.floats(allow_nan=True, allow_infinity=True).map(str)), st.integers(0, 10))
def test_rate_limit_wait_is_bounded(value, retry) -> None:
    headers = {} if value is None else {"Retry-After": value}
    wait = rate_limit_wait(headers, retry)
    assert 0 <= wait <= RATE_LIMIT_MAX_WAIT


def test_urllib_transport_keeps_retry_after_from_a_429(monkeypatch) -> None:
    headers = email.message.Message()
    headers["Retry-After"] = "3"

    def refuse(request, timeout):
        del timeout
        raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", headers, io.BytesIO(b"{}"))

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    result = urllib_transport(Outbound("https://openrouter.ai/api/v1/chat/completions", {}, {}, 1.0))
    assert result.status == 429
    assert result.headers == {"Retry-After": "3"}


# --- 4. Parallel slots -----------------------------------------------------------


def test_model_limits_parse_and_refuse_bad_entries() -> None:
    assert model_limits("a/b=2, c/d=4") == {"a/b": 2, "c/d": 4}
    assert model_limits("") == {}
    for bad in ("a/b", "a/b=0", "a/b=x", "=2", "a/b=1,a/b=2"):
        with pytest.raises(ValueError):
            model_limits(bad)


def test_lanes_give_every_ollama_model_one_shared_lane() -> None:
    lanes = ModelLanes({GPT: 4})
    assert lanes.width(GPT) == 4
    assert lanes.width("unlisted/model") == 1
    assert lanes.width("ollama/qwen2.5:7b") == 1
    assert lanes.lane("ollama/qwen2.5:7b") is lanes.lane("ollama/llama3.1:8b")
    assert lanes.lane(GPT) is not lanes.lane("ollama/qwen2.5:7b")


def test_replay_refuses_zero_workers() -> None:
    with pytest.raises(ValueError, match="workers"):
        run_replay_t1(
            None, now=datetime(2026, 11, 21, 0, 30, tzinfo=_NY), calendar=CALENDAR, market=None,
            universe=None, agents=(), portfolio_ids=(), base_url="", on=DAY, fetch=False, workers=0,
        )


class _SeededModel:
    """Same seed, same reply. Records peak concurrency per model and holds the shared RunSpend."""

    def __init__(self, models: dict[str, tuple[str, bool]], news_id: str, spend: RunSpend, delay: float) -> None:
        self.models = models
        self.news_id = news_id
        self.spend = spend
        self.delay = delay
        self.lock = threading.Lock()
        self.active: Counter = Counter()
        self.peak: Counter = Counter()
        self.active_all = 0
        self.peak_all = 0
        self.calls = 0

    def generate_structured(self, **kwargs):
        model, grounded = self.models[kwargs["context"]["agent_id"]]
        with self.lock:
            self.calls += 1
            self.active[model] += 1
            self.active_all += 1
            self.peak[model] = max(self.peak[model], self.active[model])
            self.peak_all = max(self.peak_all, self.active_all)
        try:
            reserve = Decimal("0.0100")
            self.spend.authorize(reserve)
            time.sleep(self.delay)
            seed = int(kwargs["seed"])
            cost = Decimal(seed % 7 + 1) / Decimal(10_000)
            self.spend.settle(reserve, cost, "priced")
            path = [{"from": "QQB", "rel": "COMPETES_WITH", "to": "QQA"}] if grounded else None
            proposals = [_proposal("QQA", news=(self.news_id,), path=path, size=str(2 + seed % 5))]
            reply = _result(proposals, tokens_in=1000 + seed % 97, tokens_out=50 + seed % 13)
            reply.cost_usd = cost
            return reply
        finally:
            with self.lock:
                self.active[model] -= 1
                self.active_all -= 1


def _book(session, bag, built, *, name: str, model: str, grounded: bool):
    first = built["agent"]
    agent = Agent(
        player_id=first.player_id,
        league_id=first.league_id,
        name=name,
        risk_level="balanced",
        style=first.style,
        llm_model=model,
        grounding_enabled=grounded,
        interests=list(first.interests),
        mode="autopilot",
        config_version=1,
    )
    session.add(agent)
    session.flush()
    book = Portfolio(agent_id=agent.id, season_id=built["portfolio"].season_id, kind="actual", cash=Decimal("1000.0000"))
    session.add(book)
    session.flush()
    bag["agents"].append(agent.id)
    bag["portfolios"].append(book.id)
    return agent, book


def _projection(session, agent, book):
    cycles = session.scalars(
        select(AgentCycle).where(AgentCycle.agent_id == agent.id).order_by(AgentCycle.slot_key)
    ).all()
    slot_of = {row.id: row.slot_key for row in cycles}
    orders = session.scalars(select(Order).where(Order.portfolio_id == book.id)).all()
    fills = session.execute(
        select(Order.cycle_id, Order.ticker, Fill.price, Fill.qty, Fill.bar_time)
        .join(Fill, Fill.order_id == Order.id)
        .where(Order.portfolio_id == book.id)
    ).all()
    positions = session.scalars(select(Position).where(Position.portfolio_id == book.id)).all()
    session.refresh(book)
    return {
        "cycles": [
            (row.slot_key, row.status, row.error, row.attempts, row.is_hold, row.tokens_in, row.tokens_out,
             row.cost_usd, row.shadow_results, row.first_attempt_rejects, row.rejection_reasons,
             row.proposals_made, row.prompt_version)
            for row in cycles
        ],
        "orders": sorted(
            (slot_of.get(row.cycle_id), row.ticker, row.side, row.notional_usd, row.qty, row.status,
             row.reject_reason, row.game_time)
            for row in orders
        ),
        "fills": sorted((slot_of.get(cycle_id), ticker, price, qty, bar_time) for cycle_id, ticker, price, qty, bar_time in fills),
        "positions": sorted((row.ticker, row.qty, row.avg_cost) for row in positions),
        "cash": book.cash,
    }


def test_a_slot_run_in_parallel_matches_the_sequential_run() -> None:
    with _session() as (session, factory, bag):
        built = _desk(session, bag, grounding=False)
        early = session.get(type(built["event"]), built["event"].id)
        extra = type(early)(
            id=uuid.uuid4(),
            news_article_id=f"{built['news_id']}-early",
            root_ticker="QQB",
            score=Decimal("0.900"),
            affected=[{"ticker": "QQA", "path_id": "p", "hops": 1}],
            published_at=_et(10, 30),
            created_at=_et(10, 30),
        )
        session.add(extra)
        bag["events"].append(extra.id)
        bars = []
        cursor = _et(9, 30)
        while cursor < _et(16, 0):
            price = Decimal("100") + Decimal(cursor.minute % 7)
            bars.append(BarInput("QQA", cursor, price, price, price, price, Decimal("1000"), "test"))
            cursor += timedelta(minutes=5)
        upsert_bars(session, bars)
        bag["tickers"].append("QQA")
        layout = [(GPT, True), (GPT, False), (MISTRAL, True), (MISTRAL, False)]
        sides = {}
        for label in ("seq", "par"):
            sides[label] = [
                _book(session, bag, built, name=f"{label}-{model.split('/')[0]}-{'g' if g else 'u'}", model=model, grounded=g)
                for model, g in layout
            ]
        session.commit()
        desk = LeagueSettings(SLIPPAGE_BPS=0, LEAGUE_MODEL_CONCURRENCY=f"{GPT}=2,{MISTRAL}=1")
        results = {}
        for label, workers in (("seq", 1), ("par", 4)):
            agents = [agent for agent, _book_ in sides[label]]
            books = [book for _agent, book in sides[label]]
            spend = RunSpend(Decimal("5"))
            fake = _SeededModel(
                {str(agent.id): (agent.llm_model, agent.grounding_enabled) for agent in agents},
                built["news_id"],
                spend,
                delay=0.05,
            )
            report = _replay(
                session, built, agents, books, fake, settings=desk, run_spend=spend,
                session_factory=factory, workers=workers,
            )
            session.expire_all()
            results[label] = (report, fake, spend, {(a.llm_model, a.grounding_enabled): _projection(session, a, b) for a, b in sides[label]})
        seq_report, seq_fake, seq_spend, seq_view = results["seq"]
        par_report, par_fake, par_spend, par_view = results["par"]
        assert seq_report.cycles == par_report.cycles == 20
        assert seq_fake.calls == par_fake.calls >= 16
        assert seq_view == par_view
        assert any(view["fills"] for view in par_view.values())
        assert any(view["orders"] for view in par_view.values())
        assert seq_spend.spent == par_spend.spent > 0
        assert seq_fake.peak_all == 1
        assert par_fake.peak_all >= 2
        assert par_fake.peak[GPT] <= 2
        assert par_fake.peak[MISTRAL] == 1


@hyp_settings(max_examples=25, deadline=None)
@given(
    st.lists(
        st.tuples(
            st.decimals(min_value=Decimal("0.0001"), max_value=Decimal("0.0500"), places=4),
            st.decimals(min_value=Decimal("0"), max_value=Decimal("0.0500"), places=4),
        ),
        min_size=1,
        max_size=40,
    ),
    st.integers(min_value=2, max_value=8),
)
def test_run_spend_from_many_threads_matches_one_thread(calls, threads) -> None:
    shared = RunSpend(Decimal("1000"))
    gate = threading.Barrier(threads)

    def work(chunk):
        gate.wait()
        for reserve, actual in chunk:
            shared.authorize(reserve)
            shared.settle(reserve, actual, "priced")

    chunks = [calls[index::threads] for index in range(threads)]
    pool = [threading.Thread(target=work, args=(chunk,)) for chunk in chunks]
    for thread in pool:
        thread.start()
    for thread in pool:
        thread.join()
    assert shared.spent == sum((actual for _reserve, actual in calls), Decimal("0"))
    assert shared.stopped is False


@hyp_settings(max_examples=25, deadline=None)
@given(
    st.lists(st.decimals(min_value=Decimal("0.0001"), max_value=Decimal("0.0100"), places=4), min_size=1, max_size=60),
    st.decimals(min_value=Decimal("0.0001"), max_value=Decimal("0.2000"), places=4),
)
def test_concurrent_holds_never_pass_the_cap(reserves, cap) -> None:
    shared = RunSpend(cap)
    granted: list[Decimal] = []
    lock = threading.Lock()

    def hold(amount):
        try:
            shared.authorize(amount)
        except RunCostCap:
            return
        with lock:
            granted.append(amount)

    pool = [threading.Thread(target=hold, args=(amount,)) for amount in reserves]
    for thread in pool:
        thread.start()
    for thread in pool:
        thread.join()
    assert sum(granted, Decimal("0")) == shared.spent
    assert shared.spent <= cap


# --- 5. CI note -------------------------------------------------------------------


def test_ci_is_flagged_below_ten_days_and_not_at_ten() -> None:
    assert MIN_CI_DAYS == 10
    assert ci_note(9) == " CI not meaningful (days=9 < 10)"
    assert ci_note(10) == ""
    few = []
    for offset in range(3):
        day = date(2026, 11, 16) + timedelta(days=offset)
        few.append(_twin_day(day, True, linked1=3, unlinked1=1, proposals1=4, passed1=3))
        few.append(_twin_day(day, False, linked1=1, unlinked1=3, proposals1=4, passed1=2))
    text_few = render_summary(few, "eval-v2", resamples=50, seed=1)
    interval_lines = [line for line in text_few.splitlines() if " ci=[" in line]
    assert interval_lines
    assert all(line.endswith("CI not meaningful (days=3 < 10)") for line in interval_lines)
    many = []
    for offset in range(10):
        day = date(2026, 11, 2) + timedelta(days=offset)
        many.append(_twin_day(day, True, linked1=3, unlinked1=1, proposals1=4, passed1=3))
        many.append(_twin_day(day, False, linked1=1, unlinked1=3, proposals1=4, passed1=2))
    text_many = render_summary(many, "eval-v2", resamples=50, seed=1)
    assert "CI not meaningful" not in text_many
    assert "days=10" in text_many


def test_infra_lines_list_both_engine_reasons() -> None:
    line = AgentLine(name="g", grounding=True, style="momentum", risk_level="balanced", model=GPT)
    line.infra.update({"decoder_runaway": 1, "output_truncated": 2})
    assert _infra_lines([line]) == [f"  {GPT} openai decoder_runaway=1 output_truncated=2"]
