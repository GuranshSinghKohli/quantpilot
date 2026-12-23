"use client";

import { ChevronDown, CirclePlay, ExternalLink, Info } from "lucide-react";
import { useMemo, useState } from "react";
import {
  EVAL_RESULTS_URL,
  ROLLING_DAYS,
  TILE_METRICS,
  armEntry,
  armRates,
  ciPp,
  costLabel,
  count,
  dailySeries,
  denominatorLabel,
  forestBound,
  hallucinationHeadline,
  headlineModel,
  metricDescription,
  metricLabel,
  modelFindings,
  modelLabel,
  pairedMetric,
  pairedScope,
  pct,
  pp,
  rollingMean,
  sellChangeLabel,
  verdict,
  type LabSnapshot,
  type LabSource,
} from "@/lib/lab";
import { Badge } from "@/components/ui/Badge";
import { Callout } from "@/components/ui/Callout";
import { Card } from "@/components/ui/Card";
import { Disclosure } from "@/components/ui/Disclosure";
import { SectionHeader } from "@/components/ui/SectionHeader";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { Sparkline } from "@/components/ui/Sparkline";
import { StatTile } from "@/components/ui/StatTile";
import { Tooltip } from "@/components/ui/Tooltip";
import { SignalField } from "@/components/shell/SignalField";
import AuditPanel from "./AuditPanel";
import ForestPlot, { ForestLegend } from "./ForestPlot";
import { ArmLegend, ArmSwatch, VerdictChip } from "./LabParts";
import OutcomeBars from "./OutcomeBars";
import { ARM_COLOR } from "./palette";
import SectionNav from "./SectionNav";
import TrendChart from "./TrendChart";
import TwinTable from "./TwinTable";
import TwinTestDiagram from "./TwinTestDiagram";

const ALL = "all";

const DELTA_TONE = { better: "positive", worse: "negative", unclear: "neutral", changed: "neutral" } as const;

function Hero({ snapshot }: { snapshot: LabSnapshot }) {
  const { meta } = snapshot;
  const headline = hallucinationHeadline(snapshot);
  const others = modelFindings(snapshot, "action_state_hallucination").filter((f) => f.model !== headline.model);
  const cost = costLabel(meta);
  const facts = [
    `${count(meta.session_dates.count)} session days`,
    `${count(meta.cycles)} cycles`,
    `${count(meta.models.length)} models`,
  ];
  return (
    <header>
      <div className="bench-hero">
        <div className="hero-title">
          <h1 className="hero-copy lab-title">Does knowledge-graph grounding reduce hallucination?</h1>
          <SignalField scene="lab" />
        </div>
        <p className="hero-copy mt-5 max-w-[62ch] text-pretty text-16 leading-relaxed text-fg xl:text-20 xl:leading-relaxed" data-testid="headline">
          {headline.cut ? (
            <>
              For {headline.name}, yes: grounding cut hallucinated sells from{" "}
              <span className="num inline-flex items-center gap-1.5 font-medium">
                <ArmSwatch arm="ungrounded" />
                {pct(headline.from)}
              </span>{" "}
              to{" "}
              <span className="num inline-flex items-center gap-1.5 font-medium">
                <ArmSwatch arm="grounded" />
                {pct(headline.to)}
              </span>{" "}
              of trades
              {headline.relative != null && <>, about {pct(Math.abs(headline.relative), 0)} fewer</>}.
            </>
          ) : (
            <>
              For {headline.name}, no clear effect: hallucinated sells were {pct(headline.from)} ungrounded and{" "}
              {pct(headline.to)} grounded.
            </>
          )}
        </p>
        <p className="hero-copy mt-3 max-w-[72ch] text-pretty text-16 leading-relaxed text-muted">
          Paired difference <span className="num text-fg">{pp(headline.diff?.estimate)}</span>, 95% CI{" "}
          <span className="num text-fg">{ciPp(headline.diff?.ci_low ?? null, headline.diff?.ci_high ?? null)}</span>.{" "}
          {others.map((f) => `${f.text}.`).join(" ")}
        </p>
      </div>
      <div className="mt-7 flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-line pt-3 text-14 text-fg">
        {facts.map((fact) => (
          <span key={fact} className="num font-medium">{fact}</span>
        ))}
        <Tooltip content={cost.note} side="bottom" align="end">
          <button
            type="button"
            className="inline-flex min-h-8 items-center gap-1.5 rounded-[6px] text-left tabular-nums underline decoration-muted decoration-dotted underline-offset-4"
          >
            {cost.text}
            <Info aria-hidden className="h-3.5 w-3.5 shrink-0 text-muted" />
          </button>
        </Tooltip>
        <a href="#daily" className="inline-flex min-h-11 items-center gap-2 rounded-control text-15 font-medium text-brand hover:underline hover:underline-offset-4 xl:ml-auto">
          <CirclePlay aria-hidden size={18} />
          Replay sessions
        </a>
      </div>
      <p className="num mt-1 text-pretty text-14 leading-relaxed text-muted">
        {meta.experiment_id} · {meta.session_dates.first} → {meta.session_dates.last} · {count(meta.units)} first-attempt
        proposals · {count(meta.excluded.infra)} infra cycles excluded
      </p>
    </header>
  );
}

function Tiles({ snapshot }: { snapshot: LabSnapshot }) {
  const model = headlineModel(snapshot);
  return (
    <div className="grid gap-x-4 gap-y-4 min-[1160px]:grid-cols-3 min-[1160px]:gap-y-0" data-chart="kpi-sparklines">
      {TILE_METRICS.map((metric) => {
        const grounded = armEntry(snapshot, model, "grounded");
        const ungrounded = armEntry(snapshot, model, "ungrounded");
        const diff = pairedMetric(snapshot.paired, model, metric);
        const v = verdict(diff);
        const g = dailySeries(snapshot, model, "grounded", metric);
        const u = dailySeries(snapshot, model, "ungrounded", metric);
        return (
          <StatTile
            key={metric}
            data-testid="metric-tile"
            data-metric={metric}
            label={metricLabel(metric)}
            description={metricDescription(snapshot, metric)}
            value={pct(grounded?.rates[metric])}
            valueNote={metric === "action_state_hallucination" ? sellChangeLabel(armRates(snapshot, model, metric)) : null}
            caption={
              <span className="flex flex-wrap items-center gap-x-2">
                <span className="flex items-center gap-1.5">
                  <ArmSwatch arm="grounded" size={8} /> grounded
                </span>
                <span>vs</span>
                <span className="flex items-center gap-1.5">
                  <ArmSwatch arm="ungrounded" size={8} />
                  <span className="num text-fg">{pct(ungrounded?.rates[metric])}</span> ungrounded
                </span>
              </span>
            }
            delta={{
              value: pp(diff?.estimate),
              ci: ciPp(diff?.ci_low ?? null, diff?.ci_high ?? null),
              tone: DELTA_TONE[v.tone],
              verdict: <VerdictChip item={diff} definition={snapshot.definitions[metric]} />,
            }}
            sparkline={
              g && u ? (
                <Sparkline
                  label={`${ROLLING_DAYS}-session average: ${metricLabel(metric).toLowerCase()}, grounded and ungrounded, ${snapshot.meta.session_dates.first} to ${snapshot.meta.session_dates.last}`}
                  series={[
                    { values: rollingMean(u.points.map((p) => p.value)), color: ARM_COLOR.ungrounded, dashed: true },
                    { values: rollingMean(g.points.map((p) => p.value)), color: ARM_COLOR.grounded },
                  ]}
                />
              ) : undefined
            }
            footnote={
              <span className="num">
                {denominatorLabel(metric, grounded)} grounded · {denominatorLabel(metric, ungrounded)} ungrounded
              </span>
            }
          />
        );
      })}
    </div>
  );
}

export default function LabDashboard({
  snapshot,
  source,
  notice,
}: {
  snapshot: LabSnapshot;
  source: LabSource;
  notice?: string | null;
}) {
  const { meta } = snapshot;
  const headModel = headlineModel(snapshot);
  const [forestModel, setForestModel] = useState<string>(headModel);
  const [trendModel, setTrendModel] = useState<string>(headModel);
  const [trendMetric, setTrendMetric] = useState<string>(snapshot.daily.metrics[0]);
  const bound = useMemo(() => forestBound(snapshot.paired), [snapshot.paired]);
  const forest = pairedScope(snapshot.paired, forestModel === ALL ? null : forestModel) ?? snapshot.paired[0];
  const trend = snapshot.daily.series.filter(
    (series) => series.metric === trendMetric && (series.model ?? ALL) === trendModel
  );
  const modelOptions = [
    { value: ALL, label: "All pairs" },
    ...meta.models.map((m) => ({ value: m, label: modelLabel(m) })),
  ];
  const ciLevel = `${Math.round(meta.bootstrap.ci_level * 100)}%`;
  const before = pairedMetric(snapshot.audit.paired, headModel, snapshot.audit.before);
  const after = pairedMetric(snapshot.audit.paired, headModel, snapshot.audit.after);
  const styles = new Set(snapshot.per_twin.map((twin) => twin.style)).size;

  return (
    <div className="space-y-8" data-testid="lab-dashboard" data-source={source}>
      <Hero snapshot={snapshot} />

      {notice && (
        <Callout tone="warn" role="status" title="Showing the committed snapshot">
          {notice}
        </Callout>
      )}

      <div>
        <SectionNav />
        <div className="mt-10 space-y-20 lg:space-y-28">
          <section id="results" className="space-y-6">
            <SectionHeader
              anchor="results"
              title="Results"
              description={
                <>
                  {modelLabel(headModel)}, grounded vs ungrounded. First-attempt rates with {ROLLING_DAYS}-session
                  averages in the sparklines. Differences are in percentage points (pp) with a {ciLevel} paired
                  block-bootstrap CI over {forest.days} session days.
                </>
              }
              aside={<ArmLegend dashed />}
            />
            <Tiles snapshot={snapshot} />
          </section>

          <section id="forest" className="space-y-6">
            <SectionHeader
              anchor="forest"
              title="Paired differences"
              description="Grounded minus ungrounded for the same model, style and risk on the same session day, pooled over the window. Four key metrics first; hover or focus a row for the arm rates and n."
              aside={
                <SegmentedControl
                  label="Forest plot model"
                  options={modelOptions}
                  value={forestModel}
                  onChange={setForestModel}
                />
              }
            />
            <Card>
              <ForestLegend />
              <div className="mt-5">
                <ForestPlot snapshot={snapshot} scope={forest} bound={bound} />
              </div>
              <p className="mt-5 text-14 leading-relaxed text-muted">
                Intervals: {meta.bootstrap.method}, {count(meta.bootstrap.resamples)} resamples, seed{" "}
                {meta.bootstrap.seed}. The axis stays the same across model views.
              </p>
            </Card>
          </section>

          <section id="daily" className="space-y-6">
            <SectionHeader
              anchor="daily"
              title="Daily trend"
              description={`${metricLabel(trendMetric)} per session day (${modelLabel(trendModel === ALL ? null : trendModel)}). Rate = ${metricDescription(snapshot, trendMetric)}.`}
            />
            <Card>
              <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
                <SegmentedControl
                  label="Daily metric"
                  options={snapshot.daily.metrics.map((m) => ({ value: m, label: metricLabel(m) }))}
                  value={trendMetric}
                  onChange={setTrendMetric}
                />
                <SegmentedControl
                  label="Daily model"
                  options={modelOptions}
                  value={trendModel}
                  onChange={setTrendModel}
                />
              </div>
              <TrendChart key={`${trendModel}:${trendMetric}`} series={trend} metric={trendMetric} />
            </Card>
          </section>

          <section id="outcomes" className="space-y-6">
            <SectionHeader
              anchor="outcomes"
              title="Cycle outcomes by model"
              description="Every replay cycle, counted once. Infrastructure losses (timeouts, rate limits, provider errors) are left out of every rate; a format error is unusable model output on attempt 1."
            />
            <Disclosure
              title="Outcome bars by model and arm"
              hint={`${count(meta.cycles)} cycles: usable output, format errors and infrastructure losses`}
              data-testid="outcomes-disclosure"
            >
              <OutcomeBars outcomes={snapshot.outcomes} />
            </Disclosure>
          </section>

          <section id="audit" className="space-y-6">
            <SectionHeader
              anchor="audit"
              title="Self-audit: a validity gap that was not real"
              description={
                <>
                  <span className="block">
                    Before: each arm was scored by its own validator, which put {modelLabel(headModel)}&apos;s validity
                    gap at <span className="num text-fg">{pp(before?.estimate)}</span> ({verdict(before).phrase}).
                  </span>
                  <span className="block">
                    After: on the checks both arms share, the gap is{" "}
                    <span className="num text-fg">{pp(after?.estimate)}</span> ({verdict(after).phrase}).
                  </span>
                </>
              }
            />
            <Card>
              <AuditPanel snapshot={snapshot} />
            </Card>
          </section>

          <section id="method" className="space-y-6">
            <SectionHeader
              anchor="method"
              title="How the twin test works"
              description={`Each grounded agent has an ungrounded twin that differs only in grounding. Intervals: ${meta.bootstrap.method}, ${count(meta.bootstrap.resamples)} resamples, seed ${meta.bootstrap.seed}; a CI needs at least ${meta.bootstrap.min_ci_days} days.`}
            />
            <Disclosure
              title="Twin-test diagram"
              hint="One twin pair, from the shared replay to the paired difference"
              data-testid="method-disclosure"
            >
              <TwinTestDiagram
                twins={snapshot.per_twin.length}
                models={meta.models.length}
                styles={styles}
                days={meta.session_dates.count}
                ciLevel={ciLevel}
              />
            </Disclosure>
            <Disclosure
              title={`All ${snapshot.per_twin.length} twins`}
              hint="Proposals, rates, infrastructure losses and descriptive P&L per twin; sortable"
              data-testid="twins-disclosure"
            >
              <TwinTable snapshot={snapshot} />
            </Disclosure>
          </section>

          <section id="caveats" className="space-y-4">
            <details className="group rounded-card border border-line bg-surface shadow-subtle">
              <summary className="flex min-h-14 cursor-pointer list-none items-center justify-between gap-3 rounded-card px-5 sm:px-6 [&::-webkit-details-marker]:hidden">
                <span className="flex items-center gap-3 text-20 font-semibold text-fg">
                  Caveats <Badge>{snapshot.caveats.length}</Badge>
                </span>
                <ChevronDown
                  aria-hidden
                  className="h-5 w-5 text-muted transition-transform duration-base group-open:rotate-180"
                />
              </summary>
              <ul className="grid gap-x-8 gap-y-3 border-t border-line px-5 py-5 text-16 leading-relaxed text-fg sm:px-6 lg:grid-cols-2">
                {snapshot.caveats.map((caveat) => (
                  <li key={caveat} className="max-w-[70ch]">
                    {caveat}
                  </li>
                ))}
              </ul>
            </details>
            <p className="text-14 text-muted">
              Method, full results and limitations:{" "}
              <a
                href={EVAL_RESULTS_URL}
                className="inline-flex items-center gap-1 rounded-[4px] text-brand underline decoration-brand/40 underline-offset-4 hover:decoration-brand"
              >
                docs/EVAL_RESULTS.md
                <ExternalLink aria-hidden className="h-3.5 w-3.5" />
              </a>
              . Paper trading on a T+1 replay; not financial advice.
            </p>
          </section>
        </div>
      </div>

      <footer className="num flex flex-wrap gap-x-5 gap-y-1 border-t border-line pt-5 text-14 text-muted [overflow-wrap:anywhere]">
        <span>source {source === "api" ? "GET /api/league/lab/…/snapshot" : "static snapshot"}</span>
        <span>schema {snapshot.schema}</span>
        <span>generated {meta.generated_at}</span>
        <span>git {meta.git_hash ?? "n/a"}</span>
        <span>data {meta.data_version}</span>
        <span>
          view {meta.view} @ league {meta.league_revision}
        </span>
        <span>prompts {meta.prompt_versions.map((v) => v.slice(0, 8)).join(", ")}</span>
      </footer>
    </div>
  );
}
