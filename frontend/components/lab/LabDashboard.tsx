"use client";

import { useMemo, useState } from "react";
import {
  EVAL_RESULTS_URL,
  TILE_METRICS,
  armEntry,
  ciPp,
  count,
  denominatorLabel,
  forestBound,
  headlineModel,
  metricLabel,
  modelLabel,
  niceMax,
  pairedMetric,
  pairedScope,
  pct,
  pp,
  relativeChange,
  usd,
  verdict,
  type LabSnapshot,
  type LabSource,
} from "@/lib/lab";
import AuditPanel from "./AuditPanel";
import ForestPlot from "./ForestPlot";
import { ArmLegend, Panel, Segmented, VerdictChip } from "./LabParts";
import OutcomeBars from "./OutcomeBars";
import { ARM_COLOR, ARM_LABEL, ARMS } from "./palette";
import TrendChart from "./TrendChart";
import TwinTable from "./TwinTable";

const ALL = "all";

function Headline({ snapshot }: { snapshot: LabSnapshot }) {
  const model = headlineModel(snapshot);
  const name = modelLabel(model);
  const grounded = armEntry(snapshot, model, "grounded");
  const ungrounded = armEntry(snapshot, model, "ungrounded");
  const sells = pairedMetric(snapshot.paired, model, "action_state_hallucination");
  const holds = pairedMetric(snapshot.paired, model, "hold_rate");
  const validity = pairedMetric(snapshot.paired, model, "validity");
  const from = ungrounded?.rates.action_state_hallucination ?? null;
  const to = grounded?.rates.action_state_hallucination ?? null;
  const relative = relativeChange(from, to);
  const direction = to != null && from != null && to < from ? "cut" : "raised";
  const clear = sells?.excludes_zero ?? false;
  return (
    <div className="max-w-5xl">
      <p className="text-xl leading-snug text-osd sm:text-2xl" data-testid="headline">
        {clear ? (
          <>
            Grounding {direction} {name}&apos;s hallucinated sells from{" "}
            <span style={{ color: ARM_COLOR.ungrounded }}>{pct(from)}</span> to{" "}
            <span style={{ color: ARM_COLOR.grounded }}>{pct(to)}</span> of trades
            {relative != null && (
              <>
                , about {pct(Math.abs(relative), 0)} {relative < 0 ? "fewer" : "more"}
              </>
            )}
            .
          </>
        ) : (
          <>
            {name}&apos;s hallucinated sells: {pct(from)} ungrounded vs {pct(to)} grounded, with no clear effect.
          </>
        )}
      </p>
      <p className="mt-3 max-w-4xl text-sm leading-relaxed text-lab-muted" data-figures>
        Paired difference {pp(sells?.estimate)}, 95% CI {ciPp(sells?.ci_low ?? null, sells?.ci_high ?? null)}. Hold
        rate {pct(ungrounded?.rates.hold_rate)} → {pct(grounded?.rates.hold_rate)} ({pp(holds?.estimate)}). Validity on
        the same rules {pp(validity?.estimate)}, {verdict(validity).text.toLowerCase()}.
      </p>
    </div>
  );
}

function Tile({ snapshot, metric }: { snapshot: LabSnapshot; metric: string }) {
  const model = headlineModel(snapshot);
  const diff = pairedMetric(snapshot.paired, model, metric);
  const entries = ARMS.map((arm) => ({ arm, entry: armEntry(snapshot, model, arm) }));
  const top = niceMax(entries.map(({ entry }) => entry?.rates[metric] ?? null));
  return (
    <article className="bk flex flex-col p-4" data-testid="metric-tile" data-metric={metric}>
      <h3 className="text-sm font-semibold uppercase tracking-[0.12em] text-osd">{metricLabel(metric)}</h3>
      <p className="mt-1 text-xs leading-relaxed text-lab-muted">{snapshot.definitions[metric]}</p>
      <ul className="mt-4 space-y-2">
        {entries.map(({ arm, entry }) => {
          const value = entry?.rates[metric] ?? null;
          return (
            <li key={arm}>
              <div className="flex items-baseline justify-between gap-2">
                <span className="text-xs text-osd">{ARM_LABEL[arm]}</span>
                <span className="font-mono text-lg text-osd" data-figures>
                  {pct(value)}
                </span>
              </div>
              <div className="mt-1 h-2 bg-hud-deep">
                {value != null && (
                  <div className="h-full" style={{ width: `${(value / top) * 100}%`, background: ARM_COLOR[arm] }} />
                )}
              </div>
              <div className="mt-0.5 text-right font-mono text-[0.6875rem] text-lab-muted" data-figures>
                {denominatorLabel(metric, entry)}
              </div>
            </li>
          );
        })}
      </ul>
      <div className="mt-auto border-t border-hud pt-3">
        <div className="flex flex-wrap items-baseline gap-x-2" data-figures>
          <span className="osd-figure text-2xl text-osd">{pp(diff?.estimate)}</span>
          <span className="font-mono text-xs text-lab-muted">95% CI {ciPp(diff?.ci_low ?? null, diff?.ci_high ?? null)}</span>
        </div>
        <div className="mt-2">
          <VerdictChip verdict={verdict(diff)} />
        </div>
      </div>
    </article>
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
  const [scope, setScope] = useState<string>(ALL);
  const [trendMetric, setTrendMetric] = useState<string>(snapshot.daily.metrics[0]);
  const model = scope === ALL ? null : scope;
  const bound = useMemo(() => forestBound(snapshot.paired), [snapshot.paired]);
  const forest = pairedScope(snapshot.paired, model) ?? snapshot.paired[0];
  const trend = snapshot.daily.series.filter(
    (series) => series.metric === trendMetric && (series.model ?? ALL) === (model ?? ALL)
  );
  const scopeOptions = [
    { value: ALL, label: "All pairs" },
    ...meta.models.map((m) => ({ value: m, label: modelLabel(m) })),
  ];
  const ciLevel = `${Math.round(meta.bootstrap.ci_level * 100)}%`;

  return (
    <div className="space-y-6" data-testid="lab-dashboard" data-source={source}>
      <header className="space-y-5 border-b border-hud pb-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <h1 className="osd-figure text-4xl text-osd sm:text-5xl">Eval Lab</h1>
          <ArmLegend />
        </div>
        <Headline snapshot={snapshot} />
        <dl className="flex flex-wrap gap-x-10 gap-y-3" data-figures>
          {[
            ["Experiment", meta.experiment_id],
            ["Window", `${meta.session_dates.first} → ${meta.session_dates.last}`],
            ["Sessions", count(meta.session_dates.count)],
            ["Attempt-1 units", count(meta.units)],
            ["Cycles", `${count(meta.cycles)} (${count(meta.excluded.infra)} infra excluded)`],
            ["Twins", `${snapshot.per_twin.length} · ${meta.models.length} models`],
            ["Model spend", `${usd(meta.cost_usd)} (${count(meta.cost_unknown_cycles)} unpriced cycles)`],
          ].map(([label, value]) => (
            <div key={label}>
              <dt className="osd-label">{label}</dt>
              <dd className="mt-1 whitespace-nowrap font-mono text-sm text-osd">{value}</dd>
            </div>
          ))}
        </dl>
        {notice && (
          <p role="status" className="border border-[#E69F00] px-3 py-2 text-sm text-[#f2c66b]">
            {notice}
          </p>
        )}
      </header>

      <section aria-label={`${modelLabel(headlineModel(snapshot))}, grounded vs ungrounded`}>
        <div className="grid gap-4 md:grid-cols-3">
          {TILE_METRICS.map((metric) => (
            <Tile key={metric} snapshot={snapshot} metric={metric} />
          ))}
        </div>
        <p className="mt-2 text-xs text-lab-muted">
          Tiles: {modelLabel(headlineModel(snapshot))}, attempt-1 rates in %, differences in percentage points (pp),{" "}
          {ciLevel} paired block-bootstrap CI over {forest.days} session dates.
        </p>
      </section>

      <Panel
        id="forest"
        title="Every paired difference"
        brief={
          <>
            Grounded minus ungrounded for the same model, style and risk on the same session, pooled over the window.{" "}
            {meta.bootstrap.method}, {count(meta.bootstrap.resamples)} resamples, seed {meta.bootstrap.seed}, {ciLevel}{" "}
            CI.
          </>
        }
        aside={<Segmented label="Model" options={scopeOptions} value={scope} onChange={setScope} />}
      >
        <ForestPlot scope={forest} bound={bound} definitions={snapshot.definitions} />
      </Panel>

      <div className="grid gap-6 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Panel
          id="trend"
          title="Daily trend"
          brief={`${metricLabel(trendMetric)} per session date (${modelLabel(model)}), rate = ${snapshot.definitions[trendMetric] ?? trendMetric}.`}
          aside={<ArmLegend dashed />}
        >
          <div className="mb-3">
            <Segmented
              label="Metric"
              options={snapshot.daily.metrics.map((m) => ({ value: m, label: metricLabel(m) }))}
              value={trendMetric}
              onChange={setTrendMetric}
            />
          </div>
          <TrendChart series={trend} metric={trendMetric} />
        </Panel>

        <Panel
          id="outcomes"
          title="Cycle outcomes by model"
          brief="Every replay cycle, counted once. Infrastructure losses (timeouts, rate limits, provider errors) are left out of every rate; a format error is unusable model output on attempt 1."
        >
          <OutcomeBars outcomes={snapshot.outcomes} />
        </Panel>
      </div>

      <Panel
        id="audit"
        title="Self-audit: the validity gap that was not real"
        brief="Validity scored by each arm's own validator (before) and on the checks both arms share (after)."
      >
        <AuditPanel snapshot={snapshot} />
      </Panel>

      <Panel
        id="twins"
        title="Twins"
        brief={`All ${snapshot.per_twin.length} agents, attempt-1 rates over the whole window.`}
      >
        <TwinTable snapshot={snapshot} />
      </Panel>

      <Panel id="caveats" title="Caveats">
        <ul className="grid gap-x-8 gap-y-2 text-sm leading-relaxed text-osd lg:grid-cols-2">
          {snapshot.caveats.map((caveat) => (
            <li key={caveat} className="border-l border-hud pl-3">
              {caveat}
            </li>
          ))}
        </ul>
        <p className="mt-5 text-sm text-osd">
          Method, full results and limitations:{" "}
          <a
            href={EVAL_RESULTS_URL}
            className="text-caution underline decoration-caution/50 underline-offset-4 hover:decoration-caution"
          >
            docs/EVAL_RESULTS.md
          </a>
          . Paper trading on a T+1 replay; not financial advice.
        </p>
      </Panel>

      <footer className="flex flex-wrap gap-x-6 gap-y-1 font-mono text-[0.6875rem] text-lab-muted" data-figures>
        <span>source {source === "api" ? "GET /api/league/lab/…/snapshot" : "static snapshot"}</span>
        <span>schema {snapshot.schema}</span>
        <span>generated {meta.generated_at}</span>
        <span>git {meta.git_hash ?? "n/a"}</span>
        <span>data {meta.data_version}</span>
        <span>view {meta.view} @ league {meta.league_revision}</span>
        <span>prompts {meta.prompt_versions.map((v) => v.slice(0, 8)).join(", ")}</span>
      </footer>
    </div>
  );
}
