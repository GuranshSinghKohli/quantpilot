import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { CHART_TOKENS } from "../components/lab/palette.ts";
import { TONE_SURFACE } from "../components/ui/Badge.tsx";

type Rgb = [number, number, number];
type ThemeName = "light" | "dark";

const css = readFileSync(path.join(process.cwd(), "app", "globals.css"), "utf8");

function block(theme: ThemeName): string {
  const selector = theme === "light" ? ":root {" : ':root[data-theme="dark"] {';
  const start = css.indexOf(selector);
  assert.ok(start >= 0, `${selector} block exists`);
  return css.slice(start, css.indexOf("}", start));
}

function token(theme: ThemeName, name: string): Rgb {
  const match = block(theme).match(new RegExp(`--qp-${name}:\\s*(\\d+)\\s+(\\d+)\\s+(\\d+);`));
  assert.ok(match, `--qp-${name} is an RGB channel token in the ${theme} theme`);
  return [Number(match[1]), Number(match[2]), Number(match[3])];
}

function luminance([r, g, b]: Rgb): number {
  const lin = (c: number) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

function ratio(a: Rgb, b: Rgb): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const THEMES: ThemeName[] = ["light", "dark"];
const SURFACES = ["bg", "surface", "raised"];

test("the spec's colour tokens are the ones shipped", () => {
  const hex = (rgb: Rgb) => `#${rgb.map((c) => c.toString(16).padStart(2, "0")).join("")}`.toUpperCase();
  const expected: Record<ThemeName, Record<string, string>> = {
    light: { bg: "#FAFAF9", surface: "#FFFFFF", border: "#E7E5E4", text: "#1C1917", muted: "#6B6760", accent: "#3B5BDB", positive: "#2F7D5B", negative: "#B4443C", warn: "#A16207", ungrounded: "#8A8580" },
    dark: { bg: "#0F1115", surface: "#161A20", border: "#262B33", text: "#E7E9EC", muted: "#8B93A1", accent: "#7C93F0", positive: "#5FB38A", negative: "#E07A70", warn: "#D9A441", ungrounded: "#7A818C" },
  };
  for (const theme of THEMES) {
    for (const [name, value] of Object.entries(expected[theme])) assert.equal(hex(token(theme, name)), value, `${theme} ${name}`);
    assert.deepEqual(token(theme, "grounded"), token(theme, "accent"), `${theme}: grounded is the accent`);
  }
});

test("body and muted text meet WCAG AA (4.5:1) on every surface in both themes", () => {
  for (const theme of THEMES) {
    for (const surface of SURFACES) {
      for (const text of ["text", "muted"]) {
        const r = ratio(token(theme, text), token(theme, surface));
        assert.ok(r >= 4.5, `${theme}: ${text} on ${surface} is ${r.toFixed(2)}:1`);
      }
    }
  }
});

test("accent and status text meet AA on every surface in both themes", () => {
  for (const theme of THEMES) {
    for (const tone of ["accent", "positive", "negative", "warn"]) {
      for (const surface of SURFACES) {
        const r = ratio(token(theme, tone), token(theme, surface));
        assert.ok(r >= 4.5, `${theme}: ${tone} on ${surface} is ${r.toFixed(2)}:1`);
      }
    }
  }
});

test("coloured badges have no tinted fill, so their text keeps the plain-surface ratio", () => {
  for (const tone of ["accent", "positive", "negative", "warn"] as const) {
    assert.doesNotMatch(TONE_SURFACE[tone], /(^|\s)bg-/, `${tone} badge has no background`);
  }
});

test("primary button ink meets AA on the accent and its hover in both themes", () => {
  for (const theme of THEMES) {
    for (const fill of ["accent", "accent-hover"]) {
      const r = ratio(token(theme, "accent-ink"), token(theme, fill));
      assert.ok(r >= 4.5, `${theme}: accent-ink on ${fill} is ${r.toFixed(2)}:1`);
    }
  }
});

test("chart marks and the focus ring meet the 3:1 non-text minimum on bg and surface", () => {
  for (const theme of THEMES) {
    for (const surface of ["bg", "surface"]) {
      for (const [mark, name] of Object.entries({ ...CHART_TOKENS, focus: "accent" })) {
        const r = ratio(token(theme, name), token(theme, surface));
        assert.ok(r >= 3, `${theme}: ${mark} (--qp-${name}) on ${surface} is ${r.toFixed(2)}:1`);
      }
    }
  }
});

test("grounded and ungrounded differ in lightness, so the pair survives greyscale", () => {
  for (const theme of THEMES) {
    const r = ratio(token(theme, "grounded"), token(theme, "ungrounded"));
    assert.ok(r >= 1.3, `${theme}: grounded vs ungrounded lightness ratio ${r.toFixed(2)}`);
  }
});
