"""Print the Week 3 lab summary for one experiment. Read-only.

Reads ``league.lab_twin_days`` (league revision 0012) and prints per-twin and
per-model attempt-1 rates, grounded-minus-ungrounded differences with a
day-block bootstrap CI, infra and no_news counts, cumulative cost, and the
caveats. P&L lines are descriptive and path-dependent.

The database must be localhost. If the view is missing or older than 0012 the
script says so and exits 2; it does not migrate. If any twin has more than one
prompt_version in the experiment, it prints the versions and exits 3.

Example:
  backend/.venv/bin/python scripts/print_lab_summary.py --experiment eval-v1
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.settings import get_settings  # noqa: E402
from app.league.arena_day import require_experiment_id  # noqa: E402
from app.league.lab_metrics import (  # noqa: E402
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    VIEW,
    load_twin_days,
    mixed_prompt_versions,
    prompt_versions,
    render_summary,
)
from app.league.local_url import assert_localhost_database_url  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Print the lab summary for one experiment.")
    parser.add_argument("--experiment", required=True)
    parser.add_argument("--resamples", type=int, default=BOOTSTRAP_RESAMPLES)
    parser.add_argument("--seed", type=int, default=BOOTSTRAP_SEED)
    parser.add_argument("--database-url", help="Default: DATABASE_URL from settings. Localhost only.")
    return parser.parse_args(argv)


def view_exists(session: Session) -> bool:
    return session.execute(text("SELECT to_regclass(:name)"), {"name": VIEW}).scalar() is not None


REQUIRED_COLUMNS = (
    "grounding1",  # 0011
    "action_units1",  # 0011
    "action_passed1",  # 0011
    "action_linked1",  # 0012
    "action_unlinked1",  # 0012
)


def view_is_current(session: Session) -> bool:
    """0011 adds the shared-rules columns and 0012 the trade-only claim columns."""
    found = session.execute(
        text(
            "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'league' "
            "AND table_name = 'lab_twin_days' AND column_name = ANY(:names)"
        ),
        {"names": list(REQUIRED_COLUMNS)},
    ).scalar()
    return found == len(REQUIRED_COLUMNS)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        experiment_id = require_experiment_id(args.experiment)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.resamples < 1:
        print("resamples must be positive", file=sys.stderr)
        return 2
    raw = args.database_url or get_settings().DATABASE_URL
    try:
        url = assert_localhost_database_url(raw)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 2
    engine = create_engine(url)
    try:
        with Session(engine) as session:
            if not view_exists(session):
                print(
                    f"{VIEW} is missing: this database is below league revision 0009. "
                    "0009 adds only this view.",
                    file=sys.stderr,
                )
                return 2
            if not view_is_current(session):
                print(
                    f"{VIEW} predates league revision 0012 (0011 shared-rules validity, "
                    "0012 trade-only claims). Upgrade the league schema; this script does not migrate.",
                    file=sys.stderr,
                )
                return 2
            rows = load_twin_days(session, experiment_id)
            versions = prompt_versions(session, experiment_id)
    finally:
        engine.dispose()
    if not rows:
        print(f"no replay_t1 cycles for experiment {experiment_id}", file=sys.stderr)
        return 1
    mixed = mixed_prompt_versions(versions)
    if mixed:
        print(
            f"MIXED PROMPTS: experiment {experiment_id} has more than one prompt_version "
            "for a twin; the comparison is invalid. No summary printed.",
            file=sys.stderr,
        )
        for name, found in sorted(mixed.items()):
            print(f"  {name}: {', '.join(found)}", file=sys.stderr)
        return 3
    distinct = sorted({version for found in versions.values() for version in found})
    print(f"prompt_versions (one per twin): {', '.join(distinct)}")
    sys.stdout.write(
        render_summary(rows, experiment_id, resamples=args.resamples, seed=args.seed)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
