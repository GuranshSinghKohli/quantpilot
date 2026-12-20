"""Checked-in arena roster. Twelve rows. No default model beyond this file.

`LEAGUE_ROSTER=free` selects `config/arena_roster_free.csv`.
`LEAGUE_ROSTER=cloud` selects `config/arena_roster_cloud.csv`. An empty value
selects `config/arena_roster.csv`.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from app.league.config import LeagueSettings
from app.league.graph_seed import THEME_IDS
from app.league.llm_prices import PriceCatalog, load_price_catalog

_COLUMNS = (
    "name",
    "style",
    "risk_level",
    "llm_model",
    "grounding_enabled",
    "interests",
)
_STYLES = ("news_driven", "momentum", "value_tilt", "contrarian")
_RISK = ("conservative", "balanced", "aggressive")
_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ROSTER_PATH = "config/arena_roster.csv"
FREE_ROSTER_PATH = "config/arena_roster_free.csv"
CLOUD_ROSTER_PATH = "config/arena_roster_cloud.csv"


class RosterError(Exception):
    """The roster file cannot be loaded."""


@dataclass(frozen=True)
class RosterRow:
    name: str
    style: str
    risk_level: str
    llm_model: str
    grounding_enabled: bool
    interests: tuple[str, ...]


def load_roster(
    path: str | Path | None = None,
    catalog: PriceCatalog | None = None,
) -> tuple[RosterRow, ...]:
    """Read the CSV. A relative path is resolved from the repo root.

    Every model must be a priced row with a provider pin. A blank cutoff is
    allowed only when cutoff_source is not_documented. Every grounded row
    needs one ungrounded twin with the same style, risk, model, and interests.
    """
    source = Path(_selected_path() if path is None else path)
    resolved = source if source.is_absolute() else _REPO_ROOT / source
    if not resolved.is_file():
        raise RosterError(f"roster file not found: {resolved}")
    prices = catalog if catalog is not None else load_price_catalog()
    with resolved.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        found = tuple(reader.fieldnames or ())
        if found != _COLUMNS:
            actual = ", ".join(found) if found else "(none)"
            raise RosterError(f"roster columns must be {', '.join(_COLUMNS)}; found {actual}")
        raw_rows = list(reader)
    if not raw_rows:
        raise RosterError("roster is empty")
    rows = tuple(_parse_row(raw, prices) for raw in raw_rows)
    _unique_names(rows)
    _twins(rows)
    return rows


def _parse_row(raw: dict[str, str | None], catalog: PriceCatalog) -> RosterRow:
    name = _required(raw, "name")
    style = _required(raw, "style")
    if style not in _STYLES:
        raise RosterError(f"unknown style for {name}: {style}")
    risk = _required(raw, "risk_level")
    if risk not in _RISK:
        raise RosterError(f"unknown risk_level for {name}: {risk}")
    model = _required(raw, "llm_model")
    price = catalog.get(model)
    if price is None:
        raise RosterError(f"model is not in the price file: {model}")
    if not price.provider_order:
        raise RosterError(f"model has no provider pin: {model}")
    if price.training_cutoff is None and price.cutoff_source != "not_documented":
        raise RosterError(f"model has no training cutoff: {model}")
    grounding = _required(raw, "grounding_enabled")
    if grounding not in {"true", "false"}:
        raise RosterError(f"grounding_enabled for {name} must be true or false")
    interests = tuple(part.strip() for part in _required(raw, "interests").split("|"))
    if any(part == "" for part in interests):
        raise RosterError(f"empty interest for {name}")
    if len(interests) != len(set(interests)):
        raise RosterError(f"duplicate interest for {name}")
    unknown = [part for part in interests if part not in THEME_IDS]
    if unknown:
        raise RosterError(f"unknown interest for {name}: {unknown[0]}")
    return RosterRow(name, style, risk, model, grounding == "true", interests)


def _selected_path() -> str:
    profile = LeagueSettings().LEAGUE_ROSTER.strip()
    if profile in {"", "default"}:
        return DEFAULT_ROSTER_PATH
    if profile == "free":
        return FREE_ROSTER_PATH
    if profile == "cloud":
        return CLOUD_ROSTER_PATH
    raise RosterError(f"unknown roster profile: {profile}")


def _required(raw: dict[str, str | None], column: str) -> str:
    value = raw.get(column)
    text = "" if value is None else str(value).strip()
    if text == "":
        raise RosterError(f"missing {column}")
    return text


def _unique_names(rows: tuple[RosterRow, ...]) -> None:
    seen: set[str] = set()
    for row in rows:
        if row.name in seen:
            raise RosterError(f"duplicate name: {row.name}")
        seen.add(row.name)


def _twins(rows: tuple[RosterRow, ...]) -> None:
    groups: dict[tuple, list[RosterRow]] = {}
    for row in rows:
        key = (row.style, row.risk_level, row.llm_model, row.interests)
        groups.setdefault(key, []).append(row)
    for key, group in groups.items():
        grounded = [row for row in group if row.grounding_enabled]
        plain = [row for row in group if not row.grounding_enabled]
        if len(grounded) != 1 or len(plain) != 1:
            style, _risk, model, _interests = key
            raise RosterError(f"grounded row has no single ungrounded twin: {model} {style}")
