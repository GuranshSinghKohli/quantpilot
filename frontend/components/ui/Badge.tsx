import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export type Tone = "neutral" | "accent" | "success" | "warn" | "error" | "info";

export const TONE_TEXT: Record<Tone, string> = {
  neutral: "text-fg",
  accent: "text-brand",
  success: "text-success",
  warn: "text-warn",
  error: "text-danger",
  info: "text-info",
};

const TONE_SURFACE: Record<Tone, string> = {
  neutral: "border-line-strong bg-white/[0.04] text-fg",
  accent: "border-brand/35 bg-brand/10 text-brand",
  success: "border-success/35 bg-success/10 text-success",
  warn: "border-warn/35 bg-warn/10 text-warn",
  error: "border-danger/35 bg-danger/10 text-danger",
  info: "border-info/35 bg-info/10 text-info",
};

const TONE_DOT: Record<Tone, string> = {
  neutral: "bg-muted",
  accent: "bg-brand",
  success: "bg-success",
  warn: "bg-warn",
  error: "bg-danger",
  info: "bg-info",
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
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-pill border px-2 py-0.5 text-12 font-medium",
        TONE_SURFACE[tone],
        className
      )}
    >
      {dot && <Dot tone={tone} />}
      {children}
    </span>
  );
}
