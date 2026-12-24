# Known issues

## Security

2026-12-23 — A full-history `gitleaks detect` scan of 138 commits reported three
`generic-api-key` matches, all in `4cf2b4e`. Manual review confirmed all three
were false positives: `owner_key=owner_key` passes a Python variable, not a
literal credential. No secrets were confirmed in those findings.

CI scans all fetched history with the [default rules](../.gitleaks.toml).
Only the [three reviewed fingerprints](../.gitleaksignore) are exempt. The
same code in a different commit is still checked.

## League replay: run one batch per experiment at a time

Before resuming, confirm the previous batch has stopped. `recover_interrupted` assumes it is the only writer for those books. It deletes `running` replay claims for the session that own no orders or rationales. A second batch can mistake an active claim for an interrupted one and run the same slot again.

## eval-v3: returns leak

Ungrounded twins saw returns for tickers reached by candidate graph paths even though they did not see those paths. The prompt now limits returns to news tickers, holdings and tickers on paths shown to that agent. The fix came after [eval-v3](./EVAL_RESULTS.md#limitations), so the original comparison still has this limitation.

## eval-v3: few accepted orders used graph paths

Only 12 accepted orders used a graph path across the 30 eval-v3 sessions (the sum of `grounding_kind path` counts in the daily reports). Direct news citations are counted separately. The grounded-versus-ungrounded comparison does not isolate the effect of following a graph path.

## Research cue extractor still matches substrings

`backend/app/graph/candidates.py` still treats relationship cues as substrings. A cue written as a string, or a short stem such as `invest` or `suppl`, matches inside unrelated words. League step 2.0f measured that approach on the stored news excerpts: 9,782 of 9,783 edges were spurious and were retracted. The arena graph is the GICS `COMPETES_WITH` graph only. News extraction is paused.

Not fixed here. Fix it on the research branch.

## Refactoring backlog

Audit baseline `d6b3285`, not a new scan after the route retirements. The 37 functions over 150 physical lines (27 Python, 10 TypeScript) include five migrations and two tests. The old `/investigate` entry point has since been retired. Keep frozen migrations intact.

The 20 matching body groups cover 60 definitions; the audit also found 27 repeated cross-file text blocks, including imports and fixtures. Check semantics before extracting helpers. The 49 unused-function candidates are static references only, not proof of dead code. Verify public APIs, framework hooks and dynamic imports before removal. The separate `frontend/components/motion-primitives/text-effect.tsx` shim had no incoming static imports.

<details>
<summary>Long functions (37)</summary>

```text
 453 backend/app/services/investigation_runner.py:75-527 run_investigation
 334 backend/alembic_league/versions/0001_league_schema.py:28-361 upgrade
 285 backend/alembic/versions/0003_core_foundation.py:27-311 upgrade
 261 backend/app/research/evaluate.py:165-425 score_cases
 240 backend/alembic/versions/0001_baseline.py:25-264 upgrade
 240 backend/app/jobs/investigation_sweep_job.py:37-276 run_investigation_sweep
 232 backend/app/league/cycle.py:1332-1563 _judge
 226 backend/app/league/replay_t1.py:359-584 run_replay_t1
 225 backend/app/league/cycle.py:957-1181 _run
 223 backend/app/agents/devils_advocate_agent.py:18-240 stress_test_leading
 210 backend/app/research/loadtest.py:1688-1897 run_load
 207 evals/score.py:28-234 score_replay
 196 backend/app/league/news_edges.py:708-903 reextract_stored
 191 backend/tests/unit/league/test_arena_reset.py:58-248 test_reset_restores_arena_cash_and_keeps_market_rows
 181 backend/tests/unit/league/test_day.py:87-267 test_one_session_keeps_36_slot_cycles_and_24_event_cycles
 177 backend/app/agents/investigation_verification_agent.py:17-193 verify_hypotheses
 174 backend/alembic/versions/0008_graph_foundation.py:35-208 upgrade
 174 backend/app/services/investigation_gate.py:124-297 evaluate_investigation_gate
 171 backend/app/graph/reconcile.py:320-490 repair
 166 scripts/run_arena_batch.py:102-267 main
 159 evals/replay.py:150-308 replay_case
 157 backend/alembic/versions/0005_ingestion_pipeline.py:26-182 upgrade
 157 backend/app/agents/investigation_planner_agent.py:106-262 plan_investigation
 157 backend/app/graph/reconcile.py:97-253 reconcile
 155 backend/app/services/investigation_runner.py:730-884 _evidence_from_tool
 152 backend/app/services/verification_engine.py:68-219 verify_investigation
 152 mcp_server/tools/browser_mcp.py:531-682 browser_find_document
 593 frontend/app/investigate/page.tsx:84-676 Home
 242 frontend/components/ReportDisplay.tsx:36-277 ReportDisplay
 228 frontend/components/lab/TrendChart.tsx:42-269 TrendChart
 221 frontend/components/lab/LabDashboard.tsx:172-392 LabDashboard
 202 frontend/components/research/ResearchDesk.tsx:48-249 ResearchDesk
 199 frontend/components/case/CausesColumn.tsx:31-229 CausesColumn
 198 frontend/components/InvestigationChatPanel.tsx:35-232 InvestigationChatPanel
 178 frontend/components/case/CaseHistory.tsx:34-211 CaseHistory
 168 frontend/components/lab/ForestPlot.tsx:78-245 ForestPlot
 153 frontend/components/AuthPanel.tsx:19-171 AuthPanel
```

</details>

<details>
<summary>Repeated function bodies (20)</summary>

```text
PY backend/app/graph/__main__.py:13 _sessions | backend/app/market/__main__.py:15 _sessions | backend/app/retrieval/__main__.py:12 _sessions
PY backend/app/league/sim/replay.py:325 _snapshot | backend/tests/unit/league/test_simulator_properties.py:345 _snapshot
PY backend/app/league/sim/replay.py:532 _system_sell_pending | backend/tests/unit/league/test_simulator_properties.py:414 _stop_already_pending
PY backend/app/research/loadtest.py:584 _aware | backend/app/research/worker.py:47 _aware
PY backend/app/research/quality.py:70 _Publisher.publish | backend/tests/unit/research/test_async.py:33 MemoryPublisher.publish
PY backend/app/services/evidence_assessment.py:12 _api_evidence_thin | backend/app/services/investigation_runner.py:716 _api_evidence_thin
PY backend/app/services/investigation_runner.py:1112 _human_window | backend/app/services/investigation_smart_summary.py:11 _human_window
PY backend/app/services/sec_edgar.py:38 _build_document_url | mcp_server/tools/sec_tools.py:19 _build_document_url
PY backend/tests/test_investigation_phase11.py:38 _auth_headers | backend/tests/test_investigation_phase12.py:47 _auth_headers
PY backend/tests/test_investigation_phase4_hypotheses.py:33 _move | backend/tests/test_investigation_phase5_evidence.py:104 _move | backend/tests/test_investigation_phase6_browser.py:45 _move | backend/tests/test_investigation_phase7_verification.py:127 _move
PY backend/tests/test_investigation_phase5_evidence.py:40 _item | backend/tests/test_investigation_phase7_verification.py:42 _item
PY backend/tests/unit/league/test_fills.py:82 league_session | backend/tests/unit/league/test_league_repo.py:197 league_session | backend/tests/unit/league/test_league_repo_rereview.py:30 league_session | backend/tests/unit/league/test_league_repo_review.py:43 league_session
PY backend/tests/unit/league/test_impact.py:96 league_conn | backend/tests/unit/league/test_league_adversarial.py:22 league_conn | backend/tests/unit/league/test_league_checks.py:108 league_conn
PY backend/tests/unit/league/test_lab_action_claims.py:153 test_0012_downgrade_restores_the_0011_view_and_upgrade_returns.columns | backend/tests/unit/league/test_lab_comparable.py:345 test_0011_downgrade_restores_the_0010_view_and_upgrade_returns.columns
PY backend/tests/unit/league/test_replay.py:32 _settings | scripts/replay_day.py:53 _settings
PY backend/tests/unit/league/test_replay.py:91 _run | backend/tests/unit/league/test_simulator_properties.py:267 _run
PY backend/tests/unit/league/test_replay.py:108 replay_engine | backend/tests/unit/league/test_simulator_properties.py:256 simulator_engine
PY backend/tests/unit/league/test_risk.py:35 _settings | backend/tests/unit/league/test_risk_review.py:32 _settings
PY backend/tests/unit/market/test_calculator.py:33 db | backend/tests/unit/market/test_event_candidates.py:29 db | backend/tests/unit/market/test_performance.py:24 db | backend/tests/unit/market/test_quality_and_api.py:24 db | backend/tests/unit/retrieval/test_documents_and_chunks.py:16 db | backend/tests/unit/retrieval/test_embeddings_and_search.py:17 db | backend/tests/unit/retrieval/test_package_and_failures.py:23 db | backend/tests/unit/retrieval/test_performance_and_eval.py:22 db
PY backend/tests/unit/research/test_agents.py:15 db | backend/tests/unit/research/test_api.py:17 db | backend/tests/unit/research/test_async.py:42 db | backend/tests/unit/research/test_determinism.py:16 db | backend/tests/unit/research/test_evaluate.py:11 db | backend/tests/unit/research/test_graph.py:16 db | backend/tests/unit/research/test_master.py:23 db | backend/tests/unit/research/test_planner.py:19 db | backend/tests/unit/research/test_quality.py:14 db | backend/tests/unit/research/test_tools.py:13 db
```

</details>

<details>
<summary>Unreferenced function candidates (49)</summary>

```text
backend/app/league/config.py:100 risk_limits
backend/app/league/impact.py:529 load_news_items
backend/app/league/impact.py:561 raw_scores
backend/app/league/jobs.py:54 reap
backend/app/league/jobs.py:60 republish_orders
backend/app/league/jobs.py:70 republish_impacts
backend/app/league/jobs.py:109 apply_corporate_actions
backend/app/league/jobs.py:301 write_leaderboard
backend/app/league/jobs.py:310 set_outbox_gauges
backend/app/league/news_edges.py:133 window_ending
backend/app/league/news_edges.py:159 matching_type
backend/app/league/schema_lock.py:43 unlock_for_migration
backend/app/memory/report_memory.py:87 schedule_persist
backend/app/pipeline/sources/registry.py:131 missing_config
backend/app/pipeline/spark/jobs/engine.py:151 partition_counts
backend/app/pipeline/spark/manifest.py:116 manifest_files
backend/app/repositories/_upsert.py:53 newest_per_key
backend/app/repositories/ingestion.py:254 existing_event_ids
backend/app/research/agents.py:230 maybe_refresh_documents
backend/app/research/graph.py:544 reset_research_graph
backend/app/research/submit.py:148 outbox_for
backend/app/research/tools.py:198 parse_uuid_list
backend/app/research/tools.py:208 parse_optional_dt
backend/app/security/llm_budget.py:31 current_budget
backend/app/security/llm_budget.py:58 budget_snapshot
backend/app/services/alert_store.py:79 mark_all_read
backend/app/services/company_memory.py:698 _active_same_theme
backend/app/services/move_detector.py:41 noise_threshold
backend/app/services/redis_store.py:126 quote_cache_key
backend/app/services/watchlist_store.py:40 list_watchlist_dicts
backend/app/services/watchlist_store.py:92 upsert_synced_positions
backend/app/services/watchlist_store.py:116 remove_holding
frontend/components/hud/primitives.tsx:43 SafeAreaBrackets
frontend/components/hud/primitives.tsx:47 ZebraRule
frontend/components/hud/primitives.tsx:334 RowChevron
frontend/components/motion-primitives/text-effect.tsx:6 TextEffect
frontend/components/ui/EmptyState.tsx:46 ErrorState
frontend/lib/api.ts:395 searchMemory
frontend/lib/api.ts:435 createInvestigation
frontend/lib/api.ts:464 sweepInvestigations
frontend/lib/api.ts:475 previewInvestigationTrigger
frontend/lib/api.ts:485 runInvestigation
frontend/lib/api.ts:499 addInvestigationEvidence
frontend/lib/api.ts:515 addInvestigationClaim
frontend/lib/api.ts:532 linkClaimEvidence
frontend/lib/api.ts:547 completeInvestigation
frontend/lib/api.ts:560 smartSummarizeInvestigation
frontend/lib/api.ts:605 fetchCompanyMemory
frontend/lib/theme.ts:36 resolveTheme
```

</details>
