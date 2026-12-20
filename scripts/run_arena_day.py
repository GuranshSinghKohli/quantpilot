"""Replay one XNYS session for the arena roster.

A live run uses dev database quantpilot, the seeded Neo4j graph on
bolt://localhost:7687, Massive, and the roster's models. It refuses port 7688.
``--dry-run`` uses a hold-only model client and makes no Massive calls. It may
use quantpilot_test. Any other database is refused. Dry-run does not open Neo4j.

The free roster also requires Ollama already listening, then warms each local
model once. This script does not start ``ollama serve``.

``--experiment`` names the books this run writes. A second experiment on the
same date gets its own twelve portfolios. ``scripts/run_arena_batch.py`` passes
the same flag for every session in the window.

``--schedule eval`` (default) runs the five evaluation slots with the top 5
impact events since the previous slot and no event-triggered cycles.

Example:
  backend/.venv/bin/python scripts/run_arena_day.py --experiment cloud-pilot --roster cloud
  backend/.venv/bin/python scripts/run_arena_day.py --experiment local-2026-11-27 --date 2026-11-20 --dry-run
"""

from __future__ import annotations

import argparse
import sys
import time
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
_BACKEND = Path(__file__).resolve().parents[1] / "backend"
_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from decimal import Decimal  # noqa: E402

from app.core.settings import get_settings  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.league.arena_day import (  # noqa: E402
    arena_database,
    assert_connected_database,
    ensure_roster,
    render_day_report,
    require_experiment_id,
)
from app.league.config import LeagueSettings  # noqa: E402
from app.league.cycle import ProposalBatch  # noqa: E402
from app.league.local_url import LeagueDatabaseRefused  # noqa: E402
from app.league.market.daily_closes import ready_sessions  # noqa: E402
from app.league.market.massive_data import MarketKeyMissing, build_massive_client  # noqa: E402
from app.league.neo4j_guard import (  # noqa: E402
    ArenaGraphRefused,
    LeagueNeo4jRefused,
    open_seeded_dev_graph,
)
from app.league.market.refresh import MarketDataUnavailable  # noqa: E402
from app.league.replay_t1 import ReplayNotReady, mode_line, run_replay_t1  # noqa: E402
from app.league.roster import (  # noqa: E402
    CLOUD_ROSTER_PATH,
    DEFAULT_ROSTER_PATH,
    FREE_ROSTER_PATH,
    RosterError,
    load_roster,
)
from app.league.session_news import NewsKeyMissing, load_trade_edges  # noqa: E402
from app.league.sim.xnys import XNYSCalendar  # noqa: E402
from app.league.universe import load_universe  # noqa: E402
from app.league.worker import warm_ollama_models  # noqa: E402
from app.league.llm import LeagueLLMClient, RunSpend  # noqa: E402
from app.pipeline.retry import RetryPolicy  # noqa: E402
from app.pipeline.sources.http import SourceClient, Throttle  # noqa: E402

class _DryMarket:
    def get_json(self, target, params=None, *, operation):
        raise RuntimeError("dry-run made a Massive call")


class _HoldModel:
    def generate_structured(self, **kwargs):
        del kwargs
        return SimpleNamespace(
            data=ProposalBatch(proposals=[]),
            tokens_in=1,
            tokens_out=1,
            cost_usd=Decimal("0"),
            cost_status="priced",
            latency_ms=1,
        )


class _ByAgent:
    def __init__(self, clients: dict[str, LeagueLLMClient]) -> None:
        self._clients = clients

    def generate_structured(self, **kwargs):
        agent_id = str((kwargs.get("context") or {}).get("agent_id") or "")
        return self._clients[agent_id].generate_structured(**kwargs)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run one arena session as a T+1 replay.")
    parser.add_argument("--experiment", required=True, help="Book label, for example cloud-pilot.")
    parser.add_argument("--date", help="YYYY-MM-DD. Default: previous completed XNYS session.")
    parser.add_argument("--roster", choices=("free", "default", "cloud"), default="default")
    parser.add_argument("--dry-run", action="store_true", help="Fake LLM. No Massive calls.")
    parser.add_argument(
        "--schedule",
        choices=("eval", "game"),
        default="eval",
        help="eval: five slots with top-5 window events, no event cycles (default). game: live schedule.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    print(mode_line(args.schedule), flush=True)
    try:
        experiment_id = require_experiment_id(args.experiment)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    calendar = XNYSCalendar()
    if args.date:
        try:
            session_date = date.fromisoformat(args.date)
        except ValueError:
            print("date must be YYYY-MM-DD", file=sys.stderr)
            return 2
    else:
        finished = ready_sessions(calendar, now, 1)
        if not finished:
            print("no completed session", file=sys.stderr)
            return 2
        session_date = finished[0]
    settings = get_settings()
    try:
        expected = arena_database(settings.DATABASE_URL, dry_run=args.dry_run)
    except LeagueDatabaseRefused as exc:
        print(str(exc), file=sys.stderr)
        return 2
    desk = LeagueSettings()
    if args.roster == "free":
        roster_path = FREE_ROSTER_PATH
    elif args.roster == "cloud":
        roster_path = CLOUD_ROSTER_PATH
    else:
        roster_path = DEFAULT_ROSTER_PATH
    try:
        rows = load_roster(_ROOT / roster_path)
    except RosterError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    universe = load_universe(_ROOT / "config" / "universe.csv")
    driver = None
    cypher = None
    session = None
    try:
        if not args.dry_run:
            driver, cypher = open_seeded_dev_graph(
                settings.NEO4J_URI, lambda uri: _dev_cypher(settings, uri)
            )
        if args.roster == "free" and not args.dry_run:
            if not _ollama_up(desk.OLLAMA_BASE_URL):
                print(
                    f"Ollama is not up at {desk.OLLAMA_BASE_URL}. Start it with OLLAMA_KEEP_ALIVE=2h ollama serve.",
                    file=sys.stderr,
                )
                return 2
            models = tuple(row.llm_model for row in rows)
            warm_ollama_models(models, lambda model: LeagueLLMClient(model))
        session = SessionLocal()
        assert_connected_database(session, expected)
        books = ensure_roster(
            session,
            rows,
            now=now,
            starting_cash=desk.STARTING_CASH,
            experiment_id=experiment_id,
        )
        spend = RunSpend(desk.LEAGUE_RUN_MAX_USD)
        if args.dry_run:
            market = _DryMarket()
            news_client = None
            cypher = None
            client = _HoldModel()
            edges = ()
        else:
            market = build_massive_client(settings)
            news_client = _news_client(settings)
            names = {listing.ticker for listing in universe.listings}
            edges = load_trade_edges(session, names)
            clients = {
                str(agent.id): LeagueLLMClient(
                    agent.llm_model,
                    run_spend=spend,
                    budget=desk.LEAGUE_EVAL_DAILY_TOKEN_BUDGET,
                )
                for agent, _portfolio in books
            }
            client = _ByAgent(clients)
        started = time.perf_counter()
        replay = run_replay_t1(
            session,
            now=now,
            calendar=calendar,
            market=market,
            universe=universe,
            agents=tuple(agent for agent, _portfolio in books),
            portfolio_ids=tuple(portfolio.id for _agent, portfolio in books),
            base_url=settings.MARKET_BASE_URL,
            settings=desk,
            on=session_date,
            fetch=not args.dry_run,
            news_client=news_client,
            news_edges=edges,
            client=client,
            cypher=cypher,
            run_spend=spend,
            schedule=args.schedule,
            session_factory=SessionLocal,
        )
        wall = time.perf_counter() - started
        bounds = calendar.session_bounds(session_date)
        if bounds is None:
            print(f"{session_date.isoformat()} is not a session", file=sys.stderr)
            return 2
        print(
            render_day_report(
                session,
                books,
                session_date=session_date,
                opened=bounds[0],
                closed=bounds[1],
                replay=replay,
                wall_seconds=wall,
                roster=args.roster,
                dry_run=args.dry_run,
                database=expected,
                experiment_id=experiment_id,
            ),
            end="",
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
        if session is not None:
            session.close()
        if driver is not None:
            driver.close()
    return 0


def _ollama_up(base_url: str) -> bool:
    url = base_url.rstrip("/") + "/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            return response.status == 200
    except Exception:
        return False


def _news_client(settings):
    key = settings.NEWS_API_KEY.get_secret_value().strip()
    if not key:
        raise NewsKeyMissing()
    return SourceClient(
        provider="massive",
        base_url=settings.NEWS_BASE_URL,
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
        timeout_s=settings.SOURCE_TIMEOUT_SECONDS,
        throttle=Throttle(settings.NEWS_REQUESTS_PER_MINUTE),
        policy=RetryPolicy.from_settings(settings),
        max_retry_after_s=settings.SOURCE_MAX_RETRY_AFTER_SECONDS,
    )


def _dev_cypher(settings, uri: str):
    from app.league.neo4j_guard import league_driver

    driver = league_driver(
        uri,
        (settings.NEO4J_USER, settings.NEO4J_PASSWORD.get_secret_value()),
    )

    def run(query, params):
        with driver.session() as graph:
            return [record.data() for record in graph.run(query, params or {})]

    return driver, run


if __name__ == "__main__":
    raise SystemExit(main())
