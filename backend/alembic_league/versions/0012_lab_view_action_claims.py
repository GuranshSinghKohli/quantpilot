"""Lab view: trade-only claim counts.

Recreates ``league.lab_twin_days`` from the 0011 definition and appends:

- ``action_linked1`` / ``action_unlinked1``: attempt-1 shadow rows whose proposal
  is not a hold. The n-th attempt-1 shadow row belongs to the n-th proposal, so
  its action is ``attempts_raw[attempt=1].actions[n]``. A row with no recorded
  action (cycles before Week 3) counts as non-hold, matching ``holds1``, which
  counts no hold there.

``action_state_hallucination`` needs no column: ``sell_not_held1 / action_units1``.
Downgrade restores the 0011 view; no table row changes.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-20
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Sequence, Union

from alembic import op

revision: str = "0012"
down_revision: Union[str, Sequence[str], None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _module_0011():
    path = Path(__file__).with_name("0011_lab_view_shared_validity.py")
    spec = importlib.util.spec_from_file_location("league_0011_lab_view", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _replace_once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise RuntimeError(f"0011 view text changed; expected one {old!r}")
    return text.replace(old, new)


def _action_shadow(status: str) -> str:
    return f"""(SELECT count(*) FROM (
            SELECT t.s, row_number() OVER (ORDER BY t.o) - 1 AS i
              FROM jsonb_array_elements(ac.shadow_results) WITH ORDINALITY AS t(s, o)
             WHERE t.s->>'attempt' = '1') x
          WHERE x.s->>'status' = '{status}'
            AND coalesce((SELECT a->'actions'->>(x.i::int)
                            FROM jsonb_array_elements(ac.attempts_raw) a
                           WHERE a->>'attempt' = '1'
                             AND jsonb_typeof(a->'actions') = 'array'
                           LIMIT 1), '') <> 'hold') AS action_{status}1,"""


def _sql_0012(base: str) -> str:
    sql = _replace_once(
        base,
        "    FROM league.agent_cycles ac\n    WHERE ac.run_mode = 'replay_t1'",
        "        " + _action_shadow("linked") + "\n        " + _action_shadow("unlinked").rstrip(",")
        + "\n    FROM league.agent_cycles ac\n    WHERE ac.run_mode = 'replay_t1'",
    )
    sql = _replace_once(
        sql,
        "          WHERE a->>'attempt' = '1' AND act = 'hold') AS holds1\n",
        "          WHERE a->>'attempt' = '1' AND act = 'hold') AS holds1,\n",
    )
    return _replace_once(
        sql,
        "AS action_passed1\nFROM k",
        "AS action_passed1,\n"
        "    coalesce(sum(k.action_linked1) FILTER (WHERE k.bucket = 'eligible'), 0) AS action_linked1,\n"
        "    coalesce(sum(k.action_unlinked1) FILTER (WHERE k.bucket = 'eligible'), 0) AS action_unlinked1\n"
        "FROM k",
    )


def upgrade() -> None:
    module = _module_0011()
    op.execute(f"DROP VIEW IF EXISTS {module.VIEW}")
    op.execute(_sql_0012(module._SQL))


def downgrade() -> None:
    module = _module_0011()
    op.execute(f"DROP VIEW IF EXISTS {module.VIEW}")
    op.execute(module._SQL)
