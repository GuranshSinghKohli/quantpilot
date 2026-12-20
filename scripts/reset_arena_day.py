"""Reset replay_t1 arena books so one session can be replayed.

Dry-run is the default. It prints the rows it would delete and does not write.
``--confirm`` applies the reset on dev database quantpilot only.

Positions and cash have no before-image, so one date cannot be restored by
itself. The reset clears one experiment's replay_t1 cycles, its orders, fills, and
rationales, system stop-loss orders on those books, positions, and equity
snapshots, then sets that experiment's cash back to starting cash. Another
experiment stays. It does not delete bars, daily closes, splits, news,
impact events, or the graph. The dry run prints the experiment name.

Example:
  backend/.venv/bin/python scripts/reset_arena_day.py --experiment cloud-pilot --date 2026-11-27
  backend/.venv/bin/python scripts/reset_arena_day.py --experiment cloud-pilot --date 2026-11-27 --confirm
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.settings import get_settings  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.league.arena_day import assert_connected_database, require_experiment_id  # noqa: E402
from app.league.arena_reset import (  # noqa: E402
    apply_arena_reset,
    plan_arena_reset,
    render_reset_plan,
    reset_database_name,
)
from app.league.local_url import LeagueDatabaseRefused  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reset replay_t1 arena books.")
    parser.add_argument("--experiment", required=True, help="The one experiment this reset clears.")
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    parser.add_argument("--confirm", action="store_true")
    args = parser.parse_args(argv)
    try:
        experiment_id = require_experiment_id(args.experiment)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    settings = get_settings()
    url = settings.DATABASE_URL
    try:
        database = reset_database_name(url)
    except LeagueDatabaseRefused as exc:
        print(str(exc), file=sys.stderr)
        return 2
    session = SessionLocal()
    try:
        assert_connected_database(session, database)
        plan = plan_arena_reset(session, experiment_id)
        sys.stdout.write(render_reset_plan(plan, day=args.date, database=database, dry_run=not args.confirm))
        if not args.confirm:
            return 0
        apply_arena_reset(session, plan)
        session.commit()
    except LeagueDatabaseRefused as exc:
        session.rollback()
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
