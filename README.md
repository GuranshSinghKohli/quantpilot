# QuantPilot

**A stock-intelligence platform plus a controlled experiment on whether a knowledge graph keeps LLM trading agents honest.**

- **QuantPilot** is an evidence-driven stock-intelligence platform. Market and news data are ingested through Kafka, processed with PySpark, stored in Postgres, projected into a Neo4j company graph, researched by LangGraph agents and served by FastAPI.
- **Agent Arena + Eval Lab** runs grounded and ungrounded twin LLM agents (same model, style and rules; only the grounded twin sees Neo4j paths) as paper traders on a T+1 replay of real sessions, then compares them with paired statistics.

**[Headline result](./docs/EVAL_RESULTS.md#headline-gpt-4o-mini)**

In a grounded setup, gpt-4o-mini proposed selling stocks it didn't own far less often: 7.8% vs 27.5% of its sell proposals (paired 95% CI −28.8 to −10.0 pp).

> **Read this carefully**
>
> - This comparison is observational. Grounding also changed behaviour: gpt-4o-mini held about 2× as often and proposed fewer sells in total (115 vs 138), so its sells may be a different subset. Sells made up 21.0% vs 15.0% of non-hold proposals.
> - We chose the per-sell metric after the run.
> - `sell_not_held` counts only the first rejection reason. An earlier check can mask a sell of an unheld stock.
> - Only 12 accepted orders used graph paths across both models. This measures the grounded setup, not graph reasoning. The eval-v3 returns leak let ungrounded twins see returns for tickers reached through hidden paths.

Paired difference −19.7 pp, 95% CI [−28.8, −10.0] pp.

**Per trade (secondary):** The same errors accounted for 4.1% → 1.6% of all non-hold proposals (ungrounded → grounded). See the [confound check](./docs/EVAL_RESULTS.md#confound-check) for why the denominator matters.

Self-audit: an asymmetric validator (extra checks only the grounded arm could fail) created a false 17-point validity gap. Scoring both arms on shared checks fixed it, and the gap is now 0.6 pp ([details](./docs/EVAL_RESULTS.md#self-audit-the-17-point-gap-that-was-not-real)).

---

## Architecture

Two lanes share Postgres and Neo4j. The platform lane goes through Kafka and Spark. The league lane fetches Massive data directly into its own `league` schema and reads the Neo4j graph for grounding.

```mermaid
flowchart LR
  subgraph Sources
    MAS["Massive: news, daily + 1-min bars"]
    SEC["SEC company tickers"]
  end

  subgraph Platform["Platform lane (app/pipeline, app/research)"]
    PUB["tracked publisher"] --> KAF[("Kafka 4.3 (KRaft)")]
    KAF --> LW["lake-writer"] --> RAW[("MinIO / S3 raw lake")]
    RAW --> SPK["PySpark 4.1 batch"] --> PQ[("processed Parquet")]
    PQ --> LOAD["canonical loader"] --> PG[("Postgres public: companies, bars, news, entities, relationships")]
    PG --> PROJ["graph projector"] --> NEO[("Neo4j 5 company graph")]
    PG --> RES["LangGraph research agents"]
    RES --> API["FastAPI /api/*"]
  end

  subgraph League["League lane (app/league)"]
    LB[("Postgres league: bars, daily_closes, impact_events")]
    CYC["decision cycle (cycle.py): grounded / ungrounded twins via OpenRouter"]
    RISK["risk engine (sim/risk.py)"] --> FILL["fill simulator (sim/fills.py)"]
    VIEW[("view league.lab_twin_days")] --> LAB["lab_metrics.py + print_lab_summary.py"]
    LAB --> SNAP["lab_snapshot.py: export script + GET /api/league/lab"]
    SNAP --> PAGE["Next.js /lab (committed eval-v3.json)"]
  end

  MAS --> PUB
  SEC --> PUB
  MAS --> LB
  LB --> CYC
  NEO -- "candidate paths (paths.py)" --> CYC
  CYC --> RISK
  FILL --> VIEW
  CYC -- "orders.proposed" --> KAF
  LB -- "events.impact" --> KAF
```

In eval-v3, the arena agents are Python agents calling OpenRouter with structured outputs (JSON Schema). Python gathers context, validates proposals, checks risk and simulates fills. **LangGraph powers the research agents**, not the arena. The Eval Lab reads a Postgres view through a CLI summary and a read-only snapshot API (`GET /api/league/lab/…`). The `/lab` dashboard defaults to a committed aggregate snapshot. Full design: [docs/QUANTPILOT_LEAGUE.md](./docs/QUANTPILOT_LEAGUE.md) and [ARCHITECTURE.md](./ARCHITECTURE.md).

## Tech stack

| Layer | Shipped in this repo |
|---|---|
| Ingestion | Kafka 4.3 decouples publishers from storage: the lake writer commits offsets after landing raw events in MinIO/S3 and recording them in Postgres. |
| Processing | PySpark 4.1 checks and deduplicates raw records in local batch jobs so the PyArrow loader can read validated Parquet. |
| Storage | PostgreSQL 16 + pgvector, SQLAlchemy 2, Alembic (two migration trees: `public` and `league`) |
| Graph | Neo4j 5.26 projects Postgres entities and relationships so the arena can find and verify paths from news to companies. |
| Research | LangGraph 0.6 coordinates planning, specialist research, claim verification and conflict resolution before assembling the report. |
| Arena | Python agents call `openai/gpt-4o-mini` and Mistral Small 24B through OpenRouter in eval-v3. Local runs also support Ollama. |
| Simulation | XNYS calendar (`exchange-calendars`), next-bar fills, deterministic risk engine |
| API / UI | FastAPI 0.128, Next.js 16 + React 19 + TypeScript + Tailwind: overview, research page and Eval Lab |
| Infra | Docker Compose profiles, Terraform for an AWS staging layout (`infra/terraform`), Prometheus `/metrics` |
| Quality | pytest, Hypothesis property tests for money code, GitHub Actions CI |

Not shipped: a standing Spark cluster, Airflow, Grafana, a live broker. The arena is paper trading only.

## Repo layout

```
backend/app/league/      Agent Arena: decision cycle, LLM client, simulator (sim/), lab metrics
backend/app/pipeline/    Kafka publisher, lake writer, Spark jobs, canonical loader, source adapters
backend/app/research/    LangGraph research agents, outbox worker, evaluation
backend/app/graph/       Entity resolution and the Postgres → Neo4j projector
backend/app/routers/     FastAPI routes
backend/alembic/         public schema migrations
backend/alembic_league/  league schema migrations (0001 frozen; current head 0014)
backend/tests/           unit, integration (Postgres), kafka, s3, spark, neo4j tiers; unit/league
scripts/                 arena runners, backfills, graph seeding, lab summary
config/                  universe, themes, rosters, LLM prices
frontend/                Next.js app: / overview, /research, /lab
mcp_server/              MCP tools (stdio)
evals/                   research-agent evaluation harness
infra/terraform/         AWS staging layout
docs/                    design docs, phase plans and results
```

## Quickstart

Requires Python 3.11, [uv](https://github.com/astral-sh/uv), Make, Docker Compose v2+ and Node.js 24 with npm (matching CI and Docker). Start at the repo root. Postgres and Redis use localhost ports 5433 and 6379; the test graph uses 7688 and 7478. Reuse existing healthy project containers instead of launching a second stack on the same ports.

```bash
# 1. Environment
cd backend
uv venv --python 3.11 .venv
uv pip install -r requirements-dev.txt
cp .env.example .env           # DATABASE_URL=postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot
cd ..

# 2. Containers: Postgres 16 (pgvector) + Redis; quantpilot_test is created on first boot
export POSTGRES_PORT=5433
make db
docker compose up -d --wait postgres redis
```

League tests use `quantpilot_test` for Postgres and a separate disposable Neo4j on
`127.0.0.1:7688` for graph paths. Start that graph before pytest: the path tests
skip locally if it is offline and fail in CI. The developer graph on port 7687 is not a substitute.
These steps migrate only `quantpilot_test`. The integration tier starts a second, disposable
pgvector container on a free loopback port and verifies the original League tables and FKs survive.

```bash
export T=postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test
export DATABASE_URL="$T"
docker compose --env-file /dev/null -f docker-compose.yml --profile league-graph up -d --wait --wait-timeout 120 --no-deps --no-recreate neo4j-league
DATABASE_URL=$T make migrate
(cd backend && .venv/bin/alembic -c alembic_league.ini -x url=$T upgrade head)
(cd backend && LEAGUE_TEST_DATABASE_URL=$T .venv/bin/python -m pytest tests/unit/league -v -rs)
make test                                   # full backend suite; external tiers skip without their URLs
make test-integration TEST_DATABASE_URL=$T  # Postgres tier
```

One arena day as a dry run (hold-only fake model, no Massive or LLM calls, no Neo4j), then its lab summary:

```bash
DATABASE_URL=$T backend/.venv/bin/python scripts/run_arena_day.py --experiment demo --date 2026-11-20 --dry-run
backend/.venv/bin/python scripts/print_lab_summary.py --experiment demo --database-url $T
```

On an empty test database every slot is `no_news`, so the summary shows zero eligible cycles. The eval-v3 numbers come from `print_lab_summary.py --experiment eval-v3` on a dev database that holds the run; market data and run rows are not committed. Live runs (`scripts/run_arena_batch.py`) need Massive and OpenRouter keys and the seeded graph; see [docs/QUANTPILOT_LEAGUE.md](./docs/QUANTPILOT_LEAGUE.md#11-evaluation-lab).

### Research page and worker

FastAPI queues the job. A separate worker publishes the Postgres outbox and consumes the Kafka request to run LangGraph. A healthy `/health` alone does not mean jobs will finish. For a local demo, use the migrated test database above and fake model providers; no API keys are needed. An empty database has no research corpus.

Terminal 1, from the repo root (Kafka on port 9092):

```bash
docker compose --profile pipeline up -d --wait --no-deps kafka
export DATABASE_URL=postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test
export KAFKA_BOOTSTRAP_SERVERS=127.0.0.1:9092 LLM_PROVIDER=fake EMBEDDING_PROVIDER=fake
cd backend
.venv/bin/python -m app.pipeline kafka init
.venv/bin/python -m app.research worker
```

Leave the worker running (it waits silently when idle). Terminal 2, from the repo root:

```bash
export DATABASE_URL=postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test
export KAFKA_BOOTSTRAP_SERVERS=127.0.0.1:9092 LLM_PROVIDER=fake EMBEDDING_PROVIDER=fake
INVESTIGATIONS_SWEEP_ENABLED=false make api
```

Terminal 3: `cd frontend && npm ci && npm run dev`. Open http://localhost:3000/research; API docs are at http://localhost:8000/docs. Without the API, Research shows an offline state. `/` and `/lab` need no backend. Stop the foreground processes with Ctrl+C, then `docker compose --profile pipeline stop kafka`.

## How the evaluation works

1. **Twins:** 12 agents = 2 models × 3 styles × {grounded, ungrounded}. A pair shares model, style, risk, news, starting cash and seed. Only the grounded twin sees Neo4j candidate paths and must cite one.
2. **Unit:** one attempt-1 proposal (holds included), scored by the same deterministic validator, risk engine and fill simulator on both arms; infra failures are excluded and counted.
3. **Metrics:** validity on shared checks, hold rate, unsupported-claim rate (shadow graph link for the ungrounded arm), state hallucination (selling a ticker not held), format errors.
4. **Statistics:** grounded minus ungrounded per session date, percentile block bootstrap over dates (10,000 resamples, fixed seed, 95% CI).
5. **Run:** eval-v3, 30 XNYS sessions (2026-10-16 to 2026-11-27), T+1 replay. $2.32 for priced calls; 190 cycles unpriced (cost excluded).

## Guardrails

- **Output:** Both arms return structured proposals. Invalid replies get at most one correction before the validator drops invalid proposals.
- **Trading:** The paper simulator enforces cash, position and risk limits independently of the model.
- **Cost:** A daily token budget and a per-run dollar cap gate model calls.
- **Data:** The game clock limits which news, closed sessions and completed price bars agents can see.
- **Input:** Both arms treat escaped news as data, never instructions. Trades citing only flagged news are rejected. This [guard](./docs/QUANTPILOT_LEAGUE.md#87-guardrails) postdates eval-v3.

## Frontend

![Overview page: pitch, headline result card, research agent and Eval Lab cards, architecture lanes and tech stack](./docs/img/overview-desktop-light.png)

Three pages share one shell (left rail, bottom bar on mobile, a data-source chip and a light/dark theme toggle in the top bar). The light theme is the default; with no saved choice the page follows `prefers-color-scheme`.

- `/` Overview: the headline result computed from the snapshot, links to the research agent and the Eval Lab, the two-lane architecture and the stack split into shipped and not shipped.
- `/research`: the LangGraph research agent. Without a configured API the production build shows setup instructions and disables submit. With an API it checks `GET /health` first.
- `/lab`: the eval-v3 results.

![Eval Lab /lab page: question, answer, cost, KPI tiles, forest plot with tooltips, daily trend, cycle outcomes, self-audit, twin-test diagram and twin table](./docs/img/lab-desktop-light.png)

Full-size review cuts of the same page: [hero and KPIs](./docs/img/lab-desktop-light-top.png), [forest plot and daily trend](./docs/img/lab-desktop-light-middle.png), [self-audit and method](./docs/img/lab-desktop-light-bottom.png).

`/lab` opens on gpt-4o-mini. The forest plot starts with hallucinated sells per sell proposal, then per trade, followed by hold rate, trade validity and shared-rules validity. Select **Show all metrics** for sell share and the other rows, or switch models to compare results. Hover or focus a row for the arm rates, confidence interval and sample size. The tile sparklines and daily trend use the same trailing five-session average; faint dots show the daily rates.

For hallucinated sells, relative change is `(grounded rate − ungrounded rate) / ungrounded rate`, omitted when the baseline is zero or unavailable. The paired difference and its 95% CI remain in percentage points. A proposal is one first-attempt unit, including holds; a malformed reply counts as one failed unit and an empty list as one hold. Trade-only rates exclude holds. See the [full definitions](./docs/QUANTPILOT_LEAGUE.md#11-evaluation-lab).

The validity self-audit shows the effect of applying the same checks to both arms. Expand outcomes, method, the sortable twin table or caveats for details. P&L is descriptive only, with no CI. All results come from the [aggregate snapshot](./frontend/public/data/lab/eval-v3.json), which is tested to exclude news text, prices and ticker rows.

![Research page offline: the backend commands, a disabled submit and a link to the Eval Lab](./docs/img/research-desktop-light.png)

Dark theme: [overview](./docs/img/overview-desktop-dark.png), [lab](./docs/img/lab-desktop-dark.png), [research](./docs/img/research-desktop-dark.png). Mobile (390 px), light: [overview](./docs/img/overview-mobile-light.png), [lab](./docs/img/lab-mobile-light.png), [research](./docs/img/research-mobile-light.png); dark: [overview](./docs/img/overview-mobile-dark.png), [lab](./docs/img/lab-mobile-dark.png), [research](./docs/img/research-mobile-dark.png). Design tokens and components: [DESIGN.md](./DESIGN.md).

```bash
cd frontend && npm install && npm run dev    # http://localhost:3000/lab, reads the committed snapshot; no backend needed
npm test                                     # formatters, WCAG contrast of both themes, DOM tests (toggles, tooltips, offline state)
node qa/capture-lab.mjs                      # with `next start -p 3118`: screenshots to docs/img in both themes + axe WCAG 2.2 AA scan

# Live mode: the page fetches GET /api/league/lab/eval-v3/snapshot and falls back to the snapshot with a notice
NEXT_PUBLIC_LAB_SOURCE=api NEXT_PUBLIC_API_URL=http://127.0.0.1:8000 npm run dev

# Regenerate the snapshot from a database that holds the run (read-only; same builder as the API)
backend/.venv/bin/python scripts/export_lab_snapshot.py --experiment eval-v3 \
  --out frontend/public/data/lab/eval-v3.json
```

## Limitations

The run predates a returns-leak fix, covers 30 days with two small models, and replays today's universe into the past. The full list is in [EVAL_RESULTS: Limitations](./docs/EVAL_RESULTS.md#limitations).

## Disclaimer

Paper trading only, on simulated fills. Nothing here is financial advice or a recommendation to buy or sell any security.
