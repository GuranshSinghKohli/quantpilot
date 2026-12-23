// Run with a local static production preview: node qa/check-bench.mjs
import assert from "node:assert/strict";
import AxeBuilder from "@axe-core/playwright";
import { chromium } from "playwright";

const base = process.env.SHOT_BASE || "http://127.0.0.1:3000";
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL });
const failures = [];
try {
  const context = await browser.newContext({ reducedMotion: "reduce" });
  const page = await context.newPage();
  await page.route("**/*", (route) => {
    const url = new URL(route.request().url());
    return url.origin === new URL(base).origin && !/^\/(health|api)\b/.test(url.pathname)
      ? route.continue()
      : route.abort("connectionrefused");
  });
  page.on("pageerror", (error) => failures.push(error.message));
  for (const route of ["/", "/lab", "/research"]) {
    await page.goto(base + route, { waitUntil: "networkidle" });
    await page.evaluate(() => document.fonts.ready);
    for (const width of [320, 390, 768, 1024, 1160, 1280, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      const issues = await page.evaluate(async () => {
        await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
        const problems = [];
        const all = (selector) => Array.from(document.querySelectorAll(selector));
        const overflow = document.documentElement.scrollWidth - innerWidth;
        if (overflow) problems.push(`overflow ${overflow}px`);
        const heading = document.querySelector("main h1").getBoundingClientRect();
        const title = document.querySelector("header.sticky p").getBoundingClientRect();
        if (title.width && title.x !== heading.x) problems.push("misaligned title");
        if (document.querySelector("[data-hero-motion]").getAnimations({ subtree: true }).length) {
          problems.push("motion under reduced motion");
        }
        for (const node of all("#architecture p, form button, #audit section, [role=radio]")) {
          if (node.scrollWidth > node.clientWidth + 1) problems.push(`clipped: ${node.textContent}`);
        }
        if (innerWidth >= 1160) {
          for (const part of [".text-40", "svg[role=img]", "[data-testid=verdict-chip]"]) {
            const tops = all(`[data-testid=metric-tile] ${part}`).map((node) => node.getBoundingClientRect().y);
            if (new Set(tops).size > 1) problems.push(`${part} misaligned: ${tops}`);
          }
        }
        return problems;
      });
      failures.push(...issues.map((issue) => `${route} ${width}: ${issue}`));
    }
    await page.emulateMedia({ reducedMotion: "no-preference" });
    await page.waitForFunction(() => document.querySelector("[data-hero-motion]").getAnimations().length > 0);
    await page.emulateMedia({ reducedMotion: "reduce" });
    if (route === "/") {
      const map = page.getByRole("figure", { name: "Explore the research workflow" });
      await map.getByRole("button", { name: "Market", exact: true }).click();
      await map.getByRole("button", { name: "Next workflow stage" }).click();
      assert.equal(await map.getByRole("button", { name: "Research", exact: true }).getAttribute("aria-pressed"), "true");
    }
    if (route === "/lab") {
      await page.setViewportSize({ width: 320, height: 740 });
      await page.getByRole("link", { name: "Replay sessions" }).click();
      await page.getByRole("button", { name: "Play replay" }).click();
      await page.waitForFunction(() => document.querySelector("[aria-label='Replay session']").valueAsNumber > 0);
      await page.getByRole("button", { name: "Pause replay" }).click();
      const slider = page.getByRole("slider", { name: "Replay session" });
      await slider.press("Home");
      await slider.press("ArrowRight");
      assert.equal(await slider.inputValue(), "1");
      await page.getByRole("button", { name: /Show all metrics/ }).click();
      for (const summary of await page.locator("summary").all()) await summary.click();
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      if (overflow) failures.push(`expanded Lab overflow ${overflow}px`);
    }
    console.log(`${route}: 7 widths, both motion settings`);
  }
  await page.setViewportSize({ width: 1280, height: 900 });
  for (const route of ["/companies/AAPL", "/investigations/example", "/dashboard", "/investigate?tool=history"]) {
    await page.goto(base + route, { waitUntil: "networkidle" });
    const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    failures.push(...axe.violations.map((violation) => `${route}: ${violation.id} ${violation.nodes[0].failureSummary}`));
    if (route === "/dashboard") {
      const nav = page.getByRole("navigation", { name: "Departments" });
      assert.equal(await nav.getByText("Investigate").getAttribute("href"), "/investigate");
      assert.equal(await nav.getByText("Reports").getAttribute("href"), "/investigate?tool=history");
    } else if (route.startsWith("/investigate?")) {
      await page.getByRole("tab", { name: /Reports/, selected: true }).waitFor({ timeout: 5000 });
      const moving = await page.locator("[aria-label='Receipts collected for this case'] ol > li").evaluateAll(
        (items) => items.some((item) => item.style.transform || item.style.opacity)
      );
      assert.equal(moving, false, "Reduced motion must prevent GSAP from starting on receipts");
    }
    console.log(`${route}: ${axe.violations.length} axe violations`);
  }
  assert.deepEqual(failures, []);
} finally {
  await browser.close();
}
