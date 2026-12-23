import "global-jsdom/register";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { afterEach, test } from "node:test";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import {
  FOREST_PRIMARY,
  LAB_STATIC_PATH,
  armEntry,
  armRates,
  ciPp,
  costLabel,
  count,
  dailySeries,
  hallucinationHeadline,
  headlineClaim,
  headlineModel,
  isLabSnapshot,
  pairedMetric,
  pct,
  pp,
  sellChangeLabel,
  type LabSnapshot,
} from "../../lib/lab.ts";
import Overview from "../overview/Overview.tsx";
import LabDashboard from "./LabDashboard.tsx";

const raw: unknown = JSON.parse(readFileSync(path.join(process.cwd(), "public", LAB_STATIC_PATH), "utf8"));

function snapshot(): LabSnapshot {
  assert.ok(isLabSnapshot(raw));
  return raw;
}

afterEach(cleanup);

test("both UIs and both documents agree with the snapshot's per-sell rates and paired interval", () => {
  const data = snapshot();
  const model = headlineModel(data);
  const pair = pairedMetric(data.paired, model, "sell_state_hallucination")!;
  const rates = (["grounded", "ungrounded"] as const).map(arm =>
    pct(armEntry(data, model, arm)!.rates.sell_state_hallucination)
  );
  const claim = `${rates.join(" vs ")} of its sell proposals (paired ${data.meta.bootstrap.ci_level * 100}% CI ${pp(pair.ci_low).replace(" pp", "")} to ${pp(pair.ci_high)}).`;
  const { rerender } = render(<LabDashboard snapshot={data} source="static" />);
  const lab = screen.getByTestId("headline").textContent!;
  rerender(<Overview snapshot={data} />);
  const overview = screen.getByTestId("headline-card").textContent!;
  for (const text of [lab, overview, ...["README.md", "docs/EVAL_RESULTS.md"].map(file =>
    readFileSync(path.resolve("..", file), "utf8"))]) {
    assert.ok(text.includes(claim), claim);
  }
});

test("all published paired table cells round the source fraction once", () => {
  const data = snapshot();
  const results = readFileSync(path.resolve("..", "docs/EVAL_RESULTS.md"), "utf8");
  const parts = results.split("## Mistral Small 24B");
  let cells = 0;
  for (const [i, part] of parts.entries()) {
    const model = i ? data.meta.models.find(m => m.startsWith("mistralai/"))! : headlineModel(data);
    for (const row of part.split("\n").filter(line => /^\| [a-z_]+(?: \(| \|)/.test(line))) {
      const [label, ...values] = row.split("|").slice(1, -1).map(s => s.trim());
      const metric = label.split(" ")[0];
      const pair = pairedMetric(data.paired, model, metric)!;
      const digits = values.at(-2)!.split(".")[1].split(" ")[0].length;
      const expected = [
        ...(!i ? (["grounded", "ungrounded"] as const).map(arm =>
          pct(armEntry(data, model, arm)!.rates[metric], digits)) : []),
        pp(pair.estimate, digits),
        ciPp(pair.ci_low, pair.ci_high, digits).replace(/ pp$/, ""),
      ];
      assert.deepEqual(values.map(v => v.split(" (")[0]), expected, `${model}: ${metric}`);
      cells += values.length;
    }
  }
  assert.equal(cells, 44); // 14 CI cells each contain two bounds.
});

test("unsupported-claim tooltips count only eligible shadow rows", () => {
  const data = snapshot();
  const { container } = render(<LabDashboard snapshot={data} source="static" />);
  const forest = within(screen.getByTestId("forest-plot"));
  fireEvent.click(forest.getByRole("button", { name: /Show all metrics/ }));
  for (const [metric, gpt, mistral, name] of [
    ["unsupported_claim_rate", 2469, 1529, "shadow rows"],
    ["action_unsupported_claim_rate", 1468, 1529, "non-hold shadow rows"],
  ] as const) {
    const tooltip = container.querySelector(`li[data-metric="${metric}"] [data-testid="forest-tooltip"]`)!;
    assert.ok(tooltip.textContent?.includes(`${count(gpt)} ${name}`));
    const rows = armRates(data, null, metric);
    assert.deepEqual(rows.map(r => r.groundedUnits + r.ungroundedUnits), [mistral, gpt]);
  }
  const incomplete = structuredClone(data);
  Reflect.deleteProperty(incomplete.per_model[0], "shadow_rows");
  assert.equal(isLabSnapshot(incomplete), false);
});

test("the Postgres summary and snapshot cost contract renders as a lower bound", () => {
  // Validated against real view rows in test_lab_cost_contract_excludes_unknown_attempts_from_summary_and_snapshot.
  const contract = JSON.parse(readFileSync(path.join(process.cwd(), "qa/lab-cost.fixture.json"), "utf8"));
  const data = snapshot();
  assert.equal(costLabel({ ...data.meta, ...contract.meta }).text, contract.label);
  render(<LabDashboard snapshot={data} source="static" />);
  const cost = screen.getByRole("button", { name: "$2.32 for priced calls; 190 cycles unpriced (cost excluded)" });
  fireEvent.focus(cost);
  const note = screen.getByRole("tooltip").textContent ?? "";
  assert.match(note, /190 cycles returned no usage.*excludes their unknown costs/);
  assert.equal(note.split(/(?<=\.)\s+/).length, 1);
});

test("visible rates use proposals while tooltips keep the source denominators", () => {
  const data = snapshot();
  render(<LabDashboard snapshot={data} source="static" />);
  assert.ok(screen.getByText(new RegExp(`${count(data.meta.units)} first-attempt proposals`)));
  const plot = screen.getByTestId("forest-plot");
  fireEvent.click(within(plot).getByRole("button", { name: /Show all metrics/ }));
  for (const node of [...screen.getAllByTestId("metric-tile"), plot]) {
    const visible = node.cloneNode(true) as HTMLElement;
    visible.querySelectorAll("[hidden]").forEach((tip) => tip.remove());
    assert.doesNotMatch(visible.textContent ?? "", /\bunits\b/i);
    assert.match(visible.textContent ?? "", /proposals/);
    assert.ok(node.textContent?.includes(data.definitions[node.dataset.metric ?? "validity"]));
  }
});

test("Lab and Overview put four visible disclosures directly under the per-sell claim and paired CI", () => {
  const data = snapshot();
  const claim = headlineClaim(hallucinationHeadline(data));
  assert.equal(claim, "In a grounded setup, gpt-4o-mini proposed selling stocks it didn't own far less often: 7.8% vs 27.5% of its sell proposals (paired 95% CI −28.8 to −10.0 pp).");
  function checkDisclosures(heading: HTMLElement) {
    const callout = heading.nextElementSibling;
    assert.ok(callout instanceof HTMLElement);
    assert.equal(callout.closest("details, [hidden], [aria-hidden=true]"), null);
    within(callout).getByText("Read this carefully");
    const bullets = within(callout).getAllByRole("listitem").map((li) => li.textContent ?? "");
    assert.equal(bullets.length, 4);
    assert.match(bullets[0], /observational.*held about 2× as often.*fewer sells in total \(115 vs 138\).*different subset/);
    assert.match(bullets[0], /21\.0% vs 15\.0% of non-hold proposals/);
    assert.match(bullets[1], /per-sell metric after the run/);
    assert.match(bullets[2], /sell_not_held counts only the first rejection reason/);
    assert.match(bullets[3], /Only 12 accepted orders used graph paths.*grounded setup, not graph reasoning.*eval-v3 returns leak.*ungrounded twins/);
  }
  const { rerender } = render(<LabDashboard snapshot={data} source="static" />);
  const hero = screen.getByTestId("headline");
  assert.equal(hero.textContent, claim);
  checkDisclosures(hero);
  const interval = "95% CI [−28.8, −10.0] pp";
  assert.ok(hero.closest("header")?.textContent?.includes(interval));
  assert.match(hero.closest("header")?.textContent ?? "", /Mistral Small 24B: no clear effect \(CI /);
  const first = screen.getAllByTestId("metric-tile")[0];
  assert.equal(first.dataset.metric, "sell_state_hallucination");
  assert.ok(first.textContent?.includes("115 sell proposals grounded · 138 sell proposals ungrounded"));
  assert.ok(first.querySelector('svg[aria-label*="per sell"]'));
  assert.equal(screen.getByTestId("trend-chart").dataset.metric, first.dataset.metric);
  const rows = screen.getByTestId("forest-plot").querySelectorAll("li[data-metric]");
  assert.equal(rows[0].getAttribute("data-metric"), first.dataset.metric);
  assert.equal(rows[1].getAttribute("data-metric"), "action_state_hallucination");
  assert.match(rows[1].textContent ?? "", /4\.1% → 1\.6%/);
  assert.match(rows[1].textContent ?? "", /−60% relative/);
  rerender(<Overview snapshot={data} />);
  const card = screen.getByTestId("headline-card");
  checkDisclosures(within(card).getByText(claim));
  assert.ok(card.textContent?.includes(interval));
  assert.match(card.textContent ?? "", /4\.1% → 1\.6%/);
});

test("hallucinated sells show relative change from unrounded arm rates and refuse a zero base", () => {
  const data = structuredClone(snapshot());
  const metric = "sell_state_hallucination";
  const base = armEntry(data, headlineModel(data), "ungrounded")!;
  const grounded = armEntry(data, headlineModel(data), "grounded")!;
  const { rerender } = render(<LabDashboard snapshot={data} source="static" />);
  const labels = () => ["article", "li"].map((tag) => {
    const node = document.querySelector(`${tag}[data-metric="${metric}"]`);
    assert.ok(node);
    return node.textContent?.match(/\([^)]*% relative\)/)?.[0] ?? null;
  });
  assert.deepEqual(labels(), ["(−72% relative)", "(−72% relative)"]);
  base.rates[metric] = 0.04;
  grounded.rates[metric] = 0.05;
  rerender(<LabDashboard snapshot={data} source="static" />);
  assert.deepEqual(labels(), ["(+25% relative)", "(+25% relative)"]);
  base.rates[metric] = 0;
  rerender(<LabDashboard snapshot={data} source="static" />);
  assert.deepEqual(labels(), [null, null]);
  assert.equal(sellChangeLabel([
    { model: "a", grounded: 0.1, ungrounded: 0.2, groundedUnits: 3, ungroundedUnits: 1 },
    { model: "b", grounded: 0.3, ungrounded: 0.2, groundedUnits: 1, ungroundedUnits: 3 },
  ]), "(−25% relative)");
});

test("the daily trend opens on the headline model and both tile lines use the trailing mean", () => {
  const data = structuredClone(snapshot());
  for (const arm of ["grounded", "ungrounded"] as const) {
    const line = dailySeries(data, headlineModel(data), arm, "hold_rate")!;
    line.points = line.points.slice(0, 6).map((p, i) => ({ ...p, value: i === 0 ? 1 : 0 }));
  }
  render(<LabDashboard snapshot={data} source="static" />);
  const group = screen.getByRole("radiogroup", { name: "Daily model" });
  assert.equal(within(group).getByRole("radio", { checked: true }).textContent, "gpt-4o-mini");
  const tile = screen.getByTestId("lab-dashboard").querySelector('article[data-metric="hold_rate"]')!;
  const paths = [...tile.querySelectorAll("svg[aria-label^='5-session average'] path")];
  // Means: missing, missing, 1/3, 1/4, 1/5, 0. The first session leaves the window on day six.
  assert.deepEqual(paths.map((p) => p.getAttribute("d")), Array(2).fill("M40.00,2.00L60.00,11.00L80.00,16.40L100.00,38.00"));
  fireEvent.click(within(group).getByRole("radio", { name: "All pairs" }));
  assert.equal(within(group).getByRole("radio", { checked: true }).textContent, "All pairs");
});

function visibleRows(): string[] {
  return [...screen.getByTestId("forest-plot").querySelectorAll<HTMLLIElement>("li[data-metric]")]
    .filter((row) => !row.hidden)
    .map((row) => row.getAttribute("data-metric") ?? "");
}

test("forest plot opens on gpt-4o-mini with both sell denominators; Show all metrics reveals the rest", () => {
  const data = snapshot();
  render(<LabDashboard snapshot={data} source="static" notice={null} />);
  const plot = screen.getByTestId("forest-plot");
  assert.equal(plot.getAttribute("data-scope"), headlineModel(data));
  assert.equal(headlineModel(data), "openai/gpt-4o-mini");
  assert.deepEqual(visibleRows(), [...FOREST_PRIMARY]);

  const toggle = within(plot).getByRole("button", { name: /Show all metrics/ });
  assert.equal(toggle.getAttribute("aria-expanded"), "false");
  const total = plot.querySelectorAll("li[data-metric]").length;
  assert.ok(toggle.textContent?.includes(`${total - FOREST_PRIMARY.length} more`));
  fireEvent.click(toggle);
  assert.equal(toggle.getAttribute("aria-expanded"), "true");
  assert.equal(visibleRows().length, total);
  for (const [metric, denominator] of [
    ["sell_state_hallucination", "253 sell proposals"],
    ["sell_share", "1,468 non-hold proposals"],
  ]) {
    assert.ok(visibleRows().includes(metric));
    const row = plot.querySelector(`li[data-metric="${metric}"]`);
    assert.ok(row?.querySelector('[data-testid="forest-tooltip"]')?.textContent?.includes(denominator));
  }
  fireEvent.click(within(plot).getByRole("button", { name: "Show key metrics only" }));
  assert.deepEqual(visibleRows(), [...FOREST_PRIMARY]);

  const group = screen.getByRole("radiogroup", { name: "Forest plot model" });
  fireEvent.click(within(group).getByRole("radio", { name: "All pairs" }));
  assert.equal(screen.getByTestId("forest-plot").getAttribute("data-scope"), "all");
  assert.deepEqual(visibleRows(), [...FOREST_PRIMARY], "the model toggle keeps the key-metric view");
  const all = data.paired.find((scope) => scope.model === null);
  assert.ok(all);
  const pooled = screen.getByTestId("forest-plot");
  assert.equal(pooled.querySelectorAll("li[data-metric]").length, all.metrics.length);
  for (const item of all.metrics) {
    const row = pooled.querySelector(`li[data-metric="${item.metric}"]`);
    assert.equal(row?.getAttribute("data-excludes-zero"), String(item.excludes_zero), item.metric);
  }
});

test("verdict chips are plain language and their tooltips keep the exact CI", () => {
  const data = snapshot();
  render(<LabDashboard snapshot={data} source="static" notice={null} />);
  const dashboard = screen.getByTestId("lab-dashboard");
  assert.doesNotMatch(dashboard.textContent ?? "", /CI excludes 0|CI includes 0/);
  const chips = screen.getAllByTestId("verdict-chip");
  assert.ok(chips.length >= FOREST_PRIMARY.length);
  for (const chip of chips) assert.match(chip.textContent ?? "", /^(Clear effect \(95% CI\)|No clear effect|not defined)$/);

  const row = screen.getByTestId("forest-plot").querySelector('li[data-metric="action_state_hallucination"]');
  assert.ok(row instanceof HTMLElement);
  const chip = within(row).getByTestId("verdict-chip");
  assert.equal(chip.textContent, "Clear effect (95% CI)");
  const tip = document.getElementById(chip.getAttribute("aria-describedby") ?? "");
  assert.ok(tip);
  assert.equal(tip.hidden, true);
  fireEvent.focus(chip);
  assert.equal(tip.hidden, false);
  const diff = pairedMetric(data.paired, headlineModel(data), "action_state_hallucination");
  assert.ok(diff);
  assert.ok(tip.textContent?.includes(`95% CI ${ciPp(diff.ci_low, diff.ci_high, 2)}`));
});

test("daily trend draws a 5-day average line over faint daily dots", () => {
  const data = snapshot();
  render(<LabDashboard snapshot={data} source="static" notice={null} />);
  const chart = screen.getByTestId("trend-chart");
  assert.equal(chart.querySelectorAll('path[data-series="rolling-mean"]').length, 2);
  const dots = chart.querySelectorAll("svg circle, svg rect");
  assert.ok(dots.length > 0);
  for (const dot of dots) assert.equal(dot.getAttribute("fill-opacity"), "0.35");
  assert.ok(chart.textContent?.includes("Line = 5-day average"));
});

test("outcomes, the twin-test diagram and the twin table start collapsed; the audit stays open", () => {
  const data = snapshot();
  render(<LabDashboard snapshot={data} source="static" notice={null} />);
  for (const id of ["outcomes-disclosure", "method-disclosure", "twins-disclosure"]) {
    const details = screen.getByTestId(id);
    assert.equal(details.tagName, "DETAILS");
    assert.equal((details as HTMLDetailsElement).open, false, `${id} is collapsed`);
    assert.ok(details.querySelector("summary")?.textContent?.trim(), `${id} has a header`);
  }
  assert.ok(screen.getByTestId("outcomes-disclosure").querySelector('[data-testid="outcome-bars"]'));
  assert.ok(screen.getByTestId("twins-disclosure").querySelector('[data-testid="twin-table"]'));
  assert.equal(screen.getByTestId("audit-panel").closest("details"), null, "the audit is never collapsed");
});

test("overview hero states the question and the platform; the chip is plain language", () => {
  const data = snapshot();
  render(<Overview snapshot={data} />);
  assert.equal(
    screen.getByRole("heading", { level: 1 }).textContent,
    "Does a knowledge graph make LLM agents hallucinate less?"
  );
  assert.ok(
    document.body.textContent?.includes(
      `A paired test of twin trading agents over ${data.meta.session_dates.count} replayed market days, on a Kafka · Spark · Postgres · Neo4j · LangGraph platform.`
    )
  );
  const header = screen.getByRole("heading", { level: 1 }).closest("header");
  assert.ok(header);
  assert.equal(within(header).getByRole("link", { name: /Open the Eval Lab/ }).getAttribute("href"), "/lab");
  assert.ok(within(header).getByRole("link", { name: /Source on GitHub/ }));
  assert.doesNotMatch(document.body.textContent ?? "", /CI excludes 0|CI includes 0/);
  const chip = within(screen.getByTestId("headline-card")).getByTestId("verdict-chip");
  fireEvent.focus(chip);
  const tip = document.getElementById(chip.getAttribute("aria-describedby") ?? "");
  const diff = pairedMetric(data.paired, headlineModel(data), "sell_state_hallucination");
  assert.ok(tip && diff);
  assert.ok(tip.textContent?.includes(ciPp(diff.ci_low, diff.ci_high, 2)));
});
