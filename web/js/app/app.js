// Civicomfy 2.0 shell: registers the extension, the action-bar button (with a badge), the commands, and mounts the
// big window. Views are loaded from ./views/<id>.js in a fixed order; a missing or broken view is skipped.
import { app, settingStore } from "./comfy.js";
import { html, render, useEffect, useRef, useState, useErrorBoundary, cx } from "./html.js";
import {
  store, useStore, navigate, actions, VIEW_IDS, SETTINGS_DEFINITIONS, readPrefs, refreshPrefs, setPref, PREF_IDS,
} from "./store.js";
import { fetchJson, getJson, postJson } from "./api.js";
import { Icon, Mark, Button, EmptyState, OverlayHost, overlayHost, useLayer, stopKeys, toast } from "./components/index.js";
import { startDownloads, downloadsBadge } from "./lib/downloads.js";

const EXTENSION_NAME = "Civicomfy.App";
const OPEN_COMMAND = "Civicomfy.Open";
const FIND_MISSING_COMMAND = "Civicomfy.FindMissingModels";
const ICON_CLASS = "cv-mark-icon";
const ACTION_TOOLTIP = "Civicomfy: find and download models";
const SETTINGS_GROUP = new Set(["settings", "accounts"]);

// ---------------------------------------------------------------- views

const views = new Map(); // id -> view definition, in VIEW_IDS order
let viewsLoaded = null;

async function loadViews() {
  const results = await Promise.all(VIEW_IDS.map(async (id) => {
    try {
      const mod = await import(`./views/${id}.js`);
      const def = mod?.default;
      if (!def || typeof def.component !== "function") {
        console.warn(`[Civicomfy] View "${id}" has no default export with a component; skipped.`);
        return null;
      }
      return { id, label: id, icon: id, order: 0, ...def, id };
    } catch (e) {
      // Not built yet, or broken: the window works without it.
      console.info(`[Civicomfy] View "${id}" not loaded:`, e?.message || e);
      return null;
    }
  }));
  results.filter(Boolean).forEach((def) => views.set(def.id, def));
  store.set({ viewsReady: [...views.keys()] });
}

function ensureViews() {
  if (!viewsLoaded) viewsLoaded = loadViews();
  return viewsLoaded;
}

// ---------------------------------------------------------------- badge

function badgeFor(def, state) {
  if (!def?.badge) return null;
  try {
    const n = def.badge(state);
    return n === 0 || n === null || n === undefined || n === false ? null : n;
  } catch (_) {
    return null;
  }
}

/** Action-bar badge: running downloads plus running Create jobs (each view's own badge). */
function actionBadge(state) {
  let total = 0;
  for (const id of ["downloads", "create"]) {
    const n = Number(badgeFor(views.get(id), state));
    if (Number.isFinite(n)) total += n;
  }
  if (!views.has("downloads")) total += Number(downloadsBadge(state) || 0);
  return total;
}

function actionButtonEl() {
  const group = document.querySelector('[data-testid="action-bar-buttons"]');
  const scope = group || document;
  return scope.querySelector(`button[aria-label="${ACTION_TOOLTIP}"]`);
}

let lastBadge = -1;
function paintActionBadge(force = false) {
  const n = actionBadge(store.get());
  const btn = actionButtonEl();
  if (!btn) return;
  let el = btn.querySelector(".cv-actionbar-badge");
  if (!el) {
    el = document.createElement("span");
    el.className = "cv-actionbar-badge";
    el.setAttribute("aria-hidden", "true");
    btn.appendChild(el);
    force = true;
  }
  if (!force && n === lastBadge) return;
  lastBadge = n;
  el.textContent = n > 99 ? "99+" : String(n);
  el.hidden = n <= 0;
  btn.setAttribute("aria-label", ACTION_TOOLTIP);
  btn.setAttribute("aria-description", n > 0 ? `${n} running` : "");
}

// ---------------------------------------------------------------- shell UI

function Nav({ current }) {
  const state = useStore((s) => s);
  const account = state.account;
  const defs = [...views.values()];
  const main = defs.filter((d) => !SETTINGS_GROUP.has(d.id));
  const settings = defs.filter((d) => SETTINGS_GROUP.has(d.id));
  const item = (d) => {
    const badge = badgeFor(d, state);
    return html`<button type="button" key=${d.id} class="cv-nav-item" aria-current=${current === d.id ? "page" : undefined}
      onClick=${() => navigate(d.id)}>
      <${Icon} name=${d.icon || d.id} />
      <span>${d.label}</span>
      ${badge ? html`<span class="cv-badge cv-badge--count" aria-label=${`${badge} running`}>${badge}</span>` : null}
    </button>`;
  };
  const user = account?.user;
  const accountTarget = views.has("accounts") ? "accounts" : views.has("settings") ? "settings" : null;
  return html`<nav class="cv-nav" aria-label="Civicomfy">
    <div class="cv-brand"><${Mark} size=${24} /><span>Civicomfy</span></div>
    ${main.map(item)}
    <span class="cv-spacer"></span>
    ${/* Accounts opens from the account card below, so only Settings is listed, just above it. */ ""}
    ${settings.filter((d) => d.id !== "accounts").map(item)}
    ${accountTarget ? html`<button type="button" class="cv-nav-account" onClick=${() => navigate(accountTarget)}
        aria-current=${current === accountTarget ? "page" : undefined}
        aria-label=${user ? `Civitai account ${user.username}` : "Connect your Civitai account"}>
      <span class="cv-avatar">${user?.image ? html`<img src=${user.image} alt="" referrerpolicy="no-referrer" />`
        : user?.username ? user.username.slice(0, 1).toUpperCase() : html`<${Icon} name="user" size=${14} />`}</span>
      <span class="cv-col cv-grow" style="gap:0;line-height:1.3">
        <span class="cv-ellipsis" style="font-weight:500">${user?.username || (account?.has_key ? "API key saved" : "Not connected")}</span>
        <span class="cv-small cv-muted cv-ellipsis">${account?.has_key || user ? "Civitai · Hugging Face" : "Add a Civitai API key"}</span>
      </span>
    </button>` : null}
  </nav>`;
}

function ViewError({ error, reset, def }) {
  return html`<div class="cv-view">
    <header class="cv-header"><h1>${def?.label || "Civicomfy"}</h1><span class="cv-spacer"></span>
      <button type="button" class="cv-iconbtn" aria-label="Close Civicomfy" onClick=${() => actions.close()}><${Icon} name="x" /></button></header>
    <${EmptyState} icon="alert-circle" tone="danger" title="This view stopped working"
      text=${`${error?.message || error}. The rest of Civicomfy still works; the browser console has details.`}>
      <${Button} icon="refresh" onClick=${reset}>Try again<//>
    <//>
  </div>`;
}

function ViewSlot({ def, active, params }) {
  const [error, reset] = useErrorBoundary((e) => console.error(`[Civicomfy] View "${def.id}" crashed:`, e));
  const Comp = def.component;
  return html`<div class="cv-view" hidden=${!active} style=${active ? "" : "display:none"} data-view=${def.id}>
    ${error ? html`<${ViewError} error=${error} reset=${reset} def=${def} />` : html`<${Comp} params=${params} active=${active} />`}
  </div>`;
}

function NoViews() {
  return html`<div class="cv-view"><header class="cv-header"><span class="cv-spacer"></span>
    <button type="button" class="cv-iconbtn" aria-label="Close Civicomfy" onClick=${() => actions.close()}><${Icon} name="x" /></button></header>
    <${EmptyState} icon="box" title="Loading Civicomfy…" /></div>`;
}

function Shell() {
  const { open, view, params, ready } = useStore((s) => ({ open: s.open, view: s.view, params: s.params, ready: s.viewsReady }));
  const ref = useRef(null);
  const [mounted, setMounted] = useState(() => new Set());
  const downTarget = useRef(null);
  const lastParams = useRef({});
  useLayer(ref, { active: open, onEscape: () => actions.close() });

  const current = views.has(view) ? view : (views.keys().next().value || null);
  if (current) lastParams.current[current] = current === view ? params : (lastParams.current[current] || {});
  useEffect(() => {
    if (open && current && !mounted.has(current)) setMounted(new Set([...mounted, current]));
  }, [open, current]);
  useEffect(() => {
    if (open) document.documentElement.classList.add("cv-window-open");
    else document.documentElement.classList.remove("cv-window-open");
  }, [open]);

  if (!open && mounted.size === 0) return null;
  const defs = [...views.values()];
  return html`<div class="cv-layer cv-scrim" style=${open ? "" : "display:none"}
      onMouseDown=${(e) => { downTarget.current = e.target; }}
      onClick=${(e) => { if (e.target === e.currentTarget && downTarget.current === e.currentTarget) actions.close(); }}>
    <div ref=${ref} class="cv-window" role="dialog" aria-modal="true" aria-label="Civicomfy" onKeyDown=${stopKeys}>
      ${ready ? html`<${Nav} current=${current} />` : null}
      <main class="cv-main">
        ${!ready || !defs.length ? html`<${NoViews} />` : defs.filter((d) => mounted.has(d.id) || d.id === current).map((d) => html`
          <${ViewSlot} key=${d.id} def=${d} active=${open && d.id === current} params=${lastParams.current[d.id] || {}} />`)}
      </main>
    </div>
  </div>`;
}

function Root() {
  return html`<${Shell} /><${OverlayHost} />`;
}

// ---------------------------------------------------------------- open / commands

async function openWindow(viewId = null, params = undefined) {
  await ensureViews();
  if (viewId) navigate(viewId, params || {});
  else actions.open();
}

async function findMissingModels() {
  await openWindow("workflows", { analyzeCanvas: Date.now() });
}

// ---------------------------------------------------------------- 1.x migration

/** Move the 1.x secrets out of ComfyUI's settings into the server's store, then clear them. */
async function migrateSecrets() {
  const s = settingStore();
  let key = "";
  try {
    key = String(s.get("Civicomfy.ApiKey") || "").trim();
  } catch (_) { /* ignore */ }
  if (key) {
    try {
      const status = await postJson("/civicomfy/auth/migrate", { key });
      await s.set("Civicomfy.ApiKey", "");
      if (status && typeof status === "object") store.set({ account: status });
      console.info("[Civicomfy] Moved the Civitai API key from ComfyUI's settings to the server.");
    } catch (e) {
      if (e?.routeMissing) console.info("[Civicomfy] Key migration waits for the auth routes.");
      else if (e?.status === 400) {
        // An invalid 1.x key: it can never work, so don't keep it in the browser either.
        await s.set("Civicomfy.ApiKey", "");
        toast("Your old Civitai API key no longer works. Add a new one under Accounts.", "warning", {
          duration: 0, action: { label: "Open Accounts", onClick: () => openWindow(views.has("accounts") ? "accounts" : "settings") },
        });
      } else console.warn("[Civicomfy] Could not migrate the Civitai API key; will retry next load.", e);
    }
  }
  let hf = "";
  try {
    hf = String(s.get("Civicomfy.HfToken") || "").trim();
  } catch (_) { /* ignore */ }
  if (hf) {
    try {
      await postJson("/civicomfy/hf/token", { token: hf });
      await s.set("Civicomfy.HfToken", "");
      console.info("[Civicomfy] Moved the Hugging Face token from ComfyUI's settings to the server.");
    } catch (e) {
      console.warn("[Civicomfy] Could not migrate the Hugging Face token; will retry next load.", e);
    }
  }
}

/** Settings from the 1.x cookie (pre-1.1 releases), once. */
async function migrateLegacyCookie() {
  const name = "civitaiDownloaderSettings=";
  const part = document.cookie.split(";").map((c) => c.trim()).find((c) => c.startsWith(name));
  if (!part) return;
  const raw = part.slice(name.length);
  let old = null;
  for (const candidate of [raw, (() => { try { return decodeURIComponent(raw); } catch (_) { return null; } })()]) {
    if (!candidate) continue;
    try {
      old = JSON.parse(candidate);
      break;
    } catch (_) { /* next */ }
  }
  if (old && typeof old === "object") {
    if (typeof old.apiKey === "string" && old.apiKey.trim()) await settingStore().set("Civicomfy.ApiKey", old.apiKey.trim());
    if (Number(old.numConnections) > 1) await setPref("numConnections", old.numConnections);
    if (typeof old.defaultModelType === "string") await setPref("defaultModelType", old.defaultModelType);
    if (old.searchResultLimit !== undefined) await setPref("searchLimit", old.searchResultLimit);
    if (old.nsfwBlurMinLevel !== undefined) await setPref("nsfwBlurMinLevel", old.nsfwBlurMinLevel);
    if (old.hideMatureInSearch === false) {
      await setPref("hideMature", false);
      await setPref("nsfwBlurMinLevel", 0);
    }
  }
  document.cookie = "civitaiDownloaderSettings=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/; SameSite=Lax";
}

async function loadHfToken() {
  try {
    const status = await getJson("/civicomfy/hf/token");
    if (status && typeof status === "object") store.set({ hfToken: status });
  } catch (_) { /* older server */ }
}

async function loadAccount() {
  try {
    const status = await getJson("/civicomfy/auth/status");
    if (status && typeof status === "object") store.set({ account: status });
  } catch (e) {
    if (!e?.routeMissing) console.info("[Civicomfy] Account status unavailable:", e?.message || e);
  }
}

// ---------------------------------------------------------------- mount

let mountedRoot = false;

function mountRoot() {
  if (mountedRoot) return;
  mountedRoot = true;
  const host = overlayHost();
  host.__cvMounted = true; // OverlayHost is part of Root
  const el = document.createElement("div");
  el.setAttribute("data-civicomfy", "root");
  host.appendChild(el);
  render(html`<${Root} />`, el);
}

function addStylesheet() {
  if (document.querySelector("link[data-civicomfy-theme]")) return;
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL("./theme.css", import.meta.url).href;
  link.setAttribute("data-civicomfy-theme", "");
  document.head.appendChild(link);
}

function usesLegacyMenu() {
  if (!app.extensionManager) return true;
  try {
    return app.extensionManager.setting?.get?.("Comfy.UseNewMenu") === "Disabled";
  } catch (_) {
    return false;
  }
}

function addLegacyMenuButton(attempt = 0) {
  if (document.getElementById("civicomfy-open-button")) return;
  const group = document.querySelector(".comfyui-button-group");
  const legacyMenu = document.querySelector(".comfy-menu");
  if (!group && !legacyMenu) {
    if (attempt < 10) setTimeout(() => addLegacyMenuButton(attempt + 1), 500);
    return;
  }
  const button = document.createElement("button");
  button.id = "civicomfy-open-button";
  button.type = "button";
  button.textContent = "Civicomfy";
  button.title = ACTION_TOOLTIP;
  button.setAttribute("aria-label", ACTION_TOOLTIP);
  button.addEventListener("click", () => openWindow());
  if (group) group.appendChild(button);
  else {
    const settingsButton = legacyMenu.querySelector("#comfy-settings-button");
    if (settingsButton) settingsButton.insertAdjacentElement("beforebegin", button);
    else legacyMenu.appendChild(button);
  }
}

app.registerExtension({
  name: EXTENSION_NAME,
  settings: SETTINGS_DEFINITIONS,
  commands: [
    { id: OPEN_COMMAND, label: "Civicomfy: Open", menubarLabel: "Civicomfy", icon: ICON_CLASS, function: () => openWindow() },
    {
      id: FIND_MISSING_COMMAND, label: "Civicomfy: Find missing models for this workflow",
      menubarLabel: "Civicomfy: Find missing models for this workflow", icon: ICON_CLASS, function: findMissingModels,
    },
  ],
  menuCommands: [{ path: ["Extensions"], commands: [OPEN_COMMAND, FIND_MISSING_COMMAND] }],
  actionBarButtons: [{ icon: ICON_CLASS, label: "Civicomfy", tooltip: ACTION_TOOLTIP, onClick: () => openWindow() }],
  async setup() {
    addStylesheet();
    refreshPrefs();
    mountRoot();
    ensureViews().then(() => paintActionBadge(true));
    startDownloads();
    store.subscribe(() => paintActionBadge());
    // The action bar re-renders on its own schedule; re-attach the badge when it does.
    const bar = () => document.querySelector('[data-testid="action-bar-buttons"]');
    const watch = () => {
      const el = bar();
      if (!el) return false;
      new MutationObserver(() => {
        const btn = actionButtonEl();
        if (btn && !btn.querySelector(".cv-actionbar-badge")) paintActionBadge(true);
      }).observe(el, { childList: true, subtree: true });
      paintActionBadge(true);
      return true;
    };
    if (!watch()) {
      let tries = 0;
      const t = setInterval(() => { if (watch() || ++tries > 20) clearInterval(t); }, 500);
    }
    if (usesLegacyMenu()) addLegacyMenuButton();
    try {
      await migrateLegacyCookie();
    } catch (e) {
      console.warn("[Civicomfy] Could not read the 1.x cookie:", e);
    }
    await migrateSecrets();
    loadAccount();
    loadHfToken();
  },
});

// For other sessions' code and for debugging: window.civicomfy.open("gallery").
window.civicomfy = Object.freeze({ open: openWindow, navigate: (id, p) => openWindow(id, p), store, fetchJson, PREF_IDS, readPrefs });
