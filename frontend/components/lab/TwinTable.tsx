"use client";

import { ArrowDown, ArrowUp, ArrowUpDown } from "lucide-react";
import { useMemo, useState } from "react";
import {
  count,
  metricLabel,
  modelLabel,
  pct,
  signedUsd,
  sortTwins,
  type LabSnapshot,
  type TwinSortKey,
} from "@/lib/lab";
import { cn } from "@/lib/utils";
import { ArmSwatch } from "./LabParts";
import { ARM_LABEL } from "./palette";

const RATE_COLUMNS = ["hold_rate", "action_state_hallucination", "action_validity", "validity", "unsupported_claim_rate"];

interface Column {
  key: TwinSortKey;
  label: string;
  numeric: boolean;
  sub?: string;
}

const COLUMNS: Column[] = [
  { key: "name", label: "Twin", numeric: false },
  { key: "model", label: "Model", numeric: false },
  { key: "style", label: "Style", numeric: false },
  { key: "arm", label: "Arm", numeric: false },
  { key: "units", label: "Units", numeric: true },
  { key: "action_units", label: "Trades", numeric: true },
  ...RATE_COLUMNS.map((metric) => ({ key: `rate:${metric}` as TwinSortKey, label: metricLabel(metric), numeric: true })),
  { key: "infra", label: "Infra", numeric: true },
  { key: "pnl", label: "P&L", sub: "descriptive, no CI", numeric: true },
];

export default function TwinTable({ snapshot }: { snapshot: LabSnapshot }) {
  const [sort, setSort] = useState<{ key: TwinSortKey; dir: "asc" | "desc" } | null>(null);
  const pnl = useMemo(() => new Map(snapshot.pnl.twins.map((twin) => [twin.name, twin.pnl])), [snapshot.pnl.twins]);
  const rows = useMemo(
    () => (sort ? sortTwins(snapshot.per_twin, pnl, sort.key, sort.dir) : snapshot.per_twin),
    [snapshot.per_twin, pnl, sort]
  );

  function toggle(column: Column) {
    setSort((current) => {
      if (!current || current.key !== column.key) return { key: column.key, dir: column.numeric ? "desc" : "asc" };
      return { key: column.key, dir: current.dir === "asc" ? "desc" : "asc" };
    });
  }

  return (
    <div data-testid="twin-table">
      <div className="overflow-x-auto rounded-control border border-line">
        <table className="w-full min-w-[920px] border-collapse text-left">
          <caption className="sr-only">
            Per-twin attempt-1 rates. Select a column header to sort.
          </caption>
          <thead className="bg-raised">
            <tr>
              {COLUMNS.map((column) => {
                const active = sort?.key === column.key;
                const Icon = !active ? ArrowUpDown : sort.dir === "asc" ? ArrowUp : ArrowDown;
                return (
                  <th
                    key={column.key}
                    scope="col"
                    aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}
                    className={cn("border-b border-line px-2 py-1.5 align-bottom font-normal", column.numeric && "text-right")}
                  >
                    <button
                      type="button"
                      onClick={() => toggle(column)}
                      className={cn(
                        "inline-flex min-h-8 items-center gap-1 rounded-[6px] px-1.5 text-12 transition-colors duration-fast hover:text-fg",
                        column.numeric && "flex-row-reverse text-right",
                        active ? "text-fg" : "text-muted"
                      )}
                    >
                      <span className="flex flex-col leading-tight">
                        {column.label}
                        {column.sub && <span className="whitespace-nowrap text-[11px] text-muted">{column.sub}</span>}
                      </span>
                      <Icon aria-hidden className="h-3.5 w-3.5 shrink-0" />
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {rows.map((twin) => {
              const value = pnl.get(twin.name) ?? null;
              return (
                <tr key={twin.name} className="border-b border-line last:border-b-0 hover:bg-white/[0.02]">
                  <th scope="row" className="whitespace-nowrap px-3.5 py-2 font-mono text-12 font-normal text-fg">
                    {twin.name}
                  </th>
                  <td className="whitespace-nowrap px-3.5 py-2 text-12 text-fg">{modelLabel(twin.model)}</td>
                  <td className="whitespace-nowrap px-3.5 py-2 text-12 text-fg">{twin.style.replace("_", " ")}</td>
                  <td className="whitespace-nowrap px-3.5 py-2 text-12">
                    <span className="inline-flex items-center gap-2 text-fg">
                      <ArmSwatch arm={twin.arm} size={8} />
                      {ARM_LABEL[twin.arm]}
                    </span>
                  </td>
                  <td className="num px-3.5 py-2 text-right text-12 text-fg">{count(twin.units)}</td>
                  <td className="num px-3.5 py-2 text-right text-12 text-fg">{count(twin.action_units)}</td>
                  {RATE_COLUMNS.map((metric) => (
                    <td key={metric} className="num px-3.5 py-2 text-right text-12 text-fg">
                      {pct(twin.rates[metric])}
                    </td>
                  ))}
                  <td className="num px-3.5 py-2 text-right text-12 text-fg">{count(twin.infra)}</td>
                  <td className="num px-3.5 py-2 text-right text-12 text-muted">{signedUsd(value)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="mt-3 text-12 leading-relaxed text-muted">{snapshot.pnl.note}</p>
    </div>
  );
}
