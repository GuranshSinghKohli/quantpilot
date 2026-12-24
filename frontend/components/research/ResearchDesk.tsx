"use client";

import { ArrowRight, CornerDownLeft, RefreshCw, Search, ServerOff } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import AppShell, { SourceChip } from "@/components/shell/AppShell";
import { SignalField } from "@/components/shell/SignalField";
import { Badge, type Tone } from "@/components/ui/Badge";
import { Button, ButtonLink } from "@/components/ui/Button";
import { Callout } from "@/components/ui/Callout";
import { Card } from "@/components/ui/Card";
import { CodeBlock } from "@/components/ui/CodeBlock";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { API_URL, ApiError, checkApiHealth, fetchResearchJob, submitResearchJob } from "@/lib/api";
import {
  POLL_INTERVAL_MS,
  type CitationView,
  type FindingView,
  type ResearchDeskModel,
  pollResearch,
  researchModel,
} from "@/lib/researchDesk";
import { submitBody } from "@/lib/researchSubmit";
import { cn } from "@/lib/utils";

export const EXAMPLE_PROMPTS = [
  "What recent NVIDIA developments coincided with notable market movement?",
  "How is TSMC connected to AI accelerator suppliers, and what changed recently?",
  "What did Microsoft's latest SEC filings say about its OpenAI partnership?",
];

export const BACKEND_COMMANDS = [
  "# repo root: Postgres + Redis, then the",
  "# FastAPI service on :8000",
  "make db",
  "make api",
].join("\n");

type Health = "checking" | "online" | "offline";
type Phase = "idle" | "submitting" | "polling" | "ready" | "error";

export interface ResearchDeps {
  checkHealth?: (() => Promise<boolean>) | null;
  submit?: (query: string) => Promise<{ research_id: string; status: string }>;
  fetchJob?: (researchId: string) => Promise<Record<string, unknown>>;
}

export default function ResearchDesk({
  // Only next dev has an implicit localhost API. Static deployments need an explicit URL.
  checkHealth = API_URL || process.env.NODE_ENV === "development" ? checkApiHealth : null,
  submit = submitResearchJob,
  fetchJob = fetchResearchJob,
}: ResearchDeps) {
  const [health, setHealth] = useState<Health>(checkHealth ? "checking" : "offline");
  const [query, setQuery] = useState("");
  const [phase, setPhase] = useState<Phase>("idle");
  const [model, setModel] = useState<ResearchDeskModel | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [researchId, setResearchId] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!checkHealth) return;
    let active = true;
    checkHealth()
      .then((ok) => active && setHealth(ok ? "online" : "offline"))
      .catch(() => active && setHealth("offline"));
    return () => {
      active = false;
    };
  }, [checkHealth, retry]);

  useEffect(() => {
    if (!researchId || phase !== "polling") return;
    const controller = new AbortController();
    let active = true;
    pollResearch(() => fetchJob(researchId), { intervalMs: POLL_INTERVAL_MS, signal: controller.signal })
      .then((next) => {
        if (!active) return;
        setModel(next);
        setPhase("ready");
      })
      .catch((err: unknown) => {
        if (!active || controller.signal.aborted) return;
        setError(err instanceof ApiError ? err.message : "Research status could not be read.");
        setPhase("error");
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [researchId, phase, fetchJob]);

  async function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (health !== "online") return;
    setError(null);
    setModel(null);
    let body: { query: string };
    try {
      body = submitBody(query);
    } catch {
      setError("Enter a research question.");
      setPhase("error");
      return;
    }
    setPhase("submitting");
    try {
      const accepted = await submit(body.query);
      setResearchId(accepted.research_id);
      setModel(researchModel({ research_id: accepted.research_id, status: accepted.status, request: { query: body.query } }));
      setPhase("polling");
    } catch (err: unknown) {
      setError(err instanceof ApiError ? err.message : "Research could not be submitted.");
      setPhase("error");
    }
  }

  const busy = phase === "submitting" || phase === "polling";
  const disabled = health !== "online" || busy;
  const chip =
    health === "online" ? (
      <SourceChip state="live" label="Live API" />
    ) : health === "checking" ? (
      <SourceChip state="checking" label="Live API · checking" />
    ) : (
      <SourceChip state="offline" label="Live API · offline" />
    );

  return (
    <AppShell title="Research" source={chip}>
      <div className="space-y-8 [overflow-wrap:anywhere]">
        <header className="bench-hero lg:py-4">
          <div className="hero-title justify-between">
            <h1 className="hero-copy">Research agent</h1>
            <SignalField scene="research" />
          </div>
          <p className="hero-copy mt-4 max-w-[64ch] text-pretty text-16 leading-relaxed text-muted">
            Ask about a company, technology or market move. Findings keep their verification status and source URLs. A
            market window is a measured return, not a cause.
          </p>
        </header>

        <form onSubmit={onSubmit} className="space-y-4" aria-describedby="research-status">
          <label htmlFor="research-query" className="sr-only">
            Research question
          </label>
          <div
            className={cn(
              "grid grid-cols-[auto_1fr] items-center gap-2 rounded-card border bg-surface p-2 shadow-subtle transition-colors duration-fast sm:grid-cols-[auto_1fr_auto]",
              "border-line-strong focus-within:border-brand focus-within:ring-2 focus-within:ring-brand/30"
            )}
          >
            <Search aria-hidden className="ml-2 h-5 w-5 text-muted" />
            <input
              ref={input}
              id="research-query"
              name="query"
              type="text"
              autoComplete="off"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Ask a research question"
              className="min-h-11 min-w-0 flex-1 bg-transparent text-16 text-fg placeholder:text-muted focus:outline-none"
            />
            <button
              type="submit"
              disabled={disabled}
              className="col-span-full inline-flex min-h-11 items-center justify-center gap-2 rounded-control bg-brand px-4 text-14 font-medium text-brand-ink transition-colors duration-fast hover:bg-brand-hover disabled:cursor-not-allowed disabled:bg-raised disabled:text-muted sm:col-span-1"
            >
              {busy ? "Running" : "Run research"}
              <CornerDownLeft aria-hidden className="hidden h-4 w-4 sm:block" />
            </button>
          </div>
          <div className="grid gap-2 lg:grid-cols-3" role="group" aria-label="Example research questions">
            {EXAMPLE_PROMPTS.map((prompt) => (
              <button
                key={prompt}
                type="button"
                onClick={() => {
                  setQuery(prompt);
                  input.current?.focus();
                }}
                className="group flex min-h-11 items-start gap-2 rounded-control border border-line bg-surface px-4 py-3 text-left text-14 leading-relaxed text-fg transition-colors duration-fast hover:border-brand/50 hover:bg-raised"
              >
                <ArrowRight aria-hidden className="mt-1 h-4 w-4 shrink-0 text-brand motion-safe:transition-transform motion-safe:group-hover:translate-x-0.5" />
                {prompt}
              </button>
            ))}
          </div>
          <p id="research-status" aria-live="polite" className="text-14 text-muted">
            {health === "checking" && "Checking the research API…"}
            {health === "offline" && "The backend is offline, so Run research is disabled."}
            {health === "online" && !busy && "Connected to the research API."}
            {phase === "submitting" && "Submitting…"}
            {phase === "polling" && "Research in progress. Agents are gathering and verifying evidence."}
          </p>
        </form>

        {health === "checking" && (
          <div className="space-y-3" aria-hidden>
            <Skeleton className="h-5 w-64 max-w-full" />
            <Skeleton className="h-24 w-full rounded-card" />
          </div>
        )}

        {health === "offline" && (
          <EmptyState
            icon={ServerOff}
            role="status"
            className="border-solid bg-surface xl:grid xl:grid-cols-2 xl:gap-x-10 xl:py-8"
            actionsClassName="xl:col-start-2 xl:row-span-4 xl:row-start-1 xl:mt-0"
            title="The research agent needs the backend running."
            description={
              checkHealth
                ? "Research runs LangGraph agents against Postgres through the FastAPI service. Start it locally, then check again. If the API runs elsewhere, set NEXT_PUBLIC_API_URL."
                : "This build has no research API configured. To run LangGraph agents locally, start Postgres and FastAPI, then run the frontend with npm run dev from frontend/."
            }
          >
            <CodeBlock code={BACKEND_COMMANDS} label="Terminal" />
            <div className="flex flex-wrap gap-3">
              <ButtonLink href="/lab" variant="primary">
                Explore the Eval Lab (works offline)
                <ArrowRight aria-hidden className="h-4 w-4" />
              </ButtonLink>
              {checkHealth && (
                <Button onClick={() => {
                  setHealth("checking");
                  setRetry((n) => n + 1);
                }}>
                  <RefreshCw aria-hidden className="h-4 w-4" />
                  Check again
                </Button>
              )}
            </div>
          </EmptyState>
        )}

        {error && (
          <Callout tone="error" role="alert" title="Research could not run">
            {error}
          </Callout>
        )}

        {model && <Result model={model} polling={phase === "polling"} />}
      </div>
    </AppShell>
  );
}

const VERIFY_TONE: Record<string, Tone> = { supported: "positive", uncertain: "warn", unsupported: "negative", conflicting: "negative" };

function Stamp({ type, verification }: { type: string; verification: string }) {
  return (
    <div className="flex flex-wrap gap-2">
      <Badge>{type}</Badge>
      <Badge tone={VERIFY_TONE[verification] ?? "neutral"} dot>
        {verification}
      </Badge>
    </div>
  );
}

function ResultSection({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-3">
      <h2 className="text-20 font-semibold text-fg">{title}</h2>
      {children}
    </section>
  );
}

function Result({ model, polling }: { model: ResearchDeskModel; polling: boolean }) {
  return (
    <article className="max-w-[860px] space-y-8" data-testid="research-result">
      <Card>
        <p className="text-16 leading-relaxed text-fg">{model.query}</p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Badge tone={!polling && model.status === "succeeded" ? "positive" : "neutral"} dot>
            {model.statusLabel}
          </Badge>
          {model.researchId && <span className="num text-14 text-muted">{model.researchId}</span>}
          {model.planSource && <span className="text-14 text-muted">plan source {model.planSource}</span>}
        </div>
      </Card>

      {model.terminal && model.summary.length > 0 && (
        <ResultSection title="Executive summary">
          <ul className="space-y-2">
            {model.summary.map((item) => (
              <li key={item.statement} className="text-16 leading-relaxed text-fg">
                {item.statement}
              </li>
            ))}
          </ul>
        </ResultSection>
      )}

      {model.terminal && (
        <ResultSection title="Key findings">
          {model.findings.length === 0 ? (
            <p className="text-14 text-muted">No verified findings were returned.</p>
          ) : (
            <ul className="space-y-3">
              {model.findings.map((item) => (
                <Finding key={`${item.findingType}-${item.statement}`} item={item} citations={model.citations} />
              ))}
            </ul>
          )}
        </ResultSection>
      )}

      {model.citations.some((item) => item.market) && (
        <ResultSection title="Market windows">
          <ul className="space-y-3">
            {model.citations
              .filter((item) => item.market)
              .map((item) => (
                <MarketCard key={item.citationId || item.title} citation={item} />
              ))}
          </ul>
        </ResultSection>
      )}

      {model.excluded.length > 0 && (
        <ResultSection title="Excluded from factual sections">
          <ul className="space-y-3">
            {model.excluded.map((item) => (
              <li key={item.statement} className="rounded-control border border-line bg-surface p-4">
                <Stamp type={item.findingType} verification={item.verification} />
                <p className="mt-2 text-16 leading-relaxed text-muted">{item.statement}</p>
              </li>
            ))}
          </ul>
        </ResultSection>
      )}

      {model.terminal && (
        <ResultSection title="Limitations">
          {model.limitations.length === 0 ? (
            <p className="text-14 text-muted">No additional limitations were recorded.</p>
          ) : (
            <ul className="list-disc space-y-1.5 pl-5 text-16 leading-relaxed text-fg">
              {model.limitations.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          )}
        </ResultSection>
      )}

      {model.agents.length > 0 && (
        <ResultSection title="Agent runs">
          <ul className="num space-y-1 text-14 text-muted">
            {model.agents.map((agent) => (
              <li key={`${agent.agent}-${agent.attempt}`}>
                {agent.agent} {agent.status}
                {agent.attempt ? ` attempt ${agent.attempt}` : ""}
                {agent.error ? ` ${agent.error}` : ""}
              </li>
            ))}
          </ul>
        </ResultSection>
      )}

      {model.error && (
        <Callout tone="error" title="The research job reported an error">
          {model.error}
        </Callout>
      )}
    </article>
  );
}

function Finding({ item, citations }: { item: FindingView; citations: CitationView[] }) {
  const linked = citations.filter((citation) => item.citationIds.includes(citation.citationId));
  return (
    <li className="rounded-control border border-line bg-surface p-4">
      <Stamp type={item.findingType} verification={item.verification} />
      <p className="mt-3 text-16 leading-relaxed text-fg">{item.statement}</p>
      {linked.length > 0 && (
        <ul className="mt-3 space-y-1.5">
          {linked.map((citation, index) => (
            <Citation key={citation.citationId || `${index}`} citation={citation} index={index + 1} />
          ))}
        </ul>
      )}
    </li>
  );
}

function Citation({ citation, index }: { citation: CitationView; index: number }) {
  return (
    <li className="text-14 leading-relaxed text-muted">
      <span className="num text-fg">[{index}] </span>
      {citation.kind === "market_fact" ? "Market data" : citation.title}
      {citation.publisher ? ` · ${citation.publisher}` : ""}
      {citation.publishedAt ? ` · ${citation.publishedAt.slice(0, 10)}` : ""}
      {citation.href ? (
        <>
          {" "}
          <a href={citation.href} target="_blank" rel="noreferrer" className="rounded-[4px] text-brand underline decoration-brand/40 underline-offset-2 hover:decoration-brand">
            Open source
          </a>
        </>
      ) : (
        <span> · Source URL unavailable</span>
      )}
    </li>
  );
}

function MarketCard({ citation }: { citation: CitationView }) {
  const market = citation.market;
  if (!market) return null;
  return (
    <li className="overflow-x-auto rounded-control border border-line bg-surface p-4">
      <p className="text-14 font-medium text-fg">Market data · {market.symbol}</p>
      <p className="mt-1 text-14 text-muted">
        Relative return vs {market.benchmark}. {market.method}
      </p>
      <table className="num mt-3 w-full min-w-[28rem] text-left text-14 text-fg">
        <thead>
          <tr className="text-muted">
            <th className="py-1 pr-3 font-normal">Window</th>
            <th className="py-1 pr-3 font-normal">Return</th>
            <th className="py-1 pr-3 font-normal">Benchmark</th>
            <th className="py-1 font-normal">Relative return</th>
          </tr>
        </thead>
        <tbody>
          {market.windows.map((window) => (
            <tr key={window.label} className="border-t border-line">
              <td className="py-1 pr-3">{window.label}</td>
              <td className="py-1 pr-3">{window.assetReturn}</td>
              <td className="py-1 pr-3">{window.benchmarkReturn}</td>
              <td className="py-1">{window.relativeReturn}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="num mt-2 text-14 text-muted">
        {market.volumeRatio ? `Volume ratio ${market.volumeRatio}` : "Volume ratio unavailable"}
        {market.volatility ? ` · Window volatility ${market.volatility}` : ""}
        {market.eventTradingDate ? ` · T0 ${market.eventTradingDate}` : ""}
      </p>
    </li>
  );
}
