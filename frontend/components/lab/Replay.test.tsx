import "global-jsdom/register";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { DailySeries } from "@/lib/lab";
import WorkflowAtlas from "@/components/overview/WorkflowAtlas";
import TrendChart from "./TrendChart";

afterEach(cleanup);

const series: DailySeries[] = [
  {
    scope: "all", model: null, metric: "hold_rate", arm: "grounded",
    points: [
      { date: "2026-10-19", n: 10, value: 0.4 },
      { date: "2026-10-16", n: 10, value: 0 },
      { date: "2026-10-20", n: 10, value: 0.2 },
    ],
  },
  {
    scope: "all", model: null, metric: "hold_rate", arm: "ungrounded",
    points: [
      { date: "2026-10-16", n: 4, value: 0.25 },
      { date: "2026-10-20", n: 8, value: 0.5 },
    ],
  },
];

test("replay joins by session date, keeps zero, gaps, and the actual trailing mean", () => {
  const { container } = render(<TrendChart metric="hold_rate" series={series} />);
  const slider = screen.getByRole("slider");
  const arm = (name: string) => within(container.querySelector<HTMLElement>(`[data-arm="${name}"]`)!);
  assert.equal(arm("grounded").getAllByText("20.0%").length, 2, "daily and trailing rates");
  assert.ok(arm("ungrounded").getByText("n=8"));
  assert.ok(arm("ungrounded").getByText("50.0%"));
  assert.ok(arm("ungrounded").getByText("n/a"), "not enough observations for an average");
  fireEvent.click(screen.getByRole("button", { name: "Play replay" }));
  assert.match(slider.getAttribute("aria-valuetext") ?? "", /2026-10-16, Grounded 0\.0%, Ungrounded 25\.0%/);
  fireEvent.change(slider, { target: { value: "1" } });
  assert.ok(screen.getByRole("button", { name: "Play replay" }), "scrubbing stops playback");
  assert.ok(arm("grounded").getByText("40.0%"));
  assert.ok(arm("grounded").getByText("n/a"));
  assert.equal(arm("ungrounded").getAllByText("n/a").length, 3, "missing n, rate and average");
  assert.ok(screen.getByText("2026-10-19"));
  fireEvent.click(screen.getByRole("button", { name: "Reset to first session" }));
  assert.ok(screen.getByText("2026-10-16"));
});

test("no animation controls for empty data; one date disables playback", () => {
  const { rerender } = render(<TrendChart metric="hold_rate" series={[]} />);
  assert.ok(screen.getByText(/No daily observations/));
  assert.equal(screen.queryByRole("slider"), null);
  rerender(<TrendChart metric="hold_rate" series={[{ ...series[0], points: series[0].points.slice(0, 1) }]} />);
  assert.ok(screen.getByRole("button", { name: "Play replay" }).hasAttribute("disabled"));
  assert.ok(screen.getByRole("slider").hasAttribute("disabled"));
});

test("workflow map exposes each stage and wraps in both directions", () => {
  render(<WorkflowAtlas />);
  for (const name of ["Event", "Entity", "Relationship", "Market", "Research", "Verification", "Report"]) {
    fireEvent.click(screen.getByRole("button", { name }));
    assert.equal(screen.getByRole("button", { pressed: true }).getAttribute("aria-label"), name);
    assert.ok(screen.getByText(name));
  }
  fireEvent.click(screen.getByRole("button", { name: "Next workflow stage" }));
  assert.ok(screen.getByText("Event"));
  fireEvent.click(screen.getByRole("button", { name: "Previous workflow stage" }));
  assert.ok(screen.getByText("Report"));
});
