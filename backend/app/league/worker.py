"""Agent-worker. Consumes ``agent.cycle`` and commits after the claim.

The claim row is committed inside the cycle before ``after_claim``. The
offset commit runs there, or when the claim finds the existing row. A poison
body is dead-lettered and its offset is committed. A database error before
the claim leaves the offset uncommitted so the message is retried.

The scheduler does not wait for this claim. A redelivered impact event
publishes another ``agent.cycle``. The claim index stops the second model call.

Ollama models are warmed once at startup and then run one cycle at a time.
Cloud models are not capped. The warm-up is not a cycle and its tokens are
not added to an agent's budget.
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime
from typing import Any, Callable, Sequence, TypeVar

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.league.config import LeagueSettings
from app.league.cycle import CycleAbort, run_event_cycle, run_slot_cycle
from app.league.llm import is_ollama_model
from app.league.locks import JobLock, agent_lock_name, agent_lock_ttl, lock_token
from app.league.models import ImpactEvent
from app.league.schedule import dead_letter
from app.pipeline.kafka.producer import OutboundMessage

T = TypeVar("T")


class WarmAck(BaseModel):
    ok: bool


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


def warm_ollama_models(models: Sequence[str], client_for: Callable[[str], Any]) -> tuple[str, ...]:
    """One short call per distinct Ollama model. Nothing is written to ``agent_cycles``."""
    warmed: list[str] = []
    for model in models:
        if not is_ollama_model(model) or model in warmed:
            continue
        client = client_for(model)
        client.generate_structured(
            system="Reply with JSON only.",
            user='{"ok": true}',
            schema=WarmAck,
            prompt_name="ollama_warmup",
            prompt_version="v1",
            context={"tokens_used": 0, "agent_id": "", "cycle_id": ""},
        )
        warmed.append(model)
    return tuple(warmed)


def run_with_provider_cap(jobs: Sequence[tuple[str, Callable[[], T]]]) -> list[T]:
    """Ollama jobs run one at a time. Other jobs run together."""
    results: list[Any] = [None] * len(jobs)
    errors: list[BaseException] = []
    gate = threading.Lock()

    def run_one(index: int, fn: Callable[[], T]) -> None:
        try:
            value = fn()
        except BaseException as exc:
            with gate:
                errors.append(exc)
            return
        results[index] = value

    cloud = [
        threading.Thread(target=run_one, args=(index, fn))
        for index, (model, fn) in enumerate(jobs)
        if not is_ollama_model(model)
    ]
    ollama = [(index, fn) for index, (model, fn) in enumerate(jobs) if is_ollama_model(model)]

    def run_ollama() -> None:
        for index, fn in ollama:
            run_one(index, fn)

    local = threading.Thread(target=run_ollama)
    for thread in cloud:
        thread.start()
    local.start()
    for thread in cloud:
        thread.join()
    local.join()
    if errors:
        raise errors[0]
    return results


def handle_cycle(
    session: Session,
    raw: bytes | str | dict,
    *,
    commit: Callable[[], None],
    publish: Callable[[OutboundMessage], None] | None = None,
    **cycle_kwargs: Any,
) -> str:
    """Run one message. Returns ``dlq``, ``disabled``, ``claimed``, ``locked``, or ``duplicate``."""
    lock: JobLock | None = cycle_kwargs.pop("lock", None)
    locked_at: datetime | None = cycle_kwargs.pop("locked_at", None)
    settings: LeagueSettings | None = cycle_kwargs.get("settings")
    command = parse_cycle(raw)
    if command is None:
        if publish is not None:
            publish(dead_letter("poison_cycle"))
        commit()
        return "dlq"
    game_time = datetime.fromisoformat(command["game_time"])
    agent = _agent(cycle_kwargs, command["agent_id"])
    held: tuple[str, str] | None = None
    if lock is not None:
        if locked_at is None or locked_at.tzinfo is None:
            raise ValueError("locked_at must be timezone-aware when a lock is used")
        desk = settings if settings is not None else LeagueSettings()
        name = agent_lock_name(agent.id)
        token = lock_token()
        if not lock.acquire(name, token, agent_lock_ttl(desk, agent.llm_model), locked_at):
            return "locked"
        held = (name, token)

    def after_claim(_owned: bool) -> None:
        commit()

    try:
        if command["kind"] == "slot":
            cycle = run_slot_cycle(
                session,
                agent=agent,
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
                agent=agent,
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
    finally:
        if held is not None and lock is not None:
            lock.release(held[0], held[1])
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
