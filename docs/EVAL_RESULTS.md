# Evaluation results: grounded vs ungrounded twins (eval-v3)

eval-v3 is the final experiment of the Agent Arena Evaluation Lab. The paired results come from
`scripts/print_lab_summary.py --experiment eval-v3` against the dev database at league revision
0013 (view `league.lab_twin_days`). The holdings and graph-path checks use the underlying replay
records. The method and metric definitions are in
[QUANTPILOT_LEAGUE.md section 11](./QUANTPILOT_LEAGUE.md#11-evaluation-lab). This is paper trading
on a replay. It is not financial advice, and P&L is not a result.

## Setup

| Item | Value |
|---|---|
| Window | 30 XNYS sessions, 2026-10-16 to 2026-11-27 |
| Mode | T+1 replay of end-of-day Massive data, evaluation schedule (up to five slots per session, top-5 impact events per slot) |
| Roster | `config/arena_roster_cloud.csv`: 12 agents = 2 models × 3 styles (news_driven, momentum, contrarian) × grounded/ungrounded, risk `balanced`, $1,000 paper book each |
| Models | `openai/gpt-4o-mini`, `mistralai/mistral-small-24b-instruct-2501` (via OpenRouter) |
| Twins | A grounded agent is shown candidate Neo4j paths from the news to tickers and must cite a news id plus a valid path (or a direct news ticker). Its ungrounded twin gets the same news, book and rules with no paths; its claims are checked afterwards by a shadow graph link |
| Volume | 1,776 cycles, 1,585 eligible, 4,003 attempt-1 proposals; 191 infra cycles excluded (180 of them Mistral) |
| Cost | $2.32 for priced calls; 190 cycles unpriced (cost excluded) |
| Prompt versions | one per arm: `f1088e07…` grounded, `480d6328…` ungrounded |

The arena agents are Python agents calling OpenRouter with structured outputs (JSON Schema).
LangGraph powers the separate research agents. A **unit** is one attempt-1 proposal (holds included).
The risk engine and simulator are deterministic Python and the same for both arms.

## Headline: gpt-4o-mini

In a grounded setup, gpt-4o-mini proposed selling stocks it didn't own far less often: 7.8% vs 27.5% of its sell proposals (paired 95% CI −28.8 to −10.0 pp).

> **Read this carefully**
>
> - This comparison is observational. Grounding also changed behaviour: gpt-4o-mini held about 2× as often and proposed fewer sells in total (115 vs 138), so its sells may be a different subset. Sells made up 21.0% vs 15.0% of non-hold proposals.
> - We chose the per-sell metric after the run.
> - `sell_not_held` counts only the first rejection reason. An earlier check can mask a sell of an unheld stock.
> - Only 12 accepted orders used graph paths across both models. This measures the grounded setup, not graph reasoning. The eval-v3 returns leak let ungrounded twins see returns for tickers reached through hidden paths.

Paired difference −19.7 pp, 95% CI [−28.8, −10.0] pp.
The interval is for the absolute difference (grounded minus ungrounded), not the relative reduction.
The paired block bootstrap resamples whole session dates (10,000 resamples, seed 20261211).

| Metric | Grounded | Ungrounded | Difference | 95% CI |
|---|---|---|---|---|
| sell_state_hallucination (sells of a ticker not held / sell proposals) | 7.83% | 27.54% | −19.71 pp | [−28.75, −9.95] |
| action_state_hallucination (secondary: same errors per trade) | 1.64% | 4.13% | −2.49 pp | [−4.24, −0.75] |
| sell_share (sell proposals / recorded non-hold proposals) | 20.99% | 15.00% | +5.99 pp | [+0.40, +12.02] |
| hold_rate | 55.7% | 25.3% | +30.4 pp | [+25.6, +35.1] |
| validity (same rules for both arms) | 85.4% | 84.8% | +0.6 pp | [−2.9, +4.4] |
| action_validity (trades only, same rules) | 67.0% | 79.7% | −12.7 pp | [−18.6, −6.6] |
| action_unsupported_claim_rate | 53.6% | 48.7% | +5.0 pp | [−2.1, +12.0] |
| format_error | 0.0% | 0.0% | 0.0 pp | [0.0, 0.0] |

### Confound check

The secondary per-trade rate was 4.1% → 1.6% (ungrounded → grounded). The grounded arm proposed fewer sells in total, but sells accounted for a larger share of recorded non-hold proposals: 115/548 versus 138/920 (+6.0 pp, paired 95% CI [+0.4, +12.0] pp). Among sells, the first-reason counts were 9/115 grounded versus 38/138 ungrounded. The higher sell share does not tell us whether the two arms chose comparable opportunities to sell. These are first-attempt proposals, not executed orders.

### Holdings check: first reason vs any rejection reason

For each eligible eval-v3 attempt-1 sell, we checked whether the agent held the ticker **before**
the decision, regardless of which check rejected the proposal. We matched each recorded action to
its shadow ticker by position and summed buys minus sells in the agent's actual portfolio using
`fills.qty` only where `fills.filled_at < agent_cycles.started_at`. Replay processes fills **after**
the decisions at each slot, so same-slot fills do not count. No split affected these balances.

| Model | Arm | `sell_not_held` first / sells | Unheld under any rejection reason / sells |
|---|---|---|---|
| gpt-4o-mini | Grounded | 9/115 | 9/115 |
| gpt-4o-mini | Ungrounded | 38/138 | 38/138 |
| Mistral Small 24B | Grounded | 24/50 | 25/50 |
| Mistral Small 24B | Ungrounded | 26/51 | 26/51 |

All unheld sells were rejected. One grounded Mistral sell failed `ticker_not_in_universe` first.
The paired rates and intervals on this page use the first reason, not the broader check.

### Other findings

- Grounded gpt-4o-mini holds far more often (25.3% → 55.7%).
- On the same rules, validity shows no clear difference (+0.6 pp, interval includes zero).
- The trades a grounded agent does make pass the shared checks less often (−12.7 pp). Fewer
  trades, but not cleaner ones.

## Mistral Small 24B

| Metric | Difference | 95% CI |
|---|---|---|
| validity | −1.6 pp | [−7.5, +4.2] |
| hold_rate | 0.0 pp | [0.0, 0.0] (Mistral never held on either arm) |
| action_unsupported_claim_rate | −7.9 pp | [−15.7, −0.2] |
| action_state_hallucination | −0.8 pp | [−1.8, +0.2] |
| sell_state_hallucination | −2.98 pp | [−26.52, +21.26] |
| sell_share | −1.20 pp | [−3.66, +1.32] |

Grounding lowered Mistral's unsupported claims slightly (the interval barely excludes zero) and
had no clear effect on validity or hallucinated sells.
The per-sell comparison is 24/50 grounded versus 26/51 ungrounded. Sell share uses
50/826 versus 51/703: four malformed replies (three grounded, one ungrounded)
have no recorded action. They remain failures in the original trade metrics.

## Self-audit: the 17-point gap that was not real

The first version of `validity` scored each arm with its own validator. The grounded validator
has extra checks (graph path rules, `news_not_on_path`, `ticker_has_no_entity`) that an ungrounded
proposal can never fail. On that ruler gpt-4o-mini looked 17 points worse when grounded
(67.8% vs 84.8%). Most of the gap was the grounding-only rejects themselves (17.6% of grounded
units). Migration 0011 recomputes `validity` on the checks both arms share, counting a
grounding-only reject as a pass (`GROUNDING_ONLY_REJECTS` in `backend/app/league/cycle.py`, kept
equal to the view by a test). On that ruler the gap is +0.6 pp with an interval that includes
zero. The old number is still printed as `validity_arm_rules` and is not compared across arms.

## Limitations

- **Returns leak.** eval-v3 ran before the shown-paths prompt fix. Its returns block listed every
  candidate-path ticker for both arms, so ungrounded twins saw returns for graph-reached tickers
  whose paths they were not shown. The fix (returns only for news, held and shown-path tickers)
  landed after the run; no experiment has been run with it.
- **Small sample.** 30 sessions, one window, one run per twin. Results do not transfer to other
  periods or to larger models.
- **Two small, cheap models.** Mistral never holds, so its hold-rate comparison is empty.
- **Many comparisons.** Eight original paired metrics plus two post-hoc sell checks across three groups, with no multiple-comparison
  correction.
- **Infra exclusions.** The 191 excluded cycles comprise 152 rate limits, 34 timeouts,
  four provider errors and one truncated response.
- **Replay, not live.** T+1 replay of end-of-day data with simulated fills is not live trading.
  Provider seeds are not a determinism guarantee.
- **Universe and labels.** Today's constituents are replayed into the past (survivorship bias),
  and current GICS labels are backdated.
- **Model cutoffs.** gpt-4o-mini and Mistral Small cutoffs (2023-10) are vendor statements, not
  audits.
- **P&L.** Equity differences are path-dependent and printed without a CI. They are not a result.

## Reproduce

```bash
backend/.venv/bin/python scripts/print_lab_summary.py --experiment eval-v3
```

The script is read-only, accepts only a localhost database, and refuses a view older than league
revision 0013.
