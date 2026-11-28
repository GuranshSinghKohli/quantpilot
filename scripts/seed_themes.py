"""Seed Theme nodes and IN_THEME edges from config/themes.csv.

This writes Neo4j only. public.relationships is not modified. Company nodes
must already be projected. --dry-run prints membership and does not call Neo4j.

Example:
  backend/.venv/bin/python scripts/seed_themes.py --dry-run
  backend/.venv/bin/python scripts/seed_themes.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.graph.errors import GraphUnavailable  # noqa: E402
from app.league.graph_seed import (  # noqa: E402
    apply_themes,
    load_theme_rules,
    open_dev_session,
    plan_companies,
    theme_members,
)
from app.league.universe import load_universe  # noqa: E402
from app.league.universe_meta import load_meta  # noqa: E402

_REPO = Path(__file__).resolve().parents[1]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Seed Theme and IN_THEME in Neo4j.")
    parser.add_argument("--universe", default=str(_REPO / "config" / "universe.csv"))
    parser.add_argument("--meta", default=str(_REPO / "config" / "universe_meta.csv"))
    parser.add_argument("--themes", default=str(_REPO / "config" / "themes.csv"))
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    universe = load_universe(args.universe)
    metas = {row.ticker: row for row in load_meta(Path(args.meta))}
    listings = list(universe.listings)
    by_ticker = {item.ticker: item for item in listings}
    rules = load_theme_rules(Path(args.themes))
    session, engine, database = open_dev_session()
    print(f"database: {database}")
    try:
        plan = plan_companies(session, listings, metas)
        members, unmatched = theme_members(rules, metas, by_ticker, plan.entity_ids)
        companies = {ticker for names in members.values() for ticker in names}
        print(f"dry-run: {'yes' if args.dry_run else 'no'}")
        print(f"themes: {len(members)}")
        print(f"companies in a theme: {len(companies)}")
        for theme_id, names in sorted(members.items()):
            print(f"  {theme_id}: {len(names)}")
        if unmatched:
            print("unmatched sub-industries: " + ", ".join(sorted(set(unmatched))))
        skipped = [
            rule.ticker
            for rule in rules
            if rule.ticker and rule.ticker not in plan.entity_ids
        ]
        if skipped:
            print("explicit tickers not resolved: " + ", ".join(sorted(set(skipped))))
        if args.dry_run:
            session.rollback()
            return 0
        try:
            merged, missing = apply_themes(members, plan.entity_ids)
        except GraphUnavailable as exc:
            print(f"neo4j not seeded: {exc}", file=sys.stderr)
            return 1
        print(f"in_theme: {merged}")
        print(f"missing company nodes: {missing}")
        return 0 if missing == 0 else 1
    finally:
        session.close()
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
