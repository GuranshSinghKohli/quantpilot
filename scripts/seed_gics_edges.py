"""COMPETES_WITH edges for companies that share a GICS sub-industry.

valid_from is 2018-09-28. provenance is the Wikipedia list. Confidence is 0.4.
A sub-industry larger than 12 names is a ring of span 6, so degree stays <= 12.
--dry-run prints the pair count and does not write.

Example:
  backend/.venv/bin/python scripts/seed_gics_edges.py --dry-run
  backend/.venv/bin/python scripts/seed_gics_edges.py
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
    apply_gics_edges,
    gics_edge_plan,
    gics_relationship_ids,
    open_dev_session,
    plan_companies,
    project_edges,
)
from app.league.universe import load_universe  # noqa: E402
from app.league.universe_meta import load_meta  # noqa: E402

_REPO = Path(__file__).resolve().parents[1]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Seed GICS COMPETES_WITH edges.")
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
        plan = plan_companies(session, listings, metas)
        pairs, singletons = gics_edge_plan(metas, plan.entity_ids)
        print(f"dry-run: {'yes' if args.dry_run else 'no'}")
        print(f"directed edges: {len(pairs)}")
        print(f"singleton sub-industries: {singletons}")
        print(f"ambiguous skipped: {len(plan.ambiguous)}")
        if args.dry_run:
            session.rollback()
            return 0
        when = datetime.now(timezone.utc)
        touched, singletons = apply_gics_edges(session, metas, plan.entity_ids, when=when)
        session.commit()
        print(f"edges touched: {touched}")
        print(f"singletons: {singletons}")
        if args.skip_project:
            return 0
        try:
            ids = gics_relationship_ids(session, list(plan.entity_ids.values()))
            projected = project_edges(session, ids, when=when)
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
