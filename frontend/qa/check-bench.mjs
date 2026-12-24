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
  const robots = await (await page.request.get(`${base}/robots.txt`)).text();
  const sitemap = await (await page.request.get(`${base}/sitemap.xml`)).text();
  const sitemapUrl = robots.match(/^Sitemap: (.+)$/m)?.[1];
  assert.ok(sitemapUrl, "robots.txt must link to the sitemap");
  const entries = [...sitemap.matchAll(/<loc>([^<]+)<\/loc>/g)].map(m => m[1]);
  assert.deepEqual(entries, ["/", "/lab", "/research"].map(route => new URL(route, sitemapUrl).href));
  const image = await page.request.get(`${base}/eval-lab.png`);
  assert.equal(image.status(), 200);
  const png = await image.body();
  assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20)], [1200, 630]);
  // Capture the theme as the body becomes renderable, before React can repair
  // a wrong server default during hydration. Persist via the real toggle.
  await page.addInitScript(() => {
    const observer = new MutationObserver(() => {
      if (!document.body) return;
      window.themeAtBody = document.documentElement.dataset.theme;
      observer.disconnect();
    });
    observer.observe(document, { childList: true, subtree: true });
  });
  for (const route of ["/", "/lab", "/research"]) {
    await page.emulateMedia({ colorScheme: "light" });
    await page.goto(base + route, { waitUntil: "networkidle" });
    const toggle = page.getByTestId("theme-toggle");
    for (const theme of ["dark", "light"]) {
      await toggle.click();
      assert.equal(await page.evaluate(() => localStorage.getItem("qp-theme")), theme);
      await page.emulateMedia({ colorScheme: theme === "dark" ? "light" : "dark" });
      await page.reload({ waitUntil: "networkidle" });
      assert.equal(await page.evaluate(() => window.themeAtBody), theme, `${route}: wrong initial theme`);
      assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), theme);
      assert.equal(await toggle.getAttribute("aria-pressed"), String(theme === "dark"));
      assert.equal(await toggle.locator("svg:visible").count(), 1);
    }
    console.log(`${route}: saved light/dark themes before hydration and after reload`);
    const meta = (field) => page.locator(`meta[property="og:${field}"]`).getAttribute("content");
    assert.equal(await meta("title"), await page.title());
    assert.equal(new URL(await meta("url")).href, new URL(route, sitemapUrl).href);
    assert.equal(await meta("image"), new URL("/eval-lab.png", sitemapUrl).href);
    await page.evaluate(() => document.fonts.ready);
    for (const width of [320, 390, 768, 1024, 1160, 1280, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      const issues = await page.evaluate(async () => {
        await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
        const problems = [];
        const all = (selector) => Array.from(document.querySelectorAll(selector));
        for (const link of document.links) {
          if (link.origin === location.origin && /^\/(dashboard|investigate|companies|investigations)(\/|$)/.test(link.pathname)) {
            problems.push(`link to retired route: ${link.href}`);
          }
        }
        const overflow = document.documentElement.scrollWidth - innerWidth;
        if (overflow) problems.push(`overflow ${overflow}px`);
        for (const link of all('nav[aria-label="On this page"] a')) {
          const box = link.getBoundingClientRect();
          const strip = link.closest("nav").getBoundingClientRect();
          if (box.left < strip.left - 1 || box.right > strip.right + 1) {
            problems.push(`section link cut off: ${link.textContent}`);
          }
        }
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
  const missing = await page.goto(`${base}/missing-review-page`, { waitUntil: "networkidle" });
  assert.equal(missing.status(), 404);
  await page.getByRole("heading", { name: "Page not found" }).waitFor();
  assert.equal(await page.getByRole("link", { name: "Back to Overview" }).getAttribute("href"), "/");
  assert.equal(await page.getByRole("link", { name: "Open the Eval Lab" }).getAttribute("href"), "/lab");
  console.log("robots, sitemap, Open Graph preview and branded 404: OK");
  for (const route of [
    "/dashboard",
    "/investigate",
    "/investigate?tool=history",
    "/companies/AAPL",
    "/investigations/42",
    "/investigations/example",
    "/investigations/-1", // Former TSLA example, never a stored investigation.
  ]) {
    await page.goto(base + route, { waitUntil: "networkidle" });
    await page.waitForURL(new URL("/", base).href, { timeout: 5000 });
    const nav = page.getByRole("navigation", { name: "Primary" });
    assert.equal(await nav.locator('[aria-current="page"]').getAttribute("href"), "/");
    assert.equal(await nav.getByRole("link", { name: "Research" }).getAttribute("href"), "/research");
    assert.equal(await nav.getByRole("link", { name: "Eval Lab" }).getAttribute("href"), "/lab");
    assert.equal(await page.getByText(/Invalid investigation|not an investigation id/i).count(), 0);
    const motion = await page.locator("[data-hero-motion]").first().evaluate(
      (hero) => hero.getAnimations({ subtree: true }).length
    );
    assert.equal(motion, 0, "Reduced motion must also apply after a redirect");
    const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    failures.push(...axe.violations.map((violation) => `${route}: ${violation.id} ${violation.nodes[0].failureSummary}`));
    console.log(`${route} → /: ${axe.violations.length} axe violations`);
  }
  assert.deepEqual(failures, []);
} finally {
  await browser.close();
}
