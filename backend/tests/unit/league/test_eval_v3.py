"""eval-v3 prep: Mistral pin and lane, at most 3 proposals, rate_limit per model in the day report.

Every model call is a fake transport or a scripted client. Database tests use quantpilot_test.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given, settings as hyp_settings
from hypothesis import strategies as st

from app.league.arena_day import AgentLine, _rate_limit_lines, render_day_report
from app.league.config import LeagueSettings
from app.league.cycle import (
    GROUNDED_SYSTEM,
    OUTPUT_SCHEMA_VERSION,
    TEMPERATURE,
    UNGROUNDED_SYSTEM,
    USER_TEMPLATE,
    ProposalBatch,
    prompt_hash,
)
from app.league.llm import MAX_PROPOSALS, HTTPResult, LeagueLLMError, order_proposal_schema
from app.league.llm_prices import load_price_catalog
from app.league.replay_t1 import ModelLanes, ReplayReport, model_limits
from tests.unit.league.test_cycle import WHEN, Script, _desk, _proposal, _result, _run, _session
from tests.unit.league.test_llm import Script as Transport
from tests.unit.league.test_llm import _client, _payload

_NY = ZoneInfo("America/New_York")
GPT = "openai/gpt-4o-mini"
MISTRAL = "mistralai/mistral-small-24b-instruct-2501"


def _item(index: int) -> dict:
    return {
        "ticker": f"Q{index}",
        "action": "buy",
        "size_pct_of_equity": 5,
        "summary": "note",
        "news_ids": ["n1"],
        "graph_path": [],
        "confidence": 0.5,
    }


def _batch_reply(count: int) -> HTTPResult:
    body = json.dumps({"proposals": [_item(index) for index in range(count)]})
    return HTTPResult(200, _payload(provider="DeepInfra", content=body, tokens_out=200))


def _propose(client):
    return client.generate_structured(
        system=UNGROUNDED_SYSTEM,
        user="Return JSON.",
        schema=ProposalBatch,
        prompt_name="propose",
        prompt_version="v",
        context={"tokens_used": 0},
        cycle_call=True,
        seed=3,
    )


# --- 1. Mistral pin and lane -------------------------------------------------------


def test_mistral_stays_pinned_to_deepinfra_fp8_and_the_pin_is_strict() -> None:
    row = load_price_catalog().get(MISTRAL)
    assert row.provider_order == ("deepinfra/fp8",)
    assert row.quantizations == ("fp8",)
    assert row.training_cutoff == date(2023, 10, 1)
    assert row.as_of == date(2026, 12, 14)
    assert "no Mistral endpoint" in row.price_source
    script = Transport([_batch_reply(1)])
    client, _tracer = _client(MISTRAL, script)
    _propose(client)
    pin = script.calls[0].body["provider"]
    assert pin["order"] == ["deepinfra/fp8"]
    assert pin["allow_fallbacks"] is False
    assert pin["require_parameters"] is True
    assert script.calls[0].body["max_tokens"] == 1000


def test_mistral_runs_one_cycle_at_a_time_by_default(monkeypatch) -> None:
    monkeypatch.delenv("LEAGUE_MODEL_CONCURRENCY", raising=False)
    limits = model_limits(LeagueSettings().LEAGUE_MODEL_CONCURRENCY)
    assert limits[MISTRAL] == 1
    assert limits[GPT] == 4
    lanes = ModelLanes(limits)
    assert lanes.width(MISTRAL) == 1
    assert lanes.width(GPT) == 4


# --- 2. At most 3 proposals --------------------------------------------------------


def test_schema_and_both_prompts_cap_a_reply_at_three_proposals() -> None:
    assert MAX_PROPOSALS == 3
    assert order_proposal_schema()["properties"]["proposals"]["maxItems"] == 3
    for template in (GROUNDED_SYSTEM, UNGROUNDED_SYSTEM):
        assert "Return at most 3 proposals." in template
        assert template.count("at most 3 proposals") == 1
    grounded_rest = GROUNDED_SYSTEM.split("Return at most 3 proposals.")[1]
    ungrounded_rest = UNGROUNDED_SYSTEM.split("Return at most 3 proposals.")[1]
    assert grounded_rest == ungrounded_rest


def test_both_models_send_the_same_capped_schema() -> None:
    sent = []
    for model in (GPT, MISTRAL):
        script = Transport([_batch_reply(1)])
        client, _tracer = _client(model, script)
        _propose(client)
        sent.append(script.calls[0].body["response_format"])
    assert sent[0] == sent[1]
    assert sent[0]["json_schema"]["schema"]["properties"]["proposals"]["maxItems"] == 3


def test_prompt_version_moves_with_the_schema_version() -> None:
    assert OUTPUT_SCHEMA_VERSION == "order-proposal-v4"
    for template in (GROUNDED_SYSTEM, UNGROUNDED_SYSTEM):
        now = prompt_hash(template, USER_TEMPLATE, OUTPUT_SCHEMA_VERSION, TEMPERATURE)
        before = prompt_hash(template, USER_TEMPLATE, "order-proposal-v3", TEMPERATURE)
        assert now != before


@pytest.mark.parametrize("count,ok", [(0, True), (1, True), (3, True), (4, False), (7, False)])
def test_a_reply_over_three_proposals_is_malformed(count: int, ok: bool) -> None:
    script = Transport([_batch_reply(count)])
    client, _tracer = _client(MISTRAL, script)
    if ok:
        assert len(_propose(client).data.proposals) == count
        return
    with pytest.raises(LeagueLLMError) as caught:
        _propose(client)
    assert caught.value.error_type == "malformed"


@hyp_settings(max_examples=40, deadline=None)
@given(st.integers(min_value=0, max_value=12), st.sampled_from([GPT, MISTRAL]))
def test_a_model_reply_is_accepted_exactly_up_to_the_cap(count: int, model: str) -> None:
    script = Transport([_batch_reply(count)])
    client, _tracer = _client(model, script)
    if count <= MAX_PROPOSALS:
        assert len(_propose(client).data.proposals) == count
    else:
        with pytest.raises(LeagueLLMError) as caught:
            _propose(client)
        assert caught.value.error_type == "malformed"
        assert caught.value.tokens_out == 200


def test_both_attempts_carry_the_cap_for_either_twin() -> None:
    for grounded in (True, False):
        with _session() as (session, _factory, bag):
            built = _desk(session, bag, grounding=grounded)
            bad = LeagueLLMError("malformed", error_type="malformed", tokens_out=300, content='{"proposals": [1,2,3,4]}')
            path = [{"from": "QQB", "rel": "COMPETES_WITH", "to": "QQA"}] if grounded else None
            script = Script([bad, _result([_proposal(news=(built["news_id"],), path=path)])])
            cycle, _sent = _run(session, built, script)
            assert cycle.attempts == 2
            assert "Return at most 3 proposals." in script.calls[0]["system"]
            assert script.calls[1]["system"] == script.calls[0]["system"]


# --- 3. rate_limit per model in the day report ------------------------------------


def test_rate_limit_lines_sum_per_model() -> None:
    mistral_g = AgentLine(name="mg", grounding=True, style="momentum", risk_level="balanced", model=MISTRAL)
    mistral_g.rate_limit_retries, mistral_g.rate_limit_final = 9, 3
    mistral_g.called_tokens_in.extend([1, 2, 3, 4])
    mistral_u = AgentLine(name="mu", grounding=False, style="momentum", risk_level="balanced", model=MISTRAL)
    mistral_u.rate_limit_retries, mistral_u.rate_limit_final = 3, 1
    mistral_u.called_tokens_in.extend([1, 2])
    gpt = AgentLine(name="g", grounding=True, style="momentum", risk_level="balanced", model=GPT)
    gpt.called_tokens_in.extend([1])
    assert _rate_limit_lines([mistral_g, mistral_u, gpt]) == [
        f"  {MISTRAL} rate_limit_retries=12 rate_limit_final=4 called=6",
        f"  {GPT} rate_limit_retries=0 rate_limit_final=0 called=1",
    ]
    assert _rate_limit_lines([]) == []


def test_day_report_shows_rate_limit_retries_and_final_count_per_model() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=False)
        throttled = LeagueLLMError("429 after 4 tries", error_type="rate_limit", retryable=True)
        throttled.retries, throttled.rate_limit_retries = 3, 3
        cycle, _sent = _run(session, built, Script([throttled]), run_mode="replay_t1")
        assert cycle.error == "rate_limit"
        assert cycle.attempts == 1
        assert cycle.attempts_raw[0]["rate_limit_retries"] == 3
        report = render_day_report(
            session,
            [(built["agent"], built["portfolio"])],
            session_date=WHEN.astimezone(_NY).date(),
            opened=WHEN,
            closed=WHEN,
            replay=ReplayReport(session_date=WHEN.date(), minute_requests=0, on_demand_requests=0, close_calls=0, split_calls=0, cycles=1),
            wall_seconds=1,
            roster="cloud",
            dry_run=True,
            database="quantpilot_test",
        )
        lines = report.splitlines()
        header = lines.index(
            "rate_limit_by_model (429 retries; cycles that still ended rate_limit; cycles that called the model)"
        )
        assert lines[header + 1] == f"  {GPT} rate_limit_retries=3 rate_limit_final=1 called=1"
        assert header < lines.index("shadow_first_attempt")
        assert "transport_retries total=3 rate_limit=3" in report
