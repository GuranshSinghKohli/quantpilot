"""Transient network errors and resuming a crashed replay day.

No real model or Massive call: transports, urlopen and the grouped-close fetch
are fakes. Database tests use quantpilot_test only.
"""

from __future__ import annotations

import http.client
import json
import socket
import ssl
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import delete, func, select

from app.league.arena_day import render_day_report
from app.league.config import LeagueSettings
from app.league.lab_metrics import INFRA_ERRORS
from app.league.llm import RATE_LIMIT_TRIES, HTTPResult, LeagueLLMError, RunSpend, urllib_transport
from app.league.market import refresh as refresh_module
from app.league.market.daily_closes import SplitFetch
from app.league.market.refresh import MarketDataUnavailable, refresh_market
from app.league.models import AgentCycle, DailyClose, EquitySnapshot, Order, Position, Rationale, SplitStatus
from app.league.replay_t1 import ReplayReport, recover_interrupted, required_close_dates
from app.league.repo.bars import upsert_bars
from app.league.repo.types import BarInput
from app.league.sim.xnys import XNYSCalendar
from app.pipeline.errors import RetryExhausted
from tests.unit.league.test_cycle import WHEN, _desk, _run, _session
from tests.unit.league.test_eval_v2_engine import GPT, MISTRAL, _book, _et, _projection, _replay, _SeededModel
from tests.unit.league.test_llm import Script as Transport
from tests.unit.league.test_llm import _call, _client, _payload

_NY = ZoneInfo("America/New_York")
CALENDAR = XNYSCalendar()
DAY = date(2026, 11, 20)


def _dropped_errors() -> list[BaseException]:
    return [
        http.client.RemoteDisconnected("Remote end closed connection without response"),
        ConnectionResetError(54, "Connection reset by peer"),
        urllib.error.URLError(socket.gaierror(8, "nodename nor servname provided")),
        socket.timeout("timed out"),
        TimeoutError("read timed out"),
        ssl.SSLError(1, "EOF occurred in violation of protocol"),
        urllib.error.URLError(TimeoutError("timed out")),
    ]


# --- 1. LLM transport: transient errors are retried, then provider -------------


@pytest.mark.parametrize("model", [GPT, "openai:gpt-4o-mini"])
@pytest.mark.parametrize("dropped", _dropped_errors(), ids=lambda exc: type(exc).__name__)
def test_a_dropped_connection_is_retried_with_backoff(model, dropped) -> None:
    slept: list[float] = []
    script = Transport([dropped, HTTPResult(200, _payload())])
    client, _tracer = _client(model, script, sleep=slept.append, max_retries=None)
    result = _call(client)
    assert result.data.action == "hold"
    assert len(script.calls) == 2
    assert slept == [1.0]
    assert result.retries == 1


@pytest.mark.parametrize("model, cap", [("ollama/qwen2.5:7b", None), ("ollama:llama3.1", 3)])
@pytest.mark.parametrize(
    "failure, error_type",
    [
        (TimeoutError("timed out"), "provider"),
        (ConnectionResetError("reset"), "provider"),
        (HTTPResult(503, {}), "provider"),
        (HTTPResult(429, {}), "rate_limit"),
    ],
)
def test_ollama_gets_one_transport_try(model, cap, failure, error_type) -> None:
    slept: list[float] = []
    script = Transport([failure, HTTPResult(200, _payload(provider="ollama"))])
    client, _tracer = _client(model, script, keys={}, sleep=slept.append, max_retries=cap)
    with pytest.raises(LeagueLLMError) as caught:
        _call(client)
    assert caught.value.error_type == error_type
    assert caught.value.retries == 0
    if isinstance(failure, OSError):
        assert caught.value.network_retries == 0
        assert "after 1 try" in str(caught.value)
    assert len(script.calls) == 1
    assert slept == []


@pytest.mark.parametrize("dropped", _dropped_errors(), ids=lambda exc: type(exc).__name__)
def test_four_dropped_tries_end_as_provider_never_as_a_raw_exception(dropped) -> None:
    slept: list[float] = []
    script = Transport([dropped] * RATE_LIMIT_TRIES)
    client, _tracer = _client(GPT, script, sleep=slept.append, max_retries=None)
    with pytest.raises(LeagueLLMError) as caught:
        _call(client)
    assert caught.value.error_type == "provider"
    assert caught.value.network_retries == 3
    assert caught.value.retries == 3
    assert len(script.calls) == 4
    assert slept == [1.0, 2.0, 4.0]
    assert "after 4 tries" in str(caught.value)
    assert "provider" in INFRA_ERRORS


def test_network_and_429_each_keep_their_own_budget() -> None:
    slept: list[float] = []
    script = Transport(
        [ConnectionResetError(), HTTPResult(429, {}, {"Retry-After": "3"}), ConnectionResetError(), HTTPResult(200, _payload())]
    )
    client, _tracer = _client(GPT, script, sleep=slept.append, max_retries=None)
    result = _call(client)
    assert slept == [1.0, 3.0, 2.0]
    assert result.retries == 3
    assert result.rate_limit_retries == 1


def test_a_non_network_bug_is_not_swallowed() -> None:
    script = Transport([ValueError("bug in a transport")])
    client, _tracer = _client(GPT, script, max_retries=None)
    with pytest.raises(ValueError):
        _call(client)
    assert len(script.calls) == 1


class _Response:
    status = 200

    def __init__(self) -> None:
        self._body = json.dumps(_payload()).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        return None


def test_remote_disconnected_from_urlopen_is_retried_through_the_real_transport(monkeypatch) -> None:
    calls: list[str] = []

    def flaky(request, timeout):
        del timeout
        calls.append(request.full_url)
        if len(calls) <= 2:
            raise http.client.RemoteDisconnected("Remote end closed connection without response")
        return _Response()

    monkeypatch.setattr(urllib.request, "urlopen", flaky)
    slept: list[float] = []
    client, _tracer = _client(GPT, urllib_transport, sleep=slept.append, max_retries=None)
    result = _call(client)
    assert result.data.action == "hold"
    assert len(calls) == 3
    assert slept == [1.0, 2.0]


def test_dns_failure_from_urlopen_ends_as_provider(monkeypatch) -> None:
    def no_dns(request, timeout):
        del request, timeout
        raise urllib.error.URLError(socket.gaierror(8, "nodename nor servname provided"))

    monkeypatch.setattr(urllib.request, "urlopen", no_dns)
    client, _tracer = _client(GPT, urllib_transport, sleep=lambda _s: None, max_retries=None)
    with pytest.raises(LeagueLLMError) as caught:
        _call(client)
    assert caught.value.error_type == "provider"
    assert "URLError:gaierror" in str(caught.value)


def test_a_cycle_whose_calls_all_drop_fails_as_provider_and_does_not_raise() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        dropped = Transport([http.client.RemoteDisconnected("closed")] * RATE_LIMIT_TRIES)
        client, _tracer = _client(GPT, dropped, sleep=lambda _s: None, max_retries=None)
        cycle, _sent = _run(session, built, client, run_mode="replay_t1")
        assert cycle.status == "failed"
        assert cycle.error == "provider"
        assert cycle.attempts == 1
        assert cycle.attempts_raw[0]["network_retries"] == 3
        assert cycle.attempts_raw[0]["retries"] == 3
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
        assert "status=failed:1" in report or "failed=1" in report or "failed" in report
        assert "provider" not in report.split("rejects_attempt_1")[1].split("infra")[0]


class _AlwaysDropped:
    """Every call drops the connection, from any worker thread."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, outbound):
        del outbound
        self.calls += 1
        raise ConnectionResetError(54, "Connection reset by peer")


def _seeded_day(session, bag, built) -> None:
    early = type(built["event"])(
        id=uuid.uuid4(),
        news_article_id=f"{built['news_id']}-early",
        root_ticker="QQB",
        score=Decimal("0.900"),
        affected=[{"ticker": "QQA", "path_id": "p", "hops": 1}],
        published_at=_et(10, 30),
        created_at=_et(10, 30),
    )
    session.add(early)
    bag["events"].append(early.id)
    bars = []
    cursor = _et(9, 30)
    while cursor < _et(16, 0):
        price = Decimal("100") + Decimal(cursor.minute % 7)
        bars.append(BarInput("QQA", cursor, price, price, price, price, Decimal("1000"), "test"))
        cursor += timedelta(minutes=5)
    upsert_bars(session, bars)
    bag["tickers"].append("QQA")


def test_a_parallel_replay_whose_model_calls_all_drop_finishes_the_day() -> None:
    with _session() as (session, factory, bag):
        built = _desk(session, bag, grounding=False)
        _seeded_day(session, bag, built)
        books = [
            _book(session, bag, built, name=f"drop-{model.split('/')[0]}-{'g' if g else 'u'}", model=model, grounded=g)
            for model, g in [(GPT, True), (GPT, False), (MISTRAL, True), (MISTRAL, False)]
        ]
        session.commit()
        transport = _AlwaysDropped()
        client, _tracer = _client(GPT, transport, sleep=lambda _s: None, max_retries=None)
        report = _replay(
            session, built, [agent for agent, _b in books], [book for _a, book in books], client,
            settings=LeagueSettings(SLIPPAGE_BPS=0), session_factory=factory, workers=4,
        )
        assert report.cycles == 20
        ids = [agent.id for agent, _b in books]
        errors = session.execute(
            select(AgentCycle.error, func.count()).where(AgentCycle.agent_id.in_(ids)).group_by(AgentCycle.error)
        ).all()
        assert dict(errors)["provider"] == 16
        assert transport.calls == 16 * RATE_LIMIT_TRIES
        assert session.scalar(
            select(func.count()).select_from(AgentCycle).where(AgentCycle.agent_id.in_(ids), AgentCycle.status == "running")
        ) == 0
        assert session.scalar(
            select(func.count()).select_from(EquitySnapshot).where(EquitySnapshot.portfolio_id.in_([b.id for _a, b in books]))
        ) == 4


# --- 2. Grouped-daily refresh -----------------------------------------------------

_RF = "ZZNET"
_SECOND = "ZZNETB"
_D = date(2024, 6, 14)
_AS_OF = datetime(2024, 6, 18, 1, 0, tzinfo=_NY)


@pytest.fixture
def refresh_db():
    with _session() as (session, _factory, _bag):
        try:
            yield session
        finally:
            session.rollback()
            session.execute(delete(DailyClose).where(DailyClose.ticker == _RF))
            session.execute(delete(SplitStatus).where(SplitStatus.ticker.in_((_RF, _SECOND))))
            session.commit()


def _store(session, days) -> None:
    session.add_all([DailyClose(ticker=_RF, session_date=day, c=Decimal("10"), feed="test") for day in days])
    session.commit()


def _patch_market(monkeypatch, grouped):
    requested: list[date] = []
    splits: list[tuple[date, date]] = []

    def fake_grouped(client, day, universe, *, base_url):
        del client, universe, base_url
        requested.append(day)
        return grouped(day)

    def fake_splits(client, start, end, universe, *, base_url):
        del client, universe, base_url
        splits.append((start, end))
        return SplitFetch(rows=(), ambiguous=frozenset(), calls=1)

    monkeypatch.setattr(refresh_module, "fetch_grouped_close", fake_grouped)
    monkeypatch.setattr(refresh_module, "fetch_splits", fake_splits)
    monkeypatch.setattr(refresh_module, "store_splits", lambda *_args, **_kw: None)
    return requested, splits


def _refresh(session, required, tickers=(_RF,)):
    return refresh_market(
        session, None, tickers, _AS_OF, CALENDAR, base_url="https://api.massive.com",
        settings=LeagueSettings(), required=required,
    )


def _dns_down(_day):
    raise RetryExhausted("GET grouped", 3, httpx.ConnectError("[Errno 8] nodename nor servname provided"))


def test_no_grouped_close_is_requested_when_every_needed_date_is_stored(refresh_db, monkeypatch) -> None:
    required = required_close_dates(CALENDAR, _D)
    assert len(required) == 22
    _store(refresh_db, required)
    requested, splits = _patch_market(monkeypatch, _dns_down)
    report = _refresh(refresh_db, required)
    assert requested == []
    assert report.close_calls == 0
    assert report.skipped_not_available == 0
    assert len(splits) == 1


@pytest.mark.parametrize("second_status, expected_calls", [("complete", 0), ("ambiguous", 1), (None, 1)])
def test_cached_replay_needs_complete_split_status_for_every_ticker(
    refresh_db, monkeypatch, second_status, expected_calls
) -> None:
    required = required_close_dates(CALENDAR, _D)
    _store(refresh_db, required)
    refresh_db.add(SplitStatus(ticker=_RF, status="complete", refreshed_on=_AS_OF.date()))
    if second_status is not None:
        refresh_db.add(SplitStatus(ticker=_SECOND, status=second_status, refreshed_on=_AS_OF.date()))
    refresh_db.commit()
    requested, splits = _patch_market(monkeypatch, _dns_down)
    report = _refresh(refresh_db, required, (_RF, _SECOND, _RF))
    assert requested == []
    assert len(splits) == report.split_calls == expected_calls
    assert report.skipped == ()


def test_stale_split_status_is_refreshed_once_per_day(refresh_db, monkeypatch) -> None:
    required = required_close_dates(CALENDAR, _D)
    _store(refresh_db, required)
    refresh_db.add(SplitStatus(ticker=_RF, status="complete", refreshed_on=_AS_OF.date() - timedelta(days=1)))
    refresh_db.commit()
    store = refresh_module.store_splits
    requested, splits = _patch_market(monkeypatch, _dns_down)
    monkeypatch.setattr(refresh_module, "store_splits", store)
    assert _refresh(refresh_db, required).split_calls == 1
    assert refresh_db.get(SplitStatus, _RF).refreshed_on == _AS_OF.date()
    assert _refresh(refresh_db, required).split_calls == 0
    assert len(splits) == 1 and not requested


def test_partial_close_history_still_refreshes_splits_with_complete_ticker_status(refresh_db, monkeypatch) -> None:
    required = required_close_dates(CALENDAR, _D)
    _store(refresh_db, required - {_D})
    refresh_db.add(SplitStatus(ticker=_RF, status="complete"))
    refresh_db.commit()
    requested, splits = _patch_market(monkeypatch, lambda day: ([], 1))
    report = _refresh(refresh_db, required)
    assert _D in requested
    assert not (set(requested) & (required - {_D}))
    assert len(splits) == report.split_calls == 1


def test_optional_split_window_network_failure_is_counted_once_without_storing(refresh_db, monkeypatch) -> None:
    required = required_close_dates(CALENDAR, date(2024, 6, 10))
    _store(refresh_db, required)
    monkeypatch.setattr(refresh_module, "fetch_splits", lambda *a, **kw: _dns_down(None))
    report = _refresh(refresh_db, required)
    assert report.skipped_not_available == 1
    assert report.skipped == ((_AS_OF.date(), "network:ConnectError"),)
    assert report.split_calls == 0
    assert refresh_db.get(SplitStatus, _RF) is None


def test_required_split_window_network_failure_stops_even_if_closes_are_stored(refresh_db, monkeypatch) -> None:
    required = required_close_dates(CALENDAR, _D)
    _store(refresh_db, required)
    monkeypatch.setattr(refresh_module, "fetch_splits", lambda *a, **kw: _dns_down(None))
    with pytest.raises(MarketDataUnavailable, match="2024-06-14 is required.*splits.*network:ConnectError"):
        _refresh(refresh_db, required)
    assert refresh_db.get(SplitStatus, _RF) is None


def test_a_network_failure_on_an_optional_date_is_skipped_not_available(refresh_db, monkeypatch) -> None:
    required = required_close_dates(CALENDAR, _D)
    missing = date(2024, 6, 13)
    _store(refresh_db, required - {missing})

    def grouped(day):
        if day == missing:
            return [], 1
        return _dns_down(day)

    requested, _splits = _patch_market(monkeypatch, grouped)
    report = _refresh(refresh_db, required)
    optional = [day for day in requested if day not in required]
    assert missing in requested
    assert optional == [date(2024, 6, 17)]
    assert report.skipped_not_available == 1
    assert report.skipped == ((date(2024, 6, 17), "network:ConnectError"),)
    assert report.close_calls == 1


def test_a_network_failure_on_a_required_date_still_stops_the_run(refresh_db, monkeypatch) -> None:
    required = required_close_dates(CALENDAR, _D)
    missing = date(2024, 6, 13)
    _store(refresh_db, required - {missing})

    def grouped(day):
        if day == missing:
            return _dns_down(day)
        return [], 1

    _patch_market(monkeypatch, grouped)
    with pytest.raises(MarketDataUnavailable, match="2024-06-13 is required.*network:ConnectError"):
        _refresh(refresh_db, required)


def test_an_auth_failure_on_an_optional_date_still_aborts(refresh_db, monkeypatch) -> None:
    required = required_close_dates(CALENDAR, _D)
    missing = date(2024, 6, 13)
    _store(refresh_db, required - {missing})

    class Refused(Exception):
        status = 401

    def grouped(day):
        if day == missing:
            return [], 1
        raise Refused("unauthorized")

    _patch_market(monkeypatch, grouped)
    with pytest.raises(Refused):
        _refresh(refresh_db, required)


# --- 3. Resume after a crash -----------------------------------------------------


class _Crash(RuntimeError):
    """Stands in for the pre-fix RemoteDisconnected that escaped the cycle."""


class _CrashAt:
    def __init__(self, inner, at: int) -> None:
        self.inner = inner
        self.at = at
        self.calls = 0

    def generate_structured(self, **kwargs):
        self.calls += 1
        if self.calls == self.at:
            raise _Crash("connection dropped mid-slot")
        return self.inner.generate_structured(**kwargs)


def _model(agents, built, spend):
    return _SeededModel(
        {str(agent.id): (agent.llm_model, agent.grounding_enabled) for agent in agents},
        built["news_id"],
        spend,
        delay=0.0,
    )


def _snapshots(session, book):
    return session.execute(
        select(EquitySnapshot.t, EquitySnapshot.equity, EquitySnapshot.cash).where(EquitySnapshot.portfolio_id == book.id)
    ).all()


def test_a_crashed_day_resumes_to_the_same_result_as_an_uninterrupted_run() -> None:
    with _session() as (session, factory, bag):
        built = _desk(session, bag, grounding=False)
        _seeded_day(session, bag, built)
        layout = [(GPT, True), (GPT, False), (MISTRAL, True), (MISTRAL, False)]
        sides = {
            label: [
                _book(session, bag, built, name=f"{label}-{model.split('/')[0]}-{'g' if g else 'u'}", model=model, grounded=g)
                for model, g in layout
            ]
            for label in ("whole", "crash")
        }
        session.commit()
        desk = LeagueSettings(SLIPPAGE_BPS=0)

        whole_agents = [agent for agent, _b in sides["whole"]]
        _replay(session, built, whole_agents, [b for _a, b in sides["whole"]], _model(whole_agents, built, RunSpend(Decimal("5"))),
                settings=desk, workers=1)

        crash_agents = [agent for agent, _b in sides["crash"]]
        crash_books = [b for _a, b in sides["crash"]]
        crashing = _CrashAt(_model(crash_agents, built, RunSpend(Decimal("5"))), at=11)
        with pytest.raises(_Crash):
            _replay(session, built, crash_agents, crash_books, crashing, settings=desk, workers=1)
        session.rollback()
        ids = [agent.id for agent in crash_agents]
        left = session.scalars(
            select(AgentCycle).where(AgentCycle.agent_id.in_(ids), AgentCycle.status == "running")
        ).all()
        assert len(left) == 1
        stranded = left[0].slot_key
        done_before = session.scalar(
            select(func.count()).select_from(AgentCycle).where(AgentCycle.agent_id.in_(ids), AgentCycle.status != "running")
        )
        assert 4 <= done_before < 19
        assert all(not _snapshots(session, book) for book in crash_books)

        report = _replay(session, built, crash_agents, crash_books, _model(crash_agents, built, RunSpend(Decimal("5"))),
                         settings=desk, workers=1)
        session.expire_all()
        assert report.recovered_running == 1
        assert report.skipped_moments >= 1
        assert session.scalar(
            select(func.count()).select_from(AgentCycle).where(AgentCycle.agent_id.in_(ids), AgentCycle.status == "running")
        ) == 0
        assert session.scalar(
            select(func.count()).select_from(AgentCycle).where(AgentCycle.agent_id.in_(ids))
        ) == 20
        assert session.scalar(
            select(AgentCycle.status).where(AgentCycle.agent_id == left[0].agent_id, AgentCycle.slot_key == stranded)
        ) in ("completed", "failed")
        whole = {(a.llm_model, a.grounding_enabled): _projection(session, a, b) for a, b in sides["whole"]}
        resumed = {(a.llm_model, a.grounding_enabled): _projection(session, a, b) for a, b in sides["crash"]}
        assert resumed == whole
        assert any(view["fills"] for view in resumed.values())
        for (agent_w, book_w), (agent_c, book_c) in zip(sides["whole"], sides["crash"], strict=True):
            assert _snapshots(session, book_c) == _snapshots(session, book_w)
            assert len(_snapshots(session, book_c)) == 1


class _AfternoonBuyer:
    """Holds before 12:00 ET, then buys QQA citing whichever known news id is in the prompt."""

    def __init__(self, news_ids, crash_at: str | None = None) -> None:
        self.news_ids = news_ids
        self.crash_at = crash_at
        self.calls = 0

    def generate_structured(self, **kwargs):
        from tests.unit.league.test_cycle import _proposal, _result

        self.calls += 1
        user = kwargs["user"]
        if self.crash_at is not None and f"game_time: {self.crash_at}" in user:
            raise _Crash("connection dropped mid-slot")
        stamp = user.split("game_time: ", 1)[1].split("\n", 1)[0]
        if datetime.fromisoformat(stamp).astimezone(_NY).hour < 12:
            return _result([])
        cited = [news for news in self.news_ids if news in user]
        return _result([_proposal("QQA", news=(cited[0],), size="20")] if cited else [])


def test_a_resumed_day_does_not_rewalk_the_morning_with_afternoon_positions() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        news = [built["news_id"]]
        for hour in (12, 13):
            event = type(built["event"])(
                id=uuid.uuid4(),
                news_article_id=f"{built['news_id']}-{hour}",
                root_ticker="QQB",
                score=Decimal("0.900"),
                affected=[{"ticker": "QQA", "path_id": "p", "hops": 1}],
                published_at=_et(hour, 0),
                created_at=_et(hour, 0),
            )
            session.add(event)
            bag["events"].append(event.id)
            news.insert(0, event.news_article_id)
        bars = []
        cursor = _et(9, 30)
        while cursor < _et(16, 0):
            price = Decimal("80") if cursor < _et(11, 30) else Decimal("100")
            bars.append(BarInput("QQA", cursor, price, price, price, price, Decimal("100000"), "test"))
            cursor += timedelta(minutes=5)
        upsert_bars(session, bars)
        bag["tickers"].append("QQA")
        whole_agent, whole_book = _book(session, bag, built, name="pm-whole", model=GPT, grounded=False)
        crash_agent, crash_book = _book(session, bag, built, name="pm-crash", model=GPT, grounded=False)
        session.commit()
        desk = LeagueSettings(SLIPPAGE_BPS=0)

        _replay(session, built, [whole_agent], [whole_book], _AfternoonBuyer(news), settings=desk, workers=1)
        with pytest.raises(_Crash):
            _replay(session, built, [crash_agent], [crash_book], _AfternoonBuyer(news, crash_at="2026-11-20T20:30"),
                    settings=desk, workers=1)
        session.rollback()
        held = session.scalar(select(func.count()).select_from(Position).where(Position.portfolio_id == crash_book.id))
        assert held == 1
        report = _replay(session, built, [crash_agent], [crash_book], _AfternoonBuyer(news), settings=desk, workers=1)
        session.expire_all()
        assert report.recovered_running == 1
        stop_sells = select(func.count()).select_from(Order).where(Order.cycle_id.is_(None))
        assert session.scalar(stop_sells.where(Order.portfolio_id == whole_book.id)) == 0
        assert session.scalar(stop_sells.where(Order.portfolio_id == crash_book.id)) == 0
        whole = _projection(session, whole_agent, whole_book)
        resumed = _projection(session, crash_agent, crash_book)
        assert whole["fills"] and all(price == Decimal("100") for _slot, _t, price, _q, _b in whole["fills"])
        assert resumed == whole
        assert _snapshots(session, crash_book) == _snapshots(session, whole_book)


def test_rerunning_a_finished_day_changes_nothing_and_calls_no_model() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        _seeded_day(session, bag, built)
        books = [_book(session, bag, built, name=f"again-{'g' if g else 'u'}", model=GPT, grounded=g) for g in (True, False)]
        session.commit()
        agents = [agent for agent, _b in books]
        desk = LeagueSettings(SLIPPAGE_BPS=0)
        _replay(session, built, agents, [b for _a, b in books], _model(agents, built, RunSpend(Decimal("5"))), settings=desk, workers=1)
        session.expire_all()
        before = {agent.id: _projection(session, agent, book) for agent, book in books}
        again = _model(agents, built, RunSpend(Decimal("5")))
        report = _replay(session, built, agents, [b for _a, b in books], again, settings=desk, workers=1)
        session.expire_all()
        assert again.calls == 0
        assert report.recovered_running == 0
        assert report.skipped_moments == 4
        assert {agent.id: _projection(session, agent, book) for agent, book in books} == before


def test_recovery_only_touches_this_days_replay_claims_that_own_nothing() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        agent = built["agent"]

        def claim(slot_key, run_mode="replay_t1", started=WHEN):
            row = AgentCycle(
                agent_id=agent.id, trigger="scheduled", slot_key=slot_key, started_at=started,
                status="running", run_mode=run_mode, experiment_id=agent.experiment_id,
            )
            session.add(row)
            session.flush()
            return row

        stale = claim("2026-11-20/12:30")
        owning = claim("2026-11-20/14:15")
        session.add(
            Rationale(
                cycle_id=owning.id, summary="s", confidence=Decimal("0.50"), news_ids=["n1"],
                graph_path=[], validated=True, system=False, grounding=False,
            )
        )
        other_day = claim("2026-11-19/12:30", started=WHEN - timedelta(days=1))
        live = claim("2026-11-20/15:30", run_mode="live")
        done = claim("2026-11-20/10:00")
        done.status = "completed"
        session.commit()
        assert recover_interrupted(session, [agent], DAY, CALENDAR) == 1
        remaining = set(session.scalars(select(AgentCycle.slot_key).where(AgentCycle.agent_id == agent.id)).all())
        assert stale.slot_key not in remaining
        assert {owning.slot_key, other_day.slot_key, live.slot_key, done.slot_key} <= remaining
        session.execute(delete(Rationale).where(Rationale.cycle_id == owning.id))
        session.commit()
