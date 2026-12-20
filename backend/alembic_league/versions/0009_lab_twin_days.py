"""Lab results view: one row per twin per replay session date.

``league.lab_twin_days`` reads ``agent_cycles`` (``run_mode='replay_t1'``)
and counts attempt-1 outcomes per agent and New York session date. A reader
filters by ``experiment_id``. Rates, twin pairs, and the bootstrap are computed
in ``app.league.lab_metrics`` from these counts.

Buckets per cycle:

- ``infra``: the final error is timeout, provider, auth, rate_limit,
  budget_exhausted, run_budget, graph_unavailable, or decoder_runaway, or an
  attempt-1 reject is decoder_runaway.
- ``no_news``: an evaluation slot whose prompt held no news. No model call.
- ``no_call``: any other cycle with zero attempts (price_unavailable,
  event_cap, ...).
- ``eligible``: everything else. Only these enter the rate denominators.

An eligible cycle's attempt-1 proposals are its attempt-1 shadow rows. A
malformed attempt 1 counts as one failed proposal. An empty attempt-1 list
counts as one hold.

This revision adds a view only. Downgrade drops it; no table row changes.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-11
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0009"
down_revision: Union[str, Sequence[str], None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

VIEW = "league.lab_twin_days"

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
          WHERE r->>'reason' = 'malformed_json') AS malformed1,
        (SELECT count(*) FROM jsonb_array_elements(ac.first_attempt_rejects) r
          WHERE r->>'reason' = 'decoder_runaway') AS runaway1,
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
                             'run_budget', 'graph_unavailable', 'decoder_runaway')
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
      LIMIT 1) AS equity_close
FROM k
JOIN league.agents a ON a.id = k.agent_id
GROUP BY k.experiment_id, k.session_date, a.id, a.name, a.llm_model, a.style,
         a.risk_level, a.grounding_enabled
"""


def upgrade() -> None:
    op.execute(_SQL)


def downgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS {VIEW}")
