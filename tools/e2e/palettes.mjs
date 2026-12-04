// Screenshots of Civicomfy's own views in several ComfyUI palettes (artifacts/palette-<id>-<view>.png).
//   COMFY_URL=http://127.0.0.1:8190 node palettes.mjs [palette ...]
import { chromium } from "playwright-core";
import { mkdirSync } from "node:fs";

const BASE = process.env.COMFY_URL || "http://127.0.0.1:8190";
const OUT = new URL("./artifacts/", import.meta.url).pathname;
mkdirSync(OUT, { recursive: true });
// Built into ComfyUI frontend 1.59. "classic" and "morning-class" only ship with newer frontends (1.62), so they are
// emulated: Dark is applied, then the tokens frontend 1.62 resolves for them (from the 2.0 design) are set on <html>.
const BUILT_IN = ["dark", "light", "arc", "fennec", "github", "nord", "solarized", "skeleton", "spooky", "witch", "zombie"];
const EMULATED = {
  classic: { "--background": "#171718", "--foreground": "#fff", "--card": "#303030", "--primary": "#0b8ce9", "--secondary": "#333",
    "--muted": "color-mix(in srgb, #171718 87.5%, #fff)", "--muted-foreground": "#999", "--accent": "color-mix(in srgb, #171718 92.5%, #fff)",
    "--destructive": "#b33a3a", "--border": "color-mix(in srgb, #171718 75.5%, #fff)", "--input": "#222", "--warning": "#fd9903",
    "--shadow-color": "rgb(0 0 0 / 0.5)" },
  "morning-class": { "--background": "#47301f", "--foreground": "#f9eee0", "--card": "#553b2b", "--primary": "#84542e",
    "--secondary": "#553a2c", "--muted": "#674c3b", "--muted-foreground": "#e7cfb8", "--accent": "#5e412f", "--destructive": "#a3453c",
    "--border": "#765339", "--input": "#1b302a", "--ring": "#f0c888", "--warning": "#efb769", "--shadow-color": "rgb(22 17 13 / 0.5)" },
};
const palettes = process.argv.slice(2).length ? process.argv.slice(2) : [...BUILT_IN, ...Object.keys(EMULATED)];
const views = (process.env.VIEWS || "discover,detail,downloads").split(",").map((v) => ({
  discover: ["discover", {}], detail: ["discover", { model: 58390 }], downloads: ["downloads", {}], settings: ["settings", {}],
  workflows: ["workflows", { analyzeCanvas: 1 }],
}[v.trim()])).filter(Boolean);

const browser = await chromium.launch({ channel: "chrome", headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
await page.goto(BASE, { waitUntil: "domcontentloaded" });
await page.waitForFunction(() => window.civicomfy, null, { timeout: 60000 });
try {
  for (const p of palettes) {
    await page.evaluate(async ([id, tokens]) => {
      const { app } = await import("/scripts/app.js");
      await app.extensionManager.setting.set("Comfy.ColorPalette", tokens ? "dark" : id);
      await new Promise((r) => setTimeout(r, 300));
      if (tokens) for (const [k, v] of Object.entries(tokens)) document.documentElement.style.setProperty(k, v);
    }, [p, EMULATED[p] || null]);
    for (const [view, params] of views) {
      await page.evaluate(([v, prm]) => window.civicomfy.open(v, prm), [view, params]);
      await page.waitForTimeout(view === "discover" ? 3500 : 1500);
      const name = `${view}${params.model ? "-detail" : ""}`;
      await page.screenshot({ path: `${OUT}palette-${p}-${name}.png` });
      console.log(`palette-${p}-${name}.png`);
    }
  }
} finally {
  await page.evaluate(async () => {
    const { app } = await import("/scripts/app.js");
    await app.extensionManager.setting.set("Comfy.ColorPalette", "dark");
  }).catch(() => {});
  await browser.close();
}
