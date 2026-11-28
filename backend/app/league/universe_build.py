"""Build config/universe.csv from today's S&P 500 list and a Massive reference check.

Wikipedia supplies the stock name and GICS sector. Massive supplies the
keep-or-drop decision and the ETF name. market_cap is always empty. The CSV
is written only after every candidate has a cached check. A re-run reads
.cache/universe_check.json and does not call Massive again for a symbol
already in that file.
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from app.league.universe import _TICKER
from app.pipeline.sources.http import PermanentSourceError, SourceFailure

WIKIPEDIA_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
WIKI_COLUMNS = ("Symbol", "Security", "GICS Sector")
ETF_TICKERS = (
    "SPY",
    "QQQ",
    "DIA",
    "IWM",
    "XLK",
    "XLF",
    "XLE",
    "XLV",
    "XLI",
    "XLY",
    "XLP",
    "XLU",
    "XLB",
    "XLRE",
    "XLC",
    "SMH",
    "TAN",
    "ICLN",
)
_CSV_COLUMNS = ("ticker", "name", "sector", "market_cap")
_KEEP_TYPES = frozenset({"CS", "ETF"})


class UniverseBuildError(Exception):
    """The universe file was not written."""


class WikipediaTableMissing(UniverseBuildError):
    """No single Wikipedia table has Symbol, Security, and GICS Sector."""

    def __init__(self, found: int) -> None:
        self.found = found
        super().__init__(
            f"Wikipedia table with columns {', '.join(WIKI_COLUMNS)} not found "
            f"({found} matches). No universe file written."
        )


class UniverseAuthStopped(UniverseBuildError):
    """Massive returned 401 or 403. The CSV is not written."""

    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"Massive returned {status}. No universe file written.")


class UniverseCheckStopped(UniverseBuildError):
    """stop_after new checks finished. The CSV is not written. The cache is."""

    def __init__(self, checked: int) -> None:
        self.checked = checked
        super().__init__(f"stopped after {checked} new checks. No universe file written.")


@dataclass(frozen=True)
class Candidate:
    ticker: str
    name: str
    sector: str
    kind: str  # "stock" or "etf"


@dataclass(frozen=True)
class Checked:
    keep: bool
    reason: str
    massive_name: str


@dataclass(frozen=True)
class BuildResult:
    kept: int
    dropped: tuple[tuple[str, int], ...]
    calls: int
    output: Path


def select_sp500_table(tables):
    """The table whose headers include Symbol, Security, and GICS Sector.

    Zero matches or two matches both fail. The index is not a guess.
    """
    matches = []
    for table in tables:
        headers = {str(column).strip() for column in table.columns}
        if all(name in headers for name in WIKI_COLUMNS):
            matches.append(table)
    if len(matches) != 1:
        raise WikipediaTableMissing(len(matches))
    return matches[0]


def normalize_ticker(raw: str) -> str:
    """Wikipedia uses a hyphen for a class share. Massive uses a dot."""
    return raw.strip().upper().replace("-", ".")


def _valid(ticker: str) -> bool:
    return bool(_TICKER.fullmatch(ticker)) and not ticker.endswith(".")


def candidates_from_table(table) -> tuple[tuple[Candidate, ...], Counter[str]]:
    import pandas as pd

    frame = table.copy()
    frame.columns = [str(column).strip() for column in frame.columns]
    dropped: Counter[str] = Counter()
    seen: set[str] = set()
    rows: list[Candidate] = []
    for symbol, security, sector in frame.loc[:, list(WIKI_COLUMNS)].itertuples(index=False, name=None):
        if pd.isna(symbol):
            dropped["invalid_ticker"] += 1
            continue
        ticker = normalize_ticker(str(symbol))
        if not _valid(ticker):
            dropped["invalid_ticker"] += 1
            continue
        if ticker in seen:
            dropped["duplicate"] += 1
            continue
        name = "" if pd.isna(security) else str(security).strip()
        sector_text = "" if pd.isna(sector) else str(sector).strip()
        if not sector_text:
            dropped["empty_sector"] += 1
            continue
        seen.add(ticker)
        rows.append(Candidate(ticker, name, sector_text, "stock"))
    for ticker in ETF_TICKERS:
        if ticker in seen:
            continue
        seen.add(ticker)
        rows.append(Candidate(ticker, "", "ETF", "etf"))
    return tuple(rows), dropped


def read_candidates(source: str | Path) -> tuple[tuple[Candidate, ...], Counter[str]]:
    """source is a Wikipedia URL or a local HTML file. pandas.read_html parses it.

    A URL is fetched with an identifying User-Agent first. Wikipedia refuses
    the default Python agent. The bytes are what read_html parses.
    """
    import io
    import urllib.request

    import pandas as pd

    target = str(source)
    if target.startswith(("http://", "https://")):
        request = urllib.request.Request(
            target,
            headers={"User-Agent": "QuantPilotLeague/1.0 (educational research; universe list)"},
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = response.read()
        tables = pd.read_html(io.BytesIO(payload))
    else:
        tables = pd.read_html(target)
    return candidates_from_table(select_sp500_table(tables))


def _record_from_body(body: object) -> Checked:
    results = body.get("results") if isinstance(body, dict) else None
    if not isinstance(results, dict):
        return Checked(False, "missing_results", "")
    if "active" not in results or results.get("active") is None:
        return Checked(False, "missing_active", "")
    if results.get("active") is not True:
        return Checked(False, "inactive", "")
    if "locale" not in results or results.get("locale") is None:
        return Checked(False, "missing_locale", "")
    if str(results.get("locale")).lower() != "us":
        return Checked(False, "non_us", "")
    if "market" not in results or results.get("market") is None:
        return Checked(False, "missing_market", "")
    if str(results.get("market")).lower() != "stocks":
        return Checked(False, "not_stocks", "")
    if "type" not in results or results.get("type") is None:
        return Checked(False, "missing_type", "")
    if results.get("type") not in _KEEP_TYPES:
        return Checked(False, "other_type", "")
    name = results.get("name")
    massive_name = name.strip() if isinstance(name, str) else ""
    return Checked(True, "", massive_name)


def check_reference(client, ticker: str) -> Checked:
    """GET /v3/reference/tickers/{ticker}. 404 is a drop. 401 and 403 stop the run."""
    path = f"/v3/reference/tickers/{quote(ticker, safe='.')}"
    try:
        body, _headers = client.get_json(path, None, operation="reference_ticker")
    except PermanentSourceError as exc:
        if exc.status in (401, 403) or exc.kind == SourceFailure.AUTH:
            raise UniverseAuthStopped(exc.status or 0) from exc
        if exc.status == 404:
            return Checked(False, "not_found", "")
        raise
    return _record_from_body(body)


def _load_cache(path: Path) -> dict[str, dict]:
    if not path.is_file():
        return {}
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise UniverseBuildError(f"universe cache is not an object: {path}")
    return loaded


def _usable(record: object) -> bool:
    return (
        isinstance(record, dict)
        and isinstance(record.get("keep"), bool)
        and isinstance(record.get("reason"), str)
        and isinstance(record.get("massive_name"), str)
    )


def _save_cache(path: Path, cache: dict[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(cache, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def _checked(record: dict) -> Checked:
    return Checked(bool(record["keep"]), str(record["reason"]), str(record["massive_name"]))


def build_universe(
    *,
    source: str | Path,
    client,
    output: Path,
    cache_path: Path,
    stop_after: int | None = None,
) -> BuildResult:
    """Check every candidate, then write the CSV once.

    stop_after limits new Massive calls. The cache still has those results.
    The CSV is not written until a later run finishes the rest.
    """
    if stop_after is not None and stop_after < 1:
        raise ValueError("stop_after must be at least 1")
    candidates, dropped = read_candidates(source)
    cache = _load_cache(cache_path)
    calls = 0
    decided: dict[str, Checked] = {}
    for candidate in candidates:
        stored = cache.get(candidate.ticker)
        if _usable(stored):
            decided[candidate.ticker] = _checked(stored)
            print(f"cached {candidate.ticker} skip")
            continue
        if stop_after is not None and calls >= stop_after:
            raise UniverseCheckStopped(calls)
        outcome = check_reference(client, candidate.ticker)
        calls += 1
        cache[candidate.ticker] = {
            "keep": outcome.keep,
            "reason": outcome.reason,
            "massive_name": outcome.massive_name,
        }
        _save_cache(cache_path, cache)
        decided[candidate.ticker] = outcome
        if outcome.keep:
            print(f"checked {candidate.ticker} keep")
        else:
            print(f"checked {candidate.ticker} drop {outcome.reason}")

    kept_rows: list[tuple[str, str, str]] = []
    for candidate in candidates:
        outcome = decided[candidate.ticker]
        if not outcome.keep:
            dropped[outcome.reason] += 1
            continue
        if candidate.kind == "etf":
            if not outcome.massive_name:
                dropped["missing_name"] += 1
                continue
            kept_rows.append((candidate.ticker, outcome.massive_name, "ETF"))
        else:
            kept_rows.append((candidate.ticker, candidate.name, candidate.sector))

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(_CSV_COLUMNS)
        for ticker, name, sector in kept_rows:
            writer.writerow([ticker, name, sector, ""])
    temporary.replace(output)
    return BuildResult(
        kept=len(kept_rows),
        dropped=tuple(sorted(dropped.items())),
        calls=calls,
        output=output,
    )
