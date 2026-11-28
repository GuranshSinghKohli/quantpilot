"""Write config/universe_meta.csv from Wikipedia. Does not change universe.csv.

Columns are ticker, gics_sub_industry, cik, as_of. ETFs have the middle two
empty. There is no Massive call.

Example:
  backend/.venv/bin/python scripts/build_universe_meta.py
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timezone
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.league.universe_build import WIKIPEDIA_URL, UniverseBuildError  # noqa: E402
from app.league.universe_meta import WikipediaMetaMissing, write_universe_meta  # noqa: E402

_REPO = Path(__file__).resolve().parents[1]
DEFAULT_UNIVERSE = _REPO / "config" / "universe.csv"
DEFAULT_OUTPUT = _REPO / "config" / "universe_meta.csv"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Write config/universe_meta.csv from Wikipedia.")
    parser.add_argument("--universe", default=str(DEFAULT_UNIVERSE))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--html", default=WIKIPEDIA_URL)
    parser.add_argument("--as-of", default=None, help="YYYY-MM-DD. Default is today, UTC.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.as_of:
        stamp = date.fromisoformat(args.as_of)
    else:
        stamp = datetime.now(timezone.utc).date()
    try:
        result = write_universe_meta(
            source=args.html,
            universe_path=Path(args.universe),
            output=Path(args.output),
            as_of=stamp,
        )
    except (UniverseBuildError, WikipediaMetaMissing) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    with_sub = sum(1 for row in result.rows if row.gics_sub_industry)
    print(f"rows: {len(result.rows)}")
    print(f"with sub-industry: {with_sub}")
    print(f"missing from wikipedia: {len(result.missing_from_wikipedia)}")
    if result.missing_from_wikipedia:
        print("missing: " + ", ".join(result.missing_from_wikipedia))
    print(f"output: {result.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
