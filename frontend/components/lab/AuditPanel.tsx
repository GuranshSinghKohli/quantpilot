"use client";

import {
  ciPp,
  metricLabel,
  modelLabel,
  pairedMetric,
  pct,
  pp,
  verdict,
  type LabSnapshot,
} from "@/lib/lab";
import { ARM_COLOR, ARM_LABEL, ARMS } from "./palette";
import { VerdictChip } from "./LabParts";

function Bar({ value, color }: { value: number | null; color: string }) {
  return (
    <div className="relative h-3 flex-1 bg-hud-deep">
      {value != null && (
        <span className="absolute inset-y-0 left-0" style={{ width: `${value * 100}%`, background: color }} />
      )}
    </div>
  );
}

export default function AuditPanel({ snapshot }: { snapshot: LabSnapshot }) {
  const { audit } = snapshot;
  return (
    <div data-testid="audit-panel">
      <p className="max-w-3xl text-sm leading-relaxed text-osd">{audit.note}</p>
      <div className="mt-5 grid gap-6 lg:grid-cols-2">
        {snapshot.meta.models.map((model) => {
          const arms = audit.arms.filter((entry) => entry.model === model);
          const grounded = arms.find((entry) => entry.arm === "grounded");
          return (
            <div key={model} className="border border-hud p-4" data-model={model}>
              <h3 className="text-sm font-semibold uppercase tracking-[0.12em] text-osd">{modelLabel(model)}</h3>
              <div className="mt-3 grid gap-5 sm:grid-cols-2">
                {[audit.before, audit.after].map((metric) => {
                  const diff = pairedMetric(audit.paired, model, metric);
                  return (
                    <div key={metric}>
                      <div className="text-xs uppercase tracking-[0.14em] text-lab-muted">
                        {metric === audit.before ? "Before · " : "After · "}
                        {metricLabel(metric)}
                      </div>
                      <ul className="mt-2 space-y-1.5">
                        {ARMS.map((arm) => {
                          const entry = arms.find((item) => item.arm === arm);
                          const value = entry ? (entry[metric as "validity" | "validity_arm_rules"] ?? null) : null;
                          return (
                            <li key={arm} className="flex items-center gap-2">
                              <span className="w-[5.5rem] shrink-0 text-xs text-osd">{ARM_LABEL[arm]}</span>
                              <Bar value={value} color={ARM_COLOR[arm]} />
                              <span className="w-14 shrink-0 text-right font-mono text-xs text-osd" data-figures>
                                {pct(value)}
                              </span>
                            </li>
                          );
                        })}
                      </ul>
                      <div className="mt-2 font-mono text-sm text-osd" data-figures>
                        Gap {pp(diff?.estimate)}{" "}
                        <span className="text-xs text-lab-muted">{ciPp(diff?.ci_low ?? null, diff?.ci_high ?? null)}</span>
                      </div>
                      <div className="mt-1.5">
                        <VerdictChip verdict={verdict(diff)} />
                      </div>
                    </div>
                  );
                })}
              </div>
              {grounded?.grounding_reject_rate != null && (
                <p className="mt-4 text-xs leading-relaxed text-lab-muted">
                  Grounding-only rejects: {pct(grounded.grounding_reject_rate)} of grounded units. They fail the
                  grounded arm&apos;s own rules and count as a pass under the shared checks.
                </p>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
