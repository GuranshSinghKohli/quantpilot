"""One arena day: the roster's books, then a T+1 replay, then a run report.

A live run connects only to the dev database ``quantpilot``. ``--dry-run``
may also use ``quantpilot_test`` so QA does not write the dev books. Every
other database name is refused before a connection, including ``roadsafety``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import Session

from app.league.config import LeagueSettings
from app.league.local_url import LeagueDatabaseRefused, assert_localhost_database_url
from app.league.cycle import STYLE_DROPS
from app.league.models import (
    Agent,
    AgentCycle,
    EquitySnapshot,
    League,
    LeagueMember,
    Order,
    Player,
    Portfolio,
    Rationale,
    Season,
)
from app.league.replay_t1 import ReplayReport
from app.league.llm_prices import load_price_catalog
from app.league.roster import RosterRow

ARENA_LEAGUE = "quantpilot-arena"
_SHADOW = ("linked", "unlinked", "unknown")
_NY = ZoneInfo("America/New_York")
_EXPERIMENT_ID = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")


def require_experiment_id(value: str) -> str:
    """One label such as ``local-2026-11-27`` or ``cloud-pilot``. ``legacy`` is the backfill."""
    if not isinstance(value, str) or _EXPERIMENT_ID.fullmatch(value) is None:
        raise ValueError(
            "experiment id must be 1-64 characters: lowercase letters, digits, and hyphens"
        )
    return value


def arena_database(url: str, *, dry_run: bool) -> str:
    """The database name, or a refusal. This does not open a connection."""
    assert_localhost_database_url(url)
    name = make_url(url).database or ""
    if name == "quantpilot":
        return name
    if dry_run and name == "quantpilot_test":
        return name
    raise LeagueDatabaseRefused(
        f"The arena refuses database {name!r}. A live run uses quantpilot. "
        "A dry run may also use quantpilot_test."
    )


def assert_connected_database(session: Session, expected: str) -> None:
    name = session.execute(text("SELECT current_database()")).scalar()
    if name != expected:
        raise LeagueDatabaseRefused(
            f"Connected to {name!r}. The arena was given {expected!r}."
        )


def ensure_roster(
    session: Session,
    rows: tuple[RosterRow, ...],
    *,
    now: datetime,
    starting_cash: Decimal,
    experiment_id: str,
) -> list[tuple[Agent, Portfolio]]:
    """Create this experiment's books. Another experiment's cash stays where it is.

    The desk owner is the arena's only league member. An agent book is not a
    membership, so experiments do not count against ``max_members``.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    experiment_id = require_experiment_id(experiment_id)
    league = session.scalar(select(League).where(League.name == ARENA_LEAGUE))
    if league is None:
        owner = _player(session, "arena-desk", "Arena desk", now)
        league = League(name=ARENA_LEAGUE, is_public=False, owner_id=owner.id, max_members=50)
        session.add(league)
        session.flush()
        session.add(LeagueMember(league_id=league.id, player_id=owner.id))
        session.add(
            Season(
                league_id=league.id,
                number=1,
                starts_at=now - timedelta(days=1),
                ends_at=now + timedelta(days=365),
                starting_cash=starting_cash,
                status="active",
            )
        )
        session.flush()
    season = session.scalar(
        select(Season).where(Season.league_id == league.id, Season.status == "active")
    )
    if season is None:
        raise RuntimeError(f"{ARENA_LEAGUE} has no active season")
    books: list[tuple[Agent, Portfolio]] = []
    for row in rows:
        agent = session.scalar(
            select(Agent).where(
                Agent.league_id == league.id,
                Agent.experiment_id == experiment_id,
                Agent.name == row.name,
            )
        )
        if agent is None:
            player = _player(session, _email_slug(row.name, experiment_id), row.name, now)
            agent = Agent(
                player_id=player.id,
                league_id=league.id,
                name=row.name,
                risk_level=row.risk_level,
                style=row.style,
                llm_model=row.llm_model,
                grounding_enabled=row.grounding_enabled,
                interests=list(row.interests),
                mode="autopilot",
                config_version=1,
                experiment_id=experiment_id,
            )
            session.add(agent)
            session.flush()
            portfolio = Portfolio(
                agent_id=agent.id,
                season_id=season.id,
                kind="actual",
                cash=starting_cash,
                experiment_id=experiment_id,
            )
            session.add(portfolio)
            session.flush()
        else:
            portfolio = session.scalar(
                select(Portfolio).where(
                    Portfolio.agent_id == agent.id,
                    Portfolio.season_id == season.id,
                    Portfolio.kind == "actual",
                )
            )
            if portfolio is None:
                raise RuntimeError(f"{row.name} has no actual portfolio")
        books.append((agent, portfolio))
    session.commit()
    return books


@dataclass
class AgentLine:
    name: str
    grounding: bool
    style: str
    risk_level: str
    model: str
    statuses: dict[str, int] = field(default_factory=dict)
    holds: int = 0
    no_news: int = 0
    retries: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    shadow: dict[str, int] = field(default_factory=lambda: {key: 0 for key in _SHADOW})
    equity: Decimal | None = None
    attempt1: dict[str, int] = field(default_factory=dict)
    final_rejects: dict[str, int] = field(default_factory=dict)
    reject_counts: dict[str, int] = field(default_factory=dict)
    infra: dict[str, int] = field(default_factory=dict)
    normalized: dict[str, int] = field(default_factory=dict)
    style_dropped: int = 0
    latencies: list[int] = field(default_factory=list)
    cycle_ids: list = field(default_factory=list)
    called_tokens_in: list[int] = field(default_factory=list)
    called_tokens_out: list[int] = field(default_factory=list)
    transport_retries: int = 0
    rate_limit_retries: int = 0
    rate_limit_final: int = 0


def render_day_report(
    session: Session,
    books: list[tuple[Agent, Portfolio]],
    *,
    session_date: date,
    opened: datetime,
    closed: datetime,
    replay: ReplayReport,
    wall_seconds: float,
    roster: str,
    dry_run: bool,
    database: str,
    experiment_id: str | None = None,
) -> str:
    """Plain-text run report for one experiment's books on ``session_date``."""
    label = experiment_id
    if label is None and books:
        label = books[0][0].experiment_id
    if not label:
        label = "legacy"
    lines = [
        f"arena_day {session_date.isoformat()} experiment={label} roster={roster} dry_run={str(dry_run).lower()} database={database}",
        f"wall_seconds {wall_seconds:.3f}",
        (
            "massive_requests "
            f"news={replay.news_requests} close={replay.close_calls} splits={replay.split_calls} "
            f"minute={replay.minute_requests} on_demand={replay.on_demand_requests} "
            f"total={replay.news_requests + replay.close_calls + replay.split_calls + replay.minute_requests + replay.on_demand_requests}"
        ),
        f"skipped_not_available {replay.skipped_not_available}",
        *[f"  {day.isoformat()} {status}" for day, status in replay.skipped],
        f"events_stored {replay.events_stored}",
        (
            f"resume recovered_running={replay.recovered_running} skipped_moments={replay.skipped_moments} "
            "(running claims left by a crashed run are re-run; finished slots are not re-walked)"
        ),
        _run_cap_line(replay),
        "cycles",
    ]
    orders = {"accepted": 0, "filled": 0, "expired": 0, "rejected": 0}
    portfolio_ids = [portfolio.id for _agent, portfolio in books]
    if portfolio_ids:
        order_rows = session.execute(
            select(Order.status).where(
                Order.portfolio_id.in_(portfolio_ids),
                Order.experiment_id == label,
                Order.game_time >= opened,
                Order.game_time < closed,
            )
        ).all()
        for (status,) in order_rows:
            if status in orders:
                orders[status] += 1
    agent_lines = [
        _agent_line(session, agent, portfolio.id, session_date, closed, label)
        for agent, portfolio in books
    ]
    for line in agent_lines:
        lines.append(
            f"  {line.name} grounding={str(line.grounding).lower()} "
            f"status={_status_text(line.statuses)} holds={line.holds} retries={line.retries} "
            f"tokens_in={line.tokens_in} tokens_out={line.tokens_out}"
        )
    lines.append(
        "orders "
        + " ".join(f"{name}={count}" for name, count in orders.items())
    )
    lines.append("rate_limit_by_model (429 retries; cycles that still ended rate_limit; cycles that called the model)")
    lines.extend(_rate_limit_lines(agent_lines) or ["  none"])
    lines.append("shadow_first_attempt")
    for line in agent_lines:
        shadow = " ".join(f"{name}={line.shadow[name]}" for name in _SHADOW)
        lines.append(
            f"  {line.style}/{line.risk_level}/{line.model} "
            f"{'grounded' if line.grounding else 'ungrounded'} {line.name} {shadow}"
        )
    lines.append("rejects_attempt_1")
    for line in agent_lines:
        lines.append(f"  {_twin_label(line)} {_reason_text(line.attempt1)}")
    lines.append("rejects_final")
    for line in agent_lines:
        lines.append(f"  {_twin_label(line)} {_reason_text(line.final_rejects)}")
    lines.append("top_rejects_by_twin")
    for line in agent_lines:
        lines.append(f"  {_twin_label(line)} {_top_text(line.reject_counts)}")
    lines.append("top_rejects_by_model")
    for model, counts in _rejects_by_model(agent_lines):
        lines.append(f"  {model} {_top_text(counts)}")
    lines.append("infra")
    infra = _infra_lines(agent_lines)
    lines.extend(infra or ["  none"])
    total, forms = _normalized_totals(agent_lines)
    lines.append(f"normalized_fields {total}")
    if forms:
        lines.append("  " + " ".join(f"{name}={count}" for name, count in sorted(forms.items())))
    lines.append(f"style_dropped {sum(line.style_dropped for line in agent_lines)}")
    lines.append(
        f"no_news {sum(line.no_news for line in agent_lines)} "
        "(eval slots with no news in the prompt; no model call; out of rate denominators)"
    )
    lines.append(f"grounding_kind {_grounding_text(_grounding_counts(session, agent_lines))}")
    lines.append("latency_p50_ms")
    for model, latency in _latency_p50(agent_lines):
        lines.append(f"  {model} {latency}")
    lines.append("tokens_per_cycle (cycles that called the model; all attempts summed)")
    token_lines = _token_lines(agent_lines)
    lines.extend(token_lines or ["  none"])
    lines.append(
        f"transport_retries total={sum(line.transport_retries for line in agent_lines)} "
        f"rate_limit={sum(line.rate_limit_retries for line in agent_lines)} "
        "(429 waits honour Retry-After, max 4 tries, max 60s each)"
    )
    for model, (retries, waited) in _retries_by_model(agent_lines):
        lines.append(f"  {model} retries={retries} rate_limit={waited}")
    lines.append("equity")
    for line in agent_lines:
        equity = "missing" if line.equity is None else f"{line.equity:.4f}"
        lines.append(f"  {line.name} {equity}")
    return "\n".join(lines) + "\n"


def _run_cap_line(replay: ReplayReport) -> str:
    if replay.run_cap_usd is None:
        return "run_cap_usd unset"
    spent = Decimal("0") if replay.run_spent_usd is None else replay.run_spent_usd
    return (
        f"run_cap_usd {replay.run_cap_usd} spent {spent} "
        f"stopped {str(replay.run_stopped).lower()}"
    )


def _agent_line(
    session, agent: Agent, portfolio_id, session_date: date, closed: datetime, experiment_id: str
) -> AgentLine:
    prefix = f"{session_date.isoformat()}/"
    cycles = session.scalars(
        select(AgentCycle).where(
            AgentCycle.agent_id == agent.id,
            AgentCycle.experiment_id == experiment_id,
            AgentCycle.run_mode == "replay_t1",
        )
    ).all()
    line = AgentLine(
        name=agent.name,
        grounding=bool(agent.grounding_enabled),
        style=agent.style,
        risk_level=agent.risk_level,
        model=agent.llm_model,
    )
    for cycle in cycles:
        in_day = (cycle.slot_key or "").startswith(prefix) or (
            cycle.trigger == "event"
            and cycle.started_at.astimezone(_NY).date() == session_date
        )
        if not in_day:
            continue
        line.statuses[cycle.status] = line.statuses.get(cycle.status, 0) + 1
        if cycle.is_hold:
            line.holds += 1
        if cycle.error == "no_news":
            line.no_news += 1
        if cycle.error == "rate_limit":
            line.rate_limit_final += 1
        if cycle.attempts >= 2:
            line.retries += 1
        line.tokens_in += int(cycle.tokens_in or 0)
        line.tokens_out += int(cycle.tokens_out or 0)
        if cycle.attempts and cycle.attempts > 0:
            line.called_tokens_in.append(int(cycle.tokens_in or 0))
            line.called_tokens_out.append(int(cycle.tokens_out or 0))
        _count_retries(line, cycle.attempts_raw)
        line.cycle_ids.append(cycle.id)
        if cycle.style_dropped:
            line.style_dropped += 1
        if cycle.latency_ms is not None:
            line.latencies.append(int(cycle.latency_ms))
        _count_reasons(line.attempt1, cycle.first_attempt_rejects, skip=_ENGINE)
        _count_reasons(line.final_rejects, cycle.rejection_reasons, skip=_ENGINE)
        _count_reasons(line.final_rejects, cycle.drop_reasons, only=STYLE_DROPS)
        _count_reasons(line.reject_counts, cycle.first_attempt_rejects, skip=_ENGINE)
        _count_reasons(line.reject_counts, cycle.rejection_reasons, skip=_ENGINE)
        _count_reasons(line.infra, cycle.first_attempt_rejects, only=_ENGINE)
        _count_reasons(line.infra, cycle.rejection_reasons, only=_ENGINE)
        _count_forms(line.normalized, cycle.attempts_raw)
        for shadow in cycle.shadow_results or []:
            if not isinstance(shadow, dict) or shadow.get("attempt") != 1:
                continue
            status = shadow.get("status")
            if status in line.shadow:
                line.shadow[status] += 1
    snapshot = session.get(EquitySnapshot, (portfolio_id, closed))
    if snapshot is not None:
        line.equity = snapshot.equity
    return line


def _status_text(statuses: dict[str, int]) -> str:
    if not statuses:
        return "none"
    return ",".join(f"{name}:{count}" for name, count in sorted(statuses.items()))


def _twin_label(line: AgentLine) -> str:
    side = "grounded" if line.grounding else "ungrounded"
    return f"{line.style}/{line.risk_level}/{line.model} {side} {line.name}"


def _reason_text(counts: dict[str, int]) -> str:
    if not counts:
        return "none"
    return " ".join(f"{name}={count}" for name, count in sorted(counts.items()))


def _top_text(counts: dict[str, int]) -> str:
    if not counts:
        return "none"
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return " ".join(f"{name}={count}" for name, count in ordered)


def _count_forms(bucket: dict[str, int], rows) -> None:
    if not isinstance(rows, list):
        return
    for record in rows:
        if not isinstance(record, dict):
            continue
        forms = record.get("normalized")
        if not isinstance(forms, list):
            continue
        for item in forms:
            if not isinstance(item, dict) or not item.get("form"):
                continue
            form = str(item["form"])
            bucket[form] = bucket.get(form, 0) + 1


def _rejects_by_model(lines: list[AgentLine]) -> list[tuple[str, dict[str, int]]]:
    merged: dict[str, dict[str, int]] = {}
    for line in lines:
        bucket = merged.setdefault(line.model, {})
        for reason, count in line.reject_counts.items():
            bucket[reason] = bucket.get(reason, 0) + count
    return sorted(merged.items())


def _normalized_totals(lines: list[AgentLine]) -> tuple[int, dict[str, int]]:
    forms: dict[str, int] = {}
    for line in lines:
        for name, count in line.normalized.items():
            forms[name] = forms.get(name, 0) + count
    return sum(forms.values()), forms


_ENGINE = frozenset({"decoder_runaway", "output_truncated"})


def _infra_lines(agent_lines: list[AgentLine]) -> list[str]:
    """Engine failures by model and the price-file pin. Format rates omit these."""
    catalog = load_price_catalog()
    totals: dict[tuple[str, str], dict[str, int]] = {}
    for line in agent_lines:
        row = catalog.get(line.model)
        provider = row.provider_order[0] if row is not None and row.provider_order else "unpinned"
        for reason in sorted(_ENGINE):
            count = line.infra.get(reason, 0)
            if count <= 0:
                continue
            bucket = totals.setdefault((line.model, provider), {})
            bucket[reason] = bucket.get(reason, 0) + count
    return [
        f"  {model} {provider} " + " ".join(f"{reason}={count}" for reason, count in sorted(counts.items()))
        for (model, provider), counts in sorted(totals.items())
    ]


def _count_retries(line: AgentLine, rows) -> None:
    if not isinstance(rows, list):
        return
    for record in rows:
        if not isinstance(record, dict):
            continue
        retries = record.get("retries")
        waited = record.get("rate_limit_retries")
        if isinstance(retries, int) and retries > 0:
            line.transport_retries += retries
        if isinstance(waited, int) and waited > 0:
            line.rate_limit_retries += waited


def _retries_by_model(lines: list[AgentLine]) -> list[tuple[str, tuple[int, int]]]:
    merged: dict[str, list[int]] = {}
    for line in lines:
        bucket = merged.setdefault(line.model, [0, 0])
        bucket[0] += line.transport_retries
        bucket[1] += line.rate_limit_retries
    return [(model, (pair[0], pair[1])) for model, pair in sorted(merged.items())]


def _rate_limit_lines(lines: list[AgentLine]) -> list[str]:
    merged: dict[str, list[int]] = {}
    for line in lines:
        bucket = merged.setdefault(line.model, [0, 0, 0])
        bucket[0] += line.rate_limit_retries
        bucket[1] += line.rate_limit_final
        bucket[2] += len(line.called_tokens_in)
    return [
        f"  {model} rate_limit_retries={retries} rate_limit_final={final} called={called}"
        for model, (retries, final, called) in sorted(merged.items())
    ]


def nearest_rank(values: list[int], percent: int) -> int:
    """Nearest-rank percentile: the smallest value with ``percent``% at or below it."""
    if not values:
        raise ValueError("values must not be empty")
    if not 0 < percent <= 100:
        raise ValueError("percent must be in (0, 100]")
    ordered = sorted(values)
    return ordered[(len(ordered) * percent + 99) // 100 - 1]


def _token_lines(lines: list[AgentLine]) -> list[str]:
    tokens_in: dict[str, list[int]] = {}
    tokens_out: dict[str, list[int]] = {}
    for line in lines:
        tokens_in.setdefault(line.model, []).extend(line.called_tokens_in)
        tokens_out.setdefault(line.model, []).extend(line.called_tokens_out)
    found = []
    for model in sorted(tokens_in):
        seen_in = tokens_in[model]
        seen_out = tokens_out[model]
        if not seen_in:
            continue
        found.append(
            f"  {model} cycles={len(seen_in)} "
            f"in_p50={nearest_rank(seen_in, 50)} in_p95={nearest_rank(seen_in, 95)} "
            f"out_p50={nearest_rank(seen_out, 50)} out_p95={nearest_rank(seen_out, 95)}"
        )
    return found


def _count_reasons(
    bucket: dict[str, int],
    rows,
    *,
    only: frozenset[str] | None = None,
    skip: frozenset[str] | None = None,
) -> None:
    if not isinstance(rows, list):
        return
    for row in rows:
        if not isinstance(row, dict):
            continue
        reason = row.get("reason")
        if not reason or (only is not None and reason not in only):
            continue
        if skip is not None and reason in skip:
            continue
        bucket[str(reason)] = bucket.get(str(reason), 0) + 1


def _grounding_counts(session: Session, lines: list[AgentLine]) -> dict[str, int]:
    cycle_ids = [cycle_id for line in lines for cycle_id in line.cycle_ids]
    counts = {"direct": 0, "path": 0}
    if not cycle_ids:
        return counts
    rows = session.execute(
        select(Rationale.grounding_kind).where(Rationale.cycle_id.in_(cycle_ids))
    ).all()
    for (kind,) in rows:
        if kind in counts:
            counts[kind] += 1
    return counts


def _grounding_text(counts: dict[str, int]) -> str:
    return " ".join(f"{name}={counts[name]}" for name in ("direct", "path"))


def _latency_p50(lines: list[AgentLine]) -> list[tuple[str, int]]:
    by_model: dict[str, list[int]] = {}
    for line in lines:
        by_model.setdefault(line.model, []).extend(line.latencies)
    ranked: list[tuple[str, int]] = []
    for model in sorted(by_model):
        values = by_model[model]
        if not values:
            continue
        ordered = sorted(values)
        index = (len(ordered) * 50 + 99) // 100 - 1
        ranked.append((model, ordered[index]))
    return ranked


def _player(session: Session, slug: str, display: str, now: datetime) -> Player:
    email = f"{slug}@local.quantpilot"
    user_id = session.execute(
        text("SELECT id FROM public.users WHERE email = :email"),
        {"email": email},
    ).scalar()
    if user_id is None:
        user_id = session.execute(
            text(
                """
                INSERT INTO public.users (email, hashed_password, created_at)
                VALUES (:email, 'not-a-login', :created)
                RETURNING id
                """
            ),
            {"email": email, "created": now},
        ).scalar_one()
    player = session.scalar(select(Player).where(Player.user_id == user_id))
    if player is None:
        player = Player(user_id=user_id, display_name=display, avatar_id="arena")
        session.add(player)
        session.flush()
    return player


def _email_slug(name: str, experiment_id: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in name).strip("-")
    experiment = "".join(ch.lower() if ch.isalnum() else "-" for ch in experiment_id).strip("-")
    return f"arena-{experiment or 'legacy'}-{cleaned or 'agent'}"
