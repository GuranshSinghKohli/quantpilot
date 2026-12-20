"use client";

import { count, modelLabel, pct, signedUsd, type LabSnapshot } from "@/lib/lab";
import { ARM_COLOR, ARM_LABEL } from "./palette";

const COLUMNS = [
  { metric: "hold_rate", label: "Hold rate" },
  { metric: "action_state_hallucination", label: "Halluc. sells" },
  { metric: "action_validity", label: "Trade validity" },
  { metric: "validity", label: "Validity" },
  { metric: "unsupported_claim_rate", label: "Unsupp. claims" },
] as const;

export default function TwinTable({ snapshot }: { snapshot: LabSnapshot }) {
  const pnl = new Map(snapshot.pnl.twins.map((twin) => [twin.name, twin]));
  return (
    <div data-testid="twin-table">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[860px] border-collapse text-left text-sm">
          <caption className="sr-only">
            Attempt-1 rates per twin. End-of-window P&amp;L is descriptive, with no CI.
          </caption>
          <thead>
            <tr className="border-b border-hud">
              {["Twin", "Model", "Style", "Arm", "Units", "Trades"].map((head) => (
                <th key={head} scope="col" className="px-2 py-2 font-mono text-[0.6875rem] font-normal uppercase tracking-[0.14em] text-lab-muted">
                  {head}
                </th>
              ))}
              {COLUMNS.map((column) => (
                <th key={column.metric} scope="col" className="px-2 py-2 text-right font-mono text-[0.6875rem] font-normal uppercase tracking-[0.14em] text-lab-muted">
                  {column.label}
                </th>
              ))}
              <th scope="col" className="px-2 py-2 text-right font-mono text-[0.6875rem] font-normal uppercase tracking-[0.14em] text-lab-muted">
                Infra
              </th>
              <th scope="col" className="px-2 py-2 text-right font-mono text-[0.6875rem] font-normal uppercase tracking-[0.14em] text-lab-muted">
                P&amp;L
                <span className="block whitespace-nowrap normal-case tracking-normal">descriptive, no CI</span>
              </th>
            </tr>
          </thead>
          <tbody data-figures>
            {snapshot.per_twin.map((twin) => (
              <tr key={twin.name} className="border-b border-hud/60 hover:bg-hud-deep/60">
                <th scope="row" className="whitespace-nowrap px-2 py-1.5 font-mono text-xs font-normal text-osd">
                  {twin.name}
                </th>
                <td className="whitespace-nowrap px-2 py-1.5 text-xs text-osd">{modelLabel(twin.model)}</td>
                <td className="whitespace-nowrap px-2 py-1.5 text-xs text-osd">{twin.style.replace("_", " ")}</td>
                <td className="whitespace-nowrap px-2 py-1.5 text-xs">
                  <span className="inline-flex items-center gap-1.5 text-osd">
                    <span aria-hidden className="h-2.5 w-2.5" style={{ background: ARM_COLOR[twin.arm] }} />
                    {ARM_LABEL[twin.arm]}
                  </span>
                </td>
                <td className="px-2 py-1.5 text-right font-mono text-xs text-osd">{count(twin.units)}</td>
                <td className="px-2 py-1.5 text-right font-mono text-xs text-osd">{count(twin.action_units)}</td>
                {COLUMNS.map((column) => (
                  <td key={column.metric} className="px-2 py-1.5 text-right font-mono text-xs text-osd">
                    {pct(twin.rates[column.metric])}
                  </td>
                ))}
                <td className="px-2 py-1.5 text-right font-mono text-xs text-osd">{count(twin.infra)}</td>
                <td className="px-2 py-1.5 text-right font-mono text-xs text-lab-muted">
                  {signedUsd(pnl.get(twin.name)?.pnl ?? null)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-xs leading-relaxed text-lab-muted">{snapshot.pnl.note}</p>
    </div>
  );
}
