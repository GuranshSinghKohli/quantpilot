"""Scheduler offset, slot clock, locks, and the worker claim."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.league.locks import MemoryLock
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
