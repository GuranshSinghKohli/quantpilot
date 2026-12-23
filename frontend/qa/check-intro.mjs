// With the production preview running: BROWSER_CHANNEL=chrome node qa/check-intro.mjs
import assert from "node:assert/strict";
import { chromium } from "playwright";
import AxeBuilder from "@axe-core/playwright";

const base = process.env.SHOT_BASE || "http://127.0.0.1:3000";
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL });
try {
  for (const [width, height, colorScheme] of [[1440, 900, "dark"], [390, 844, "light"]]) {
    const context = await browser.newContext({ viewport: { width, height }, colorScheme });
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
    const skip = page.getByRole("button", { name: "Skip intro" });
    const replay = page.getByRole("button", { name: "Replay intro" });
    await page.goto(base, { waitUntil: "domcontentloaded" });
    await skip.waitFor({ timeout: 2000 });
    await page.waitForFunction(() => document.querySelector(".qp-intro").getAnimations()[0]?.currentTime >= 1150);
    if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/qp-intro-${width}.png` });
    await skip.waitFor({ state: "hidden", timeout: 4000 });
    await page.waitForFunction(() => !document.documentElement.dataset.qpIntro);
    await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)));
    if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/qp-home-${width}.png` });
    await page.reload();
    assert.equal(await skip.isVisible(), false, "only on the first visit");
    await replay.click();
    await skip.waitFor({ timeout: 1000 });
    await page.keyboard.press("Escape");
    assert.equal(await skip.isVisible(), false);
    assert.equal(await replay.evaluate((el) => document.activeElement === el), true);
    await replay.click();
    await skip.click({ position: { x: 30, y: 60 } });
    assert.equal(await skip.isVisible(), false);
    await replay.click();
    await page.emulateMedia({ reducedMotion: "reduce" });
    await skip.waitFor({ state: "hidden", timeout: 1000 });
    assert.equal(await replay.isVisible(), false);
    const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    assert.deepEqual(axe.violations.map((v) => v.id), []);
    assert.deepEqual(errors, []);
    console.log(`${width} ${colorScheme}: autoplay, handoff, repeat visit, replay, Escape, skip, motion change, axe passed`);
    await context.close();
  }
  for (const mode of ["anchor", "reduced", "no-js", "blocked-storage"]) {
    const page = await browser.newPage({ javaScriptEnabled: mode !== "no-js", reducedMotion: mode === "reduced" ? "reduce" : "no-preference" });
    if (mode === "blocked-storage") {
      await page.addInitScript(() => Object.defineProperty(window, "sessionStorage", { get() { throw new Error("denied"); } }));
    }
    await page.goto(mode === "anchor" ? `${base}/#architecture` : base, { waitUntil: "domcontentloaded" });
    assert.equal(await page.locator(".qp-intro").isVisible(), false);
    assert.equal(await page.locator("main h1").isVisible(), true);
    console.log(`${mode}: direct access passed`);
    await page.close();
  }
} finally {
  await browser.close();
}
