// Screenshots of /lab for the README. Run against `next start` (static snapshot mode):
//   npm run build && npx next start -p 3118 &
//   node qa/capture-lab.mjs
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import path from "node:path";

const BASE = process.env.SHOT_BASE || "http://127.0.0.1:3118";
const OUT = path.resolve(process.cwd(), "..", "docs", "img");
mkdirSync(OUT, { recursive: true });

const VIEWPORTS = [
  { name: "lab-desktop", width: 1440, height: 900, scale: 1 },
  { name: "lab-mobile", width: 390, height: 844, scale: 2 },
];

const browser = await chromium.launch();
let failed = false;
for (const vp of VIEWPORTS) {
  const context = await browser.newContext({
    viewport: { width: vp.width, height: vp.height },
    deviceScaleFactor: vp.scale,
    reducedMotion: "reduce",
  });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  // The shared header probes the backend /health; static mode needs no backend.
  page.on("requestfailed", (request) => {
    if (!new URL(request.url()).pathname.endsWith("/health")) errors.push(`failed ${request.url()}`);
  });
  await page.goto(`${BASE}/lab`, { waitUntil: "networkidle" });
  await page.waitForSelector('[data-testid="twin-table"]');
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(600);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  const file = path.join(OUT, `${vp.name}.png`);
  await page.screenshot({ path: file, fullPage: true });
  console.log(`${vp.name}: ${file} horizontal-overflow=${overflow}px errors=${errors.length}`);
  for (const error of errors) console.log(`  ${error}`);
  if (overflow > 0 || errors.length) failed = true;
  await context.close();
}
await browser.close();
process.exit(failed ? 1 : 0);
