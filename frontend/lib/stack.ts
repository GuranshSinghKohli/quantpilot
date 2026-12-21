/** Single source for on-desk + README stack copy. Only list what is real. */

export const REPO_URL = "https://github.com/GuranshSinghKohli/quantpilot";

/** Shipped layers, matching the README "Tech stack" table. */
export const STACK_CHIPS: { group: string; items: string[] }[] = [
  { group: "Ingest and process", items: ["Kafka 4.3 (KRaft)", "MinIO / S3 raw lake", "PySpark 4.1 (local[*])", "pyarrow loader"] },
  { group: "Storage and graph", items: ["PostgreSQL 16 + pgvector", "SQLAlchemy 2 + Alembic", "Neo4j 5.26"] },
  { group: "Agents and eval", items: ["LangGraph 0.6", "OpenRouter: gpt-4o-mini, Mistral Small 24B", "Block bootstrap CIs"] },
  { group: "API and UI", items: ["FastAPI", "Next.js 14", "TypeScript", "Tailwind"] },
  { group: "Ship and observe", items: ["Docker Compose", "Terraform (AWS staging layout)", "Prometheus /metrics", "pytest + Hypothesis", "GitHub Actions"] },
];

/** Named in the target architecture, not running in this repo. */
export const NOT_SHIPPED = ["Standing Spark cluster", "Airflow", "Grafana", "Live broker"];

export const PROJECT_LINE =
  "Flagship systems project — market & technology intelligence, not a trading product.";

export const WORKFLOW =
  "Event → Entity → Relationship → Market → Research → Verification → Report";

export const CURRENT_STACK: { layer: string; tech: string }[] = [
  { layer: "Frontend", tech: "Next.js 14, TypeScript, Tailwind" },
  { layer: "API", tech: "Python, FastAPI" },
  { layer: "Agents", tech: "LangGraph + OpenAI; bounded master research; async research jobs via Kafka outbox (compose profile research)" },
  { layer: "Store", tech: "PostgreSQL / SQLite (Alembic), optional Redis, ChromaDB (investigation memory), pgvector (retrieval index)" },
  { layer: "Tools", tech: "MCP, yfinance, SEC EDGAR" },
  {
    layer: "Ingest",
    tech: "Massive + SEC adapters → Kafka (single-node KRaft) → lake writer → MinIO raw lake (compose profile)",
  },
  {
    layer: "Process",
    tech: "PySpark 4.1 batch, local[*] in one container: raw JSON → validated Parquet + rejects + manifests",
  },
  {
    layer: "Load",
    tech: "Manifest-driven canonical loader (pyarrow): processed Parquet → validated, idempotent upserts into Postgres",
  },
  {
    layer: "Graph",
    tech: "Postgres entities/relationships/aliases/candidates/events/event_impacts (SoT) → optional Neo4j 5 projection + reconcile/repair (profiles graph, graph-test)",
  },
  { layer: "Ship", tech: "Docker Compose, GitHub Actions, Pytest (SQLite + Postgres tiers)" },
  {
    layer: "Observe",
    tech: "GET /metrics (Prometheus text), optional Prometheus scrape, pipeline-status/check/reconcile CLI",
  },
];

export const TARGET_STACK: { layer: string; tech: string }[] = [
  { layer: "Stream", tech: "Managed Kafka (RF ≥ 3), more stream consumers" },
  { layer: "Lake", tech: "AWS S3, Spark cluster, Airflow" },
  { layer: "Agents", tech: "Managed research worker fleet (not shipped)" },
  { layer: "Infra", tech: "Terraform, AWS, OTel / Grafana" },
];
