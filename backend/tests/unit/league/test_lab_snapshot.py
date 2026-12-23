"""Lab snapshot: the shared builder, the aggregates-only guard, the export script, and the API.

No model, Massive, or Neo4j call. Database tests use quantpilot_test only.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.db import get_db
from app.league.lab_metrics import (
    CAVEATS,
    CYCLE_OUTCOMES,
    HEADLINE,
    METRICS,
    OPERATOR_NOTES,
    block_bootstrap,
    cycle_outcomes,
    load_twin_days,
    pair_days,
    rate,
    render_summary,
    total,
)
from app.league.lab_snapshot import (
    DAILY_METRICS,
    MAX_STRING,
    SCHEMA,
    SnapshotError,
    assert_aggregates_only,
    build_snapshot,
    data_version,
    load_snapshot_inputs,
)
from tests.unit.league.test_fills import league_session
from tests.unit.league.test_week3_eval import _cycle, _lab_agent, _load_script, _twin_day

_ = league_session

ROOT = Path(__file__).resolve().parents[4]
COMMITTED = ROOT / "frontend" / "public" / "data" / "lab" / "eval-v3.json"
STAMP = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def _rows(days: int = 12) -> list:
    rows = []
    for offset in range(days):
        day = date(2026, 10, 16) + timedelta(days=offset)
        for model in ("m-a", "m-b"):
            rows.append(
                _twin_day(day, True, model=model, cycles=5, eligible=5, proposals1=6, passed1=4, grounding1=1,
                          holds1=3, action_units1=3, action_passed1=2, sell_not_held1=offset % 2,
                          sells1=1, nonholds1=3,
                          linked1=4, unlinked1=2, action_linked1=2, action_unlinked1=1,
                          equity_close=Decimal("1010.5")),
            )
            rows.append(
                _twin_day(day, False, model=model, cycles=5, eligible=4, infra=1, proposals1=6, passed1=5,
                          holds1=1, action_units1=5, action_passed1=4, sell_not_held1=1 + offset % 2,
                          sells1=2, nonholds1=5,
                          linked1=3, unlinked1=3, action_linked1=2, action_unlinked1=3,
                          equity_close=Decimal("990")),
            )
    return rows


def _versions() -> dict:
    return {"m-a-momentum-g": ["pg"], "m-a-momentum-u": ["pu"], "m-b-momentum-g": ["pg"], "m-b-momentum-u": ["pu"]}


def _outcomes() -> list[dict]:
    return [
        {"llm_model": "m-a", "grounding_enabled": True, "outcome": "ok", "infra_error": None, "cycles": 58},
        {"llm_model": "m-a", "grounding_enabled": True, "outcome": "format_error", "infra_error": None, "cycles": 2},
        {"llm_model": "m-a", "grounding_enabled": False, "outcome": "infra", "infra_error": "rate_limit", "cycles": 7},
        {"llm_model": "m-a", "grounding_enabled": False, "outcome": "infra", "infra_error": "timeout", "cycles": 5},
    ]


def _snapshot(rows=None, **kwargs) -> dict:
    return build_snapshot(
        _rows() if rows is None else rows,
        kwargs.pop("versions", _versions()),
        kwargs.pop("outcomes", _outcomes()),
        experiment_id="eval-test",
        starting_cash=Decimal("1000"),
        resamples=200,
        seed=7,
        generated_at=STAMP,
        git_hash="abc123",
        **kwargs,
    )


# --- builder reuses lab_metrics ------------------------------------------------


def test_paired_differences_are_block_bootstrap_results_for_every_scope_and_metric() -> None:
    rows = _rows()
    snap = _snapshot(rows)
    assert snap["schema"] == SCHEMA
    assert [scope["scope"] for scope in snap["paired"]] == ["all", "m-a", "m-b"]
    for scope in snap["paired"]:
        assert [item["metric"] for item in scope["metrics"]] == list(HEADLINE)
        blocks = pair_days(rows, scope["model"])
        assert scope["days"] == len(blocks) == 12
        assert scope["ci_meaningful"] is True
        for item in scope["metrics"]:
            found = block_bootstrap(blocks, item["metric"], resamples=200, seed=7)
            assert item["estimate"] == pytest.approx(found.estimate, abs=1e-6)
            assert item["ci_low"] == pytest.approx(found.low, abs=1e-6)
            assert item["ci_high"] == pytest.approx(found.high, abs=1e-6)
            assert item["excludes_zero"] == (found.low > 0 or found.high < 0)


def test_rates_meta_and_audit_come_from_rate_and_total() -> None:
    rows = _rows()
    snap = _snapshot(rows)
    meta = snap["meta"]
    assert meta["session_dates"] == {"first": "2026-10-16", "last": "2026-10-27", "count": 12}
    assert (meta["cycles"], meta["eligible"], meta["units"]) == (
        total(rows, "cycles"), total(rows, "eligible"), total(rows, "proposals1"))
    assert meta["excluded"] == {"no_news": 0, "infra": 24, "no_call": 0}
    assert meta["git_hash"] == "abc123" and meta["generated_at"] == "2026-12-20T12:00:00+00:00"
    assert meta["prompt_versions"] == ["pg", "pu"]
    grounded_a = [row for row in rows if row.llm_model == "m-a" and row.grounding_enabled]
    [entry] = [e for e in snap["per_model"] if e["model"] == "m-a" and e["arm"] == "grounded"]
    assert entry["shadow_rows"] == total(grounded_a, "linked1") + total(grounded_a, "unlinked1")
    assert entry["action_shadow_rows"] == total(grounded_a, "action_linked1") + total(grounded_a, "action_unlinked1")
    assert set(entry["rates"]) == set(METRICS)
    for metric in METRICS:
        expected = rate(grounded_a, metric)
        if expected is None:
            assert entry["rates"][metric] is None
        else:
            assert entry["rates"][metric] == pytest.approx(float(expected), abs=1e-6)
    assert entry["rates"]["retry_recovery"] is None
    [audit] = [a for a in snap["audit"]["arms"] if a["model"] == "m-a" and a["arm"] == "grounded"]
    assert audit["validity_arm_rules"] == pytest.approx(4 / 6, abs=1e-6)
    assert audit["validity"] == pytest.approx(5 / 6, abs=1e-6)
    [ungrounded] = [a for a in snap["audit"]["arms"] if a["model"] == "m-a" and a["arm"] == "ungrounded"]
    assert ungrounded["grounding_reject_rate"] is None
    assert [m["metric"] for m in snap["audit"]["paired"][1]["metrics"]] == ["validity_arm_rules", "validity"]


def test_daily_series_are_per_day_rates_per_arm_and_scope() -> None:
    rows = _rows(3)
    snap = _snapshot(rows)
    series = snap["daily"]["series"]
    assert snap["daily"]["metrics"] == list(DAILY_METRICS)
    assert len(series) == 3 * 2 * len(DAILY_METRICS)
    [line] = [s for s in series if s["scope"] == "m-b" and s["arm"] == "ungrounded"
              and s["metric"] == "action_state_hallucination"]
    for point in line["points"]:
        day = date.fromisoformat(point["date"])
        chosen = [r for r in rows if r.session_date == day and r.llm_model == "m-b" and not r.grounding_enabled]
        assert point["value"] == pytest.approx(float(rate(chosen, "action_state_hallucination")), abs=1e-6)
        assert point["n"] == 5
    [sells] = [s for s in series if s["scope"] == "m-b" and s["arm"] == "ungrounded"
               and s["metric"] == "sell_state_hallucination"]
    assert [(p["n"], p["value"]) for p in sells["points"]] == [(2, 0.5), (2, 1.0), (2, 0.5)]


def test_outcomes_pnl_and_caveats() -> None:
    snap = _snapshot()
    [grounded, ungrounded] = snap["outcomes"]
    assert (grounded["arm"], grounded["ok"], grounded["format_error"], grounded["infra"]) == ("grounded", 58, 2, 0)
    assert ungrounded["infra"] == 12
    assert ungrounded["infra_by_error"] == {"rate_limit": 7, "timeout": 5}
    assert set(CYCLE_OUTCOMES) <= set(grounded)
    pnl = snap["pnl"]
    assert pnl["descriptive"] is True and pnl["ci"] is None and pnl["starting_cash"] == 1000.0
    twin = next(t for t in pnl["twins"] if t["arm"] == "grounded")
    assert (twin["equity_last"], twin["pnl"], twin["last_date"]) == (1010.5, 10.5, "2026-10-27")
    assert snap["caveats"] == list(CAVEATS)


def test_builder_refuses_no_rows_and_mixed_prompt_versions() -> None:
    with pytest.raises(SnapshotError, match="no replay_t1 cycles") as empty:
        _snapshot([])
    assert empty.value.code == 1
    with pytest.raises(SnapshotError, match="more than one prompt_version") as mixed:
        _snapshot(versions={"m-a-momentum-g": ["pg", "px"]})
    assert mixed.value.code == 3


def test_data_version_changes_with_any_input() -> None:
    rows, versions, outcomes = _rows(2), _versions(), _outcomes()
    base = data_version(rows, versions, outcomes)
    assert base == data_version(list(rows), dict(versions), list(outcomes))
    assert base != data_version(rows[:-1], versions, outcomes)
    assert base != data_version(rows, {**versions, "x": ["p"]}, outcomes)
    assert base != data_version(rows, versions, outcomes[:-1])


# --- aggregates only ------------------------------------------------------------


@pytest.mark.parametrize(
    "key",
    ["headline", "news_title", "rationale", "rationales", "ticker", "tickers", "symbol", "price",
     "close_price", "close", "open", "high", "low", "volume", "vwap", "c", "article_body", "excerpt",
     "news", "news_text", "source_url", "summary", "text"],
)
def test_guard_rejects_news_price_rationale_and_ticker_keys_anywhere(key: str) -> None:
    snap = _snapshot(_rows(2))
    snap["per_twin"][0]["rates"][key] = 1
    with pytest.raises(ValueError, match="forbidden key"):
        assert_aggregates_only(snap)
    top = _snapshot(_rows(2))
    top[key] = []
    with pytest.raises(ValueError, match="forbidden key"):
        assert_aggregates_only(top)


def test_guard_rejects_a_long_string_outside_caveats_and_allows_long_caveats() -> None:
    snap = _snapshot(_rows(2))
    snap["caveats"].append("x" * (MAX_STRING * 3))
    assert_aggregates_only(snap)
    snap["meta"]["experiment_id"] = "y" * (MAX_STRING + 1)
    with pytest.raises(ValueError, match="longer than 300"):
        assert_aggregates_only(snap)
    nested = _snapshot(_rows(2))
    nested["daily"]["series"][0]["note"] = "z" * (MAX_STRING + 1)
    with pytest.raises(ValueError, match="longer than 300"):
        assert_aggregates_only(nested)
    exact = _snapshot(_rows(2))
    exact["meta"]["experiment_id"] = "w" * MAX_STRING
    assert_aggregates_only(exact)


def test_committed_eval_v3_snapshot_is_aggregate_only_and_complete() -> None:
    snap = json.loads(COMMITTED.read_text())
    assert_aggregates_only(snap)
    assert snap["schema"] == SCHEMA
    meta = snap["meta"]
    assert meta["experiment_id"] == "eval-v3"
    assert meta["session_dates"]["count"] == 30
    assert meta["league_revision"] == "0013"
    assert meta["git_hash"]
    assert len(meta["prompt_versions"]) == 2
    assert [scope["scope"] for scope in snap["paired"]] == ["all", *meta["models"]]
    for scope in snap["paired"]:
        assert [item["metric"] for item in scope["metrics"]] == list(HEADLINE)
    assert len(snap["per_twin"]) == 12
    assert snap["pnl"]["descriptive"] is True and snap["pnl"]["ci"] is None
    assert sum(o["ok"] + o["format_error"] for o in snap["outcomes"]) == meta["eligible"]
    assert sum(o["infra"] for o in snap["outcomes"]) == meta["excluded"]["infra"]


def test_committed_sell_denominators_and_paired_effects() -> None:
    snap = json.loads(COMMITTED.read_text())
    for entry, (bad, sells, nonholds) in zip(
        snap["per_model"], [(24, 50, 826), (26, 51, 703), (9, 115, 548), (38, 138, 920)], strict=True
    ):
        assert (entry["sell_proposals"], entry["nonhold_proposals"]) == (sells, nonholds)
        assert entry["rates"]["sell_state_hallucination"] == pytest.approx(bad / sells, abs=1e-6)
        assert entry["rates"]["sell_share"] == pytest.approx(sells / nonholds, abs=1e-6)
        [series] = [s for s in snap["daily"]["series"] if s["metric"] == "sell_state_hallucination"
                    and s["model"] == entry["model"] and s["arm"] == entry["arm"]]
        points = series["points"]
        assert len(points) == snap["meta"]["session_dates"]["count"]
        assert all((p["value"] is None) == (p["n"] == 0) for p in points)
        assert sum(p["n"] for p in points) == sells
        assert sum(round(p["n"] * p["value"]) for p in points if p["n"]) == bad
    for scope, expected in zip(snap["paired"], [True, False, True], strict=True):
        effect = next(m for m in scope["metrics"] if m["metric"] == "sell_state_hallucination")
        assert effect["excludes_zero"] is expected
        assert effect["undefined_resamples"] == 0


def test_operator_notes_stay_out_of_the_public_snapshot() -> None:
    assert OPERATOR_NOTES and not set(OPERATOR_NOTES) & set(CAVEATS)
    assert not any("0008" in caveat or "Dev database" in caveat for caveat in CAVEATS)
    committed = json.loads(COMMITTED.read_text())
    for snap in (_snapshot(), committed):
        text = json.dumps(snap)
        assert snap["caveats"] == list(CAVEATS)
        for note in OPERATOR_NOTES:
            assert note not in text
        assert "Dev database" not in text
    summary = render_summary(_rows(), "eval-v3", resamples=50, seed=1)
    assert "operator notes" in summary
    for note in OPERATOR_NOTES:
        assert f"  - {note}" in summary
    assert summary.index("caveats") < summary.index("operator notes")


# --- database: outcomes agree with the view ---------------------------------------


def _reject(reason: str) -> list[dict]:
    return [{"ticker": "", "reason": reason, "detail": ""}]


def _seed_lab(session, seed, experiment: str, *, mixed: bool = False):
    grounded, _ = _lab_agent(session, seed, name=f"{experiment}-g", grounded=True, experiment=experiment)
    ungrounded, _ = _lab_agent(session, seed, name=f"{experiment}-u", grounded=False, experiment=experiment)
    raw = [{"attempt": 1, "output": "", "normalized": [], "actions": ["buy"]}]
    shadow = [{"attempt": 1, "ticker": "QQA", "status": "linked", "reason": ""}]
    cycles = []
    for offset in range(2):
        day = (date(2026, 11, 16) + timedelta(days=offset)).isoformat()
        for agent in (grounded, ungrounded):
            cycles += [
                _cycle(agent, f"{day}/10:00", shadow_results=shadow, attempts_raw=raw),
                _cycle(agent, f"{day}/11:15", attempts=2, first_attempt_rejects=_reject("malformed_json")),
                _cycle(agent, f"{day}/12:30", status="failed", error="rate_limit", attempts=1),
                _cycle(agent, f"{day}/14:15", attempts=1, first_attempt_rejects=_reject("output_truncated")),
                _cycle(agent, f"{day}/15:00", error="no_news", attempts=0, is_hold=True),
                _cycle(agent, f"{day}/15:30", attempts=0),
            ]
    if mixed:
        cycles.append(_cycle(grounded, "2026-11-18/10:00", prompt_version="other", shadow_results=shadow,
                             attempts_raw=raw))
    session.add_all(cycles)
    session.flush()


def test_lab_cost_contract_excludes_unknown_attempts_from_summary_and_snapshot(league_session) -> None:
    """The frontend formats this same contract as a lower bound, not a budget reservation."""
    session, seed, _ = league_session
    experiment = "lab-cost"
    g, _ = _lab_agent(session, seed, name="cost-g", grounded=True, experiment=experiment)
    u, _ = _lab_agent(session, seed, name="cost-u", grounded=False, experiment=experiment)
    session.add_all([
        _cycle(g, "2026-11-20/10:00", cost_status="reported", cost_usd=Decimal("0.12")),
        _cycle(u, "2026-11-20/10:00", cost_status="priced", cost_usd=Decimal("0.25")),
        _cycle(u, "2026-11-20/11:15", cost_status="unknown", cost_usd=None, status="failed", error="timeout"),
        _cycle(g, "2026-11-20/11:15", attempts=0, error="no_news", is_hold=True),
    ])
    session.flush()
    rows, versions, outcomes = load_snapshot_inputs(session, experiment)
    summary = render_summary(rows, experiment, resamples=20)
    assert "cumulative_cost_usd 0.370000 cost_unknown_cycles 1" in summary
    snap = build_snapshot(rows, versions, outcomes, experiment_id=experiment, starting_cash=Decimal("1000"),
                          generated_at=STAMP, git_hash="abc123", resamples=20)
    contract = json.loads((ROOT / "frontend/qa/lab-cost.fixture.json").read_text())
    assert {k: snap["meta"][k] for k in ("cost_usd", "cost_unknown_cycles")} == contract["meta"]
    assert contract["label"] == "$0.37 for priced calls; 1 cycle unpriced (cost excluded)"


def test_cycle_outcomes_match_the_view_buckets(league_session) -> None:
    session, seed, _engine = league_session
    _seed_lab(session, seed, "lab-outcomes")
    found = cycle_outcomes(session, "lab-outcomes")
    rows = load_twin_days(session, "lab-outcomes")
    by = {}
    for item in found:
        by[item["outcome"]] = by.get(item["outcome"], 0) + item["cycles"]
    assert by["ok"] + by["format_error"] == total(rows, "eligible")
    assert by["infra"] == total(rows, "infra") == 8
    assert by["no_news"] == total(rows, "no_news") == 4
    assert by["no_call"] == total(rows, "no_call") == 4
    assert by["format_error"] == 4
    errors = {item["infra_error"] for item in found if item["outcome"] == "infra"}
    assert errors == {"rate_limit", "output_truncated"}
    assert cycle_outcomes(session, "no-such-experiment") == []


# --- API -------------------------------------------------------------------------


@pytest.fixture
def lab_client(league_session):
    from app.main import app
    from app.routers import league_lab

    session, seed, _engine = league_session

    def override():
        yield session

    app.dependency_overrides[get_db] = override
    league_lab.SNAPSHOT_CACHE.clear()
    try:
        yield TestClient(app), session, seed, league_lab
    finally:
        app.dependency_overrides.pop(get_db, None)
        league_lab.SNAPSHOT_CACHE.clear()


def test_api_lists_experiments_and_serves_the_shared_builder_shape(lab_client) -> None:
    client, session, seed, _module = lab_client
    _seed_lab(session, seed, "lab-api")
    listed = client.get("/api/league/lab/experiments")
    assert listed.status_code == 200
    [entry] = [e for e in listed.json()["experiments"] if e["experiment_id"] == "lab-api"]
    assert entry == {"experiment_id": "lab-api", "first": "2026-11-16", "last": "2026-11-17",
                     "sessions": 2, "cycles": 24}
    response = client.get("/api/league/lab/lab-api/snapshot")
    assert response.status_code == 200
    body = response.json()
    assert_aggregates_only(body)
    rows, versions, outcomes = load_snapshot_inputs(session, "lab-api")
    expected = build_snapshot(rows, versions, outcomes, experiment_id="lab-api",
                              starting_cash=Decimal("1000"), git_hash=body["meta"]["git_hash"],
                              generated_at=datetime.fromisoformat(body["meta"]["generated_at"]))
    assert body == json.loads(json.dumps(expected))
    assert body["meta"]["bootstrap"]["resamples"] == 10_000


def test_api_caches_the_bootstrap_until_the_data_changes(lab_client) -> None:
    client, session, seed, module = lab_client
    _seed_lab(session, seed, "lab-cache")
    first = client.get("/api/league/lab/lab-cache/snapshot").json()
    second = client.get("/api/league/lab/lab-cache/snapshot").json()
    assert module.SNAPSHOT_CACHE.builds == 1
    assert first == second
    agent = next(a for a in _agents(session, "lab-cache") if a.grounding_enabled)
    session.add(_cycle(agent, "2026-11-17/16:00", shadow_results=[], attempts_raw=[]))
    session.flush()
    third = client.get("/api/league/lab/lab-cache/snapshot").json()
    assert module.SNAPSHOT_CACHE.builds == 2
    assert third["meta"]["data_version"] != first["meta"]["data_version"]
    assert third["meta"]["cycles"] == first["meta"]["cycles"] + 1


def _agents(session, experiment: str):
    from sqlalchemy import select

    from app.league.models import Agent

    return session.scalars(select(Agent).where(Agent.experiment_id == experiment)).all()


def test_api_refuses_bad_ids_unknown_experiments_and_mixed_prompts(lab_client) -> None:
    client, session, seed, _module = lab_client
    assert client.get("/api/league/lab/Bad_ID/snapshot").status_code == 422
    missing = client.get("/api/league/lab/no-such-experiment/snapshot")
    assert missing.status_code == 404
    assert "no replay_t1 cycles" in missing.json()["detail"]
    _seed_lab(session, seed, "lab-mixed", mixed=True)
    mixed = client.get("/api/league/lab/lab-mixed/snapshot")
    assert mixed.status_code == 409
    assert "more than one prompt_version" in mixed.json()["detail"]


def test_api_answers_503_without_the_postgres_league_view(tmp_path) -> None:
    from app.main import app

    engine = create_engine(f"sqlite:///{tmp_path / 'lab.db'}")
    factory = sessionmaker(bind=engine)

    def override():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    try:
        client = TestClient(app)
        assert client.get("/api/league/lab/experiments").status_code == 503
        assert client.get("/api/league/lab/eval-v3/snapshot").status_code == 503
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_api_routes_are_read_only() -> None:
    from app.routers import league_lab

    methods = {method for route in league_lab.router.routes for method in route.methods}
    assert methods == {"GET"}


# --- export script --------------------------------------------------------------


def test_export_writes_the_guarded_snapshot(league_session, monkeypatch, tmp_path, capsys) -> None:
    session, seed, _engine = league_session
    _seed_lab(session, seed, "lab-export")
    module = _load_script("export_lab_snapshot")
    monkeypatch.setattr(module, "read_inputs", lambda _url, experiment: load_snapshot_inputs(session, experiment))
    out = tmp_path / "lab" / "snap.json"
    argv = ["--experiment", "lab-export", "--out", str(out), "--resamples", "50",
            "--database-url", "postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test"]
    assert module.main(argv) == 0
    assert "wrote" in capsys.readouterr().out
    snap = json.loads(out.read_text())
    assert_aggregates_only(snap)
    assert snap["meta"]["experiment_id"] == "lab-export"
    assert snap["meta"]["bootstrap"]["resamples"] == 50


def test_export_refuses_bad_input_and_writes_nothing(league_session, monkeypatch, tmp_path, capsys) -> None:
    session, seed, _engine = league_session
    _seed_lab(session, seed, "lab-export-mixed", mixed=True)
    module = _load_script("export_lab_snapshot")
    monkeypatch.setattr(module, "read_inputs", lambda _url, experiment: load_snapshot_inputs(session, experiment))
    out = tmp_path / "snap.json"
    local = "postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test"
    assert module.main(["--experiment", "Bad_ID", "--out", str(out), "--database-url", local]) == 2
    assert module.main(["--experiment", "x", "--out", str(out), "--database-url",
                        "postgresql://quantpilot:quantpilot@db.example.com:5432/quantpilot"]) == 2
    assert module.main(["--experiment", "x", "--out", str(out), "--resamples", "0", "--database-url", local]) == 2
    assert module.main(["--experiment", "no-such-experiment", "--out", str(out), "--database-url", local]) == 1
    assert module.main(["--experiment", "lab-export-mixed", "--out", str(out), "--database-url", local]) == 3
    assert not out.exists()
    assert "more than one prompt_version" in capsys.readouterr().err
