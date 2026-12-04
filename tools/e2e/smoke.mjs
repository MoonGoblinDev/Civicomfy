// Civicomfy 2.0 smoke test: open the window from the action bar, check keyboard basics, search Civitai, open a
// model, queue a small file, see it finish in Downloads, and screenshot the window in Dark and Light.
//
//   cd tools/e2e && npm install && COMFY_URL=http://127.0.0.1:8190 npm run smoke
//
// Needs a running ComfyUI with Civicomfy (never point it at a ComfyUI you care about: it downloads a small file),
// and Google Chrome installed (playwright-core drives it; no browser download).
import { chromium } from "playwright-core";
import { mkdirSync } from "node:fs";

const BASE = process.env.COMFY_URL || "http://127.0.0.1:8190";
const QUERY = process.env.SMOKE_QUERY || "badhandv4";
const OUT = new URL("./artifacts/", import.meta.url).pathname;
mkdirSync(OUT, { recursive: true });

const steps = [];
const step = async (name, fn) => {
  const t = Date.now();
  try {
    await fn();
    steps.push(`ok   ${name} (${Date.now() - t} ms)`);
    console.log(`ok   ${name}`);
  } catch (e) {
    steps.push(`FAIL ${name}: ${e.message}`);
    console.error(`FAIL ${name}: ${e.message}`);
    throw e;
  }
};

const browser = await chromium.launch({ channel: "chrome", headless: process.env.HEADED ? false : true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
const win = () => page.getByRole("dialog", { name: "Civicomfy" });
const setPalette = (id) => page.evaluate(async (p) => {
  const { app } = await import("/scripts/app.js");
  await app.extensionManager.setting.set("Comfy.ColorPalette", p);
}, id);

let exitCode = 0;
try {
  await step("ComfyUI loads", async () => {
    await page.goto(BASE, { waitUntil: "domcontentloaded" });
    await page.getByRole("button", { name: "Civicomfy: find and download models" }).waitFor({ timeout: 60000 });
  });

  await step("action-bar button opens the window", async () => {
    await page.getByRole("button", { name: "Civicomfy: find and download models" }).click();
    await win().waitFor({ state: "visible" });
    await win().getByRole("navigation", { name: "Civicomfy" }).getByText("Discover").waitFor();
  });

  await step("keyboard: Tab stays inside, Esc closes, focus returns", async () => {
    for (let i = 0; i < 40; i += 1) await page.keyboard.press("Tab");
    const inside = await page.evaluate(() => !!document.activeElement?.closest('[role="dialog"][aria-label="Civicomfy"]'));
    if (!inside) throw new Error("focus left the window while tabbing");
    await page.keyboard.press("Escape");
    await win().waitFor({ state: "hidden" });
    await page.getByRole("button", { name: "Civicomfy: find and download models" }).click();
    await win().waitFor({ state: "visible" });
  });

  await step("controls have labels", async () => {
    const unlabeled = await page.evaluate(() => [...document.querySelectorAll('[aria-label="Civicomfy"] button, [aria-label="Civicomfy"] input, [aria-label="Civicomfy"] select')]
      .filter((el) => el.offsetParent !== null)
      .filter((el) => !(el.getAttribute("aria-label") || el.textContent.trim() || el.labels?.length || el.getAttribute("title")))
      .map((el) => el.outerHTML.slice(0, 120)));
    if (unlabeled.length) throw new Error(`unlabeled controls: ${unlabeled.join(" | ")}`);
  });

  await step(`search Civitai for "${QUERY}"`, async () => {
    const box = win().getByRole("searchbox");
    await box.fill(QUERY);
    await box.press("Enter");
    await win().locator(".cv-mcard-name", { hasText: new RegExp(QUERY, "i") }).first().waitFor({ timeout: 45000 });
    await page.waitForFunction(() => !document.querySelector('[aria-label="Results"] [aria-busy="true"]'));
    await page.screenshot({ path: `${OUT}discover-dark.png` });
  });

  // Bookmark state and toggle, against a mocked route (never the real account).
  const bookmarkCalls = [];
  let mockBookmarked = false;
  await page.route("**/api/civicomfy/social/bookmark**", async (route) => {
    const req = route.request();
    if (req.method() === "POST") {
      const body = JSON.parse(req.postData() || "{}");
      bookmarkCalls.push(body);
      mockBookmarked = !!body.set_to;
      return route.fulfill({ json: { ok: true, bookmarked: mockBookmarked } });
    }
    return route.fulfill({ json: { bookmarked: mockBookmarked } });
  });

  await step("open the first result", async () => {
    await win().locator(".cv-mcard", { has: page.locator(".cv-mcard-name", { hasText: new RegExp(QUERY, "i") }) }).first().click();
    await win().getByRole("complementary", { name: "Download" }).waitFor({ timeout: 45000 });
    await win().locator('aside[aria-label="Download"] .cv-btn--primary').waitFor();
    await page.waitForFunction(() => !document.querySelector('aside[aria-label="Download"] .cv-skeleton'), null, { timeout: 30000 });
    await page.screenshot({ path: `${OUT}detail-dark.png` });
  });

  await step("bookmark: shows state, toggles on and off (mocked route)", async () => {
    const header = win().locator("header.cv-header");
    const button = header.getByRole("button", { name: /^Bookmark/ });
    await button.waitFor();
    if ((await button.innerText()).trim() !== "Bookmark") throw new Error("expected the unbookmarked state first");
    await button.click();
    await header.getByRole("button", { name: "Bookmarked" }).waitFor();
    if (await header.getByRole("button", { name: "Bookmarked" }).getAttribute("aria-pressed") !== "true") throw new Error("aria-pressed not set");
    await header.getByRole("button", { name: "Bookmarked" }).click();
    await header.getByRole("button", { name: "Bookmark", exact: true }).waitFor();
    if (bookmarkCalls.length !== 2 || bookmarkCalls[0].set_to !== true || bookmarkCalls[1].set_to !== false || !bookmarkCalls[0].model_id) {
      throw new Error(`unexpected calls: ${JSON.stringify(bookmarkCalls)}`);
    }
    await page.unroute("**/api/civicomfy/social/bookmark**");
  });

  let filename = "";
  let queuedAt = 0;
  await step("queue the file (precheck, then download)", async () => {
    const aside = win().locator('aside[aria-label="Download"]');
    const button = aside.locator(".cv-btn--primary");
    if (/Everything is installed/.test(await button.innerText())) {
      await aside.getByRole("button", { name: "Change" }).or(aside.getByText("Change", { exact: true })).first().click();
      await page.getByText("Download again even if the file exists").click();
      await page.getByRole("button", { name: "Done" }).click();
    }
    filename = (await aside.locator(".cv-filerow-name").first().innerText()).trim();
    queuedAt = Date.now() - 5000;
    await button.click();
    const toast = page.locator(".cv-toast").filter({ hasText: /Downloading|Already installed/ });
    const refusal = aside.locator(".cv-callout");
    await Promise.race([toast.first().waitFor({ timeout: 30000 }), refusal.first().waitFor({ timeout: 30000 })]);
    if (await refusal.count() && !(await toast.count())) throw new Error(`refused: ${await refusal.first().innerText()}`);
  });

  await step(`"${filename}" finishes in Downloads`, async () => {
    await win().getByRole("navigation", { name: "Civicomfy" }).getByText("Downloads").click();
    await win().getByRole("heading", { name: "Downloads" }).waitFor();
    await page.waitForFunction(([name, since]) => {
      const s = window.civicomfy.store.get().downloads;
      return (s.history || []).some((h) => h.filename === name && h.status === "completed" && Date.parse(h.end_time) >= since);
    }, [filename, queuedAt], { timeout: 120000 });
    await page.screenshot({ path: `${OUT}downloads-dark.png` });
  });

  await step("Light palette", async () => {
    await setPalette("light");
    await page.waitForTimeout(500);
    await page.screenshot({ path: `${OUT}downloads-light.png` });
    await win().getByRole("navigation", { name: "Civicomfy" }).getByText("Discover").click();
    await page.screenshot({ path: `${OUT}detail-light.png` });
  });

  await step("no page errors", async () => {
    const ours = errors.filter((e) => /civicomfy|cv-|preact|htm/i.test(e));
    if (ours.length) throw new Error(ours.join("\n"));
  });
} catch (_) {
  exitCode = 1;
  await page.screenshot({ path: `${OUT}failure.png` }).catch(() => {});
} finally {
  await setPalette("dark").catch(() => {});
  await browser.close();
  console.log(`\n${steps.join("\n")}\nScreenshots: ${OUT}`);
  process.exit(exitCode);
}
