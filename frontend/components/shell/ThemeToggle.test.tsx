import "global-jsdom/register";
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

import { THEME_INIT_SCRIPT, THEME_KEY, readStoredTheme, storeTheme, systemTheme } from "../../lib/theme.ts";
import { ArmLegend, ArmSwatch } from "../lab/LabParts.tsx";
import ThemeToggle from "./ThemeToggle.tsx";

const realStorage = window.localStorage;

function setStorage(value: unknown) {
  Object.defineProperty(globalThis, "localStorage", { value, configurable: true, writable: true });
  Object.defineProperty(window, "localStorage", { value, configurable: true, writable: true });
}

function setSystem(dark: boolean | null) {
  const value =
    dark === null
      ? undefined
      : (query: string) => ({
          matches: dark && query.includes("dark"),
          media: query,
          addEventListener: () => undefined,
          removeEventListener: () => undefined,
        });
  Object.defineProperty(globalThis, "matchMedia", { value, configurable: true, writable: true });
  Object.defineProperty(window, "matchMedia", { value, configurable: true, writable: true });
}

const throwing = {
  getItem: () => {
    throw new Error("blocked");
  },
  setItem: () => {
    throw new Error("blocked");
  },
};

beforeEach(() => {
  setStorage(realStorage);
  window.localStorage.clear();
  setSystem(null);
  delete document.documentElement.dataset.theme;
});

afterEach(cleanup);

test("init script: saved choice wins, then prefers-color-scheme, then light", () => {
  const run = () => new Function(THEME_INIT_SCRIPT)();
  run();
  assert.equal(document.documentElement.dataset.theme, "light");
  setSystem(true);
  run();
  assert.equal(document.documentElement.dataset.theme, "dark");
  window.localStorage.setItem(THEME_KEY, "light");
  run();
  assert.equal(document.documentElement.dataset.theme, "light", "a saved choice beats the system setting");
  window.localStorage.setItem(THEME_KEY, "purple");
  run();
  assert.equal(document.documentElement.dataset.theme, "dark", "an invalid saved value falls back to the system");
});

test("init script survives storage that throws", () => {
  setStorage(throwing);
  setSystem(true);
  assert.doesNotThrow(() => new Function(THEME_INIT_SCRIPT)());
  assert.equal(document.documentElement.dataset.theme, "dark");
});

test("toggle switches the theme, saves it, and reports aria-pressed", async () => {
  document.documentElement.dataset.theme = "light";
  render(<ThemeToggle />);
  const button = screen.getByRole("button", { name: "Dark theme" });
  await act(async () => undefined);
  assert.equal(button.getAttribute("aria-pressed"), "false");
  fireEvent.click(button);
  assert.equal(document.documentElement.dataset.theme, "dark");
  assert.equal(window.localStorage.getItem(THEME_KEY), "dark");
  assert.equal(button.getAttribute("aria-pressed"), "true");
  fireEvent.click(button);
  assert.equal(document.documentElement.dataset.theme, "light");
  assert.equal(window.localStorage.getItem(THEME_KEY), "light");
});

test("toggle still works when localStorage throws", async () => {
  document.documentElement.dataset.theme = "light";
  setStorage(throwing);
  render(<ThemeToggle />);
  await act(async () => undefined);
  assert.doesNotThrow(() => fireEvent.click(screen.getByTestId("theme-toggle")));
  assert.equal(document.documentElement.dataset.theme, "dark");
});

test("theme helpers reject bad values and never throw", () => {
  assert.equal(readStoredTheme({ getItem: () => "dark" }), "dark");
  assert.equal(readStoredTheme({ getItem: () => "neon" }), null);
  assert.equal(readStoredTheme(throwing), null);
  assert.equal(storeTheme("dark", throwing), false);
  assert.equal(systemTheme(() => ({ matches: true })), "dark");
  assert.equal(systemTheme(() => ({ matches: false })), "light");
  assert.equal(systemTheme(undefined), "light");
  assert.equal(
    systemTheme(() => {
      throw new Error("no media");
    }),
    "light"
  );
});

test("arms stay distinguishable without colour: circle vs square, solid vs dashed", () => {
  const { container } = render(
    <div>
      <ArmSwatch arm="grounded" />
      <ArmSwatch arm="ungrounded" />
      <ArmLegend dashed />
    </div>
  );
  const [grounded, ungrounded] = [...container.querySelectorAll("svg")].slice(0, 2);
  assert.ok(grounded.querySelector("circle") && !grounded.querySelector("rect"));
  assert.ok(ungrounded.querySelector("rect") && !ungrounded.querySelector("circle"));
  const legendLines = [...container.querySelectorAll("li svg line")];
  assert.equal(legendLines.length, 2);
  assert.equal(legendLines[0].getAttribute("stroke-dasharray"), null, "grounded line is solid");
  assert.ok(legendLines[1].getAttribute("stroke-dasharray"), "ungrounded line is dashed");
});
