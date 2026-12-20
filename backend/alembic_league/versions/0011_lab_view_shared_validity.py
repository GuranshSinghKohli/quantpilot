"""Lab view: comparable validity across grounded and ungrounded twins.

Recreates ``league.lab_twin_days`` with the 0010 buckets and every 0010 column,
and appends three attempt-1 counts per twin day:

- ``grounding1``: attempt-1 rejects whose code only the grounded validator can
  return (``GROUNDING_ONLY`` below, a copy of
  ``app.league.cycle.GROUNDING_ONLY_REJECTS``; a test keeps them equal).
- ``action_units1``: attempt-1 units that are not holds.
- ``action_passed1``: non-hold units that passed the shared checks, with a
  grounding-only reject counted as a pass. A hold always passes, so this is
  ``units - rejects + grounding - holds``.

``passed1`` is unchanged: it is the arm's own validator (``validity_arm_rules``).
Downgrade restores the 0010 view; no table row changes.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-19
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Sequence, Union

from alembic import op

revision: str = "0011"
down_revision: Union[str, Sequence[str], None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

VIEW = "league.lab_twin_days"

GROUNDING_ONLY = (
    "news_not_on_path",
    "path_bad_type",
    "path_edge_missing",
    "path_empty",
    "path_not_at_news",
    "path_not_at_ticker",
    "path_not_connected",
    "path_revisits",
    "path_self_hop",
    "path_too_long",
    "ticker_has_no_entity",
)

_CODES = ", ".join(f"'{code}'" for code in GROUNDING_ONLY)

_SQL = f"""
CREATE VIEW {VIEW} AS
WITH c AS (
    SELECT
        ac.id,
        ac.agent_id,
        ac.experiment_id,
        (ac.started_at AT TIME ZONE 'America/New_York')::date AS session_date,
        ac.status,
        ac.error,
        ac.attempts,
        ac.is_hold,
        ac.style_dropped,
        ac.cost_usd,
        ac.cost_status,
        jsonb_array_length(ac.rejection_reasons) AS final_rejects,
        (SELECT count(*) FROM jsonb_array_elements(ac.shadow_results) s
          WHERE s->>'attempt' = '1') AS shadow1,
        (SELECT count(*) FROM jsonb_array_elements(ac.shadow_results) s
          WHERE s->>'attempt' = '1' AND s->>'status' = 'linked') AS linked1,
        (SELECT count(*) FROM jsonb_array_elements(ac.shadow_results) s
          WHERE s->>'attempt' = '1' AND s->>'status' = 'unlinked') AS unlinked1,
        (SELECT count(*) FROM jsonb_array_elements(ac.shadow_results) s
          WHERE s->>'attempt' = '1' AND s->>'status' = 'unknown') AS unknown1,
        jsonb_array_length(ac.first_attempt_rejects) AS rejects1,
        (SELECT count(*) FROM jsonb_array_elements(ac.first_attempt_rejects) r
          WHERE r->>'reason' = 'sell_not_held') AS sell_not_held1,
        (SELECT count(*) FROM jsonb_array_elements(ac.first_attempt_rejects) r
          WHERE r->>'reason' IN ('malformed_json', 'bad_size', 'bad_action', 'bad_confidence')
        ) AS format1,
        (SELECT count(*) FROM jsonb_array_elements(ac.first_attempt_rejects) r
          WHERE r->>'reason' IN (
              'momentum_20d_negative', 'contrarian_drop_under_5pct',
              'value_tilt_20d_above_25pct', 'news_older_than_24h')
        ) AS style1,
        (SELECT count(*) FROM jsonb_array_elements(ac.first_attempt_rejects) r
          WHERE r->>'reason' IN ({_CODES})) AS grounding1,
        (SELECT count(*) FROM jsonb_array_elements(ac.first_attempt_rejects) r
          WHERE r->>'reason' = 'malformed_json') AS malformed1,
        (SELECT count(*) FROM jsonb_array_elements(ac.first_attempt_rejects) r
          WHERE r->>'reason' IN ('decoder_runaway', 'output_truncated')) AS runaway1,
        (SELECT count(*) FROM jsonb_array_elements(ac.attempts_raw) a,
                LATERAL jsonb_array_elements_text(
                    CASE WHEN jsonb_typeof(a->'actions') = 'array' THEN a->'actions'
                         ELSE '[]'::jsonb END) act
          WHERE a->>'attempt' = '1' AND act = 'hold') AS holds1
    FROM league.agent_cycles ac
    WHERE ac.run_mode = 'replay_t1'
),
k AS (
    SELECT
        c.*,
        CASE
            WHEN c.error IN ('timeout', 'provider', 'auth', 'rate_limit', 'budget_exhausted',
                             'run_budget', 'graph_unavailable', 'decoder_runaway',
                             'output_truncated')
                 OR c.runaway1 > 0 THEN 'infra'
            WHEN c.error = 'no_news' THEN 'no_news'
            WHEN c.attempts = 0 THEN 'no_call'
            ELSE 'eligible'
        END AS bucket,
        CASE
            WHEN c.malformed1 > 0 THEN 1
            WHEN c.shadow1 > 0 THEN c.shadow1
            ELSE 1
        END AS units,
        CASE
            WHEN c.malformed1 = 0 AND c.shadow1 = 0 THEN 1
            ELSE c.holds1
        END AS holds
    FROM c
)
SELECT
    k.experiment_id,
    k.session_date,
    a.id AS agent_id,
    a.name AS agent_name,
    a.llm_model,
    a.style,
    a.risk_level,
    a.grounding_enabled,
    count(*) AS cycles,
    count(*) FILTER (WHERE k.bucket = 'no_news') AS no_news,
    count(*) FILTER (WHERE k.bucket = 'infra') AS infra,
    count(*) FILTER (WHERE k.bucket = 'no_call') AS no_call,
    count(*) FILTER (WHERE k.bucket = 'eligible') AS eligible,
    coalesce(sum(k.units) FILTER (WHERE k.bucket = 'eligible'), 0) AS proposals1,
    coalesce(sum(k.units - k.rejects1) FILTER (WHERE k.bucket = 'eligible'), 0) AS passed1,
    coalesce(sum(k.linked1) FILTER (WHERE k.bucket = 'eligible'), 0) AS linked1,
    coalesce(sum(k.unlinked1) FILTER (WHERE k.bucket = 'eligible'), 0) AS unlinked1,
    coalesce(sum(k.unknown1) FILTER (WHERE k.bucket = 'eligible'), 0) AS unknown1,
    coalesce(sum(k.sell_not_held1) FILTER (WHERE k.bucket = 'eligible'), 0) AS sell_not_held1,
    coalesce(sum(k.format1) FILTER (WHERE k.bucket = 'eligible'), 0) AS format1,
    coalesce(sum(k.style1) FILTER (WHERE k.bucket = 'eligible'), 0) AS style1,
    coalesce(sum(k.holds) FILTER (WHERE k.bucket = 'eligible'), 0) AS holds1,
    count(*) FILTER (
        WHERE k.bucket = 'eligible' AND k.rejects1 > 0 AND k.attempts >= 2
    ) AS retried,
    count(*) FILTER (
        WHERE k.bucket = 'eligible' AND k.rejects1 > 0 AND k.attempts >= 2
          AND k.status = 'completed' AND k.error IS NULL
          AND k.final_rejects = 0 AND NOT k.style_dropped
    ) AS recovered,
    coalesce(sum(k.cost_usd), 0) AS cost_usd,
    count(*) FILTER (WHERE k.cost_status = 'unknown' AND k.attempts > 0) AS cost_unknown,
    (SELECT es.equity
       FROM league.portfolios p
       JOIN league.equity_snapshots es ON es.portfolio_id = p.id
      WHERE p.agent_id = a.id AND p.kind = 'actual'
        AND p.experiment_id = k.experiment_id
        AND (es.t AT TIME ZONE 'America/New_York')::date = k.session_date
      ORDER BY es.t DESC
      LIMIT 1) AS equity_close,
    coalesce(sum(k.grounding1) FILTER (WHERE k.bucket = 'eligible'), 0) AS grounding1,
    coalesce(sum(k.units - k.holds) FILTER (WHERE k.bucket = 'eligible'), 0) AS action_units1,
    coalesce(sum(k.units - k.rejects1 + k.grounding1 - k.holds)
             FILTER (WHERE k.bucket = 'eligible'), 0) AS action_passed1
FROM k
JOIN league.agents a ON a.id = k.agent_id
GROUP BY k.experiment_id, k.session_date, a.id, a.name, a.llm_model, a.style,
         a.risk_level, a.grounding_enabled
"""


def _sql_0010() -> str:
    path = Path(__file__).with_name("0010_lab_view_output_truncated.py")
    spec = importlib.util.spec_from_file_location("league_0010_lab_view", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    _view, base = module._sql_0009()
    return module._sql_0010(base)


def upgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS {VIEW}")
    op.execute(_SQL)


def downgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS {VIEW}")
    op.execute(_sql_0010())
