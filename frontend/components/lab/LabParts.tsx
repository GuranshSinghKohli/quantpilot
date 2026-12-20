"use client";

import type { ReactNode } from "react";
import type { Arm, Verdict } from "@/lib/lab";
import { cn } from "@/lib/utils";
import { ARM_COLOR, ARM_LABEL } from "./palette";

export function Panel({
  title,
  brief,
  aside,
  children,
  className,
  id,
}: {
  title: string;
  brief?: ReactNode;
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
  id?: string;
}) {
  return (
    <section id={id} aria-labelledby={id ? `${id}-title` : undefined} className={cn("bk p-4 sm:p-5", className)}>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3 border-b border-hud pb-3">
        <div className="min-w-0 max-w-3xl">
          <h2 id={id ? `${id}-title` : undefined} className="osd-header text-base sm:text-lg">
            {title}
          </h2>
          {brief && <div className="mt-1.5 text-sm leading-relaxed text-lab-muted">{brief}</div>}
        </div>
        {aside && <div className="shrink-0">{aside}</div>}
      </div>
      {children}
    </section>
  );
}

export function ArmSwatch({ arm, dashed = false }: { arm: Arm; dashed?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs text-osd">
      <svg width="22" height="10" aria-hidden className="shrink-0">
        <line
          x1="1"
          x2="21"
          y1="5"
          y2="5"
          stroke={ARM_COLOR[arm]}
          strokeWidth="2.5"
          strokeDasharray={dashed && arm === "ungrounded" ? "5 3" : undefined}
        />
        {arm === "grounded" ? (
          <circle cx="11" cy="5" r="3.5" fill={ARM_COLOR[arm]} />
        ) : (
          <rect x="7.5" y="1.5" width="7" height="7" fill={ARM_COLOR[arm]} />
        )}
      </svg>
      {ARM_LABEL[arm]}
    </span>
  );
}

export function ArmLegend({ dashed = false }: { dashed?: boolean }) {
  return (
    <div className="flex flex-wrap items-center gap-4" aria-label="Legend">
      <ArmSwatch arm="grounded" dashed={dashed} />
      <ArmSwatch arm="ungrounded" dashed={dashed} />
    </div>
  );
}

export function VerdictChip({ verdict }: { verdict: Verdict }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 border px-2 py-0.5 font-mono text-[0.6875rem] uppercase tracking-[0.12em]",
        verdict.tone === "better" && "border-[#56B4E9] text-[#9fd3f2]",
        verdict.tone === "worse" && "border-[#E69F00] text-[#f2c66b]",
        verdict.tone === "changed" && "border-osd text-osd",
        verdict.tone === "unclear" && "border-hud text-lab-muted"
      )}
    >
      <span
        aria-hidden
        className={cn(
          "h-2 w-2 shrink-0 rounded-full border border-current",
          verdict.tone !== "unclear" && "bg-current"
        )}
      />
      {verdict.text}
    </span>
  );
}

export function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: { value: T; label: string }[];
  value: T;
  onChange: (next: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap border border-hud">
      {options.map((option, index) => {
        const active = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(option.value)}
            className={cn(
              "min-h-[36px] px-3 py-1.5 font-mono text-[0.6875rem] uppercase tracking-[0.14em] transition-colors",
              index > 0 && "border-l border-hud",
              active ? "bg-caution text-letterbox" : "text-lab-muted hover:bg-caution/10 hover:text-caution"
            )}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
