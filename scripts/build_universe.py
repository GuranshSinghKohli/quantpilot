"""Write config/universe.csv from Wikipedia's S&P 500 list and Massive reference data.

Stocks keep the Wikipedia name and GICS sector. ETFs from section 7.1 are
appended with sector ETF and the Massive name. market_cap is empty. Each
symbol is checked with GET /v3/reference/tickers/{ticker} through the same
paced client as the minute-bar backfill. The key is never printed.

The check cache is .cache/universe_check.json (gitignored). A re-run skips
symbols already in that file. The CSV is written only when every symbol has
been checked. 401 and 403 stop the run and leave the CSV unwritten.

Example:
  backend/.venv/bin/python scripts/build_universe.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.settings import get_settings  # noqa: E402
from app.league.market.massive_data import MarketKeyMissing, build_massive_client  # noqa: E402
from app.league.universe_build import (  # noqa: E402
    WIKIPEDIA_URL,
    UniverseAuthStopped,
    UniverseBuildError,
    UniverseCheckStopped,
    build_universe,
)

_REPO = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = _REPO / "config" / "universe.csv"
DEFAULT_CACHE = _REPO / ".cache" / "universe_check.json"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build config/universe.csv from Wikipedia and Massive.")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="CSV path. Written once, at the end.")
    parser.add_argument("--cache", default=str(DEFAULT_CACHE), help="Per-symbol check cache. Gitignored.")
    parser.add_argument(
        "--html",
        default=WIKIPEDIA_URL,
        help="Wikipedia URL or a local HTML file with the S&P 500 table.",
    )
    parser.add_argument(
        "--stop-after",
        type=int,
        default=None,
        help="Stop after this many new Massive checks. The CSV is not written.",
    )
    return parser.parse_args(argv)


def _print_summary(result) -> None:
    print(f"kept: {result.kept}")
    dropped = sum(count for _reason, count in result.dropped)
    print(f"dropped: {dropped}")
    if result.dropped:
        for reason, count in result.dropped:
            print(f"  {reason}: {count}")
    else:
        print("  (none)")
    print(f"calls: {result.calls}")
    print(f"output: {result.output}")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        client = build_massive_client(get_settings())
    except MarketKeyMissing:
        print("MARKET_API_KEY is not set", file=sys.stderr)
        return 2
    try:
        result = build_universe(
            source=args.html,
            client=client,
            output=Path(args.output),
            cache_path=Path(args.cache),
            stop_after=args.stop_after,
        )
    except UniverseAuthStopped as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except UniverseCheckStopped as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except UniverseBuildError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    _print_summary(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
