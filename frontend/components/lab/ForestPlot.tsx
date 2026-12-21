"use client";

import {
  armRates,
  ciPp,
  count,
  metricLabel,
  modelLabel,
  pct,
  pp,
  verdict,
  type LabSnapshot,
  type PairedScope,
} from "@/lib/lab";
import { Badge } from "@/components/ui/Badge";
import { Tooltip } from "@/components/ui/Tooltip";
import { cn } from "@/lib/utils";
import { ArmSwatch, VERDICT_TONE } from "./LabParts";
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
    <ul className="flex flex-wrap items-center gap-x-5 gap-y-2 text-12 text-muted" aria-label="Forest plot legend">
      <li className="flex items-center gap-2">
        <EffectMarker effect />
        <span className="text-fg">Effect</span>: 95% CI excludes 0
      </li>
      <li className="flex items-center gap-2">
        <EffectMarker effect={false} />
        <span className="text-fg">No clear effect</span>: CI includes 0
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
  return (
    <div data-testid="forest-plot" data-scope={scope.scope}>
      <div className="hidden grid-cols-[minmax(12rem,16rem)_1fr_minmax(11rem,13rem)] gap-x-6 border-b border-line pb-2 text-12 text-muted md:grid">
        <span>Metric</span>
        <span className="text-center">Grounded minus ungrounded (pp)</span>
        <span className="text-right">Difference · 95% CI</span>
      </div>
      <ul>
        {scope.metrics.map((item) => {
          const defined = item.estimate != null;
          const effect = item.excludes_zero;
          const rates = armRates(snapshot, scope.model, item.metric);
          const units = rates.reduce((sum, r) => sum + r.groundedUnits + r.ungroundedUnits, 0);
          const tip = (
            <div className="space-y-2" data-testid="forest-tooltip">
              <p className="font-medium text-fg">{metricLabel(item.metric)}</p>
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
                n = {scope.days} paired session days, {count(units)} {item.metric.startsWith("action_") ? "trades" : "units"}
                {item.undefined_resamples > 0 && `, ${count(item.undefined_resamples)} resamples undefined`}
              </p>
            </div>
          );
          return (
            <li
              key={item.metric}
              data-metric={item.metric} data-excludes-zero={effect ? "true" : "false"}
              className="grid grid-cols-1 gap-x-6 gap-y-2 border-b border-line py-3.5 last:border-b-0 md:grid-cols-[minmax(12rem,16rem)_1fr_minmax(11rem,13rem)] md:items-center"
            >
              <div className="min-w-0">
                <p className="text-14 font-medium text-fg">{metricLabel(item.metric)}</p>
                <p className="mt-0.5 line-clamp-2 text-12 leading-snug text-muted">{snapshot.definitions[item.metric]}</p>
              </div>
              <Tooltip as="div" content={tip} side="bottom" wrapperClassName="w-full">
                <div
                  tabIndex={0}
                  role="img"
                  aria-label={`${metricLabel(item.metric)}: ${pp(item.estimate)}, 95% CI ${ciPp(item.ci_low, item.ci_high)}, ${effect ? "effect" : "no clear effect"}`}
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
              <div className="flex items-center justify-between gap-3 md:flex-col md:items-end md:gap-1">
                <p className="num text-right text-14 text-fg">
                  {pp(item.estimate)} <span className="text-12 text-muted">{ciPp(item.ci_low, item.ci_high)}</span>
                </p>
                <Badge tone={effect ? VERDICT_TONE[verdict(item).tone] : "neutral"}>
                  <EffectMarker effect={effect} />
                  {effect ? "Effect" : "No clear effect"}
                </Badge>
              </div>
            </li>
          );
        })}
      </ul>
      <div className="grid grid-cols-1 gap-x-6 pt-2 md:grid-cols-[minmax(12rem,16rem)_1fr_minmax(11rem,13rem)]">
        <span className="hidden md:block" />
        <div className="relative h-5" aria-hidden>
          {axis.map((tick, index) => (
            <span
              key={tick}
              className={cn(
                "num absolute whitespace-nowrap text-12 text-muted",
                index === 0 ? "" : index === axis.length - 1 ? "-translate-x-full" : "-translate-x-1/2"
              )}
              style={{ left: `${position(tick, bound)}%` }}
            >
              {pp(tick, 0)}
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}
