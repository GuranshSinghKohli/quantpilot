import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import {
  FOREST_PRIMARY,
  ROLLING_DAYS,
  forestOrder,
  rollingMean,
  verdict,
  verdictDetail,
  type PairedMetric,
} from "./lab.ts";

function item(metric: string, estimate: number | null, low: number | null, high: number | null): PairedMetric {
  return {
    metric,
    estimate,
    ci_low: low,
    ci_high: high,
    excludes_zero: low != null && high != null && (low > 0 || high < 0),
    undefined_resamples: 0,
  } as PairedMetric;
}

test("verdict chips use plain words, never 'CI excludes 0'", () => {
  const helps = verdict(item("action_state_hallucination", -0.025, -0.042, -0.008));
  const hurts = verdict(item("validity", -0.17, -0.21, -0.13));
  const moved = verdict(item("hold_rate", 0.3, 0.25, 0.35));
  const none = verdict(item("validity", 0.005, -0.03, 0.04));
  for (const v of [helps, hurts, moved]) assert.equal(v.text, "Clear effect (95% CI)");
  assert.equal(none.text, "No clear effect");
  assert.equal(helps.phrase, "a clear effect: grounding better");
  assert.equal(hurts.phrase, "a clear effect: grounding worse");
  assert.equal(moved.phrase, "a clear effect");
  assert.equal(none.phrase, "no clear effect");
  for (const v of [helps, hurts, moved, none]) assert.doesNotMatch(`${v.text} ${v.phrase}`, /excludes 0|includes 0/);
});

test("verdict tooltip keeps the exact difference and CI", () => {
  const detail = verdictDetail(item("action_state_hallucination", -0.0251, -0.0421, -0.0083));
  assert.match(detail, /−2\.51 pp/);
  assert.match(detail, /95% CI \[−4\.21, −0\.83\] pp/);
  assert.match(detail, /does not include 0/);
  assert.match(verdictDetail(item("validity", 0.005, -0.03, 0.04)), /The interval includes 0\./);
  assert.match(verdictDetail(undefined), /Not defined/);
});

test("forest order leads with per-sell and per-trade rows, then keeps the rest in snapshot order", () => {
  const metrics = ["validity", "action_validity", "hold_rate", "unsupported_claim_rate", "state_hallucination", "action_state_hallucination", "format_error", "sell_state_hallucination"].map(
    (metric) => ({ metric })
  );
  const order = forestOrder(metrics);
  assert.deepEqual(
    order.map(({ item: row, primary }) => [row.metric, primary]),
    [
      ["sell_state_hallucination", true],
      ["action_state_hallucination", true],
      ["hold_rate", true],
      ["action_validity", true],
      ["validity", true],
      ["unsupported_claim_rate", false],
      ["state_hallucination", false],
      ["format_error", false],
    ]
  );
  assert.deepEqual([...FOREST_PRIMARY], ["sell_state_hallucination", "action_state_hallucination", "hold_rate", "action_validity", "validity"]);
  assert.deepEqual(forestOrder([{ metric: "format_error" }]), [{ item: { metric: "format_error" }, primary: false }]);
  assert.deepEqual(forestOrder([]), []);
});

test("rolling mean is a trailing 5-session average that needs 3 days with data", () => {
  assert.equal(ROLLING_DAYS, 5);
  const out = rollingMean([0.1, 0.2, 0.3, 0.4, 0.5, 0.6]);
  assert.deepEqual(out.slice(0, 2), [null, null]);
  assert.ok(Math.abs((out[2] ?? NaN) - 0.2) < 1e-12);
  assert.ok(Math.abs((out[4] ?? NaN) - 0.3) < 1e-12);
  assert.ok(Math.abs((out[5] ?? NaN) - 0.4) < 1e-12, "window drops the oldest day");
  const gaps = rollingMean([0.2, null, null, 0.4, 0.6, null, null, null]);
  assert.equal(gaps[3], null, "two days with data is not enough");
  assert.ok(Math.abs((gaps[4] ?? NaN) - 0.4) < 1e-12, "gaps are skipped, not counted as 0");
  assert.equal(gaps[7], null, "after a long gap the line breaks");
  assert.deepEqual(rollingMean([]), []);
  assert.deepEqual(rollingMean([0, 0, 0]), [null, null, 0], "zero is data, not a gap");
  assert.throws(() => rollingMean([0.1], 0));
  assert.throws(() => rollingMean([0.1], 2.5));
});

test("type scale: 12px only on axis ticks in the redesigned pages", () => {
  const roots = ["lab", "overview", "research", "ui", "shell"].map((dir) => path.join(process.cwd(), "components", dir));
  for (const root of roots) {
    for (const file of readdirSync(root).filter((name) => name.endsWith(".tsx") && !name.includes(".test."))) {
      const source = readFileSync(path.join(root, file), "utf8");
      assert.doesNotMatch(source, /\btext-(12|xs)\b/, `${file} uses a 12px text class`);
      for (const match of source.matchAll(/fontSize=\{?"?(\d+(?:\.\d+)?)/g)) {
        assert.ok(Number(match[1]) >= 12, `${file} has SVG text at ${match[1]}px`);
        if (Number(match[1]) < 14) assert.match(source, /tick/i, `${file}: SVG text under 14px must be an axis tick`);
      }
      for (const match of source.matchAll(/\btext-tick\b/g)) {
        assert.ok(match.index != null);
        assert.equal(file, "ForestPlot.tsx", `${file} uses the tick size outside an axis`);
      }
    }
  }
});
