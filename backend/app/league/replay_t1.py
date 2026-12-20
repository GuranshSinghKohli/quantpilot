"""T+1 replay. Stocks Basic minute bars are end-of-day, so this is the arena run.

After ``REPLAY_START_HOUR_ET:REPLAY_START_MINUTE_ET`` (default 00:30 America/New_York)
the previous completed XNYS session is replayed on a ``ManualClock``:

1. The grouped daily close for that session, if it is not stored yet. A session
   date is requested only after ``eod_available`` (00:30 ET the next calendar day).
2. The rolling split refresh (today−lookback through today+lookahead).
3. News published during that session, through the existing Massive news
   adapter, scored into ``league.impact_events``. The request count is on
   the report. An article outside ``[open, close)`` is not scored.
4. Minute bars for the tickers that day needs: open positions, open orders,
   and the root and affected tickers of impact events published during the
   session. The request count is on the report.
5. The session's slots (10:00, 12:30, 15:30 ET, when that instant is inside
   the session) and each event, at that instant's game time. The split job
   runs at the open, before any cycle. Fills and stop-loss run after each
   instant. The equity snapshot is written at the close. Agents still see an
   article only once ``published_at`` is at or before game time.
   With ``schedule='eval'`` there are no event cycles. The slots are 10:00,
   11:15, 12:30, 14:15 and 15:30 ET, kept only inside the session, and each
   prompt adds the top 5 impact events with
   ``previous_slot < published_at <= game_time`` (the open for the first slot),
   ranked by score, then published_at, then event id. A prompt with no news
   is a ``no_news`` hold and the model is not called.

A ticker an agent proposes that has no in-session bar is fetched once, through
the caller's client, before the fill loop reaches the order. The production
client is ``build_massive_client``, which waits at ``MARKET_REQUESTS_PER_MINUTE``.
A ticker that already has an in-session bar is not requested again. If the
fetch raises, the order is left alone and the existing fill timeout expires it.
No price is invented.

Cycles are stored with ``run_mode='replay_t1'`` and called with ``mode='live'``,
so the look-ahead rules (bars, news, and the graph date filter) stay the ones
a live cycle uses at that game time. A second run adds no cycles, orders, or
bars: the slot and event claims already own that.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Callable, Sequence
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.league.config import LeagueSettings
from app.league.corporate import apply_due_splits
from app.league.cycle import load_slot_events, run_event_cycle, run_slot_cycle
from app.league.jobs import fill_open_orders, submit_stop_losses, write_equity_snapshot
from app.league.llm import is_ollama_model
from app.league.locks import MemoryLock
from app.league.market.daily_closes import eod_available, ready_sessions
from app.league.market.massive_data import fetch_minute_bars
from app.league.market.refresh import refresh_market
from app.league.models import AgentCycle, ImpactEvent, Order, Position, Rationale
from app.league.repo.bars import upsert_bars
from app.league.schedule import EVAL_SLOT_TIMES, SLOT_TIMES, slot_key_at

_NY = ZoneInfo("America/New_York")
_OPEN = frozenset({"accepted", "queued"})


class ReplayNotReady(RuntimeError):
    """The wall clock is still before the replay start, or no session has closed."""


@dataclass(frozen=True)
class ReplayReport:
    session_date: date
    minute_requests: int
    on_demand_requests: int
    close_calls: int
    split_calls: int
    cycles: int
    news_requests: int = 0
    events_stored: int = 0
    skipped_not_available: int = 0
    skipped: tuple[tuple[date, str], ...] = ()
    run_spent_usd: Decimal | None = None
    run_cap_usd: Decimal | None = None
    run_stopped: bool = False
    recovered_running: int = 0
    skipped_moments: int = 0


# ret_20d divides the newest close by the close 21 sessions earlier.
_STYLE_CLOSES = 21


def replay_ready(now: datetime, settings: LeagueSettings | None = None) -> bool:
    """True once the New York clock is at or after the configured start."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    desk = settings if settings is not None else LeagueSettings()
    local = now.astimezone(_NY)
    start = time(desk.REPLAY_START_HOUR_ET, desk.REPLAY_START_MINUTE_ET)
    return (local.hour, local.minute, local.second, local.microsecond) >= (
        start.hour,
        start.minute,
        0,
        0,
    )


SCHEDULES = ("game", "eval")
OLLAMA_LANE = "ollama"


def model_limits(spec: str) -> dict[str, int]:
    """Parse ``LEAGUE_MODEL_CONCURRENCY``: ``model=limit`` pairs, comma separated."""
    limits: dict[str, int] = {}
    for part in (spec or "").split(","):
        item = part.strip()
        if not item:
            continue
        model, sep, raw = item.rpartition("=")
        model = model.strip()
        if not sep or not model:
            raise ValueError(f"LEAGUE_MODEL_CONCURRENCY entry must be model=limit: {item!r}")
        try:
            limit = int(raw.strip())
        except ValueError as exc:
            raise ValueError(f"LEAGUE_MODEL_CONCURRENCY limit is not an integer: {item!r}") from exc
        if limit < 1:
            raise ValueError(f"LEAGUE_MODEL_CONCURRENCY limit must be at least 1: {item!r}")
        if model in limits:
            raise ValueError(f"LEAGUE_MODEL_CONCURRENCY lists {model!r} twice")
        limits[model] = limit
    return limits


class ModelLanes:
    """One semaphore per model. Every Ollama model shares one lane of width 1.

    An unlisted cloud model gets width 1.
    """

    def __init__(self, limits: dict[str, int]) -> None:
        self._limits = dict(limits)
        self._lanes: dict[str, threading.BoundedSemaphore] = {}
        self._lock = threading.Lock()

    def key(self, model: str) -> str:
        return OLLAMA_LANE if is_ollama_model(model) else model

    def width(self, model: str) -> int:
        if is_ollama_model(model):
            return 1
        return self._limits.get(model, 1)

    def lane(self, model: str) -> threading.BoundedSemaphore:
        key = self.key(model)
        with self._lock:
            found = self._lanes.get(key)
            if found is None:
                found = threading.BoundedSemaphore(self.width(model))
                self._lanes[key] = found
            return found


def mode_line(schedule: str) -> str:
    """First line of an arena script: which schedule this run uses."""
    if schedule == "eval":
        detail = "slots 10:00 11:15 12:30 14:15 15:30 ET, top-5 window events, no event cycles"
    elif schedule == "game":
        detail = "live game schedule, event-triggered cycles"
    else:
        raise ValueError(f"schedule must be game or eval: {schedule!r}")
    return f"mode {schedule} (run_mode=replay_t1; {detail})"


def eval_slots(calendar, session_date: date) -> list[tuple[datetime, str, datetime]]:
    """Evaluation slots inside the session as ``(game_time, slot_key, after)``.

    ``after`` is the previous kept slot, or the session open for the first.
    A slot at or after an early close is dropped.
    """
    bounds = calendar.session_bounds(session_date)
    if bounds is None:
        return []
    previous = bounds[0]
    found: list[tuple[datetime, str, datetime]] = []
    for slot in EVAL_SLOT_TIMES:
        when = datetime(
            session_date.year, session_date.month, session_date.day, slot.hour, slot.minute, tzinfo=_NY
        )
        key = slot_key_at(calendar, when, EVAL_SLOT_TIMES)
        if key is None:
            continue
        found.append((when, key, previous))
        previous = when
    return found


def cycle_moments(
    calendar, session_date: date, events: Sequence[ImpactEvent], schedule: str = "game"
) -> list[tuple[datetime, str, Any]]:
    """Slot and event instants inside the session, oldest first.

    ``schedule='eval'`` returns only the evaluation slots; each payload is
    ``(slot_key, after)``.
    """
    if schedule not in SCHEDULES:
        raise ValueError(f"schedule must be game or eval: {schedule!r}")
    if schedule == "eval":
        return [(when, "eval_slot", (key, after)) for when, key, after in eval_slots(calendar, session_date)]
    moments: list[tuple[datetime, str, Any]] = []
    for slot in SLOT_TIMES:
        when = datetime(
            session_date.year,
            session_date.month,
            session_date.day,
            slot.hour,
            slot.minute,
            tzinfo=_NY,
        )
        key = slot_key_at(calendar, when)
        if key is not None:
            moments.append((when, "slot", key))
    bounds = calendar.session_bounds(session_date)
    if bounds is None:
        return moments
    opened, closed = bounds
    for event in events:
        if opened <= event.published_at < closed:
            moments.append((event.published_at, "event", event))
    moments.sort(key=lambda item: (item[0], 0 if item[1] == "event" else 1))
    return moments


def session_tickers(session: Session, session_date: date, calendar) -> tuple[str, ...]:
    """Positions, open orders, and the session's impact names. Order is stable."""
    bounds = calendar.session_bounds(session_date)
    names: list[str] = []
    seen: set[str] = set()

    def add(ticker: str) -> None:
        if ticker and ticker not in seen:
            seen.add(ticker)
            names.append(ticker)

    for ticker in session.scalars(select(Position.ticker).order_by(Position.ticker.asc())).all():
        add(ticker)
    for ticker in session.scalars(
        select(Order.ticker)
        .where(Order.status.in_(tuple(_OPEN)))
        .order_by(Order.ticker.asc())
    ).all():
        add(ticker)
    if bounds is not None:
        opened, closed = bounds
        events = session.scalars(
            select(ImpactEvent)
            .where(ImpactEvent.published_at >= opened, ImpactEvent.published_at < closed)
            .order_by(ImpactEvent.published_at.asc(), ImpactEvent.id.asc())
        ).all()
        for event in events:
            add(event.root_ticker)
            for item in event.affected or []:
                if isinstance(item, dict) and isinstance(item.get("ticker"), str):
                    add(item["ticker"])
    return tuple(names)


def session_ready(now: datetime, session_date: date, settings: LeagueSettings | None = None) -> bool:
    """True once :func:`eod_available` says this session's end-of-day data may be requested."""
    return eod_available(now, session_date, settings)


def required_close_dates(calendar, session_date: date) -> frozenset[date]:
    """The replay session and the prior sessions a 20-day style return reads.

    A provider error on one of these dates stops the run. A date outside this
    set is optional: an early-data refusal is skipped.
    """
    found = [session_date]
    cursor = session_date
    while len(found) < _STYLE_CLOSES + 1:
        cursor = date.fromordinal(cursor.toordinal() - 1)
        if calendar.session_bounds(cursor) is not None:
            found.append(cursor)
    return frozenset(found)


_TERMINAL = ("completed", "failed")


def recover_interrupted(session: Session, agents: Sequence, session_date: date, calendar) -> int:
    """Delete this session's replay claims that a crashed process left ``running``.

    A replay is the only writer for its books, so a ``running`` row seen before
    the walk starts belongs to a process that died mid-cycle. A cycle's orders,
    rationales and final status commit together, so such a row owns nothing and
    the slot runs again from the start. A row that somehow owns an order is kept.
    """
    bounds = calendar.session_bounds(session_date)
    ids = [agent.id for agent in agents]
    if bounds is None or not ids:
        return 0
    opened, closed = bounds
    rows = session.scalars(
        select(AgentCycle).where(
            AgentCycle.agent_id.in_(ids),
            AgentCycle.run_mode == "replay_t1",
            AgentCycle.status == "running",
            or_(
                AgentCycle.slot_key.startswith(f"{session_date.isoformat()}/"),
                and_(
                    AgentCycle.slot_key.is_(None),
                    AgentCycle.started_at >= opened,
                    AgentCycle.started_at < closed,
                ),
            ),
        )
    ).all()
    removed = 0
    for row in rows:
        owned = session.scalar(select(Order.id).where(Order.cycle_id == row.id).limit(1))
        if owned is None:
            owned = session.scalar(select(Rationale.id).where(Rationale.cycle_id == row.id).limit(1))
        if owned is not None:
            continue
        session.delete(row)
        removed += 1
    session.commit()
    return removed


def moment_done(session: Session, kind: str, payload: Any, agents: Sequence, interest) -> bool:
    """True when every agent this moment routes to already has a finished cycle for it."""
    ids = [
        agent.id
        for agent in agents
        if not (kind == "event" and isinstance(interest, set) and interest.isdisjoint(_event_names(payload)))
    ]
    if not ids:
        return True
    if kind == "eval_slot":
        match = AgentCycle.slot_key == payload[0]
    elif kind == "slot":
        match = AgentCycle.slot_key == payload
    else:
        match = AgentCycle.event_id == str(payload.id)
    finished = session.scalar(
        select(func.count()).select_from(AgentCycle).where(
            AgentCycle.agent_id.in_(ids), match, AgentCycle.status.in_(_TERMINAL)
        )
    )
    return int(finished or 0) == len(ids)


def run_replay_t1(
    session: Session,
    *,
    now: datetime,
    calendar,
    market,
    universe,
    agents: Sequence,
    portfolio_ids: Sequence,
    base_url: str,
    settings: LeagueSettings | None = None,
    on: date | None = None,
    fetch: bool = True,
    news_client=None,
    news_edges: Sequence = (),
    run_spend: Any = None,
    schedule: str = "game",
    session_factory: Callable[[], Session] | None = None,
    workers: int | None = None,
    **cycle_kwargs: Any,
) -> ReplayReport:
    """Replay one completed session. ``now`` is the wall clock.

    ``on`` selects that session. When it is omitted, the previous completed
    session is used and the clock must already be past the daily start.
    A passed date waits until 00:30 ET on the following calendar day.
    ``news_client`` fetches that session's articles before the minute bars
    and the walk. ``fetch=False`` skips Massive entirely.
    ``schedule='eval'`` runs the five evaluation slots with their top impact
    events and no event-triggered cycles; ``'game'`` replays the live schedule.

    Each agent's daily token budget is ``LEAGUE_EVAL_DAILY_TOKEN_BUDGET`` unless
    the caller passes ``budget``. With ``session_factory`` and more than one
    worker (default ``LEAGUE_REPLAY_WORKERS``), the cycles of one slot run on a
    thread pool, one database session per cycle, at most
    ``LEAGUE_MODEL_CONCURRENCY`` at a time per model and one Ollama cycle at a
    time. Fills and stop-loss still run after the whole slot, in the main session.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if schedule not in SCHEDULES:
        raise ValueError(f"schedule must be game or eval: {schedule!r}")
    desk = settings if settings is not None else cycle_kwargs.get("settings") or LeagueSettings()
    pool_size = desk.LEAGUE_REPLAY_WORKERS if workers is None else workers
    if pool_size < 1:
        raise ValueError("workers must be at least 1")
    lanes = ModelLanes(model_limits(desk.LEAGUE_MODEL_CONCURRENCY))
    cycle_kwargs = dict(cycle_kwargs)
    cycle_kwargs.setdefault("budget", desk.LEAGUE_EVAL_DAILY_TOKEN_BUDGET)
    if on is None:
        if not replay_ready(now, desk):
            raise ReplayNotReady("replay starts at the configured New York time")
        finished = ready_sessions(calendar, now, 1, desk)
        if not finished:
            raise ReplayNotReady("no completed session")
        session_date = finished[0]
    else:
        if calendar.session_bounds(on) is None:
            raise ReplayNotReady(f"{on.isoformat()} is not a session")
        if not session_ready(now, on, desk):
            raise ReplayNotReady(f"{on.isoformat()} waits until 00:30 ET the next day")
        session_date = on
    names = tuple(listing.ticker for listing in universe.listings)
    news_requests = 0
    events_stored = 0
    skipped_not_available = 0
    skipped: tuple[tuple[date, str], ...] = ()
    if fetch:
        report = refresh_market(
            session,
            market,
            names,
            now,
            calendar,
            base_url=base_url,
            settings=desk,
            required=required_close_dates(calendar, session_date),
        )
        close_calls = report.close_calls
        split_calls = report.split_calls
        skipped_not_available = report.skipped_not_available
        skipped = tuple(report.skipped)
    else:
        close_calls = 0
        split_calls = 0
    bounds = calendar.session_bounds(session_date)
    if bounds is None:
        raise ReplayNotReady(f"{session_date.isoformat()} is not a session")
    opened, closed = bounds
    if fetch and news_client is not None:
        from app.league.session_news import fetch_session_news

        news_report = fetch_session_news(
            session,
            news_client,
            opened=opened,
            closed=closed,
            universe=names,
            now=now,
            edges=tuple(news_edges),
        )
        news_requests = news_report.requests
        events_stored = news_report.stored
        if news_report.texts:
            cycle_kwargs = dict(cycle_kwargs)
            merged = dict(cycle_kwargs.get("news_text") or {})
            merged.update(news_report.texts)
            cycle_kwargs["news_text"] = merged
    # Grouped closes for this session were requested only after eod_available.
    needed = session_tickers(session, session_date, calendar)
    minute_requests = (
        _ensure_bars(
            session, market, needed, session_date, calendar, base_url, now, settings=desk
        )
        if fetch
        else 0
    )
    from app.league.sim.clock import ManualClock

    clock = ManualClock(opened)
    apply_due_splits(session, clock.now(), calendar)
    events = session.scalars(
        select(ImpactEvent)
        .where(ImpactEvent.published_at >= opened, ImpactEvent.published_at < closed)
        .order_by(ImpactEvent.published_at.asc(), ImpactEvent.id.asc())
    ).all()
    interest = cycle_kwargs.get("interest")
    risk_of = {portfolio_id: agent.risk_level for agent, portfolio_id in zip(agents, portfolio_ids, strict=True)}
    cycles = 0
    on_demand = 0
    lock = MemoryLock()
    recovered = recover_interrupted(session, agents, session_date, calendar)
    moments = cycle_moments(calendar, session_date, events, schedule)
    first_open = next(
        (
            index
            for index, (_moment, kind, payload) in enumerate(moments)
            if not moment_done(session, kind, payload, agents, interest)
        ),
        len(moments),
    )
    # A resumed day skips the moments a crashed run finished. Their fills and
    # stop-losses already ran at their own clocks; rerunning them at a morning
    # clock would check afternoon positions against morning prices. The last
    # finished moment still runs: its cycles are already claimed, and its fill
    # and stop-loss pass is idempotent at that clock.
    skip_before = max(first_open - 1, 0)
    for index, (moment, kind, payload) in enumerate(moments):
        clock.set(moment)
        if index < skip_before:
            continue
        if run_spend is not None and run_spend.stopped:
            break
        cycles += _run_moment(
            session,
            kind=kind,
            payload=payload,
            game_time=clock.now(),
            agents=agents,
            portfolio_ids=portfolio_ids,
            universe=universe,
            interest=interest,
            cycle_kwargs=cycle_kwargs,
            settings=desk,
            calendar=calendar,
            run_spend=run_spend,
            session_factory=session_factory,
            workers=pool_size,
            lanes=lanes,
        )
        if fetch:
            on_demand += _ensure_bars(
                session,
                market,
                _open_order_tickers(session, session_date, calendar),
                session_date,
                calendar,
                base_url,
                now,
                settings=desk,
            )
        fill_open_orders(
            session, lock, clock.now(), clock, calendar, desk, portfolio_ids=tuple(portfolio_ids)
        )
        submit_stop_losses(
            session,
            lock,
            clock.now(),
            calendar,
            "balanced",
            risk_of=lambda portfolio, levels=risk_of: levels.get(portfolio.id, "balanced"),
            portfolio_ids=tuple(portfolio_ids),
        )
    clock.set(closed)
    if fetch:
        on_demand += _ensure_bars(
            session,
            market,
            _open_order_tickers(session, session_date, calendar),
            session_date,
            calendar,
            base_url,
            now,
            settings=desk,
        )
    fill_open_orders(
        session, lock, clock.now(), clock, calendar, desk, portfolio_ids=tuple(portfolio_ids)
    )
    write_equity_snapshot(session, lock, clock.now(), calendar, portfolio_ids=tuple(portfolio_ids))
    return ReplayReport(
        session_date=session_date,
        minute_requests=minute_requests,
        on_demand_requests=on_demand,
        close_calls=close_calls,
        split_calls=split_calls,
        cycles=cycles,
        news_requests=news_requests,
        events_stored=events_stored,
        skipped_not_available=skipped_not_available,
        skipped=skipped,
        run_spent_usd=None if run_spend is None else run_spend.spent,
        run_cap_usd=None if run_spend is None else run_spend.cap,
        run_stopped=False if run_spend is None else bool(run_spend.stopped),
        recovered_running=recovered,
        skipped_moments=skip_before,
    )


def _run_moment(
    session,
    *,
    kind,
    payload,
    game_time,
    agents,
    portfolio_ids,
    universe,
    interest,
    cycle_kwargs,
    settings,
    calendar,
    run_spend=None,
    session_factory: Callable[[], Session] | None = None,
    workers: int = 1,
    lanes: ModelLanes | None = None,
) -> int:
    kwargs = dict(cycle_kwargs)
    kwargs.pop("mode", None)
    kwargs.pop("run_mode", None)
    kwargs.pop("settings", None)
    kwargs.setdefault("calendar", calendar)
    desk = settings
    window = None
    slot_key = None
    if kind == "eval_slot":
        slot_key, after = payload
        window = load_slot_events(
            session, after=after, game_time=game_time, news_text=kwargs.get("news_text")
        )

    def cycle(db, agent, portfolio_id) -> None:
        common = dict(
            session=db,
            agent=agent,
            portfolio_id=portfolio_id,
            game_time=game_time,
            mode="live",
            run_mode="replay_t1",
            universe=universe,
            settings=desk,
            **kwargs,
        )
        if kind == "slot":
            run_slot_cycle(**common, slot_key=payload)
        elif kind == "eval_slot":
            run_slot_cycle(**common, slot_key=slot_key, slot_events=window)
        else:
            run_event_cycle(**common, event=payload)

    def stopped() -> bool:
        return run_spend is not None and run_spend.stopped

    chosen = [
        (agent, portfolio_id)
        for agent, portfolio_id in zip(agents, portfolio_ids, strict=True)
        if not (
            kind == "event"
            and isinstance(interest, set)
            and interest.isdisjoint(_event_names(payload))
        )
    ]
    if workers <= 1 or session_factory is None or len(chosen) <= 1:
        ran = 0
        for agent, portfolio_id in chosen:
            if stopped():
                break
            cycle(session, agent, portfolio_id)
            ran += 1
        return ran
    # Workers read committed rows only, so the main session's writes go first.
    session.commit()
    plan = [(type(agent), agent.id, agent.llm_model, portfolio_id) for agent, portfolio_id in chosen]
    gate = lanes if lanes is not None else ModelLanes({})

    def one(item) -> int:
        model_type, agent_id, model, portfolio_id = item
        if stopped():
            return 0
        with gate.lane(model):
            if stopped():
                return 0
            db = session_factory()
            try:
                cycle(db, db.get(model_type, agent_id), portfolio_id)
            finally:
                db.close()
        return 1

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="replay-slot") as pool:
        ran = sum(pool.map(one, plan))
    session.expire_all()
    return ran


def _event_names(event: ImpactEvent) -> set[str]:
    names = {event.root_ticker}
    for item in event.affected or []:
        if isinstance(item, dict) and isinstance(item.get("ticker"), str):
            names.add(item["ticker"])
    return names


def _open_order_tickers(session: Session, session_date: date, calendar) -> tuple[str, ...]:
    del session_date, calendar
    rows = session.scalars(
        select(Order.ticker).where(Order.status.in_(tuple(_OPEN))).order_by(Order.ticker.asc())
    ).all()
    seen: set[str] = set()
    ordered: list[str] = []
    for ticker in rows:
        if ticker not in seen:
            seen.add(ticker)
            ordered.append(ticker)
    return tuple(ordered)


def _has_session_bar(session: Session, ticker: str, session_date: date, calendar) -> bool:
    from app.league.models import Bar

    bounds = calendar.session_bounds(session_date)
    if bounds is None:
        return False
    opened, closed = bounds
    found = session.scalar(
        select(Bar.t)
        .where(Bar.ticker == ticker, Bar.t >= opened, Bar.t < closed)
        .limit(1)
    )
    return found is not None


def _ensure_bars(
    session,
    client,
    tickers: Sequence[str],
    session_date: date,
    calendar,
    base_url: str,
    now: datetime,
    settings: LeagueSettings | None = None,
) -> int:
    """Fetch minute bars that are not stored yet. A failed ticker is skipped.

    The request is made only when :func:`eod_available` is true for ``session_date``.
    """
    if not eod_available(now, session_date, settings):
        return 0
    calls = 0
    for ticker in tickers:
        if _has_session_bar(session, ticker, session_date, calendar):
            continue
        try:
            result = fetch_minute_bars(
                client,
                ticker,
                session_date,
                session_date,
                calendar,
                base_url=base_url,
            )
        except Exception:
            continue
        calls += result.calls
        upsert_bars(session, result.bars)
        session.commit()
    return calls
