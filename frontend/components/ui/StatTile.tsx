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
  caption?: ReactNode;
  delta?: StatDelta;
  sparkline?: ReactNode;
  footnote?: ReactNode;
}) {
  return (
    <article
      className={cn("flex flex-col rounded-card border border-line bg-surface p-5 shadow-subtle", className)}
      {...rest}
    >
      <h3 className="text-14 font-medium text-fg">{label}</h3>
      {description && <p className="mt-1 text-12 leading-relaxed text-muted">{description}</p>}
      <p className="num mt-4 text-40 font-medium text-fg">{value}</p>
      {caption && <div className="mt-1 text-14 text-muted">{caption}</div>}
      {delta && (
        <div className="mt-4 flex flex-wrap items-center gap-x-2 gap-y-1.5">
          <span
            className={cn(
              "num inline-flex items-baseline gap-1.5 rounded-pill border border-line-strong bg-white/[0.04] px-2.5 py-0.5 text-14",
              TONE_TEXT[delta.tone ?? "neutral"]
            )}
          >
            {delta.value}
            {delta.ci && <span className="text-12 text-muted">95% CI {delta.ci}</span>}
          </span>
          {delta.verdict}
        </div>
      )}
      {sparkline && <div className="mt-5">{sparkline}</div>}
      {footnote && <div className="mt-auto pt-3 text-12 text-muted">{footnote}</div>}
    </article>
  );
}
