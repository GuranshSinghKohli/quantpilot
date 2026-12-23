import "global-jsdom/register";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { afterEach, test } from "node:test";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import {
  LAB_STATIC_PATH,
  costLabel,
  forestOrder,
  headlineModel,
  isLabSnapshot,
  metricLabel,
  modelLabel,
  pp,
  sortTwins,
  type LabSnapshot,
} from "../../lib/lab.ts";
import LabDashboard from "./LabDashboard.tsx";
import LabView from "./LabView.tsx";

const raw: unknown = JSON.parse(readFileSync(path.join(process.cwd(), "public", LAB_STATIC_PATH), "utf8"));

function snapshot(): LabSnapshot {
  assert.ok(isLabSnapshot(raw));
  return raw;
}

afterEach(cleanup);

function tooltipOf(trigger: HTMLElement): HTMLElement {
  const id = trigger.getAttribute("aria-describedby");
  assert.ok(id, "trigger is described by its tooltip");
  const tip = document.getElementById(id);
  assert.ok(tip);
  return tip;
}

test("forest model toggle switches the plotted scope and its rows", () => {
  const data = snapshot();
  render(<LabDashboard snapshot={data} source="static" notice={null} />);
  const plot = screen.getByTestId("forest-plot");
  assert.equal(plot.getAttribute("data-scope"), headlineModel(data));
  const group = screen.getByRole("radiogroup", { name: "Forest plot model" });
  const model = data.meta.models[0];
  assert.notEqual(model, headlineModel(data), "the clicked model differs from the default");
  fireEvent.click(within(group).getByRole("radio", { name: modelLabel(model) }));
  assert.equal(within(group).getByRole("radio", { name: modelLabel(model) }).getAttribute("aria-checked"), "true");
  assert.equal(screen.getByTestId("forest-plot").getAttribute("data-scope"), model);
  const scope = data.paired.find((item) => item.scope === model);
  assert.ok(scope);
  const rows = screen.getByTestId("forest-plot").querySelectorAll("li[data-metric]");
  assert.deepEqual(
    [...rows].map((row) => [row.getAttribute("data-metric"), row.getAttribute("data-excludes-zero")]),
    forestOrder(scope.metrics).map(({ item }) => [item.metric, item.excludes_zero ? "true" : "false"])
  );
});

test("segmented controls move with arrow keys", () => {
  const data = snapshot();
  render(<LabDashboard snapshot={data} source="static" notice={null} />);
  const group = screen.getByRole("radiogroup", { name: "Forest plot model" });
  const radios = within(group).getAllByRole("radio");
  const checked = radios.findIndex((radio) => radio.getAttribute("aria-checked") === "true");
  assert.equal(radios[checked].getAttribute("tabindex"), "0");
  for (const [index, radio] of radios.entries()) {
    if (index !== checked) assert.equal(radio.getAttribute("tabindex"), "-1");
  }
  const previous = radios[checked - 1];
  fireEvent.keyDown(radios[checked], { key: "ArrowLeft" });
  assert.equal(previous.getAttribute("aria-checked"), "true");
  assert.equal(document.activeElement, previous);
  const scopes = ["all", ...data.meta.models];
  assert.equal(scopes[checked], headlineModel(data));
  assert.equal(screen.getByTestId("forest-plot").getAttribute("data-scope"), scopes[checked - 1]);
});

test("daily metric selector changes the plotted metric", () => {
  const data = snapshot();
  render(<LabDashboard snapshot={data} source="static" notice={null} />);
  assert.equal(screen.getByTestId("trend-chart").getAttribute("data-metric"), data.daily.metrics[0]);
  const group = screen.getByRole("radiogroup", { name: "Daily metric" });
  for (const metric of data.daily.metrics) {
    fireEvent.click(within(group).getByRole("radio", { name: metricLabel(metric) }));
    assert.equal(screen.getByTestId("trend-chart").getAttribute("data-metric"), metric);
  }
});

test("forest tooltip shows exact values on focus and hover, and hides on Escape", () => {
  const data = snapshot();
  render(<LabDashboard snapshot={data} source="static" notice={null} />);
  const scope = data.paired.find((item) => item.model === headlineModel(data));
  assert.ok(scope);
  const first = scope.metrics[0];
  const row = screen.getByTestId("forest-plot").querySelector(`li[data-metric="${first.metric}"]`);
  assert.ok(row instanceof HTMLElement);
  const trigger = within(row).getByRole("img");
  const tip = tooltipOf(trigger);
  assert.equal(tip.getAttribute("role"), "tooltip");
  assert.equal(tip.hidden, true);
  fireEvent.focus(trigger);
  assert.equal(tip.hidden, false);
  assert.ok(tip.textContent?.includes(`Difference ${pp(first.estimate, 2)}`));
  assert.ok(tip.textContent?.includes(`n = ${scope.days} paired session days`));
  fireEvent.keyDown(trigger, { key: "Escape" });
  assert.equal(tip.hidden, true);
  fireEvent.mouseEnter(trigger.parentElement as HTMLElement);
  assert.equal(tip.hidden, false);
  fireEvent.mouseLeave(trigger.parentElement as HTMLElement);
  assert.equal(tip.hidden, true);
});

test("cost tooltip states the lower bound from meta", () => {
  const data = snapshot();
  const cost = costLabel(data.meta);
  render(<LabDashboard snapshot={data} source="static" notice={null} />);
  const button = screen.getByRole("button", { name: cost.text });
  const tip = tooltipOf(button);
  assert.equal(tip.hidden, true);
  fireEvent.focus(button);
  assert.equal(tip.hidden, false);
  assert.equal(tip.textContent, cost.note);
  if (data.meta.cost_unknown_cycles > 0) {
    assert.ok(cost.text.endsWith("unpriced (cost excluded)"));
    assert.match(cost.note, /lower bound/);
    assert.ok(tip.textContent?.includes(String(data.meta.cost_unknown_cycles)));
  }
  fireEvent.blur(button);
  assert.equal(tip.hidden, true);
});

test("twin table sorts by a column and reports aria-sort", () => {
  const data = snapshot();
  render(<LabDashboard snapshot={data} source="static" notice={null} />);
  const table = within(screen.getByTestId("twin-table")).getByRole("table");
  const header = within(table).getByRole("button", { name: /^Units/ });
  const th = header.closest("th");
  assert.ok(th);
  assert.equal(th.getAttribute("aria-sort"), "none");
  const firstNames = () =>
    within(table)
      .getAllByRole("row")
      .slice(1)
      .map((row) => row.querySelector("th, td")?.textContent ?? "");
  const pnl = new Map(data.pnl.twins.map((twin) => [twin.name, twin.pnl]));

  fireEvent.click(header);
  assert.equal(th.getAttribute("aria-sort"), "descending");
  assert.deepEqual(firstNames(), sortTwins(data.per_twin, pnl, "units", "desc").map((twin) => twin.name));
  fireEvent.click(header);
  assert.equal(th.getAttribute("aria-sort"), "ascending");
  assert.deepEqual(firstNames(), sortTwins(data.per_twin, pnl, "units", "asc").map((twin) => twin.name));
});

test("API mode shows a skeleton while loading, then the live snapshot", async () => {
  const data = snapshot();
  let resolve: (value: Response) => void = () => undefined;
  const fetchImpl = (() => new Promise<Response>((done) => (resolve = done))) as typeof fetch;
  render(<LabView initial={data} source="api" apiBase="http://api.test" fetchImpl={fetchImpl} />);
  assert.ok(screen.getByTestId("lab-skeleton"));
  assert.equal(screen.queryByTestId("lab-dashboard"), null);
  assert.equal(screen.getByTestId("source-chip").getAttribute("data-state"), "checking");
  await act(async () => resolve(new Response(JSON.stringify(data), { status: 200 })));
  await waitFor(() => assert.equal(screen.getByTestId("lab-dashboard").getAttribute("data-source"), "api"));
  assert.equal(screen.queryByTestId("lab-skeleton"), null);
  assert.equal(screen.getByTestId("source-chip").getAttribute("data-state"), "live");
});

test("API failure falls back to the static snapshot with a visible notice", async () => {
  const data = snapshot();
  const fetchImpl = (async () => new Response("", { status: 503 })) as typeof fetch;
  render(<LabView initial={data} source="api" apiBase="http://api.test" fetchImpl={fetchImpl} />);
  await waitFor(() => assert.equal(screen.getByTestId("lab-dashboard").getAttribute("data-source"), "static"));
  assert.ok(screen.getByRole("status").textContent?.includes("HTTP 503"));
  assert.equal(screen.getByTestId("source-chip").getAttribute("data-state"), "static");
});

test("static mode renders immediately with the static source chip", () => {
  const data = snapshot();
  render(<LabView initial={data} source="static" />);
  assert.equal(screen.queryByTestId("lab-skeleton"), null);
  const chip = screen.getByTestId("source-chip");
  assert.equal(chip.getAttribute("data-state"), "static");
  assert.ok(chip.textContent?.includes(`Static snapshot · ${data.meta.experiment_id}`));
});
