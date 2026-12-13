"""Scheduler decisions. The process publishes; it does not claim a cycle.

``events.impact`` is consumed here. One ``agent.cycle`` message is published
per routed agent, keyed by ``agent_id``. The producer in
``app.pipeline.kafka.config`` uses ``acks=all`` and an idempotent producer.
The impact offset is committed only after every publish has returned. A
crash between the publishes and that commit redelivers the impact event.
The worker's claim index stops a second model call.

Slot times are 10:00, 12:30, and 15:30 America/New_York, and only while that
instant is still inside the XNYS session. A 15:30 slot on a 13:00 early close
is not published.
"""

from __future__ import annotations

import json
from datetime import datetime, time
from decimal import Decimal, InvalidOperation
from typing import Callable, Sequence
from zoneinfo import ZoneInfo

from app.league.models import Agent
from app.pipeline.kafka.producer import OutboundMessage

AGENT_CYCLE_TOPIC = "agent.cycle"
DEAD_TOPIC = "league.dead"
_NY = ZoneInfo("America/New_York")
SLOT_TIMES = (time(10, 0), time(12, 30), time(15, 30))
# Replay evaluation: five slots and no event-triggered cycles.
EVAL_SLOT_TIMES = (time(10, 0), time(11, 15), time(12, 30), time(14, 15), time(15, 30))


def slot_key_at(calendar, when: datetime, times: Sequence[time] = SLOT_TIMES) -> str | None:
    """The slot whose clock time is ``when``, when that instant is inside the session."""
    if when.tzinfo is None:
        raise ValueError("when must be timezone-aware")
    local = when.astimezone(_NY)
    clock = time(local.hour, local.minute)
    if clock not in times or local.second or local.microsecond:
        return None
    if not calendar.is_open(when):
        return None
    return f"{local.date().isoformat()}/{clock.strftime('%H:%M')}"


def parse_impact(raw: bytes | str | dict) -> dict | None:
    """None is poison: bad JSON, a missing event id, or a score that is not a decimal."""
    if isinstance(raw, (bytes, str)):
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            return None
    elif isinstance(raw, dict):
        body = raw
    else:
        return None
    if not isinstance(body, dict):
        return None
    event_id = body.get("event_id")
    if not isinstance(event_id, str) or not event_id:
        return None
    try:
        Decimal(str(body.get("impact_score")))
    except (InvalidOperation, ValueError):
        return None
    return body


def routed_agents(
    agents: Sequence[Agent],
    *,
    score: Decimal,
    names: set[str],
    interest_of: dict,
    threshold: Decimal,
) -> list[Agent]:
    """Agents whose interest set contains the root or an affected ticker."""
    if score < threshold:
        return []
    chosen: list[Agent] = []
    for agent in agents:
        interest = interest_of.get(agent.id) or interest_of.get(str(agent.id)) or set()
        if names & set(interest):
            chosen.append(agent)
    return chosen


def cycle_message(
    *,
    agent_id: str,
    portfolio_id: str,
    kind: str,
    game_time: datetime,
    event_id: str | None = None,
    slot_key: str | None = None,
) -> OutboundMessage:
    body = {
        "agent_id": agent_id,
        "event_id": event_id,
        "game_time": game_time.isoformat(),
        "kind": kind,
        "portfolio_id": portfolio_id,
        "slot_key": slot_key,
    }
    payload = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
    return OutboundMessage(topic=AGENT_CYCLE_TOPIC, key=agent_id, value=payload)


def publish_cycles(
    messages: Sequence[OutboundMessage],
    publish: Callable[[OutboundMessage], None],
) -> int:
    """Publish every message. A raise means the caller must not commit the offset."""
    for message in messages:
        publish(message)
    return len(messages)


def dead_letter(reason: str) -> OutboundMessage:
    """A reason only. The raw body can carry a key and is not copied."""
    payload = json.dumps({"reason": reason}, separators=(",", ":")).encode()
    return OutboundMessage(topic=DEAD_TOPIC, key=reason, value=payload)


def dispatch_impact(
    messages: Sequence[OutboundMessage],
    *,
    publish: Callable[[OutboundMessage], None],
    commit: Callable[[], None],
) -> int:
    """Publish, then commit. ``commit`` is not called when ``publish`` raises."""
    count = publish_cycles(messages, publish)
    commit()
    return count
