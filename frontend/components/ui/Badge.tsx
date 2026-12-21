import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export type Tone = "neutral" | "accent" | "positive" | "negative" | "warn";

export const TONE_TEXT: Record<Tone, string> = {
  neutral: "text-fg",
  accent: "text-brand",
  positive: "text-positive",
  negative: "text-negative",
  warn: "text-warn",
};

/** Coloured tones have no fill: a tint would drop light-theme positive and warn text below 4.5:1. */
export const TONE_SURFACE: Record<Tone, string> = {
  neutral: "border-line-strong bg-raised text-fg",
  accent: "border-brand/40 text-brand",
  positive: "border-positive/40 text-positive",
  negative: "border-negative/40 text-negative",
  warn: "border-warn/40 text-warn",
};

const TONE_DOT: Record<Tone, string> = {
  neutral: "bg-muted",
  accent: "bg-brand",
  positive: "bg-positive",
  negative: "bg-negative",
  warn: "bg-warn",
};

export function Dot({ tone = "neutral", className }: { tone?: Tone; className?: string }) {
  return <span aria-hidden className={cn("inline-block h-2 w-2 shrink-0 rounded-pill", TONE_DOT[tone], className)} />;
}

export function Badge({
  tone = "neutral",
  dot = false,
  className,
  children,
}: {
  tone?: Tone;
  dot?: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-pill border px-2 py-0.5 text-14 font-medium",
        TONE_SURFACE[tone],
        className
      )}
    >
      {dot && <Dot tone={tone} />}
      {children}
    </span>
  );
}
