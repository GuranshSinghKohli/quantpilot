"""Resolve every universe ticker to one Company, then project those nodes.

Writes the dev database quantpilot through get_or_create_company. --dry-run
reads and prints the plan, and does not insert. A second run does not create
a second entity or alias.

Example:
  backend/.venv/bin/python scripts/seed_companies.py --dry-run
  backend/.venv/bin/python scripts/seed_companies.py
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.graph.errors import GraphUnavailable  # noqa: E402
from app.league.graph_seed import (  # noqa: E402
    apply_companies,
    format_company_plan,
    open_dev_session,
    plan_companies,
    project_companies,
)
from app.league.universe import load_universe  # noqa: E402
from app.league.universe_meta import load_meta  # noqa: E402

_REPO = Path(__file__).resolve().parents[1]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Map universe tickers to Company entities.")
    parser.add_argument("--universe", default=str(_REPO / "config" / "universe.csv"))
    parser.add_argument("--meta", default=str(_REPO / "config" / "universe_meta.csv"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-project", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    universe = load_universe(args.universe)
    metas = {row.ticker: row for row in load_meta(Path(args.meta))}
    listings = list(universe.listings)
    session, engine, database = open_dev_session()
    print(f"database: {database}")
    try:
        if args.dry_run:
            plan = plan_companies(session, listings, metas)
            print(format_company_plan(plan, dry_run=True))
            session.rollback()
            return 0
        plan = apply_companies(session, listings, metas, when=datetime.now(timezone.utc))
        session.commit()
        print(format_company_plan(plan, dry_run=False))
        if args.skip_project:
            return 0
        try:
            projected = project_companies(
                session, list(plan.entity_ids.values()), when=datetime.now(timezone.utc)
            )
        except GraphUnavailable as exc:
            print(f"postgres written; neo4j not projected: {exc}", file=sys.stderr)
            return 1
        session.commit()
        print(f"projected: {projected}")
        return 0
    finally:
        session.close()
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
