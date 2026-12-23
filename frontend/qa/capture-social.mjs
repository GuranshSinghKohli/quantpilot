// Run against the static production preview alongside capture-lab.mjs.
import { chromium } from "playwright";
import { fileURLToPath } from "node:url";

const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL });
try {
  const page = await browser.newPage({
    viewport: { width: 1200, height: 630 },
    reducedMotion: "reduce",
    colorScheme: "light",
  });
  await page.goto(new URL("/lab", process.env.SHOT_BASE || "http://127.0.0.1:3118").href, {
    waitUntil: "networkidle",
  });
  await page.evaluate(async () => {
    const hero = document.querySelector(".bench-hero");
    const wordmark = document.querySelector('nav[aria-label="Primary"] a[href="/"]');
    const headline = hero.querySelector('[data-testid="headline"]');
    const caption = document.createElement("p");
    caption.textContent = "Observational replay · Post-hoc comparison · First rejection reason";
    caption.className = "text-muted font-medium";
    wordmark.append(" / Eval Lab");
    hero.replaceChildren(hero.querySelector(".hero-title"), headline);
    document.body.replaceChildren(wordmark, hero, caption);
    await document.fonts.ready;
  });
  await page.addStyleTag({ content: `
    body { padding: 60px 68px; display: flex; flex-direction: column; justify-content: space-between; }
    body > a { font-size: 28px; gap: 14px; }
    body > a svg { width: 38px; height: 38px; }
    .bench-hero .lab-title { font-size: 54px; }
    .bench-hero [data-testid] { font-size: 25px; line-height: 1.45; margin-top: 24px; }
    body > p { border-top: 1px solid rgb(var(--qp-line)); padding-top: 24px; font-size: 21px; }
  ` });
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: fileURLToPath(new URL("../public/eval-lab.png", import.meta.url)) });
} finally {
  await browser.close();
}
