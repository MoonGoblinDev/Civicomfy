// Civicomfy settings, stored in ComfyUI's settings store (server-side comfy.settings.json),
// not in a cookie. Declared in registerExtension({ settings }) so they also appear under
// ComfyUI Settings -> Civicomfy.

import { app } from "./comfy.js";
import { DEFAULT_CIVITAI_HOST, normalizeCivitaiHost } from "./sanitize.js";

export const SETTING_IDS = Object.freeze({
  apiKey: "Civicomfy.ApiKey",
  civitaiHost: "Civicomfy.CivitaiHost",
  numConnections: "Civicomfy.Connections",
  defaultModelType: "Civicomfy.DefaultModelType",
  autoOpenStatusTab: "Civicomfy.AutoOpenStatus",
  hideMature: "Civicomfy.HideMature",
  nsfwBlurMinLevel: "Civicomfy.NsfwBlurMinLevel",
  searchLimit: "Civicomfy.SearchLimit",
  hfToken: "Civicomfy.HfToken",
  searchSource: "Civicomfy.SearchSource",
});

export const SEARCH_SOURCES = Object.freeze(["civitai", "huggingface"]);

export const DEFAULT_SETTINGS = Object.freeze({
  apiKey: "",
  civitaiHost: DEFAULT_CIVITAI_HOST,
  numConnections: 4,
  defaultModelType: "checkpoints",
  autoOpenStatusTab: true,
  hideMature: true,
  nsfwBlurMinLevel: 4,
  searchLimit: 20,
  hfToken: "",
  searchSource: "civitai",
});

export const MAX_CONNECTIONS = 16;

// Declarations for app.registerExtension({ settings }).
// Listed in reverse display order (ComfyUI shows later entries first within a section).
export const SETTINGS_DEFINITIONS = [
  {
    id: SETTING_IDS.searchSource,
    category: ["Civicomfy", "Search", "Source"],
    name: "Search source (remembers the last one used)",
    type: "combo",
    defaultValue: DEFAULT_SETTINGS.searchSource,
    options: [
      { text: "Civitai", value: "civitai" },
      { text: "Hugging Face", value: "huggingface" },
    ],
  },
  {
    id: SETTING_IDS.searchLimit,
    category: ["Civicomfy", "Search", "Results per page"],
    name: "Search results per page",
    type: "number",
    defaultValue: DEFAULT_SETTINGS.searchLimit,
    attrs: { min: 5, max: 100, step: 1 },
  },
  {
    id: SETTING_IDS.nsfwBlurMinLevel,
    category: ["Civicomfy", "Search", "Blur level"],
    name: "Blur thumbnails at or above this Civitai nsfwLevel",
    tooltip: "Civitai levels: 1 PG, 2 PG-13, 4 R, 8 X, 16 XXX, 32 Blocked. Click a blurred thumbnail to reveal it. 0 = never blur.",
    type: "number",
    defaultValue: DEFAULT_SETTINGS.nsfwBlurMinLevel,
    attrs: { min: 0, max: 32, step: 1 },
  },
  {
    id: SETTING_IDS.hideMature,
    category: ["Civicomfy", "Search", "Hide mature"],
    name: "Hide explicit (X and above) models in search",
    tooltip: "When on, search skips models whose gallery has X/XXX-rated images. R-rated thumbnails are still blurred by the blur level below.",
    type: "boolean",
    defaultValue: DEFAULT_SETTINGS.hideMature,
  },
  {
    id: SETTING_IDS.autoOpenStatusTab,
    category: ["Civicomfy", "Downloads", "Auto open status"],
    name: "Switch to the Status tab after starting a download",
    type: "boolean",
    defaultValue: DEFAULT_SETTINGS.autoOpenStatusTab,
  },
  {
    id: SETTING_IDS.defaultModelType,
    category: ["Civicomfy", "Downloads", "Default folder"],
    name: "Default model folder (e.g. checkpoints, loras)",
    type: "text",
    defaultValue: DEFAULT_SETTINGS.defaultModelType,
  },
  {
    id: SETTING_IDS.numConnections,
    category: ["Civicomfy", "Downloads", "Connections"],
    name: "Download connections per file",
    tooltip: "1 is the safest. More connections can speed up large downloads.",
    type: "number",
    defaultValue: DEFAULT_SETTINGS.numConnections,
    attrs: { min: 1, max: MAX_CONNECTIONS, step: 1 },
  },
  {
    id: SETTING_IDS.civitaiHost,
    category: ["Civicomfy", "Civitai", "Host"],
    name: "Civitai site",
    tooltip: "civitai.red carries all content; civitai.com is the SFW site.",
    type: "combo",
    defaultValue: DEFAULT_SETTINGS.civitaiHost,
    options: [
      { text: "civitai.red (all content)", value: "civitai.red" },
      { text: "civitai.com (SFW only)", value: "civitai.com" },
    ],
  },
  {
    // Hidden from the ComfyUI settings panel (it would show the key in clear text);
    // edited in the Civicomfy Settings tab with a password field.
    id: SETTING_IDS.apiKey,
    category: ["Civicomfy", "Civitai", "API key"],
    name: "Civitai API key",
    type: "hidden",
    defaultValue: DEFAULT_SETTINGS.apiKey,
  },
  {
    // Hidden like the Civitai key; edited in the Civicomfy Settings tab with a password field.
    id: SETTING_IDS.hfToken,
    category: ["Civicomfy", "Hugging Face", "Token"],
    name: "Hugging Face access token",
    type: "hidden",
    defaultValue: DEFAULT_SETTINGS.hfToken,
  },
];

// --- Store access (new API, legacy API, then localStorage) ---

const LOCAL_FALLBACK_KEY = "Civicomfy.settings";

function localFallback() {
  const read = () => {
    try {
      return JSON.parse(localStorage.getItem(LOCAL_FALLBACK_KEY) || "{}") || {};
    } catch (_) {
      return {};
    }
  };
  return {
    get: (id) => read()[id],
    set: async (id, value) => {
      const all = read();
      all[id] = value;
      localStorage.setItem(LOCAL_FALLBACK_KEY, JSON.stringify(all));
    },
  };
}

function store() {
  const modern = app?.extensionManager?.setting;
  if (modern && typeof modern.get === "function" && typeof modern.set === "function") {
    return { get: (id) => modern.get(id), set: (id, v) => modern.set(id, v) };
  }
  const legacy = app?.ui?.settings;
  if (legacy && typeof legacy.getSettingValue === "function") {
    return {
      get: (id) => legacy.getSettingValue(id),
      set: async (id, v) => legacy.setSettingValue(id, v),
    };
  }
  return localFallback();
}

function clampInt(value, min, max, fallback) {
  const n = Math.round(Number(value));
  if (!Number.isFinite(n)) return fallback;
  return Math.min(max, Math.max(min, n));
}

function normalize(key, value) {
  const def = DEFAULT_SETTINGS[key];
  if (value === undefined || value === null) return def;
  switch (key) {
    case "apiKey":
    case "hfToken":
      return typeof value === "string" ? value.trim() : def;
    case "searchSource":
      return SEARCH_SOURCES.includes(value) ? value : def;
    case "civitaiHost":
      return normalizeCivitaiHost(value);
    case "numConnections":
      return clampInt(value, 1, MAX_CONNECTIONS, def);
    case "defaultModelType":
      return typeof value === "string" && value.trim() ? value.trim() : def;
    case "autoOpenStatusTab":
    case "hideMature":
      return typeof value === "boolean" ? value : value === "true" ? true : value === "false" ? false : def;
    case "nsfwBlurMinLevel":
      return clampInt(value, 0, 128, def);
    case "searchLimit":
      return clampInt(value, 5, 100, def);
    default:
      return value;
  }
}

export function getSetting(key) {
  const id = SETTING_IDS[key];
  if (!id) return undefined;
  let raw;
  try {
    raw = store().get(id);
  } catch (_) {
    raw = undefined;
  }
  return normalize(key, raw);
}

/** A fresh snapshot of every setting (normalized). */
export function readSettings() {
  const out = {};
  for (const key of Object.keys(SETTING_IDS)) out[key] = getSetting(key);
  return out;
}

export async function setSetting(key, value) {
  const id = SETTING_IDS[key];
  if (!id) throw new Error(`Unknown setting: ${key}`);
  await store().set(id, normalize(key, value));
}

/** Save several settings; only writes values that changed. */
export async function saveSettings(values) {
  const current = readSettings();
  for (const [key, value] of Object.entries(values)) {
    if (!(key in SETTING_IDS)) continue;
    const next = normalize(key, value);
    if (current[key] !== next) await setSetting(key, next);
  }
}

// --- One-time migration from the old cookie ---

const LEGACY_COOKIE = "civitaiDownloaderSettings";

function readLegacyCookie() {
  const prefix = LEGACY_COOKIE + "=";
  for (const part of document.cookie.split(";")) {
    const c = part.trim();
    if (c.startsWith(prefix)) return c.substring(prefix.length);
  }
  return null;
}

function deleteLegacyCookie() {
  document.cookie = `${LEGACY_COOKIE}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/; SameSite=Lax`;
}

/** Move settings from the old `civitaiDownloaderSettings` cookie into the settings store, then delete the cookie. */
export async function migrateCookieSettings() {
  const raw = readLegacyCookie();
  if (raw === null) return false;
  let old = null;
  for (const candidate of [raw, (() => { try { return decodeURIComponent(raw); } catch (_) { return null; } })()]) {
    if (!candidate) continue;
    try {
      old = JSON.parse(candidate);
      break;
    } catch (_) { /* try next */ }
  }
  // Unreadable cookie: nothing to migrate, just remove it.
  if (!old || typeof old !== "object") {
    deleteLegacyCookie();
    return false;
  }
  // If saving fails this throws before the cookie is deleted, so the next page load retries.
  const values = {};
  if (typeof old.apiKey === "string" && old.apiKey.trim()) values.apiKey = old.apiKey;
  // The old UI forced 1 connection (multi-connection was broken); only carry over a deliberate value.
  if (Number(old.numConnections) > 1) values.numConnections = old.numConnections;
  if (typeof old.defaultModelType === "string") values.defaultModelType = old.defaultModelType;
  if (typeof old.autoOpenStatusTab === "boolean") values.autoOpenStatusTab = old.autoOpenStatusTab;
  if (old.searchResultLimit !== undefined) values.searchLimit = old.searchResultLimit;
  if (old.nsfwBlurMinLevel !== undefined) values.nsfwBlurMinLevel = old.nsfwBlurMinLevel;
  // The old "hide mature" flag meant "blur mature thumbnails". Off => user wanted everything visible.
  if (old.hideMatureInSearch === false) {
    values.hideMature = false;
    values.nsfwBlurMinLevel = 0;
  }
  await saveSettings(values);
  deleteLegacyCookie();
  return true;
}
