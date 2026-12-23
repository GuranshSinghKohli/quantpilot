import { ArrowDown } from "lucide-react";

interface Node {
  name: string;
  detail: string;
}

const PLATFORM: Node[] = [
  { name: "Sources", detail: "Massive news + bars, SEC tickers" },
  { name: "Kafka 4.3", detail: "single-node KRaft" },
  { name: "Raw lake", detail: "MinIO (S3 API)" },
  { name: "PySpark 4.1", detail: "batch, local[*]" },
  { name: "Postgres 16", detail: "canonical tables + pgvector" },
];

const PLATFORM_BRANCH: Node[] = [
  { name: "Neo4j 5", detail: "projected company graph" },
  { name: "LangGraph research", detail: "served by FastAPI /api" },
];

const LEAGUE: Node[] = [
  { name: "Massive", detail: "daily + 1-min bars, news" },
  { name: "Postgres league", detail: "bars, closes, impact events" },
  { name: "Decision cycle", detail: "grounded / ungrounded twins via OpenRouter" },
  { name: "Risk + fills", detail: "deterministic risk engine, next-bar fills" },
  { name: "Lab view", detail: "league.lab_twin_days" },
  { name: "Snapshot", detail: "export script + GET /api/league/lab" },
  { name: "/lab", detail: "Next.js, committed eval-v3.json" },
];

function Lane({ title, path, nodes, branch }: { title: string; path: string; nodes: Node[]; branch?: Node[] }) {
  return (
    <div className="min-w-0 [overflow-wrap:anywhere]">
      <div className="mb-4 border-b border-line pb-3">
        <h3 className="text-16 font-semibold text-fg">{title}</h3>
        <span className="font-mono text-14 text-muted">{path}</span>
      </div>
      <ol className="space-y-2">
        {nodes.map((node, index) => (
          <li key={node.name} className="flex items-center gap-3">
            {index === 0 ? (
              <span aria-hidden className="mx-1 h-2 w-2 shrink-0 rounded-full bg-brand" />
            ) : (
              <ArrowDown aria-hidden className="h-4 w-4 shrink-0 text-brand" />
            )}
            <div className="grid min-h-16 flex-1 content-center rounded-control bg-raised px-3 py-2 text-14 xl:grid-cols-[8rem_1fr] xl:items-center xl:gap-2">
              <p className="font-medium text-fg">{node.name}</p>
              <p className="text-muted">{node.detail}</p>
            </div>
          </li>
        ))}
        {branch && (
            <li className="pl-7">
              <ul className="grid grid-cols-2 gap-2" aria-label="Postgres feeds both">
                {branch.map((node) => (
                  <li key={node.name} className="rounded-control border border-line px-2 py-2 sm:px-3">
                    <ArrowDown aria-hidden className="mb-2 h-4 w-4 text-brand" />
                    <p className="text-14 font-medium text-fg">{node.name}</p>
                    <p className="mt-0.5 text-14 leading-snug text-muted">{node.detail}</p>
                  </li>
                ))}
              </ul>
            </li>
        )}
      </ol>
    </div>
  );
}

/** The README's two-lane flow, as shipped. Target-only tech is not drawn. */
export default function ArchitectureDiagram() {
  return (
    <figure className="grid gap-6 lg:grid-cols-2 lg:gap-8" aria-label="Architecture: platform lane and league lane">
      <Lane title="Platform lane" path="app/pipeline, app/research" nodes={PLATFORM} branch={PLATFORM_BRANCH} />
      <Lane title="League lane" path="app/league" nodes={LEAGUE} />
      <figcaption className="text-14 leading-relaxed text-muted lg:col-span-2">
        The lanes share Postgres and Neo4j. Neo4j candidate paths ground the decision cycle; league orders and impact
        events also publish to Kafka. Full diagram in the README.
      </figcaption>
    </figure>
  );
}
