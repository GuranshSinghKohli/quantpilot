import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { ARM_COLOR, CHART, OUTCOME_COLOR } from "../components/lab/palette.ts";

type Rgb = [number, number, number];

const css = readFileSync(path.join(process.cwd(), "app", "globals.css"), "utf8");

function token(name: string): Rgb {
  const match = css.match(new RegExp(`--qp-${name}:\\s*(\\d+)\\s+(\\d+)\\s+(\\d+);`));
  assert.ok(match, `--qp-${name} is an RGB channel token`);
  return [Number(match[1]), Number(match[2]), Number(match[3])];
}

function hex(value: string): Rgb {
  const h = value.replace("#", "");
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)) as Rgb;
}

function over(fg: Rgb, alpha: number, bg: Rgb): Rgb {
  return fg.map((c, i) => c * alpha + bg[i] * (1 - alpha)) as Rgb;
}

function luminance([r, g, b]: Rgb): number {
  const lin = (c: number) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

export function ratio(a: Rgb, b: Rgb): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const SURFACES = ["bg", "surface", "raised"] as const;

test("body and muted text meet WCAG AA (4.5:1) on every surface", () => {
  for (const surface of SURFACES) {
    for (const text of ["text", "muted"]) {
      const r = ratio(token(text), token(surface));
      assert.ok(r >= 4.5, `${text} on ${surface} is ${r.toFixed(2)}:1`);
    }
  }
});

test("status and accent text meet AA on surfaces and on their own 10% badge tint", () => {
  for (const tone of ["accent", "success", "warn", "error", "info"]) {
    for (const surface of SURFACES) {
      const base = token(surface);
      const plain = ratio(token(tone), base);
      assert.ok(plain >= 4.5, `${tone} on ${surface} is ${plain.toFixed(2)}:1`);
      const tinted = ratio(token(tone), over(token(tone), 0.1, base));
      assert.ok(tinted >= 4.5, `${tone} badge on ${surface} is ${tinted.toFixed(2)}:1`);
    }
  }
});

test("primary button ink meets AA on the accent and its hover", () => {
  for (const fill of ["accent", "accent-hover"]) {
    const r = ratio(token("accent-ink"), token(fill));
    assert.ok(r >= 4.5, `accent-ink on ${fill} is ${r.toFixed(2)}:1`);
  }
});

test("chart marks meet the 3:1 non-text contrast minimum on the card surface", () => {
  const surface = token("surface");
  const marks: Record<string, string> = {
    ...Object.fromEntries(Object.entries(ARM_COLOR).map(([k, v]) => [`arm ${k}`, v])),
    ...Object.fromEntries(Object.entries(OUTCOME_COLOR).map(([k, v]) => [`outcome ${k}`, v])),
    "chart effect": CHART.effect,
    "chart no-effect": CHART.noEffect,
    "chart axis": CHART.axis,
  };
  for (const [name, colour] of Object.entries(marks)) {
    const r = ratio(hex(colour), surface);
    assert.ok(r >= 3, `${name} ${colour} on surface is ${r.toFixed(2)}:1`);
  }
});
