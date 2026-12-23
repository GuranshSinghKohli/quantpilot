"""Write one experiment's lab snapshot (aggregate JSON) for the static /lab page. Read-only.

Reads ``league.lab_twin_days`` (league revision 0013) and the experiment's
replay cycles, builds the same document as
``GET /api/league/lab/{experiment_id}/snapshot``, refuses anything that is not
an aggregate, and writes it to ``--out``. The database must be localhost.

Exit codes: 1 no cycles, 2 bad input or old view, 3 mixed prompt versions.

Example:
  backend/.venv/bin/python scripts/export_lab_snapshot.py --experiment eval-v3 \\
    --out frontend/public/data/lab/eval-v3.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.settings import get_settings  # noqa: E402
from app.league.arena_day import require_experiment_id  # noqa: E402
from app.league.config import LeagueSettings  # noqa: E402
from app.league.lab_metrics import BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED  # noqa: E402
from app.league.lab_snapshot import (  # noqa: E402
    SnapshotError,
    build_snapshot,
    git_hash,
    load_snapshot_inputs,
)
from app.league.local_url import assert_localhost_database_url  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export the lab snapshot JSON for one experiment.")
    parser.add_argument("--experiment", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--resamples", type=int, default=BOOTSTRAP_RESAMPLES)
    parser.add_argument("--seed", type=int, default=BOOTSTRAP_SEED)
    parser.add_argument("--database-url", help="Default: DATABASE_URL from settings. Localhost only.")
    return parser.parse_args(argv)


def read_inputs(url: str, experiment_id: str):
    engine = create_engine(url)
    try:
        with Session(engine) as session:
            found = load_snapshot_inputs(session, experiment_id)
            session.rollback()
            return found
    finally:
        engine.dispose()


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
    try:
        rows, versions, outcomes = read_inputs(url, experiment_id)
        snapshot = build_snapshot(
            rows,
            versions,
            outcomes,
            experiment_id=experiment_id,
            starting_cash=LeagueSettings().STARTING_CASH,
            resamples=args.resamples,
            seed=args.seed,
            git_hash=git_hash(),
        )
    except SnapshotError as exc:
        print(str(exc), file=sys.stderr)
        return exc.code
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(snapshot, indent=2) + "\n")
    meta = snapshot["meta"]
    print(
        f"wrote {args.out} experiment={experiment_id} sessions={meta['session_dates']['count']} "
        f"units={meta['units']} data_version={meta['data_version']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
