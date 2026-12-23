"""Trade-only claim metrics (migration 0012) and the summary's refusal of an old view.

No model, Massive, or Neo4j call. Database tests use quantpilot_test only.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from alembic import command
from sqlalchemy import text

from app.league.lab_metrics import HEADLINE, METRICS, load_twin_days, rate, render_summary
from tests.unit.league.test_fills import league_session
from tests.unit.league.test_league_migration import _config, _engine, _restored_schema, _url
from tests.unit.league.test_week3_eval import _cycle, _lab_agent, _load_script, _twin_day

_ = league_session


def _shadow(ticker: str, status: str, attempt: int = 1) -> dict:
    return {"attempt": attempt, "ticker": ticker, "status": status, "reason": ""}


def _raw(actions):
    record = {"attempt": 1, "output": "", "normalized": []}
    if actions is not None:
        record["actions"] = actions
    return [record]


def test_action_claim_counts_follow_each_proposals_action(league_session) -> None:
    session, seed, _engine_ = league_session
    agent, _book = _lab_agent(session, seed, name="act-g", grounded=True, experiment="lab-action")
    day = "2026-11-20"
    session.add_all(
        [
            # hold (unlinked), buy (linked), sell (unlinked, not held). An attempt-2 shadow
            # row sits first: only attempt-1 rows are numbered against the actions.
            _cycle(
                agent,
                f"{day}/10:00",
                attempts=2,
                shadow_results=[
                    _shadow("QQZ", "linked", attempt=2),
                    _shadow("QQA", "unlinked"),
                    _shadow("QQB", "linked"),
                    _shadow("QQC", "unlinked"),
                ],
                first_attempt_rejects=[{"ticker": "QQC", "reason": "sell_not_held", "detail": ""}],
                attempts_raw=_raw(["hold", "buy", "sell"]) + [{"attempt": 2, "actions": ["sell"]}],
            ),
            # Empty list: one hold unit, no shadow row.
            _cycle(agent, f"{day}/11:15", is_hold=True, attempts_raw=_raw([])),
            # Malformed: one non-hold unit, no shadow row.
            _cycle(agent, f"{day}/12:30", attempts=2,
                   first_attempt_rejects=[{"ticker": "", "reason": "malformed_json", "detail": ""}]),
            # No recorded actions (pre-Week 3 shape): counts as non-hold, as holds1 does.
            _cycle(agent, f"{day}/14:15", shadow_results=[_shadow("QQD", "unlinked")], attempts_raw=_raw(None)),
            # Graph down: unknown stays out of both claim denominators.
            _cycle(agent, f"{day}/15:30", shadow_results=[_shadow("QQE", "unknown")], attempts_raw=_raw(["buy"])),
        ]
    )
    session.flush()
    [row] = load_twin_days(session, "lab-action")
    assert (row.linked1, row.unlinked1, row.unknown1) == (1, 3, 1)
    assert (row.action_linked1, row.action_unlinked1) == (1, 2)
    assert (row.proposals1, row.holds1, row.action_units1, row.sell_not_held1) == (7, 2, 5, 1)
    assert rate([row], "unsupported_claim_rate") == Decimal(3) / Decimal(4)
    assert rate([row], "action_unsupported_claim_rate") == Decimal(2) / Decimal(3)
    assert rate([row], "state_hallucination") == Decimal(1) / Decimal(7)
    assert rate([row], "action_state_hallucination") == Decimal(1) / Decimal(5)
    assert (row.sells1, row.nonholds1) == (1, 3)
    assert rate([row], "sell_state_hallucination") == Decimal(1)
    assert rate([row], "sell_share") == Decimal(1) / Decimal(3)


def test_a_twin_that_only_holds_has_no_trade_only_rates(league_session) -> None:
    session, seed, _engine_ = league_session
    agent, _book = _lab_agent(session, seed, name="act-holds", grounded=False, experiment="lab-action-holds")
    session.add(
        _cycle(agent, "2026-11-20/10:00", shadow_results=[_shadow("QQA", "unlinked"), _shadow("QQB", "linked")],
               attempts_raw=_raw(["hold", "hold"]))
    )
    session.flush()
    [row] = load_twin_days(session, "lab-action-holds")
    assert rate([row], "unsupported_claim_rate") == Decimal("0.5")
    assert rate([row], "action_unsupported_claim_rate") is None
    assert rate([row], "action_state_hallucination") is None
    assert rate([row], "sell_state_hallucination") is None
    assert rate([row], "sell_share") is None
    assert rate([row], "hold_rate") == Decimal(1)


def test_trade_only_metrics_are_in_the_tables_the_pairs_and_the_definitions() -> None:
    for metric in ("action_unsupported_claim_rate", "action_state_hallucination"):
        assert metric in METRICS
        assert metric in HEADLINE
    assert METRICS["action_state_hallucination"] == (("sell_not_held1",), ("action_units1",))
    assert METRICS["action_unsupported_claim_rate"] == (
        ("action_unlinked1",),
        ("action_linked1", "action_unlinked1"),
    )
    day = date(2026, 11, 20)
    rows = [
        _twin_day(day, True, proposals1=4, holds1=2, action_units1=2, sell_not_held1=1,
                  linked1=2, unlinked1=2, action_linked1=1, action_unlinked1=1),
        _twin_day(day, False, proposals1=4, holds1=0, action_units1=4, sell_not_held1=1,
                  linked1=2, unlinked1=2, action_linked1=2, action_unlinked1=2),
    ]
    out = render_summary(rows, "eval-v3", resamples=50, seed=1)
    assert "  action_unsupported_claim_rate = unlinked / (linked + unlinked) shadow rows of non-hold " \
           "proposals (holds out)" in out
    assert "  action_state_hallucination = sell_not_held / non-hold units (holds out)" in out
    header = next(line for line in out.splitlines() if line.startswith("  name n n_action"))
    assert "action_unsupported_claim_rate" in header and "action_state_hallucination" in header
    assert "    action_state_hallucination diff=0.2500" in out
    assert "    action_unsupported_claim_rate diff=0.0000" in out
    assert "    state_hallucination diff=0.0000" in out


def test_summary_refuses_a_view_older_than_0013_and_a_missing_view(capsys) -> None:
    module = _load_script("print_lab_summary")
    url = _url()
    engine = _engine(url)
    cfg = _config(url)
    argv = ["--experiment", "no-such-experiment", "--database-url", url, "--resamples", "10"]
    with _restored_schema(engine, cfg):
        command.upgrade(cfg, "head")
        assert module.main(argv) == 1
        assert "no replay_t1 cycles for experiment no-such-experiment" in capsys.readouterr().err
        for revision in ("0012", "0011", "0010"):
            command.downgrade(cfg, revision)
            assert module.main(argv) == 2
            captured = capsys.readouterr()
            assert captured.out == ""
            assert "predates league revision 0013" in captured.err
        command.downgrade(cfg, "0008")
        assert module.main(argv) == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "league.lab_twin_days is missing" in captured.err
        with engine.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('league.bars')")).scalar() is not None


def test_0012_downgrade_restores_the_0011_view_and_upgrade_returns() -> None:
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

    new = {"action_linked1", "action_unlinked1"}
    with _restored_schema(engine, cfg):
        command.upgrade(cfg, "head")
        latest = columns()
        assert {"sells1", "nonholds1"} <= latest
        command.downgrade(cfg, "0012")
        before = columns()
        assert before == latest - {"sells1", "nonholds1"}
        assert new <= before
        command.downgrade(cfg, "0011")
        after = columns()
        assert after == before - new
        assert {"grounding1", "action_units1", "action_passed1"} <= after
        command.upgrade(cfg, "0012")
        assert columns() == before
        command.upgrade(cfg, "head")
        assert columns() == latest
