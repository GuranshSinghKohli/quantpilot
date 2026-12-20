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
  excluded: "#6b7280",
} as const;

export const ARMS: Arm[] = ["grounded", "ungrounded"];
