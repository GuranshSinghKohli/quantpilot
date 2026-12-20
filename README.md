# QuantPilot

**A stock-intelligence platform plus a controlled experiment on whether a knowledge graph keeps LLM trading agents honest.**

- **QuantPilot** is an evidence-driven stock-intelligence platform. Market and news data are ingested through Kafka, processed with PySpark, stored in Postgres, projected into a Neo4j company graph, researched by LangGraph agents and served by FastAPI.
- **Agent Arena + Eval Lab** runs grounded and ungrounded twin LLM agents (same model, style and rules; only the grounded twin sees Neo4j paths) as paper traders on a T+1 replay of real sessions, then compares them with paired statistics.
- **Headline result** ([docs/EVAL_RESULTS.md](./docs/EVAL_RESULTS.md)): grounding cut gpt-4o-mini's hallucinated sells about 60% (4.1% → 1.6% of trades, paired block-bootstrap 95% CI excludes zero). It also raised the hold rate from 25% to 56% and showed no effect on validity under the same rules.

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

The league decision cycle is plain Python, not LangGraph: gather context → propose orders (JSON schema) → validate → deterministic risk check → fill. The Eval Lab reads a Postgres view: a CLI summary, a read-only snapshot API (`GET /api/league/lab/…`) and the `/lab` dashboard, which renders a committed aggregate snapshot. Full design: [docs/QUANTPILOT_LEAGUE.md](./docs/QUANTPILOT_LEAGUE.md) and [ARCHITECTURE.md](./ARCHITECTURE.md).

## Tech stack

| Layer | Shipped in this repo |
|---|---|
| Ingestion | Kafka 4.3 (KRaft, `confluent-kafka`), Massive and SEC adapters, MinIO/S3 raw lake |
| Processing | PySpark 4.1 (`local[*]` in one container), pyarrow loader |
| Storage | PostgreSQL 16 + pgvector, SQLAlchemy 2, Alembic (two migration trees: `public` and `league`) |
| Graph | Neo4j 5.26 (projection of Postgres entities and relationships) |
| Agents | LangGraph 0.6 research graph; league agents call `openai/gpt-4o-mini` and Mistral Small 24B via OpenRouter, or Ollama locally |
| Simulation | XNYS calendar (`exchange-calendars`), next-bar fills, deterministic risk engine |
| API / UI | FastAPI 0.128, Next.js 14 + TypeScript + Tailwind research desk |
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
backend/alembic_league/  league schema migrations (0001 frozen; current head 0012)
backend/tests/           unit, integration (Postgres), kafka, s3, spark, neo4j tiers; unit/league
scripts/                 arena runners, backfills, graph seeding, lab summary
config/                  universe, themes, rosters, LLM prices
frontend/                Next.js research desk
mcp_server/              MCP tools (stdio)
evals/                   research-agent evaluation harness
infra/terraform/         AWS staging layout
docs/                    design docs, phase plans and results
```

## Quickstart

Requires Python 3.11, [uv](https://github.com/astral-sh/uv), and Docker. Compose Postgres is published on `127.0.0.1:5433`.

```bash
# 1. Environment
cd backend
uv venv --python 3.11 .venv
uv pip install -r requirements-dev.txt
cp .env.example .env           # DATABASE_URL=postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot
cd ..

# 2. Containers: Postgres 16 (pgvector) + Redis; quantpilot_test is created on first boot
POSTGRES_PORT=5433 make db
make graph-up                  # optional: developer Neo4j (needed only for live arena runs)

# 3. Migrations: public schema, then the league schema
make migrate
(cd backend && .venv/bin/alembic -c alembic_league.ini upgrade head)
```

Tests (League tests use `quantpilot_test` and refuse the dev database):

```bash
export T=postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test
DATABASE_URL=$T make migrate
(cd backend && .venv/bin/alembic -c alembic_league.ini -x url=$T upgrade head)
(cd backend && .venv/bin/python -m pytest tests/unit/league -q)
make test                                   # full backend suite; external tiers skip without their URLs
make test-integration TEST_DATABASE_URL=$T  # Postgres tier
```

One arena day as a dry run (hold-only fake model, no Massive or LLM calls, no Neo4j), then its lab summary:

```bash
DATABASE_URL=$T backend/.venv/bin/python scripts/run_arena_day.py --experiment demo --date 2026-11-20 --dry-run
backend/.venv/bin/python scripts/print_lab_summary.py --experiment demo --database-url $T
```

On an empty test database every slot is `no_news`, so the summary shows zero eligible cycles. The eval-v3 numbers come from `print_lab_summary.py --experiment eval-v3` on a dev database that holds the run; market data and run rows are not committed. Live runs (`scripts/run_arena_batch.py`) need Massive and OpenRouter keys and the seeded graph; see [docs/QUANTPILOT_LEAGUE.md](./docs/QUANTPILOT_LEAGUE.md#11-evaluation-lab).

Research desk: `make api` (port 8000, docs at `/docs`) and `cd frontend && npm install && npm run dev` (port 3000).

## How the evaluation works

1. **Twins:** 12 agents = 2 models × 3 styles × {grounded, ungrounded}. A pair shares model, style, risk, news, starting cash and seed. Only the grounded twin sees Neo4j candidate paths and must cite one.
2. **Unit:** one attempt-1 proposal (holds included), scored by the same deterministic validator, risk engine and fill simulator on both arms; infra failures are excluded and counted.
3. **Metrics:** validity on shared checks, hold rate, unsupported-claim rate (shadow graph link for the ungrounded arm), state hallucination (selling a ticker not held), format errors.
4. **Statistics:** grounded minus ungrounded per session date, percentile block bootstrap over dates (10,000 resamples, fixed seed, 95% CI).
5. **Run:** eval-v3, 30 XNYS sessions (2026-10-16 to 2026-11-27), T+1 replay, $2.32 of model spend.

## Eval Lab dashboard

![Eval Lab /lab page: headline, gpt-4o-mini tiles, forest plot of paired differences, daily trend, cycle outcomes, self-audit and twin table](./docs/img/lab-desktop.png)

`/lab` shows the eval-v3 results: the gpt-4o-mini headline and tiles, a forest plot of every paired difference with 95% CIs (all pairs or per model), daily per-arm trends, cycle outcomes (ok, format errors, infrastructure losses), the validity self-audit, the twin table and the caveats. Every number comes from [`frontend/public/data/lab/eval-v3.json`](./frontend/public/data/lab/eval-v3.json), an aggregate-only snapshot (no news text, prices or ticker rows; a test enforces this). P&L appears only in the twin table, labelled descriptive with no CI. Mobile view: [docs/img/lab-mobile.png](./docs/img/lab-mobile.png).

```bash
cd frontend && npm install && npm run dev    # http://localhost:3000/lab, reads the committed snapshot; no backend needed
npm test                                     # lib/lab formatters + the page rendered from the committed snapshot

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
