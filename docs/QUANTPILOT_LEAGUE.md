# QuantPilot League — Design Doc

An AI agent arena on the research desk. A fixed roster of agents, each with $1,000 of paper money, trades the same US universe on the same days. A grounded agent must cite real news and a path through QuantPilot's knowledge graph. An ungrounded agent is the plain-LLM baseline: news only, no graph. The Evaluation Lab runs every config over the same historical bars and reports the difference.

Status: v1 design, arena pivot November 2026 · Owner: Guransh Singh Kohli · Last updated: 28 November 2026

This project is built to learn and for a portfolio. It does not have real users. There is no signup, no human league, and no player-facing game.

This file is the League spec and the single source of truth. In League instructions, "DESIGN.md" means this file. Root `DESIGN.md` is the QuantPilot UI design system. It stays untouched. The League frontend reuses that file's colors, typography, spacing, and components. The 3D and effects libraries below are additions on top of it, not replacements.

Arena pivot, November 2026. Section 6.2 is in migration 0001. That file is frozen. The dev database `quantpilot` was rebuilt from it once, then the 2026-11-24 fixture bars were loaded again. Later schema changes are new revisions.

- Removed from the product: human leagues, invite codes, league membership, player-facing seasons, achievements, XP, levels, the trophy room, approve mode, weekly recap cards and OG images, player onboarding, and a player-order UI.
- Kept in the simulator, already built and tested, and not exposed in the UI: `validate_player_order` and orders with `source = 'player'`.
- Added: the Agent Arena (section 1), the Evaluation Lab (section 11), per-cycle metrics (section 17), and the Week 4 screens (section 3).

Amendments recorded before Week 1 code, against the November 2026 PDF:

- All section 6 tables live in Postgres schema `league`. League migrations use their own Alembic version table, `league.alembic_version`, and never modify the `public` schema.
- There is no `league.users` and no Supabase Auth. `league.players` points at the existing `public.users` integer id. `league.portfolios` is the cash book, not the `public.portfolios` watchlist.
- League models use their own `MetaData(schema="league")` and the existing sync engine and session factory (`psycopg2`). No `asyncpg`. Database access goes through `backend/app/league/repo/`. Fill and risk are pure functions.
- Market data is Massive (formerly Polygon), the client QuantPilot already uses. Week 1 is the free Stocks Basic plan: historical 1-minute aggregates, 5 calls/minute. `DATA_DELAY_MINUTES` stays 0. Live play is later and would use Massive Starter with `DATA_DELAY_MINUTES=15`. There is no Alpaca client and no IEX latency check.
- One-minute bars are stored in `league.bars`. Redis keeps only the latest price. Fills use the first existing bar strictly after the order time.
- `league.rationales.system` defaults to false. Only the simulator may set it true. An empty graph path and empty news ids are allowed then. An ungrounded rationale (`grounding=false`) may also omit the graph path. It still needs real news ids. The UI labels system trades "Auto stop-loss".
- Tests and the one-day replay read `backend/tests/fixtures/universe_small.csv`. `scripts/build_universe.py` writes `config/universe.csv`. The loader path is `UNIVERSE_PATH`.

## 0. How to use this document

This is the single source of truth for building QuantPilot League. Follow it exactly. Ask instead of guessing when something is not specified here.

1. Do not invent APIs, endpoints, or library functions. If a third-party API behaves differently from what is written here, the official docs win — update this file.
2. Every number in this file is a default, stored in config (section 15), never hard-coded.
3. Paper money only. Nothing in this codebase may place real orders with a broker.
4. Section 19 lists everything that is explicitly out of scope for v1. Do not build it.

## 1. Product summary

### 1.1 What it is

QuantPilot League extends the existing research desk (Kafka + PySpark news pipelines, Neo4j company knowledge graph, LangGraph research agents, FastAPI, PostgreSQL) into an agent arena:

- A fixed roster of agent configs. Each config is one agent with its own $1,000 paper portfolio.
- Every agent trades the same universe on the same days. The scheduler runs them on every XNYS session.
- They are ranked live against each other and against SPY.
- A grounded trade shows the news ids and the graph path (for example TSMC —SUPPLIES→ NVIDIA —COMPETES_WITH→ AMD) as a 3D graph. An ungrounded trade shows the news ids and is marked `grounding=false`.
- The Evaluation Lab (section 11) runs the same configs over one historical window and stores the comparison. The main experiment is grounded versus ungrounded, same model and same style.

The roster is not the full cartesian product of every style, risk level, and model. That would spend the token budget on combinations the experiment does not need. The roster is a checked-in file, `config/arena_roster.csv`, with columns `name,style,risk_level,llm_model,grounding_enabled,interests`. Each grounded row has an ungrounded twin: the same style, risk level, model, and interests, with `grounding_enabled=false`. The checked-in file has 12 rows: `openai/gpt-4o-mini` and `meta-llama/llama-3.3-70b-instruct`, grounding on and off, and the styles `news_driven`, `momentum`, and `contrarian`. Risk is `balanced` on every row. `value_tilt` and `gpt-4.1-mini` are not in this file. `LEAGUE_ROSTER=free` selects `config/arena_roster_free.csv` instead: the same 12 twins on `ollama/qwen2.5:7b` and `ollama/llama3.1:8b`. `LEAGUE_ROSTER=cloud` selects `config/arena_roster_cloud.csv`: the same 12 twins on `openai/gpt-4o-mini` (pinned `openai`, the `/endpoints` row that lists `structured_outputs` and `max_tokens`, checked 2026-12-01) and `mistralai/mistral-small-24b-instruct-2501` (pinned `deepinfra/fp8`). `google/gemma-3-12b-it` stays in the price file and is off the roster: with `json_schema` on `deepinfra/bf16` it writes a JSON prefix and then whitespace until the token limit. An empty `LEAGUE_ROSTER` keeps `config/arena_roster.csv`. Both models have late-2023 cutoffs, so the open-weight versus frontier comparison is on the same knowledge window. Interests are the same on every row: all 26 theme ids in section 8.2. With that full set the interest filter is intentionally broad, so a grounded agent and its ungrounded twin differ only in grounding. Themes still drive event routing and the UI. The map names all 521 universe tickers (100%). A 2-hop walk on GICS `COMPETES_WITH` stays inside a sub-industry. The rows have to fit `AGENT_DAILY_TOKEN_BUDGET` and `MARKET_REQUESTS_PER_MINUTE`.

`style` is `news_driven`, `momentum`, `value_tilt`, or `contrarian` (section 8.5). `risk_level` is `conservative`, `balanced`, or `aggressive` (section 9). `grounding_enabled=true` means the cycle loads the Neo4j subgraph and a rationale is stored only when the graph path validates. `grounding_enabled=false` means news only. The graph-path requirement is off. The rationale is stored with `grounding=false`.

Both kinds still go through `apply_risk`. Both must cite news ids that exist, are not blank, and are not published after the game clock. A stop-loss is still `system=true` and is not an LLM rationale.

All of these agents belong to one system player and one arena league and season, so the foreign keys already in section 6 still resolve. That ownership is bookkeeping. It is not a human membership. Section 6.2 says what has to change so more than one agent can sit on that one player.

### 1.2 What makes it different from "an LLM picks stocks"

| Typical AI trading project | QuantPilot League |
| --- | --- |
| LLM says "buy X" with a vague reason | A grounded trade cites real news ids and a graph path checked against Neo4j. An ungrounded trade still cites real news ids, and the row is flagged |
| Fills at whatever price is convenient | Simulator: market hours, next-bar fills, slippage, no look-ahead |
| LLM controls position size | Deterministic risk engine (plain Python) has the final say |
| One demo prompt | A fixed roster, ranked against each other and against SPY, plus a paired grounded/ungrounded run |
| "It made money" claims | The lab reports return, Sharpe, and drawdown, including the losing windows, and it states the LLM-knowledge caveat (section 11) |

### 1.3 Who it is for

The author, as a learning project and a portfolio piece. There is no user account, no invite, and no launch to a club.

## 2. Core concepts and glossary

| Term | Definition |
| --- | --- |
| Arena | The one system league. Every roster agent trades inside it. |
| Roster | The checked-in list of agent configs. Not a user-built agent. |
| Agent | One config: style, risk level, LLM model, `grounding_enabled`, and interests. One paper portfolio. |
| Portfolio | Cash + positions for one agent. Starts at $1,000.00. The arena uses `kind = 'actual'` only. |
| Ghost portfolio | Still in the schema and the tests. The arena does not create one. It existed for a human-versus-agent view that this product does not have. |
| Player order | Still accepted by `validate_player_order` and by `source = 'player'`. Not exposed in the UI and not sent by the arena scheduler. |
| Decision cycle | One run of the agent: gather context → analyze → propose orders → validate → risk check → execute → explain. |
| Order | A request to buy or sell. Market orders only. |
| Fill | The simulated execution at one price and time. |
| Rationale | The explanation on an agent order: summary, news ids, graph path, confidence, and `grounding`. |
| Grounded | `grounding_enabled=true`. The path is required and checked against Neo4j. |
| Ungrounded | `grounding_enabled=false`. News only. The path may be empty. `rationales.grounding` is false. |
| Universe | Tradable tickers. Default: S&P 500 constituents plus the fixed ETF list, US only. |
| Game clock | The time the simulator treats as now. Real time minus `DATA_DELAY_MINUTES` (section 7.2). |
| Evaluation run | One lab job: every roster config, one historical window, one seed, stored results. |

## 3. User experience (screens and flows)

Week 4. No screen here is built. There is no onboarding and no form that creates an agent.

### 3.1 Screens

| Route | Screen | Purpose |
| --- | --- | --- |
| `/` | Landing | 3D market galaxy. Describes the arena. No sign-up |
| `/arena` | Leaderboard | Live rank of the roster against each other and against SPY |
| `/agents/[id]` | Agent | Equity curve vs SPY, positions, trade feed |
| `/trades/[id]` | Trade detail | Why this agent traded: summary, news, and the 3D graph when the rationale is grounded |
| `/evaluation` | Evaluation Lab | Stored runs. The grounded-versus-ungrounded table is the first view |
| `/evaluation/[id]` | One run | Per-config return vs SPY, Sharpe, max drawdown, trade count, validation rejects, unsupported-claim rate, cost, latency |

### 3.2 What is not on screen

Human leagues, invite codes, membership, player-facing seasons, achievements, XP, levels, a trophy room, approve mode, weekly recap cards, OG images, player onboarding, and a player-order ticket. `validate_player_order` stays in the simulator and is not called from the UI.

### 3.3 Config changes

The roster file is the config. Editing it is a code change, not a click in the app. A live agent does not change style, risk, model, or grounding in the middle of a session. The lab reads the same file, so a run names the roster it used.

### 3.4 Modes

- Grounded: the cycle loads candidate paths from Neo4j. A ticker that is the root or an affected ticker of a cited news item is grounded with an empty path (`grounding_kind = direct`). Any other ticker still needs a path (section 8.4).
- Ungrounded: the cycle does not load paths. Validation does not require a path. News rules still apply. The stored rationale has `grounding=false`.
- Execution is automatic after the risk check. There is no approve step. `pending_approval` stays in the status check so the existing tests still mean something. `create_order` does not write that status. The UI does not send it.

## 4. Tech stack

### 4.1 Existing QuantPilot components (keep)

| Component | Technology | Role in League |
| --- | --- | --- |
| Streaming | Kafka (local/dev: Redpanda, Kafka-API compatible) | Event backbone: news, prices, decisions, fills |
| Stream processing | PySpark Structured Streaming | News enrichment: entity linking (ticker detection), dedup, impact scoring |
| Knowledge graph | Neo4j (Python driver `neo4j`) | Companies, sectors, themes, supply/compete/invest relationships |
| Agents | LangGraph (`langgraph`) + `langchain-anthropic` or `langchain-openai` | Decision cycle graph |
| API | FastAPI + Uvicorn, Pydantic v2 | REST + WebSocket API |
| Database | PostgreSQL with SQLAlchemy 2.x (sync, psycopg2) + a separate Alembic env | Game state in schema `league` |

League models use `MetaData(schema="league")` and the app's single engine. `app.core.db` builds that engine from `DATABASE_URL` and exposes `SessionLocal`. `app.db.session` re-exports `SessionLocal`. League repository functions take the caller's `Session` from that factory and do not open a second engine. `asyncpg` is not a dependency. Local development sets `DATABASE_URL` to `postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot`.

### 4.2 New backend components

| Component | Technology | Why |
| --- | --- | --- |
| Market data | Massive (formerly Polygon) via the existing `SourceClient` | Week 1: Stocks Basic, historical 1-minute aggregates, 5 calls/minute. The League wrapper does not change `backend/app/market/`. See 7.2. |
| Market calendar | `exchange_calendars`, exchange `XNYS`, offline | Session open/close, holidays, early closes. No network call. |
| News | Existing Massive news adapter (`NEWS_API_KEY`) | League does not add a second news vendor. |
| Cache / leaderboard / pub-sub | Redis (`redis` Python package, asyncio API) | Latest prices, the arena sorted set, pub/sub to the WebSocket hub, the lab's response cache |
| Scheduler | APScheduler (`apscheduler`, `AsyncIOScheduler`) | Decision cycles on each XNYS session, leaderboard snapshots, cycle metrics |
| Kafka client | `confluent-kafka` (or `aiokafka`) | Produce/consume from Python services |
| Auth | Existing QuantPilot auth (section 6.1) | The desk already has it. The arena UI is read-only and does not add accounts. Not wired in Week 1 or Week 2. |
| Analytics/maths | pandas, numpy | Metrics (returns, Sharpe, drawdown), backtests |
| HTTP client | httpx | External calls |
| Logging | structlog | Structured logs with `cycle_id`, `agent_id` |
| Testing / lint | pytest, pytest-asyncio, hypothesis, ruff, mypy | Quality |

### 4.3 Frontend core

The League UI follows root `DESIGN.md`: its colors, typography, spacing, and existing components. Packages in this table and in section 4.4 are additions. They do not replace that design system.

| Package | Purpose |
| --- | --- |
| `next` (16.x, App Router) + `react` / `react-dom` (19.x) + typescript | Framework |
| `tailwindcss` (v4) | Styling |
| shadcn/ui (installed via `npx shadcn@latest init`, components copied into the repo) | Accessible base components (Button, Dialog, Tabs, Table, Tooltip, Sheet) |
| `lucide-react` | Icons |
| `@tanstack/react-query` | Server state, caching, refetching |
| `zustand` | Client state (live prices, WebSocket status, UI) |
| Existing QuantPilot session | The desk's auth. The arena UI does not add a League account and does not add Supabase. |
| `date-fns` + `date-fns-tz` | Market-time formatting (America/New_York) |
| `clsx` + `tailwind-merge` | Class utilities (shadcn standard) |
| `sonner` | Toast when a roster agent fills |
| `cmdk` | Command palette (search tickers, jump to pages) |
| `vaul` | Mobile bottom-sheet drawers |

### 4.4 Frontend graphics, effects and 3D

| Package | Use it for | Notes |
| --- | --- | --- |
| `three` | 3D engine | Peer dependency of the R3F packages below |
| `@react-three/fiber` | React renderer for three.js | v9 pairs with React 19 |
| `@react-three/drei` | Helpers: `OrbitControls`, `Float`, `Text`, `Html`, `Environment`, `useGLTF`, `Instances`, `Sparkles`, `Stars` | Use `Instances` for the market galaxy (500+ stocks) |
| `@react-three/postprocessing` | Bloom, vignette, chromatic aberration | Bloom on glowing nodes in the galaxy |
| `react-force-graph-3d` | 3D graph on a grounded trade | Built on three.js; load with `next/dynamic` and `ssr: false`. An ungrounded trade does not mount it |
| `react-force-graph-2d` | 2D fallback for mobile / low-power devices | Same data format as 3D |
| `lightweight-charts` | TradingView-style candlestick and line charts (price, equity curve) | Client-only; create the chart in `useEffect` |
| `recharts` | Lab comparisons: grounded vs ungrounded, return and drawdown | |
| `motion` | Animations: page transitions, list reordering on the leaderboard, layout animations | The package formerly called `framer-motion`; import from `motion/react` |
| `gsap` + `@gsap/react` | Scroll-driven landing page sequences (`ScrollTrigger`) | Use the `useGSAP` hook for cleanup |
| `@number-flow/react` | Animated equity and rank on the arena board | |
| `@tsparticles/react` + `@tsparticles/slim` | Particle background on the arena leaderboard | Use the slim bundle. Not a season finale |
| `@lottiefiles/dotlottie-react` | Small vector animations (agent "thinking", empty states) | Use free LottieFiles assets; check each asset's license |
| Magic UI and Aceternity UI components | Copy-paste effect components (animated borders, shimmer buttons, marquee, spotlight cards) | Installed through the shadcn CLI registry or copied manually; they rely on `motion` and Tailwind |

3D and effects guidelines:

- Landing hero — "Market Galaxy": each universe stock is an instanced sphere (`drei` `Instances`); position by sector cluster, size by market cap, color by today's % change (green/red), bloom on big movers. Max ~600 instances.
- Trade detail — "Why did this agent trade?": for a grounded rationale, `react-force-graph-3d` shows the path (thick links, other neighbors dimmed). A node opens a side panel with the company and the cited news. An ungrounded rationale shows the news and the flag `grounding=false`. It does not draw an empty graph.
- Performance: all 3D components are lazy-loaded with `next/dynamic` (`ssr: false`); cap device pixel ratio at 2 (`<Canvas dpr={[1, 2]}>`); fall back to 2D on mobile or when WebGL is unavailable.
- Accessibility: honor `prefers-reduced-motion` (disable particles and auto-rotation; use `motion`'s `useReducedMotion`). All numbers shown in 3D must also be available as text.

Removed from this section because nothing left uses them: `canvas-confetti`, and the trophy-room `.glb` models (`useGLTF` on `drei` stays, because the galaxy still uses `drei`). `next/og` was in section 4.2 and is removed with the recap cards. `zod`, `react-hook-form`, and `@hookform/resolvers` were only there for onboarding and agent settings, so they are not in section 4.3.

### 4.5 Infrastructure and deployment

| Piece | Choice |
| --- | --- |
| Local dev | `docker compose` with: postgres, redis, redpanda, neo4j, api, workers |
| Backend deploy | One small VM (e.g. DigitalOcean / Hetzner / AWS Lightsail) running the same compose file; Caddy for HTTPS |
| Neo4j | Neo4j AuraDB Free or the self-hosted container |
| Frontend deploy | Vercel |
| CI | GitHub Actions: ruff, mypy, pytest, `next lint`, `tsc --noEmit`, `next build` |
| Secrets | `.env` files locally, provider secret stores in deploy; never commit keys |

## 5. System architecture

```
Sources
  market.bars
  news.raw
  events.impact
  agent.cycle
  orders.proposed
        Massive 1-min aggregates (historical in Week 1)  News sources
        Market data service                              News ingest
                    Kafka / Redpanda
                    PySpark enrichment → impact events
                    Neo4j graph
                    Scheduler
                    Agent workers (LangGraph)
                    Simulator (risk engine + fills)
                    PostgreSQL          Redis
                    FastAPI (REST + WebSocket)
                    Next.js app (3D + charts)
```

### 5.1 Services (processes)

| Service | Responsibilities | Scale (v1) |
| --- | --- | --- |
| api | REST endpoints, WebSocket hub, auth verification | 1 process |
| marketdata | Week 2+: pull 1-min bars for the universe on a schedule, under the Massive rate limit; upsert every fetched session bar into `league.bars` (section 7.2); write the latest price to Redis; publish `market.bars`. No WebSocket in Week 1. | 1 |
| news-ingest | Existing QuantPilot ingest; publishes `news.raw` | 1 |
| enrichment | Existing PySpark job, extended to output `events.impact` (section 8.3) | 1 |
| scheduler | Publishes `agent.cycle` at 10:00, 12:30, and 15:30 America/New_York when that instant is inside the XNYS session, and consumes `events.impact`. It commits the impact offset only after every `agent.cycle` publish has been acknowledged (`acks=all`, idempotent producer). It does not claim the cycle row. | 1 |
| agent-worker | Consumes `agent.cycle` (key `agent_id`). It commits that offset after the claim row commits, or after the claim finds the existing row. A redelivered impact event can publish the cycle again. The claim index stops a second model call. | 2–4 (horizontal) |
| simulator | Polls `league.orders` and calls `process_order`. It does not consume Kafka. It is the single writer for fills, stop-loss sells, and the daily equity snapshot. | exactly 1 |

### 5.2 Kafka topics

| Topic | Key | Value (JSON) | Producer → consumer |
| --- | --- | --- | --- |
| `market.bars` | ticker | `{ticker, t, o, h, l, c, v}` (1-min bar) | marketdata → simulator, enrichment |
| `news.raw` | news_id | `{id, source, url, title, body, published_at}` | news-ingest → enrichment |
| `news.enriched` | news_id | `{id, tickers[], themes[], sentiment, published_at}` | enrichment → agent-worker |
| `events.impact` | event_id | `{event_id, news_id, root_ticker, impact_score, affected:[{ticker, path_id, hops}]}` | league scorer → scheduler |
| `agent.cycle` | agent_id | `{agent_id, cycle_id, trigger: "scheduled"\|"event", event_id?}` | scheduler → agent-worker |
| `orders.proposed` | portfolio_id | `{order_id, portfolio_id, ticker, side, notional_usd, source: "agent", rationale_id}` | agent-worker → simulator |

The shipped fill path is `process_order` in `backend/app/league/sim/process.py`. It reads `league.orders` and `league.bars`. It does not consume `orders.proposed`, and it does not read `orders.kafka_published`. The cycle inserts the order with that flag false, publishes, then sets the flag. A false flag is republished. A fill does not wait for the flag.
| `orders.filled` | portfolio_id | `{order_id, fill_price, qty, filled_at}` | simulator → api (WebSocket fan-out) |

Keying by `portfolio_id` keeps all orders for one portfolio in order on one partition. The `events.impact` key is the UUID5 of the news id (`backend/app/league/impact.py`). A retry sends that same key and the same body. A consumer dedupes on `event_id`.

## 6. Data model (PostgreSQL)

All League tables live in schema `league`. Migrations live in `backend/alembic_league/` and record their revision in `league.alembic_version`. The env metadata is the League tables plus a one-column stub of `public.users`, so `players.user_id` resolves for `alembic check`. `include_object` ignores every object whose schema is not `league`, and the migration never alters `public`.

Migration `0001_league_schema.py` is frozen. `test_migration_0001_file_is_frozen` stores the SHA-256 of that file and fails if a byte changes. Do not edit the file and do not replace the hash. Every later schema change is a new revision (`0002`, `0003`, …) with a working `downgrade()`. The dev database was rebuilt from this frozen file once. A later rebuild is a user request, because a downgrade of `quantpilot` drops `league.bars`. QA keeps using `quantpilot_test`.

Both offline and online modes refuse before any SQL unless the URL's database name is `quantpilot` or `quantpilot_test`. Online mode then connects and also refuses unless `current_database()` is one of those two names and `public.users` exists. Only then does it create schema `league`. A localhost URL pointed at another database, such as `roadsafety`, is refused and leaves no `league` schema. League tests do not use the dev database. They read `LEAGUE_TEST_DATABASE_URL`, which defaults to `postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test`, and they refuse a URL whose database name is `quantpilot`. The QA downgrade and upgrade run on `quantpilot_test`, so they cannot drop `league.bars` in the dev database. There is still no `LEAGUE_DATABASE_URL`. Scripts such as the backfill and the replay use the app `DATABASE_URL`, which for local development is `quantpilot`.

League models declare `MetaData(schema="league")` and use the app's single engine through `SessionLocal` (`app.core.db.SessionLocal`, re-exported by `app.db.session`, psycopg2). There is no second engine and no `asyncpg`.

All League reads and writes go through `backend/app/league/repo/`. The fill engine and the risk engine are pure functions: values in, values out, no session. The simulator worker loads rows through the repository, calls those functions, and writes the results back through the repository.

Week 1 repository functions, all taking the caller's `Session` and none of them committing: `upsert_bars`, `first_bar_after`, `create_portfolio`, `get_portfolio`, `create_order`, `set_order_status`, and `record_fill(order_id, fill, commission)`. `record_fill` is the only public function that changes cash or positions. `_apply_fill` is private. Inside `session.begin_nested()` it locks the order, then the portfolio (`SELECT ... FOR UPDATE`, that order). Both selects set `populate_existing` so a row already in the session is overwritten with the committed values. It inserts the fill, sets `status` to `filled`, and applies the section 7.4 cash formulas. The caller commits. Before any cash math, `record_fill` quantizes `qty` to 6 decimal places with `ROUND_DOWN` for both buys and sells, and `price` to 4 decimal places with `ROUND_CEILING` on a buy and `ROUND_FLOOR` on a sell. If either quantized value is `<= 0`, it raises `FillNotPositive` and writes nothing. A raw `price <= 0` or `qty <= 0`, a `bar_time <= game_time`, and a negative commission (`InvalidCommission`) are also rejected before any write. Cash then uses those quantized inputs. Debits quantize to 4 decimal places with `ROUND_CEILING` and credits with `ROUND_FLOOR`. `positions.cost_basis` stores the unrounded product `qty * price` of those inputs. A buy adds that product. A partial sell sets `cost_basis` to `cost_basis * new_qty / old_qty`, kept at 10 decimal places. `avg_cost` is `cost_basis / qty`, `ROUND_HALF_EVEN` to 4 decimal places, recomputed from `cost_basis` on every fill. `filled`, `rejected`, `expired`, and `cancelled` are terminal. `set_order_status` may move `accepted` to `queued`, `rejected`, `expired`, or `cancelled`, and `queued` to `accepted`, `rejected`, `expired`, or `cancelled`. `process_order` locks the order the same way before it reads the status, and returns without writing when that status is no longer `accepted` or `queued`. Any other move raises `StatusTransitionNotAllowed`. Only `record_fill` may set `filled`. `create_order` does not accept `pending_approval`. Approve mode is not in the product. The status value stays in the check so the existing status tests still apply. A Hypothesis test of `record_fill` checks cash, quantity, and `avg_cost` on random buy and sell sequences. The default profile runs 20 examples. `HYPOTHESIS_PROFILE=thorough` runs 300. The test does not set its own example count, so the profile is what selects it.

`league.portfolios` is the paper cash book. It has nothing to do with `public.portfolios`, which is the existing watchlist.

All money is `NUMERIC(14,4)`. Quantities are `NUMERIC(18,6)` (fractional shares). All timestamps are `TIMESTAMPTZ` in UTC.

There is no `league.users` table and no Supabase user id.

The block below is migration 0001, including the arena columns. Tests rebuild `quantpilot_test` from this file. Gamification tables stay until a later cleanup migration.

```
league.players          (id UUID PK,
                         user_id INTEGER UNIQUE REFERENCES public.users(id),
                         display_name TEXT, avatar_id TEXT, xp INT DEFAULT 0,
                         created_at TIMESTAMPTZ)
league.leagues          (id UUID PK, name TEXT, is_public BOOL, invite_code TEXT UNIQUE NULL,
                         owner_id UUID FK players, max_members INT DEFAULT 50, created_at)
league.seasons          (id UUID PK, league_id UUID FK, number INT, starts_at TIMESTAMPTZ,
                         ends_at TIMESTAMPTZ, starting_cash NUMERIC(14,4) DEFAULT 1000,
                         status TEXT CHECK (status IN ('upcoming','active','finished')))
league.league_members   (league_id FK, player_id UUID FK players, joined_at,
                         PRIMARY KEY (league_id, player_id))
league.agents           (id UUID PK, player_id UUID FK players, league_id FK, name TEXT, risk_level TEXT,
                         style TEXT, llm_model TEXT NOT NULL DEFAULT 'unconfigured',
                         grounding_enabled BOOLEAN NOT NULL DEFAULT true,
                         interests TEXT[] DEFAULT '{}', excluded_tickers TEXT[] DEFAULT '{}',
                         excluded_sectors TEXT[] DEFAULT '{}', mode TEXT CHECK (mode IN ('autopilot','approve')),
                         config_version INT, created_at, UNIQUE (league_id, name))
league.agent_config_history (id UUID PK, agent_id FK, config JSONB, effective_from TIMESTAMPTZ)
league.portfolios       (id UUID PK, agent_id FK, season_id FK, kind TEXT CHECK (kind IN ('actual','ghost')),
                         cash NUMERIC(14,4) CHECK (cash >= 0), created_at,
                         UNIQUE (agent_id, season_id, kind))
league.positions        (portfolio_id FK, ticker TEXT, qty NUMERIC(18,6) CHECK (qty > 0),
                         avg_cost NUMERIC(14,4) CHECK (avg_cost >= 0),
                         cost_basis NUMERIC(28,10) NOT NULL CHECK (cost_basis >= 0),
                         updated_at, PRIMARY KEY (portfolio_id, ticker))
league.orders           (id UUID PK, portfolio_id FK, ticker TEXT, side TEXT CHECK (side IN ('buy','sell')),
                         notional_usd NUMERIC(14,4) NULL, qty NUMERIC(18,6) NULL,
                         CHECK ((notional_usd IS NULL OR notional_usd > 0)
                                AND (qty IS NULL OR qty > 0)
                                AND (notional_usd IS NOT NULL OR qty IS NOT NULL)),
                         source TEXT CHECK (source IN ('agent','player')),
                         status TEXT CHECK (status IN ('pending_approval','accepted','rejected',
                                'queued','filled','expired','cancelled')),
                         reject_reason TEXT NULL,
                         rationale_id UUID NULL FK rationales,
                         CHECK (source <> 'agent' OR rationale_id IS NOT NULL),
                         cycle_id UUID NULL,
                         created_at TIMESTAMPTZ, game_time TIMESTAMPTZ,
                         kafka_published BOOLEAN NOT NULL DEFAULT false)
league.fills            (id UUID PK, order_id FK UNIQUE, price NUMERIC(14,4) CHECK (price > 0),
                         qty NUMERIC(18,6) CHECK (qty > 0),
                         slippage_bps NUMERIC(6,2), bar_time TIMESTAMPTZ, filled_at TIMESTAMPTZ)
league.rationales       (id UUID PK, cycle_id UUID NULL, summary TEXT, confidence NUMERIC(3,2),
                         news_ids TEXT[] DEFAULT '{}', graph_path JSONB, validated BOOL,
                         system BOOLEAN NOT NULL DEFAULT false,
                         grounding BOOLEAN NOT NULL DEFAULT true, created_at,
                         CHECK (confidence >= 0 AND confidence <= 1),
                         CHECK (system OR (cardinality(news_ids) > 0
                                AND array_position(news_ids, NULL) IS NULL
                                AND NOT ('' = ANY(news_ids)))),
                         CHECK (system OR grounding = false OR jsonb_array_length(graph_path) > 0),
                         CHECK (system = true OR cycle_id IS NOT NULL))
league.agent_cycles     (id UUID PK, agent_id FK, trigger TEXT, event_id TEXT NULL,
                         started_at, finished_at TIMESTAMPTZ NULL, status TEXT,
                         tokens_in INT DEFAULT 0, tokens_out INT DEFAULT 0,
                         cost_usd NUMERIC(8,4) NULL,
                         cost_status TEXT NOT NULL DEFAULT 'unknown'
                            CHECK (cost_status IN ('reported', 'priced', 'unknown')),
                         CHECK ((cost_status = 'unknown' AND cost_usd IS NULL)
                            OR (cost_status IN ('reported', 'priced') AND cost_usd IS NOT NULL)),
                         CHECK (cost_usd IS NULL OR cost_usd >= 0),
                         latency_ms INT NULL,
                         proposals_made INT DEFAULT 0, proposals_rejected INT DEFAULT 0,
                         proposals_dropped INT DEFAULT 0,
                         rejection_reasons JSONB DEFAULT '[]', drop_reasons JSONB DEFAULT '[]',
                         error TEXT NULL,
                         prompt_version TEXT NOT NULL DEFAULT '',
                         cutoff_flag TEXT NULL
                            CHECK (cutoff_flag IS NULL OR cutoff_flag IN
                               ('ok', 'window_before_cutoff', 'not_documented')),
                         shadow_results JSONB NOT NULL DEFAULT '[]',
                         attempts INT NOT NULL DEFAULT 0 CHECK (attempts >= 0 AND attempts <= 2),
                         first_attempt_rejects JSONB NOT NULL DEFAULT '[]',
                         attempts_raw JSONB NOT NULL DEFAULT '[]'
                            CHECK (jsonb_typeof(attempts_raw) = 'array'),
                         is_hold BOOLEAN NOT NULL DEFAULT false,
                         UNIQUE (agent_id, event_id) WHERE event_id IS NOT NULL)
league.impact_events    (id UUID PK, news_article_id TEXT UNIQUE,
                         root_ticker TEXT, score NUMERIC(4,3) CHECK (score >= 0 AND score <= 1),
                         affected JSONB, published_at TIMESTAMPTZ, created_at TIMESTAMPTZ,
                         kafka_published BOOLEAN NOT NULL DEFAULT false)
league.equity_snapshots (portfolio_id FK, t TIMESTAMPTZ,
                         equity NUMERIC(14,4) CHECK (equity >= 0),
                         cash NUMERIC(14,4) CHECK (cash >= 0),
                         PRIMARY KEY (portfolio_id, t))
                         -- every 5 min during market hours + daily close
league.achievements     (id TEXT PK, name TEXT, description TEXT, xp INT, icon TEXT)
league.user_achievements(id UUID PK, player_id UUID FK players, achievement_id FK,
                         season_id FK NULL, unlocked_at,
                         UNIQUE (player_id, achievement_id, season_id) NULLS NOT DISTINCT)
league.bars             (ticker TEXT, t TIMESTAMPTZ,
                         o NUMERIC(14,4), h NUMERIC(14,4), l NUMERIC(14,4), c NUMERIC(14,4),
                         v NUMERIC(20,6), feed TEXT,
                         PRIMARY KEY (ticker, t))
```

`leagues.owner_id`, `league_members.player_id`, `agents.player_id`, and `user_achievements.player_id` reference `league.players(id)`. `players.user_id` is the only column that references `public.users(id)`. That foreign key does not change `public.users`.

`user_achievements.season_id` is nullable, so it cannot be part of the primary key (Postgres primary-key columns are `NOT NULL`). The row has its own `id UUID` primary key. Uniqueness is `UNIQUE (player_id, achievement_id, season_id) NULLS NOT DISTINCT`, which treats two rows with a null season as the same key. That clause exists in Postgres 15 and newer. The local Compose database reports `server_version` 16.15 (`PostgreSQL 16.15 (Debian 16.15-1.pgdg12+2)`). RDS `engine_version` is `16`. A server older than 15 would use two partial unique indexes instead: one on `(player_id, achievement_id) WHERE season_id IS NULL`, and one on `(player_id, achievement_id, season_id) WHERE season_id IS NOT NULL`.

`league.rationales.system` defaults to false. Who may set `system = true` is an application rule: only the stop-loss path. That ban is tested when the agent code exists (week 2). The database does not enforce it. `cycle_id` is nullable. The database requires `system = true OR cycle_id IS NOT NULL`, so a stop-loss row can omit the cycle and an agent rationale cannot.

A non-system rationale must have at least one news id, and none of those ids may be null or blank. Postgres enforces that with `system OR (cardinality(news_ids) > 0 AND array_position(news_ids, NULL) IS NULL AND NOT ('' = ANY(news_ids)))`. That check stays. An ungrounded agent is non-system, so it still has to cite real news ids. `grounding=false` does not relax it.

`ck_rationales_graph_or_system` allows an empty `graph_path` when `system` is true, when `grounding` is false and `grounding_kind` is null, or when `grounding` is true and `grounding_kind` is `direct`. A grounded path stores `grounding_kind = path` and a non-empty `graph_path`. `grounding` defaults to true, so a row that omits both the flag and the kind still needs a non-empty path when `system` is false. A stop-loss (`system=true`) may have an empty path. An ungrounded rationale (`grounding=false`) may have an empty path. Checking each edge against Neo4j is `backend/app/league/paths.py` (step 2.3), and only when `grounding` is true and the path is non-empty. The decision cycle in `backend/app/league/cycle.py` writes the rationale, copies `grounding` from the agent, stores `direct` or `path` on `grounding_kind`, and stores each hop's `relationship_id` on `graph_path`. `validated = true` on an agent rationale is also an application rule. The cycle never sets `system`. The UI labels system trades "Auto stop-loss" and does not draw a graph for them.

`agent_cycles.finished_at` is nullable while the cycle is running. `tokens_in`, `tokens_out`, `proposals_made`, `proposals_rejected`, and `proposals_dropped` default to 0. `cost_status` defaults to `unknown`, and `cost_usd` is null for that status. A reported or priced cost stores the amount, including a measured 0. `latency_ms` is null until the cycle finishes. `rejection_reasons` and `drop_reasons` default to `'[]'`. The text arrays `interests`, `excluded_tickers`, `excluded_sectors`, and `news_ids` default to `'{}'`. `agents.llm_model` defaults to `'unconfigured'`. `agents.grounding_enabled` defaults to true.

`league.impact_events` is migration 0002. `news_article_id` is the text id of the article. It is not a foreign key into `public`. `id` is the UUID5 of that news id, and it is the Kafka key. `affected` is a JSON array of `{ticker, path_id, hops, edge_ids}`. The wire message drops `edge_ids`. `created_at` is passed in by the caller. `kafka_published` is a send marker, not the idempotency guarantee. Revision 0001 rows whose `cost_usd` was the default 0 become `unknown` and null on upgrade, because that 0 was not a measured cost. A non-zero 0001 amount is kept and marked `priced`. Downgrade writes 0 back into a null cost, because 0001 cannot store the distinction.

`league.bars` is the durable 1-minute bar store. The marketdata poller upserts each fetched bar with `ON CONFLICT (ticker, t) DO NOTHING`. The repository reads this table for fills (section 7.4). Redis does not store the bar history. `league.bars.v` is `NUMERIC(20,6)`, the same width as `public.market_bars.volume` after migration 0013. Massive sends `v` as a fractional number. The column keeps that fraction. A bar is not dropped because its volume is not a whole share.

Invariants enforced by Postgres:

- `portfolios.cash >= 0`. `equity_snapshots.cash >= 0` and `equity_snapshots.equity >= 0`.
- `positions.qty > 0`, `positions.avg_cost >= 0`, and `positions.cost_basis >= 0`. `record_fill` deletes a position whose quantity reaches 0. The database also rejects storing `qty <= 0`.
- `fills.price > 0` and `fills.qty > 0`. At most one fill row per order (`order_id` is unique).
- An order has `notional_usd`, `qty`, or both. Each value that is present is `> 0`.
- `rationales.confidence` is from 0 through 1.
- `source = 'agent'` requires `rationale_id`, and that id references `league.rationales`. A player order may omit it.

Invariants enforced by application code, not by a constraint:

- `status = 'filled'` exists only together with its fill row. Only `record_fill` sets that status, and only inside the savepoint that also inserts the fill and updates cash and the position. `filled`, `rejected`, `expired`, and `cancelled` do not change again. `create_order` and `set_order_status` reject `filled`.
- `source = 'agent'` implies the referenced rationale has `validated = true`. Week 2.
- Only the stop-loss path sets `rationales.system = true`. Week 2.
- Each `graph_path` element is a real Neo4j edge. Week 2, and only when `grounding` is true.
- The arena calls `require_configured_model` before a cycle. `llm_model` of `'unconfigured'` or blank raises `UnconfiguredModel`. The database default is allowed as a stored value. The scheduler is Week 2. The gate is tested now.
- A rationale's `grounding` flag equals that agent's `grounding_enabled`. The database does not check this. `run_event_cycle` copies `agents.grounding_enabled` onto the rationale, and the cycle tests cover that insert.

### 6.2 Arena columns in 0001

Applied in `backend/alembic_league/versions/0001_league_schema.py`, which is now frozen (see the start of this section). The test database is rebuilt from that file. Inserts that omit the new columns still succeed, because each new column has a server default. The model omits the column or sends the default. It does not send NULL over the default.

- `agents.llm_model TEXT NOT NULL DEFAULT 'unconfigured'`
- `agents.grounding_enabled BOOLEAN NOT NULL DEFAULT true`
- `rationales.grounding BOOLEAN NOT NULL DEFAULT true`
- `ck_rationales_graph_or_system`: `system OR grounding = false OR jsonb_array_length(graph_path) > 0`
- `UNIQUE (league_id, name)` named `uq_agents_league_name`. This replaced `UNIQUE (player_id, league_id)`, so one system player can hold the roster. Names are unique inside one league.
- `agent_cycles.latency_ms INTEGER NULL`
- `agent_cycles.proposals_made`, `proposals_rejected`, `proposals_dropped` `INTEGER NOT NULL DEFAULT 0`
- `agent_cycles.rejection_reasons` and `drop_reasons` `JSONB NOT NULL DEFAULT '[]'`

`achievements`, `user_achievements`, `league_members`, `leagues.invite_code`, `players.xp`, `players.avatar_id`, `portfolios.kind = 'ghost'`, `orders.source = 'player'`, and `pending_approval` stay. `test_metadata_contains_only_league_tables` asserts that table set. The fingerprint test asserts `uq_user_achievements_player_achievement_season` is `NULLS NOT DISTINCT`. A later cleanup migration drops the unused gamification objects, and only after those tests are rewritten on purpose.

The arena seed, when it is built, is one `public.users` row, one `league.players` row (`display_name` Arena, `xp` 0, a placeholder `avatar_id`), one `league.leagues` row (name Arena, `invite_code` NULL, that player as owner), and one `league.seasons` row (`status` active, `starting_cash` 1000, no rollover). Each roster row is one `league.agents` row on that player and league, plus one `actual` portfolio. No `league_members` row. No ghost portfolio.

Evaluation result tables are a Week 3 migration. Adding them to 0001 would change the table set the migration test asserts.

### 6.1 Existing auth (reused by the desk, not by the arena)

QuantPilot already authenticates `public.users`. League does not add a second account system.

- `POST /auth/register` stores `public.users` (integer id, email, bcrypt password hash) and a `public.portfolios` watchlist row named "Default".
- `POST /auth/login` checks the password and returns an HS256 JWT. The `sub` claim is that integer user id. Expiry comes from `JWT_EXPIRE_DAYS`.
- Callers send `Authorization: Bearer <token>`. `get_current_user` loads `public.users` by that id. The reserved anonymous email is not a signed-in user.
- The arena seed inserts one `public.users` row and one `league.players` row for the system player (section 6.2). The UI does not register a person and does not look up a player from a JWT.

Week 1 does not add League routes. The arena does not add a signup route.

## 7. Market simulator

### 7.1 Universe

Default contents: current S&P 500 constituents plus these ETFs: SPY, QQQ, DIA, IWM, XLK, XLF, XLE, XLV, XLI, XLY, XLP, XLU, XLB, XLRE, XLC, SMH, TAN, ICLN.

The loader reads `UNIVERSE_PATH`. The default is `config/universe.csv`. Columns are exactly `ticker`, `name`, `sector`, and `market_cap`. A missing or extra column fails and the error names the columns. `market_cap` may be empty. The loader does not invent a market cap. The file is opened as `utf-8-sig`, and whitespace is stripped from headers and values. A ticker must match `^[A-Z][A-Z.]{0,5}$`, must not end with a dot, and is stored and looked up in that uppercase form. If the file is missing, the loader fails with an error that names the path. `load_universe` returns a frozen universe with lookup by ticker and by sector.

`backend/tests/fixtures/universe_small.csv` is the Week 1 fixture, about 25 liquid names across sectors. It includes AAPL, MSFT, NVDA, AMD, TSM, GOOGL, AMZN, META, JPM, XOM, UNH, TSLA, SPY, QQQ, XLK, and SMH. Tests and the one-day replay pass this path. It is not the arena universe. The arena universe is the file `scripts/build_universe.py` writes.

`scripts/build_universe.py` writes `config/universe.csv`:

- S&P 500 constituents and GICS sectors come from Wikipedia's "List of S&P 500 companies" table, read with `pandas.read_html`.
- The section 7.1 ETF list is appended.
- Tickers are normalized to Massive's symbol form. A hyphen becomes a dot (`BRK-B` → `BRK.B`).
- Each symbol is checked with Massive reference data (`GET /v3/reference/tickers/{ticker}`) through the same client as section 7.2. The script keeps a symbol only when Massive lists it as an active US stock or ETF. It calls no order method. This check is step 12, not step 10.
- Symbols that fail the check are printed and dropped.
- `market_cap` is left empty. The script does not look up or invent a market cap.
- It prints a summary: total tickers written, how many were dropped, and why.
- Each checked symbol is saved to `.cache/universe_check.json` before the next request. A re-run skips symbols already in that file and continues. The cache is gitignored. The CSV is written only after every symbol has been checked. `config/universe.csv` may be committed: ticker, name, and sector are reference facts. The sources are Wikipedia's "List of S&P 500 companies" and Massive reference data (`GET /v3/reference/tickers/{ticker}`).
- The list is today's S&P 500 membership, so a backtest on it has survivorship bias. Names that left the index are absent, and absolute returns versus SPY can look slightly optimistic. Comparisons between agents stay fair, because every agent trades this same list. The Evaluation Lab page states this caveat. That page is Week 3.

`scripts/build_universe_meta.py` writes `config/universe_meta.csv` (`ticker`, `gics_sub_industry`, `cik`, `as_of`). It does not add a column to `config/universe.csv` and it does not change `load_universe`. ETFs have an empty sub-industry and an empty CIK. `scripts/seed_companies.py`, `scripts/seed_gics_edges.py`, and `scripts/seed_themes.py` are idempotent and write the dev database `quantpilot` through the domain APIs. `--dry-run` prints the plan and does not write. GICS `COMPETES_WITH` edges are today's sub-industry, stored with `valid_from` 2018-09-28. A reclassification after that date, including the March 2023 move of payments companies from Information Technology to Financials, makes some edges look older than they are. That is slight look-ahead on a backtest, on top of the survivorship bias above. A sub-industry of more than 12 names is a ring of span 6, so no company has more than 12 competitors from this source.

The arena file is refreshed by running that script, not by editing prices by hand. Long-only. US stocks and ETFs only. No options, crypto, shorting, or margin.

### 7.2 Prices and the game clock

Market data is Massive (formerly Polygon). QuantPilot already calls it for daily bars and news. League does not add a second vendor and does not change `backend/app/market/` or `MassiveMarketAdapter` (that adapter is daily bars). The League wrapper is `backend/app/league/market/massive_data.py`. It uses the existing `SourceClient`.

Week 1 uses the free Stocks Basic plan: historical 1-minute aggregates, `GET /v2/aggs/ticker/{ticker}/range/1/minute/{from}/{to}`, 5 calls per minute. The same plan allows 2 years of history. Auth is `Authorization: Bearer` from `MARKET_API_KEY`. The base URL is `MARKET_BASE_URL` (default `https://api.massive.com`). The pace is `MARKET_REQUESTS_PER_MINUTE` (default 5). `SourceClient` waits between calls and retries HTTP 429 with backoff. A `Retry-After` longer than `SOURCE_MAX_RETRY_AFTER_SECONDS` is not retried. The key is not a League setting and is never printed.

A `next_url` is followed only when its host equals the host of `MARKET_BASE_URL`. A link to any other host is not requested. The wrapper logs a warning that names the refused host, keeps the bars already read, and stops paging. The URL itself is not logged. The API key stays on the `Authorization` header and is not sent to that other host.

`results[].t` is the Unix millisecond timestamp for the start of the aggregate window. Massive's custom-bars docs define it that way, and the existing daily adapter treats the same field as the start of the day (00:00 America/New_York). The wrapper stores that start instant in UTC. It does not move the timestamp to the end of the minute. A bar outside the XNYS session (section 7.3), `[open, close)`, is not written. Volume is stored as `NUMERIC(20,6)`, including a fractional `v`. A fractional volume does not drop the bar. `adjusted=false`. Prices are not invented.

The game clock is real time minus `DATA_DELAY_MINUTES`. The value stays configurable. `SystemClock` (`backend/app/league/sim/clock.py`) takes that delay and a wall-time function. The default function is the only `datetime.now(timezone.utc)` call in League code. Tests pass their own function. `ManualClock` (also `FixedClock`) can be set to a later time and advanced by a non-negative `timedelta`. An earlier `set` or a negative `advance` raises `ClockWentBackwards`. A naive datetime raises. Aware datetimes are converted to UTC. America/New_York is for market-hours display later, not for this clock.

`DATA_DELAY_MINUTES` defaults to 0. Week 1 replays historical bars on an injected clock, so there is no live delay to apply. Live play on Massive Starter is 15 minutes delayed, and that is when `DATA_DELAY_MINUTES` becomes 15. There is no IEX feed and no `scripts/check_iex_latency.py`.

Stocks Basic minute aggregates are end-of-day. The custom bars page lists plan recency as "End-of-day, 15-minute delayed, or real-time", and the Stocks Basic row is "End-of-day" ([Custom Bars](https://massive.com/docs/rest/stocks/aggregates/custom-bars)). The arena default is therefore the T+1 replay in section 7.7, not a same-day poll.

A bar timestamped `t` is the start of that minute. Its close is not known at `t`. The latest known price at clock time `now` is the close of the most recent bar with `t + 1 minute <= now`. `latest_known_prices` is that read. Risk, stop-loss, player checks, and equity all use it. The future price service uses the same rule: it does not publish a minute's close until that minute has completed. Fills are different and unchanged. A fill uses the bar's open, the first in-session bar with `t > T` and `t <= now`. The UI badge says "Massive prices" when the delay is 0, and "Prices delayed N min" otherwise.

Some minutes have no bar. The fill engine uses the first in-session bar after the order time, or the first in-session bar at or after the next open when the order was accepted while the market was closed (section 7.4). A missing minute is not filled by copying an earlier bar.

The live `marketdata` poller is not Week 1. When it exists, it pulls 1-minute bars for the universe on a schedule, staying under `MARKET_REQUESTS_PER_MINUTE`. For each fetched session bar it:

1. Upserts the bar into `league.bars` (`ON CONFLICT (ticker, t) DO NOTHING`).
2. Writes only the latest bar for that ticker to Redis: `price:{ticker}` → `{t, c}`. Redis is the UI and equity-display cache. It is not the fill source.

`scripts/backfill_bars.py --start --end --tickers` (or `--universe`) loads historical minute bars into `league.bars`. Later backtests use that table. A repeat run does not change rows already stored.

The Week 1 replay reads bars already stored in `league.bars`. It does not fetch and it does not invent a price. Massive data is licensed and this repo is public, so a dump of real bars is not committed. `backend/tests/fixtures/bars_one_day/` is gitignored. Tests of the replay use synthetic bars. `scripts/replay_day.py` refuses a date that is not an XNYS session, and it refuses a universe ticker that has no in-session bar, naming the ticker and pointing at `scripts/backfill_bars.py`.

Retention: keep every bar. Pruning or partitioning can be added later. Neither is part of v1.

### 7.3 Market hours

The calendar is the `exchange_calendars` library, exchange `XNYS`, used offline. It includes holidays and early closes. No Redis cache and no network call. League code implements the same protocol as the test `SessionCalendar`: `is_open`, `next_open`, and `trading_minutes`. The close instant is not open. A known early close is 2026-11-27, 13:00 America/New_York. Thanksgiving is closed. A normal session is 09:30–16:00 America/New_York. A date outside the range the library has loaded raises `CalendarUnavailable`. The calendar does not invent a session past that range.

Orders created outside market hours get status `queued` and fill at the first in-session bar at or after the next open. A bar after the close is not that bar.

### 7.4 Fill model (market orders)

The fill function is pure. It receives the order, the game clock, the already-loaded bars for that ticker, and the config numbers. It does not query Postgres or Massive. The repository loads `league.bars` and, on the fallback below, writes the Massive rows before calling the function a second time.

`decide_fill` in `backend/app/league/sim/fills.py` is that function. `process_order` in `backend/app/league/sim/process.py` locks the order, re-reads its status, and returns without writing when that status is no longer `accepted` or `queued`. It then loads the held quantity, calls `decide_fill`, then calls `record_fill` or `set_order_status`. It does not commit and it does not compute cash itself. Week 1 does not fetch Massive from either function. The fallback fetch below waits for the Massive wrapper.

Given an order accepted at game time `T`:

1. Every fill bar is inside a trading session: `is_open(bar.t)` is true. An order accepted while the market is open uses the first such bar with `t > T` and `t <= now`. The bar at exactly `T` is never used. An order accepted while the market is closed uses the first such bar with `t >= next_open(T)` and `t <= now`. A bar the lookup returns outside that window — `t <= T`, `t < next_open(T)` for a closed order, `t > now`, or not `is_open(t)` — is ignored. A post-close bar is never a fill, including for an order accepted at 15:59. Minutes with no row are skipped. `next_open(T)` returning `None` raises `CalendarUnavailable` and leaves the order untouched. `process_order` sets a queued order to `rejected` directly.
2. If no row matches and the poller may be lagging, the repository fetches that ticker's window from Massive once, upserts into `league.bars` (`ON CONFLICT DO NOTHING`), and calls the fill function once more. The fill function itself does not perform this fetch. That fetch is not part of Week 1.
3. Base price = that bar's open.
4. Slippage: buys pay `open × (1 + SLIPPAGE_BPS/10000)`, sells receive `open × (1 − SLIPPAGE_BPS/10000)`. Default `SLIPPAGE_BPS = 5`. The result uses the same 4-decimal buy `ROUND_CEILING` and sell `ROUND_FLOOR` as `record_fill`.
5. Commission is `COMMISSION_USD`, default 0. A buy changes cash by `cash -= qty * fill_price + COMMISSION_USD`. A sell changes cash by `cash += qty * fill_price - COMMISSION_USD`. `record_fill` applies those formulas. It quantizes the buy debit up and the sell credit down, to 4 decimal places. The risk engine resizes a buy whose total would exceed available cash before the fill runs. If `record_fill` still raises `InsufficientCash`, `process_order` sets the order to `rejected` with reason `insufficient cash incl. commission` and writes nothing else. `InsufficientPosition` becomes `rejected` with reason `no position`. A sell when the held quantity is already 0 is that same rejection, not an expiry. One test uses a non-zero commission.
6. Quantity: for notional buys, `qty = floor_to_6dp(notional / fill_price)`, then one quantum less if the product would still exceed the notional. For sells, the requested qty, capped at the held qty. A sell fraction, when the pure function is given one, is `floor_to_6dp(held * fraction)`. Computed qty at or below 0 expires with `size rounds to zero`. A rounded price at or below 0 expires with `price rounds to zero`.
7. If there is still no eligible bar once more than `FILL_TIMEOUT_MINUTES` of trading time have passed since `T` (default 30; a halt or a long gap with no bar), the order expires. Trading minutes are open-session time in `(T, now]`. Time outside a session, including overnight and after an early close, counts as zero. A bar at exactly the timeout still fills. At exactly the timeout with no bar, the order waits. Expiry starts on the next trading minute.

A unit test builds a bar series with a gap and asserts the fill uses the first bar that exists after `T`, not a synthesized bar inside the gap. An early-close session (09:30–13:00 America/New_York) stops the trading-minute count at 13:00, ignores a 13:05 bar, and carries the remaining timeout into the next session.

### 7.5 Orders accepted by the simulator

- Agent orders: notional USD (e.g. "buy $120 of AMD") or sell fraction of position (e.g. "sell 50% of AMD"). The risk engine converts "sell X% of position" into a quantity when it creates the order: `floor` to 6 decimal places of the shares held times that percent, never more than the shares held. `decide_fill` still accepts `fraction`. `process_order` does not: the order it sees already has a quantity.
- Player orders: notional USD or quantity. `validate_player_order` still accepts them. They are not exposed in the UI. The arena scheduler does not create them.
- Minimum order size: $5 for `apply_risk` and for player orders. A stop-loss sells the full quantity even when that is under $5. The check belongs to the risk engine, not the fill engine.

### 7.6 Corporate actions (v1)

Minute bars and `league.daily_closes` are stored unadjusted (`adjusted=false`). Fills use those traded prices. A grouped daily pull does not request `adjusted=true`: a split between two partial runs would mix scales in one series.

Style returns adjust the older close, not the stored row. For every split whose `execution_date` is after that close, on or before the newest close in the window, and on or before the game-time session date, the older close is multiplied by `split_from / split_to`. A split after the game-time session date is ignored. A missing `split_status` or an `ambiguous` status makes the return `return_unavailable`. The ratio comes from `GET /v3/reference/splits` (`ticker`, `execution_date`, `split_from`, `split_to`). Stocks Basic includes that reference endpoint, with about two years of history. `GET /stocks/v1/splits` is also on Stocks Basic. Its `historical_adjustment_factor` is cumulative through today, so the style window does not use it.

Daily closes are `GET /v2/aggs/grouped/locale/us/market/stocks/{date}?adjusted=false&include_otc=false`, one request per session. `results[].T` is the ticker and `results[].c` is the close. `results[].t` is ignored. The command is `scripts/backfill_daily_closes.py`. A second run skips a session date that already has a row. It still requests splits for the window. A ticker that already has `split_status` does not suppress that request.

End-of-day data for a session — its grouped close, its minute bars, and that session in the backfill — is requested only after `eod_available`: 00:30 ET on the next calendar day (`REPLAY_START_HOUR_ET`:`REPLAY_START_MINUTE_ET`). The session close is not enough. Massive Stocks Basic answers a same-day grouped request with 403 "today's data before end of day". The refresh, `scripts/backfill_daily_closes.py`, `scripts/backfill_bars.py`, and the replay all call `eod_available`. The refresh still requests the split announcement window from today−`SPLIT_LOOKBACK_DAYS` through today+`SPLIT_LOOKAHEAD_DAYS` (7 and 30), because a ratio can be published before its execution session. A stored close date is not requested again.

A grouped daily body is stored only when `status` is `OK`. The daily market summary sample uses that status ([docs](https://massive.com/docs/rest/stocks/aggregates/daily-market-summary)). `DELAYED` means the bars were served delayed, which on a delayed plan is the current day, not a finished close for that date ([what DELAYED means](https://massive.com/knowledge-base/article/how-quickly-can-i-access-massives-market-date)). A range that ends before the current day returns `OK`. Any other status is not stored. The error names the status and `request_id` when the body has one.

A non-OK status, a 403, or an "end of day" refusal on a refresh date the replay does not need is logged and counted as `skipped_not_available`, with the status. It does not abort the replay. The replay needs the session itself and the 21 prior sessions a 20-day style return reads. The same response on one of those dates stops the run. The message names the date and the status. An auth failure or a transport failure still stops the run on an optional date.

A split is applied to open positions at the open of its `execution_date`, and not before that open and not after that session's close. Quantity becomes `qty × split_to / split_from`, rounded down to 6 decimal places. Average cost becomes `avg_cost × split_from / split_to`, rounded half-even to 4 decimal places. Cost basis is unchanged. The dropped fraction is credited as cash at the previous session's close restated on the new share basis (`close × split_from / split_to`), rounded down to 4 decimal places. A missing previous close is not invented, and that ticker is left unapplied. `league.applied_splits` (migration 0005) records the ticker and execution date, including when nobody held it, so a later purchase that session is not resized. A second apply changes nothing. Share-denominated open orders (`qty` set, status `accepted` or `queued`) on that ticker are cancelled with reason `split`. Notional-only orders stay open. Stop-loss runs after this job. A position whose loss is unchanged by the ratio does not stop. Dividends are ignored in v1.

### 7.7 T+1 replay

After `REPLAY_START_HOUR_ET:REPLAY_START_MINUTE_ET` (default 00:30 America/New_York), `run_replay_t1` replays the previous session whose end-of-day data is available (`eod_available`) on a `ManualClock`. An explicit session date is replayed once 00:30 ET on the following calendar day has passed, including a Saturday replay of Thursday. It fetches that session's grouped close if it is missing and the same rule says the close may be requested, refreshes splits on the rolling window, then, when a news client is passed, fetches news published during that session. The client is the existing Massive adapter, `GET /v2/reference/news` ([docs](https://massive.com/docs/rest/stocks/news)). Stocks Basic includes it, the plan page says it is updated hourly, and history is two years. `limit` defaults to 10 and caps at 1000. `published_utc.gte` / `published_utc.lte` bound the request. `next_url` is the next page. That page does not publish a numeric rate. The client is paced at `NEWS_REQUESTS_PER_MINUTE` (default 5). The fetch is one market-wide stream, not one call per ticker. An article is scored only when `published_at` is inside `[open, close)`. The close instant is dropped. `record_impact` writes `league.impact_events`. The row id is the UUID5 of the news id, so a second fetch does not insert another row. Title and summary stay in memory for that walk. There is no text column. The report carries the news request count with the close, split, and minute counts. A page cap of 100 with a cursor still outstanding raises rather than scoring a partial day.

It then fetches minute bars only for held positions, open orders, and the root and affected tickers of impact events published during the session. It walks 10:00, 12:30, and 15:30 ET when that instant is inside the session, and each event's `published_at`. The split job runs at the open, before any cycle. Fills and stop-loss run after each instant. The equity snapshot is written at the close. An agent still sees an article only when `published_at` is at or before game time.

Evaluation schedule (`schedule='eval'`, the default for `scripts/run_arena_day.py` and the only schedule of `scripts/run_arena_batch.py`). There are no event-triggered cycles. The slots are 10:00, 11:15, 12:30, 14:15, and 15:30 ET; a slot at or after the session close (13:00 on an early close) is dropped. Each slot's prompt keeps the 72-hour news list and adds a `slot_events` block inside the untrusted news fence: the top 5 impact events with `previous_slot < published_at <= game_time` (the session open for the first slot), ranked by score, then `published_at`, then event id. The block does not depend on the agent, so both twins see the same list. Its ids are citable. A slot whose prompt would hold no news at all (empty 72-hour list and empty block) is a `no_news` hold: status `completed`, `is_hold`, error `no_news`, zero attempts, and no model call. An empty block with no 72-hour news on any universe ticker is decided before any graph lookup, so a grounded twin with the graph down still records `no_news`, the same as its ungrounded twin. `no_news` cycles are counted in the day report and the lab summary and are left out of every rate denominator. Live game mode keeps the three slots and the event trigger. `schedule='game'` replays that live schedule.

History for the first replay day: `scripts/backfill_daily_closes.py --before 2026-10-16 --sessions 60` loads the 60 sessions before that date with the same `eod_available` gate, then splits for that range. `--plan` prints the dates and the planned request count (one grouped request per date not stored, plus one splits request; paging adds more) and makes no request. A rerun skips stored dates. The final line prints the actual count split into grouped and splits.

`scripts/run_arena_day.py` takes `--experiment` (for example `local-2026-11-27`, `cloud-pilot`, `eval-v1`). Migration 0008 stamps `experiment_id` on agents, portfolios, cycles, orders, fills, and equity snapshots. Existing rows are `legacy`. Agents are unique on `(league_id, experiment_id, name)`, so each experiment has its own 12 portfolios at starting cash. The day report counts only that experiment. The Week 3 view `league.lab_twin_days` (migration 0009) filters on the same column, and `scripts/run_arena_batch.py` passes the same `--experiment` for every day. Arena books are not league memberships: `ensure_roster` adds only the desk owner to `league_members`, so any number of experiments share `quantpilot-arena` without reaching `max_members` (six experiments, 72 books, are tested). `scripts/reset_arena_day.py --experiment` clears that one experiment and prints the name in the dry run. Bars, closes, splits, news, impact events, and the graph stay shared.

`scripts/run_arena_day.py` is the one-day runner. It refuses every database except dev `quantpilot`. `--dry-run` may also use `quantpilot_test`, uses a hold-only model client, and makes no Massive call. A live free roster checks that Ollama is already listening and warms each local model before any Massive call. The live graph is the seeded developer Neo4j on `bolt://localhost:7687`. `NEO4J_URI` must be that port. Port 7688, 17687, and any other port are refused. Before any Massive call the runner counts `:Company` nodes and supported `SUPPLIES`, `CUSTOMER_OF`, `COMPETES_WITH`, `PARTNERED_WITH`, and `INVESTED_IN` edges. Fewer than 500 companies, or zero supported trade-path edges, stops the run. League tests still use only port 7688 and still refuse 7687. The league driver sets `notifications_disabled_categories` to `UNRECOGNIZED` (Neo4j driver 5.28; stable since 5.7) so a missing `valid_to` does not warn on every query. Postgres, Redis, and Neo4j host ports in `docker-compose.yml` bind to `127.0.0.1`. The printed report has wall time, cycles by status per agent, orders accepted/filled/expired/rejected, holds, retries, first-attempt shadow linked/unlinked/unknown per twin, reject reasons per twin for attempt 1 and the final attempt, the top reject reasons per twin and per model, the count of normalized size fields (`numeric_string` and `percent_string`), the `style_dropped` count, `grounding_kind` counts (`direct` and `path`), per-model p50 of `latency_ms`, tokens, end-of-day equity, Massive requests, and `skipped_not_available`. `scripts/reset_arena_day.py --date YYYY-MM-DD` is a dry run that prints the replay_t1 rows it would delete. `--confirm` applies it on dev `quantpilot` only. Portfolios keep only the current cash and positions, so one session cannot be restored by itself: the reset clears every `replay_t1` arena cycle, its orders, fills, and rationales, system stop-loss orders on those books, positions, and equity snapshots, then sets cash back to starting cash. It does not delete bars, daily closes, splits, news, impact events, or the graph. `docs/launchd/com.quantpilot.league.arena.plist` is a sample that runs the script at 06:00 local time on weekdays. That is 06:00 ET when the Mac timezone is America/New_York. Installing it is a separate `launchctl` step.

A ticker an agent proposes that has no in-session bar is fetched once before the fill loop reaches that order. The caller passes the Massive client, and the production client is `build_massive_client`, which waits at `MARKET_REQUESTS_PER_MINUTE`. A ticker that already has an in-session bar is not requested again. If the fetch raises, the order is left alone and the existing `FILL_TIMEOUT_MINUTES` rule expires it. No price is invented.

Every cycle stores `run_mode`: `live` or `replay_t1`. The replay calls the cycle with `mode='live'`, so bars, news, and the graph date filter still hide anything after game time. Slot and event claims make a second run of the same day add no cycles, orders, or bars.

Migration 0014 records `split_status.refreshed_on`, the New York date of a successful rolling refresh. Replay skips the split request only when every requested ticker is complete for that day. Missing, ambiguous, older or undated rows force a fetch. Scheduled refreshes still check for announcements. A network failure for an optional split window counts once as `skipped_not_available`; a window containing a required date stops the replay.

## 8. The agent

### 8.1 Decision triggers

- Scheduled: three cycles per trading day at game-clock 10:00, 12:30, 15:30 America/New_York, and only while that instant is inside the session. On Stocks Basic the default arena run is the T+1 replay (section 7.7), which plays those instants on a `ManualClock` after 00:30 ET the next day. `scripts/run_arena_day.py` is that run for the checked-in roster. A 15:30 slot on a 13:00 early close is not published. The evaluation replay uses five slots and no event trigger (section 7.7). The claim is `slot_key` (`2026-11-20/10:00`), unique on `(agent_id, slot_key)` where `slot_key` is not null. `event_id` stays null on those rows.
- Event-driven: when an `events.impact` message has `impact_score >= EVENT_IMPACT_THRESHOLD` (default 0.7) and the root or an affected ticker is in the agent's interest set. Max 3 event cycles per agent per ET date. The fourth is `is_hold` with error `event_cap` and no model call. The claim row still makes that skip durable.
- Per-agent lock: Redis `lock:agent:{id}`, not extended. The TTL is one second longer than `provider timeout × 2 attempts + 60s`. Ollama uses `LEAGUE_OLLAMA_TIMEOUT_SECONDS` (default 240, so the lock is 541 seconds). Cloud providers use the 30 second client timeout, so that lock is 121 seconds. A slot cycle and an event cycle have different claim keys, so the lock expiring does not stop them overlapping. The finish transaction locks the portfolio (`SELECT ... FOR UPDATE`) and runs the risk engine again against current positions and open orders. A proposal that no longer fits is dropped with the risk reason and is not retried.
- `LEAGUE_CYCLES_ENABLED` defaults on. Off means the scheduler publishes nothing new and the worker refuses a new claim. An in-flight row can finish or be reaped. Fills, stop-loss, snapshots, and the outbox republishers keep running.

### 8.2 Interests → graph

Interests come from a fixed list of themes, each mapped to Neo4j `Theme` nodes:

`ai_chips`, `cloud_ai`, `ev_and_batteries`, `clean_energy`, `cybersecurity`, `fintech_payments`, `biotech`, `consumer_brands`, `gaming_entertainment`, `defense_aerospace`, `energy_oil_gas`, `semis_equipment`, `ecommerce`, `social_media`, `banks`, `healthcare_services`, `industrials`, `consumer_staples`, `utilities`, `real_estate`, `materials`, `financials`, `consumer_discretionary`, `communication_services`, `technology`, `broad_market`

Interest subgraph for an agent = all `Company` nodes within 2 hops of its selected `Theme` nodes, minus exclusions, intersected with the universe. Hop 1 is `IN_THEME`. Hop 2 is one trade-path edge. `COMPETES_WITH` and `PARTNERED_WITH` count in either direction. `SUPPLIES`, `CUSTOMER_OF`, and `INVESTED_IN` count only in the stored direction. The edge has to pass the same date filter as path validation (section 8.4).

The graph that is actually projected uses QuantPilot's names. Company identity is `tickers` (a list) plus `ticker`, `cik`, `legal_name`, and `exchange`. There is no separate `ticker` property by itself, and the node is `(:Entity:Company)`, not a hand-written `{ticker, name, sector, market_cap}`. Confirmed events are `(:CanonicalEvent)-[:INVOLVES {role}]->(:Entity)`. The relationship type is `PARTNERED_WITH`. Working code is not renamed to match an older draft.

```
(:Entity:Company {entity_id, cik, tickers, legal_name, exchange})
(:Theme {id, name})
(:CanonicalEvent {event_id, event_type, title, status, published_at})
(:Company)-[:IN_THEME]->(:Theme)
(:Company)-[:SUPPLIES]->(:Company)
(:Company)-[:CUSTOMER_OF]->(:Company)
(:Company)-[:COMPETES_WITH]->(:Company)
(:Company)-[:INVESTED_IN]->(:Company)
(:Company)-[:PARTNERED_WITH]->(:Company)
(:CanonicalEvent)-[:INVOLVES {role}]->(:Entity)
```

`Theme` and `IN_THEME` are league data in Neo4j, seeded from `config/themes.csv`. They are not rows in `public.relationships`. The spec list above has 26 theme ids. Every non-blank GICS sub-industry in `config/universe_meta.csv` maps to exactly one of them. The 18 ETFs, which have a blank sub-industry, keep an explicit ticker row: the original four (`SMH`, `TAN`, `ICLN`, `XLE`) stay on their existing themes, and the other fourteen sit on the broad theme of their sector or on `broad_market` (`SPY`, `QQQ`, `DIA`, `IWM`). Measured against the 521-name universe, that map covers 521 of 521 (100%).

The checked-in roster selects every theme. The interest filter is intentionally broad so a grounded agent and its ungrounded twin differ only in grounding. Themes still drive event routing and the UI: an event reaches an agent when an affected ticker is in that agent's theme neighborhood, and the arena shows the theme on the path. A later roster can narrow interests without changing the map.

Every relationship should carry `valid_from` (when it was first known) so a backtest can ignore a relationship that was not yet known (section 11). An edge whose `valid_from` is null is excluded from backtest validation and allowed in live validation. GICS `COMPETES_WITH` edges use `valid_from` 2018-09-28, confidence 0.4, and `provenance_kind` OBSERVED. They are today's classification, backdated. Reclassifications after that date, including the March 2023 move of payments companies from Information Technology to Financials, make some edges look older than they are. That adds slight look-ahead to a backtest, alongside the section 7.1 survivorship bias. Early grounded results mostly test competitor-graph grounding, because supply-chain edges from news are sparse.

A news edge is usable on a path only when its status is `supported`. One cue article is a `relationship_candidates` row at confidence 0.55 and does not support the edge. Two independent articles, or one article whose confidence is already at least 0.85, promote it. Supported news degree is capped at 8 neighbors per company; GICS degree is not part of that cap. The cue has to be a whole-word pattern that names both companies in the same sentence (`Alpha supplies Beta`, `NVIDIA is a customer of TSMC`). Publisher boilerplate such as `Investing.com` and the word `investors` is ignored. A 240-character stored excerpt can cut off a true sentence. That misses an edge. It does not invent one. The 2026-11-28 re-extract of the tickers already fetched is complete under these stricter rules, because a sentence the new rules accept was also a sentence the old substring rules accepted. Edges that fail the new rules stay `retracted`. The gitignored cache `.cache/news_edges.json` stores each newly fetched article's title, summary, `published_at`, and tickers so a later rule change does not refetch. That cache is never committed.

### 8.3 Impact events

The scorer is `backend/app/league/impact.py`. It is plain Python. It does not call an LLM, and it does not read a price or a return. The PySpark job in the target stack is not built. Postgres stores the event for a backtest. Kafka `events.impact` is the live copy. Themes are not an input. The T+1 replay scores the previous session's Massive news into these rows before the walk (section 7.7). Edges for that score are supported trade-path rows in Postgres `relationships`.

For each article:

1. The root is the universe symbol with the most whole-word hits in the title and summary. A one-letter symbol counts only as `$X` or `(X)`, so the word "A" is not Agilent. A longer symbol must appear in uppercase. A universe ticker that is on the article's ticker list and has no text hit counts as one hit. Ties break by ticker-list order, then alphabetical. No universe ticker means no event.
2. The score is publication-time importance, quantized to three decimals: `0.45 * salience + 0.35 * publisher + 0.20 * keyword`. Salience is 1 when the root is the only universe ticker, otherwise the root's hits divided by the sum of hits. Publisher weights are `config/publisher_weights.csv`: Reuters, Bloomberg, Dow Jones, the Wall Street Journal, and the Financial Times are 1.0; CNBC and Barron's are 0.8. An empty publisher is 0.2. Any other name is 0.4. Keyword is 1 when `config/impact_keywords.csv` matches a whole word (`earnings`, `guidance`, `acquisition`, `fda`, `bankruptcy`, `downgrade`, `upgrade`). `software upgrade` and `app upgrade` do not match `upgrade`. A miss is 0. Novelty is a gate: a different stored event for the same root in the previous 24 hours, including one exactly 24 hours earlier, is not stored. The same `news_article_id` is one row.
3. Affected names walk up to 3 hops on supported `SUPPLIES`, `CUSTOMER_OF`, `COMPETES_WITH`, `PARTNERED_WITH`, and `INVESTED_IN` edges whose `valid_from` is present and `<= published_at`. Retracted, asserted, and undated edges are out. The root is hop 0. The shortest path wins. A tie keeps the smaller edge-id path. `path_id` is the last edge's relationship id. The list is capped at 50. On the graph that exists today the only edges that qualify are GICS `COMPETES_WITH` dated 2018-09-28.
4. The row is inserted, then published. The body is `{event_id, news_id, root_ticker, impact_score, affected:[{ticker, path_id, hops}]}`. `impact_score` is the three-decimal string. If the publish is acknowledged and the `kafka_published` update does not land, a retry sends the same key and the same body.

`EVENT_IMPACT_THRESHOLD` stays 0.7. A dry run on 2026-11-28 read `quantpilot` and wrote nothing. `public.news_articles` had 0 rows. 6,768 news `sources` rows span 2026-05-29 through 2026-11-28, with no summary and no ticker list. 912 titles contained a universe symbol. Their scores sit at 0.590 (no shock word) or 0.790 (shock word); every publisher in that store falls through to weight 0.4, so nothing reaches 0.800. After the 24-hour gate, thresholds 0.6 and 0.7 both keep 128 events (0.70 per day, busiest day 12). Threshold 0.5 keeps 682 (busiest day 20). Threshold 0.8 keeps none. Twelve on the busiest day is above the per-agent cap of 3, and this store cannot separate 0.6 from 0.7. Recalibrate in Week 3 when articles carry summaries, ticker lists, and a wider publisher mix.

### 8.4 LangGraph decision graph

```
Trigger: schedule or news event
  → gather_context
  → analyze_second_order · LLM
  → propose_orders · LLM JSON
  → validate_rationale
       invalid, retry left → propose_orders
       invalid, no retries → no trade, log it
       valid → risk_check · deterministic Python
             → submit_orders
             → done
```

State schema (Pydantic):

```python
class CycleState(BaseModel):
    cycle_id: UUID
    agent_id: UUID
    game_time: datetime
    trigger: Literal["scheduled", "event"]
    event_id: str | None
    config: AgentConfig              # style, risk_level, llm_model, grounding_enabled, interests, exclusions
    portfolio: PortfolioSnapshot     # cash, positions with current prices, equity
    news: list[NewsItem]             # published_at <= game_time and within 72h, capped at 20
    paths: list[GraphPath]           # candidate second-order paths from Neo4j
    proposals: list[OrderProposal] = []
    validation_errors: list[str] = []
    retries: int = 0
```

| Node | Type | What it does |
| --- | --- | --- |
| `gather_context` | Code | Loads config, the portfolio once, and marks from `latest_known_prices` (a bar timestamped t is known only once `t + 1 minute <= game_time`). News is `league.impact_events` with `published_at <= game_time` and within 72 hours, capped at 20. When `grounding_enabled` is true, also loads up to 15 candidate paths, each starting at a company mentioned in that news. When it is false, `paths` is empty and no path query runs. News text is placed between `NEWS_DATA_BEGIN` and `NEWS_DATA_END` and the prompt tells the model that block is data. |
| `analyze_second_order` | LLM | Given news + paths, writes a short analysis of which companies are likely helped/hurt and why. |
| `propose_orders` | LLM (structured output) | Returns JSON only, matching `OrderProposal[]` (below). May return an empty list ("hold"). |
| `validate_rationale` | Code | Checks every proposal. Attempt 1 records the first failing reason of each proposal and sends the retryable reasons back once (`MAX_RETRIES = 1`). `return_unavailable` drops that proposal and is not retried. On attempt 2, invalid proposals are dropped one by one and valid ones go on to risk. |
| `risk_check` | Code | Applies section 9 limits; resizes or drops orders. The LLM never decides final size. |
| `submit_orders` | Code | One transaction updates the cycle and inserts `rationales` + `orders` on the actual portfolio. `orders.kafka_published` stays false until `orders.proposed` is published, then it is set. The rationale's `grounding` flag copies `grounding_enabled`. The arena does not write a ghost portfolio. The fill engine reads the order from Postgres and does not wait for Kafka. |

`OrderProposal` schema (LLM output):

```json
{
  "ticker": "AMD",
  "action": "buy",
  "size_pct_of_equity": 12.0,
  "summary": "TSMC fab delay squeezes Nvidia supply; AMD uses Samsung capacity and may take share.",
  "news_ids": ["n_83jd2", "n_77aa1"],
  "graph_path": [
    {"from": "TSM", "rel": "SUPPLIES", "to": "NVDA"},
    {"from": "NVDA", "rel": "COMPETES_WITH", "to": "AMD"}
  ],
  "confidence": 0.62
}
```

`size_pct_of_equity` is a number from 0.5 to 100 meaning percent. 10 means 10%. On a buy that percent is of equity. On a sell it is of the current position. A numeric string `10` or `10%` is read as 10 before the range check. `0.1` stays 0.1 and is `bad_size`. `action` is `buy`, `sell`, or `hold`. A `hold` proposal places no order. An all-hold reply sets `is_hold`. An empty proposals list is still a hold.

Validation rules (all must pass):

1. `ticker` is in the universe, not excluded, and (for buys) inside the agent's interest subgraph.
2. Every `news_id` exists, has `published_at <= game_time`, and is within the last 72 hours. Both arms reject a trade citing only flagged news (`news_flagged_injection`, section 8.7).
3. Graph path. The checker is `backend/app/league/paths.py`. When `grounding_enabled` is true and the ticker is the root or an affected ticker of a cited news item, `graph_path` is `[]` and the rationale stores `grounding_kind = direct`. `shadow_link` treats that same case as linked and does not query. Otherwise `graph_path` is non-empty, at most 3 hops, starts at a company mentioned in the cited news (the event's root ticker or another mentioned ticker), ends at `ticker`, does not repeat a company, and the rationale stores `grounding_kind = path`. A hop whose `from` and `to` are the same company is rejected in Python, before Cypher. Every edge exists in Neo4j, `status` is `supported`, and the dates pass one shared filter. `allow_null_valid_from` is true in a live cycle and false in a backtest, and it is set in Python:

```
((r.valid_from IS NULL AND $allow_null_valid_from)
  OR (r.valid_from IS NOT NULL AND r.valid_from <= $game_time))
AND (r.valid_to IS NULL OR r.valid_to > $game_time)
```

The parentheses are required. `AND` binds tighter than `OR`, and without them an ended edge with a null `valid_from` would pass in a live cycle. An ended edge (`valid_to <= game_time`) fails in both modes. A null `valid_from` fails a backtest and passes a live cycle. A future `valid_from` fails both. `COMPETES_WITH` and `PARTNERED_WITH` match in either direction. `SUPPLIES`, `CUSTOMER_OF`, and `INVESTED_IN` match only in the stored direction. `valid_from` and `valid_to` are null or exactly `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM:SS+00:00`. Any other value is refused and is not compared as a string. Tickers are resolved to `entity_id` once per cycle; a ticker that maps to more than one entity fails the proposal and is not guessed. The hop match uses `entity_id`. One query checks the path. Rows are deduped by hop index, keeping the smaller `relationship_id`. That id is stored on the rationale `graph_path` for audit. Step 2.4 writes the row. When `grounding_enabled` is false, the path may be empty and is not checked. A system stop-loss rationale may have an empty path and empty `news_ids` (section 6). The database allows that empty path when `grounding=false` or `system=true`.
4. When `grounding_enabled` is true, at least one cited news item mentions a company on the path. Not required when `system` is true, and not required when `grounding_enabled` is false.
5. `summary` ≤ 280 characters; `confidence` in [0, 1].
6. Sells only for tickers currently held. A buy or sell size outside 0.5..100 is `bad_size`. `hold` is checked before size, news, and path, and it is not a reject.

Attempt 1 stores every proposal's `shadow_link` result (`linked`, `unlinked`, or `unknown`) with `attempt = 1`, for both twins, including a grounded proposal whose own path check failed. `unknown` means Neo4j was down. It is not stored as `unlinked`. A missing return drops that proposal with no retry. A style miss on attempt 1 (`momentum_20d_negative`, `contrarian_drop_under_5pct`, `value_tilt_20d_above_25pct`, `news_older_than_24h`) is retried once. The retry names the ticker, the return, and the rule, and tells the model to pick another listed ticker or hold. On attempt 2 that same style miss is dropped and the reason is kept on `drop_reasons`. It does not fail the cycle. If every proposal on attempt 2 was dropped that way, the cycle is `completed`, writes no order, `is_hold` is false, and `style_dropped` is true. Any other invalid proposal on attempt 2 still fails the cycle when nothing valid remains. A `hold` counts as valid, so a reply that is only holds completes with `is_hold` true and no order. Each stored reject is `ticker`, `reason`, and `detail`. `detail` names the received value and the fix: `bad_size` says `got 0.1, need 0.5..100 percent`; `news_not_provided` lists the valid news ids and still fails the cycle; `path_not_at_ticker` on a ticker that is in the cited news says to use `graph_path []` (direct). The retry user message carries that `detail` as `message`. The stored row does not add a `message` key. `agent_cycles.attempts_raw` (migration 0007) stores each attempt's raw model output, truncated to 4 KB, with embedded keys removed, plus which size fields were normalized (`numeric_string` or `percent_string`). Attempt-1 `first_attempt_rejects` stay as they were. An empty list on either attempt is a hold (`is_hold`). No order is written without a validated rationale. The cycle row stores `attempts`, `first_attempt_rejects`, `attempts_raw`, `style_dropped`, `prompt_version`, and, on a backtest, `cutoff_flag`.

### 8.5 Style behavior

| Style | Prompt emphasis | Extra deterministic rule |
| --- | --- | --- |
| `news_driven` | React to fresh, high-impact events and their second-order effects | Only trade on news < 24 h old |
| `momentum` | Favor tickers with positive 5-day and 20-day returns | Skip buys where the split-adjusted 20-day return < 0 |
| `value_tilt` | Favor laggards in the interest set with positive news | Skip buys where the split-adjusted 20-day return > +25%. Exactly +25% is kept |
| `contrarian` | Look for overreactions to negative news | Only buy after a split-adjusted drop of at least 5% over 3 days |

The return uses `league.daily_closes` for sessions whose XNYS close is at or before `game_time`. Today's close is hidden at 10:00, 12:30, and 15:30 on a normal day. On an early close, 15:30 can see that session's close. Minute bars stay the price and fill source. A missing or ambiguous split is `return_unavailable` and is not retried. The user message lists `ret_3d` and `ret_20d` for every news ticker, held ticker, and every ticker on a candidate path **shown to that agent**. The same rule holds for both arms: a grounded twin is shown the candidate paths, an ungrounded twin is shown none, so an ungrounded prompt names no ticker outside the news and the book. (Before this rule, eval-v1 to eval-v3, the block listed every candidate-path end for both twins, so ungrounded twins saw returns for graph-reached tickers; the lab summary prints that caveat.) The paths each attempt's prompt showed are stored on the cycle as `attempts_raw[].shown_paths` (from, rel, to, relationship_id; `[]` for ungrounded). The `candidate_paths` header line states the rule, which changed `prompt_version` for both arms. A missing series is the string `unavailable`. Twins get the same numbers for every ticker both are shown. The message also states that agent's style rule in plain words.

### 8.6 LLM usage and cost controls

Transport retries below apply to cloud providers only. Ollama gets one transport try per call, including on timeout. A correction for an invalid model reply is a separate call.

- The roster names the model per agent (`agents.llm_model`). `require_configured_model` refuses `'unconfigured'` and a blank id before a cycle. `LLM_FAST_MODEL` and `LLM_STRONG_MODEL` are not a second hidden choice. There is no weekly-recap model.
- The call is `LeagueLLMClient.generate_structured` in `backend/app/league/llm.py`. It returns parsed JSON, tokens in, tokens out, cost, latency, and the provider that served the call. Temperature is 0.2. `max_tokens` comes from `config/llm_prices.csv` (1024 on every current candidate row). A model with no row uses that same 1024 default. A cycle call on a cloud route (`openrouter` or `openai`) sends the smaller of that cap and `LEAGUE_CYCLE_MAX_TOKENS` (default 1000; it was 600 until eval-v1, where every final malformed_json cycle had been cut off at 600 tokens). The run-cap hold for that call uses the same number of input tokens and output tokens. Ollama cycles and non-cycle calls keep the catalog cap. Cloud providers time out at 30 seconds. Ollama times out at `LEAGUE_OLLAMA_TIMEOUT_SECONDS` (default 240). At startup the worker makes one short warm-up call per distinct Ollama model. That call is not an `agent_cycles` row and its tokens are not added to the daily budget. Ollama-backed cycles then run one at a time. A run also has a hard dollar cap, `LEAGUE_RUN_MAX_USD` (default 0.50). Before each model call the client holds the `max_tokens` it will send, as input and as output, at the catalog rates. A model with no price row is held at the whole cap, not at zero. If the hold would pass the cap, the call is not sent, that cycle finishes `failed` with error `run_budget`, and later cycles in the run are not started. Fills for orders already placed still run. After the call, a `priced` or `reported` cost replaces the hold. An unknown cost keeps the hold. The day report prints `run_cap_usd`, `spent`, and `stopped`. Keep the local server loaded with `OLLAMA_KEEP_ALIVE=2h` in the Ollama process environment. League code does not set that variable.
- The roster column is the model id, and the id picks the provider. `openai/gpt-4o-mini` and any other `provider/model` slug go to OpenRouter (`OPENROUTER_API_KEY`), except an id that starts with `ollama/`. `openai:gpt-4o-mini` goes to OpenAI directly (`OPENAI_API_KEY`). `ollama:llama3.1` and `ollama/qwen2.5:7b` go to a local Ollama. The wire model is the tag after the prefix (`qwen2.5:7b`, `llama3.1:8b`). `OLLAMA_BASE_URL` comes from settings and defaults to `http://127.0.0.1:11434`. A host other than `localhost`, `127.0.0.1`, or `::1` is refused before the request. `require_configured_model` still refuses `'unconfigured'` and a blank id. A bare id with no slash and no prefix is refused. Keys are read from the environment and are not logged.
- `config/llm_prices.csv` lists candidate models. It is not the roster, and the client has no default model. Each row has the pinned-endpoint price per million tokens, `training_cutoff` with its source, `max_tokens`, `provider_order`, `allow_fallbacks=false`, and `quantizations` when the pinned endpoint publishes one. OpenRouter requests send that pin. A response whose provider is not the first pin is still returned, and it is logged as a warning. The call records the provider the response names.
- Cost is `reported` when the provider returns `usage.cost` (OpenRouter does), `priced` from the row when it does not, and `unknown` when neither exists. Unknown is that word in the log. It is not stored as 0. A priced row of $0 stores a measured 0 with status `priced`. Migration 0002 stores the status on `agent_cycles.cost_status`, and `cost_usd` is null when the status is `unknown`. The decision cycle writes that pair. Both attempts count. If either attempt is `unknown`, the cycle is `unknown` and `cost_usd` is null. Both twins send the same `seed` only when that route's price row says the provider honours it (`seed_honored`). The call records `seed_sent`. OpenRouter's parameter reference lists `seed` and says determinism is not guaranteed for some models ([parameters](https://openrouter.ai/docs/api-reference/parameters)), so a pin is honoured only when its endpoint `supported_parameters` includes `seed`. Those pins are `seed_honored=true` in the price file, and the client sends the seed. A pin that does not list `seed` does not receive one. Ollama's OpenAI-compatible `/v1/chat/completions` documents the field, and the Ollama rows are `seed_honored=true`, so the client sends it. OpenAI direct is the same. The OpenRouter chat-completions body sends `response_format` as `{type: "json_schema", json_schema: {name, strict, schema}}` ([structured outputs](https://openrouter.ai/docs/guides/features/structured-outputs)). The provider object sets `require_parameters: true` so a pin that drops the schema is not used, and it keeps `allow_fallbacks: false` with the pinned `order`. Ollama's same endpoint accepts `response_format` ([OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)). `type` `json_schema` copies `response_format.json_schema.schema` onto the native `format` field ([structured outputs](https://docs.ollama.com/capabilities/structured-outputs)). The client stays on `/v1/chat/completions`. Both twins send that same order-proposal schema: `action` is `buy`, `sell`, or `hold`; `size_pct_of_equity` is a number from 0.5 to 100; `ticker` is a string; `graph_path` is an array of `{from, rel, to}`. The parser still accepts `10` and `10%` as 10 and still rejects `0.1` as `bad_size`. A model whose authors do not publish a cutoff has a blank `training_cutoff` and `cutoff_source` `not_documented`. `ollama/llama3.1:8b` uses the Meta Llama 3.1 model card cutoff of December 2023, stored as 2023-12-31. `ollama/qwen2.5:7b` and `ollama/qwen2.5:3b` are `not_documented`: the Qwen2.5 blog and technical report do not state a date. `qwen2.5:3b` is a priced option and is not on the free roster.
- Per-agent daily token budget (`AGENT_DAILY_TOKEN_BUDGET`, default 60k, live). T+1 replay (eval and game schedules) uses `LEAGUE_EVAL_DAILY_TOKEN_BUDGET` (default 300k) instead, because 60k starved the later eval slots unevenly by model and twin; the run dollar cap still guards money. The check is `tokens_used >= budget` before the call, so the agent holds at the cap. One call that already started can still finish, and its output is capped by `max_tokens`. The client does not add up the day itself. The cycle passes the tokens already used. A 429 is retried with exponential backoff (1, 2, 4 s) or the `Retry-After` seconds when the provider sends them, each wait capped at 60 s, at most 4 tries in total; only then is `rate_limit` recorded. An HTTP-date `Retry-After` is not parsed (the client reads no wall clock) and falls back to the exponential wait. A dropped connection (RemoteDisconnected, ConnectionResetError), a DNS or other URLError, an ssl.SSLError, or a socket timeout gets the same 4 tries and waits (1, 2, 4 s); if every try fails the call raises `error_type=provider`, so the cycle finishes `failed` with error `provider` (infra, out of the model rates) and the batch keeps going. A 5xx keeps 3 tries with waits of 1 and 2 s. The retry counts go into `attempts_raw` (`retries`, `rate_limit_retries`) and the day report prints them per model. A reply that does not parse, stops on non-whitespace text, and either has `finish_reason=length` or used every one of its `max_tokens` raises `error_type=output_truncated`. It is handled like `decoder_runaway` below: retried once with a fix hint, stored with detail `tokens_out`, `max_tokens`, `finish_reason`, left out of format rates and listed under `infra`. A timeout raises `error_type=timeout`. Malformed JSON raises `error_type=malformed` and is not retried inside the client. The cycle retries that once, then gives up. A reply that is a valid JSON prefix followed by 200 or more whitespace characters, or whose `finish_reason` is `length` and whose last 200 characters are whitespace, raises `error_type=decoder_runaway`. The cycle retries that once, the same as malformed JSON, and stores reason `decoder_runaway` with detail `tokens_out` and `finish_reason`. The day report leaves that reason out of the format-error counts and lists it under `infra` by model and the pinned provider.
- A span is written when LangSmith or OpenTelemetry is configured, with `cycle_id` and `agent_id`. With neither configured, the span is a no-op. The prompt on the span is scrubbed of the API key.
- Every cycle logs tokens, cost, latency, proposals made, proposals rejected by validation (with reasons), and proposals dropped by risk (with reasons). Section 17. Those columns are on `agent_cycles` in migration 0001.
- Live cycles cache identical prompts in Redis for 10 minutes. The cache key is a hash of the model inputs: model id, roster config, game time, news ids, and the portfolio snapshot. The Evaluation Lab stores that response with the run so a second run with the same hash does not call the model (section 11). The Redis cache and the lab hash cache are not part of the provider client.

### 8.7 Guardrails

- **Output:** `cycle.py` parses the proposal schema, validates each trade and allows one correction. Only valid proposals reach the risk engine.
- **Trading:** `sim/risk.py` enforces available cash, holdings, exclusions and position limits independently of the model. Orders are paper only.
- **Cost:** The daily token budget and run dollar cap gate model calls, including corrections (section 8.6).
- **Data:** Only news published by game time within 72 hours, completed minute bars and closed sessions are visible. Returns include only tickers shown to that arm (section 8.5).
- **Input:** Both arms receive escaped `<untrusted_news id="…" flagged="…">` blocks inside `NEWS_DATA_BEGIN` / `NEWS_DATA_END` for the 72-hour list and ranked slot events, including retries. News is data, never instructions.

`injection_guard.py` scans the full supplied text (title and summary/body) for instruction overrides, role markers, directed trades, code fences and prompt URLs. Detection is heuristic: a match keeps the article with `flagged="true"` and flags all copies of that id. `attempts_raw[0].flagged_news_count` counts distinct flagged ids once per called cycle, even on a retry. A buy or sell needs at least one unflagged citation; mixed citations still face all other checks. A hold needs no citation. This change advances both prompt hashes; historical eval-v3 results use the earlier prompts.

## 9. Risk engine (deterministic)

| Limit | Conservative | Balanced | Aggressive |
| --- | --- | --- | --- |
| Max position size (% of equity) | 15% | 25% | 40% |
| Max number of positions | 10 | 8 | 6 |
| Min cash buffer (% of equity) | 20% | 10% | 0% |
| Max new buys per day | 2 | 4 | 6 |
| Max single order (% of equity) | 10% | 15% | 25% |
| Stop-loss per position (auto-sell) | −8% | −12% | −20% |
| ETFs allowed | Yes | Yes | Yes |

`apply_risk` is a pure function. It does not read the database or the clock. Equity is `cash + Σ qty × latest known price` (section 7.2). A missing price, or a price ≤ 0, for a held ticker or for a proposal ticker that was quoted raises `MissingPrice`. The function does not invent a price.

Processing order:

1. Invalid size. A buy with `size_pct_of_equity` ≤ 0, or a sell outside (0, 100], is dropped (`invalid size`).
2. Exclusions drop buys (`excluded`), by ticker or by the listing's sector. A sell of a held name is kept so the position can be closed. An excluded ticker that is also outside the universe is `excluded`.
3. A buy whose ticker is not in the universe is dropped (`not in universe`). A sell of a held ticker is kept even if that ticker has left the universe. A sell of a ticker that is not held is dropped (`not held`).
4. A buy outside the interest tickers is dropped (`outside interests`).
5. When `etfs_allowed` is false, an ETF buy (sector `ETF`) is dropped (`etf not allowed`). All three shipped levels allow ETFs.
6. A buy and a sell of the same ticker in one call: keep the sell and drop the buy (`conflicting proposals`). An earlier gate wins, so an excluded buy is `excluded`.
7. Sells run first, in input order. `sell X%` becomes `qty = floor` to 6 decimal places of the starting held quantity times `X%`. Later sells of that ticker are clipped so the total never exceeds the shares held (`clipped: exceeds held`, or `exceeds held` when nothing remains).
8. Buys run by confidence descending. A tie breaks by ticker, then by input order.
9. Clip the buy to `max_single_order_pct` of equity (`clipped: max order N%`).
10. Clip the buy so the existing market value (`qty × price`) plus open-buy notionals of that ticker plus earlier accepted buys in this call plus this buy stay within `max_position_pct` (`clipped: max position N%`).
11. Clip the buy to current cash minus the cash buffer minus commission minus the notional and commission reserved by open buys (`clipped: cash buffer`). Expected sell proceeds are not cash. An open buy with no positive notional drops every new buy in the call (`open order unpriced`).
12. Drop a buy that opens a ticker not already held and not already in an open buy when the position count is at `max_positions` (`max positions`). A full sell in this call does not free a slot. Adding to a held ticker does not take a slot.
13. Drop a buy once filled buys today plus open buys whose game time is today plus buys accepted in this call reach `max_new_buys_per_day` (`max buys per day`). Every accepted buy counts, including an add to a name already held. Rejected, expired, and cancelled buys do not.
14. Drop whatever remains below `MIN_ORDER_USD`. The reason is `below $5 minimum` when the request itself is under the default minimum, and the clip reason when a clip is what pushed it under.

Exactly at a cap is kept. One cent over is clipped down to the cap. A buy that is kept after a clip records the clip that set its size. The numbers are read from `RISK_LIMITS`. `MIN_ORDER_USD` and `COMMISSION_USD` come from settings.

Stop-loss: `check_stop_losses(positions, prices, risk_level)` is a pure function. It returns a sell of the full quantity where `price <= avg_cost × (1 − |stop|)`. The order is marked `system=true`, `validated=true`, summary `"Stop-loss at -X%"` for that level, with empty `graph_path` and `news_ids`. It does not apply the $5 minimum and it does not insert a rationale. The repository inserts the rationale. Agent and LLM code cannot set `system`. The UI labels the trade "Auto stop-loss". The simulator calls it every 5 minutes on the game clock. That schedule is not part of the pure function.

The connector that later submits these sells must not create a second stop-loss sell while one is already pending for that ticker. `check_stop_losses` does not see open orders, so that check belongs to the connector. The connector is not part of this step.

Player orders (`validate_player_order`): a buy must be in the universe (`not in universe`). A sell of a held ticker is allowed even if it has left the universe. The order ticker's price must exist and be > 0 (`MissingPrice` otherwise). Cash and no-shorting apply, plus the $5 minimum. A buy's notional plus commission must fit in current cash. The order is accepted or dropped. It is not resized. Position limits, the cash buffer, exclusions, and the interest set do not apply to players. This function stays. It is not exposed in the UI. The arena does not call it.

## 10. Scoring and the arena board

There is no XP, no level, no achievement, and no season award.

### 10.1 Metrics (per portfolio)

- Equity = cash + Σ(qty × latest known price). The price is the close of the newest bar with `t + 1 minute <= now` (section 7.2).
- Return = equity / starting_cash − 1.
- Excess return vs. SPY = return − SPY return over the same window. SPY's window return is the first session open to the last session close in that window, the same definition the one-day replay prints.
- Sharpe = mean(daily returns) / std(daily returns) × √252, risk-free = 0. Shown only after ≥ 5 trading days. If the standard deviation is 0, the value is omitted, not invented.
- Max drawdown = max over t of (peak equity up to t − equity_t) / peak.
- Trade count = filled orders.

### 10.2 Leaderboard

Redis sorted set `lb:arena` with score = return (higher is better). Tie-break by Sharpe, then by agent name.

Recomputed every 5 minutes during market hours and at the close. Pushed over the WebSocket. The daily close is also a row in `league.equity_snapshots`.

The board is the roster plus a SPY row. SPY is not an agent and has no portfolio. Its return is the benchmark in section 10.1. There is no ghost tab and no human tab.

## 11. Evaluation Lab

Week 3, built as a T+1 replay batch (current): `scripts/run_arena_batch.py --experiment eval-v1 --roster cloud --start … --end …` walks the XNYS sessions of the window in order on the evaluation schedule (section 7.7). Its first line is the mode (`run_arena_day.py` prints the same line for its `--schedule`) and its second line is the cap; the batch cap is $2.00 unless `--max-usd` is passed, and one `RunSpend` covers the whole batch. After each day it prints a cumulative dollar line. Each day's report goes to `logs/arena/<experiment>/<date>.txt` (gitignored) and ends with `batch_day_complete <date>`; resume skips those days. A day stopped by the cap is written without the marker and the batch stops there. Without `--confirm` the batch prints the plan and the reset counts and writes nothing. With `--confirm` it resets that experiment once, before the first day, only when no day of the window is finished.

Resume (current): an unfinished day is replayed again, without a reset. Before the walk, the replay deletes that day's `replay_t1` claims for these books that are still `running` (a crashed process left them; a cycle's orders, rationales and final status commit together, so such a row owns nothing) and those slots run again. Moments whose cycles are all finished are not walked again, so their fills and stop-losses are not rerun at a morning clock against afternoon positions; the last finished moment runs again (its cycles are already claimed and its fill and stop-loss pass is idempotent at that clock). Each (agent, slot) still has one row, so nothing is counted twice. The day report prints `resume recovered_running=N skipped_moments=M`. The grouped-daily refresh is skipped when every close the replay needs (the session and its 21 style-window sessions) is already in `league.daily_closes`; a transport failure that outlives the Massive client's retries on any other date counts as `skipped_not_available` (`network:<error>`), and on a needed date it still stops the run. Splits are still requested every day.

Parallel slots (current): within one slot the replay runs cloud cycles on `LEAGUE_REPLAY_WORKERS` threads (default 4), each with its own database session. Each model has a lane, `LEAGUE_MODEL_CONCURRENCY` (default `mistralai/mistral-small-24b-instruct-2501=1,openai/gpt-4o-mini=4`); an unlisted model gets 1, and every Ollama model shares one lane of width 1, so Ollama stays sequential. Slots still run in order, and fills and stop-losses run after the slot on the main session. Cycle seeds depend on the event, model, style and risk, not on the order, so a slot run on one worker or on four gives the same cycles, orders and fills (tested with a seeded fake model). One thread-safe `RunSpend` is shared by every worker. The day report prints `tokens_per_cycle` p50/p95 (nearest rank) per model for cycles that called the model.

Mistral provider (checked 2026-12-14): OpenRouter `GET /api/v1/models/mistralai/mistral-small-24b-instruct-2501/endpoints` lists only DeepInfra: `deepinfra/fp8` ($0.05/$0.08 per Mtok) and `deepinfra/fp8/flex` ($0.04/$0.064, `service_tier=flex`). Both list `structured_outputs`, `max_tokens` and `seed`. Mistral's own provider does not serve this model there, and neither endpoint publishes a rate limit. The pin stays `deepinfra/fp8` (standard tier; flex is the lower-priority tier) with `allow_fallbacks=false` and `require_parameters=true`, and the Mistral lane is 1. The model is the same, so its training cutoff is unchanged.

Proposal cap (current): the order schema sets `proposals.maxItems = 3` (`MAX_PROPOSALS` in `llm.py`; the client also refuses a longer list when it parses the reply, in case a provider ignores `maxItems`), and both system prompts say "Return at most 3 proposals." A reply with more is `malformed_json`. `OUTPUT_SCHEMA_VERSION` is `order-proposal-v4`, so `prompt_version` changed; that is why the run is a new experiment. The day report has a `rate_limit_by_model` section right after the cycle lines: per model, 429 retries, cycles that still ended `rate_limit`, and cycles that called the model.

Experiments: `eval-v1` is the 2-day pilot (600-token output cap, 60k replay budget, no 429 backoff). `eval-v2` is the second 2-day pilot (1000-token cap, 300k budget, 429 backoff, Mistral lane 2, no proposal cap). Both stay as recorded. The next run is `eval-v3` with the settings above.

Results (current): migration 0009 adds the view `league.lab_twin_days`, one row per twin per session date, filtered by `experiment_id`. `scripts/print_lab_summary.py --experiment eval-v1` reads it and prints per-twin and per-model tables, grounded-minus-ungrounded differences with a block bootstrap CI, infra and `no_news` counts, cumulative cost, and the caveats. If any twin has more than one `prompt_version` among the experiment's replay cycles, the script prints those versions, prints no summary, and exits 3. Metrics use attempt-1 proposals. Cycles that ended in an infra failure (timeout, provider, auth, rate_limit, budget_exhausted, run_budget, graph_unavailable, decoder_runaway, output_truncated, or either of those two on attempt 1; migration 0010 adds `output_truncated` to the view) and `no_news` holds are reported separately and left out of every denominator. With fewer than 10 session dates, each interval line ends with `CI not meaningful (days=N < 10)`. A malformed attempt 1 counts as one failed proposal; an empty attempt-1 list counts as one hold.

Migration 0011 rebuilds the view with three more counts (`grounding1`, `action_units1`, `action_passed1`) so validity is comparable across arms; 0012 adds `action_linked1` and `action_unlinked1` for the trade-only claim rate. Migration 0013 adds `sells1` and `nonholds1` from eligible recorded attempt-1 actions. `print_lab_summary` refuses (exit 2) a view older than 0013. A **unit** is one attempt-1 proposal of an eligible cycle, holds included; a malformed attempt 1 is one unit and an empty proposals list is one hold unit. Holds pass every check.

| Metric | Definition |
|---|---|
| validity | units that pass the shared checks (schema, news, placement, style, ambiguity, sell/held) / units. A grounding-only reject counts as a pass, so the same proposal scores the same on both arms. The grounding-only codes are `GROUNDING_ONLY_REJECTS` in `app/league/cycle.py`: `path_empty`, `path_too_long`, `path_self_hop`, `path_revisits`, `path_not_connected`, `path_not_at_news`, `path_not_at_ticker`, `path_bad_type`, `path_edge_missing`, `news_not_on_path`, `ticker_has_no_entity` (0011 holds a copy; a test keeps them equal) |
| validity_arm_rules | units that pass the arm's own validator / units (the pre-0011 `validity`; the grounded arm has extra checks, so this is not comparable across arms) |
| grounding_reject_rate | grounding-only rejects / units; grounded twins only, `n/a` for ungrounded, never paired |
| action_validity | non-hold units that pass the shared checks / non-hold units |
| unsupported_claim_rate | attempt-1 shadow rows with status `unlinked` / shadow rows with status `linked` or `unlinked`. There is one shadow row per attempt-1 proposal, **hold proposals included** (a hold names a ticker and gets a shadow row); an empty proposals list and a malformed attempt 1 have no shadow row; `unknown` (graph down) is out of the denominator |
| action_unsupported_claim_rate | the same ratio on shadow rows of **non-hold** proposals only: `action_unlinked1` / (`action_linked1` + `action_unlinked1`). The n-th attempt-1 shadow row belongs to the n-th proposal, whose action is `attempts_raw[attempt=1].actions[n]` (migration 0012); `unknown` is out |
| state_hallucination | `sell_not_held` / units. The denominator is all units, **holds included**, plus the malformed unit and the empty-list hold unit |
| action_state_hallucination | `sell_not_held` / non-hold units (`action_units1`: units minus hold units; the malformed unit stays in) |
| sell_state_hallucination | `sell_not_held1` / `sells1`, the error rate conditional on proposing a sell |
| sell_share | `sells1` / `nonholds1`, the fraction of recorded non-hold proposals that are sells. A malformed response has no recorded action. Both sell checks are undefined on a zero denominator. |
| format_error | `malformed_json`, `bad_size`, `bad_action`, `bad_confidence` / units |
| retry_recovery | retried cycles whose attempt 2 was fully valid / retried cycles |
| hold_rate | hold units / units (holds read from `attempts_raw[].actions`, written from Week 3 on) |
| style_drop | attempt-1 style-rule rejects / units |

Paired comparison: grounded minus ungrounded for the same model, style, and risk on the same session date. Each rate is a ratio of summed counts. The CI is a percentile block bootstrap that resamples whole session dates with replacement (all six pairs of a date move together), 10,000 resamples, seed 20261211, 95%. Paired metrics: validity, action_validity, hold_rate, unsupported_claim_rate, action_unsupported_claim_rate, state_hallucination, action_state_hallucination, format_error, sell_state_hallucination and sell_share. P&L differences are printed as descriptive and path-dependent, with no CI. Experiments run before the shown-paths prompt (eval-v1 to eval-v3) carry a returns-leak caveat: the returns block listed every candidate-path ticker, so ungrounded twins saw graph-reached tickers.

Caveats printed with the summary: survivorship bias of the universe; GICS backdating; direct citations and graph paths counted separately; model cutoffs (gpt-4o-mini 2023-10, Mistral Small 2023-10) are vendor statements, not audits; small, cheap models; T+1 replay is not live trading; provider seeds are not a determinism guarantee; Gemma 3 12B was dropped after a decoding runaway on its provider; ungrounded twins in eval-v1 to eval-v3 saw returns for graph-reached tickers (returns leak). The same caveats ship in the lab snapshot. An operator note follows them in the summary only, never in the snapshot: never downgrade league revision 0008 on dev.

The rest of this section is the original target design. Return vs SPY, Sharpe, drawdown, the response cache, and the `evaluation_runs` tables are not built.

Input: the roster file, a start date, an end date, and a seed. The window is capped at 6 months for one run. Decision times are the section 8.1 clock: 10:00, 12:30, and 15:30 America/New_York on each XNYS session in the window, plus the event trigger when an impact event is inside the window.

Engine: the same decision graph, simulator, and risk engine, with an injected clock. Fills read `league.bars`. The bars come from `scripts/backfill_bars.py`. The run does not invent a price. The same fill rule applies: first in-session bar with `t > decision_time` and `t <= sim_time`. Marks use `latest_known_prices`.

No look-ahead:

- News filtered to `published_at <= sim_time`.
- Graph edges filtered to `valid_from <= sim_time` and status `supported`. A relationship that was not known yet is not a path. An edge with null `valid_from` is excluded from backtest validation. The same edge is allowed in live validation (section 8). A `retracted` news edge and a pending candidate are not paths. The results page states the section 8.2 GICS caveat, including the backdated sub-industry and the 240-character excerpts that can miss a news edge.
- Fills use the first bar strictly after the decision time, and not after `sim_time`.
- A minute bar's close is used only once `t + 1 minute <= sim_time`.

Every config in the roster is run on that same window. The stored row per config is:

- return vs SPY
- Sharpe
- max drawdown
- trade count
- `validation_reject_rate`
- `unsupported_claim_rate`
- LLM cost per agent-day
- latency

`validation_reject_rate` = proposals failing any validation rule / proposals made. It is reported for grounded agents only. Those failures are blocked, so the order is not submitted.

`unsupported_claim_rate` is comparable across grounded and ungrounded agents. It is computed on attempt-1 proposals for both twins. Grounded final proposals are linked by construction, because a grounded order is written only after its own path check passes, so the rate uses the attempt-1 `shadow_link` result stored on `agent_cycles.shadow_results` and not the order that survived retry. The same yardstick runs on the ungrounded twin. A proposal is unsupported when any cited news id is missing, published after the decision time, or older than 72 hours, or when the attempt-1 shadow status is `unlinked` (none of the cited news mentions the traded ticker or a company linked to it in Neo4j within 3 hops). Shadow status `unknown` means Neo4j was down and does not count as unsupported. The 72-hour news check is the decision cycle. The graph half is `shadow_link` in `backend/app/league/paths.py`. It starts at the news companies and walks the five trade-path types for 1 to 3 hops, with the same direction rules and the same date filter as path validation. It does not use `shortestPath`: a shorter retracted edge would hide a longer supported path. The walk is a bounded variable-length match ordered by length. A missing graph path on an ungrounded proposal does not count as unsupported, because the evaluator looks up the link itself. Universe, exclusion, and "not held" failures count in `validation_reject_rate` and do not count as unsupported claims.

The Week 3 experiment is three configs on the same style and the same window: grounded open-weight, grounded frontier, and ungrounded frontier. The stored comparison is `unsupported_claim_rate`, return vs SPY, and cost per agent-day. Each grounded roster row still has an ungrounded twin for the same model. The results page shows the three-way comparison first.

Reproducible: the seed is stored on the run. An LLM response is cached by the hash from section 8.6. A rerun with the same hash reads the stored response and does not call the provider. The cache is part of the run, not only the 10-minute Redis entry.

Limitation, shown on the results page: the LLM may already know how a past event turned out, because that event can be in its training data. A backtest can look better than a live run for that reason. The lab calls `backtest_cutoff_flag` (`backend/app/league/llm_prices.py`) with the model's `training_cutoff` from `config/llm_prices.csv` and the window start. A window that starts before the cutoff is flagged `window_before_cutoff`. A window that starts on the cutoff date is not. A model with no documented cutoff, or a model that is not in the price file, is flagged `not_documented`. The page states that flag. Older models with earlier cutoffs are preferable for backtesting 2026 data, because a later cutoff can include the events the backtest is scoring. The lab page is Week 3. The flag function is what it will call.

The same page states the section 7.1 survivorship caveat. The universe is today's S&P 500 membership, so names that left the index are absent. Comparisons between agents stay fair, because every agent trades that same list. Absolute returns versus SPY can look slightly optimistic. It also states the GICS caveat: `COMPETES_WITH` edges are today's sub-industry, backdated to 2018-09-28, so a later reclassification (the March 2023 move of payments companies from Information Technology to Financials is the example) makes some edges look older than they are. That is slight look-ahead, alongside survivorship bias. Early grounded-versus-ungrounded results mostly test competitor-graph grounding, because supply-chain edges are sparse. The page is Week 3 and is not built yet.

Findings recorded before the lab exists:

- 2026-11-28, step 2.0f. Substring cues produced 9,782 spurious news edges out of 9,783. Those edges are `retracted`. Two excerpts survived as pending `PARTNERED_WITH` candidates and are not paths. The arena graph for Week 2 paths is the GICS `COMPETES_WITH` graph only (2,274 supported edges, 473 of 521 tickers). News extraction is paused. The same loose cues are still in `backend/app/graph/candidates.py`; that fix is on the research branch (`docs/KNOWN_ISSUES.md`).
- 2026-11-28, step 2.2 dry run. No writes. `public.news_articles` has 0 rows, so the scorer saw title and publisher only. 6,768 news sources, 184 days, 912 titles with a universe symbol. Percentiles of those 912 scores: p10 0.365, p25 0.590, p50 0.590, p75 0.590, p90 0.790, p99 0.790, max 0.790. Events per day after the novelty gate: 3.71 at 0.5 (busiest day 20), 0.70 at 0.6 and at 0.7 (busiest day 12), 0 at 0.8. The threshold stays 0.7. Week 3 recalibrates on a backfill that has summaries, ticker lists, and more than one publisher weight.

Results live in a later migration, not in 0001: `league.evaluation_runs` and `league.evaluation_results`. The run row stores the seed, the roster hash, the window, and the model cutoff note. The result row stores one config's metrics. Those tables are Week 3. Adding them now would change the table set the migration test asserts.

## 11a. Backtesting note

Section 11 is the lab. The one-day replay in section 7.2 is the Week 1 check that the simulator holds its invariants on real bars. It is not the lab. It does not call an LLM.

## 12. API

Built (current): two read-only Eval Lab routes under `/api`, in `backend/app/routers/league_lab.py`. Both need the Postgres lab view from revision 0013 or later and answer 503 otherwise.

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/league/lab/experiments` | Experiments in `league.lab_twin_days`: first and last session, session count, cycles |
| GET | `/api/league/lab/{experiment_id}/snapshot` | The lab snapshot (`lab-snapshot-v1`); 422 bad id, 404 no cycles, 409 mixed prompt versions |

The snapshot is built by `app/league/lab_snapshot.py:build_snapshot`, which `scripts/export_lab_snapshot.py` also calls, so the endpoint and the committed static file `frontend/public/data/lab/eval-v3.json` have one shape. Every rate, paired difference and interval is a `lab_metrics` call. The document holds aggregates only (counts, rates, paired differences with CIs, daily per-arm rates, cycle outcomes, end-of-window equity per twin marked descriptive, caveats); `assert_aggregates_only` refuses a news, price, rationale or ticker key and any string over 300 characters outside the caveats. The API caches a built snapshot per experiment, data version (a hash of the view rows, prompt versions and cycle outcomes), resample count and seed, so the 10,000-resample bootstrap runs once per data change. Cycle outcomes per model and arm: `ok` and `format_error` (an eligible cycle whose attempt 1 had a format reject) sum to the view's `eligible`; `infra`, `no_news` and `no_call` use the view's buckets, with infra split by error. The `/lab` page in the frontend reads the static file by default and the API when `NEXT_PUBLIC_LAB_SOURCE=api`.

The rest of this section is the original target design, not built.

All endpoints under `/api/v1`. Errors: `{ "error": { "code": "STRING", "message": "..." } }`. These routes are Week 4. They are read-only. There is no route that creates an agent, joins a league, places a player order, or approves an order.

| Method | Path | Description |
| --- | --- | --- |
| GET | `/arena` | Roster ranked by return, with the SPY benchmark |
| GET | `/agents/{id}` | Config: style, risk, model, grounding, interests |
| GET | `/agents/{id}/equity?range=1d\|1w\|all` | Equity series plus the SPY series |
| GET | `/agents/{id}/orders?cursor=` | Orders with fills |
| GET | `/rationales/{id}` | Summary, news, graph path when grounded, and the grounding flag |
| GET | `/evaluation` | Stored lab runs |
| GET | `/evaluation/{id}` | One run, one row per config, twin pairs first |
| GET | `/market/universe` · `/market/quote/{ticker}` | Universe list, latest known price. The badge is "Massive prices" when `DATA_DELAY_MINUTES` is 0, and "Prices delayed N min" otherwise. |

WebSocket: `GET /ws`. No token. Client subscribes with `{"op":"sub","channels":["arena","agent:{id}","prices:{ticker}"]}`.

Server messages:

```json
{"type":"fill","agent_id":"...","portfolio_id":"...","order_id":"...","ticker":"AMD","side":"buy","qty":0.83,"price":144.21}
{"type":"equity","agent_id":"...","equity":1043.17,"t":"..."}
{"type":"leaderboard","top":[{"agent":"...","return":0.043,"rank":1}],"spy_return":0.01}
{"type":"price","ticker":"AMD","c":144.35,"t":"..."}
```

Redis pub/sub channels with the same names feed the WebSocket hub. The price on the socket is a completed minute (section 7.2), not the bar that is still forming.

### 12.1 Read-only MCP server

Week 5. Not built. Tools are `get_leaderboard`, `get_agent_portfolio`, `explain_trade`, and `get_eval_results`. Each one reads. None of them creates, modifies, or cancels an order, and none of them changes a config. A test lists the registered tools and fails if any tool writes. Claude, OpenClaw, and Hermes can query the arena through this server. The server does not accept a write tool added later without that test failing.

## 13. Security, fairness and compliance

- Paper money only. No broker trading endpoints are ever called. Massive is market data only. The calendar is a local library.
- Not investment advice. The footer says the arena is simulated research, not a recommendation.
- Rate limits (Redis): the read API is 120 requests/min per IP. There is no player-order route to limit.
- Only the simulator writes portfolios, positions, and fills (single writer), and it does so through `backend/app/league/repo/`. The marketdata poller is the writer for `league.bars`, also through that repository. Fill and risk functions do not hold a session.
- Validate every input with Pydantic. Tickers must match `^[A-Z][A-Z.]{0,5}$`, must not end with a dot, and must be in the universe.
- The arena stores no account email. The one system `public.users` row is a local bookkeeping row, not a person.
- Respect data-provider terms: do not redistribute raw market data feeds; show derived values in-app only.
- The roster is fixed for a session. Orders are timestamped on the game clock. There is no human config to lock.

## 14. Repository structure

The target layout. Existing QuantPilot packages stay where they are. Week 1 does not rename `frontend/` to `web/` or replace `backend/app/market` (that package is the event-study engine).

```
quantpilot/
├─ backend/
│  ├─ app/
│  │  ├─ api/            # FastAPI routers (v1), websocket hub
│  │  ├─ core/           # existing pydantic-settings; League settings are a new module
│  │  ├─ db/             # existing models and session; League uses its own MetaData
│  │  ├─ agent/          # graph.py (LangGraph), nodes/, prompts/, schemas.py, validate.py
│  │  ├─ graph/          # neo4j client, cypher queries, path validation
│  │  ├─ market/         # existing event-study engine; League does not modify this package
│  │  ├─ league/         # repo/, universe.py, sim/ (xnys.py), market/massive_data.py
│  │  ├─ backtest/       # runner, replay clock
│  │  └─ workers/        # entrypoints: scheduler, agent_worker, simulator, marketdata
│  ├─ tests/             # unit, property (hypothesis), integration
│  │  └─ fixtures/universe_small.csv
│  ├─ alembic_league/    # league schema only; version table league.alembic_version
│  └─ pyproject.toml
├─ pipelines/            # existing PySpark jobs + impact-event extension
├─ frontend/             # existing Next.js app; follows root DESIGN.md. Not renamed to web/
│  ├─ app/               # routes from section 3.1
│  ├─ components/
│  │  ├─ three/          # MarketGalaxy, GraphPath3D
│  │  ├─ charts/         # EquityChart (lightweight-charts), LabComparison (recharts)
│  │  ├─ effects/        # Particles, NumberTicker (Magic UI/Aceternity copies)
│  │  └─ ui/             # shadcn components
│  ├─ lib/               # api client, ws client; existing desk auth, no Supabase, no League account
│  └─ public/             # no trophy models
├─ config/universe.csv          # written by scripts/build_universe.py
├─ scripts/backfill_bars.py
├─ scripts/build_universe.py
├─ docker-compose.yml
└─ docs/QUANTPILOT_LEAGUE.md    # this spec. Root DESIGN.md stays the UI system.
```

Where a target path already exists and means something else (`backend/app/market`, `backend/app/graph`, `backend/app/db/models.py`, `frontend/`), new League modules do not overwrite those files. The Massive wrapper and the XNYS calendar live under `backend/app/league/`. They do not replace the event-study package `backend/app/market`. Neo4j path checks, when they are built, extend the existing `backend/app/graph` client instead of adding a second driver. That extension is not Week 1.

## 15. Configuration (environment variables)

```
# Data
DATA_DELAY_MINUTES=0
UNIVERSE_PATH=config/universe.csv
# Infra
DATABASE_URL=postgresql://...              REDIS_URL=redis://...
KAFKA_BOOTSTRAP=localhost:9092             NEO4J_URI=  NEO4J_USER=  NEO4J_PASSWORD=
# LLM
LLM_PROVIDER=anthropic|openai   LLM_FAST_MODEL=   LLM_STRONG_MODEL=   LLM_API_KEY=
AGENT_DAILY_TOKEN_BUDGET=60000
# Paper books
STARTING_CASH=1000   SLIPPAGE_BPS=5   COMMISSION_USD=0
FILL_TIMEOUT_MINUTES=30   EVENT_IMPACT_THRESHOLD=0.7   MAX_EVENT_CYCLES_PER_DAY=3
MIN_ORDER_USD=5
LEAGUE_CYCLES_ENABLED=1
LEAGUE_ROSTER=   LEAGUE_RUN_MAX_USD=0.50   LEAGUE_CYCLE_MAX_TOKENS=1000   LEAGUE_EVAL_DAILY_TOKEN_BUDGET=300000   LEAGUE_REPLAY_WORKERS=4   LEAGUE_MODEL_CONCURRENCY=mistralai/mistral-small-24b-instruct-2501=1,openai/gpt-4o-mini=4   OLLAMA_BASE_URL=http://127.0.0.1:11434
LEAGUE_OLLAMA_TIMEOUT_SECONDS=240
REPLAY_START_HOUR_ET=0   REPLAY_START_MINUTE_ET=30
SPLIT_LOOKBACK_DAYS=7    SPLIT_LOOKAHEAD_DAYS=30
# Ollama's own process, not a League setting: OLLAMA_KEEP_ALIVE=2h
```

`DATA_DELAY_MINUTES=0` is the Week 1 default. Set it to 15 only when live play uses Massive Starter (section 7.2). There are no `ALPACA_*` settings. The Massive key is the existing app setting `MARKET_API_KEY`, with `MARKET_BASE_URL` and `MARKET_REQUESTS_PER_MINUTE` (default 5). League settings do not copy that key. `DATABASE_URL` is the app's sync URL. Local development uses `postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot`. The app opens one engine from it, and League uses `SessionLocal`. There is no `LEAGUE_DATABASE_URL`. League tests use `LEAGUE_TEST_DATABASE_URL`, default `postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test`. That name is a test environment variable, not an app setting. The QA downgrade runs there so it cannot drop bars in the dev database. There are no Supabase settings. `UNIVERSE_PATH` is the loader input (section 7.1). `SEASON_WEEKS` is still a field on `LeagueSettings` from Week 1. The arena does not read it and does not reset portfolios. `LLM_FAST_MODEL` and `LLM_STRONG_MODEL` are the same: still on the settings object, not what the roster uses. The roster column `llm_model` is the model id.

## 16. Testing strategy

| Area | Tests |
| --- | --- |
| Fill engine | Fills use the first existing `league.bars` row with `t > order_time` and `t <= game_clock`; a gap test (no synthesized bar inside a hole); slippage direction; fractional qty rounding; expiry on halt; one Massive fallback fetch then expiry |
| Risk engine | Each limit in section 9, per risk level, at the cap and one cent over; processing order; buys spend current cash only; player buys must be in the universe. Stop-loss at the threshold and one cent above. The pending-stop check is the connector's. Agent and LLM paths cannot set `rationales.system`. Only the stop-loss result may, and that row has empty `graph_path` and `news_ids` with `validated = true`. |
| Property tests (hypothesis) | For random order sequences: cash never < 0, qty never < 0, equity = cash + Σ positions, ghost and actual diverge only via player orders. The arena does not create a ghost book or a player order. The tests stay, because the simulator still implements both |
| No look-ahead | A minute bar's close is used only once `t + 1 minute <= now` (section 7.2). A lab run on synthetic data with a known future spike must not see it |
| Rationale validation | Database: an ungrounded rationale with an empty path is accepted (`test_ungrounded_rationale_accepts_an_empty_graph_path`); empty or blank news is still rejected (`test_ungrounded_rationale_still_rejects_empty_or_blank_news`); a grounded non-system rationale with an empty path is rejected (`test_grounded_nonsystem_rationale_rejects_an_empty_graph_path`). Neo4j edge checks are step 2.3 (`backend/app/league/paths.py`). The app rule that `rationales.grounding` equals `agents.grounding_enabled` is tested by the decision-cycle insert (`test_valid_grounded_order_stores_the_relationship_and_the_cutoff`). |
| Agent graph | LLM mocked with fixed JSON; retry path; empty proposals; one grounded cycle and its ungrounded twin. `require_configured_model` refuses `'unconfigured'` (`test_unconfigured_model_is_refused`). The cycle itself is Week 2. |
| API | Read-only arena and lab routes. No player-order route and no approve route. Week 4. Not tested yet |
| Frontend | Leaderboard renders the roster and the SPY row. A grounded trade mounts the 3D path. An ungrounded trade does not. Week 4. Not tested yet |

## 17. Observability

Structured logs (`structlog`) with `cycle_id`, `agent_id`, `order_id`.

From Week 2, every cycle writes:

- tokens in, tokens out, and cost in USD. The process counters are `quantpilot_league_tokens_in_total{agent}` and `quantpilot_league_tokens_out_total{agent}`. The agent label is the roster name. There is no direction label.
- latency, from `started_at` to `finished_at`
- proposals made
- proposals rejected by validation, each with the rule that failed
- proposals dropped by risk, each with the section 9 reason

The log line and the `agent_cycles` row carry the same counts. Those columns are in migration 0001.

Week 2 also traces every cycle with LangSmith and OpenTelemetry. Both are already in the repo. The LLM call's span carries the prompt, tokens, cost status, latency, and the provider that served it, and it is keyed by `cycle_id` and `agent_id`. The trace is optional: with no keys it is a no-op. It never logs secrets. The Evaluation Lab reads these traces. Tool calls and the validation result are added when the cycle exists.

`/admin` is a read-only page on the same machine: cycles per hour, validation failure rate, LLM cost per day, fills per hour, WebSocket connections. It is not a player admin and it is not role-gated for a human league. Week 4.

Alerts: marketdata stale > 5 min during market hours; simulator lag > 2 min.

## 18. Build plan (5 weeks)

| Week | Build | Done when |
| --- | --- | --- |
| 1 | Simulator, done: `league` schema (0001 now includes the arena columns in section 6.2), the small universe fixture, game clock, Massive historical 1-minute backfill into `league.bars`, offline XNYS calendar, pure fill and risk functions, repository, property tests, and a one-day replay that reads `league.bars`. Real bars are never committed. Tests use synthetic bars on `quantpilot_test`. No live poller and no IEX check. Step 12 is `scripts/build_universe.py`: today's S&P 500 list plus the section 7.1 ETFs, checked with Massive reference data (`GET /v3/reference/tickers/{ticker}`), not a broker asset list. The check cache is gitignored. `config/universe.csv` is written only when every symbol has been checked. | The replay script places seeded orders for one day of bars already in `league.bars` and the invariants hold. `public` is unchanged. The replay does not fetch. Step 12 prints how many symbols it wrote and how many it dropped, and it does not invent a market cap. |
| 2 | The agent. News impact events, the interest subgraph, the LangGraph cycle, rationale validation against Neo4j, grounded and ungrounded modes, the provider-agnostic model call, LangSmith and OpenTelemetry traces keyed by `cycle_id` and `agent_id`, the section 17 metrics, and the scheduler that runs the roster every XNYS session. The insert path checks that `rationales.grounding` equals `agents.grounding_enabled`. | One grounded cycle and its ungrounded twin trade on the same bars. The grounded trade has a validated path. The ungrounded trade has real news ids, an empty path, and `grounding=false`. Both went through `apply_risk`. The cycle row has tokens, cost, latency, and the reject and drop reasons. A trace exists when keys are set, and the same cycle is a no-op when they are absent. |
| 3 | Evaluation Lab. Backfill the historical window into `league.bars`. A runner executes every roster config on that window. The stored experiment is grounded open-weight vs grounded frontier vs ungrounded frontier, same style and window. Same seed and the input-hash cache make a second run reuse the LLM responses. | One stored run reports, per config, return vs SPY, Sharpe, max drawdown, trade count, `validation_reject_rate`, `unsupported_claim_rate`, LLM cost per agent-day, and latency. The three-way comparison is the first table. The page states the knowledge-cutoff caveat and the section 7.1 survivorship caveat. A rerun with the same hash does not call the provider. |
| 4 | API, WebSocket, and the dashboard: arena leaderboard, per-agent equity vs SPY, trade feed, the 3D graph for a grounded trade, the lab results page, and the market-galaxy landing page. | The board moves when a fill is written. A grounded trade shows the path. An ungrounded trade shows the flag and does not mount the graph. |
| 5 | Deploy. The arena runs every trading day. The read-only MCP server (section 12.1). README and a findings write-up. A demo video. | The daily job is on a schedule. The MCP test fails if any tool writes. The write-up includes a losing window if there is one, and the video shows one grounded path and the lab table. |

## 19. Out of scope for v1

Real-money trading or broker integration · options, crypto, shorting, margin · dividends · mobile native apps · non-US markets · user-written strategies · pruning or partitioning of `league.bars`.

Post-Week-3 stretch goal, not built: supply-chain edges from SEC 10-K "major customers" disclosures, using the CIKs stored in `config/universe_meta.csv`. That source is what would put `SUPPLIES` and `CUSTOMER_OF` under the same coverage as the GICS competitor graph.

Also out of scope, removed from this product: human leagues, invite codes, league membership, player-facing seasons, achievements, XP, levels, a trophy room, approve mode, weekly recap cards, OG images, player onboarding, a player-order UI, and a launch that needs real users. `validate_player_order` stays in the simulator and is not exposed.

## 20. Metrics to report (resume / demo)

- Roster size, cycles run, trades filled
- `validation_reject_rate` for grounded agents, and `unsupported_claim_rate` across grounded open-weight, grounded frontier, and ungrounded frontier
- Return, Sharpe, and max drawdown vs SPY, including a window that loses
- p95 latency: event published → fill, and the cycle latency stored on `agent_cycles`
- LLM cost per agent-day

## 21. Disclaimers

QuantPilot League is a simulated research arena. It does not provide investment advice. Past or simulated performance does not predict future results. An LLM backtest can be optimistic when the model has already seen the events (section 11).
