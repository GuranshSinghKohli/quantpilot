"""Batch runner core: walk XNYS sessions in order under one dollar cap.

The script ``scripts/run_arena_batch.py`` supplies ``run_day``. This module
decides which days run, writes each day's report, and prints a cumulative
dollar line after each day.

- A day is finished when its report file ends with the completion marker.
  Resume skips finished days.
- A day whose run hit the dollar cap is written without the marker and the
  batch stops. The next run replays that day; the slot claims stop a second
  model call for a cycle that already ran.
- The reset runs once, before the first day, and only when no day of the
  window is finished.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Callable, Sequence

BATCH_MAX_USD = Decimal("2.00")
DONE_PREFIX = "batch_day_complete "


def batch_sessions(calendar, start: date, end: date) -> tuple[date, ...]:
    """XNYS sessions in ``[start, end]``, oldest first."""
    if end < start:
        raise ValueError("end is before start")
    found: list[date] = []
    cursor = start
    while cursor <= end:
        if calendar.session_bounds(cursor) is not None:
            found.append(cursor)
        cursor = date.fromordinal(cursor.toordinal() + 1)
    return tuple(found)


def report_dir(log_root: Path, experiment_id: str) -> Path:
    return Path(log_root) / "arena" / experiment_id


def report_path(log_root: Path, experiment_id: str, day: date) -> Path:
    return report_dir(log_root, experiment_id) / f"{day.isoformat()}.txt"


def is_finished(path: Path, day: date) -> bool:
    if not path.is_file():
        return False
    lines = path.read_text(encoding="utf-8").rstrip("\n").splitlines()
    return bool(lines) and lines[-1] == f"{DONE_PREFIX}{day.isoformat()}"


def write_report(path: Path, body: str, day: date, *, complete: bool) -> None:
    """Write through a temp file, so a crash leaves no half report that looks finished."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = body if body.endswith("\n") else body + "\n"
    if complete:
        text += f"{DONE_PREFIX}{day.isoformat()}\n"
    else:
        text += "batch_day_incomplete run_cap_reached\n"
    temp = path.with_suffix(".tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


@dataclass(frozen=True)
class DayResult:
    report: str
    stopped: bool


@dataclass(frozen=True)
class BatchOutcome:
    ran: tuple[date, ...]
    skipped: tuple[date, ...]
    stopped_on: date | None
    reset_applied: bool


def run_batch(
    days: Sequence[date],
    *,
    log_root: Path,
    experiment_id: str,
    run_day: Callable[[date], DayResult],
    spend,
    reset: Callable[[], None] | None = None,
    experiment_cost: Callable[[], Decimal] | None = None,
    echo: Callable[[str], None] = print,
) -> BatchOutcome:
    """Run each unfinished day in order. ``spend`` is the batch's one ``RunSpend``."""
    ordered = tuple(sorted(days))
    finished = [day for day in ordered if is_finished(report_path(log_root, experiment_id, day), day)]
    echo(f"run_cap_usd {spend.cap}")
    echo(f"days {len(ordered)} finished {len(finished)} to_run {len(ordered) - len(finished)}")
    reset_applied = False
    if reset is not None:
        if finished:
            echo(f"reset skipped: resume with {len(finished)} finished day(s)")
        else:
            reset()
            reset_applied = True
            echo("reset applied before the first day")
    ran: list[date] = []
    skipped: list[date] = []
    for day in ordered:
        path = report_path(log_root, experiment_id, day)
        if is_finished(path, day):
            skipped.append(day)
            echo(f"{day.isoformat()} skipped (finished)")
            continue
        if spend.stopped:
            echo(f"{day.isoformat()} not started: run cap reached")
            return BatchOutcome(tuple(ran), tuple(skipped), day, reset_applied)
        result = run_day(day)
        stopped = bool(result.stopped or spend.stopped)
        write_report(path, result.report, day, complete=not stopped)
        ran.append(day)
        line = f"{day.isoformat()} cumulative_usd {spend.spent} cap {spend.cap}"
        if experiment_cost is not None:
            line += f" experiment_total_usd {experiment_cost()}"
        echo(line)
        if stopped:
            echo(f"{day.isoformat()} stopped at the run cap; rerun resumes this day")
            return BatchOutcome(tuple(ran), tuple(skipped), day, reset_applied)
    return BatchOutcome(tuple(ran), tuple(skipped), None, reset_applied)
