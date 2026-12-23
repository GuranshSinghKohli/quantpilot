"""Append recorded attempt-one sell and non-hold counts to the lab view.

Malformed responses count toward action_units1 but contain no proposals.
The new denominators use recorded actions only, without changing any old column.
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def _previous_sql() -> str:
    path = Path(__file__).with_name("0012_lab_view_action_claims.py")
    spec = importlib.util.spec_from_file_location("league_0012_lab_view", path)
    assert spec and spec.loader
    previous = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(previous)
    return previous._sql_0012(previous._module_0011()._SQL)


def upgrade() -> None:
    sql = _previous_sql()
    source = "\n    FROM league.agent_cycles ac\n"
    group = "\nFROM k\n"
    if sql.count(source) != 1 or sql.count(group) != 1:
        raise RuntimeError("Unexpected 0012 lab view definition")
    sql = sql.replace(source, """,
        recorded.sells, recorded.nonholds
    FROM league.agent_cycles ac
    CROSS JOIN LATERAL (
        SELECT count(*) FILTER (WHERE act = 'sell') AS sells,
               count(*) FILTER (WHERE act <> 'hold') AS nonholds
        FROM jsonb_array_elements(ac.attempts_raw) t,
             LATERAL jsonb_array_elements_text(
                 CASE WHEN jsonb_typeof(t->'actions') = 'array' THEN t->'actions'
                      ELSE '[]'::jsonb END) act
        WHERE t->>'attempt' = '1'
    ) recorded
""")
    sql = sql.replace(group, """,
    coalesce(sum(k.sells) FILTER (WHERE k.bucket = 'eligible'), 0) AS sells1,
    coalesce(sum(k.nonholds) FILTER (WHERE k.bucket = 'eligible'), 0) AS nonholds1
FROM k
""")
    op.execute(sql.replace("CREATE VIEW ", "CREATE OR REPLACE VIEW ", 1))


def downgrade() -> None:
    op.execute("DROP VIEW league.lab_twin_days")
    op.execute(_previous_sql())
