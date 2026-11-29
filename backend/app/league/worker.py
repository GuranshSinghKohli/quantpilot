"""Agent-worker. Consumes ``agent.cycle`` and commits after the claim.

The claim row is committed inside the cycle before ``after_claim``. The
offset commit runs there, or when the claim finds the existing row. A poison
body is dead-lettered and its offset is committed. A database error before
the claim leaves the offset uncommitted so the message is retried.

The scheduler does not wait for this claim. A redelivered impact event
publishes another ``agent.cycle``. The claim index stops the second model call.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.league.cycle import CycleAbort, run_event_cycle, run_slot_cycle
from app.league.models import ImpactEvent
from app.league.schedule import dead_letter
from app.pipeline.kafka.producer import OutboundMessage

import uuid


def parse_cycle(raw: bytes | str | dict) -> dict | None:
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
    if body.get("kind") not in {"slot", "event"}:
        return None
    if not isinstance(body.get("agent_id"), str) or not body.get("portfolio_id"):
        return None
    if body["kind"] == "slot" and not body.get("slot_key"):
        return None
    if body["kind"] == "event" and not body.get("event_id"):
        return None
    try:
        datetime.fromisoformat(str(body.get("game_time")))
    except ValueError:
        return None
    return body


def handle_cycle(
    session: Session,
    raw: bytes | str | dict,
    *,
    commit: Callable[[], None],
    publish: Callable[[OutboundMessage], None] | None = None,
    **cycle_kwargs: Any,
) -> str:
    """Run one message. Returns ``dlq``, ``disabled``, ``claimed``, or ``duplicate``."""
    command = parse_cycle(raw)
    if command is None:
        if publish is not None:
            publish(dead_letter("poison_cycle"))
        commit()
        return "dlq"
    game_time = datetime.fromisoformat(command["game_time"])

    def after_claim(_owned: bool) -> None:
        commit()

    try:
        if command["kind"] == "slot":
            cycle = run_slot_cycle(
                session,
                agent=_agent(cycle_kwargs, command["agent_id"]),
                portfolio_id=uuid.UUID(command["portfolio_id"]),
                slot_key=command["slot_key"],
                game_time=game_time,
                after_claim=after_claim,
                **_rest(cycle_kwargs),
            )
        else:
            event = session.get(ImpactEvent, uuid.UUID(command["event_id"]))
            if event is None:
                return "missing_event"
            cycle = run_event_cycle(
                session,
                agent=_agent(cycle_kwargs, command["agent_id"]),
                portfolio_id=uuid.UUID(command["portfolio_id"]),
                event=event,
                game_time=game_time,
                after_claim=after_claim,
                **_rest(cycle_kwargs),
            )
    except CycleAbort as exc:
        if exc.error == "cycles_disabled":
            commit()
            return "disabled"
        raise
    if cycle.status == "running" and cycle.finished_at is None:
        return "claimed"
    return "duplicate" if cycle.attempts == 0 and cycle.finished_at is None else "claimed"


def _agent(kwargs: dict, agent_id: str):
    agents = kwargs.get("agents")
    if agents is None:
        return kwargs["agent"]
    for agent in agents:
        if str(agent.id) == agent_id:
            return agent
    raise KeyError(agent_id)


def _rest(kwargs: dict) -> dict:
    skip = {"agents", "agent"}
    return {key: value for key, value in kwargs.items() if key not in skip}
