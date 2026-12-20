"""Replay a window of XNYS sessions for one experiment under one dollar cap.

Every day uses ``--schedule eval``: five slots (10:00, 11:15, 12:30, 14:15,
15:30 ET, dropped at or after an early close), the top 5 impact events since
the previous slot, and no event-triggered cycles.

- ``--experiment`` is required. Week 3 uses ``--experiment eval-v1 --roster cloud``.
- The mode is printed on the first line and the cap on the second. The batch default is $2.00 (``--max-usd`` overrides).
  One ``RunSpend`` covers the whole batch; a cumulative dollar line follows each day.
- Per-day reports go to ``logs/arena/<experiment>/<date>.txt`` (gitignored).
- Resume skips a day whose report ends with ``batch_day_complete <date>``.
- Without ``--confirm`` the batch prints the plan and the reset counts and stops.
  With ``--confirm`` it resets the experiment once, before the first day, when
  no day of the window is finished yet, then runs.

A live run uses dev quantpilot, Massive, and the roster's models.
``--dry-run`` uses a hold-only model client and no Massive calls; it may use
quantpilot_test and does not open Neo4j.

Example:
  backend/.venv/bin/python scripts/run_arena_batch.py --experiment eval-v1 --roster cloud \\
      --start 2026-10-16 --end 2026-12-10
  backend/.venv/bin/python scripts/run_arena_batch.py --experiment eval-v1 --roster cloud \\
      --start 2026-10-16 --end 2026-12-10 --confirm
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_BACKEND = _ROOT / "backend"
for entry in (_BACKEND, _ROOT / "scripts"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from sqlalchemy import func, select  # noqa: E402

import run_arena_day as day_cli  # noqa: E402
from app.core.settings import get_settings  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.league.arena_batch import (  # noqa: E402
    BATCH_MAX_USD,
    DayResult,
    batch_sessions,
    is_finished,
    report_path,
    run_batch,
)
from app.league.arena_day import (  # noqa: E402
    arena_database,
    assert_connected_database,
    ensure_roster,
    render_day_report,
    require_experiment_id,
)
from app.league.arena_reset import apply_arena_reset, plan_arena_reset, render_reset_plan  # noqa: E402
from app.league.config import LeagueSettings  # noqa: E402
from app.league.llm import LeagueLLMClient, RunSpend  # noqa: E402
from app.league.local_url import LeagueDatabaseRefused  # noqa: E402
from app.league.market.massive_data import MarketKeyMissing, build_massive_client  # noqa: E402
from app.league.market.refresh import MarketDataUnavailable  # noqa: E402
from app.league.models import AgentCycle  # noqa: E402
from app.league.neo4j_guard import ArenaGraphRefused, LeagueNeo4jRefused, open_seeded_dev_graph  # noqa: E402
from app.league.replay_t1 import ReplayNotReady, mode_line, run_replay_t1  # noqa: E402
from app.league.roster import CLOUD_ROSTER_PATH, DEFAULT_ROSTER_PATH, FREE_ROSTER_PATH, RosterError, load_roster  # noqa: E402
from app.league.session_news import NewsKeyMissing, load_trade_edges  # noqa: E402
from app.league.sim.xnys import XNYSCalendar  # noqa: E402
from app.league.universe import load_universe  # noqa: E402

_ROSTERS = {"free": FREE_ROSTER_PATH, "default": DEFAULT_ROSTER_PATH, "cloud": CLOUD_ROSTER_PATH}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Replay a window of sessions for one experiment.")
    parser.add_argument("--experiment", required=True)
    parser.add_argument("--start", required=True, help="YYYY-MM-DD, first session in the window.")
    parser.add_argument("--end", required=True, help="YYYY-MM-DD, last session in the window.")
    parser.add_argument("--roster", choices=tuple(_ROSTERS), default="cloud")
    parser.add_argument("--max-usd", default=str(BATCH_MAX_USD), help="Batch dollar cap. Default 2.00.")
    parser.add_argument("--confirm", action="store_true", help="Reset once, then run.")
    parser.add_argument("--dry-run", action="store_true", help="Hold-only model. No Massive calls.")
    parser.add_argument("--log-root", default=str(_ROOT / "logs"))
    return parser.parse_args(argv)


def parse_cap(raw: str) -> Decimal:
    try:
        cap = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError("max-usd must be a number") from exc
    if not cap.is_finite() or cap <= 0:
        raise ValueError("max-usd must be positive")
    return cap


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    print(mode_line("eval"), flush=True)
    try:
        experiment_id = require_experiment_id(args.experiment)
        cap = parse_cap(args.max_usd)
        start = date.fromisoformat(args.start)
        end = date.fromisoformat(args.end)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(f"run_cap_usd {cap} (batch default {BATCH_MAX_USD}; --max-usd overrides)", flush=True)
    calendar = XNYSCalendar()
    try:
        days = batch_sessions(calendar, start, end)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not days:
        print("no XNYS session in the window", file=sys.stderr)
        return 2
    settings = get_settings()
    try:
        expected = arena_database(settings.DATABASE_URL, dry_run=args.dry_run)
    except LeagueDatabaseRefused as exc:
        print(str(exc), file=sys.stderr)
        return 2
    log_root = Path(args.log_root)
    try:
        rows = load_roster(_ROOT / _ROSTERS[args.roster])
    except RosterError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    session = SessionLocal()
    driver = None
    try:
        assert_connected_database(session, expected)
        finished = [day for day in days if is_finished(report_path(log_root, experiment_id, day), day)]
        print(
            f"batch experiment={experiment_id} roster={args.roster} database={expected} "
            f"dry_run={str(args.dry_run).lower()} window={days[0].isoformat()}..{days[-1].isoformat()} "
            f"sessions={len(days)} finished={len(finished)}",
            flush=True,
        )
        plan = plan_arena_reset(session, experiment_id)
        if not args.confirm:
            sys.stdout.write(render_reset_plan(plan, day=days[0], database=expected, dry_run=True))
            print("plan only: pass --confirm to reset once and run", flush=True)
            return 0
        desk = LeagueSettings()
        universe = load_universe(_ROOT / "config" / "universe.csv")
        now = datetime.now(timezone.utc)
        books = ensure_roster(
            session, rows, now=now, starting_cash=desk.STARTING_CASH, experiment_id=experiment_id
        )
        spend = RunSpend(cap)
        cypher = None
        if args.dry_run:
            market = day_cli._DryMarket()
            news_client = None
            client = day_cli._HoldModel()
            edges = ()
        else:
            driver, cypher = open_seeded_dev_graph(
                settings.NEO4J_URI, lambda uri: day_cli._dev_cypher(settings, uri)
            )
            market = build_massive_client(settings)
            news_client = day_cli._news_client(settings)
            names = {listing.ticker for listing in universe.listings}
            edges = load_trade_edges(session, names)
            client = day_cli._ByAgent(
                {
                    str(agent.id): LeagueLLMClient(
                        agent.llm_model,
                        run_spend=spend,
                        budget=desk.LEAGUE_EVAL_DAILY_TOKEN_BUDGET,
                    )
                    for agent, _portfolio in books
                }
            )

        def reset() -> None:
            current = plan_arena_reset(session, experiment_id)
            sys.stdout.write(render_reset_plan(current, day=days[0], database=expected, dry_run=False))
            apply_arena_reset(session, current)
            session.commit()

        def run_day(day: date) -> DayResult:
            started = time.perf_counter()
            replay = run_replay_t1(
                session,
                now=datetime.now(timezone.utc),
                calendar=calendar,
                market=market,
                universe=universe,
                agents=tuple(agent for agent, _portfolio in books),
                portfolio_ids=tuple(portfolio.id for _agent, portfolio in books),
                base_url=settings.MARKET_BASE_URL,
                settings=desk,
                on=day,
                fetch=not args.dry_run,
                news_client=news_client,
                news_edges=edges,
                client=client,
                cypher=cypher,
                run_spend=spend,
                schedule="eval",
                session_factory=SessionLocal,
            )
            bounds = calendar.session_bounds(day)
            report = render_day_report(
                session,
                books,
                session_date=day,
                opened=bounds[0],
                closed=bounds[1],
                replay=replay,
                wall_seconds=time.perf_counter() - started,
                roster=args.roster,
                dry_run=args.dry_run,
                database=expected,
                experiment_id=experiment_id,
            )
            return DayResult(report=report, stopped=replay.run_stopped)

        def experiment_cost() -> Decimal:
            value = session.scalar(
                select(func.coalesce(func.sum(AgentCycle.cost_usd), 0)).where(
                    AgentCycle.experiment_id == experiment_id,
                    AgentCycle.run_mode == "replay_t1",
                )
            )
            return Decimal(value or 0)

        outcome = run_batch(
            days,
            log_root=log_root,
            experiment_id=experiment_id,
            run_day=run_day,
            spend=spend,
            reset=reset,
            experiment_cost=experiment_cost,
            echo=lambda line: print(line, flush=True),
        )
        print(
            f"batch ran={len(outcome.ran)} skipped={len(outcome.skipped)} "
            f"stopped_on={outcome.stopped_on.isoformat() if outcome.stopped_on else 'none'} "
            f"spent_usd {spend.spent} cap {spend.cap}",
            flush=True,
        )
    except (
        ReplayNotReady,
        MarketDataUnavailable,
        LeagueDatabaseRefused,
        LeagueNeo4jRefused,
        ArenaGraphRefused,
        MarketKeyMissing,
        NewsKeyMissing,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        session.close()
        if driver is not None:
            driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
