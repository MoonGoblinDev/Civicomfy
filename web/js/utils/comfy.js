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
