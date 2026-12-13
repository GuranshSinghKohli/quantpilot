"""Load unadjusted daily closes and split events into the league schema.

One grouped request per completed session, then one paged splits request
for that window. A second run skips a session date that already has a row.
It still requests splits, so a ratio that appears after the first run is
stored. The API key is never printed. Real rows are not written by the test suite.

The database must already be on league revision 0004. This script does not
migrate. Dev stays where you left it until you upgrade it yourself.

Example:
  backend/.venv/bin/python scripts/backfill_daily_closes.py --sessions 30
  backend/.venv/bin/python scripts/backfill_daily_closes.py --before 2026-10-16 --sessions 60 --plan
  backend/.venv/bin/python scripts/backfill_daily_closes.py --before 2026-10-16 --sessions 60

``--before`` loads the sessions strictly before that date, with the same
eod_available gate at the clock (the wall clock, or 23:59 UTC on ``--as-of``).
Splits are requested for that range.
``--plan`` prints the dates and the planned request count and makes no request.

Resume is the same command.
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.settings import get_settings  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.league.local_url import assert_localhost_database_url  # noqa: E402
from app.league.market.daily_closes import (  # noqa: E402
    MassiveResponseError,
    eod_available,
    fetch_grouped_close,
    fetch_splits,
    plan_backfill,
    ready_sessions,
    session_is_stored,
    sessions_before,
    store_closes,
    store_splits,
)
from app.league.market.massive_data import (  # noqa: E402
    MarketKeyMissing,
    build_massive_client,
    resolve_tickers,
)
from app.league.sim.xnys import XNYSCalendar  # noqa: E402
from app.pipeline.errors import RetryExhausted  # noqa: E402
from app.pipeline.sources.http import PermanentSourceError  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backfill league.daily_closes and league.splits.")
    parser.add_argument("--sessions", type=int, default=30, help="Completed XNYS sessions to load")
    parser.add_argument("--as-of", help="YYYY-MM-DD. Default is today's UTC date.")
    parser.add_argument("--before", help="YYYY-MM-DD. Load the sessions strictly before this date.")
    parser.add_argument("--plan", action="store_true", help="Print the planned requests and stop.")
    parser.add_argument(
        "--universe",
        default="config/universe.csv",
        help="CSV with columns ticker,name,sector,market_cap",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.sessions < 1:
        print("sessions must be positive", file=sys.stderr)
        return 2
    before = None
    if args.before:
        try:
            before = datetime.strptime(args.before, "%Y-%m-%d").date()
        except ValueError:
            print("before must be YYYY-MM-DD", file=sys.stderr)
            return 2
    if args.as_of:
        try:
            day = datetime.strptime(args.as_of, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            print("as-of must be YYYY-MM-DD", file=sys.stderr)
            return 2
        as_of = day.replace(hour=23, minute=59)
    else:
        as_of = datetime.now(timezone.utc)
    settings = get_settings()
    try:
        assert_localhost_database_url(settings.DATABASE_URL)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        tickers = resolve_tickers((), args.universe)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    calendar = XNYSCalendar()
    # ready_sessions is the list form of eod_available: a session is requested
    # only after 00:30 ET on the next calendar day.
    if before is not None:
        sessions = sessions_before(calendar, before, args.sessions, as_of)
    else:
        sessions = tuple(
            day for day in ready_sessions(calendar, as_of, args.sessions) if eod_available(as_of, day)
        )
    host = urlsplit(settings.MARKET_BASE_URL).hostname or ""
    print(f"provider host: {host}", flush=True)
    print(f"sessions: {sessions[0].isoformat()} .. {sessions[-1].isoformat()} ({len(sessions)})", flush=True)
    print("adjusted: false", flush=True)
    session = SessionLocal()
    plan = plan_backfill(session, sessions)
    print(
        f"planned requests: {plan.planned_requests} "
        f"(grouped {len(plan.missing)} for dates not stored, splits 1; paging adds more)",
        flush=True,
    )
    if args.plan:
        session.close()
        return 0
    try:
        client = build_massive_client(settings)
    except MarketKeyMissing as exc:
        session.close()
        print(str(exc), file=sys.stderr)
        return 2
    started = time.perf_counter()
    calls = 0
    split_calls = 0
    inserted = 0
    skipped_dates = 0
    try:
        universe = set(tickers)
        for day in sessions:
            if session_is_stored(session, day):
                skipped_dates += 1
                print(f"{day.isoformat()} skipped", flush=True)
                continue
            try:
                rows, used = fetch_grouped_close(
                    client, day, universe, base_url=settings.MARKET_BASE_URL
                )
            except (PermanentSourceError, RetryExhausted, MassiveResponseError) as exc:
                session.rollback()
                print(f"{day.isoformat()} failed: {exc}", flush=True)
                return 1
            calls += used
            inserted += store_closes(session, rows)
            session.commit()
            print(f"{day.isoformat()} inserted={len(rows)}", flush=True)
        try:
            fetched = fetch_splits(
                client,
                sessions[0],
                sessions[-1],
                universe,
                base_url=settings.MARKET_BASE_URL,
            )
        except (PermanentSourceError, RetryExhausted, MassiveResponseError) as exc:
            session.rollback()
            print(f"splits failed: {exc}", flush=True)
            return 1
        calls += fetched.calls
        split_calls = fetched.calls
        store_splits(session, fetched, tickers)
        session.commit()
        print(
            f"splits inserted={len(fetched.rows)} ambiguous={len(fetched.ambiguous)}",
            flush=True,
        )
    finally:
        session.close()
        client.close()
    print(f"closes inserted: {inserted}", flush=True)
    print(f"session dates skipped: {skipped_dates}", flush=True)
    print(f"calls: {calls} (grouped {calls - split_calls}, splits {split_calls})", flush=True)
    print(f"runtime_seconds: {time.perf_counter() - started:.1f}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
