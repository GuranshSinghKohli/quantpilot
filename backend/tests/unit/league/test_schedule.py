"""Scheduler offset, slot clock, locks, and the worker claim."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

import threading
import time

from app.league.config import LeagueSettings
from app.league.locks import MemoryLock, agent_lock_name, agent_lock_ttl
from app.league.schedule import (
    dead_letter,
    dispatch_impact,
    parse_impact,
    routed_agents,
    slot_key_at,
)
from app.league.sim.xnys import XNYSCalendar
from app.pipeline.kafka.producer import OutboundMessage

_NY = ZoneInfo("America/New_York")
CALENDAR = XNYSCalendar()


def test_fifteen_thirty_on_an_early_close_is_not_a_slot() -> None:
    day = datetime(2026, 11, 27, 15, 30, tzinfo=_NY)
    assert CALENDAR.session_bounds(day.date())[1].astimezone(_NY).hour == 13
    assert slot_key_at(CALENDAR, day) is None
    morning = datetime(2026, 11, 27, 10, 0, tzinfo=_NY)
    assert slot_key_at(CALENDAR, morning) == "2026-11-27/10:00"
    regular = datetime(2026, 11, 20, 15, 30, tzinfo=_NY)
    assert slot_key_at(CALENDAR, regular) == "2026-11-20/15:30"


def test_poison_impact_is_not_a_score() -> None:
    assert parse_impact(b"not-json") is None
    assert parse_impact({"impact_score": "0.800"}) is None
    assert parse_impact({"event_id": "abc", "impact_score": "nope"}) is None
    parsed = parse_impact({"event_id": "abc", "impact_score": "0.800"})
    assert parsed is not None
    assert Decimal(parsed["impact_score"]) == Decimal("0.800")


def test_dispatch_commits_only_after_every_publish() -> None:
    sent: list[OutboundMessage] = []
    flags = {"commit": 0}

    def publish(message: OutboundMessage) -> None:
        sent.append(message)
        if len(sent) == 2:
            raise RuntimeError("broker down")

    messages = [
        OutboundMessage(topic="agent.cycle", key="a", value=b"{}"),
        OutboundMessage(topic="agent.cycle", key="b", value=b"{}"),
    ]
    with pytest.raises(RuntimeError):
        dispatch_impact(messages, publish=publish, commit=lambda: flags.__setitem__("commit", 1))
    assert flags["commit"] == 0
    assert len(sent) == 2

    sent.clear()
    dispatch_impact(messages[:1], publish=sent.append, commit=lambda: flags.__setitem__("commit", 1))
    assert flags["commit"] == 1


def test_dead_letter_does_not_carry_a_body() -> None:
    message = dead_letter("bad_json")
    assert b"api_key" not in message.value
    assert message.value == b'{"reason":"bad_json"}'


def test_routing_uses_the_threshold_and_the_interest_set() -> None:
    one = SimpleNamespace(id=uuid.uuid4())
    two = SimpleNamespace(id=uuid.uuid4())
    chosen = routed_agents(
        [one, two],
        score=Decimal("0.700"),
        names={"QQA"},
        interest_of={one.id: {"QQA"}, two.id: {"QQB"}},
        threshold=Decimal("0.7"),
    )
    assert chosen == [one]
    assert routed_agents(
        [one],
        score=Decimal("0.699"),
        names={"QQA"},
        interest_of={one.id: {"QQA"}},
        threshold=Decimal("0.7"),
    ) == []


def test_crash_between_publish_and_commit_does_not_call_the_model_twice() -> None:
    from app.league.schedule import cycle_message, publish_cycles
    from app.league.worker import handle_cycle
    from tests.unit.league.test_cycle import (
        WHEN,
        Script,
        _desk,
        _result,
        _session,
        _validate,
        _shadow_linked,
        _candidates,
    )

    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven")
        message = cycle_message(
            agent_id=str(built["agent"].id),
            portfolio_id=str(built["portfolio"].id),
            kind="event",
            game_time=WHEN,
            event_id=str(built["event"].id),
        )
        sent: list = []
        publish_cycles([message], sent.append)
        # The process dies before the impact offset commit. The event is redelivered.
        publish_cycles([message], sent.append)
        assert len(sent) == 2
        script = Script([_result([])])
        commits = {"n": 0}
        kwargs = dict(
            mode="live",
            universe=built["universe"],
            client=script,
            interest={"QQA", "QQB", "QQC"},
            validate=_validate,
            shadow=_shadow_linked,
            candidates=_candidates,
            agent=built["agent"],
        )
        handle_cycle(session, sent[0].value, commit=lambda: commits.__setitem__("n", commits["n"] + 1), **kwargs)
        handle_cycle(session, sent[1].value, commit=lambda: commits.__setitem__("n", commits["n"] + 1), **kwargs)
        assert commits["n"] == 2
        assert len(script.calls) == 1


def test_memory_lock_expires_and_release_compares_the_token() -> None:
    lock = MemoryLock()
    now = datetime(2026, 11, 20, 15, 0, tzinfo=_NY)
    assert lock.acquire("fills", "a", timedelta(seconds=10), now) is True
    assert lock.acquire("fills", "b", timedelta(seconds=10), now) is False
    assert lock.release("fills", "b") is False
    assert lock.release("fills", "a") is True
    assert lock.acquire("fills", "a", timedelta(seconds=10), now) is True
    later = now + timedelta(seconds=11)
    assert lock.acquire("fills", "c", timedelta(seconds=10), later) is True


def test_agent_lock_outlasts_two_attempts_and_sixty_seconds() -> None:
    desk = LeagueSettings(LEAGUE_OLLAMA_TIMEOUT_SECONDS=240)
    local = agent_lock_ttl(desk, "ollama/qwen2.5:7b")
    cloud = agent_lock_ttl(desk, "openai/gpt-4o-mini")
    assert local > timedelta(seconds=240 * 2 + 60)
    assert local == timedelta(seconds=240 * 2 + 61)
    assert cloud > timedelta(seconds=30 * 2 + 60)
    assert cloud == timedelta(seconds=121)
    now = datetime(2026, 11, 20, 15, 0, tzinfo=_NY)
    lock = MemoryLock()
    name = agent_lock_name("agent-1")
    assert lock.acquire(name, "token", local, now) is True
    assert lock.held[name][1] - now == local
    assert lock.acquire(name, "other", local, now + timedelta(seconds=540)) is False
    assert lock.acquire(name, "other", local, now + local) is True


def test_worker_holds_the_derived_agent_lock_for_an_ollama_model() -> None:
    from app.league.schedule import cycle_message, publish_cycles
    from app.league.worker import handle_cycle
    from tests.unit.league.test_cycle import (
        WHEN,
        Script,
        _candidates,
        _desk,
        _result,
        _session,
        _shadow_linked,
        _validate,
    )

    class Recording(MemoryLock):
        def __init__(self) -> None:
            super().__init__()
            self.ttls: list[tuple[str, timedelta]] = []

        def acquire(self, name: str, token: str, ttl: timedelta, now: datetime) -> bool:
            self.ttls.append((name, ttl))
            return super().acquire(name, token, ttl, now)

    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False, style="news_driven")
        built["agent"].llm_model = "ollama/qwen2.5:7b"
        session.commit()
        message = cycle_message(
            agent_id=str(built["agent"].id),
            portfolio_id=str(built["portfolio"].id),
            kind="event",
            game_time=WHEN,
            event_id=str(built["event"].id),
        )
        sent: list = []
        publish_cycles([message], sent.append)
        lock = Recording()
        desk = LeagueSettings(LEAGUE_OLLAMA_TIMEOUT_SECONDS=240)
        handle_cycle(
            session,
            sent[0].value,
            commit=lambda: None,
            mode="live",
            universe=built["universe"],
            client=Script([_result([])]),
            interest={"QQA", "QQB", "QQC"},
            validate=_validate,
            shadow=_shadow_linked,
            candidates=_candidates,
            agent=built["agent"],
            lock=lock,
            locked_at=WHEN,
            settings=desk,
        )
        assert lock.ttls == [
            (agent_lock_name(built["agent"].id), agent_lock_ttl(desk, "ollama/qwen2.5:7b"))
        ]
        assert lock.held == {}


def test_warmup_calls_each_ollama_model_once_and_skips_cloud() -> None:
    from app.league.worker import warm_ollama_models

    seen: list[str] = []

    class Fake:
        def __init__(self, model: str) -> None:
            self.model = model

        def generate_structured(self, **kwargs):
            seen.append(self.model)
            assert kwargs["context"]["tokens_used"] == 0
            assert kwargs["prompt_name"] == "ollama_warmup"
            assert kwargs["user"] == '{"ok": true}'
            return SimpleNamespace(data=kwargs["schema"](ok=True))

    warmed = warm_ollama_models(
        [
            "ollama/qwen2.5:7b",
            "openai/gpt-4o-mini",
            "ollama/qwen2.5:7b",
            "ollama/qwen2.5:3b",
        ],
        lambda model: Fake(model),
    )
    assert warmed == ("ollama/qwen2.5:7b", "ollama/qwen2.5:3b")
    assert seen == ["ollama/qwen2.5:7b", "ollama/qwen2.5:3b"]


def test_ollama_jobs_stay_sequential_and_cloud_jobs_overlap() -> None:
    from app.league.worker import run_with_provider_cap

    def measure(models: list[str]) -> int:
        state = {"in": 0, "max": 0}
        gate = threading.Lock()

        def job() -> None:
            with gate:
                state["in"] += 1
                state["max"] = max(state["max"], state["in"])
            time.sleep(0.05)
            with gate:
                state["in"] -= 1

        run_with_provider_cap([(model, job) for model in models])
        return state["max"]

    assert measure(["ollama/qwen2.5:7b", "ollama/qwen2.5:3b"]) == 1
    assert measure(["openai/gpt-4o-mini", "meta-llama/llama-3.3-70b-instruct"]) == 2
