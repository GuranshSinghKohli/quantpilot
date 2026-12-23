import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import {
  EVAL_RESULTS_URL,
  LAB_STATIC_PATH,
  TILE_METRICS,
  armEntry,
  ciPp,
  headlineModel,
  isLabSnapshot,
  metricLabel,
  pairedMetric,
  pct,
  pp,
  signedUsd,
  type LabSnapshot,
} from "../../lib/lab.ts";
import LabDashboard from "./LabDashboard.tsx";

const file = path.join(process.cwd(), "public", LAB_STATIC_PATH);
const raw: unknown = JSON.parse(readFileSync(file, "utf8"));

function snapshot(): LabSnapshot {
  assert.ok(isLabSnapshot(raw), `${LAB_STATIC_PATH} is not a lab-snapshot-v1 document`);
  return raw;
}

function render(source: "static" | "api" = "static", notice: string | null = null): string {
  return renderToStaticMarkup(<LabDashboard snapshot={snapshot()} source={source} notice={notice} />);
}

function decode(html: string): string {
  return html
    .replace(/<[^>]+>/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/&#x27;|&#39;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/\s+/g, " ");
}

function count(html: string, needle: string): number {
  return html.split(needle).length - 1;
}

test("the committed snapshot renders every section", () => {
  const html = render();
  for (const id of [
    "lab-dashboard",
    "headline",
    "forest-plot",
    "trend-chart",
    "outcome-bars",
    "audit-panel",
    "twin-table",
  ]) {
    assert.ok(html.includes(`data-testid="${id}"`), `missing ${id}`);
  }
  assert.equal(count(html, 'data-testid="metric-tile"'), TILE_METRICS.length);
  assert.ok(html.includes('data-source="static"'));
});

test("headline and tiles print the headline model's numbers from the JSON", () => {
  const data = snapshot();
  const text = decode(render());
  const model = headlineModel(data);
  const grounded = armEntry(data, model, "grounded");
  const ungrounded = armEntry(data, model, "ungrounded");
  assert.ok(grounded && ungrounded);

  for (const metric of TILE_METRICS) {
    const diff = pairedMetric(data.paired, model, metric);
    assert.ok(diff, `no paired ${metric}`);
    assert.ok(text.includes(metricLabel(metric)), metric);
    assert.ok(text.includes(pct(grounded.rates[metric])), `${metric} grounded`);
    assert.ok(text.includes(pct(ungrounded.rates[metric])), `${metric} ungrounded`);
    assert.ok(text.includes(pp(diff.estimate)), `${metric} pp`);
    assert.ok(text.includes(ciPp(diff.ci_low, diff.ci_high)), `${metric} CI`);
  }
});

test("forest plot has one row per paired metric and marks CIs that exclude 0", () => {
  const data = snapshot();
  const html = render();
  const selected = data.paired.find((scope) => scope.model === headlineModel(data));
  assert.ok(selected);
  const rows = html.match(/data-metric="[^"]+" data-excludes-zero="(true|false)"/g) ?? [];
  assert.equal(rows.length, selected.metrics.length);
  assert.equal(rows.length, data.paired_metrics.length);
  for (const item of selected.metrics) {
    assert.ok(rows.includes(`data-metric="${item.metric}" data-excludes-zero="${item.excludes_zero}"`));
  }
  const marked = rows.filter((row) => row.endsWith('"true"')).length;
  assert.equal(marked, selected.metrics.filter((item) => item.excludes_zero).length);
  assert.ok(marked > 0, "eval-v3 has at least one CI that excludes 0");
});

test("P&L is descriptive and never in the headline", () => {
  const data = snapshot();
  const html = render();
  const text = decode(html);
  assert.ok(text.includes("descriptive, no CI"));
  assert.equal(data.pnl.ci, null);
  const twin = data.pnl.twins.find((item) => item.pnl != null);
  assert.ok(twin);
  assert.ok(text.includes(signedUsd(twin.pnl)));
  const headline = html.match(/data-testid="headline">([\s\S]*?)<\/p>/);
  assert.ok(headline);
  assert.ok(!headline[1].includes("$"), "no dollar figure in the headline");
});

test("caveats, audit note and the EVAL_RESULTS link come from the JSON", () => {
  const data = snapshot();
  const html = render();
  const text = decode(html);
  for (const caveat of data.caveats) {
    assert.ok(text.includes(caveat), caveat.slice(0, 40));
  }
  assert.ok(text.includes(data.audit.note));
  assert.ok(html.includes(`href="${EVAL_RESULTS_URL}"`));
  assert.ok(text.includes(data.meta.data_version));
});

test("an API fallback notice is shown, not hidden", () => {
  const text = decode(render("static", "The lab API could not be read (HTTP 503). Showing the committed snapshot."));
  assert.ok(text.includes("HTTP 503"));
  assert.ok(render("api").includes('data-source="api"'));
});
