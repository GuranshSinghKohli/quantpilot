"""Candidate model prices, cutoffs, output caps, and OpenRouter pins.

The roster is not chosen here. config/arena_roster.csv is still the Week 2
roster file, and this catalog does not name a default model. Prices are the
pinned endpoint's list price from the OpenRouter endpoints API on as_of.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

_COLUMNS = (
    "model_id",
    "input_usd_per_mtok",
    "output_usd_per_mtok",
    "training_cutoff",
    "cutoff_source",
    "max_tokens",
    "provider_order",
    "allow_fallbacks",
    "quantizations",
    "price_source",
    "as_of",
    "seed_honored",
    "on_roster",
    "note",
)
_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PRICE_PATH = "config/llm_prices.csv"
DEFAULT_MAX_TOKENS = 1024
MAX_OUTPUT_TOKENS = 8192

FLAG_OK = "ok"
FLAG_WINDOW_BEFORE_CUTOFF = "window_before_cutoff"
FLAG_NOT_DOCUMENTED = "not_documented"


class PriceCatalogError(Exception):
    """The price file cannot be loaded."""


@dataclass(frozen=True)
class ModelPrice:
    model_id: str
    input_usd_per_mtok: Decimal
    output_usd_per_mtok: Decimal
    training_cutoff: date | None
    cutoff_source: str
    max_tokens: int
    provider_order: tuple[str, ...]
    allow_fallbacks: bool
    quantizations: tuple[str, ...]
    price_source: str
    as_of: date
    seed_honored: bool = True
    on_roster: bool = True
    note: str = ""


@dataclass(frozen=True)
class PriceCatalog:
    rows: tuple[ModelPrice, ...]

    def get(self, model_id: str) -> ModelPrice | None:
        for row in self.rows:
            if row.model_id == model_id:
                return row
        return None


def load_price_catalog(path: str | Path | None = None) -> PriceCatalog:
    """Read the CSV. A relative path is resolved from the repo root."""
    source = Path(DEFAULT_PRICE_PATH if path is None else path)
    resolved = source if source.is_absolute() else _REPO_ROOT / source
    if not resolved.is_file():
        raise PriceCatalogError(f"price file not found: {resolved}")
    with resolved.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        found = tuple(reader.fieldnames or ())
        if found != _COLUMNS:
            actual = ", ".join(found) if found else "(none)"
            raise PriceCatalogError(
                f"price columns must be {', '.join(_COLUMNS)}; found {actual}"
            )
        raw_rows = list(reader)
    seen: set[str] = set()
    rows: list[ModelPrice] = []
    for raw in raw_rows:
        row = _parse_row(raw)
        if row.model_id in seen:
            raise PriceCatalogError(f"duplicate model id: {row.model_id}")
        seen.add(row.model_id)
        rows.append(row)
    return PriceCatalog(tuple(rows))


def price_call(
    tokens_in: int,
    tokens_out: int,
    input_per_mtok: Decimal,
    output_per_mtok: Decimal,
) -> Decimal:
    """USD for a call from per-million list prices. Eight decimal places."""
    raw = (
        Decimal(tokens_in) * input_per_mtok + Decimal(tokens_out) * output_per_mtok
    ) / Decimal(1_000_000)
    return raw.quantize(Decimal("0.00000001"))


def listed_max_usd(row: ModelPrice) -> Decimal:
    """Worst-case USD of one call at this row's list price.

    The output cannot exceed ``max_tokens``. A call whose own token counts are
    missing is charged that same ceiling on the input side. The result is the
    listed maximum, including when the row's price is zero.
    """
    return price_call(
        row.max_tokens,
        row.max_tokens,
        row.input_usd_per_mtok,
        row.output_usd_per_mtok,
    )


def resolve_cost(
    reported: Decimal | None,
    priced: Decimal | None,
) -> tuple[Decimal | None, str]:
    """Provider cost wins. A missing price is unknown, not zero."""
    if reported is not None:
        return reported, "reported"
    if priced is not None:
        return priced, "priced"
    return None, "unknown"


def backtest_cutoff_flag(training_cutoff: date | None, window_start: date) -> str:
    """Flag a lab window that starts before the model's documented cutoff.

    A window that starts on the cutoff date is ok. No documented date is
    not_documented. The Evaluation Lab is Week 3; this is the check it calls.
    """
    if training_cutoff is None:
        return FLAG_NOT_DOCUMENTED
    if window_start < training_cutoff:
        return FLAG_WINDOW_BEFORE_CUTOFF
    return FLAG_OK


def flag_backtest_window(catalog: PriceCatalog, model_id: str, window_start: date) -> str:
    """Look up the candidate and flag the window. An unknown model is not documented."""
    row = catalog.get(model_id)
    if row is None:
        return FLAG_NOT_DOCUMENTED
    return backtest_cutoff_flag(row.training_cutoff, window_start)


def _parse_row(raw: dict[str, str | None]) -> ModelPrice:
    model_id = _required(raw, "model_id")
    cutoff_text = _required(raw, "training_cutoff", allow_blank=True)
    training_cutoff = _date(cutoff_text, "training_cutoff") if cutoff_text else None
    order = tuple(part.strip() for part in _required(raw, "provider_order").split("|"))
    if any(part == "" for part in order):
        raise PriceCatalogError(f"empty provider in order for {model_id}")
    quant_text = _required(raw, "quantizations", allow_blank=True)
    quantizations = tuple(part.strip() for part in quant_text.split("|") if part.strip()) if quant_text else ()
    fallbacks = _required(raw, "allow_fallbacks")
    if fallbacks != "false":
        raise PriceCatalogError(f"allow_fallbacks must be false for {model_id}")
    max_tokens = _positive_int(raw, "max_tokens", model_id)
    return ModelPrice(
        model_id=model_id,
        input_usd_per_mtok=_price(raw, "input_usd_per_mtok", model_id),
        output_usd_per_mtok=_price(raw, "output_usd_per_mtok", model_id),
        training_cutoff=training_cutoff,
        cutoff_source=_required(raw, "cutoff_source"),
        max_tokens=max_tokens,
        provider_order=order,
        allow_fallbacks=False,
        quantizations=quantizations,
        price_source=_required(raw, "price_source"),
        as_of=_date(_required(raw, "as_of"), "as_of"),
        seed_honored=_bool(raw, "seed_honored", model_id),
        on_roster=_bool(raw, "on_roster", model_id),
        note=_required(raw, "note", allow_blank=True),
    )


def _required(raw: dict[str, str | None], column: str, *, allow_blank: bool = False) -> str:
    value = raw.get(column)
    text = "" if value is None else str(value).strip()
    if text == "" and not allow_blank:
        raise PriceCatalogError(f"missing {column}")
    return text


def _price(raw: dict[str, str | None], column: str, model_id: str) -> Decimal:
    text = _required(raw, column)
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise PriceCatalogError(f"invalid {column} for {model_id}: {text!r}") from exc
    if amount < 0:
        raise PriceCatalogError(f"negative {column} for {model_id}")
    return amount


def _positive_int(raw: dict[str, str | None], column: str, model_id: str) -> int:
    text = _required(raw, column)
    if not text.isdigit():
        raise PriceCatalogError(f"invalid {column} for {model_id}: {text!r}")
    value = int(text)
    if value < 1 or value > MAX_OUTPUT_TOKENS:
        raise PriceCatalogError(f"{column} for {model_id} must be 1..{MAX_OUTPUT_TOKENS}")
    return value


def _bool(raw: dict[str, str | None], column: str, model_id: str) -> bool:
    text = _required(raw, column)
    if text == "true":
        return True
    if text == "false":
        return False
    raise PriceCatalogError(f"{column} for {model_id} must be true or false")


def _date(text: str, column: str) -> date:
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError as exc:
        raise PriceCatalogError(f"invalid {column}: {text!r}") from exc
    return parsed
