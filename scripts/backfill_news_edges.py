"""Backfill cue-based relationship edges from Massive news.

No model call. The cache is .cache/news_edges.json (gitignored). A re-run
skips articles already in that file. When every ticker is done, a sample of
30 edges is written to .cache/news_edge_review.csv unless that file exists.
Progress is one line per page: news AAPL page 1 articles 40 new_edges 2.

Example:
  backend/.venv/bin/python scripts/backfill_news_edges.py --dry-run
  backend/.venv/bin/python scripts/backfill_news_edges.py
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.settings import get_settings  # noqa: E402
from app.league.graph_coverage import entity_ids_for  # noqa: E402
from app.league.graph_seed import open_dev_session  # noqa: E402
from app.league.market.massive_data import MarketKeyMissing, build_massive_client  # noqa: E402
from app.league.news_edges import dry_run_lines, run_backfill  # noqa: E402
from app.league.universe import load_universe  # noqa: E402

_REPO = Path(__file__).resolve().parents[1]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backfill news-derived graph edges.")
    parser.add_argument("--universe", default=str(_REPO / "config" / "universe.csv"))
    parser.add_argument("--cache", default=str(_REPO / ".cache" / "news_edges.json"))
    parser.add_argument("--review", default=str(_REPO / ".cache" / "news_edge_review.csv"))
    parser.add_argument("--days", type=int, default=183)
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.days < 1:
        print("days must be at least 1", file=sys.stderr)
        return 2
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=args.days)
    universe = load_universe(args.universe)
    tickers = [item.ticker for item in universe.listings]
    if args.dry_run:
        print(dry_run_lines(len(tickers), start, end))
        return 0
    try:
        client = build_massive_client(get_settings())
    except MarketKeyMissing:
        print("MARKET_API_KEY is not set", file=sys.stderr)
        return 2
    session, engine, database = open_dev_session()
    print(f"database: {database}", flush=True)
    print(f"window: {start.isoformat()} .. {end.isoformat()}", flush=True)
    print(f"cache: {args.cache}", flush=True)
    try:
        ids = entity_ids_for(session, tickers)
        # Drop tickers that did not resolve. They are still fetched only if
        # they resolved; an unresolved name cannot be an edge endpoint.
        resolved = [ticker for ticker in tickers if ticker in ids]
        print(f"resolved tickers: {len(resolved)} of {len(tickers)}", flush=True)
        result = run_backfill(
            session,
            client,
            resolved,
            ids,
            Path(args.cache),
            start,
            end,
            when=datetime.now(timezone.utc),
            review_path=Path(args.review),
        )
        print(
            f"articles: {result['articles']} edges: {result['edges']} review: {result['review']}",
            flush=True,
        )
        return 0
    finally:
        session.close()
        engine.dispose()
        client.close()


if __name__ == "__main__":
    sys.exit(main())
