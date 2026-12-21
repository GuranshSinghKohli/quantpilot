import { ArrowDown, ArrowRight } from "lucide-react";
import { Fragment } from "react";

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
    <div>
      <div className="mb-3 flex flex-wrap items-baseline gap-x-3">
        <h3 className="text-14 font-semibold text-fg">{title}</h3>
        <span className="font-mono text-12 text-muted">{path}</span>
      </div>
      <ol className="flex flex-col items-stretch gap-1.5 lg:flex-row lg:items-center lg:gap-1">
        {nodes.map((node, index) => (
          <Fragment key={node.name}>
            {index > 0 && (
              <li aria-hidden className="flex justify-center text-muted lg:block">
                <ArrowDown className="h-4 w-4 lg:hidden" />
                <ArrowRight className="hidden h-4 w-4 lg:block" />
              </li>
            )}
            <li className="rounded-control border border-line bg-raised px-3 py-2 lg:min-w-0 lg:flex-1">
              <p className="text-12 font-medium text-fg">{node.name}</p>
              <p className="mt-0.5 text-12 leading-snug text-muted">{node.detail}</p>
            </li>
          </Fragment>
        ))}
        {branch && (
          <>
            <li aria-hidden className="flex justify-center text-muted lg:block">
              <ArrowDown className="h-4 w-4 lg:hidden" />
              <ArrowRight className="hidden h-4 w-4 lg:block" />
            </li>
            <li className="lg:min-w-0 lg:flex-[2]">
              <ul className="grid grid-cols-2 gap-1.5 lg:grid-cols-1" aria-label="Postgres feeds both">
                {branch.map((node) => (
                  <li key={node.name} className="rounded-control border border-line bg-raised px-3 py-2">
                    <p className="text-12 font-medium text-fg">{node.name}</p>
                    <p className="mt-0.5 text-12 leading-snug text-muted">{node.detail}</p>
                  </li>
                ))}
              </ul>
            </li>
          </>
        )}
      </ol>
    </div>
  );
}

/** The README's two-lane flow, as shipped. Target-only tech is not drawn. */
export default function ArchitectureDiagram() {
  return (
    <figure className="space-y-6" aria-label="Architecture: platform lane and league lane">
      <Lane title="Platform lane" path="app/pipeline, app/research" nodes={PLATFORM} branch={PLATFORM_BRANCH} />
      <Lane title="League lane" path="app/league" nodes={LEAGUE} />
      <figcaption className="text-12 leading-relaxed text-muted">
        The lanes share Postgres and Neo4j. Neo4j candidate paths ground the decision cycle; league orders and impact
        events also publish to Kafka. Full diagram in the README.
      </figcaption>
    </figure>
  );
}
