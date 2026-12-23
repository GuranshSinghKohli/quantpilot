"""Comparable lab metrics (migration 0011): shared-rules validity, action_validity,
grounding_reject_rate, and the eval-v3 numbers reproduced from fixture counts.

No model, Massive, or Neo4j call. Database tests use quantpilot_test only.
"""

from __future__ import annotations

import importlib.util
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import insert, text

from alembic import command
from app.league.cycle import GROUNDING_ONLY_REJECTS, RejectReason
from app.league.lab_metrics import (
    CAVEATS,
    GROUNDED_ONLY_METRICS,
    HEADLINE,
    METRICS,
    block_bootstrap,
    load_twin_days,
    pair_days,
    rate,
    render_summary,
)
from app.league.models import AgentCycle
from tests.unit.league.test_cycle import WHEN, Script, _bars, _desk, _proposal, _result, _session
from tests.unit.league.test_fills import league_session
from tests.unit.league.test_league_migration import _config, _engine, _restored_schema, _url
from tests.unit.league.test_week3_eval import _cycle, _lab_agent, _slot, _twin, _twin_day

_ = league_session
_NY = ZoneInfo("America/New_York")
VERSIONS = Path(__file__).resolve().parents[3] / "alembic_league" / "versions"

SHARED_REJECTS = frozenset(
    {
        "malformed_json",
        "bad_action",
        "bad_size",
        "bad_confidence",
        "summary_too_long",
        "news_not_provided",
        "news_flagged_injection",
        "news_after_game_time",
        "news_older_than_72h",
        "news_older_than_24h",
        "ticker_not_in_universe",
        "ticker_excluded",
        "ticker_outside_interest",
        "ticker_ambiguous",
        "sell_not_held",
        "momentum_20d_negative",
        "contrarian_drop_under_5pct",
        "value_tilt_20d_above_25pct",
        "return_unavailable",
    }
)
ENGINE_REJECTS = frozenset({"decoder_runaway", "output_truncated", "graph_unavailable", "price_unavailable"})


def _migration(name: str):
    path = VERSIONS / name
    spec = importlib.util.spec_from_file_location(f"league_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# --- The grounding-only list ------------------------------------------------------


def test_migration_0011_copy_of_the_grounding_only_codes_equals_the_constant() -> None:
    module = _migration("0011_lab_view_shared_validity.py")
    assert set(module.GROUNDING_ONLY) == set(GROUNDING_ONLY_REJECTS)
    assert len(module.GROUNDING_ONLY) == len(GROUNDING_ONLY_REJECTS)


def test_every_reject_code_is_exactly_one_of_shared_grounding_only_or_engine() -> None:
    every = {item.value for item in RejectReason}
    groups = (SHARED_REJECTS, frozenset(GROUNDING_ONLY_REJECTS), ENGINE_REJECTS)
    assert set().union(*groups) == every
    for index, left in enumerate(groups):
        for right in groups[index + 1 :]:
            assert not left & right
    assert "ticker_ambiguous" not in GROUNDING_ONLY_REJECTS
    assert "sell_not_held" not in GROUNDING_ONLY_REJECTS


# --- Same proposal, same validity on both arms -----------------------------------


def test_the_same_proposals_score_the_same_validity_on_both_arms() -> None:
    with _session() as (session, _factory, bag):
        built = _desk(session, bag, grounding=True, name="cmp-grounded")
        other, other_book = _twin(session, bag, built, grounding=False, name="cmp-ungrounded")
        for ticker in ("QQA", "QQC"):
            _bars(session, ticker)
            bag["tickers"].append(ticker)
        session.commit()
        # QQC is not in the news (root QQB, affected QQA) and the path is empty:
        # only the grounded validator rejects it (path_empty). Selling QQA that
        # neither book holds fails the shared sell/held check on both arms.
        news = (built["news_id"],)
        batch = [_proposal("QQC", news=news, path=[]), _proposal("QQA", news=news, action="sell")]
        rows = {}
        for agent, book in ((built["agent"], built["portfolio"]), (other, other_book)):
            script = Script([_result(batch), _result([])])
            rows[agent.name] = _slot(
                session, built, agent, book, script, game_time=WHEN, key="2026-11-20/15:30"
            )
        grounded, ungrounded = rows["cmp-grounded"], rows["cmp-ungrounded"]
        assert sorted(item["reason"] for item in grounded.first_attempt_rejects) == ["path_empty", "sell_not_held"]
        assert [item["reason"] for item in ungrounded.first_attempt_rejects] == ["sell_not_held"]
        days = {
            row.agent_name: row
            for row in load_twin_days(session, built["agent"].experiment_id)
            if row.agent_name in rows
        }
        g, u = days["cmp-grounded"], days["cmp-ungrounded"]
        assert (g.proposals1, g.passed1, g.grounding1) == (2, 0, 1)
        assert (u.proposals1, u.passed1, u.grounding1) == (2, 1, 0)
        assert rate([g], "validity") == rate([u], "validity") == Decimal("0.5")
        assert rate([g], "action_validity") == rate([u], "action_validity") == Decimal("0.5")
        assert rate([g], "validity_arm_rules") == Decimal(0)
        assert rate([u], "validity_arm_rules") == Decimal("0.5")
        assert rate([g], "grounding_reject_rate") == Decimal("0.5")
        assert rate([u], "grounding_reject_rate") is None


# --- Holds are out of action_validity --------------------------------------------


def _hold_mix(agent, day: str, *, grounding_reject: bool):
    reject = "path_empty" if grounding_reject else "sell_not_held"
    return [
        _cycle(
            agent,
            f"{day}/10:00",
            shadow_results=[
                {"attempt": 1, "ticker": "QQA", "status": "linked", "reason": ""},
                {"attempt": 1, "ticker": "QQB", "status": "linked", "reason": ""},
                {"attempt": 1, "ticker": "QQC", "status": "unlinked", "reason": ""},
            ],
            first_attempt_rejects=[{"ticker": "QQC", "reason": reject, "detail": ""}],
            attempts_raw=[{"attempt": 1, "output": "", "normalized": [], "actions": ["hold", "buy", "buy"]}],
            attempts=2,
        ),
        _cycle(agent, f"{day}/11:15", is_hold=True,
               attempts_raw=[{"attempt": 1, "output": "", "normalized": [], "actions": []}]),
        _cycle(agent, f"{day}/12:30", attempts=2,
               first_attempt_rejects=[{"ticker": "", "reason": "malformed_json", "detail": ""}]),
    ]


def test_holds_are_excluded_from_action_validity_and_counted_in_hold_rate(league_session) -> None:
    session, seed, _engine_ = league_session
    grounded, _ = _lab_agent(session, seed, name="hold-g", grounded=True, experiment="lab-holds")
    ungrounded, _ = _lab_agent(session, seed, name="hold-u", grounded=False, experiment="lab-holds")
    session.add_all(_hold_mix(grounded, "2026-11-20", grounding_reject=True))
    session.add_all(_hold_mix(ungrounded, "2026-11-20", grounding_reject=False))
    session.flush()
    rows = {row.agent_name: row for row in load_twin_days(session, "lab-holds")}
    g, u = rows["hold-g"], rows["hold-u"]
    # 3 + 1 (empty list) + 1 (malformed) units; 2 holds; 3 non-hold units.
    assert (g.proposals1, g.holds1, g.action_units1) == (5, 2, 3)
    assert (g.passed1, g.grounding1, g.action_passed1) == (3, 1, 2)
    assert rate([g], "validity") == Decimal(4) / Decimal(5)
    assert rate([g], "validity_arm_rules") == Decimal(3) / Decimal(5)
    assert rate([g], "action_validity") == Decimal(2) / Decimal(3)
    assert rate([g], "hold_rate") == Decimal(2) / Decimal(5)
    assert rate([g], "grounding_reject_rate") == Decimal(1) / Decimal(5)
    assert rate([g], "unsupported_claim_rate") == Decimal(1) / Decimal(3)
    # The ungrounded twin's QQC fails a shared check instead: lower validity, same holds.
    assert (u.proposals1, u.holds1, u.action_units1, u.action_passed1) == (5, 2, 3, 1)
    assert rate([u], "validity") == Decimal(3) / Decimal(5)
    assert rate([u], "action_validity") == Decimal(1) / Decimal(3)
    assert rate([u], "grounding_reject_rate") is None


def test_more_holds_move_hold_rate_and_validity_but_not_action_validity() -> None:
    day = date(2026, 11, 20)
    base = dict(proposals1=10, passed1=6, grounding1=2, holds1=2, action_units1=8, action_passed1=6)
    more = dict(proposals1=20, passed1=16, grounding1=2, holds1=12, action_units1=8, action_passed1=6)
    one, two = _twin_day(day, True, **base), _twin_day(day, True, **more)
    assert rate([one], "action_validity") == rate([two], "action_validity") == Decimal("0.75")
    assert rate([one], "validity") != rate([two], "validity")
    assert rate([one], "hold_rate") != rate([two], "hold_rate")


def test_grounding_reject_rate_is_never_paired_and_headline_lists_the_paired_metrics() -> None:
    assert HEADLINE == (
        "validity", "action_validity", "hold_rate", "unsupported_claim_rate", "action_unsupported_claim_rate",
        "state_hallucination", "action_state_hallucination", "format_error",
        "sell_state_hallucination", "sell_share",
    )
    assert not GROUNDED_ONLY_METRICS & set(HEADLINE)
    assert {"validity_arm_rules", "grounding_reject_rate", "action_validity"} <= set(METRICS)
    day = date(2026, 11, 20)
    blocks = pair_days([_twin_day(day, True, proposals1=2, grounding1=1), _twin_day(day, False, proposals1=2)])
    with pytest.raises(ValueError, match="not paired"):
        block_bootstrap(blocks, "grounding_reject_rate")
    mixed = [_twin_day(day, True, proposals1=2, grounding1=1), _twin_day(day, False, proposals1=2)]
    assert rate(mixed, "grounding_reject_rate") is None


# --- eval-v3 numbers reproduced from fixture counts --------------------------------

# Attempt-1 counts read from dev eval-v3 (read-only) on 2026-12-19: units, holds
# (of which empty lists), and rejects by reason. No market data.
EVAL_V3 = {
    ("openai/gpt-4o-mini", True): (1238, 690, 0, {
        "news_not_provided": 118, "path_empty": 106, "path_not_at_ticker": 48,
        "contrarian_drop_under_5pct": 48, "path_bad_type": 32, "path_edge_missing": 20,
        "path_not_at_news": 12, "sell_not_held": 9, "momentum_20d_negative": 4,
        "news_older_than_24h": 2}),
    ("openai/gpt-4o-mini", False): (1232, 312, 1, {
        "contrarian_drop_under_5pct": 106, "news_not_provided": 39, "sell_not_held": 38,
        "momentum_20d_negative": 3, "news_older_than_24h": 1}),
    ("mistralai/mistral-small-24b-instruct-2501", True): (829, 0, 0, {
        "news_not_provided": 273, "contrarian_drop_under_5pct": 77, "path_empty": 30,
        "momentum_20d_negative": 26, "sell_not_held": 24, "path_not_at_ticker": 22,
        "path_not_at_news": 6, "path_edge_missing": 3, "malformed_json": 3, "path_bad_type": 2,
        "path_revisits": 1, "ticker_not_in_universe": 1}),
    ("mistralai/mistral-small-24b-instruct-2501", False): (704, 0, 0, {
        "news_not_provided": 225, "contrarian_drop_under_5pct": 69, "sell_not_held": 26,
        "momentum_20d_negative": 10, "news_older_than_24h": 1, "malformed_json": 1}),
}


def _one_unit(agent, index: int, *, action: str | None, reject: str | None) -> dict:
    """One single-unit cycle: a proposal (hold/buy), an empty list (action None), or malformed."""
    started = datetime(2026, 11, 20, 10, 0, tzinfo=_NY) + timedelta(seconds=index)
    row = dict(
        agent_id=agent.id,
        trigger="scheduled",
        slot_key=f"2026-11-20/fx{index}",
        started_at=started,
        status="completed",
        run_mode="replay_t1",
        prompt_version="p",
        attempts=1,
        experiment_id=agent.experiment_id,
        shadow_results=[],
        first_attempt_rejects=[],
        attempts_raw=[{"attempt": 1, "output": "", "normalized": [], "actions": []}],
        cost_status="unknown",
    )
    if reject == "malformed_json":
        row["attempts_raw"] = [{"attempt": 1, "output": "", "normalized": []}]
        row["first_attempt_rejects"] = [{"ticker": "", "reason": reject, "detail": ""}]
        return row
    if action is None:
        row["is_hold"] = True
        return row
    row["shadow_results"] = [{"attempt": 1, "ticker": "QQA", "status": "linked", "reason": ""}]
    row["attempts_raw"] = [{"attempt": 1, "output": "", "normalized": [], "actions": [action]}]
    if reject:
        row["first_attempt_rejects"] = [{"ticker": "QQA", "reason": reject, "detail": ""}]
    return row


def test_eval_v3_rates_are_reproduced_from_fixture_counts(league_session) -> None:
    session, seed, _engine_ = league_session
    agents = {}
    rows: list[dict] = []
    for (model, grounded), (units, holds, empty, rejects) in EVAL_V3.items():
        name = f"fx-{model.split('/')[0]}-{'g' if grounded else 'u'}"
        agent, _ = _lab_agent(session, seed, name=name, grounded=grounded, experiment="lab-eval-v3-fx", model=model)
        agents[(model, grounded)] = agent
        made = 0
        for reason, count in rejects.items():
            for _n in range(count):
                rows.append(_one_unit(agent, len(rows), action="buy", reject=reason))
                made += 1
        for _n in range(holds - empty):
            rows.append(_one_unit(agent, len(rows), action="hold", reject=None))
        for _n in range(empty):
            rows.append(_one_unit(agent, len(rows), action=None, reject=None))
        made += holds
        for _n in range(units - made):
            rows.append(_one_unit(agent, len(rows), action="buy", reject=None))
    session.execute(insert(AgentCycle), rows)
    session.flush()
    days = load_twin_days(session, "lab-eval-v3-fx")
    by = {
        key: [row for row in days if row.agent_name == agent.name] for key, agent in agents.items()
    }

    def r(key, metric):
        value = rate(by[key], metric)
        return None if value is None else round(float(value), 4)

    gpt, mistral = "openai/gpt-4o-mini", "mistralai/mistral-small-24b-instruct-2501"
    assert sum(row.proposals1 for row in by[(gpt, True)]) == 1238
    # Old (arm-rules) validity: the published eval-v3 per-model numbers.
    assert (r((gpt, True), "validity_arm_rules"), r((gpt, False), "validity_arm_rules")) == (0.6777, 0.8482)
    assert (r((mistral, True), "validity_arm_rules"), r((mistral, False), "validity_arm_rules")) == (0.4355, 0.5284)
    # Shared rules: 0.8538 vs 0.8482 and 0.5127 vs 0.5284.
    assert (r((gpt, True), "validity"), r((gpt, False), "validity")) == (0.8538, 0.8482)
    assert (r((mistral, True), "validity"), r((mistral, False), "validity")) == (0.5127, 0.5284)
    # Non-hold: 0.670 vs 0.797.
    assert (round(r((gpt, True), "action_validity"), 3), round(r((gpt, False), "action_validity"), 3)) == (0.670, 0.797)
    assert r((mistral, True), "action_validity") == 0.5127
    assert (r((gpt, True), "grounding_reject_rate"), r((mistral, True), "grounding_reject_rate")) == (0.1761, 0.0772)
    assert r((gpt, False), "grounding_reject_rate") is None
    assert (r((gpt, True), "hold_rate"), r((gpt, False), "hold_rate")) == (0.5574, 0.2532)
    summary = render_summary(days, "lab-eval-v3-fx", resamples=50, seed=1)
    assert f"  {gpt} grounded n=1238 n_action=548 0.8538 0.6777 0.1761 0.6697" in summary
    assert f"  {gpt} ungrounded n=1232 n_action=920 0.8482 0.8482 n/a 0.7967" in summary
    assert f"  {mistral} grounded n=829 n_action=829 0.5127 0.4355 0.0772 0.5127" in summary


def test_summary_prints_definitions_paired_metrics_and_the_returns_leak_caveat() -> None:
    day = date(2026, 11, 20)
    rows = [
        _twin_day(day, True, proposals1=4, passed1=2, grounding1=1, holds1=1, action_units1=3, action_passed1=2),
        _twin_day(day, False, proposals1=4, passed1=3, holds1=1, action_units1=3, action_passed1=2),
    ]
    out = render_summary(rows, "eval-v3", resamples=50, seed=1)
    assert "  validity = units passing shared checks / units (grounding-only rejects count as pass)" in out
    assert "state_hallucination = sell_not_held / units (holds in)" in out
    for metric in HEADLINE:
        assert f"    {metric} diff=" in out
    assert "    grounding_reject_rate diff=" not in out
    assert "    validity diff=0.0000" in out
    assert any("Returns leak" in caveat for caveat in CAVEATS)
    assert "Returns leak: experiments run before the shown-paths prompt" in out


# --- Migration 0011 ---------------------------------------------------------------


def test_0011_downgrade_restores_the_0010_view_and_upgrade_returns() -> None:
    url = _url()
    engine = _engine(url)
    cfg = _config(url)

    def columns() -> set[str]:
        with engine.connect() as conn:
            return set(
                conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'league' AND table_name = 'lab_twin_days'"
                    )
                ).scalars()
            )

    new = {"grounding1", "action_units1", "action_passed1"}
    with _restored_schema(engine, cfg):
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "0011")
        assert new <= columns()
        before = columns()
        command.downgrade(cfg, "0010")
        after = columns()
        assert not new & after
        assert after == before - new
        with engine.connect() as conn:
            definition = conn.execute(text("SELECT pg_get_viewdef('league.lab_twin_days'::regclass)")).scalar()
            assert "output_truncated" in definition
            assert conn.execute(text("SELECT to_regclass('league.bars')")).scalar() is not None
        command.upgrade(cfg, "head")
        assert new <= columns()
    engine.dispose()
