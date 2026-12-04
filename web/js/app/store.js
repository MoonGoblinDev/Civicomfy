// One small reactive store for the whole Civicomfy window.
//
//   import { store, useStore, navigate, actions } from "../store.js";
//   const downloads = useStore((s) => s.downloads);        // re-renders only when the selected value changes
//   store.set({ gallery: { ...store.get().gallery, feed } });  // or store.set((s) => ({ ... }))
//   navigate("discover", { model: 123, version: 456 });
//
// Top-level keys are namespaced by owner: shell/nav (A), prefs (A), downloads (A), discover (A), account (B),
// library (B), create (C), gallery (D). Add your own key; don't overwrite another owner's.
import { settingStore } from "./comfy.js";
import { useEffect, useReducer, useRef } from "./html.js";

// --- createStore ---

export function createStore(initial = {}) {
  let state = initial;
  const subs = new Set();
  return {
    get: () => state,
    set(update) {
      const patch = typeof update === "function" ? update(state) : update;
      if (!patch || patch === state) return;
      state = { ...state, ...patch };
      for (const fn of [...subs]) {
        try {
          fn(state);
        } catch (e) {
          console.error("[Civicomfy] Store subscriber failed:", e);
        }
      }
    },
    subscribe(fn) {
      subs.add(fn);
      return () => subs.delete(fn);
    },
  };
}

export function shallowEqual(a, b) {
  if (Object.is(a, b)) return true;
  if (!a || !b || typeof a !== "object" || typeof b !== "object") return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  const ka = Object.keys(a);
  const kb = Object.keys(b);
  if (ka.length !== kb.length) return false;
  return ka.every((k) => Object.prototype.hasOwnProperty.call(b, k) && Object.is(a[k], b[k]));
}

// --- Preferences: Civicomfy.* ComfyUI settings (the same ids as 1.x, so nothing needs migrating) ---

export const PREF_IDS = Object.freeze({
  civitaiHost: "Civicomfy.CivitaiHost",
  numConnections: "Civicomfy.Connections",
  defaultModelType: "Civicomfy.DefaultModelType",
  autoOpenDownloads: "Civicomfy.AutoOpenStatus",
  hideMature: "Civicomfy.HideMature",
  nsfwBlurMinLevel: "Civicomfy.NsfwBlurMinLevel",
  searchLimit: "Civicomfy.SearchLimit",
  searchSource: "Civicomfy.SearchSource",
});

export const PREF_DEFAULTS = Object.freeze({
  civitaiHost: "civitai.red",
  numConnections: 4,
  defaultModelType: "checkpoints",
  autoOpenDownloads: false,
  hideMature: true,
  nsfwBlurMinLevel: 4,
  searchLimit: 24,
  searchSource: "civitai",
});

export const MAX_CONNECTIONS = 16;

function clampInt(value, min, max, fallback) {
  const n = Math.round(Number(value));
  return Number.isFinite(n) ? Math.min(max, Math.max(min, n)) : fallback;
}

function normalizePref(key, value) {
  const def = PREF_DEFAULTS[key];
  if (value === undefined || value === null) return def;
  switch (key) {
    case "civitaiHost": {
      const v = String(value).trim().toLowerCase();
      return v === "civitai.com" || v === "civitai.green" ? "civitai.com" : "civitai.red";
    }
    case "numConnections": return clampInt(value, 1, MAX_CONNECTIONS, def);
    case "defaultModelType": return typeof value === "string" && value.trim() ? value.trim() : def;
    case "autoOpenDownloads":
    case "hideMature": return typeof value === "boolean" ? value : value === "true" ? true : value === "false" ? false : def;
    case "nsfwBlurMinLevel": return clampInt(value, 0, 128, def);
    case "searchLimit": return clampInt(value, 5, 100, def);
    case "searchSource": return value === "huggingface" ? "huggingface" : "civitai";
    default: return value;
  }
}

export function readPrefs() {
  const s = settingStore();
  const out = {};
  for (const [key, id] of Object.entries(PREF_IDS)) {
    let raw;
    try {
      raw = s.get(id);
    } catch (_) {
      raw = undefined;
    }
    out[key] = normalizePref(key, raw);
  }
  return out;
}

/** Declarations for registerExtension({settings}); they also show under ComfyUI Settings › Civicomfy. */
export const SETTINGS_DEFINITIONS = [
  { id: PREF_IDS.searchSource, category: ["Civicomfy", "Search", "Source"], name: "Search source (remembers the last one used)",
    type: "combo", defaultValue: PREF_DEFAULTS.searchSource,
    options: [{ text: "Civitai", value: "civitai" }, { text: "Hugging Face", value: "huggingface" }] },
  { id: PREF_IDS.searchLimit, category: ["Civicomfy", "Search", "Results per page"], name: "Search results per page",
    type: "number", defaultValue: PREF_DEFAULTS.searchLimit, attrs: { min: 5, max: 100, step: 1 } },
  { id: PREF_IDS.nsfwBlurMinLevel, category: ["Civicomfy", "Search", "Blur level"],
    name: "Blur thumbnails at or above this Civitai rating",
    tooltip: "Civitai levels: 1 PG, 2 PG-13, 4 R, 8 X, 16 XXX. Click a blurred thumbnail to reveal it. 0 = never blur.",
    type: "number", defaultValue: PREF_DEFAULTS.nsfwBlurMinLevel, attrs: { min: 0, max: 32, step: 1 } },
  { id: PREF_IDS.hideMature, category: ["Civicomfy", "Search", "Hide mature"], name: "Hide explicit (X and above) models in search",
    type: "boolean", defaultValue: PREF_DEFAULTS.hideMature },
  { id: PREF_IDS.autoOpenDownloads, category: ["Civicomfy", "Downloads", "Auto open status"],
    name: "Open Downloads after starting a download", type: "boolean", defaultValue: PREF_DEFAULTS.autoOpenDownloads },
  { id: PREF_IDS.defaultModelType, category: ["Civicomfy", "Downloads", "Default folder"],
    name: "Default model folder (e.g. checkpoints, loras)", type: "text", defaultValue: PREF_DEFAULTS.defaultModelType },
  { id: PREF_IDS.numConnections, category: ["Civicomfy", "Downloads", "Connections"], name: "Download connections per file",
    tooltip: "1 is the safest. More connections can speed up large downloads.", type: "number",
    defaultValue: PREF_DEFAULTS.numConnections, attrs: { min: 1, max: MAX_CONNECTIONS, step: 1 } },
  { id: PREF_IDS.civitaiHost, category: ["Civicomfy", "Civitai", "Host"], name: "Civitai site",
    tooltip: "civitai.red carries all content; civitai.com is the SFW site.", type: "combo", defaultValue: PREF_DEFAULTS.civitaiHost,
    options: [{ text: "civitai.red (all content)", value: "civitai.red" }, { text: "civitai.com (SFW only)", value: "civitai.com" }] },
  // 1.x kept secrets here. 2.0 moves them to the server once (see app.js) and leaves these hidden and empty.
  { id: "Civicomfy.ApiKey", category: ["Civicomfy", "Civitai", "API key"], name: "Civitai API key (moved to the server)", type: "hidden", defaultValue: "" },
  { id: "Civicomfy.HfToken", category: ["Civicomfy", "Hugging Face", "Token"], name: "Hugging Face token (moved to the server)", type: "hidden", defaultValue: "" },
];

// --- Per-browser UI memory (filters, last tab): localStorage, never required ---

const UI_KEY = "Civicomfy.ui.v2";

export function loadUi() {
  try {
    return JSON.parse(localStorage.getItem(UI_KEY) || "{}") || {};
  } catch (_) {
    return {};
  }
}

function saveUi(ui) {
  try {
    localStorage.setItem(UI_KEY, JSON.stringify(ui));
  } catch (_) { /* private mode */ }
}

// --- The store ---

export const VIEW_IDS = Object.freeze([
  "discover", "gallery", "create", "workflows", "library", "bookmarks", "downloads", "settings", "accounts",
]);

export const store = createStore({
  open: false,
  view: loadUi().view || "discover",
  params: {},
  history: [],          // [{view, params}] for back()
  prefs: { ...PREF_DEFAULTS },
  ui: loadUi(),
  downloads: { active: [], queue: [], history: [], loaded: false },
  account: null,        // B: /civicomfy/auth/status
  library: null,        // B
  create: null,         // C
  gallery: null,        // D
});

/** Re-render when the selected slice changes (shallow compare by default). */
export function useStore(selector = (s) => s, equal = shallowEqual) {
  const [, force] = useReducer((x) => x + 1, 0);
  const selectorRef = useRef(selector);
  selectorRef.current = selector;
  const value = selector(store.get());
  const valueRef = useRef(value);
  valueRef.current = value;
  useEffect(() => store.subscribe((state) => {
    let next;
    try {
      next = selectorRef.current(state);
    } catch (_) {
      next = undefined;
    }
    if (!equal(next, valueRef.current)) force();
  }), []);
  return value;
}

/** Show a view (and open the window if it's closed). Params reach the view as props.params. */
export function navigate(viewId, params = {}) {
  store.set((s) => {
    const sameView = s.view === viewId && shallowEqual(s.params, params);
    const history = sameView || !s.open ? s.history : [...s.history.slice(-30), { view: s.view, params: s.params }];
    return { view: viewId, params: params || {}, open: true, history };
  });
  setUi({ view: viewId });
}

/** Go back to the previous view (or the given fallback). */
export function back(fallback = "discover") {
  const { history } = store.get();
  const prev = history[history.length - 1];
  if (prev) store.set({ view: prev.view, params: prev.params, history: history.slice(0, -1), open: true });
  else store.set({ view: fallback, params: {}, open: true });
}

export function setUi(patch) {
  store.set((s) => {
    const ui = { ...s.ui, ...patch };
    saveUi(ui);
    return { ui };
  });
}

export async function setPref(key, value) {
  if (!(key in PREF_IDS)) throw new Error(`Unknown setting: ${key}`);
  const next = normalizePref(key, value);
  store.set((s) => ({ prefs: { ...s.prefs, [key]: next } }));
  await settingStore().set(PREF_IDS[key], next);
}

export function refreshPrefs() {
  store.set({ prefs: readPrefs() });
}

export const actions = {
  open(viewId, params) {
    if (viewId) navigate(viewId, params);
    else store.set({ open: true });
  },
  close() {
    store.set({ open: false });
  },
  toggle() {
    store.set((s) => ({ open: !s.open }));
  },
  navigate,
  back,
  setPref,
  setUi,
};
