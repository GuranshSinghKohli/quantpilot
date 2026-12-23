"""Read-only Eval Lab API. Same JSON as scripts/export_lab_snapshot.py.

The snapshot is built by ``app.league.lab_snapshot.build_snapshot`` and cached
per experiment and data version, so the 10,000-resample bootstrap runs once
per data change, not on every request. Needs the Postgres league schema at
revision 0013; any other database answers 503.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.league.config import LeagueSettings
from app.league.experiment import require_experiment_id
from app.league.lab_metrics import BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED, VIEW, view_exists, view_is_current
from app.league.lab_snapshot import (
    SnapshotCache,
    SnapshotError,
    build_snapshot,
    data_version,
    git_hash,
    load_snapshot_inputs,
)

router = APIRouter(prefix="/league/lab", tags=["league-lab"])
SNAPSHOT_CACHE = SnapshotCache()


def _require_view(session: Session) -> None:
    if session.get_bind().dialect.name != "postgresql":
        raise HTTPException(status_code=503, detail="the league lab needs the Postgres league schema")
    if not view_exists(session) or not view_is_current(session):
        raise HTTPException(status_code=503, detail=f"{VIEW} is missing or older than league revision 0013")


@router.get("/experiments")
def list_experiments(db: Session = Depends(get_db)) -> dict:
    _require_view(db)
    rows = db.execute(
        text(
            f"SELECT experiment_id, min(session_date) AS first, max(session_date) AS last, "
            f"count(DISTINCT session_date) AS sessions, sum(cycles) AS cycles "
            f"FROM {VIEW} WHERE experiment_id IS NOT NULL GROUP BY experiment_id ORDER BY experiment_id"
        )
    ).all()
    return {
        "experiments": [
            {
                "experiment_id": experiment,
                "first": first.isoformat(),
                "last": last.isoformat(),
                "sessions": int(sessions),
                "cycles": int(cycles),
            }
            for experiment, first, last, sessions, cycles in rows
        ]
    }


@router.get("/{experiment_id}/snapshot")
def experiment_snapshot(experiment_id: str, db: Session = Depends(get_db)) -> dict:
    try:
        experiment = require_experiment_id(experiment_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _require_view(db)
    try:
        rows, versions, outcomes = load_snapshot_inputs(db, experiment)
    except SnapshotError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not rows:
        raise HTTPException(status_code=404, detail=f"no replay_t1 cycles for experiment {experiment}")
    key = (experiment, data_version(rows, versions, outcomes), BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED)

    def build() -> dict:
        return build_snapshot(
            rows,
            versions,
            outcomes,
            experiment_id=experiment,
            starting_cash=LeagueSettings().STARTING_CASH,
            git_hash=git_hash(),
        )

    try:
        return SNAPSHOT_CACHE.get_or_build(key, build)
    except SnapshotError as exc:
        raise HTTPException(status_code=409 if exc.code == 3 else 404, detail=str(exc)) from exc
