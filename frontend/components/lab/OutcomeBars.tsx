import { count, modelLabel, pct, type OutcomeEntry } from "@/lib/lab";
import { ArmSwatch } from "./LabParts";
import { ARM_LABEL, OUTCOME_COLOR } from "./palette";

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
    <div data-testid="outcome-bars" data-chart="outcomes">
      <ul className="mb-5 flex flex-wrap gap-x-5 gap-y-2 text-14 text-muted" aria-label="Outcome legend">
        {shown.map((segment) => (
          <li key={segment.key} className="flex items-center gap-2">
            <span aria-hidden className="h-2.5 w-2.5 rounded-[3px]" style={{ background: segment.color }} />
            <span className="text-fg">{segment.label}</span>
          </li>
        ))}
      </ul>
      <ul className="space-y-5">
        {outcomes.map((entry) => {
          const total = SEGMENTS.reduce((sum, segment) => sum + value(entry, segment.key), 0);
          const infra = Object.entries(entry.infra_by_error).sort((a, b) => b[1] - a[1]);
          const parts = SEGMENTS.map((segment) => ({ ...segment, n: value(entry, segment.key) })).filter((p) => p.n > 0);
          return (
            <li key={`${entry.model}-${entry.arm}`}>
              <div className="mb-2 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                <span className="flex items-center gap-2 text-14 text-fg">
                  <ArmSwatch arm={entry.arm} />
                  {modelLabel(entry.model)}
                  <span className="text-muted">{ARM_LABEL[entry.arm].toLowerCase()}</span>
                </span>
                <span className="num text-14 text-muted">{count(total)} cycles</span>
              </div>
              <div
                className="flex h-3 w-full gap-px overflow-hidden rounded-pill bg-raised"
                role="img"
                aria-label={parts.map((p) => `${p.label} ${count(p.n)} (${pct(total ? p.n / total : null)})`).join(", ")}
              >
                {parts.map((p) => (
                  <span
                    key={p.key}
                    className="h-full transition-[width] duration-base ease-out-expo"
                    style={{ width: `${(p.n / total) * 100}%`, background: p.color }}
                  />
                ))}
              </div>
              <p className="num mt-2 text-14 leading-relaxed text-muted">
                ok {count(entry.ok)} ({pct(total ? entry.ok / total : null)}) · format {count(entry.format_error)} · infra{" "}
                {count(entry.infra)} ({pct(total ? entry.infra / total : null)})
                {infra.length > 0 && <> = {infra.map(([name, n]) => `${name} ${count(n)}`).join(", ")}</>}
              </p>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
