"""One arena day: the roster's books, then a T+1 replay, then a run report.

A live run connects only to the dev database ``quantpilot``. ``--dry-run``
may also use ``quantpilot_test`` so QA does not write the dev books. Every
other database name is refused before a connection, including ``roadsafety``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import Session

from app.league.config import LeagueSettings
from app.league.local_url import LeagueDatabaseRefused, assert_localhost_database_url
from app.league.models import (
    Agent,
    AgentCycle,
    EquitySnapshot,
    League,
    LeagueMember,
    Order,
    Player,
    Portfolio,
    Season,
)
from app.league.replay_t1 import ReplayReport
from app.league.roster import RosterRow

ARENA_LEAGUE = "quantpilot-arena"
_SHADOW = ("linked", "unlinked", "unknown")
_NY = ZoneInfo("America/New_York")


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
) -> list[tuple[Agent, Portfolio]]:
    """Create the arena league and any missing roster books. Cash already stored stays."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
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
            select(Agent).where(Agent.league_id == league.id, Agent.name == row.name)
        )
        if agent is None:
            player = _player(session, _email_slug(row.name), row.name, now)
            session.add(LeagueMember(league_id=league.id, player_id=player.id))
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
            )
            session.add(agent)
            session.flush()
            portfolio = Portfolio(
                agent_id=agent.id,
                season_id=season.id,
                kind="actual",
                cash=starting_cash,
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
    retries: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    shadow: dict[str, int] = field(default_factory=lambda: {key: 0 for key in _SHADOW})
    equity: Decimal | None = None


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
) -> str:
    """Plain-text run report for the books that just played ``session_date``."""
    lines = [
        f"arena_day {session_date.isoformat()} roster={roster} dry_run={str(dry_run).lower()} database={database}",
        f"wall_seconds {wall_seconds:.3f}",
        (
            "massive_requests "
            f"news={replay.news_requests} close={replay.close_calls} splits={replay.split_calls} "
            f"minute={replay.minute_requests} on_demand={replay.on_demand_requests} "
            f"total={replay.news_requests + replay.close_calls + replay.split_calls + replay.minute_requests + replay.on_demand_requests}"
        ),
        f"events_stored {replay.events_stored}",
        "cycles",
    ]
    orders = {"accepted": 0, "filled": 0, "expired": 0, "rejected": 0}
    portfolio_ids = [portfolio.id for _agent, portfolio in books]
    if portfolio_ids:
        order_rows = session.execute(
            select(Order.status).where(
                Order.portfolio_id.in_(portfolio_ids),
                Order.game_time >= opened,
                Order.game_time < closed,
            )
        ).all()
        for (status,) in order_rows:
            if status in orders:
                orders[status] += 1
    for agent, portfolio in books:
        line = _agent_line(session, agent, portfolio.id, session_date, closed)
        lines.append(
            f"  {line.name} grounding={str(line.grounding).lower()} "
            f"status={_status_text(line.statuses)} holds={line.holds} retries={line.retries} "
            f"tokens_in={line.tokens_in} tokens_out={line.tokens_out}"
        )
    lines.append(
        "orders "
        + " ".join(f"{name}={count}" for name, count in orders.items())
    )
    lines.append("shadow_first_attempt")
    for agent, portfolio in books:
        line = _agent_line(session, agent, portfolio.id, session_date, closed)
        shadow = " ".join(f"{name}={line.shadow[name]}" for name in _SHADOW)
        lines.append(
            f"  {line.style}/{line.risk_level}/{line.model} "
            f"{'grounded' if line.grounding else 'ungrounded'} {line.name} {shadow}"
        )
    lines.append("equity")
    for agent, portfolio in books:
        line = _agent_line(session, agent, portfolio.id, session_date, closed)
        equity = "missing" if line.equity is None else f"{line.equity:.4f}"
        lines.append(f"  {line.name} {equity}")
    return "\n".join(lines) + "\n"


def _agent_line(session, agent: Agent, portfolio_id, session_date: date, closed: datetime) -> AgentLine:
    prefix = f"{session_date.isoformat()}/"
    cycles = session.scalars(
        select(AgentCycle).where(
            AgentCycle.agent_id == agent.id,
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
        if cycle.attempts >= 2:
            line.retries += 1
        line.tokens_in += int(cycle.tokens_in or 0)
        line.tokens_out += int(cycle.tokens_out or 0)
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


def _email_slug(name: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in name).strip("-")
    return f"arena-{cleaned or 'agent'}"
