// The single place that imports ComfyUI's own modules, plus small feature-detected wrappers.
// Served at /extensions/Civicomfy/js/app/comfy.js, so /scripts/* is four levels up.
import { app } from "../../../../scripts/app.js";
import { api } from "../../../../scripts/api.js";

export { app, api };

// --- ComfyUI settings store (Civicomfy.* settings) ---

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
      try {
        localStorage.setItem(LOCAL_FALLBACK_KEY, JSON.stringify(all));
      } catch (_) { /* private mode */ }
    },
  };
}

/** {get(id), set(id, value)} over the modern setting store, the legacy one, or localStorage. */
export function settingStore() {
  const modern = app?.extensionManager?.setting;
  if (modern && typeof modern.get === "function" && typeof modern.set === "function") {
    return { get: (id) => modern.get(id), set: (id, v) => modern.set(id, v) };
  }
  const legacy = app?.ui?.settings;
  if (legacy && typeof legacy.getSettingValue === "function") {
    return { get: (id) => legacy.getSettingValue(id), set: async (id, v) => legacy.setSettingValue(id, v) };
  }
  return localFallback();
}

// --- Canvas workflows ---
// ComfyUI 1.59: app.extensionManager.workflow is the workflow store. With it, app.loadGraphData(data, true, true,
// name) opens a NEW tab; older frontends replace the canvas, so callers must ask first (workflowTabsSupported).

const WORKFLOWS_BASE = "workflows/";

function workflowStore() {
  const store = app?.extensionManager?.workflow;
  return store && typeof store === "object" ? store : null;
}

export function workflowTabsSupported() {
  const store = workflowStore();
  return !!store && typeof store.getWorkflowByPath === "function";
}

export async function refreshWorkflowsSidebar() {
  const store = workflowStore();
  if (!store || typeof store.syncWorkflows !== "function") return false;
  try {
    await store.syncWorkflows();
    return true;
  } catch (e) {
    console.warn("[Civicomfy] Could not refresh the Workflows sidebar:", e);
    return false;
  }
}

export function cleanWorkflowName(name, fallback = "Civicomfy workflow") {
  let s = String(name ?? "").replace(/\.json$/i, "");
  s = s.replace(/[\\/:*?"<>|\u0000-\u001f]+/g, "_").replace(/\s+/g, " ").trim().replace(/^\.+/, "");
  if (!s) s = fallback;
  return s.slice(0, 120);
}

function unusedWorkflowName(name) {
  const store = workflowStore();
  if (!store || typeof store.getWorkflowByPath !== "function") return name;
  const taken = (n) => {
    try {
      return !!store.getWorkflowByPath(`${WORKFLOWS_BASE}${n}.json`);
    } catch (_) {
      return false;
    }
  };
  if (!taken(name)) return name;
  for (let i = 2; i < 1000; i += 1) {
    const candidate = `${name} (${i})`;
    if (!taken(candidate)) return candidate;
  }
  return `${name} (${Date.now()})`;
}

/** API-format prompt ({id: {class_type, inputs}}) rather than a UI workflow ({nodes: [...]}). */
export function isApiFormatWorkflow(data) {
  if (!data || typeof data !== "object" || Array.isArray(data) || Array.isArray(data.nodes)) return false;
  const values = Object.values(data);
  return values.length > 0 && values.every((v) => v && typeof v === "object" && typeof v.class_type === "string");
}

/**
 * Open a workflow on the canvas in a new tab. opts.savedPath ("workflows/x.json") opens that saved file's tab.
 * opts.confirmReplace() is awaited first when the frontend would replace the current canvas.
 * -> {opened, name}
 */
export async function openWorkflowOnCanvas(data, name, { savedPath = null, confirmReplace = null } = {}) {
  if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error("The server returned an invalid workflow.");
  const tabs = workflowTabsSupported();
  if (!tabs && confirmReplace && !(await confirmReplace())) return { opened: false, name };
  let tabName;
  if (savedPath && typeof savedPath === "string" && savedPath.startsWith(WORKFLOWS_BASE) && tabs) {
    await refreshWorkflowsSidebar();
    tabName = savedPath.slice(WORKFLOWS_BASE.length).replace(/\.json$/i, "");
  } else {
    tabName = unusedWorkflowName(cleanWorkflowName(name));
  }
  if (isApiFormatWorkflow(data)) {
    if (typeof app.loadApiJson !== "function") throw new Error("This ComfyUI version can't open API-format workflows.");
    await app.loadApiJson(data, `${tabName}.json`);
  } else {
    if (typeof app.loadGraphData !== "function") throw new Error("This ComfyUI version can't open workflows from extensions.");
    await app.loadGraphData(data, true, true, tabName);
  }
  return { opened: true, name: tabName };
}

/** The workflow on the canvas (root graph, subgraphs included) -> {workflow, name} or null. */
export function currentCanvasWorkflow() {
  let graph = null;
  try {
    graph = ("rootGraphOrUndefined" in app ? app.rootGraphOrUndefined : null) || app.rootGraph || app.graph || null;
  } catch (_) {
    graph = app?.graph || null;
  }
  if (!graph || typeof graph.serialize !== "function") return null;
  const workflow = JSON.parse(JSON.stringify(graph.serialize()));
  let name = "";
  try {
    const active = workflowStore()?.activeWorkflow;
    name = active?.filename || active?.path || "";
  } catch (_) { /* ignore */ }
  const shown = String(name || "").replace(/\.json$/i, "").replace(/[\u0000-\u001f]+/g, " ").trim().slice(0, 120);
  return { workflow, name: shown || "current workflow" };
}
