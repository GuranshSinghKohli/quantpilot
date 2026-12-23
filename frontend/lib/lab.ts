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
  sell_proposals: number;
  nonhold_proposals: number;
  shadow_rows: number;
  action_shadow_rows: number;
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
  sell_proposals: number;
  nonhold_proposals: number;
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
export const HEADLINE_METRIC = "sell_state_hallucination";
export const TILE_METRICS = [HEADLINE_METRIC, "hold_rate", "action_validity"] as const;
/** Forest plot rows shown before "Show all metrics", in this order. */
export const FOREST_PRIMARY = [HEADLINE_METRIC, "action_state_hallucination", "hold_rate", "action_validity", "validity"] as const;
export const ROLLING_DAYS = 5;

export const METRIC_LABELS: Record<string, string> = {
  validity: "Validity (shared rules)",
  validity_arm_rules: "Validity (arm's own rules)",
  grounding_reject_rate: "Grounding-only rejects",
  action_validity: "Trade validity",
  unsupported_claim_rate: "Unsupported claims",
  action_unsupported_claim_rate: "Unsupported claims (trades)",
  state_hallucination: "Hallucinated sells (all proposals)",
  action_state_hallucination: "Hallucinated sells (per trade)",
  sell_state_hallucination: "Hallucinated sells (per sell)",
  sell_share: "Sell share of trades",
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
  "sell_state_hallucination",
  "format_error",
  "grounding_reject_rate",
  "style_drop",
]);

export function metricLabel(metric: string): string {
  return METRIC_LABELS[metric] ?? metric;
}

/** Keep the source definitions intact for technical tooltips and exports. */
export function metricDescription(snapshot: LabSnapshot, metric: string): string {
  return (snapshot.definitions[metric] ?? metric)
    .replace(/\battempt-1 units\b/g, "first-attempt proposals")
    .replace(/\bunits\b/g, "proposals");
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

export function denominatorName(metric: string): string {
  if (metric === "unsupported_claim_rate") return "shadow rows";
  if (metric === "action_unsupported_claim_rate") return "non-hold shadow rows";
  if (metric === "sell_state_hallucination") return "sell proposals";
  if (metric === "sell_share") return "non-hold proposals";
  return metric.startsWith("action_") ? "trades" : "proposals";
}

function denominator(metric: string, entry: ArmEntry | undefined): number {
  if (!entry) return 0;
  if (metric === "unsupported_claim_rate") return entry.shadow_rows;
  if (metric === "action_unsupported_claim_rate") return entry.action_shadow_rows;
  if (metric === "sell_state_hallucination") return entry.sell_proposals;
  if (metric === "sell_share") return entry.nonhold_proposals;
  return metric.startsWith("action_") ? entry.action_units : entry.units;
}

export function denominatorLabel(metric: string, entry: ArmEntry | undefined): string {
  if (!entry) return "";
  return `${count(denominator(metric, entry))} ${denominatorName(metric)}`;
}

export interface Verdict {
  tone: "better" | "worse" | "unclear" | "changed";
  /** Chip text: "Clear effect (95% CI)" or "No clear effect". */
  text: string;
  /** The same verdict inside a sentence, with the direction when there is one. */
  phrase: string;
}

/** Plain words for a paired difference: an interval that includes 0 is "no clear effect". */
export function verdict(item: PairedMetric | undefined): Verdict {
  if (!item || item.estimate == null) return { tone: "unclear", text: "not defined", phrase: "not defined" };
  if (!item.excludes_zero) return { tone: "unclear", text: "No clear effect", phrase: "no clear effect" };
  if (!(item.metric in METRIC_LABELS) || item.metric === "hold_rate" || item.metric === "sell_share") {
    return { tone: "changed", text: "Clear effect (95% CI)", phrase: "a clear effect" };
  }
  const better = lowerIsBetter(item.metric) ? item.estimate < 0 : item.estimate > 0;
  return better
    ? { tone: "better", text: "Clear effect (95% CI)", phrase: "a clear effect: grounding better" }
    : { tone: "worse", text: "Clear effect (95% CI)", phrase: "a clear effect: grounding worse" };
}

/** Exact numbers behind a verdict chip, for its tooltip. */
export function verdictDetail(item: PairedMetric | undefined): string {
  if (!item || item.estimate == null) return "Not defined: no paired days with data.";
  const ci = `${pp(item.estimate, 2)}, 95% CI ${ciPp(item.ci_low, item.ci_high, 2)}`;
  return item.excludes_zero
    ? `Grounded minus ungrounded ${ci}. The interval does not include 0.`
    : `Grounded minus ungrounded ${ci}. The interval includes 0.`;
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

export interface HallucinationHeadline {
  model: string;
  name: string;
  from: number | null;
  to: number | null;
  shareFrom: number | null;
  shareTo: number | null;
  tradeFrom: number | null;
  tradeTo: number | null;
  ciLevel: string;
  relative: number | null;
  diff: PairedMetric | undefined;
  /** CI excludes 0 and grounding lowered the rate. */
  cut: boolean;
}

/** The headline claim, derived only from the snapshot: hallucinated sells for the headline model. */
export function hallucinationHeadline(snapshot: LabSnapshot): HallucinationHeadline {
  const model = headlineModel(snapshot);
  const baseline = armEntry(snapshot, model, "ungrounded")?.rates;
  const grounded = armEntry(snapshot, model, "grounded")?.rates;
  const from = baseline?.[HEADLINE_METRIC] ?? null;
  const to = grounded?.[HEADLINE_METRIC] ?? null;
  const diff = pairedMetric(snapshot.paired, model, HEADLINE_METRIC);
  return {
    model,
    name: modelLabel(model),
    from,
    to,
    shareFrom: baseline?.sell_share ?? null,
    shareTo: grounded?.sell_share ?? null,
    tradeFrom: baseline?.action_state_hallucination ?? null,
    tradeTo: grounded?.action_state_hallucination ?? null,
    ciLevel: pct(snapshot.meta.bootstrap.ci_level, 0),
    relative: relativeChange(from, to),
    diff,
    cut: from != null && to != null && to < from && !!diff?.excludes_zero && (diff.estimate ?? 0) < 0,
  };
}

/** Compare proposals, not fills. The interval is for grounded minus ungrounded. */
export function headlineClaim(headline: HallucinationHeadline): string {
  const { name, from, to, diff, ciLevel, cut } = headline;
  if (from == null || to == null || diff?.estimate == null) {
    return `${name}'s per-sell error rate is unavailable.`;
  }
  if (!cut || diff.ci_low == null || diff.ci_high == null) {
    const result = !diff.excludes_zero ? "; no clear effect from grounding" : "";
    return `${name}'s hallucinated sells per sell proposal: ${pct(from)} ungrounded vs ${pct(to)} grounded${result}.`;
  }
  const interval = `${signed(diff.ci_low * 100, 1)} to ${pp(diff.ci_high)}`;
  return `In a grounded setup, ${name} proposed selling stocks it didn't own far less often: ${pct(to)} vs ${pct(from)} of its sell proposals (paired ${ciLevel} CI ${interval}).`;
}

/** Sell counts and shares have different denominators; neither identifies the same set of sells. */
export function proposalMix(snapshot: LabSnapshot, headline: HallucinationHeadline): string {
  const { model, shareFrom, shareTo } = headline;
  const g = armEntry(snapshot, model, "grounded");
  const u = armEntry(snapshot, model, "ungrounded");
  const gHold = g?.rates.hold_rate;
  const uHold = u?.rates.hold_rate;
  const share = shareTo != null && shareFrom != null
    ? ` Sells made up ${pct(shareTo)} vs ${pct(shareFrom)} of non-hold proposals.`
    : "";
  if (!g || !u) return "This comparison is observational. The two arms may have proposed different sets of sells.";
  const sells = `(${count(g.sell_proposals)} vs ${count(u.sell_proposals)})`;
  if (gHold != null && uHold != null && uHold > 0 && gHold / uHold >= 1.5 && g.sell_proposals < u.sell_proposals) {
    return `This comparison is observational. Grounding also changed behaviour: ${headline.name} held about ${Math.round(gHold / uHold)}× as often and proposed fewer sells in total ${sells}, so its sells may be a different subset.${share}`;
  }
  return `This comparison is observational. The arms may have proposed different sets of sells ${sells}.${share}`;
}

/** One clause per model for a metric: effect direction when the CI excludes 0, otherwise "no clear effect". */
export function modelFindings(snapshot: LabSnapshot, metric: string): { model: string; name: string; item: PairedMetric | undefined; text: string }[] {
  return snapshot.meta.models.map((model) => {
    const item = pairedMetric(snapshot.paired, model, metric);
    const name = modelLabel(model);
    let text = `${name}: not defined`;
    if (item && item.estimate != null) {
      text = item.excludes_zero
        ? `${name}: ${pp(item.estimate)} (CI ${ciPp(item.ci_low, item.ci_high)})`
        : `${name}: no clear effect (CI ${ciPp(item.ci_low, item.ci_high)})`;
    }
    return { model, name, item, text };
  });
}

export interface ArmRates {
  model: string;
  grounded: number | null;
  ungrounded: number | null;
  groundedUnits: number;
  ungroundedUnits: number;
}

/** Per-arm rates behind a paired metric, one row per model in the scope. */
export function armRates(snapshot: LabSnapshot, model: string | null, metric: string): ArmRates[] {
  const models = model ? [model] : snapshot.meta.models;
  return models.map((m) => {
    const g = armEntry(snapshot, m, "grounded");
    const u = armEntry(snapshot, m, "ungrounded");
    const units = (entry: ArmEntry | undefined) => denominator(metric, entry);
    return {
      model: m,
      grounded: g?.rates[metric] ?? null,
      ungrounded: u?.rates[metric] ?? null,
      groundedUnits: units(g),
      ungroundedUnits: units(u),
    };
  });
}

/** Pool by the metric's denominator, not by averaging model percentages or relative changes. */
export function sellChangeLabel(rates: ArmRates[]): string | null {
  function rate(arm: Arm) {
    let total = 0;
    let trades = 0;
    for (const row of rates) {
      const n = arm === "grounded" ? row.groundedUnits : row.ungroundedUnits;
      if (!n) continue;
      const value = row[arm];
      if (value == null) return null;
      total += value * n;
      trades += n;
    }
    return trades ? total / trades : null;
  }
  const change = relativeChange(rate("ungrounded"), rate("grounded"));
  return change == null ? null : `(${signed(change * 100, 0)}% relative)`;
}

export function dailySeries(snapshot: LabSnapshot, model: string | null, arm: Arm, metric: string): DailySeries | undefined {
  return snapshot.daily.series.find(
    (series) => series.metric === metric && series.arm === arm && (series.model ?? null) === model
  );
}

export type TwinSortKey = "name" | "model" | "style" | "arm" | "units" | "action_units" | "infra" | "pnl" | `rate:${string}`;

/** Stable sort; null values always sort last. */
export function sortTwins(
  twins: TwinEntry[],
  pnl: Map<string, number | null>,
  key: TwinSortKey,
  direction: "asc" | "desc"
): TwinEntry[] {
  const value = (twin: TwinEntry): string | number | null => {
    if (key.startsWith("rate:")) return twin.rates[key.slice(5)] ?? null;
    if (key === "pnl") return pnl.get(twin.name) ?? null;
    return twin[key as "name" | "model" | "style" | "arm" | "units" | "action_units" | "infra"];
  };
  const sign = direction === "asc" ? 1 : -1;
  return twins
    .map((twin, index) => ({ twin, index, v: value(twin) }))
    .sort((a, b) => {
      if (a.v == null && b.v == null) return a.index - b.index;
      if (a.v == null) return 1;
      if (b.v == null) return -1;
      const order = typeof a.v === "number" && typeof b.v === "number" ? a.v - b.v : String(a.v).localeCompare(String(b.v));
      return order === 0 ? a.index - b.index : sign * order;
    })
    .map(({ twin }) => twin);
}

/**
 * Model spend. cost_usd sums cycles with a reported or priced cost; cycles whose
 * cost is unknown are stored as NULL and left out, so the sum is a lower bound.
 */
export function costLabel(meta: LabSnapshot["meta"]): { text: string; note: string } {
  const unknown = meta.cost_unknown_cycles;
  if (unknown > 0) {
    return {
      text: `${usd(meta.cost_usd)} for priced calls; ${count(unknown)} ${unknown === 1 ? "cycle" : "cycles"} unpriced (cost excluded)`,
      note: `${usd(meta.cost_usd, 4)} is a lower bound: ${count(unknown)} ${unknown === 1 ? "cycle" : "cycles"} returned no usage, so the sum excludes their unknown costs.`,
    };
  }
  return { text: `${usd(meta.cost_usd)} for priced calls`, note: "Sum of reported or list-priced model cost for every cycle." };
}

export function isLabSnapshot(value: unknown): value is LabSnapshot {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<LabSnapshot>;
  return (
    candidate.schema === LAB_SCHEMA &&
    !!candidate.meta &&
    (candidate.per_model === undefined || (Array.isArray(candidate.per_model) && candidate.per_model.every((row) =>
      Number.isInteger(row?.shadow_rows) && row.shadow_rows >= 0 &&
      Number.isInteger(row.action_shadow_rows) && row.action_shadow_rows >= 0 &&
      row.action_shadow_rows <= row.shadow_rows
    ))) &&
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

/** Forest rows: the primary metrics first in FOREST_PRIMARY order, then the rest in snapshot order. */
export function forestOrder<T extends { metric: string }>(items: T[]): { item: T; primary: boolean }[] {
  const primary: readonly string[] = FOREST_PRIMARY;
  const first = primary.flatMap((metric) => items.filter((item) => item.metric === metric));
  const rest = items.filter((item) => !primary.includes(item.metric));
  return [...first.map((item) => ({ item, primary: true })), ...rest.map((item) => ({ item, primary: false }))];
}

/**
 * Trailing mean over the last `window` session days. Days without data are skipped; a point is
 * defined once at least half the window (rounded up) has data.
 */
export function rollingMean(values: (number | null)[], window = ROLLING_DAYS): (number | null)[] {
  if (!Number.isInteger(window) || window < 1) throw new Error("window must be a positive integer");
  const need = Math.ceil(window / 2);
  return values.map((_, index) => {
    const slice = values.slice(Math.max(0, index - window + 1), index + 1).filter((v): v is number => v != null);
    return slice.length >= need ? slice.reduce((sum, v) => sum + v, 0) / slice.length : null;
  });
}
