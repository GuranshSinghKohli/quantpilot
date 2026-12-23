// README screenshots of /, /lab and /research (offline) in the light and dark themes, plus an axe-core WCAG 2.2 AA scan of each.
// /lab light desktop is also cut into three full-size review images (top, middle, bottom), and the desktop lab
// page is scrolled to check that no viewport shows more than two charts ([data-chart]; the KPI row counts as one).
// Run against `next start` (static snapshot mode):
//   npm run build && npx next start -p 3118 &
//   node qa/capture-lab.mjs
// /health is blocked so /research always shows its offline state and no request reaches an API.
import AxeBuilder from "@axe-core/playwright";
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import path from "node:path";

const BASE = process.env.SHOT_BASE || "http://127.0.0.1:3118";
const OUT = path.resolve(process.env.SHOT_DIR || "../docs/img");
mkdirSync(OUT, { recursive: true });

const PAGES = [
  { name: "overview", path: "/", ready: '[data-testid="headline-card"]' },
  { name: "lab", path: "/lab", ready: '[data-testid="audit-panel"]' },
  { name: "research", path: "/research", ready: "text=The research agent needs the backend running." },
];

const VIEWPORTS = [
  { name: "desktop", width: 1440, height: 900, scale: 1 },
  { name: "mobile", width: 390, height: 844, scale: 2 },
];

const THEMES = ["light", "dark"];

const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL });
let failed = false;
for (const theme of THEMES) {
  for (const vp of VIEWPORTS) {
    for (const target of PAGES) {
      const context = await browser.newContext({
        viewport: { width: vp.width, height: vp.height },
        deviceScaleFactor: vp.scale,
        reducedMotion: "reduce",
        colorScheme: theme,
      });
      await context.addInitScript((value) => window.localStorage.setItem("qp-theme", value), theme);
      const page = await context.newPage();
      await page.route("**/health", (route) => route.abort("connectionrefused"));
      const errors = [];
      page.on("pageerror", (error) => errors.push(String(error)));
      page.on("console", (message) => {
        if (message.type() === "error" && !message.text().includes("ERR_CONNECTION_REFUSED"))
          errors.push(message.text());
      });
      page.on("requestfailed", (request) => {
        if (!new URL(request.url()).pathname.endsWith("/health")) errors.push(`failed ${request.url()}`);
      });
      await page.goto(`${BASE}${target.path}`, { waitUntil: "networkidle" });
      await page.waitForSelector(target.ready);
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(400);
      const applied = await page.evaluate(() => document.documentElement.dataset.theme);
      if (applied !== theme) errors.push(`theme ${applied} != ${theme}`);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      const file = path.join(OUT, `${target.name}-${vp.name}-${theme}.png`);
      await page.screenshot({ path: file, fullPage: true });
      const extra = [];
      if (target.name === "lab" && vp.name === "desktop") {
        const most = await page.evaluate(async () => {
          const charts = [...document.querySelectorAll("[data-chart]")].filter((node) => node.checkVisibility());
          let worst = { count: 0, y: 0, names: [] };
          for (let y = 0; y <= document.documentElement.scrollHeight - innerHeight; y += 40) {
            window.scrollTo(0, y);
            const seen = charts.filter((node) => {
              const box = node.getBoundingClientRect();
              const shown = Math.max(0, Math.min(box.bottom, innerHeight) - Math.max(box.top, 0));
              return shown >= Math.min(box.height, innerHeight) * 0.5;
            });
            if (seen.length > worst.count) worst = { count: seen.length, y, names: seen.map((n) => n.dataset.chart) };
          }
          window.scrollTo(0, 0);
          return worst;
        });
        extra.push(`max_charts_per_viewport=${most.count} at y=${most.y} (${most.names.join(", ")})`);
        if (most.count > 2) errors.push(`${most.count} charts in one viewport`);
      }
      if (target.name === "lab" && vp.name === "desktop" && theme === "light") {
        const box = (selector) =>
          page.evaluate((sel) => {
            const r = document.querySelector(sel).getBoundingClientRect();
            return { top: r.top + window.scrollY, bottom: r.bottom + window.scrollY };
          }, selector);
        const parts = [
          ["top", 0, (await box("#results")).bottom + 32],
          ["middle", (await box("#forest")).top - 32, (await box("#daily")).bottom + 32],
          ["bottom", (await box("#audit")).top - 32, (await box("#method")).bottom + 32],
        ];
        for (const [part, from, to] of parts) {
          const split = path.join(OUT, `lab-desktop-light-${part}.png`);
          await page.screenshot({ path: split, fullPage: true, clip: { x: 0, y: from, width: vp.width, height: to - from } });
          extra.push(path.relative(path.resolve(process.cwd(), ".."), split));
        }
      }
      const axe = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"])
        .analyze();
      console.log(
        `${target.name}-${vp.name}: ${path.relative(path.resolve(process.cwd(), ".."), file)} overflow=${overflow}px ` +
          `errors=${errors.length} axe_violations=${axe.violations.length} axe_passes=${axe.passes.length}`
      );
      for (const line of extra) console.log(`  ${line}`);
      for (const error of errors) console.log(`  error ${error}`);
      for (const v of axe.violations) {
        console.log(`  axe ${v.impact} ${v.id}: ${v.help} (${v.nodes.length})`);
        for (const node of v.nodes.slice(0, 3))
          console.log(`    ${node.target.join(" ")} ${node.failureSummary?.split("\n")[1] ?? ""}`);
      }
      if (overflow > 0 || errors.length || axe.violations.length) failed = true;
      await context.close();
    }
  }
}
await browser.close();
process.exit(failed ? 1 : 0);
