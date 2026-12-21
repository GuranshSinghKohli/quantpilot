import { ArrowRight, FlaskConical, Telescope } from "lucide-react";
import Link from "next/link";
import {
  ciPp,
  count,
  hallucinationHeadline,
  headlineClaim,
  pct,
  pp,
  verdict,
  type LabSnapshot,
} from "@/lib/lab";
import { NOT_SHIPPED, REPO_URL, STACK_CHIPS } from "@/lib/stack";
import { ArmSwatch, VERDICT_TONE } from "@/components/lab/LabParts";
import { ARM_COLOR } from "@/components/lab/palette";
import { Badge } from "@/components/ui/Badge";
import { ButtonLink } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { GithubMark } from "@/components/ui/GithubMark";
import { SectionHeader } from "@/components/ui/SectionHeader";
import ArchitectureDiagram from "./ArchitectureDiagram";

function HeadlineCard({ snapshot }: { snapshot: LabSnapshot }) {
  const headline = hallucinationHeadline(snapshot);
  const top = Math.max(headline.from ?? 0, headline.to ?? 0) || 1;
  const bars = [
    { arm: "ungrounded" as const, label: "Ungrounded", value: headline.from },
    { arm: "grounded" as const, label: "Grounded", value: headline.to },
  ];
  return (
    <Link
      href="/lab"
      data-testid="headline-card"
      className="group block rounded-card border border-line bg-surface p-6 shadow-subtle transition-colors duration-base ease-out-expo hover:border-line-strong hover:bg-raised sm:p-8"
    >
      <div className="grid gap-8 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)] lg:items-center">
        <div>
          <p className="text-28 font-semibold text-fg sm:text-40">{headlineClaim(headline)}</p>
          <p className="num mt-4 text-14 leading-relaxed text-muted">
            {pct(headline.from)} → {pct(headline.to)} of trades · {pp(headline.diff?.estimate)}, 95% CI{" "}
            {ciPp(headline.diff?.ci_low ?? null, headline.diff?.ci_high ?? null)} · {count(snapshot.meta.session_dates.count)}{" "}
            paired session days
          </p>
          <div className="mt-5 flex flex-wrap items-center gap-3">
            <Badge tone={VERDICT_TONE[verdict(headline.diff).tone]} dot>
              {headline.diff?.excludes_zero ? "CI excludes 0" : "CI includes 0"}
            </Badge>
            <span className="inline-flex items-center gap-1.5 text-14 font-medium text-brand">
              See the evidence in the Eval Lab
              <ArrowRight aria-hidden className="h-4 w-4 transition-transform duration-base ease-out-expo group-hover:translate-x-0.5" />
            </span>
          </div>
        </div>
        <div className="space-y-3" aria-hidden>
          {bars.map((bar) => (
            <div key={bar.arm}>
              <div className="mb-1.5 flex items-center justify-between text-12">
                <span className="flex items-center gap-2 text-fg">
                  <ArmSwatch arm={bar.arm} />
                  {bar.label}
                </span>
                <span className="num text-fg">{pct(bar.value)}</span>
              </div>
              <div className="h-3 rounded-pill bg-raised">
                <div
                  className="h-full rounded-pill"
                  style={{ width: `${((bar.value ?? 0) / top) * 100}%`, background: ARM_COLOR[bar.arm] }}
                />
              </div>
            </div>
          ))}
          <p className="text-12 text-muted">{headline.name}: hallucinated sells as a share of trades.</p>
        </div>
      </div>
    </Link>
  );
}

export default function Overview({ snapshot }: { snapshot: LabSnapshot }) {
  const { meta } = snapshot;
  const styles = new Set(snapshot.per_twin.map((twin) => twin.style)).size;
  return (
    <div className="space-y-14">
      <header className="space-y-5">
        <h1 className="max-w-[30ch] text-28 font-semibold text-fg sm:text-40">
          Research agents that cite their evidence, and a paired test of whether a knowledge graph keeps LLM agents
          honest.
        </h1>
        <p className="max-w-[70ch] text-16 leading-relaxed text-muted">
          A data and AI systems project: Kafka, Spark, Postgres, Neo4j and LangGraph wired end to end, plus an
          evaluation with confidence intervals. It is a research bench, not a trading product.
        </p>
        <div className="flex flex-wrap gap-3">
          <ButtonLink href="/lab" variant="primary">
            Open the Eval Lab
            <ArrowRight aria-hidden className="h-4 w-4" />
          </ButtonLink>
          <ButtonLink href={REPO_URL} external>
            <GithubMark className="h-4 w-4" />
            Source on GitHub
          </ButtonLink>
        </div>
      </header>

      <section aria-labelledby="headline-result" className="space-y-4">
        <h2 id="headline-result" className="sr-only">
          Headline result
        </h2>
        <HeadlineCard snapshot={snapshot} />
      </section>

      <section aria-label="What is here" className="grid gap-4 md:grid-cols-2">
        <Card as="article" className="flex flex-col">
          <div className="flex items-center justify-between gap-3">
            <h2 className="flex items-center gap-2.5 text-20 font-semibold text-fg">
              <Telescope aria-hidden className="h-5 w-5 text-muted" strokeWidth={1.75} />
              Research agent
            </h2>
            <Badge>Needs the backend</Badge>
          </div>
          <p className="mt-3 text-14 leading-relaxed text-muted">
            LangGraph specialists (news, company, technology, market, evidence) answer from a bounded evidence package.
            A hallucination guard and a verifier mark every finding supported, uncertain or unsupported, with its source
            URL. Jobs run through a Postgres outbox and Kafka.
          </p>
          <div className="mt-auto pt-5">
            <Link href="/research" className="inline-flex items-center gap-1.5 rounded-[6px] text-14 font-medium text-brand hover:underline hover:underline-offset-4">
              Open Research
              <ArrowRight aria-hidden className="h-4 w-4" />
            </Link>
          </div>
        </Card>
        <Card as="article" className="flex flex-col">
          <div className="flex items-center justify-between gap-3">
            <h2 className="flex items-center gap-2.5 text-20 font-semibold text-fg">
              <FlaskConical aria-hidden className="h-5 w-5 text-muted" strokeWidth={1.75} />
              Eval Lab
            </h2>
            <Badge tone="positive" dot>
              Works offline
            </Badge>
          </div>
          <p className="mt-3 text-14 leading-relaxed text-muted">
            {count(snapshot.per_twin.length)} paper-trading twins ({count(meta.models.length)} models × {count(styles)} styles ×
            grounded or not) on a T+1 replay of {count(meta.session_dates.count)} sessions. Only the grounded twin sees Neo4j
            candidate paths. Every difference is paired, with a block-bootstrap CI.
          </p>
          <div className="mt-auto pt-5">
            <Link href="/lab" className="inline-flex items-center gap-1.5 rounded-[6px] text-14 font-medium text-brand hover:underline hover:underline-offset-4">
              Open the Eval Lab
              <ArrowRight aria-hidden className="h-4 w-4" />
            </Link>
          </div>
        </Card>
      </section>

      <section id="architecture" className="space-y-5">
        <SectionHeader
          anchor="architecture"
          title="Architecture"
          description="Two lanes over shared Postgres and Neo4j. Only shipped components are drawn."
        />
        <Card>
          <ArchitectureDiagram />
        </Card>
      </section>

      <section id="stack" className="space-y-5">
        <SectionHeader anchor="stack" title="Tech stack" description="What runs in this repo today, and what is only in the target design." />
        <div className="grid gap-x-8 gap-y-5 sm:grid-cols-2 lg:grid-cols-3">
          {STACK_CHIPS.map((group) => (
            <div key={group.group}>
              <h3 className="mb-2 text-12 font-medium text-muted">{group.group}</h3>
              <ul className="flex flex-wrap gap-1.5">
                {group.items.map((item) => (
                  <li key={item} className="rounded-pill border border-line bg-surface px-2.5 py-1 text-12 text-fg">
                    {item}
                  </li>
                ))}
              </ul>
            </div>
          ))}
          <div>
            <h3 className="mb-2 text-12 font-medium text-muted">Target design, not shipped</h3>
            <ul className="flex flex-wrap gap-1.5">
              {NOT_SHIPPED.map((item) => (
                <li key={item} className="rounded-pill border border-dashed border-line-strong px-2.5 py-1 text-12 text-muted">
                  {item}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </section>
    </div>
  );
}
