import assert from "node:assert/strict";
import test from "node:test";

import {
  ciPp,
  forestBound,
  isLabSnapshot,
  labApiUrl,
  labSource,
  modelLabel,
  niceMax,
  pct,
  pp,
  relativeChange,
  signedUsd,
  verdict,
  type PairedMetric,
} from "./lab.ts";

const item = (metric: string, estimate: number | null, low: number | null, high: number | null): PairedMetric => ({
  metric,
  estimate,
  ci_low: low,
  ci_high: high,
  undefined_resamples: 0,
  excludes_zero: low != null && high != null && (low > 0 || high < 0),
});

test("percent and percentage-point formatting", () => {
  assert.equal(pct(0.0413), "4.1%");
  assert.equal(pct(null), "n/a");
  assert.equal(pp(-0.0249), "\u22122.5 pp");
  assert.equal(pp(0.3041), "+30.4 pp");
  assert.equal(pp(0.0001), "0.0 pp");
  assert.equal(ciPp(-0.0424, -0.0075), "[\u22124.2, \u22120.8] pp");
  assert.equal(ciPp(null, 0.1), "CI n/a");
  assert.equal(signedUsd(-12.5), "\u2212$12.50");
  assert.equal(signedUsd(3), "+$3.00");
});

test("relative change refuses a zero base", () => {
  assert.equal(relativeChange(0, 0.1), null);
  assert.equal(relativeChange(null, 0.1), null);
  assert.ok(Math.abs((relativeChange(0.04, 0.01) ?? 0) + 0.75) < 1e-12);
});

test("model labels", () => {
  assert.equal(modelLabel("openai/gpt-4o-mini"), "gpt-4o-mini");
  assert.equal(modelLabel("mistralai/mistral-small-24b-instruct-2501"), "Mistral Small 24B");
  assert.equal(modelLabel(null), "All pairs");
});

test("verdict: an interval that includes 0 is never called an effect", () => {
  assert.equal(verdict(item("validity", 0.005, -0.03, 0.04)).tone, "unclear");
  assert.equal(verdict(item("action_state_hallucination", -0.025, -0.042, -0.008)).tone, "better");
  assert.equal(verdict(item("action_state_hallucination", 0.025, 0.008, 0.042)).tone, "worse");
  assert.equal(verdict(item("validity", -0.17, -0.21, -0.13)).tone, "worse");
  assert.equal(verdict(item("hold_rate", 0.3, 0.25, 0.35)).tone, "changed");
  assert.equal(verdict(item("hold_rate", null, null, null)).tone, "unclear");
  assert.equal(verdict(undefined).text, "not defined");
});

test("axis bounds", () => {
  const scopes = [{ scope: "all", model: null, days: 30, ci_meaningful: true, metrics: [item("x", -0.17, -0.21, 0.13)] }];
  assert.ok(Math.abs(forestBound(scopes) - 0.25) < 1e-12);
  assert.equal(forestBound([]), 0.05);
  assert.equal(niceMax([0.03, null]), 0.04);
  assert.equal(niceMax([0.11]), 0.15);
  assert.equal(niceMax([0.62]), 0.8);
  assert.equal(niceMax([0.95]), 1);
  assert.equal(niceMax([null]), 0.1);
});

test("data source switch and API URL", () => {
  assert.equal(labSource(undefined), "static");
  assert.equal(labSource(" API "), "api");
  assert.equal(labSource("static"), "static");
  assert.equal(labApiUrl("http://127.0.0.1:8000/"), "http://127.0.0.1:8000/api/league/lab/eval-v3/snapshot");
  assert.equal(labApiUrl("http://x", "a b"), "http://x/api/league/lab/a%20b/snapshot");
});

test("snapshot shape guard rejects other documents", () => {
  assert.equal(isLabSnapshot(null), false);
  assert.equal(isLabSnapshot({ schema: "other" }), false);
  assert.equal(isLabSnapshot({ schema: "lab-snapshot-v1", meta: {}, paired: [], per_twin: [], caveats: [] }), true);
});
