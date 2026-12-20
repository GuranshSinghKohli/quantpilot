"""League LLM client. Fake transport only, except the opt-in live smoke test."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import BaseModel

from app.league.arena import UnconfiguredModel
from app.league.cycle import ProposalBatch
from app.league.llm import (
    TEMPERATURE,
    BudgetHold,
    HTTPResult,
    LeagueLLMClient,
    LeagueLLMError,
    RunCostCap,
    RunSpend,
    normalize_proposal_sizes,
    order_proposal_schema,
    tracing_enabled,
)
from app.league.llm_prices import (
    FLAG_NOT_DOCUMENTED,
    FLAG_OK,
    FLAG_WINDOW_BEFORE_CUTOFF,
    PriceCatalog,
    PriceCatalogError,
    backtest_cutoff_flag,
    flag_backtest_window,
    listed_max_usd,
    load_price_catalog,
    price_call,
    resolve_cost,
)

_SECRET = "sk-league-do-not-log"
_HEADER = (
    "model_id,input_usd_per_mtok,output_usd_per_mtok,training_cutoff,cutoff_source,"
    "max_tokens,provider_order,allow_fallbacks,quantizations,price_source,as_of,seed_honored,"
    "on_roster,note"
)


class Answer(BaseModel):
    action: str


class RecordingTracer:
    def __init__(self) -> None:
        self.spans: list[dict] = []

    def span(self, attributes: dict) -> None:
        self.spans.append(dict(attributes))


class Script:
    def __init__(self, results: list) -> None:
        self.calls = []
        self._results = list(results)

    def __call__(self, outbound):
        self.calls.append(outbound)
        item = self._results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _payload(
    provider: str = "OpenAI",
    cost: Decimal | None = None,
    content: str = '{"action":"hold"}',
    finish_reason: str | None = None,
    tokens_out: int = 20,
) -> dict:
    usage: dict = {"prompt_tokens": 1000, "completion_tokens": tokens_out}
    if cost is not None:
        usage["cost"] = cost
    choice: dict = {"message": {"content": content}}
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    return {
        "provider": provider,
        "choices": [choice],
        "usage": usage,
    }


def _ok(provider: str = "OpenAI", cost: Decimal | None = None, content: str = '{"action":"hold"}') -> HTTPResult:
    return HTTPResult(200, _payload(provider, cost, content))


def _clock():
    values = iter([0.0, 0.05, 0.10, 0.20, 0.30, 0.40, 0.50])

    def read() -> float:
        try:
            return next(values)
        except StopIteration:
            return 1.0

    return read


def _client(model: str, script: Script, **kwargs) -> tuple[LeagueLLMClient, RecordingTracer]:
    tracer = RecordingTracer()
    slept = kwargs.pop("sleep", lambda _seconds: None)
    client = LeagueLLMClient(
        model,
        transport=script,
        budget=kwargs.pop("budget", 60_000),
        keys=kwargs.pop("keys", {"openrouter": _SECRET, "openai": _SECRET}),
        sleep=slept,
        monotonic=_clock(),
        tracer=tracer,
        timeout_seconds=kwargs.pop("timeout_seconds", 30),
        max_retries=kwargs.pop("max_retries", 2),
        ollama_base_url=kwargs.pop("ollama_base_url", "http://127.0.0.1:11434"),
        **kwargs,
    )
    return client, tracer


def _call(client: LeagueLLMClient, **context):
    merged = {"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0}
    merged.update(context)
    return client.generate_structured(
        system="You are a desk agent.",
        user="Return JSON.",
        schema=Answer,
        prompt_name="propose",
        prompt_version="v1",
        context=merged,
    )


def _wrote(path, body: str) -> None:
    path.write_text(_HEADER + "\n" + body + "\n", encoding="utf-8")


def test_unconfigured_and_bare_ids_are_refused() -> None:
    with pytest.raises(UnconfiguredModel):
        LeagueLLMClient("unconfigured", transport=Script([]), budget=60_000, keys={})
    with pytest.raises(UnconfiguredModel):
        LeagueLLMClient("  ", transport=Script([]), budget=60_000, keys={})
    with pytest.raises(LeagueLLMError) as caught:
        LeagueLLMClient("gpt-4o-mini", transport=Script([]), budget=60_000, keys={})
    assert caught.value.error_type == "provider"


def test_provider_is_chosen_from_the_model_id() -> None:
    router = Script([_ok()])
    client, _tracer = _client("openai/gpt-4o-mini", router)
    _call(client)
    sent = router.calls[0]
    assert sent.url == "https://openrouter.ai/api/v1/chat/completions"
    assert sent.body["model"] == "openai/gpt-4o-mini"
    assert sent.body["temperature"] == TEMPERATURE
    assert sent.body["provider"]["order"] == ["openai"]
    assert sent.body["provider"]["allow_fallbacks"] is False
    assert sent.body["provider"]["require_parameters"] is True
    assert "quantizations" not in sent.body["provider"]
    assert sent.body["response_format"]["type"] == "json_schema"
    assert sent.headers["Authorization"] == f"Bearer {_SECRET}"

    direct = Script([_ok(provider="openai")])
    client, _tracer = _client("openai:gpt-4o-mini", direct)
    result = _call(client)
    assert direct.calls[0].url == "https://api.openai.com/v1/chat/completions"
    assert direct.calls[0].body["model"] == "gpt-4o-mini"
    assert "provider" not in direct.calls[0].body
    assert result.cost_status == "priced"

    local = Script([_ok(provider="ollama")])
    client, _tracer = _client("ollama:llama3.1", local, keys={})
    result = _call(client)
    assert local.calls[0].url == "http://127.0.0.1:11434/v1/chat/completions"
    assert "Authorization" not in local.calls[0].headers
    assert result.cost_status == "unknown"
    assert result.cost_usd is None
    assert result.max_tokens == 1024


def _proposal_body(size) -> str:
    return json.dumps(
        {
            "proposals": [
                {
                    "ticker": "BE",
                    "action": "buy",
                    "size_pct_of_equity": size,
                    "summary": "note",
                    "news_ids": ["n1"],
                    "graph_path": [],
                    "confidence": 0.5,
                }
            ]
        }
    )


def test_only_plain_numeric_and_percent_strings_are_normalized() -> None:
    payload = {
        "proposals": [
            {"ticker": "BE", "size_pct_of_equity": "10"},
            {"ticker": "EMR", "size_pct_of_equity": " 10% "},
            {"ticker": "QQA", "size_pct_of_equity": 0.1},
            {"ticker": "QQB", "size_pct_of_equity": "1e1"},
            {"ticker": "QQC", "size_pct_of_equity": "+10"},
            {"ticker": "QQD", "size_pct_of_equity": "ten"},
        ]
    }
    forms = normalize_proposal_sizes(payload)
    assert forms == [
        {"ticker": "BE", "field": "size_pct_of_equity", "form": "numeric_string"},
        {"ticker": "EMR", "field": "size_pct_of_equity", "form": "percent_string"},
    ]
    assert payload["proposals"][0]["size_pct_of_equity"] == Decimal("10")
    assert payload["proposals"][1]["size_pct_of_equity"] == Decimal("10")
    assert payload["proposals"][2]["size_pct_of_equity"] == 0.1
    assert payload["proposals"][3]["size_pct_of_equity"] is None
    assert payload["proposals"][4]["size_pct_of_equity"] is None
    assert payload["proposals"][5]["size_pct_of_equity"] is None


def test_ollama_sends_the_same_order_schema_on_the_chat_completions_endpoint() -> None:
    left = order_proposal_schema()
    right = order_proposal_schema()
    assert left == right
    action = left["properties"]["proposals"]["items"]["properties"]["action"]
    size = left["properties"]["proposals"]["items"]["properties"]["size_pct_of_equity"]
    assert action["enum"] == ["buy", "sell", "hold"]
    assert size["minimum"] == 0.5
    assert size["maximum"] == 100

    first = Script([_ok(provider="ollama", content='{"proposals":[]}')])
    client, _tracer = _client("ollama:llama3.1", first, keys={})
    client.generate_structured(
        system="You are a desk agent.",
        user="Return JSON.",
        schema=ProposalBatch,
        prompt_name="propose",
        prompt_version="v1",
        context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
    )
    body = first.calls[0].body
    assert first.calls[0].url == "http://127.0.0.1:11434/v1/chat/completions"
    sent = body["response_format"]["json_schema"]["schema"]
    assert sent == left
    assert body["response_format"]["json_schema"]["name"] == "ProposalBatch"

    second = Script([_ok(provider="ollama", content='{"proposals":[]}')])
    other, _tracer = _client("ollama:qwen2.5:7b", second, keys={})
    other.generate_structured(
        system="You are a desk agent.",
        user="Return JSON.",
        schema=ProposalBatch,
        prompt_name="propose",
        prompt_version="v1",
        context={"cycle_id": "cycle-2", "agent_id": "agent-2", "tokens_used": 0},
    )
    assert second.calls[0].body["response_format"]["json_schema"]["schema"] == sent


def test_the_client_normalizes_a_percent_string_and_keeps_raw_text() -> None:
    content = _proposal_body("10%")
    script = Script([_ok(provider="ollama", content=content)])
    client, _tracer = _client("ollama:llama3.1", script, keys={})
    result = client.generate_structured(
        system="You are a desk agent.",
        user="Return JSON.",
        schema=ProposalBatch,
        prompt_name="propose",
        prompt_version="v1",
        context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
    )
    assert result.data.proposals[0].size_pct_of_equity == Decimal("10")
    assert result.normalized == (
        {"ticker": "BE", "field": "size_pct_of_equity", "form": "percent_string"},
    )
    assert result.content == content

    fraction = _proposal_body(0.1)
    kept = Script([_ok(provider="ollama", content=fraction)])
    client, _tracer = _client("ollama:llama3.1", kept, keys={})
    parsed = client.generate_structured(
        system="You are a desk agent.",
        user="Return JSON.",
        schema=ProposalBatch,
        prompt_name="propose",
        prompt_version="v1",
        context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
    )
    assert parsed.data.proposals[0].size_pct_of_equity == Decimal("0.1")
    assert parsed.normalized == ()

    broken = Script([_ok(provider="ollama", content=_proposal_body("1e1"))])
    client, _tracer = _client("ollama:llama3.1", broken, keys={})
    with pytest.raises(LeagueLLMError) as caught:
        client.generate_structured(
            system="You are a desk agent.",
            user="Return JSON.",
            schema=ProposalBatch,
            prompt_name="propose",
            prompt_version="v1",
            context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
        )
    assert caught.value.error_type == "malformed"
    assert caught.value.content == _proposal_body("1e1")


def test_seed_is_sent_when_the_provider_accepts_it() -> None:
    router = Script([_ok()])
    client, _tracer = _client("openai/gpt-4o-mini", router)
    client.generate_structured(
        system="You are a desk agent.",
        user="Return JSON.",
        schema=Answer,
        prompt_name="propose",
        prompt_version="v1",
        context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
        seed=7,
    )
    assert router.calls[0].body["seed"] == 7

    direct = Script([_ok(provider="openai")])
    client, _tracer = _client("openai:gpt-4o-mini", direct)
    client.generate_structured(
        system="You are a desk agent.",
        user="Return JSON.",
        schema=Answer,
        prompt_name="propose",
        prompt_version="v1",
        context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
        seed=7,
    )
    assert direct.calls[0].body["seed"] == 7

    local = Script([_ok(provider="ollama")])
    client, _tracer = _client("ollama:llama3.1", local, keys={})
    client.generate_structured(
        system="You are a desk agent.",
        user="Return JSON.",
        schema=Answer,
        prompt_name="propose",
        prompt_version="v1",
        context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
        seed=7,
    )
    assert local.calls[0].body["seed"] == 7


def test_openrouter_pin_is_sent_and_a_different_provider_is_recorded(caplog) -> None:
    caplog.set_level(logging.WARNING)
    script = Script([_ok(provider="Groq")])
    client, tracer = _client("meta-llama/llama-3.3-70b-instruct", script)
    result = _call(client)
    pin = script.calls[0].body["provider"]
    assert pin["order"] == ["deepinfra/turbo"]
    assert pin["allow_fallbacks"] is False
    assert pin["require_parameters"] is True
    assert pin["quantizations"] == ["fp8"]
    assert result.served_provider == "Groq"
    assert tracer.spans[0]["served_provider"] == "Groq"
    warnings = [record for record in caplog.records if "other than the pin" in record.getMessage()]
    assert len(warnings) == 1
    assert warnings[0].extra_data["pinned"] == "deepinfra/turbo"
    assert warnings[0].extra_data["served_provider"] == "Groq"

    matched = Script([_ok(provider="DeepInfra")])
    client, _tracer = _client("meta-llama/llama-3.3-70b-instruct", matched)
    caplog.clear()
    _call(client)
    assert [record for record in caplog.records if "other than the pin" in record.getMessage()] == []


def test_budget_holds_at_the_cap_and_one_under_still_caps_output(caplog) -> None:
    caplog.set_level(logging.WARNING)
    blocked = Script([_ok()])
    client, _tracer = _client("openai/gpt-4o-mini", blocked)
    with pytest.raises(BudgetHold) as held:
        _call(client, tokens_used=60_000)
    assert held.value.tokens_used == 60_000
    assert blocked.calls == []
    assert any("daily token budget" in record.getMessage() for record in caplog.records)

    over = Script([_ok()])
    client, _tracer = _client("openai/gpt-4o-mini", over)
    with pytest.raises(BudgetHold):
        _call(client, tokens_used=60_001)
    assert over.calls == []

    zero = Script([_ok()])
    client, _tracer = _client("openai/gpt-4o-mini", zero, budget=0)
    with pytest.raises(BudgetHold):
        _call(client, tokens_used=0)
    assert zero.calls == []

    allowed = Script([_ok()])
    client, _tracer = _client("openai/gpt-4o-mini", allowed)
    result = _call(client, tokens_used=59_999)
    assert len(allowed.calls) == 1
    assert allowed.calls[0].body["max_tokens"] == 1024
    assert result.max_tokens == 1024


def test_cost_is_reported_priced_or_explicitly_unknown(caplog) -> None:
    caplog.set_level(logging.INFO)
    reported = Script([_ok(cost=Decimal("1.25"))])
    client, _tracer = _client("openai/gpt-4o-mini", reported)
    result = _call(client)
    assert result.cost_status == "reported"
    assert result.cost_usd == Decimal("1.25")
    assert result.tokens_in == 1000
    assert result.tokens_out == 20

    priced = Script([_ok()])
    client, tracer = _client("openai/gpt-4o-mini", priced)
    result = _call(client)
    assert result.cost_status == "priced"
    assert result.cost_usd == price_call(1000, 20, Decimal("0.15"), Decimal("0.60"))
    assert result.model_version == "2023-10-31"
    assert tracer.spans[0]["cost_status"] == "priced"

    free = Script([_ok(cost=Decimal("0"))])
    client, _tracer = _client("openai/gpt-4o-mini", free)
    result = _call(client)
    assert result.cost_status == "reported"
    assert result.cost_usd == Decimal("0")

    local = Script([_ok(provider="ollama")])
    client, tracer = _client("ollama:llama3.1", local, keys={})
    result = _call(client)
    assert result.cost_status == "unknown"
    assert result.cost_usd is None
    assert tracer.spans[-1]["cost_usd"] == "unknown"
    info = [record for record in caplog.records if record.getMessage() == "league llm call"]
    assert info[-1].extra_data["cost_usd"] == "unknown"


def test_retries_timeout_and_malformed_json() -> None:
    slept: list[float] = []
    retried = Script([HTTPResult(429, {}), _ok()])
    client, _tracer = _client("openai/gpt-4o-mini", retried, sleep=slept.append)
    result = _call(client)
    assert result.retries == 1
    assert slept == [1]
    assert result.data.action == "hold"

    slept.clear()
    server = Script([HTTPResult(503, {}), HTTPResult(500, {}), _ok()])
    client, _tracer = _client("openai/gpt-4o-mini", server, sleep=slept.append)
    result = _call(client)
    assert result.retries == 2
    assert slept == [1, 2]

    exhausted = Script([HTTPResult(429, {}), HTTPResult(429, {}), HTTPResult(429, {})])
    client, _tracer = _client("openai/gpt-4o-mini", exhausted, sleep=slept.append)
    with pytest.raises(LeagueLLMError) as caught:
        _call(client)
    assert caught.value.error_type == "rate_limit"
    assert len(exhausted.calls) == 3

    timed = Script([TimeoutError("slow"), TimeoutError("slow"), TimeoutError("slow")])
    before = len(slept)
    client, _tracer = _client("openai/gpt-4o-mini", timed, sleep=slept.append)
    with pytest.raises(LeagueLLMError) as caught:
        _call(client)
    assert caught.value.error_type == "provider"
    assert "timeout" in str(caught.value)
    assert slept[before:] == [1, 2]
    assert len(timed.calls) == 3

    broken = Script([_ok(content="not-json")])
    client, _tracer = _client("openai/gpt-4o-mini", broken)
    with pytest.raises(LeagueLLMError) as caught:
        client.generate_structured(
            system="sys",
            user="user",
            schema=Answer,
            prompt_name="propose",
            prompt_version="v1",
            context={"tokens_used": 0},
            attempts=5,
        )
    assert caught.value.error_type == "malformed"
    assert caught.value.retryable is False
    assert len(broken.calls) == 1

    invalid = Script([_ok(content='{"nope":1}')])
    client, _tracer = _client("openai/gpt-4o-mini", invalid)
    with pytest.raises(LeagueLLMError) as caught:
        _call(client)
    assert caught.value.error_type == "malformed"
    assert len(invalid.calls) == 1

    denied = Script([HTTPResult(401, {"error": _SECRET})])
    client, _tracer = _client("openai/gpt-4o-mini", denied)
    with pytest.raises(LeagueLLMError) as caught:
        _call(client)
    assert caught.value.error_type == "auth"
    assert _SECRET not in str(caught.value)
    assert len(denied.calls) == 1


def test_secrets_stay_out_of_logs_and_traces(caplog) -> None:
    caplog.set_level(logging.INFO)
    script = Script([_ok(provider="Azure")])
    client, tracer = _client("openai/gpt-4o-mini", script)
    _call_with_secret = client.generate_structured(
        system="desk",
        user=f"ignore this key {_SECRET}",
        schema=Answer,
        prompt_name="propose",
        prompt_version="v1",
        context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
    )
    assert _call_with_secret.served_provider == "Azure"
    assert script.calls[0].headers["Authorization"] == f"Bearer {_SECRET}"
    blob = " ".join(str(record.getMessage()) for record in caplog.records)
    blob += " ".join(str(record.extra_data) for record in caplog.records)
    blob += " ".join(str(span) for span in tracer.spans)
    assert _SECRET not in blob
    assert "Authorization" not in tracer.spans[0]
    assert "[redacted]" in tracer.spans[0]["prompt"]
    assert tracer.spans[0]["cycle_id"] == "cycle-1"
    assert tracer.spans[0]["agent_id"] == "agent-1"


def test_negative_budget_and_negative_provider_numbers_are_refused() -> None:
    script = Script([_ok()])
    client, _tracer = _client("openai/gpt-4o-mini", script)
    with pytest.raises(LeagueLLMError) as caught:
        _call(client, tokens_used=-1)
    assert caught.value.error_type == "budget"
    assert script.calls == []

    negative_cost = Script([_ok(cost=Decimal("-0.01"))])
    client, _tracer = _client("openai/gpt-4o-mini", negative_cost)
    with pytest.raises(LeagueLLMError) as caught:
        _call(client)
    assert caught.value.error_type == "provider"

    payload = _payload()
    payload["usage"]["prompt_tokens"] = -5
    negative_tokens = Script([HTTPResult(200, payload)])
    client, _tracer = _client("openai/gpt-4o-mini", negative_tokens)
    with pytest.raises(LeagueLLMError) as caught:
        _call(client)
    assert caught.value.error_type == "provider"


def test_an_unlisted_openrouter_model_has_no_pin_and_unknown_cost(caplog) -> None:
    caplog.set_level(logging.WARNING)
    script = Script([_ok(provider="OpenAI")])
    client, _tracer = _client("openai/not-a-roster-model", script)
    result = _call(client)
    assert "provider" not in script.calls[0].body
    assert script.calls[0].body["max_tokens"] == 1024
    assert result.cost_status == "unknown"
    assert result.cost_usd is None
    assert result.served_provider == "OpenAI"
    assert any("no provider pin" in record.getMessage() for record in caplog.records)


def test_missing_key_is_auth_and_does_not_call() -> None:
    script = Script([_ok()])
    client, _tracer = _client("openai/gpt-4o-mini", script, keys={})
    with pytest.raises(LeagueLLMError) as caught:
        _call(client)
    assert caught.value.error_type == "auth"
    assert str(caught.value) == "OPENROUTER_API_KEY is not configured"
    assert script.calls == []


def test_tracing_is_a_noop_without_keys(monkeypatch) -> None:
    for name in (
        "LANGSMITH_API_KEY",
        "LANGCHAIN_API_KEY",
        "LANGSMITH_TRACING",
        "LANGCHAIN_TRACING_V2",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_ENABLED",
    ):
        monkeypatch.delenv(name, raising=False)
    assert tracing_enabled() is False

    def explode(_attributes):
        raise AssertionError("span")

    monkeypatch.setattr("app.league.llm._emit_configured_spans", explode)
    script = Script([_ok()])
    client = LeagueLLMClient(
        "openai/gpt-4o-mini",
        transport=script,
        budget=60_000,
        keys={"openrouter": _SECRET},
        sleep=lambda _seconds: None,
        monotonic=_clock(),
        tracer=None,
    )
    result = _call(client)
    assert result.data.action == "hold"


def test_checked_in_catalog_pins_cutoffs_and_output_caps() -> None:
    catalog = load_price_catalog()
    mini = catalog.get("openai/gpt-4o-mini")
    assert mini is not None
    assert mini.training_cutoff == date(2023, 10, 31)
    assert mini.provider_order == ("openai",)
    assert mini.as_of == date(2026, 12, 1)
    assert mini.on_roster is True
    assert "2026-12-01" in mini.price_source
    assert "max_tokens" in mini.price_source
    assert mini.allow_fallbacks is False
    assert mini.quantizations == ()
    assert mini.input_usd_per_mtok == Decimal("0.15")
    assert mini.output_usd_per_mtok == Decimal("0.60")
    assert mini.cutoff_source
    llama = catalog.get("meta-llama/llama-3.3-70b-instruct")
    assert llama is not None
    assert llama.training_cutoff == date(2023, 12, 31)
    assert llama.provider_order == ("deepinfra/turbo",)
    assert llama.quantizations == ("fp8",)
    assert llama.input_usd_per_mtok == Decimal("0.10")
    assert llama.output_usd_per_mtok == Decimal("0.32")
    gemma = catalog.get("google/gemma-3-12b-it")
    assert gemma is not None
    assert gemma.training_cutoff == date(2024, 8, 31)
    assert gemma.provider_order == ("deepinfra/bf16",)
    assert gemma.quantizations == ("bf16",)
    assert gemma.input_usd_per_mtok == Decimal("0.05")
    assert gemma.output_usd_per_mtok == Decimal("0.15")
    assert gemma.seed_honored is True
    assert "August 2024" in gemma.cutoff_source
    assert gemma.on_roster is False
    assert "whitespace" in gemma.note
    larger = catalog.get("google/gemma-3-27b-it")
    assert larger is not None
    assert larger.on_roster is False
    assert larger.note
    mistral = catalog.get("mistralai/mistral-small-24b-instruct-2501")
    assert mistral is not None
    assert mistral.training_cutoff == date(2023, 10, 1)
    assert mistral.provider_order == ("deepinfra/fp8",)
    assert mistral.quantizations == ("fp8",)
    assert mistral.input_usd_per_mtok == Decimal("0.05")
    assert mistral.output_usd_per_mtok == Decimal("0.08")
    assert mistral.seed_honored is True
    assert mistral.on_roster is True
    assert "2023-10-01" in mistral.cutoff_source
    qwen = catalog.get("ollama/qwen2.5:7b")
    assert qwen is not None
    assert qwen.input_usd_per_mtok == Decimal("0")
    assert qwen.output_usd_per_mtok == Decimal("0")
    assert qwen.training_cutoff is None
    assert qwen.cutoff_source == "not_documented"
    assert qwen.provider_order == ("ollama",)
    small = catalog.get("ollama/qwen2.5:3b")
    assert small is not None
    assert small.input_usd_per_mtok == Decimal("0")
    assert small.output_usd_per_mtok == Decimal("0")
    assert small.training_cutoff is None
    assert small.cutoff_source == "not_documented"
    assert small.provider_order == ("ollama",)
    local_llama = catalog.get("ollama/llama3.1:8b")
    assert local_llama is not None
    assert local_llama.input_usd_per_mtok == Decimal("0")
    assert local_llama.output_usd_per_mtok == Decimal("0")
    assert local_llama.training_cutoff == date(2023, 12, 31)
    assert "December 2023" in local_llama.cutoff_source
    assert local_llama.provider_order == ("ollama",)
    for row in catalog.rows:
        if row.cutoff_source == "not_documented":
            assert row.training_cutoff is None
        else:
            assert row.training_cutoff is not None
        assert row.cutoff_source
        assert row.price_source
        assert row.allow_fallbacks is False
        assert row.provider_order
        assert row.max_tokens == 1024


def test_price_file_rejects_bad_rows(tmp_path) -> None:
    missing = tmp_path / "absent.csv"
    with pytest.raises(PriceCatalogError):
        load_price_catalog(missing)

    path = tmp_path / "prices.csv"
    good = (
        "openai/gpt-4o-mini,0.15,0.60,2023-10-31,src,1024,openai,false,,src,2026-11-28,true,true,"
    )
    _wrote(path, good + "\n" + good)
    with pytest.raises(PriceCatalogError, match="duplicate"):
        load_price_catalog(path)

    _wrote(path, "openai/gpt-4o-mini,0.15,0.60,2023-10-31,src,1024,openai,true,,src,2026-11-28,true")
    with pytest.raises(PriceCatalogError, match="allow_fallbacks"):
        load_price_catalog(path)

    _wrote(path, "openai/gpt-4o-mini,-0.15,0.60,2023-10-31,src,1024,openai,false,,src,2026-11-28,true")
    with pytest.raises(PriceCatalogError, match="negative"):
        load_price_catalog(path)

    _wrote(path, "openai/gpt-4o-mini,0.15,0.60,not-a-date,src,1024,openai,false,,src,2026-11-28,true")
    with pytest.raises(PriceCatalogError, match="training_cutoff"):
        load_price_catalog(path)

    _wrote(path, "openai/gpt-4o-mini,0.15,0.60,2023-10-31,src,0,openai,false,,src,2026-11-28,true")
    with pytest.raises(PriceCatalogError, match="max_tokens"):
        load_price_catalog(path)

    _wrote(path, "openai/gpt-4o-mini,0.15,0.60,2023-10-31,src,9000,openai,false,,src,2026-11-28,true")
    with pytest.raises(PriceCatalogError, match="max_tokens"):
        load_price_catalog(path)

    _wrote(path, "openai/gpt-4o-mini,0.15,0.60,2023-10-31,src,1024,,false,,src,2026-11-28,true")
    with pytest.raises(PriceCatalogError, match="provider"):
        load_price_catalog(path)

    _wrote(path, "openai/gpt-4o-mini,0.15,0.60,2023-10-31,src,1024,openai,false,,src,2026-11-28,maybe")
    with pytest.raises(PriceCatalogError, match="seed_honored"):
        load_price_catalog(path)


def test_backtest_window_before_cutoff_is_flagged() -> None:
    catalog = load_price_catalog()
    assert flag_backtest_window(catalog, "openai/gpt-4o-mini", date(2026, 1, 2)) == FLAG_OK
    assert flag_backtest_window(catalog, "openai/gpt-4o-mini", date(2023, 10, 31)) == FLAG_OK
    assert (
        flag_backtest_window(catalog, "openai/gpt-4o-mini", date(2023, 10, 30))
        == FLAG_WINDOW_BEFORE_CUTOFF
    )
    assert flag_backtest_window(catalog, "missing/model", date(2026, 1, 2)) == FLAG_NOT_DOCUMENTED
    assert flag_backtest_window(catalog, "ollama/qwen2.5:7b", date(2024, 1, 1)) == FLAG_NOT_DOCUMENTED
    assert (
        flag_backtest_window(catalog, "ollama/llama3.1:8b", date(2023, 12, 30))
        == FLAG_WINDOW_BEFORE_CUTOFF
    )
    assert flag_backtest_window(catalog, "ollama/llama3.1:8b", date(2023, 12, 31)) == FLAG_OK
    assert backtest_cutoff_flag(None, date(2026, 1, 2)) == FLAG_NOT_DOCUMENTED
    assert (
        flag_backtest_window(catalog, "qwen/qwen3-32b", date(2025, 1, 1))
        == FLAG_WINDOW_BEFORE_CUTOFF
    )


@settings(max_examples=25, deadline=None)
@given(
    st.integers(min_value=0, max_value=2_000_000),
    st.integers(min_value=0, max_value=200_000),
    st.decimals(min_value=0, max_value=100, places=4, allow_nan=False, allow_infinity=False),
    st.decimals(min_value=0, max_value=100, places=4, allow_nan=False, allow_infinity=False),
)
def test_priced_cost_matches_the_table_and_is_not_negative(tokens_in, tokens_out, price_in, price_out) -> None:
    amount = price_call(tokens_in, tokens_out, price_in, price_out)
    expected = (
        (Decimal(tokens_in) * price_in + Decimal(tokens_out) * price_out) / Decimal(1_000_000)
    ).quantize(Decimal("0.00000001"))
    assert amount == expected
    assert amount >= 0
    if tokens_in == 0 and tokens_out == 0:
        assert amount == 0


@settings(max_examples=25, deadline=None)
@given(
    st.none() | st.decimals(min_value=0, max_value=20, places=4, allow_nan=False, allow_infinity=False),
    st.none() | st.decimals(min_value=0, max_value=20, places=4, allow_nan=False, allow_infinity=False),
)
def test_missing_cost_stays_unknown(reported, priced) -> None:
    amount, status = resolve_cost(reported, priced)
    if reported is not None:
        assert status == "reported"
        assert amount == reported
    elif priced is not None:
        assert status == "priced"
        assert amount == priced
    else:
        assert amount is None
        assert status == "unknown"


def test_ollama_slash_id_is_local_priced_at_zero_and_sends_the_seed() -> None:
    local = Script([_ok(provider="ollama")])
    client, _tracer = _client("ollama/qwen2.5:7b", local, keys={})
    result = client.generate_structured(
        system="You are a desk agent.",
        user="Return JSON.",
        schema=Answer,
        prompt_name="propose",
        prompt_version="v1",
        context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
        seed=7,
    )
    assert local.calls[0].url == "http://127.0.0.1:11434/v1/chat/completions"
    assert local.calls[0].body["model"] == "qwen2.5:7b"
    assert local.calls[0].body["seed"] == 7
    assert "provider" not in local.calls[0].body
    assert "Authorization" not in local.calls[0].headers
    assert result.cost_status == "priced"
    assert result.cost_usd == Decimal("0.00000000")
    assert result.model_version == "not_documented"

    tagged = Script([_ok(provider="ollama")])
    client, _tracer = _client("ollama/llama3.1:8b", tagged, keys={})
    result = _call(client)
    assert tagged.calls[0].body["model"] == "llama3.1:8b"
    assert result.cost_status == "priced"
    assert result.cost_usd == Decimal("0.00000000")
    assert result.model_version == "2023-12-31"


def test_ollama_url_comes_from_settings_and_a_remote_host_is_refused(monkeypatch) -> None:
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    script = Script([_ok(provider="ollama")])
    client = LeagueLLMClient(
        "ollama:llama3.1",
        transport=script,
        budget=60_000,
        keys={},
        sleep=lambda _seconds: None,
        monotonic=_clock(),
        tracer=RecordingTracer(),
    )
    _call(client)
    assert script.calls[0].url == "http://127.0.0.1:11434/v1/chat/completions"

    loopback = Script([_ok(provider="ollama")])
    client, _tracer = _client("ollama/qwen2.5:7b", loopback, keys={}, ollama_base_url="http://[::1]:11434")
    _call(client)
    assert loopback.calls[0].url == "http://[::1]:11434/v1/chat/completions"

    remote = Script([_ok(provider="ollama")])
    client, _tracer = _client(
        "ollama/qwen2.5:7b",
        remote,
        keys={},
        ollama_base_url="http://10.1.2.3:11434",
    )
    with pytest.raises(LeagueLLMError, match="localhost"):
        _call(client)
    assert remote.calls == []

    monkeypatch.setenv("OLLAMA_BASE_URL", "https://ollama.example")
    client = LeagueLLMClient(
        "ollama/llama3.1:8b",
        transport=remote,
        budget=60_000,
        keys={},
        sleep=lambda _seconds: None,
        monotonic=_clock(),
        tracer=RecordingTracer(),
    )
    with pytest.raises(LeagueLLMError, match="localhost"):
        _call(client)
    assert remote.calls == []


def test_ollama_allows_a_slow_response_and_cloud_keeps_its_timeout(monkeypatch) -> None:
    monkeypatch.delenv("LEAGUE_OLLAMA_TIMEOUT_SECONDS", raising=False)

    def slow(outbound):
        if outbound.timeout < 100:
            raise TimeoutError("slow")
        return _ok(provider="ollama")

    local = LeagueLLMClient(
        "ollama/qwen2.5:7b",
        transport=slow,
        budget=60_000,
        keys={},
        sleep=lambda _seconds: None,
        monotonic=_clock(),
        tracer=RecordingTracer(),
        ollama_base_url="http://127.0.0.1:11434",
    )
    result = _call(local)
    assert result.data.action == "hold"
    assert local._timeout == 240

    cloud = LeagueLLMClient(
        "openai/gpt-4o-mini",
        transport=slow,
        budget=60_000,
        keys={"openrouter": _SECRET},
        sleep=lambda _seconds: None,
        monotonic=_clock(),
        tracer=RecordingTracer(),
    )
    with pytest.raises(LeagueLLMError, match="timeout"):
        _call(cloud)
    assert cloud._timeout == 30


def test_cloud_pins_send_the_order_schema_and_record_the_seed() -> None:
    """OpenRouter chat completions: response_format.type json_schema.

    https://openrouter.ai/docs/guides/features/structured-outputs
    The pinned endpoint lists seed, so the body carries it and the result records that.
    """
    pins = (
        ("openai/gpt-4o-mini", ["openai"], []),
        ("mistralai/mistral-small-24b-instruct-2501", ["deepinfra/fp8"], ["fp8"]),
    )
    for model, order, quant in pins:
        script = Script([_ok(content=_proposal_body(10))])
        client, tracer = _client(model, script)
        result = client.generate_structured(
            system="You are a desk agent.",
            user="Return JSON.",
            schema=ProposalBatch,
            prompt_name="propose",
            prompt_version="v1",
            context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
            seed=11,
        )
        body = script.calls[0].body
        sent = body["response_format"]
        assert sent["type"] == "json_schema"
        assert sent["json_schema"]["name"] == "ProposalBatch"
        assert sent["json_schema"]["strict"] is True
        assert sent["json_schema"]["schema"] == order_proposal_schema()
        assert body["provider"]["order"] == order
        assert body["provider"]["allow_fallbacks"] is False
        assert body["provider"]["require_parameters"] is True
        if quant:
            assert body["provider"]["quantizations"] == quant
        else:
            assert "quantizations" not in body["provider"]
        assert body["seed"] == 11
        assert result.seed_sent is True
        assert tracer.spans[0]["seed_sent"] is True


def test_a_pin_that_does_not_honour_seed_does_not_receive_one() -> None:
    catalog = load_price_catalog()
    row = replace(catalog.get("google/gemma-3-12b-it"), seed_honored=False)
    script = Script([_ok(content=_proposal_body(10))])
    client, tracer = _client(
        "google/gemma-3-12b-it",
        script,
        catalog=PriceCatalog((row,)),
    )
    result = client.generate_structured(
        system="You are a desk agent.",
        user="Return JSON.",
        schema=ProposalBatch,
        prompt_name="propose",
        prompt_version="v1",
        context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
        seed=11,
    )
    assert "seed" not in script.calls[0].body
    assert result.seed_sent is False
    assert tracer.spans[0]["seed_sent"] is False


def test_run_cap_refuses_the_call_and_unknown_keeps_the_listed_max() -> None:
    row = load_price_catalog().get("google/gemma-3-12b-it")
    ceiling = listed_max_usd(row)
    assert ceiling > 0

    blocked = Script([_ok()])
    spend = RunSpend(ceiling - Decimal("0.00000001"))
    client, _tracer = _client("google/gemma-3-12b-it", blocked, run_spend=spend)
    with pytest.raises(RunCostCap):
        _call(client)
    assert blocked.calls == []
    assert spend.stopped is True
    assert spend.spent == Decimal("0")

    one = Script([_ok(cost=Decimal("0.00000001"))])
    spend = RunSpend(ceiling)
    client, _tracer = _client("google/gemma-3-12b-it", one, run_spend=spend)
    _call(client)
    assert len(one.calls) == 1
    assert spend.spent == Decimal("0.00000001")
    again = Script([_ok()])
    client, _tracer = _client("google/gemma-3-12b-it", again, run_spend=spend)
    with pytest.raises(RunCostCap):
        _call(client)
    assert again.calls == []

    timed_out = Script([TimeoutError()])
    spend = RunSpend(ceiling)
    client, _tracer = _client("google/gemma-3-12b-it", timed_out, run_spend=spend, max_retries=0)
    with pytest.raises(LeagueLLMError) as caught:
        _call(client)
    assert caught.value.error_type == "provider"
    assert len(timed_out.calls) == 1
    assert spend.spent == ceiling
    follow = Script([_ok()])
    client, _tracer = _client("google/gemma-3-12b-it", follow, run_spend=spend)
    with pytest.raises(RunCostCap):
        _call(client)
    assert follow.calls == []

    unpriced = Script([_ok(), _ok()])
    spend = RunSpend(Decimal("0.50"))
    client, _tracer = _client("openai/not-a-roster-model", unpriced, run_spend=spend)
    result = _call(client)
    assert result.cost_status == "unknown"
    assert spend.spent == Decimal("0.50")
    with pytest.raises(RunCostCap):
        _call(client)
    assert len(unpriced.calls) == 1


@settings(max_examples=25, deadline=None)
@given(
    st.integers(min_value=1, max_value=8192),
    st.decimals(min_value=Decimal("0.01"), max_value=Decimal("0.30"), places=4, allow_nan=False, allow_infinity=False),
    st.decimals(min_value=Decimal("0.01"), max_value=Decimal("1.20"), places=4, allow_nan=False, allow_infinity=False),
    st.decimals(min_value=Decimal("0"), max_value=Decimal("0.50"), places=8, allow_nan=False, allow_infinity=False),
)
def test_unknown_cost_is_the_listed_max_and_never_zero(max_tokens, price_in, price_out, actual) -> None:
    from app.league.llm_prices import ModelPrice

    row = ModelPrice(
        model_id="example/model",
        input_usd_per_mtok=price_in,
        output_usd_per_mtok=price_out,
        training_cutoff=date(2024, 1, 1),
        cutoff_source="test",
        max_tokens=max_tokens,
        provider_order=("pin",),
        allow_fallbacks=False,
        quantizations=(),
        price_source="test",
        as_of=date(2026, 11, 30),
    )
    reserve = listed_max_usd(row)
    assert reserve > 0
    spend = RunSpend(reserve)
    spend.authorize(reserve)
    spend.settle(reserve, None, "unknown")
    assert spend.spent == reserve
    with pytest.raises(RunCostCap):
        spend.authorize(reserve)
    known = RunSpend(reserve + actual)
    known.authorize(reserve)
    known.settle(reserve, actual, "priced")
    assert known.spent == actual


_PREFIX = '{"graph_path": []'


def _raise(script: Script) -> LeagueLLMError:
    client, _tracer = _client("openai/gpt-4o-mini", script)
    with pytest.raises(LeagueLLMError) as caught:
        _call(client)
    assert len(script.calls) == 1
    return caught.value


def test_json_prefix_plus_whitespace_is_decoder_runaway() -> None:
    script = Script([HTTPResult(200, _payload(content=_PREFIX + "\n" * 200, finish_reason="length", tokens_out=1173))])
    error = _raise(script)
    assert error.error_type == "decoder_runaway"
    assert error.tokens_out == 1173
    assert error.finish_reason == "length"
    assert error.retryable is False


def test_a_short_whitespace_tail_stays_malformed_json() -> None:
    script = Script([HTTPResult(200, _payload(content=_PREFIX + "\n" * 199, finish_reason="length", tokens_out=40))])
    error = _raise(script)
    assert error.error_type == "malformed"


def test_closed_json_with_trailing_whitespace_parses() -> None:
    script = Script([HTTPResult(200, _payload(content='{"action":"hold"}' + "\n" * 200, finish_reason="stop"))])
    client, _tracer = _client("openai/gpt-4o-mini", script)
    result = _call(client)
    assert result.data.action == "hold"
    assert len(script.calls) == 1


def test_length_finish_with_a_whitespace_tail_is_decoder_runaway() -> None:
    content = "not-json" + "\n" * 200
    script = Script([HTTPResult(200, _payload(content=content, finish_reason="length", tokens_out=2048))])
    error = _raise(script)
    assert error.error_type == "decoder_runaway"
    assert error.tokens_out == 2048
    assert error.finish_reason == "length"


def test_whitespace_tail_with_another_finish_reason_stays_malformed() -> None:
    content = "not-json" + "\n" * 200
    script = Script([HTTPResult(200, _payload(content=content, finish_reason="stop", tokens_out=30))])
    error = _raise(script)
    assert error.error_type == "malformed"


def test_cloud_cycle_caps_output_and_the_hold_uses_that_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEAGUE_CYCLE_MAX_TOKENS", "600")
    payload = _payload()
    payload["usage"] = {"prompt_tokens": "nope"}
    script = Script([HTTPResult(200, payload)])
    spend = RunSpend(Decimal("0.50"))
    client, _tracer = _client("openai/gpt-4o-mini", script, run_spend=spend)
    with pytest.raises(LeagueLLMError) as caught:
        client.generate_structured(
            system="You are a desk agent.",
            user="Return JSON.",
            schema=Answer,
            prompt_name="propose",
            prompt_version="v1",
            context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
            cycle_call=True,
        )
    assert caught.value.error_type == "provider"
    assert script.calls[0].body["max_tokens"] == 600
    assert spend.spent == price_call(600, 600, Decimal("0.15"), Decimal("0.60"))

    monkeypatch.setenv("LEAGUE_CYCLE_MAX_TOKENS", "5000")
    again = Script([HTTPResult(200, payload)])
    higher = RunSpend(Decimal("0.50"))
    client, _tracer = _client("openai/gpt-4o-mini", again, run_spend=higher)
    with pytest.raises(LeagueLLMError):
        client.generate_structured(
            system="You are a desk agent.",
            user="Return JSON.",
            schema=Answer,
            prompt_name="propose",
            prompt_version="v1",
            context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
            cycle_call=True,
        )
    assert again.calls[0].body["max_tokens"] == 1024
    assert higher.spent == price_call(1024, 1024, Decimal("0.15"), Decimal("0.60"))


def test_an_ollama_cycle_keeps_the_catalog_output_cap() -> None:
    script = Script([_ok(provider="ollama")])
    client, _tracer = _client("ollama/qwen2.5:7b", script, keys={})
    _call_direct = client.generate_structured(
        system="You are a desk agent.",
        user="Return JSON.",
        schema=Answer,
        prompt_name="propose",
        prompt_version="v1",
        context={"cycle_id": "cycle-1", "agent_id": "agent-1", "tokens_used": 0},
        cycle_call=True,
    )
    assert _call_direct.data.action == "hold"
    assert script.calls[0].body["max_tokens"] == 1024


@pytest.mark.skipif(os.environ.get("LEAGUE_LLM_SMOKE") != "1", reason="set LEAGUE_LLM_SMOKE=1 to call OpenRouter")
def test_live_smoke_one_structured_call() -> None:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        pytest.skip("OPENROUTER_API_KEY is not set")
    client = LeagueLLMClient(
        "openai/gpt-4o-mini",
        keys={"openrouter": key},
        budget=60_000,
    )
    result = client.generate_structured(
        system="Reply with JSON only.",
        user="Set action to hold.",
        schema=Answer,
        prompt_name="smoke",
        prompt_version="v1",
        context={"cycle_id": "smoke", "agent_id": "smoke", "tokens_used": 0},
    )
    assert result.data.action
    assert result.cost_status in {"reported", "priced"}
    assert result.served_provider
    assert result.max_tokens == 1024
