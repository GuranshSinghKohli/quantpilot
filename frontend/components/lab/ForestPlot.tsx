"use client";

import { ChevronDown } from "lucide-react";
import { useId, useState } from "react";
import {
  HEADLINE_METRIC,
  armRates,
  ciPp,
  count,
  denominatorName,
  forestOrder,
  metricDescription,
  metricLabel,
  modelLabel,
  pct,
  pp,
  sellChangeLabel,
  type LabSnapshot,
  type PairedScope,
} from "@/lib/lab";
import { Tooltip } from "@/components/ui/Tooltip";
import { cn } from "@/lib/utils";
import { ArmSwatch, VerdictChip } from "./LabParts";
import { CHART } from "./palette";

function position(value: number, bound: number): number {
  return Math.max(0, Math.min(100, ((value + bound) / (2 * bound)) * 100));
}

function ticks(bound: number): number[] {
  const step = bound / 2;
  return [-bound, -step, 0, step, bound];
}

function EffectMarker({ effect }: { effect: boolean }) {
  return (
    <span
      aria-hidden
      className="inline-block h-3 w-3 shrink-0 rounded-pill border-2"
      style={{ borderColor: effect ? CHART.effect : CHART.noEffect, background: effect ? CHART.effect : "transparent" }}
    />
  );
}

export function ForestLegend() {
  return (
    <ul className="flex flex-wrap items-center gap-x-5 gap-y-2 text-14 text-muted" aria-label="Forest plot legend">
      <li className="flex items-center gap-2">
        <EffectMarker effect />
        <span>
          <span className="text-fg">Clear effect (95% CI)</span>: the interval does not include 0
        </span>
      </li>
      <li className="flex items-center gap-2">
        <EffectMarker effect={false} />
        <span>
          <span className="text-fg">No clear effect</span>: the interval includes 0
        </span>
      </li>
      <li className="flex items-center gap-2">
        <svg aria-hidden width="28" height="10" viewBox="0 0 28 10">
          <line x1="2" x2="26" y1="5" y2="5" stroke={CHART.noEffect} strokeWidth="3" />
          <line x1="2" x2="2" y1="1" y2="9" stroke={CHART.noEffect} strokeWidth="1.5" />
          <line x1="26" x2="26" y1="1" y2="9" stroke={CHART.noEffect} strokeWidth="1.5" />
        </svg>
        95% CI
      </li>
      <li className="flex items-center gap-2">
        <svg aria-hidden width="10" height="14" viewBox="0 0 10 14">
          <line x1="5" x2="5" y1="0" y2="14" stroke={CHART.zero} strokeWidth="1.5" strokeDasharray="3 2" />
        </svg>
        Zero: no difference
      </li>
    </ul>
  );
}

export default function ForestPlot({
  snapshot,
  scope,
  bound,
}: {
  snapshot: LabSnapshot;
  scope: PairedScope;
  bound: number;
}) {
  const axis = ticks(bound);
  const listId = useId();
  const [showAll, setShowAll] = useState(false);
  const rows = forestOrder(scope.metrics);
  const extra = rows.filter((row) => !row.primary).length;
  return (
    <div data-testid="forest-plot" data-chart="forest" data-scope={scope.scope}>
      <div className="hidden grid-cols-[minmax(12rem,16rem)_1fr_minmax(14rem,16rem)] gap-x-6 border-b border-line pb-2 text-14 text-muted xl:grid">
        <span>Metric</span>
        <span className="text-center">Grounded minus ungrounded (pp)</span>
        <span className="text-right">Difference · 95% CI</span>
      </div>
      <ul id={listId}>
        {rows.map(({ item, primary }) => {
          const defined = item.estimate != null;
          const effect = item.excludes_zero;
          const rates = armRates(snapshot, scope.model, item.metric);
          const isSellRate = item.metric === HEADLINE_METRIC || item.metric === "action_state_hallucination";
          const relative = isSellRate ? sellChangeLabel(rates) : null;
          const units = rates.reduce((sum, r) => sum + r.groundedUnits + r.ungroundedUnits, 0);
          const tip = (
            <div className="space-y-2" data-testid="forest-tooltip">
              <p className="font-medium text-fg">{metricLabel(item.metric)}</p>
              <p className="text-muted">{snapshot.definitions[item.metric]}</p>
              <ul className="space-y-1">
                {rates.map((r) => (
                  <li key={r.model} className="num">
                    {!scope.model && <span className="mr-2 font-sans text-muted">{modelLabel(r.model)}</span>}
                    <span className="inline-flex items-center gap-1.5">
                      <ArmSwatch arm="grounded" size={8} />
                      {pct(r.grounded)}
                    </span>
                    <span className="mx-1.5 text-muted">vs</span>
                    <span className="inline-flex items-center gap-1.5">
                      <ArmSwatch arm="ungrounded" size={8} />
                      {pct(r.ungrounded)}
                    </span>
                  </li>
                ))}
              </ul>
              <p className="num">
                Difference {pp(item.estimate, 2)} · 95% CI {ciPp(item.ci_low, item.ci_high, 2)}
              </p>
              <p className="text-muted">
                n = {scope.days} paired session days, {count(units)} {denominatorName(item.metric)}
                {item.undefined_resamples > 0 && `, ${count(item.undefined_resamples)} resamples undefined`}
              </p>
            </div>
          );
          return (
            <li
              key={item.metric}
              hidden={!primary && !showAll}
              data-metric={item.metric} data-excludes-zero={effect ? "true" : "false"}
              className={cn(
                "grid grid-cols-1 gap-x-6 gap-y-2 border-b border-line py-4 last:border-b-0 xl:grid-cols-[minmax(12rem,16rem)_1fr_minmax(14rem,16rem)] xl:items-center",
                !primary && !showAll && "!hidden"
              )}
            >
              <div className="min-w-0">
                <p className="text-15 font-medium text-fg">{metricLabel(item.metric)}</p>
                <p className="mt-0.5 text-14 leading-snug text-muted">{metricDescription(snapshot, item.metric)}</p>
                {isSellRate && rates.length === 1 && (
                  <p className="mt-1 text-14 text-muted">
                    Ungrounded → grounded:{" "}
                    <span className="num whitespace-nowrap text-fg">{pct(rates[0].ungrounded)} → {pct(rates[0].grounded)}</span>
                  </p>
                )}
              </div>
              <Tooltip as="div" content={tip} side="bottom" wrapperClassName="w-full">
                <div
                  tabIndex={0}
                  role="img"
                  aria-label={`${metricLabel(item.metric)}: ${pp(item.estimate)}, 95% CI ${ciPp(item.ci_low, item.ci_high)}, ${effect ? "clear effect" : "no clear effect"}`}
                  className="relative h-8 w-full cursor-default rounded-[6px]"
                >
                  <span aria-hidden className="absolute inset-x-0 top-1/2 h-px -translate-y-1/2" style={{ background: CHART.grid }} />
                  <span
                    aria-hidden
                    className="absolute inset-y-0 left-1/2 border-l border-dashed"
                    style={{ borderColor: CHART.zero }}
                  />
                  {defined && item.ci_low != null && item.ci_high != null && (
                    <>
                      <span
                        aria-hidden
                        className="absolute top-1/2 h-[3px] -translate-y-1/2 rounded-pill transition-all duration-base ease-out-expo"
                        style={{
                          left: `${position(item.ci_low, bound)}%`,
                          width: `${Math.max(0.6, position(item.ci_high, bound) - position(item.ci_low, bound))}%`,
                          background: effect ? CHART.effect : CHART.noEffect,
                        }}
                      />
                      {[item.ci_low, item.ci_high].map((edge, i) => (
                        <span
                          key={i}
                          aria-hidden
                          className="absolute top-1/2 h-3 w-px -translate-y-1/2 transition-all duration-base ease-out-expo"
                          style={{ left: `${position(edge, bound)}%`, background: effect ? CHART.effect : CHART.noEffect }}
                        />
                      ))}
                    </>
                  )}
                  {defined && (
                    <span
                      aria-hidden
                      className="absolute top-1/2 h-3.5 w-3.5 -translate-x-1/2 -translate-y-1/2 rounded-pill border-2 transition-all duration-base ease-out-expo"
                      style={{
                        left: `${position(item.estimate ?? 0, bound)}%`,
                        borderColor: effect ? CHART.effect : CHART.noEffect,
                        background: effect ? CHART.effect : CHART.surface,
                      }}
                    />
                  )}
                </div>
              </Tooltip>
              <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 xl:flex-col xl:flex-nowrap xl:items-end xl:gap-1">
                <p className="num text-14 text-fg xl:text-right">
                  {pp(item.estimate)} <span className="text-14 text-muted">{ciPp(item.ci_low, item.ci_high)}</span>
                  {relative && <span className="mt-1 block font-sans text-muted">{relative}</span>}
                </p>
                <VerdictChip item={item} align="end" />
              </div>
            </li>
          );
        })}
      </ul>
      <div className="grid grid-cols-1 gap-x-6 pt-2 xl:grid-cols-[minmax(12rem,16rem)_1fr_minmax(14rem,16rem)]">
        <span className="hidden xl:block" />
        <div className="relative h-5" aria-hidden>
          {axis.map((tick, index) => (
            <span
              key={tick}
              className={cn(
                "num absolute whitespace-nowrap text-tick text-muted",
                index === 0 ? "" : index === axis.length - 1 ? "-translate-x-full" : "-translate-x-1/2"
              )}
              style={{ left: `${position(tick, bound)}%` }}
            >
              {pp(tick, 0)}
            </span>
          ))}
        </div>
      </div>
      {extra > 0 && (
        <button
          type="button"
          aria-expanded={showAll}
          aria-controls={listId}
          onClick={() => setShowAll((open) => !open)}
          className="mt-5 inline-flex min-h-10 items-center gap-2 rounded-control border border-line-strong bg-surface px-3.5 text-14 font-medium text-fg shadow-subtle transition-colors duration-fast hover:bg-raised"
        >
          <ChevronDown aria-hidden className={cn("h-4 w-4 transition-transform duration-base", showAll && "rotate-180")} />
          {showAll ? "Show key metrics only" : `Show all metrics (${extra} more)`}
        </button>
      )}
    </div>
  );
}
