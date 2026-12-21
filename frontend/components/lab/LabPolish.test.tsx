import "global-jsdom/register";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { afterEach, test } from "node:test";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import {
  FOREST_PRIMARY,
  LAB_STATIC_PATH,
  ciPp,
  headlineModel,
  isLabSnapshot,
  pairedMetric,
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

function visibleRows(): string[] {
  return [...screen.getByTestId("forest-plot").querySelectorAll<HTMLLIElement>("li[data-metric]")]
    .filter((row) => !row.hidden)
    .map((row) => row.getAttribute("data-metric") ?? "");
}

test("forest plot opens on gpt-4o-mini with the four key rows; Show all metrics reveals the rest", () => {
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
  fireEvent.click(within(plot).getByRole("button", { name: "Show key metrics only" }));
  assert.deepEqual(visibleRows(), [...FOREST_PRIMARY]);

  const group = screen.getByRole("radiogroup", { name: "Forest plot model" });
  fireEvent.click(within(group).getByRole("radio", { name: "All pairs" }));
  assert.equal(screen.getByTestId("forest-plot").getAttribute("data-scope"), "all");
  assert.deepEqual(visibleRows(), [...FOREST_PRIMARY], "the model toggle keeps the key-metric view");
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
  const diff = pairedMetric(data.paired, headlineModel(data), "action_state_hallucination");
  assert.ok(tip && diff);
  assert.ok(tip.textContent?.includes(ciPp(diff.ci_low, diff.ci_high, 2)));
});
