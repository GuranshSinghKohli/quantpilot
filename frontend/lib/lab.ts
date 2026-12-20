/** Eval Lab snapshot (`lab-snapshot-v1`): types, selectors and formatters.
 *
 * The page renders only what the snapshot holds. Rates are fractions (0.25 =
 * 25%); paired differences are fractions of the same scale and print as
 * percentage points (pp).
 */

export type Arm = "grounded" | "ungrounded";
export type Rates = Record<string, number | null>;

export interface PairedMetric {
  metric: string;
  estimate: number | null;
  ci_low: number | null;
  ci_high: number | null;
  undefined_resamples: number;
  excludes_zero: boolean;
}

export interface PairedScope {
  scope: string;
  model: string | null;
  days: number;
  ci_meaningful: boolean;
  metrics: PairedMetric[];
}

export interface ArmEntry {
  model: string;
  arm: Arm;
  units: number;
  action_units: number;
  cycles: number;
  eligible: number;
  infra: number;
  rates: Rates;
}

export interface TwinEntry {
  name: string;
  model: string;
  style: string;
  risk_level: string;
  arm: Arm;
  units: number;
  action_units: number;
  cycles: number;
  infra: number;
  rates: Rates;
}

export interface DailySeries {
  scope: string;
  model: string | null;
  arm: Arm;
  metric: string;
  points: { date: string; value: number | null; n: number }[];
}

export interface OutcomeEntry {
  model: string;
  arm: Arm;
  ok: number;
  format_error: number;
  infra: number;
  no_news: number;
  no_call: number;
  infra_by_error: Record<string, number>;
}

export interface AuditArm {
  model: string;
  arm: Arm;
  validity_arm_rules: number | null;
  validity: number | null;
  grounding_reject_rate: number | null;
}

export interface PnlTwin {
  name: string;
  model: string;
  style: string;
  arm: Arm;
  last_date: string | null;
  equity_last: number | null;
  pnl: number | null;
}

export interface LabSnapshot {
  schema: string;
  meta: {
    experiment_id: string;
    generated_at: string;
    git_hash: string | null;
    data_version: string;
    view: string;
    league_revision: string;
    session_dates: { first: string; last: string; count: number };
    cycles: number;
    eligible: number;
    units: number;
    excluded: { no_news: number; infra: number; no_call: number };
    cost_usd: number;
    cost_unknown_cycles: number;
    prompt_versions: string[];
    models: string[];
    bootstrap: {
      method: string;
      resamples: number;
      seed: number;
      ci_level: number;
      min_ci_days: number;
    };
  };
  definitions: Record<string, string>;
  paired_metrics: string[];
  grounded_only_metrics: string[];
  per_model: ArmEntry[];
  per_twin: TwinEntry[];
  paired: PairedScope[];
  daily: { metrics: string[]; series: DailySeries[] };
  outcomes: OutcomeEntry[];
  audit: {
    note: string;
    before: string;
    after: string;
    arms: AuditArm[];
    paired: PairedScope[];
  };
  pnl: {
    descriptive: boolean;
    ci: null;
    note: string;
    starting_cash: number;
    twins: PnlTwin[];
  };
  caveats: string[];
}

export const LAB_SCHEMA = "lab-snapshot-v1";
export const LAB_EXPERIMENT = "eval-v3";
export const LAB_STATIC_PATH = `/data/lab/${LAB_EXPERIMENT}.json`;
export const EVAL_RESULTS_URL =
  "https://github.com/GuranshSinghKohli/quantpilot/blob/main/docs/EVAL_RESULTS.md";
/** Model the headline and tiles describe; falls back to the first model in the snapshot. */
export const HEADLINE_MODEL = "openai/gpt-4o-mini";
export const TILE_METRICS = ["action_state_hallucination", "hold_rate", "action_validity"] as const;

export const METRIC_LABELS: Record<string, string> = {
  validity: "Validity (shared rules)",
  validity_arm_rules: "Validity (arm's own rules)",
  grounding_reject_rate: "Grounding-only rejects",
  action_validity: "Trade validity",
  unsupported_claim_rate: "Unsupported claims",
  action_unsupported_claim_rate: "Unsupported claims (trades)",
  state_hallucination: "Hallucinated sells (all units)",
  action_state_hallucination: "Hallucinated sells",
  format_error: "Format errors",
  retry_recovery: "Retry recovery",
  hold_rate: "Hold rate",
  style_drop: "Style-rule drops",
};

/** Which direction is better for a metric, used only for the plain-language verdict. */
const LOWER_IS_BETTER = new Set([
  "unsupported_claim_rate",
  "action_unsupported_claim_rate",
  "state_hallucination",
  "action_state_hallucination",
  "format_error",
  "grounding_reject_rate",
  "style_drop",
]);

export function metricLabel(metric: string): string {
  return METRIC_LABELS[metric] ?? metric;
}

export function lowerIsBetter(metric: string): boolean {
  return LOWER_IS_BETTER.has(metric);
}

/** "openai/gpt-4o-mini" -> "gpt-4o-mini", "mistralai/mistral-small-24b-instruct-2501" -> "Mistral Small 24B". */
export function modelLabel(model: string | null): string {
  if (!model) return "All pairs";
  const tail = model.split("/").pop() ?? model;
  const mistral = tail.match(/^mistral-small-(\d+b)/i);
  if (mistral) return `Mistral Small ${mistral[1].toUpperCase()}`;
  return tail;
}

const MINUS = "\u2212";

function signed(value: number, digits: number): string {
  const text = Math.abs(value).toFixed(digits);
  if (Number(text) === 0) return (0).toFixed(digits);
  return `${value < 0 ? MINUS : "+"}${text}`;
}

/** 0.0413 -> "4.1%". */
export function pct(value: number | null | undefined, digits = 1): string {
  if (value == null) return "n/a";
  return `${(value * 100).toFixed(digits)}%`;
}

/** -0.0249 -> "−2.5 pp". */
export function pp(value: number | null | undefined, digits = 1): string {
  if (value == null) return "n/a";
  return `${signed(value * 100, digits)} pp`;
}

/** "[−4.2, −0.8] pp". */
export function ciPp(low: number | null, high: number | null, digits = 1): string {
  if (low == null || high == null) return "CI n/a";
  return `[${signed(low * 100, digits)}, ${signed(high * 100, digits)}] pp`;
}

export function relativeChange(from: number | null, to: number | null): number | null {
  if (from == null || to == null || from === 0) return null;
  return (to - from) / from;
}

export function usd(value: number | null | undefined, digits = 2): string {
  if (value == null) return "n/a";
  return `${value < 0 ? MINUS : ""}$${Math.abs(value).toFixed(digits)}`;
}

export function signedUsd(value: number | null | undefined): string {
  if (value == null) return "n/a";
  return `${value < 0 ? MINUS : "+"}$${Math.abs(value).toFixed(2)}`;
}

export function count(value: number): string {
  return value.toLocaleString("en-US");
}

export function headlineModel(snapshot: LabSnapshot): string {
  return snapshot.meta.models.includes(HEADLINE_MODEL) ? HEADLINE_MODEL : snapshot.meta.models[0];
}

export function pairedScope(scopes: PairedScope[], model: string | null): PairedScope | undefined {
  return scopes.find((scope) => scope.model === model);
}

export function pairedMetric(scopes: PairedScope[], model: string | null, metric: string): PairedMetric | undefined {
  return pairedScope(scopes, model)?.metrics.find((item) => item.metric === metric);
}

export function armEntry(snapshot: LabSnapshot, model: string, arm: Arm): ArmEntry | undefined {
  return snapshot.per_model.find((entry) => entry.model === model && entry.arm === arm);
}

/** Units behind a rate: non-hold units for trade-only metrics, all units otherwise. */
export function denominatorLabel(metric: string, entry: ArmEntry | undefined): string {
  if (!entry) return "";
  if (metric.startsWith("action_")) return `${count(entry.action_units)} trades`;
  return `${count(entry.units)} units`;
}

export interface Verdict {
  tone: "better" | "worse" | "unclear" | "changed";
  text: string;
}

/** Plain words for a paired difference: an interval that includes 0 is "no clear effect". */
export function verdict(item: PairedMetric | undefined): Verdict {
  if (!item || item.estimate == null) return { tone: "unclear", text: "not defined" };
  if (!item.excludes_zero) return { tone: "unclear", text: "CI includes 0: no clear effect" };
  if (!(item.metric in METRIC_LABELS) || item.metric === "hold_rate") {
    return { tone: "changed", text: "CI excludes 0" };
  }
  const better = lowerIsBetter(item.metric) ? item.estimate < 0 : item.estimate > 0;
  return better
    ? { tone: "better", text: "CI excludes 0: grounding better" }
    : { tone: "worse", text: "CI excludes 0: grounding worse" };
}

/** Symmetric axis bound (fraction) covering every interval in the given scopes, rounded up to a step. */
export function forestBound(scopes: PairedScope[], step = 0.05): number {
  let widest = 0;
  for (const scope of scopes) {
    for (const item of scope.metrics) {
      for (const value of [item.estimate, item.ci_low, item.ci_high]) {
        if (value != null) widest = Math.max(widest, Math.abs(value));
      }
    }
  }
  return Math.max(step, Number((Math.ceil(widest / step) * step).toFixed(4)));
}

/** Upper bound for a 0-based rate axis: the next nice step above the largest value. */
export function niceMax(values: (number | null)[]): number {
  const top = Math.max(0, ...values.filter((v): v is number => v != null));
  if (top === 0) return 0.1;
  const steps = [0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1];
  for (const step of steps) {
    const bound = Number((Math.ceil(top / step) * step).toFixed(4));
    if (bound / step <= 5 && bound <= 1) return bound;
  }
  return 1;
}

export function isLabSnapshot(value: unknown): value is LabSnapshot {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<LabSnapshot>;
  return (
    candidate.schema === LAB_SCHEMA &&
    !!candidate.meta &&
    Array.isArray(candidate.paired) &&
    Array.isArray(candidate.per_twin) &&
    Array.isArray(candidate.caveats)
  );
}

export type LabSource = "static" | "api";

export function labSource(raw: string | undefined): LabSource {
  return (raw ?? "").trim().toLowerCase() === "api" ? "api" : "static";
}

export function labApiUrl(base: string, experiment: string = LAB_EXPERIMENT): string {
  return `${base.replace(/\/$/, "")}/api/league/lab/${encodeURIComponent(experiment)}/snapshot`;
}
