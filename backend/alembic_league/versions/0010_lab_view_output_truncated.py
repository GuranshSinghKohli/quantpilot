"""Lab view: output_truncated is an engine failure, like decoder_runaway.

Recreates ``league.lab_twin_days`` from the 0009 definition with two changes:

- a final error of ``output_truncated`` puts the cycle in the ``infra`` bucket;
- an attempt-1 reject of ``output_truncated`` does the same as an attempt-1
  ``decoder_runaway``, so the cycle leaves every rate denominator.

Columns are unchanged. Downgrade restores the 0009 view; no table row changes.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-13
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Sequence, Union

from alembic import op

revision: str = "0010"
down_revision: Union[str, Sequence[str], None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _sql_0009() -> tuple[str, str]:
    path = Path(__file__).with_name("0009_lab_twin_days.py")
    spec = importlib.util.spec_from_file_location("league_0009_lab_twin_days", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module.VIEW, module._SQL


def _replace_once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise RuntimeError(f"0009 view text changed; expected one {old!r}")
    return text.replace(old, new)


def _sql_0010(base: str) -> str:
    sql = _replace_once(
        base,
        "WHERE r->>'reason' = 'decoder_runaway') AS runaway1",
        "WHERE r->>'reason' IN ('decoder_runaway', 'output_truncated')) AS runaway1",
    )
    return _replace_once(
        sql,
        "'run_budget', 'graph_unavailable', 'decoder_runaway')",
        "'run_budget', 'graph_unavailable', 'decoder_runaway',\n"
        "                             'output_truncated')",
    )


def upgrade() -> None:
    view, base = _sql_0009()
    op.execute(f"DROP VIEW IF EXISTS {view}")
    op.execute(_sql_0010(base))


def downgrade() -> None:
    view, base = _sql_0009()
    op.execute(f"DROP VIEW IF EXISTS {view}")
    op.execute(base)
