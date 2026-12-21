import type { Arm } from "@/lib/lab";

/** Okabe-Ito colours: distinguishable with the common colour-vision deficiencies. */
export const ARM_COLOR: Record<Arm, string> = {
  grounded: "#56B4E9",
  ungrounded: "#E69F00",
};

export const ARM_LABEL: Record<Arm, string> = {
  grounded: "Grounded",
  ungrounded: "Ungrounded",
};

export const OUTCOME_COLOR = {
  ok: "#009E73",
  format_error: "#CC79A7",
  infra: "#F0E442",
  excluded: "#5B6472",
} as const;

/** Chart chrome on the dark surface. */
export const CHART = {
  grid: "rgba(255,255,255,0.08)",
  zero: "rgba(230,232,235,0.55)",
  axis: "#8A93A0",
  effect: "#56B4E9",
  noEffect: "#8A93A0",
} as const;

export const ARMS: Arm[] = ["grounded", "ungrounded"];
