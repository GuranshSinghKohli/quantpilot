"""The checked-in arena roster: twelve twins, priced models, one theme set."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.league.graph_seed import THEME_IDS
from app.league.llm_prices import ModelPrice, PriceCatalog, load_price_catalog
from app.league.roster import RosterError, load_roster

_HEADER = "name,style,risk_level,llm_model,grounding_enabled,interests"
_INTERESTS = "|".join(THEME_IDS)
_MODELS = ("openai/gpt-4o-mini", "meta-llama/llama-3.3-70b-instruct")
_STYLES = ("news_driven", "momentum", "contrarian")


def _price(model_id: str, cutoff: date | None = date(2023, 10, 31), order: tuple[str, ...] = ("openai",)) -> ModelPrice:
    return ModelPrice(
        model_id=model_id,
        input_usd_per_mtok=Decimal("0.15"),
        output_usd_per_mtok=Decimal("0.60"),
        training_cutoff=cutoff,
        cutoff_source="test",
        max_tokens=1024,
        provider_order=order,
        allow_fallbacks=False,
        quantizations=(),
        price_source="test",
        as_of=date(2026, 11, 28),
    )


def _line(name: str, style: str, model: str, grounded: str, interests: str = _INTERESTS) -> str:
    return f"{name},{style},balanced,{model},{grounded},{interests}"


def _assert_twins(rows, models: set[str]) -> None:
    assert len(rows) == 12
    assert len({row.name for row in rows}) == 12
    assert {row.llm_model for row in rows} == models
    assert {row.style for row in rows} == set(_STYLES)
    assert {row.risk_level for row in rows} == {"balanced"}
    assert {row.interests for row in rows} == {THEME_IDS}
    grounded = [row for row in rows if row.grounding_enabled]
    assert len(grounded) == 6
    by_name = {row.name: row for row in rows}
    for row in grounded:
        twin_name = row.name.replace("-grounded", "-ungrounded")
        twin = by_name[twin_name]
        assert twin.grounding_enabled is False
        assert (twin.style, twin.risk_level, twin.llm_model, twin.interests) == (
            row.style,
            row.risk_level,
            row.llm_model,
            row.interests,
        )


def test_checked_in_roster_has_twelve_twins_on_priced_models() -> None:
    rows = load_roster("config/arena_roster.csv")
    _assert_twins(rows, set(_MODELS))
    catalog = load_price_catalog()
    for model in _MODELS:
        price = catalog.get(model)
        assert price is not None
        assert price.provider_order
        assert price.training_cutoff is not None
        assert price.allow_fallbacks is False


def test_free_roster_uses_the_same_twins_on_the_two_local_models(monkeypatch) -> None:
    monkeypatch.delenv("LEAGUE_ROSTER", raising=False)
    assert {row.llm_model for row in load_roster()} == set(_MODELS)
    rows = load_roster("config/arena_roster_free.csv")
    _assert_twins(rows, {"ollama/qwen2.5:7b", "ollama/llama3.1:8b"})
    paid = {row.llm_model for row in load_roster("config/arena_roster.csv")}
    assert paid.isdisjoint({row.llm_model for row in rows})
    assert "ollama/qwen2.5:3b" not in {row.llm_model for row in rows}
    assert load_price_catalog().get("ollama/qwen2.5:3b") is not None
    monkeypatch.setenv("LEAGUE_ROSTER", "free")
    assert {row.llm_model for row in load_roster()} == {"ollama/qwen2.5:7b", "ollama/llama3.1:8b"}
    monkeypatch.setenv("LEAGUE_ROSTER", "cloud")
    cloud = load_roster()
    _assert_twins(
        cloud,
        {"openai/gpt-4o-mini", "mistralai/mistral-small-24b-instruct-2501"},
    )
    cloud_models = {row.llm_model for row in cloud}
    assert "mistralai/mistral-small-24b-instruct-2501" not in paid
    assert "openai/gpt-4o-mini" in paid
    assert cloud_models - paid == {"mistralai/mistral-small-24b-instruct-2501"}
    catalog = load_price_catalog()
    for model in {row.llm_model for row in cloud}:
        price = catalog.get(model)
        assert price is not None
        assert price.training_cutoff is not None
        assert price.training_cutoff < date(2026, 10, 16)
        assert price.input_usd_per_mtok <= Decimal("0.30")
        assert price.output_usd_per_mtok <= Decimal("1.20")
        assert price.seed_honored is True
        assert price.allow_fallbacks is False
    monkeypatch.setenv("LEAGUE_ROSTER", "nope")
    with pytest.raises(RosterError, match="unknown roster"):
        load_roster()


def test_roster_rejects_a_missing_twin_a_duplicate_and_an_unpriced_model(tmp_path) -> None:
    catalog = PriceCatalog((_price("openai/gpt-4o-mini"),))
    path = tmp_path / "roster.csv"

    def write(body: str) -> None:
        path.write_text(_HEADER + "\n" + body + "\n", encoding="utf-8")

    write(_line("only-grounded", "news_driven", "openai/gpt-4o-mini", "true"))
    with pytest.raises(RosterError, match="twin"):
        load_roster(path, catalog)

    pair = "\n".join(
        [
            _line("same", "news_driven", "openai/gpt-4o-mini", "true"),
            _line("same", "news_driven", "openai/gpt-4o-mini", "false"),
        ]
    )
    write(pair)
    with pytest.raises(RosterError, match="duplicate name"):
        load_roster(path, catalog)

    write(
        "\n".join(
            [
                _line("a-grounded", "news_driven", "missing/model", "true"),
                _line("a-ungrounded", "news_driven", "missing/model", "false"),
            ]
        )
    )
    with pytest.raises(RosterError, match="not in the price file"):
        load_roster(path, catalog)

    bare = PriceCatalog((_price("openai/gpt-4o-mini", cutoff=None),))
    write(
        "\n".join(
            [
                _line("a-grounded", "news_driven", "openai/gpt-4o-mini", "true"),
                _line("a-ungrounded", "news_driven", "openai/gpt-4o-mini", "false"),
            ]
        )
    )
    with pytest.raises(RosterError, match="no training cutoff"):
        load_roster(path, bare)

    unpinned = PriceCatalog((_price("openai/gpt-4o-mini", order=()),))
    with pytest.raises(RosterError, match="no provider pin"):
        load_roster(path, unpinned)
