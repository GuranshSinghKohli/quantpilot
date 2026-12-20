"""GICS sub-industry and CIK for the arena universe.

config/universe.csv stays ticker, name, sector, market_cap. This file is the
sibling: ticker, gics_sub_industry, cik, as_of. ETFs have an empty
sub-industry and an empty CIK. The writer does not call Massive and does not
rewrite the universe file.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.league.universe import load_universe
from app.league.universe_build import (
    WIKIPEDIA_URL,
    UniverseBuildError,
    normalize_ticker,
    select_sp500_table,
)

META_COLUMNS = ("ticker", "gics_sub_industry", "cik", "as_of")
_WIKI_META = ("Symbol", "GICS Sub-Industry", "CIK")


class WikipediaMetaMissing(UniverseBuildError):
    """The constituent table has no GICS Sub-Industry or CIK column."""

    def __init__(self, missing: tuple[str, ...]) -> None:
        self.missing = missing
        super().__init__(
            "Wikipedia table is missing "
            + ", ".join(missing)
            + ". No universe meta file written."
        )


@dataclass(frozen=True)
class MetaRow:
    ticker: str
    gics_sub_industry: str
    cik: str
    as_of: str


@dataclass(frozen=True)
class MetaResult:
    rows: tuple[MetaRow, ...]
    missing_from_wikipedia: tuple[str, ...]
    output: Path


def _cik_text(value: object) -> str:
    import pandas as pd

    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return ""
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    digits = "".join(ch for ch in text if ch.isdigit())
    if not digits or len(digits) > 10:
        return ""
    return digits.zfill(10)


def _cell(value: object) -> str:
    import pandas as pd

    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return ""
    return str(value).strip()


def meta_from_table(table) -> dict[str, tuple[str, str]]:
    """ticker -> (sub-industry, cik). One Wikipedia row per ticker."""
    import pandas as pd

    frame = table.copy()
    frame.columns = [str(column).strip() for column in frame.columns]
    missing = tuple(name for name in _WIKI_META if name not in set(frame.columns))
    if missing:
        raise WikipediaMetaMissing(missing)
    found: dict[str, tuple[str, str]] = {}
    for symbol, sub, cik in frame.loc[:, list(_WIKI_META)].itertuples(index=False, name=None):
        if pd.isna(symbol):
            continue
        ticker = normalize_ticker(str(symbol))
        if not ticker or ticker in found:
            continue
        found[ticker] = (_cell(sub), _cik_text(cik))
    return found


def read_meta_table(source: str | Path) -> dict[str, tuple[str, str]]:
    """Same fetch as the universe builder. A local HTML file is not fetched."""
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
    return meta_from_table(select_sp500_table(tables))


def load_meta(path: Path) -> tuple[MetaRow, ...]:
    if not path.is_file():
        raise UniverseBuildError(f"universe meta file not found: {path}")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        found = tuple(reader.fieldnames or ())
        if found != META_COLUMNS:
            actual = ", ".join(found) if found else "(none)"
            raise UniverseBuildError(
                f"universe meta columns must be {', '.join(META_COLUMNS)}; found {actual}"
            )
        rows: list[MetaRow] = []
        seen: set[str] = set()
        for raw in reader:
            ticker = (raw["ticker"] or "").strip().upper()
            if ticker in seen:
                raise UniverseBuildError(f"duplicate meta ticker: {ticker}")
            seen.add(ticker)
            rows.append(
                MetaRow(
                    ticker=ticker,
                    gics_sub_industry=(raw["gics_sub_industry"] or "").strip(),
                    cik=(raw["cik"] or "").strip(),
                    as_of=(raw["as_of"] or "").strip(),
                )
            )
    return tuple(rows)


def write_universe_meta(
    *,
    source: str | Path,
    universe_path: Path,
    output: Path,
    as_of: date,
) -> MetaResult:
    """One meta row per universe ticker. Stocks take Wikipedia's sub-industry and CIK.

    A stock that is in the universe file and not on the Wikipedia table is still
    written, with an empty sub-industry, and named in missing_from_wikipedia.
    ETFs are written with both fields empty. The universe CSV is not opened
    for writing.
    """
    universe = load_universe(universe_path)
    wiki = read_meta_table(source)
    stamp = as_of.isoformat()
    rows: list[MetaRow] = []
    missing: list[str] = []
    for listing in universe.listings:
        if listing.sector == "ETF":
            rows.append(MetaRow(listing.ticker, "", "", stamp))
            continue
        found = wiki.get(listing.ticker)
        if found is None:
            missing.append(listing.ticker)
            rows.append(MetaRow(listing.ticker, "", "", stamp))
            continue
        rows.append(MetaRow(listing.ticker, found[0], found[1], stamp))
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(META_COLUMNS)
        for row in rows:
            writer.writerow([row.ticker, row.gics_sub_industry, row.cik, row.as_of])
    temporary.replace(output)
    return MetaResult(rows=tuple(rows), missing_from_wikipedia=tuple(missing), output=output)


__all__ = [
    "META_COLUMNS",
    "WIKIPEDIA_URL",
    "MetaResult",
    "MetaRow",
    "WikipediaMetaMissing",
    "load_meta",
    "write_universe_meta",
]
