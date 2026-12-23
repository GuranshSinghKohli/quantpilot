import { ArrowRight, FlaskConical, Telescope } from "lucide-react";
import Link from "next/link";
import {
  ciPp,
  count,
  hallucinationHeadline,
  headlineClaim,
  pct,
  pp,
  type LabSnapshot,
} from "@/lib/lab";
import { NOT_SHIPPED, REPO_URL, STACK_CHIPS } from "@/lib/stack";
import { HeadlineDisclosures } from "@/components/lab/HeadlineDisclosures";
import { ArmSwatch, VerdictChip } from "@/components/lab/LabParts";
import { ARM_COLOR } from "@/components/lab/palette";
import { Badge } from "@/components/ui/Badge";
import { ButtonLink } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { GithubMark } from "@/components/ui/GithubMark";
import { SectionHeader } from "@/components/ui/SectionHeader";
import ArchitectureDiagram from "./ArchitectureDiagram";
import { Horizon } from "./HomeIntro";
import WorkflowAtlas from "./WorkflowAtlas";

function HeadlineCard({ snapshot }: { snapshot: LabSnapshot }) {
  const headline = hallucinationHeadline(snapshot);
  const top = Math.max(headline.from ?? 0, headline.to ?? 0) || 1;
  const bars = [
    { arm: "ungrounded" as const, label: "Ungrounded", value: headline.from },
    { arm: "grounded" as const, label: "Grounded", value: headline.to },
  ];
  return (
    <div data-testid="headline-card" className="rounded-card border border-line bg-surface p-5 shadow-subtle sm:p-8">
      <div className="grid gap-8 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)] lg:items-center">
        <div>
          <p className="text-pretty text-20 font-semibold leading-snug text-fg sm:text-2xl">{headlineClaim(headline)}</p>
          <HeadlineDisclosures snapshot={snapshot} headline={headline} className="mt-4" />
          <p className="num mt-4 text-14 leading-relaxed text-muted">
            Paired difference {pp(headline.diff?.estimate)}, {headline.ciLevel} CI{" "}
            {ciPp(headline.diff?.ci_low ?? null, headline.diff?.ci_high ?? null)} · {count(snapshot.meta.session_dates.count)}{" "}
            paired session days
          </p>
          <div className="mt-5 flex flex-wrap items-center gap-3">
            <VerdictChip item={headline.diff} align="start" />
            <Link
              href="/lab"
              className="group inline-flex items-center gap-1.5 rounded-[6px] text-15 font-medium text-brand hover:underline hover:underline-offset-4"
            >
              See the evidence in the Eval Lab
              <ArrowRight aria-hidden className="h-4 w-4 transition-transform duration-base ease-out-expo group-hover:translate-x-0.5" />
            </Link>
          </div>
        </div>
        <div className="space-y-3">
          <p className="text-15 font-medium text-fg">Hallucinated sells per sell proposal</p>
          {bars.map((bar) => (
            <div key={bar.arm}>
              <div className="mb-1.5 flex items-center justify-between text-14">
                <span className="flex items-center gap-2 text-fg">
                  <ArmSwatch arm={bar.arm} />
                  {bar.label}
                </span>
                <span className="num text-fg">{pct(bar.value)}</span>
              </div>
              <div className="h-4 rounded-control bg-raised">
                <div
                  className="h-full rounded-control"
                  style={{ width: `${((bar.value ?? 0) / top) * 100}%`, background: ARM_COLOR[bar.arm] }}
                />
              </div>
            </div>
          ))}
          <p className="border-t border-line pt-3 text-14 text-muted">
            Per trade (ungrounded → grounded):{" "}
            <span className="num whitespace-nowrap text-fg">{pct(headline.tradeFrom)} → {pct(headline.tradeTo)}</span>
          </p>
        </div>
      </div>
    </div>
  );
}

export default function Overview({ snapshot }: { snapshot: LabSnapshot }) {
  const { meta } = snapshot;
  const styles = new Set(snapshot.per_twin.map((twin) => twin.style)).size;
  return (
    <div className="space-y-12 lg:space-y-16">
      <header className="bench-hero grid items-center gap-6 lg:grid-cols-[1.1fr_1fr] lg:gap-8">
        <div className="qp-home-backdrop" aria-hidden>
          <Horizon id="qp-home-waves" />
        </div>
        <div className="space-y-5">
          <h1 className="max-w-[24ch]">
            Does a <span className="lg:whitespace-nowrap">knowledge graph</span> make LLM agents hallucinate less?
          </h1>
          <p className="max-w-[56ch] text-pretty text-16 leading-relaxed text-muted xl:text-20 xl:leading-relaxed">
            A paired test of twin trading agents over {count(meta.session_dates.count)} replayed market days, on a Kafka ·
            Spark · Postgres · Neo4j · LangGraph platform.
          </p>
          <div className="grid gap-3 pt-2 min-[420px]:flex min-[420px]:flex-wrap">
            <ButtonLink href="/lab" variant="primary">
              Open the Eval Lab
              <ArrowRight aria-hidden className="h-4 w-4" />
            </ButtonLink>
            <ButtonLink href={REPO_URL} external>
              <GithubMark className="h-4 w-4" />
              Source on GitHub
            </ButtonLink>
          </div>
        </div>
        <WorkflowAtlas />
      </header>

      <section aria-labelledby="headline-result" className="space-y-4">
        <h2 id="headline-result" className="sr-only">
          Headline result
        </h2>
        <HeadlineCard snapshot={snapshot} />
      </section>

      <section aria-label="What is here" className="grid gap-8 border-b border-line pb-12 lg:grid-cols-2 lg:gap-12">
        <article className="flex flex-col">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="flex items-center gap-2.5 text-20 font-semibold text-fg">
              <Telescope aria-hidden className="h-5 w-5 text-brand" strokeWidth={1.75} />
              Research agent
            </h2>
            <Badge>Needs the backend</Badge>
          </div>
          <p className="mt-3 text-16 leading-relaxed text-muted">
            LangGraph specialists (news, company, technology, market, evidence) answer from a bounded evidence package.
            A hallucination guard and a verifier mark every finding supported, uncertain or unsupported, with its source
            URL. Jobs run through a Postgres outbox and Kafka.
          </p>
          <div className="mt-auto pt-5">
            <Link href="/research" className="inline-flex items-center gap-1.5 rounded-[6px] text-15 font-medium text-brand hover:underline hover:underline-offset-4">
              Open Research
              <ArrowRight aria-hidden className="h-4 w-4" />
            </Link>
          </div>
        </article>
        <article className="flex flex-col">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="flex items-center gap-2.5 text-20 font-semibold text-fg">
              <FlaskConical aria-hidden className="h-5 w-5 text-brand" strokeWidth={1.75} />
              Eval Lab
            </h2>
            <Badge tone="positive" dot>
              Works offline
            </Badge>
          </div>
          <p className="mt-3 text-16 leading-relaxed text-muted">
            {count(snapshot.per_twin.length)} paper-trading twins ({count(meta.models.length)} models × {count(styles)} styles ×
            grounded or not) on a T+1 replay of {count(meta.session_dates.count)} sessions. Only the grounded twin sees Neo4j
            candidate paths. Every difference is paired, with a block-bootstrap CI.
          </p>
          <div className="mt-auto pt-5">
            <Link href="/lab" className="inline-flex items-center gap-1.5 rounded-[6px] text-15 font-medium text-brand hover:underline hover:underline-offset-4">
              Open the Eval Lab
              <ArrowRight aria-hidden className="h-4 w-4" />
            </Link>
          </div>
        </article>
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
        <div className="grid gap-x-8 gap-y-6 sm:grid-cols-2 lg:grid-cols-3">
          {STACK_CHIPS.map((group) => (
            <div key={group.group} className="border-t border-line pt-4">
              <h3 className="mb-2 text-16 font-semibold">{group.group}</h3>
              <ul className="space-y-1 text-15 text-muted">
                {group.items.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
          ))}
          <div className="border-t border-dashed border-line-strong pt-4">
            <h3 className="mb-2 text-16 font-semibold">Target design, not shipped</h3>
            <ul className="space-y-1 text-15 text-muted">
              {NOT_SHIPPED.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        </div>
      </section>
    </div>
  );
}
