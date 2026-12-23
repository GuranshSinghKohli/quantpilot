import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import {
  LAB_STATIC_PATH,
  armEntry,
  armRates,
  costLabel,
  dailySeries,
  hallucinationHeadline,
  headlineClaim,
  headlineModel,
  isLabSnapshot,
  modelFindings,
  pairedMetric,
  sortTwins,
  type LabSnapshot,
  type TwinEntry,
} from "./lab.ts";

const raw: unknown = JSON.parse(readFileSync(path.join(process.cwd(), "public", LAB_STATIC_PATH), "utf8"));

function snapshot(): LabSnapshot {
  assert.ok(isLabSnapshot(raw));
  return structuredClone(raw);
}

test("hallucination headline reads the headline model's rates and paired CI from the JSON", () => {
  const data = snapshot();
  const h = hallucinationHeadline(data);
  const model = headlineModel(data);
  assert.equal(h.model, model);
  assert.equal(h.from, armEntry(data, model, "ungrounded")?.rates.action_state_hallucination);
  assert.equal(h.to, armEntry(data, model, "grounded")?.rates.action_state_hallucination);
  assert.equal(h.diff, pairedMetric(data.paired, model, "action_state_hallucination"));
  assert.ok(h.from != null && h.to != null);
  assert.equal(h.relative, (h.to - h.from) / h.from);
});

test("the claim says 'cut' only when the CI excludes 0 and the estimate is negative", () => {
  const data = snapshot();
  const h = hallucinationHeadline(data);
  assert.match(headlineClaim({ ...h, cut: true, relative: -0.6 }), /^Grounding cut .+'s hallucinated sells ~60/);
  assert.match(headlineClaim({ ...h, cut: false }), /no clear effect/);
  const diff = pairedMetric(data.paired, h.model, "action_state_hallucination");
  assert.ok(diff);
  diff.excludes_zero = false;
  assert.equal(hallucinationHeadline(data).cut, false);
  diff.excludes_zero = true;
  diff.estimate = 0.02;
  assert.equal(hallucinationHeadline(data).cut, false, "a CI above 0 is never a cut");
});

test("headline survives a zero ungrounded rate without inventing a percentage", () => {
  const data = snapshot();
  const h = hallucinationHeadline(data);
  const ungrounded = armEntry(data, h.model, "ungrounded");
  assert.ok(ungrounded);
  ungrounded.rates.action_state_hallucination = 0;
  const next = hallucinationHeadline(data);
  assert.equal(next.relative, null);
  assert.doesNotMatch(headlineClaim(next), /~/);
  assert.doesNotMatch(headlineClaim({ ...next, cut: true }), /~|no clear effect/);
  assert.match(headlineClaim({ ...next, cut: false }), /no clear effect/);
});

test("model findings never call an interval through 0 an effect", () => {
  const data = snapshot();
  for (const finding of modelFindings(data, "action_state_hallucination")) {
    if (finding.item && !finding.item.excludes_zero) assert.match(finding.text, /no clear effect/);
  }
});

test("arm rates use trades for action metrics and units otherwise", () => {
  const data = snapshot();
  const [model] = data.meta.models;
  const g = armEntry(data, model, "grounded");
  assert.ok(g);
  const [action] = armRates(data, model, "action_validity");
  assert.equal(action.groundedUnits, g.action_units);
  const [other] = armRates(data, model, "hold_rate");
  assert.equal(other.groundedUnits, g.units);
  assert.equal(armRates(data, null, "hold_rate").length, data.meta.models.length);
});

test("daily series lookup separates pooled and per-model series", () => {
  const data = snapshot();
  const metric = data.daily.metrics[0];
  const pooled = dailySeries(data, null, "grounded", metric);
  assert.ok(pooled);
  assert.equal(pooled.model ?? null, null);
  const perModel = dailySeries(data, data.meta.models[0], "grounded", metric);
  assert.ok(perModel);
  assert.equal(perModel.model, data.meta.models[0]);
  assert.equal(dailySeries(data, null, "grounded", "no_such_metric"), undefined);
});

test("twin sort is stable and keeps nulls last in both directions", () => {
  const twin = (name: string, units: number, rate: number | null): TwinEntry =>
    ({ name, model: "m", style: "s", arm: "grounded", units, action_units: 0, infra: 0, rates: { hold_rate: rate } }) as unknown as TwinEntry;
  const twins = [twin("a", 2, null), twin("b", 1, 0.5), twin("c", 2, 0.1), twin("d", 3, null)];
  const none = new Map<string, number | null>();
  assert.deepEqual(sortTwins(twins, none, "units", "desc").map((t) => t.name), ["d", "a", "c", "b"]);
  assert.deepEqual(sortTwins(twins, none, "units", "asc").map((t) => t.name), ["b", "a", "c", "d"]);
  assert.deepEqual(sortTwins(twins, none, "rate:hold_rate", "asc").map((t) => t.name), ["c", "b", "a", "d"]);
  assert.deepEqual(sortTwins(twins, none, "rate:hold_rate", "desc").map((t) => t.name), ["b", "c", "a", "d"]);
  const pnl = new Map<string, number | null>([["a", -1], ["b", null], ["c", 4]]);
  assert.deepEqual(sortTwins(twins, pnl, "pnl", "desc").map((t) => t.name), ["c", "a", "b", "d"]);
  assert.deepEqual(twins.map((t) => t.name), ["a", "b", "c", "d"], "input is not mutated");
});

test("cost label is a lower bound when any cycle cost is unknown", () => {
  const data = snapshot();
  const meta = { ...data.meta, cost_usd: 2.3215, cost_unknown_cycles: 190 };
  const label = costLabel(meta);
  assert.equal(label.text, "$2.32 for priced calls; 190 cycles unpriced (cost excluded)");
  assert.match(label.note, /190 cycles returned no usage/);
  assert.match(label.note, /lower bound/);
  assert.doesNotMatch(label.text, /≤/);
  const exact = costLabel({ ...meta, cost_unknown_cycles: 0 });
  assert.equal(exact.text, "$2.32 for priced calls");
  assert.doesNotMatch(exact.note, /lower bound/);
});
