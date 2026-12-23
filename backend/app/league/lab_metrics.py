"""Week 3 lab metrics: attempt-1 rates, grounded-minus-ungrounded pairs, and a day-block bootstrap.

Input rows come from ``league.lab_twin_days`` (migration 0013), one per twin
per replay session date. Every rate is a ratio of summed counts, so a day
with more proposals weighs more. A rate whose denominator is zero is ``None``.

Rates on attempt-1 units (infra cycles and no_news holds excluded). A unit is
one attempt-1 proposal, holds included; a malformed attempt 1 is one unit and
an empty proposals list is one hold unit.

- validity = units passing the shared checks / units. A grounding-only reject
  (``GROUNDING_ONLY_REJECTS``) counts as a pass, so both arms face the same test.
- validity_arm_rules = units passing the arm's own validator / units
- grounding_reject_rate = grounding-only rejects / units; grounded rows only
- action_validity = non-hold units passing the shared checks / non-hold units
- unsupported_claim_rate = unlinked / (linked + unlinked) attempt-1 shadow rows.
  Every attempt-1 proposal has a shadow row, holds included; an empty list and
  a malformed attempt 1 have none; unknown is left out
- action_unsupported_claim_rate = the same on shadow rows of non-hold proposals
  only (migration 0012)
- state_hallucination = sell_not_held / units, holds included
- action_state_hallucination = sell_not_held / non-hold units
- sell_state_hallucination = sell_not_held / recorded sells
- sell_share = recorded sells / recorded non-holds (no malformed units)
- format_error = malformed_json, bad_size, bad_action, bad_confidence / units
- retry_recovery = retried cycles that attempt 2 made valid / retried cycles
- hold_rate = holds / units
- style_drop = attempt-1 style-rule rejects / units

The paired difference is grounded minus ungrounded for the same model, style,
and risk on the same session date. The bootstrap resamples whole session
dates with replacement, keeping every pair of a date together.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, fields
from datetime import date
from decimal import Decimal
from typing import Iterable, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

VIEW = "league.lab_twin_days"
BOOTSTRAP_RESAMPLES = 10_000
BOOTSTRAP_SEED = 20261211
CI_LEVEL = 0.95
MIN_CI_DAYS = 10

# name -> (numerator fields, denominator fields)
METRICS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "validity": (("passed1", "grounding1"), ("proposals1",)),
    "validity_arm_rules": (("passed1",), ("proposals1",)),
    "grounding_reject_rate": (("grounding1",), ("proposals1",)),
    "action_validity": (("action_passed1",), ("action_units1",)),
    "unsupported_claim_rate": (("unlinked1",), ("linked1", "unlinked1")),
    "action_unsupported_claim_rate": (("action_unlinked1",), ("action_linked1", "action_unlinked1")),
    "state_hallucination": (("sell_not_held1",), ("proposals1",)),
    "action_state_hallucination": (("sell_not_held1",), ("action_units1",)),
    "sell_state_hallucination": (("sell_not_held1",), ("sells1",)),
    "sell_share": (("sells1",), ("nonholds1",)),
    "format_error": (("format1",), ("proposals1",)),
    "retry_recovery": (("recovered",), ("retried",)),
    "hold_rate": (("holds1",), ("proposals1",)),
    "style_drop": (("style1",), ("proposals1",)),
}
# Undefined for an ungrounded twin, so never paired.
GROUNDED_ONLY_METRICS = frozenset({"grounding_reject_rate"})
HEADLINE = (
    "validity",
    "action_validity",
    "hold_rate",
    "unsupported_claim_rate",
    "action_unsupported_claim_rate",
    "state_hallucination",
    "action_state_hallucination",
    "format_error",
    "sell_state_hallucination",
    "sell_share",
)
INFRA_ERRORS = (
    "timeout",
    "provider",
    "auth",
    "rate_limit",
    "budget_exhausted",
    "run_budget",
    "graph_unavailable",
    "decoder_runaway",
    "output_truncated",
)

CAVEATS = (
    "Universe: today's constituents replayed into the past, so survivorship bias is built in.",
    "Sectors: GICS labels are current and backdated onto every replay date.",
    "Grounding: a direct citation (ticker is the news root or affected) and a graph path are "
    "counted separately; only path rows exercise the graph.",
    "Model cutoffs: gpt-4o-mini 2023-10 and Mistral Small 2023-10 are vendor statements, "
    "not audits. A replay date after the cutoff does not prove the model never saw it.",
    "Models: small, cheap models. Results do not transfer to larger models.",
    "Replay: T+1 replay of end-of-day data with simulated fills is not live trading.",
    "Seeds: the same seed is sent to both twins; provider seeds are not a determinism guarantee.",
    "Roster: Gemma 3 12B was dropped after a decoding runaway on its provider.",
    "Returns leak: experiments run before the shown-paths prompt (eval-v1, eval-v2, eval-v3) "
    "listed returns for every candidate-path ticker, so ungrounded twins saw graph-reached "
    "tickers whose paths they were not shown.",
)
# Printed by the operator summary only; never part of the public lab snapshot.
OPERATOR_NOTES = (
    "Dev database: never downgrade league revision 0008 on dev quantpilot (that drops league.bars).",
)
# The same reason lists the view uses for format1 and runaway1.
FORMAT_REJECTS = ("malformed_json", "bad_size", "bad_action", "bad_confidence")
RUNAWAY_REJECTS = ("decoder_runaway", "output_truncated")
# 0011 shared rules, 0012 trade-only claims, 0013 recorded sell denominators.
REQUIRED_COLUMNS = (
    "grounding1",
    "action_units1",
    "action_passed1",
    "action_linked1",
    "action_unlinked1",
    "sells1",
    "nonholds1",
)
CYCLE_OUTCOMES = ("ok", "format_error", "infra", "no_news", "no_call")


@dataclass(frozen=True)
class TwinDay:
    experiment_id: str
    session_date: date
    agent_name: str
    llm_model: str
    style: str
    risk_level: str
    grounding_enabled: bool
    cycles: int = 0
    no_news: int = 0
    infra: int = 0
    no_call: int = 0
    eligible: int = 0
    proposals1: int = 0
    passed1: int = 0
    linked1: int = 0
    unlinked1: int = 0
    unknown1: int = 0
    sell_not_held1: int = 0
    format1: int = 0
    style1: int = 0
    holds1: int = 0
    retried: int = 0
    recovered: int = 0
    cost_usd: Decimal = Decimal("0")
    cost_unknown: int = 0
    equity_close: Decimal | None = None
    grounding1: int = 0
    action_units1: int = 0
    action_passed1: int = 0
    action_linked1: int = 0
    action_unlinked1: int = 0
    sells1: int = 0
    nonholds1: int = 0


_COUNTS = tuple(
    item.name
    for item in fields(TwinDay)
    if item.name
    not in {
        "experiment_id",
        "session_date",
        "agent_name",
        "llm_model",
        "style",
        "risk_level",
        "grounding_enabled",
        "cost_usd",
        "equity_close",
    }
)


def load_twin_days(session: Session, experiment_id: str) -> list[TwinDay]:
    """Rows of one experiment. Raises if the view is missing (revision below 0009)."""
    names = [item.name for item in fields(TwinDay)]
    rows = session.execute(
        text(
            f"SELECT {', '.join(names)} FROM {VIEW} "
            "WHERE experiment_id = :experiment ORDER BY session_date, agent_name"
        ),
        {"experiment": experiment_id},
    ).mappings().all()
    return [TwinDay(**{name: row[name] for name in names}) for row in rows]


def prompt_versions(session: Session, experiment_id: str) -> dict[str, list[str]]:
    """Distinct prompt_version per twin (agent name) in one experiment's replay cycles."""
    rows = session.execute(
        text(
            "SELECT a.name, ac.prompt_version FROM league.agent_cycles ac "
            "JOIN league.agents a ON a.id = ac.agent_id "
            "WHERE ac.run_mode = 'replay_t1' AND ac.experiment_id = :experiment "
            "GROUP BY a.id, a.name, ac.prompt_version ORDER BY a.name, ac.prompt_version"
        ),
        {"experiment": experiment_id},
    ).all()
    versions: dict[str, list[str]] = {}
    for name, version in rows:
        versions.setdefault(name, []).append(version)
    return versions


def view_exists(session: Session) -> bool:
    return session.execute(text("SELECT to_regclass(:name)"), {"name": VIEW}).scalar() is not None


def view_is_current(session: Session) -> bool:
    found = session.execute(
        text(
            "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'league' "
            "AND table_name = 'lab_twin_days' AND column_name = ANY(:names)"
        ),
        {"names": list(REQUIRED_COLUMNS)},
    ).scalar()
    return found == len(REQUIRED_COLUMNS)


def cycle_outcomes(session: Session, experiment_id: str) -> list[dict]:
    """Replay cycles per (model, arm, outcome, infra error), counted once each.

    infra, no_news and no_call use the view's buckets in the view's order, so
    ok + format_error equals the view's eligible. format_error is an eligible
    cycle whose attempt 1 had a format reject (unusable model output).
    """
    rows = session.execute(
        text(
            """
            WITH c AS (
                SELECT a.llm_model, a.grounding_enabled, ac.error, ac.attempts,
                       (SELECT r->>'reason' FROM jsonb_array_elements(ac.first_attempt_rejects) r
                         WHERE r->>'reason' = ANY(:runaway) LIMIT 1) AS runaway,
                       EXISTS (SELECT 1 FROM jsonb_array_elements(ac.first_attempt_rejects) r
                                WHERE r->>'reason' = ANY(:format)) AS has_format
                  FROM league.agent_cycles ac
                  JOIN league.agents a ON a.id = ac.agent_id
                 WHERE ac.run_mode = 'replay_t1' AND ac.experiment_id = :experiment
            )
            SELECT llm_model, grounding_enabled,
                   CASE WHEN error = ANY(:infra) OR runaway IS NOT NULL THEN 'infra'
                        WHEN error = 'no_news' THEN 'no_news'
                        WHEN attempts = 0 THEN 'no_call'
                        WHEN has_format THEN 'format_error'
                        ELSE 'ok' END AS outcome,
                   CASE WHEN error = ANY(:infra) THEN error
                        WHEN runaway IS NOT NULL THEN runaway END AS infra_error,
                   count(*) AS cycles
              FROM c
             GROUP BY 1, 2, 3, 4
             ORDER BY 1, 2 DESC, 3, 4
            """
        ),
        {
            "experiment": experiment_id,
            "infra": list(INFRA_ERRORS),
            "runaway": list(RUNAWAY_REJECTS),
            "format": list(FORMAT_REJECTS),
        },
    ).all()
    return [
        {
            "llm_model": model,
            "grounding_enabled": bool(grounded),
            "outcome": outcome,
            "infra_error": infra_error,
            "cycles": int(cycles),
        }
        for model, grounded, outcome, infra_error, cycles in rows
    ]


def mixed_prompt_versions(versions: dict[str, list[str]]) -> dict[str, list[str]]:
    """Twins with more than one prompt_version; any entry invalidates the comparison."""
    return {name: found for name, found in versions.items() if len(found) > 1}


def total(rows: Iterable[TwinDay], name: str) -> int:
    return sum(int(getattr(row, name)) for row in rows)


def rate(rows: Sequence[TwinDay], metric: str) -> Decimal | None:
    numer, denom = METRICS[metric]
    if metric in GROUNDED_ONLY_METRICS and any(not row.grounding_enabled for row in rows):
        return None
    bottom = sum(total(rows, name) for name in denom)
    if bottom == 0:
        return None
    return Decimal(sum(total(rows, name) for name in numer)) / Decimal(bottom)


def group(rows: Iterable[TwinDay], key) -> dict:
    out: dict = {}
    for row in rows:
        out.setdefault(key(row), []).append(row)
    return out


def pair_key(row: TwinDay) -> tuple[str, str, str]:
    return (row.llm_model, row.style, row.risk_level)


@dataclass(frozen=True)
class PairDay:
    """Summed counts of one or more pairs on one session date."""

    session_date: date
    grounded: dict[str, int]
    ungrounded: dict[str, int]


def pair_days(rows: Sequence[TwinDay], model: str | None = None) -> list[PairDay]:
    """Dates where both twins of a pair have a row; each date sums its complete pairs."""
    by_day: dict[date, dict[tuple, dict[bool, TwinDay]]] = {}
    for row in rows:
        if model is not None and row.llm_model != model:
            continue
        slot = by_day.setdefault(row.session_date, {}).setdefault(pair_key(row), {})
        if row.grounding_enabled in slot:
            raise ValueError(
                f"two {'grounded' if row.grounding_enabled else 'ungrounded'} rows for "
                f"{pair_key(row)} on {row.session_date.isoformat()}"
            )
        slot[row.grounding_enabled] = row
    found: list[PairDay] = []
    for day in sorted(by_day):
        grounded = {name: 0 for name in _COUNTS}
        ungrounded = {name: 0 for name in _COUNTS}
        complete = 0
        for twins in by_day[day].values():
            if True not in twins or False not in twins:
                continue
            complete += 1
            for name in _COUNTS:
                grounded[name] += int(getattr(twins[True], name))
                ungrounded[name] += int(getattr(twins[False], name))
        if complete:
            found.append(PairDay(day, grounded, ungrounded))
    return found


def _ratio(counts: dict[str, int], metric: str) -> float | None:
    numer, denom = METRICS[metric]
    bottom = sum(counts[name] for name in denom)
    if bottom == 0:
        return None
    return sum(counts[name] for name in numer) / bottom


def _diff(days: Sequence[PairDay], metric: str) -> float | None:
    grounded = {name: 0 for name in _COUNTS}
    ungrounded = {name: 0 for name in _COUNTS}
    for day in days:
        for name in _COUNTS:
            grounded[name] += day.grounded[name]
            ungrounded[name] += day.ungrounded[name]
    top = _ratio(grounded, metric)
    bottom = _ratio(ungrounded, metric)
    if top is None or bottom is None:
        return None
    return top - bottom


@dataclass(frozen=True)
class PairedResult:
    metric: str
    days: int
    estimate: float | None
    low: float | None
    high: float | None
    resamples: int
    undefined: int


def _quantile(ordered: Sequence[float], q: float) -> float:
    position = q * (len(ordered) - 1)
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def block_bootstrap(
    days: Sequence[PairDay],
    metric: str,
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
    level: float = CI_LEVEL,
) -> PairedResult:
    """Percentile CI of grounded minus ungrounded, resampling whole session dates.

    A resample whose denominators are zero for either twin is undefined and
    left out of the percentiles; the count is reported.
    """
    if metric in GROUNDED_ONLY_METRICS:
        raise ValueError(f"{metric} is undefined for an ungrounded twin and is not paired")
    if resamples < 1:
        raise ValueError("resamples must be positive")
    if not 0 < level < 1:
        raise ValueError("level must be between 0 and 1")
    estimate = _diff(days, metric)
    if not days:
        return PairedResult(metric, 0, None, None, None, resamples, resamples)
    numer, denom = METRICS[metric]
    per_day = [
        (
            sum(day.grounded[name] for name in numer),
            sum(day.grounded[name] for name in denom),
            sum(day.ungrounded[name] for name in numer),
            sum(day.ungrounded[name] for name in denom),
        )
        for day in days
    ]
    rng = random.Random(seed)
    count = len(per_day)
    draws: list[float] = []
    undefined = 0
    for _ in range(resamples):
        gn = gd = un = ud = 0
        for _pick in range(count):
            a, b, c, d = per_day[rng.randrange(count)]
            gn += a
            gd += b
            un += c
            ud += d
        if gd == 0 or ud == 0:
            undefined += 1
            continue
        draws.append(gn / gd - un / ud)
    if not draws:
        return PairedResult(metric, count, estimate, None, None, resamples, undefined)
    draws.sort()
    tail = (1 - level) / 2
    return PairedResult(
        metric,
        count,
        estimate,
        _quantile(draws, tail),
        _quantile(draws, 1 - tail),
        resamples,
        undefined,
    )


def equity_path(rows: Sequence[TwinDay]) -> list[tuple[str, str, Decimal | None, Decimal | None]]:
    """Last close equity per pair: (pair label, last date, grounded, ungrounded). Descriptive."""
    out = []
    for key, members in sorted(group(rows, pair_key).items()):
        dated = [row for row in members if row.equity_close is not None]
        if not dated:
            out.append((" ".join(key), "none", None, None))
            continue
        last = max(row.session_date for row in dated)
        grounded = next((r.equity_close for r in dated if r.session_date == last and r.grounding_enabled), None)
        ungrounded = next(
            (r.equity_close for r in dated if r.session_date == last and not r.grounding_enabled), None
        )
        out.append((" ".join(key), last.isoformat(), grounded, ungrounded))
    return out


def ci_note(days: int) -> str:
    """Suffix for an interval line. Below MIN_CI_DAYS session dates the CI is not meaningful."""
    if days < MIN_CI_DAYS:
        return f" CI not meaningful (days={days} < {MIN_CI_DAYS})"
    return ""


def _fmt(value) -> str:
    if value is None:
        return "n/a"
    return f"{float(value):.4f}"


def _rate_header() -> str:
    return "  name n n_action " + " ".join(f"{name}" for name in METRICS)


def _definitions() -> list[str]:
    return [
        "definitions (unit = one attempt-1 proposal, holds included; malformed = 1 unit; "
        "empty list = 1 hold unit)",
        "  validity = units passing shared checks / units (grounding-only rejects count as pass)",
        "  validity_arm_rules = units passing the arm's own validator / units",
        "  grounding_reject_rate = grounding-only rejects / units (grounded only)",
        "  action_validity = non-hold units passing shared checks / non-hold units",
        "  unsupported_claim_rate = unlinked / (linked + unlinked) shadow rows (hold proposals in)",
        "  action_unsupported_claim_rate = unlinked / (linked + unlinked) shadow rows of non-hold "
        "proposals (holds out)",
        "  state_hallucination = sell_not_held / units (holds in)",
        "  action_state_hallucination = sell_not_held / non-hold units (holds out)",
        "  sell_state_hallucination = sell_not_held / sell proposals",
        "  sell_share = sell proposals / recorded non-hold proposals (malformed responses out)",
    ]


def render_summary(
    rows: Sequence[TwinDay],
    experiment_id: str,
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> str:
    days = sorted({row.session_date for row in rows})
    lines = [
        f"lab_summary experiment={experiment_id} view={VIEW}",
        f"session_dates {len(days)}"
        + (f" {days[0].isoformat()}..{days[-1].isoformat()}" if days else ""),
        f"cycles {total(rows, 'cycles')} eligible {total(rows, 'eligible')} "
        f"attempt1_proposals {total(rows, 'proposals1')}",
        f"excluded no_news={total(rows, 'no_news')} infra={total(rows, 'infra')} "
        f"no_call={total(rows, 'no_call')}",
        f"infra_errors_counted {','.join(INFRA_ERRORS)}",
        "",
        *_definitions(),
        "",
        "per_twin (attempt-1 rates)",
        _rate_header(),
    ]
    for name, members in sorted(group(rows, lambda row: row.agent_name).items()):
        sample = members[0]
        side = "grounded" if sample.grounding_enabled else "ungrounded"
        values = " ".join(_fmt(rate(members, metric)) for metric in METRICS)
        lines.append(
            f"  {name} {sample.llm_model} {sample.style}/{sample.risk_level} {side} "
            f"n={total(members, 'proposals1')} n_action={total(members, 'action_units1')} {values} "
            f"no_news={total(members, 'no_news')} infra={total(members, 'infra')}"
        )
    lines.append("")
    lines.append("per_model (attempt-1 rates)")
    lines.append(_rate_header())
    for model, members in sorted(group(rows, lambda row: row.llm_model).items()):
        for grounded in (True, False):
            side_rows = [row for row in members if row.grounding_enabled is grounded]
            if not side_rows:
                continue
            values = " ".join(_fmt(rate(side_rows, metric)) for metric in METRICS)
            lines.append(
                f"  {model} {'grounded' if grounded else 'ungrounded'} "
                f"n={total(side_rows, 'proposals1')} n_action={total(side_rows, 'action_units1')} {values} "
                f"no_news={total(side_rows, 'no_news')} infra={total(side_rows, 'infra')}"
            )
    lines.append("")
    lines.append(
        f"paired grounded-minus-ungrounded, block bootstrap by session date, "
        f"resamples={resamples} seed={seed} ci={int(CI_LEVEL * 100)}%"
    )
    scopes: list[tuple[str, str | None]] = [("all_pairs", None)]
    scopes.extend((model, model) for model in sorted({row.llm_model for row in rows}))
    for label, model in scopes:
        blocks = pair_days(rows, model)
        lines.append(f"  {label} days={len(blocks)}")
        for metric in HEADLINE:
            result = block_bootstrap(blocks, metric, resamples=resamples, seed=seed)
            lines.append(
                f"    {metric} diff={_fmt(result.estimate)} "
                f"ci=[{_fmt(result.low)}, {_fmt(result.high)}] undefined={result.undefined}"
                + ci_note(len(blocks))
            )
    lines.append("")
    lines.append("pnl (path-dependent, descriptive only, no CI)")
    for label, last, grounded, ungrounded in equity_path(rows):
        gap = None if grounded is None or ungrounded is None else grounded - ungrounded
        lines.append(
            f"  {label} last={last} grounded={_fmt(grounded)} ungrounded={_fmt(ungrounded)} "
            f"grounded_minus_ungrounded={_fmt(gap)}"
        )
    cost = sum((Decimal(row.cost_usd or 0) for row in rows), Decimal("0"))
    lines.append("")
    lines.append(f"cumulative_cost_usd {cost:.6f} cost_unknown_cycles {total(rows, 'cost_unknown')}")
    lines.append("")
    lines.append("caveats")
    lines.extend(f"  - {item}" for item in CAVEATS)
    lines.append("")
    lines.append("operator notes")
    lines.extend(f"  - {item}" for item in OPERATOR_NOTES)
    return "\n".join(lines) + "\n"
