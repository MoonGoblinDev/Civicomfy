// Sends a set of items to POST /civicomfy/download_files (contract C7) and shows per-item results.

import { CivitaiDownloaderAPI } from "../../api/civitai.js";
import { errorToastText } from "../../utils/errors.js";
import { escapeHtml as esc, escapeAttr as attr } from "../../utils/sanitize.js";
import { icon } from "../icons.js";

const RESULT_LABELS = {
  queued: { text: "Queued", cls: "ok", icon: "download" },
  exists: { text: "Already installed", cls: "info", icon: "check" },
  error: { text: "Error", cls: "error", icon: "alert" },
};

/** Render [{label, result}] into `container` (escaped). */
export function renderDownloadResults(container, rows) {
  if (!container) return;
  if (!rows.length) {
    container.replaceChildren();
    return;
  }
  container.innerHTML = `
    <h5 class="civitai-section-title">Download results</h5>
    <ul class="civitai-result-list" role="list">
      ${rows.map(({ label, result }) => {
        const status = typeof result?.status === "string" ? result.status : "error";
        const meta = RESULT_LABELS[status] || { text: status, cls: "info", icon: "info" };
        const detail = status === "error"
          ? String(result?.error || "Unknown error")
          : status === "exists" ? String(result?.path || result?.filename || "") : String(result?.filename || "");
        return `<li class="civitai-result ${meta.cls}">
            ${icon(meta.icon)}
            <span class="civitai-result-status">${esc(meta.text)}</span>
            <span class="civitai-result-label" title="${attr(label)}">${esc(label)}</span>
            ${detail ? `<span class="civitai-result-detail" title="${attr(detail)}">${esc(detail)}</span>` : ""}
          </li>`;
      }).join("")}
    </ul>`;
}

/**
 * entries: [{item, label}] (item is a C7 item).
 * opts: {resultsContainer, numConnections, forceRedownload, source ("civitai"|"hf" for error hints)}
 * Returns the per-entry results ([] when the request failed).
 */
export async function submitDownloadEntries(ui, entries, { resultsContainer = null, numConnections, forceRedownload = false, source = "civitai" } = {}) {
  if (!entries.length) {
    ui.showToast("Nothing selected to download.", "info");
    return [];
  }
  const settings = ui.settings;
  const conns = Number.isInteger(numConnections) ? numConnections : settings.numConnections;
  const body = {
    items: entries.map((e) => e.item),
    api_key: settings.apiKey,
    hf_token: settings.hfToken,
    civitai_host: settings.civitaiHost,
    num_connections: Math.min(16, Math.max(1, conns)),
    force_redownload: !!forceRedownload,
  };
  let response;
  try {
    response = await CivitaiDownloaderAPI.downloadFiles(body);
  } catch (error) {
    ui.showToast(errorToastText(error, "Download failed", { source }), "error", 8000);
    return [];
  }
  const results = Array.isArray(response?.results) ? response.results : [];
  const rows = entries.map((entry, i) => {
    const result = results.find((r) => Number(r?.index) === i) || results[i] || { status: "error", error: "No result returned" };
    return { label: entry.label, result };
  });
  renderDownloadResults(resultsContainer, rows);

  const counts = { queued: 0, exists: 0, error: 0 };
  for (const { result } of rows) counts[result?.status in counts ? result.status : "error"] += 1;
  const parts = [];
  if (counts.queued) parts.push(`${counts.queued} queued`);
  if (counts.exists) parts.push(`${counts.exists} already installed`);
  if (counts.error) parts.push(`${counts.error} failed`);
  const type = counts.error ? (counts.queued ? "warning" : "error") : counts.queued ? "success" : "info";
  ui.showToast(`Download: ${parts.join(", ") || "nothing to do"}.`, type, counts.error ? 7000 : 4000);

  if (counts.queued) {
    if (settings.autoOpenStatusTab) ui.switchTab("status");
    else ui.updateStatus();
  }
  return rows;
}
