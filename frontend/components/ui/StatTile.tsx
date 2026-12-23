import type { HTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/utils";
import { TONE_TEXT, type Tone } from "./Badge";

export interface StatDelta {
  value: string;
  ci?: string;
  tone?: Tone;
  verdict?: ReactNode;
}

/** One measured quantity: label, big figure, paired difference chip with CI, optional sparkline. */
export function StatTile({
  label,
  description,
  value,
  valueNote,
  caption,
  delta,
  sparkline,
  footnote,
  className,
  ...rest
}: HTMLAttributes<HTMLElement> & {
  label: string;
  description?: ReactNode;
  value: string;
  valueNote?: string | null;
  caption?: ReactNode;
  delta?: StatDelta;
  sparkline?: ReactNode;
  footnote?: ReactNode;
}) {
  return (
    <article
      className={cn(
        "flex min-w-0 flex-col rounded-card border border-line bg-surface p-5 shadow-subtle",
        "min-[1160px]:row-span-7 min-[1160px]:grid min-[1160px]:grid-rows-subgrid",
        className
      )}
      {...rest}
    >
      <h3 className="text-16 font-semibold text-fg">{label}</h3>
      {description && <p className="mt-1 text-14 leading-relaxed text-muted">{description}</p>}
      <p className="mt-4 flex flex-wrap items-baseline gap-x-3 text-fg">
        <span className="num text-40 font-medium">{value}</span>
        {valueNote && <span className="text-14 text-muted">{valueNote}</span>}
      </p>
      {caption && <div className="mt-1 text-14 text-muted">{caption}</div>}
      {delta && (
        <div className="mt-4 flex flex-col items-start justify-between gap-2">
          <span
            className={cn(
              "num flex flex-wrap items-baseline gap-x-2 gap-y-1 text-14",
              TONE_TEXT[delta.tone ?? "neutral"]
            )}
          >
            {delta.value}
            {delta.ci && <span className="text-14 text-muted">95% CI {delta.ci}</span>}
          </span>
          {delta.verdict}
        </div>
      )}
      {sparkline && <div className="mt-auto pt-5">{sparkline}</div>}
      {footnote && <div className="pt-3 text-pretty text-14 text-muted">{footnote}</div>}
    </article>
  );
}
