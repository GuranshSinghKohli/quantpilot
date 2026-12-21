import {
  ciPp,
  metricLabel,
  modelLabel,
  pairedMetric,
  pct,
  pp,
  verdict,
  type AuditArm,
  type LabSnapshot,
} from "@/lib/lab";
import { ArmSwatch, VerdictChip } from "./LabParts";
import { ARM_COLOR, ARM_LABEL, ARMS } from "./palette";

type Stage = "validity_arm_rules" | "validity";

function GapBars({ arms, stage, gapText }: { arms: AuditArm[]; stage: Stage; gapText: string }) {
  const values = ARMS.map((arm) => arms.find((entry) => entry.arm === arm)?.[stage] ?? null);
  const [g, u] = values;
  const low = g != null && u != null ? Math.min(g, u) : null;
  const high = g != null && u != null ? Math.max(g, u) : null;
  return (
    <div className="space-y-2">
      {ARMS.map((arm, index) => {
        const value = values[index];
        return (
          <div key={arm} className="grid grid-cols-[6.5rem_1fr_4.5rem] items-center gap-3">
            <span className="flex items-center gap-2 text-12 text-fg">
              <ArmSwatch arm={arm} size={8} />
              {ARM_LABEL[arm]}
            </span>
            <div className="h-2.5 rounded-pill bg-white/[0.06]">
              {value != null && (
                <div className="h-full rounded-pill" style={{ width: `${value * 100}%`, background: ARM_COLOR[arm] }} />
              )}
            </div>
            <span className="num text-right text-12 text-fg">{pct(value)}</span>
          </div>
        );
      })}
      <div className="grid grid-cols-[6.5rem_1fr_4.5rem] items-center gap-3" aria-hidden>
        <span className="text-12 text-muted">Gap</span>
        <div className="relative h-3">
          {low != null && high != null && (
            <span
              className="absolute inset-y-0 rounded-[3px] border-x-2 border-fg/70 bg-fg/20"
              style={{ left: `${low * 100}%`, width: `max(4px, ${(high - low) * 100}%)` }}
            />
          )}
        </div>
        <span className="num text-right text-12 font-medium text-fg">{gapText}</span>
      </div>
    </div>
  );
}

export default function AuditPanel({ snapshot }: { snapshot: LabSnapshot }) {
  const { audit } = snapshot;
  return (
    <div className="space-y-6" data-testid="audit-panel">
      <p className="max-w-[72ch] text-14 leading-relaxed text-fg">{audit.note}</p>
      <div className="grid gap-4">
        {snapshot.meta.models.map((model) => {
          const arms = audit.arms.filter((entry) => entry.model === model);
          const before = pairedMetric(audit.paired, model, audit.before);
          const after = pairedMetric(audit.paired, model, audit.after);
          const reject = arms.find((entry) => entry.arm === "grounded")?.grounding_reject_rate ?? null;
          return (
            <section key={model} className="rounded-control border border-line bg-bg/50 p-4 sm:p-5" aria-label={`${modelLabel(model)} validity audit`}>
              <h3 className="text-16 font-semibold text-fg">{modelLabel(model)}</h3>
              <div className="mt-4 grid gap-6 md:grid-cols-2 md:gap-10">
                <div>
                  <p className="mb-3 text-12 font-medium text-muted">
                    Before: {metricLabel(audit.before).toLowerCase()}
                  </p>
                  <GapBars arms={arms} stage="validity_arm_rules" gapText={pp(before?.estimate)} />
                  <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2">
                    <span className="num text-12 text-muted">95% CI {ciPp(before?.ci_low ?? null, before?.ci_high ?? null)}</span>
                    <VerdictChip verdict={verdict(before)} />
                  </div>
                </div>
                <div>
                  <p className="mb-3 text-12 font-medium text-muted">After: {metricLabel(audit.after).toLowerCase()}</p>
                  <GapBars arms={arms} stage="validity" gapText={pp(after?.estimate)} />
                  <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2">
                    <span className="num text-12 text-muted">95% CI {ciPp(after?.ci_low ?? null, after?.ci_high ?? null)}</span>
                    <VerdictChip verdict={verdict(after)} />
                  </div>
                </div>
              </div>
              <p className="mt-4 border-t border-line pt-3 text-12 leading-relaxed text-muted">
                Grounding-only rejects: <span className="num text-fg">{pct(reject)}</span> of grounded units. They fail the
                grounded arm&apos;s own rules and count as a pass under the shared checks.
              </p>
            </section>
          );
        })}
      </div>
    </div>
  );
}
