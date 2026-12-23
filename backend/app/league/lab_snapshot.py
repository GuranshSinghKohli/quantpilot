"""Lab snapshot: one JSON document of an experiment's aggregate results.

The export script and the read-only API both call ``build_snapshot``, so the
static file and the endpoint have the same shape. Every rate, difference and
interval comes from ``lab_metrics``; nothing here recomputes a formula.

The snapshot holds aggregates only: counts, rates, paired differences, daily
rates per arm, cycle outcomes, end-of-window equity per twin, and the caveats.
No news text, rationale, price, or ticker-level row. ``assert_aggregates_only``
refuses a document that breaks that rule.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

from sqlalchemy.orm import Session

from app.league.lab_metrics import (
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    CAVEATS,
    CI_LEVEL,
    CYCLE_OUTCOMES,
    GROUNDED_ONLY_METRICS,
    HEADLINE,
    METRICS,
    MIN_CI_DAYS,
    VIEW,
    TwinDay,
    block_bootstrap,
    cycle_outcomes,
    group,
    load_twin_days,
    mixed_prompt_versions,
    pair_days,
    prompt_versions,
    rate,
    total,
    view_exists,
    view_is_current,
)
from app.league.sim.clock import SystemClock

SCHEMA = "lab-snapshot-v1"
LEAGUE_REVISION = "0013"
DAILY_METRICS = (
    "sell_state_hallucination",
    "action_state_hallucination",
    "hold_rate",
    "action_validity",
    "unsupported_claim_rate",
)
AUDIT_METRICS = ("validity_arm_rules", "validity")
MAX_STRING = 300
# Keys a price, news or rationale row would carry. Exact match for short OHLC names.
FORBIDDEN_KEYS = frozenset(
    {"open", "high", "low", "close", "volume", "vwap", "o", "h", "l", "c", "v", "t", "news", "text", "body"}
)
FORBIDDEN_KEY_PARTS = (
    "headline",
    "rationale",
    "ticker",
    "symbol",
    "price",
    "article",
    "excerpt",
    "title",
    "url",
    "news_",
    "summary",
)
DEFINITIONS = {
    "validity": "units passing the checks both arms share / units (grounding-only rejects count as pass)",
    "validity_arm_rules": "units passing the arm's own validator / units (not comparable across arms)",
    "grounding_reject_rate": "grounding-only rejects / units (grounded twins only)",
    "action_validity": "non-hold units passing the shared checks / non-hold units",
    "unsupported_claim_rate": "unlinked / (linked + unlinked) attempt-1 shadow rows, holds included",
    "action_unsupported_claim_rate": "unlinked / (linked + unlinked) shadow rows of non-hold proposals",
    "state_hallucination": "sells of a ticker not held / units, holds included",
    "action_state_hallucination": "sells of a ticker not held / non-hold units (trades)",
    "sell_state_hallucination": "sells of a ticker not held / sell proposals",
    "sell_share": "sell proposals / recorded non-hold proposals (malformed responses excluded)",
    "format_error": "malformed_json, bad_size, bad_action, bad_confidence / units",
    "retry_recovery": "retried cycles that attempt 2 made valid / retried cycles",
    "hold_rate": "hold units / units",
    "style_drop": "attempt-1 style-rule rejects / units",
}
AUDIT_NOTE = (
    "The grounded arm's validator has extra graph checks an ungrounded proposal cannot fail. "
    "Scored by each arm's own rules, grounding looked worse; scored on the checks both arms "
    "share, the gap disappears."
)
PNL_NOTE = "End-of-window equity per twin. Path-dependent and descriptive, no CI. Not a result."


class SnapshotError(Exception):
    """The database cannot produce a valid snapshot. ``code`` is the exit status."""

    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


def _num(value: Any, places: int = 6) -> float | None:
    if value is None:
        return None
    return round(float(value), places)


def _arm(grounded: bool) -> str:
    return "grounded" if grounded else "ungrounded"


def _rates(rows: Sequence[TwinDay]) -> dict[str, float | None]:
    return {metric: _num(rate(rows, metric)) for metric in METRICS}


def _excludes_zero(low: float | None, high: float | None) -> bool:
    return low is not None and high is not None and (low > 0 or high < 0)


def _paired(rows: Sequence[TwinDay], metrics: Sequence[str], resamples: int, seed: int) -> list[dict]:
    scopes: list[tuple[str, str | None]] = [("all", None)]
    scopes.extend((model, model) for model in sorted({row.llm_model for row in rows}))
    out = []
    for scope, model in scopes:
        blocks = pair_days(rows, model)
        results = []
        for metric in metrics:
            found = block_bootstrap(blocks, metric, resamples=resamples, seed=seed)
            results.append(
                {
                    "metric": metric,
                    "estimate": _num(found.estimate),
                    "ci_low": _num(found.low),
                    "ci_high": _num(found.high),
                    "undefined_resamples": found.undefined,
                    "excludes_zero": _excludes_zero(found.low, found.high),
                }
            )
        out.append(
            {
                "scope": scope,
                "model": model,
                "days": len(blocks),
                "ci_meaningful": len(blocks) >= MIN_CI_DAYS,
                "metrics": results,
            }
        )
    return out


def _denominator(rows: Sequence[TwinDay], metric: str) -> int:
    return sum(total(rows, name) for name in METRICS[metric][1])


def _daily(rows: Sequence[TwinDay]) -> dict:
    scopes: list[tuple[str, str | None]] = [("all", None)]
    scopes.extend((model, model) for model in sorted({row.llm_model for row in rows}))
    series = []
    for scope, model in scopes:
        chosen = [row for row in rows if model is None or row.llm_model == model]
        for grounded in (True, False):
            side = [row for row in chosen if row.grounding_enabled is grounded]
            by_day = group(side, lambda row: row.session_date)
            for metric in DAILY_METRICS:
                series.append(
                    {
                        "scope": scope,
                        "model": model,
                        "arm": _arm(grounded),
                        "metric": metric,
                        "points": [
                            {
                                "date": day.isoformat(),
                                "value": _num(rate(members, metric)),
                                "n": _denominator(members, metric),
                            }
                            for day, members in sorted(by_day.items())
                        ],
                    }
                )
    return {"metrics": list(DAILY_METRICS), "series": series}


def _outcomes(found: Sequence[dict]) -> list[dict]:
    keyed: dict[tuple[str, bool], dict] = {}
    for item in found:
        slot = keyed.setdefault(
            (item["llm_model"], item["grounding_enabled"]),
            {
                "model": item["llm_model"],
                "arm": _arm(item["grounding_enabled"]),
                **{name: 0 for name in CYCLE_OUTCOMES},
                "infra_by_error": {},
            },
        )
        slot[item["outcome"]] += item["cycles"]
        if item["outcome"] == "infra" and item["infra_error"]:
            errors = slot["infra_by_error"]
            errors[item["infra_error"]] = errors.get(item["infra_error"], 0) + item["cycles"]
    return [keyed[key] for key in sorted(keyed, key=lambda key: (key[0], not key[1]))]


def _twins(rows: Sequence[TwinDay]) -> list[dict]:
    out = []
    for name, members in sorted(group(rows, lambda row: row.agent_name).items()):
        sample = members[0]
        out.append(
            {
                "name": name,
                "model": sample.llm_model,
                "style": sample.style,
                "risk_level": sample.risk_level,
                "arm": _arm(sample.grounding_enabled),
                "units": total(members, "proposals1"),
                "action_units": total(members, "action_units1"),
                "sell_proposals": total(members, "sells1"),
                "nonhold_proposals": total(members, "nonholds1"),
                "cycles": total(members, "cycles"),
                "infra": total(members, "infra"),
                "rates": _rates(members),
            }
        )
    return out


def _pnl(rows: Sequence[TwinDay], starting_cash: Decimal) -> dict:
    twins = []
    for name, members in sorted(group(rows, lambda row: row.agent_name).items()):
        dated = [row for row in members if row.equity_close is not None]
        last = max(dated, key=lambda row: row.session_date) if dated else None
        equity = None if last is None else last.equity_close
        twins.append(
            {
                "name": name,
                "model": members[0].llm_model,
                "style": members[0].style,
                "arm": _arm(members[0].grounding_enabled),
                "last_date": None if last is None else last.session_date.isoformat(),
                "equity_last": _num(equity, 4),
                "pnl": None if equity is None else _num(equity - starting_cash, 4),
            }
        )
    return {
        "descriptive": True,
        "ci": None,
        "note": PNL_NOTE,
        "starting_cash": _num(starting_cash, 2),
        "twins": twins,
    }


def _per_model(rows: Sequence[TwinDay]) -> list[dict]:
    out = []
    for model, members in sorted(group(rows, lambda row: row.llm_model).items()):
        for grounded in (True, False):
            side = [row for row in members if row.grounding_enabled is grounded]
            if not side:
                continue
            out.append(
                {
                    "model": model,
                    "arm": _arm(grounded),
                    "units": total(side, "proposals1"),
                    "action_units": total(side, "action_units1"),
                    "sell_proposals": total(side, "sells1"),
                    "nonhold_proposals": total(side, "nonholds1"),
                    "shadow_rows": _denominator(side, "unsupported_claim_rate"),
                    "action_shadow_rows": _denominator(side, "action_unsupported_claim_rate"),
                    "cycles": total(side, "cycles"),
                    "eligible": total(side, "eligible"),
                    "infra": total(side, "infra"),
                    "rates": _rates(side),
                }
            )
    return out


def _audit(rows: Sequence[TwinDay], resamples: int, seed: int) -> dict:
    arms = []
    for model, members in sorted(group(rows, lambda row: row.llm_model).items()):
        for grounded in (True, False):
            side = [row for row in members if row.grounding_enabled is grounded]
            if side:
                arms.append(
                    {
                        "model": model,
                        "arm": _arm(grounded),
                        "validity_arm_rules": _num(rate(side, "validity_arm_rules")),
                        "validity": _num(rate(side, "validity")),
                        "grounding_reject_rate": _num(rate(side, "grounding_reject_rate")),
                    }
                )
    return {
        "note": AUDIT_NOTE,
        "before": "validity_arm_rules",
        "after": "validity",
        "arms": arms,
        "paired": _paired(rows, AUDIT_METRICS, resamples, seed),
    }


def data_version(rows: Sequence[TwinDay], versions: dict[str, list[str]], outcomes: Sequence[dict]) -> str:
    """Hash of every input the snapshot reads; a new cycle or rebuilt view changes it."""
    payload = json.dumps(
        {
            "rows": [asdict(row) for row in rows],
            "versions": versions,
            "outcomes": list(outcomes),
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def build_snapshot(
    rows: Sequence[TwinDay],
    versions: dict[str, list[str]],
    outcomes: Sequence[dict],
    *,
    experiment_id: str,
    starting_cash: Decimal,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
    generated_at: datetime | None = None,
    git_hash: str | None = None,
) -> dict:
    if not rows:
        raise SnapshotError(f"no replay_t1 cycles for experiment {experiment_id}", 1)
    mixed = mixed_prompt_versions(versions)
    if mixed:
        raise SnapshotError(
            f"experiment {experiment_id} has more than one prompt_version for "
            f"{', '.join(sorted(mixed))}; the comparison is invalid",
            3,
        )
    days = sorted({row.session_date for row in rows})
    cost = sum((Decimal(row.cost_usd or 0) for row in rows), Decimal("0"))
    stamp = (generated_at or SystemClock(0).now()).astimezone(timezone.utc)
    snapshot = {
        "schema": SCHEMA,
        "meta": {
            "experiment_id": experiment_id,
            "generated_at": stamp.isoformat(timespec="seconds"),
            "git_hash": git_hash,
            "data_version": data_version(rows, versions, outcomes),
            "view": VIEW,
            "league_revision": LEAGUE_REVISION,
            "session_dates": {"first": days[0].isoformat(), "last": days[-1].isoformat(), "count": len(days)},
            "cycles": total(rows, "cycles"),
            "eligible": total(rows, "eligible"),
            "units": total(rows, "proposals1"),
            "excluded": {name: total(rows, name) for name in ("no_news", "infra", "no_call")},
            "cost_usd": _num(cost, 4),
            "cost_unknown_cycles": total(rows, "cost_unknown"),
            "prompt_versions": sorted({version for found in versions.values() for version in found}),
            "models": sorted({row.llm_model for row in rows}),
            "bootstrap": {
                "method": "percentile block bootstrap over session dates",
                "resamples": resamples,
                "seed": seed,
                "ci_level": CI_LEVEL,
                "min_ci_days": MIN_CI_DAYS,
            },
        },
        "definitions": DEFINITIONS,
        "paired_metrics": list(HEADLINE),
        "grounded_only_metrics": sorted(GROUNDED_ONLY_METRICS),
        "per_model": _per_model(rows),
        "per_twin": _twins(rows),
        "paired": _paired(rows, HEADLINE, resamples, seed),
        "daily": _daily(rows),
        "outcomes": _outcomes(outcomes),
        "audit": _audit(rows, resamples, seed),
        "pnl": _pnl(rows, starting_cash),
        "caveats": list(CAVEATS),
    }
    assert_aggregates_only(snapshot)
    return snapshot


def assert_aggregates_only(snapshot: dict) -> None:
    """Raise ValueError on a price, news or rationale key, or a long string outside caveats."""

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                lowered = str(key).lower()
                if lowered in FORBIDDEN_KEYS or any(part in lowered for part in FORBIDDEN_KEY_PARTS):
                    raise ValueError(f"forbidden key {path}.{key}")
                if path == "$" and key == "caveats":
                    continue
                walk(value, f"{path}.{key}")
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{path}[{index}]")
        elif isinstance(node, str) and len(node) > MAX_STRING:
            raise ValueError(f"string longer than {MAX_STRING} characters at {path}")

    walk(snapshot, "$")


def load_snapshot_inputs(session: Session, experiment_id: str) -> tuple[list[TwinDay], dict, list[dict]]:
    if not view_exists(session):
        raise SnapshotError(f"{VIEW} is missing: this database is below league revision 0009", 2)
    if not view_is_current(session):
        raise SnapshotError(f"{VIEW} predates league revision {LEAGUE_REVISION}; upgrade the league schema", 2)
    return (
        load_twin_days(session, experiment_id),
        prompt_versions(session, experiment_id),
        cycle_outcomes(session, experiment_id),
    )


def git_hash() -> str | None:
    root = Path(__file__).resolve().parents[3]
    try:
        found = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return found.stdout.strip() or None


class SnapshotCache:
    """Built snapshots keyed by experiment, data version, resamples and seed.

    The bootstrap is the slow part. A changed data version is a new key, and
    the oldest entry is dropped past ``limit``.
    """

    def __init__(self, limit: int = 8) -> None:
        self.limit = limit
        self._items: dict[tuple, dict] = {}
        self._lock = threading.Lock()
        self.builds = 0

    def get_or_build(self, key: tuple, build) -> dict:
        with self._lock:
            found = self._items.get(key)
            if found is not None:
                return found
            snapshot = build()
            self.builds += 1
            self._items[key] = snapshot
            while len(self._items) > self.limit:
                self._items.pop(next(iter(self._items)))
            return snapshot

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self.builds = 0
