"use client";

import { count, modelLabel, pct, type OutcomeEntry } from "@/lib/lab";
import { ARM_LABEL } from "./palette";
import { OUTCOME_COLOR } from "./palette";

const SEGMENTS = [
  { key: "ok", label: "OK (usable output)", color: OUTCOME_COLOR.ok },
  { key: "format_error", label: "Model format error", color: OUTCOME_COLOR.format_error },
  { key: "infra", label: "Infrastructure loss", color: OUTCOME_COLOR.infra },
  { key: "excluded", label: "No news / no call", color: OUTCOME_COLOR.excluded },
] as const;

type SegmentKey = (typeof SEGMENTS)[number]["key"];

function value(entry: OutcomeEntry, key: SegmentKey): number {
  return key === "excluded" ? entry.no_news + entry.no_call : entry[key];
}

export default function OutcomeBars({ outcomes }: { outcomes: OutcomeEntry[] }) {
  const shown = SEGMENTS.filter((segment) => outcomes.some((entry) => value(entry, segment.key) > 0));
  return (
    <div data-testid="outcome-bars">
      <ul className="space-y-4">
        {outcomes.map((entry) => {
          const total = SEGMENTS.reduce((sum, segment) => sum + value(entry, segment.key), 0);
          const infra = Object.entries(entry.infra_by_error).sort((a, b) => b[1] - a[1]);
          return (
            <li key={`${entry.model}-${entry.arm}`}>
              <div className="mb-1 flex flex-wrap items-baseline justify-between gap-x-3">
                <span className="text-sm text-osd">
                  {modelLabel(entry.model)} <span className="text-lab-muted">· {ARM_LABEL[entry.arm].toLowerCase()}</span>
                </span>
                <span className="font-mono text-xs text-lab-muted" data-figures>
                  {count(total)} cycles
                </span>
              </div>
              <div
                className="flex h-5 w-full overflow-hidden bg-hud-deep"
                role="img"
                aria-label={shown
                  .map((segment) => `${segment.label} ${count(value(entry, segment.key))}`)
                  .join(", ")}
              >
                {shown.map((segment) => {
                  const part = value(entry, segment.key);
                  if (part === 0 || total === 0) return null;
                  return (
                    <span
                      key={segment.key}
                      className="h-full"
                      style={{ width: `${(part / total) * 100}%`, background: segment.color, minWidth: 3 }}
                      title={`${segment.label}: ${count(part)} (${pct(part / total)})`}
                    />
                  );
                })}
              </div>
              <p className="mt-1 font-mono text-xs leading-relaxed text-lab-muted" data-figures>
                ok {count(entry.ok)} ({pct(total ? entry.ok / total : null)}) · format {count(entry.format_error)} · infra{" "}
                {count(entry.infra)} ({pct(total ? entry.infra / total : null)})
                {infra.length > 0 && <> — {infra.map(([name, n]) => `${name} ${n}`).join(", ")}</>}
              </p>
            </li>
          );
        })}
      </ul>
      <div className="mt-4 flex flex-wrap gap-x-4 gap-y-2" aria-label="Legend">
        {shown.map((segment) => (
          <span key={segment.key} className="inline-flex items-center gap-1.5 text-xs text-osd">
            <span aria-hidden className="h-3 w-3" style={{ background: segment.color }} />
            {segment.label}
          </span>
        ))}
      </div>
    </div>
  );
}
