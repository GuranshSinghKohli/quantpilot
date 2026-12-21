import type { Arm } from "@/lib/lab";

/** Chart colours resolve from theme tokens in globals.css, so both themes share one palette.
 * Grounded is the accent with a circle and a solid line; ungrounded is neutral grey with a square and a dashed line.
 * The shapes and dashes keep the arms apart without colour. */
export const ARM_COLOR: Record<Arm, string> = {
  grounded: "rgb(var(--qp-grounded))",
  ungrounded: "rgb(var(--qp-ungrounded))",
};

export const ARM_LABEL: Record<Arm, string> = {
  grounded: "Grounded",
  ungrounded: "Ungrounded",
};

export const OUTCOME_COLOR = {
  ok: "rgb(var(--qp-neutral-mark))",
  format_error: "rgb(var(--qp-warn))",
  infra: "rgb(var(--qp-negative))",
  excluded: "rgb(var(--qp-excluded))",
} as const;

/** Token names behind each colour, for the contrast test. */
export const CHART_TOKENS = {
  grounded: "grounded",
  ungrounded: "ungrounded",
  ok: "neutral-mark",
  format_error: "warn",
  infra: "negative",
  excluded: "excluded",
  effect: "text",
  noEffect: "muted",
  axis: "muted",
} as const;

export const CHART = {
  grid: "rgb(var(--qp-border))",
  zero: "rgb(var(--qp-muted))",
  axis: "rgb(var(--qp-muted))",
  effect: "rgb(var(--qp-text))",
  noEffect: "rgb(var(--qp-muted))",
  surface: "rgb(var(--qp-surface))",
  raised: "rgb(var(--qp-raised))",
  text: "rgb(var(--qp-text))",
  edge: "rgb(var(--qp-border-strong))",
} as const;

export const ARMS: Arm[] = ["grounded", "ungrounded"];
