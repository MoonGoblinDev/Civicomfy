// Single place that imports ComfyUI's app object, plus feature-detected wrappers
// around the extension manager (toasts, dialogs) so older frontends keep working.
// Served at /extensions/Civicomfy/js/utils/comfy.js -> /scripts/app.js

import { app } from "../../../../scripts/app.js";

export { app };

const TOAST_SEVERITY = { info: "info", success: "success", error: "error", warning: "warn", warn: "warn" };

/** Show a ComfyUI toast. Returns false when the toast API is unavailable. */
export function comfyToast(message, type = "info", duration = 3000) {
  const toast = app?.extensionManager?.toast;
  if (!toast || typeof toast.add !== "function") return false;
  try {
    toast.add({
      severity: TOAST_SEVERITY[type] || "info",
      summary: "Civicomfy",
      detail: String(message ?? ""),
      life: Math.max(1000, Number(duration) || 3000),
    });
    return true;
  } catch (_) {
    return false;
  }
}

/** True when ComfyUI's dialog.confirm is available. */
export function hasComfyConfirm() {
  return typeof app?.extensionManager?.dialog?.confirm === "function";
}

/** ComfyUI confirm dialog. Resolves true only on explicit confirmation. */
export async function comfyConfirm({ title, message, type = "default" }) {
  const result = await app.extensionManager.dialog.confirm({ title, message, type });
  return result === true;
}

// --- Workflows (canvas) ---
// Checked against ComfyUI frontend 1.59: app.extensionManager.workflow is the workflow store
// (getWorkflowByPath, syncWorkflows, activeWorkflow, openWorkflows). With it, app.loadGraphData(data, true, true,
// name) opens a NEW tab named "<name>.json" (the current tab is kept and its draft persisted); when a saved,
// not-yet-open file "workflows/<name>.json" exists, it opens that file's tab instead. Older frontends without the
// store replace the current canvas, so callers must ask first (see workflowTabsSupported).

const WORKFLOWS_BASE = "workflows/";

function workflowStore() {
  const store = app?.extensionManager?.workflow;
  return store && typeof store === "object" ? store : null;
}

/** True when loadGraphData opens a new workflow tab instead of replacing the canvas. */
export function workflowTabsSupported() {
  const store = workflowStore();
  return !!store && typeof store.getWorkflowByPath === "function";
}

/** Ask the Workflows sidebar to re-read the user's workflows folder. Never throws. */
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

/** A workflow tab name: no path separators or characters the user data API refuses. */
export function cleanWorkflowName(name, fallback = "Civicomfy workflow") {
  let s = String(name ?? "").replace(/\.json$/i, "");
  s = s.replace(/[\\/:*?"<>|\u0000-\u001f]+/g, "_").replace(/\s+/g, " ").trim().replace(/^\.+/, "");
  if (!s) s = fallback;
  return s.slice(0, 120);
}

/** `name`, or "name (2)", "name (3)", … so that it doesn't collide with a saved workflow (which would be reused). */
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
 * Open a workflow on the canvas. opts.savedPath ("workflows/civitai/x.json") opens the saved file's tab;
 * otherwise a new unsaved tab named after `name`. opts.confirmReplace() is awaited first when the frontend would
 * replace the current canvas; returning false cancels. Resolves {opened: bool, name}.
 */
export async function openWorkflowOnCanvas(data, name, { savedPath = null, confirmReplace = null } = {}) {
  if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error("The server returned an invalid workflow.");
  const tabs = workflowTabsSupported();
  if (!tabs && confirmReplace && !(await confirmReplace())) return { opened: false, name };

  let tabName;
  if (savedPath && typeof savedPath === "string" && savedPath.startsWith(WORKFLOWS_BASE) && tabs) {
    // The saved file: make sure the store knows it, then let loadGraphData bind to it.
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

/**
 * The workflow on the canvas, serialized from the root graph (includes definitions.subgraphs, so models inside
 * subgraphs are found even while the user is inside one). -> {workflow, name} or null.
 */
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
  // Display / analysis name only (never used as a path): keep it as the user sees it.
  const shown = String(name || "").replace(/\.json$/i, "").replace(/[\u0000-\u001f]+/g, " ").trim().slice(0, 120);
  return { workflow, name: shown || "current workflow" };
}
