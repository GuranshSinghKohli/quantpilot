"""Print graph coverage for the arena universe.

Trade-path edges are read from Postgres. Theme membership is read from Neo4j
when it is up. Precision is printed once .cache/news_edge_review.csv has
correct/incorrect labels.

Example:
  backend/.venv/bin/python scripts/graph_coverage.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.league.graph_coverage import (  # noqa: E402
    audit_neo4j_trade_instants,
    coverage_report,
    entity_ids_for,
    theme_tickers,
)
from app.league.graph_seed import open_dev_session  # noqa: E402
from app.league.universe import load_universe  # noqa: E402

_REPO = Path(__file__).resolve().parents[1]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Report universe graph coverage.")
    parser.add_argument("--universe", default=str(_REPO / "config" / "universe.csv"))
    parser.add_argument(
        "--review",
        default=str(_REPO / ".cache" / "news_edge_review.csv"),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    universe = load_universe(args.universe)
    listings = list(universe.listings)
    session, engine, database = open_dev_session()
    print(f"database: {database}")
    try:
        ids = entity_ids_for(session, [item.ticker for item in listings])
        themes = theme_tickers([item.ticker for item in listings])
        if themes is None:
            print("graph instants: unavailable")
        else:
            edges, bad = audit_neo4j_trade_instants()
            print(f"graph instants: {edges} edges, bad {bad}")
        supported = ("supported",)
        print("GICS only (supported)")
        gics = coverage_report(
            session,
            listings,
            ids,
            themes=themes,
            review_path=Path(args.review),
            statuses=supported,
            gics_only=True,
        )
        print(gics.render())
        print("GICS plus supported news")
        report = coverage_report(
            session,
            listings,
            ids,
            themes=themes,
            review_path=Path(args.review),
            statuses=supported,
        )
        print(report.render())
        return 0
    finally:
        session.close()
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
