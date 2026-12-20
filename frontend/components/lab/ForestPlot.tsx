"use client";

import { ciPp, metricLabel, pp, verdict, type PairedScope } from "@/lib/lab";
import { cn } from "@/lib/utils";

function position(value: number, bound: number): number {
  return Math.max(0, Math.min(100, ((value + bound) / (2 * bound)) * 100));
}

function ticks(bound: number): number[] {
  const step = bound / 2;
  return [-bound, -step, 0, step, bound];
}

export default function ForestPlot({
  scope,
  bound,
  definitions,
}: {
  scope: PairedScope;
  bound: number;
  definitions: Record<string, string>;
}) {
  const axis = ticks(bound);
  return (
    <div data-testid="forest-plot" data-scope={scope.scope}>
      <div className="hidden grid-cols-[minmax(11rem,15rem)_1fr_minmax(10rem,13rem)] gap-x-5 pb-2 md:grid">
        <span className="osd-label">Metric</span>
        <span className="osd-label text-center">Grounded − ungrounded (pp), 95% CI</span>
        <span className="osd-label text-right">Difference · CI</span>
      </div>
      <ul className="divide-y divide-hud/70 border-y border-hud">
        {scope.metrics.map((item) => {
          const v = verdict(item);
          const has = item.estimate != null && item.ci_low != null && item.ci_high != null;
          const low = has ? position(item.ci_low as number, bound) : 0;
          const high = has ? position(item.ci_high as number, bound) : 0;
          const dot = has ? position(item.estimate as number, bound) : 50;
          return (
            <li
              key={item.metric}
              data-metric={item.metric}
              data-excludes-zero={item.excludes_zero ? "true" : "false"}
              className="grid grid-cols-1 gap-x-5 gap-y-1.5 py-3 md:grid-cols-[minmax(11rem,15rem)_1fr_minmax(10rem,13rem)] md:items-center md:py-2.5"
            >
              <div className="flex items-baseline justify-between gap-3 md:block">
                <span className="text-sm text-osd" title={definitions[item.metric]}>
                  {metricLabel(item.metric)}
                </span>
                <span className="font-mono text-xs text-lab-muted md:hidden" data-figures>
                  {pp(item.estimate)} {ciPp(item.ci_low, item.ci_high)}
                </span>
              </div>
              <div
                className="relative h-7"
                role="img"
                aria-label={`${metricLabel(item.metric)}: ${pp(item.estimate)}, 95% CI ${ciPp(item.ci_low, item.ci_high)}. ${v.text}.`}
              >
                <span aria-hidden className="absolute inset-y-0 left-1/2 w-px -translate-x-1/2 bg-osd/60" />
                <span aria-hidden className="absolute inset-x-0 top-1/2 h-px bg-hud" />
                {has && (
                  <>
                    <span
                      aria-hidden
                      className={cn(
                        "absolute top-1/2 h-[3px] -translate-y-1/2 motion-safe:transition-all motion-safe:duration-500",
                        item.excludes_zero ? "bg-[#56B4E9]" : "bg-readout"
                      )}
                      style={{ left: `${low}%`, width: `${Math.max(high - low, 0.4)}%` }}
                    />
                    <span
                      aria-hidden
                      className="absolute top-1/2 h-3 w-px -translate-y-1/2 bg-current text-lab-muted motion-safe:transition-all motion-safe:duration-500"
                      style={{ left: `${low}%` }}
                    />
                    <span
                      aria-hidden
                      className="absolute top-1/2 h-3 w-px -translate-y-1/2 bg-current text-lab-muted motion-safe:transition-all motion-safe:duration-500"
                      style={{ left: `${high}%` }}
                    />
                    <span
                      aria-hidden
                      className={cn(
                        "absolute top-1/2 h-3.5 w-3.5 -translate-x-1/2 -translate-y-1/2 border-2 motion-safe:transition-all motion-safe:duration-500",
                        item.excludes_zero ? "border-[#56B4E9] bg-[#56B4E9]" : "border-osd bg-letterbox"
                      )}
                      style={{ left: `${dot}%`, borderRadius: "50%" }}
                    />
                  </>
                )}
              </div>
              <div className="hidden text-right md:block" data-figures>
                <div className="font-mono text-sm text-osd">{pp(item.estimate)}</div>
                <div className="font-mono text-xs text-lab-muted">{ciPp(item.ci_low, item.ci_high)}</div>
              </div>
              <div className="md:col-start-2">
                <span
                  className={cn(
                    "inline-flex items-center gap-1.5 font-mono text-[0.6875rem] uppercase tracking-[0.12em]",
                    item.excludes_zero ? "text-[#9fd3f2]" : "text-lab-muted"
                  )}
                >
                  <span
                    aria-hidden
                    className={cn("h-2 w-2 border border-current", item.excludes_zero && "bg-current")}
                    style={{ borderRadius: "50%" }}
                  />
                  {item.excludes_zero ? "CI excludes 0" : "CI includes 0"}
                </span>
              </div>
            </li>
          );
        })}
      </ul>
      <div className="grid grid-cols-1 gap-x-5 pt-1 md:grid-cols-[minmax(11rem,15rem)_1fr_minmax(10rem,13rem)]">
        <span className="hidden md:block" />
        <div className="relative h-5" aria-hidden>
          {axis.map((tick, index) => (
            <span
              key={tick}
              className={cn(
                "absolute whitespace-nowrap font-mono text-[0.6875rem] text-lab-muted",
                index === 0 ? "" : index === axis.length - 1 ? "-translate-x-full" : "-translate-x-1/2"
              )}
              style={{ left: `${position(tick, bound)}%` }}
              data-figures
            >
              {pp(tick, 0)}
            </span>
          ))}
        </div>
      </div>
      <p className="mt-2 text-xs leading-relaxed text-lab-muted">
        Each row is grounded minus ungrounded on the same sessions. Dot = point estimate, bar = 95% CI.
        Filled blue = the interval excludes 0; hollow grey = it includes 0. Same axis for every model view.
      </p>
    </div>
  );
}
