// Renders active/queued/history download lists. All backend values are escaped.

import { escapeHtml as esc, escapeAttr as attr, safeUrl } from "../utils/sanitize.js";
import { nsfwLevelOf, shouldBlur, nsfwOverlayHtml } from "../utils/nsfw.js";
import { icon } from "./icons.js";
import { PLACEHOLDER_IMAGE_URL } from "./searchRenderer.js";

const STATUS_LABELS = {
  queued: "Queued",
  starting: "Starting",
  downloading: "Downloading",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

function formatTime(value) {
  if (!value) return "";
  const d = new Date(value);
  return isNaN(d.getTime()) ? "" : d.toLocaleString();
}

function truncate(text, max) {
  const s = String(text ?? "");
  return s.length > max ? s.slice(0, max) + "…" : s;
}

function renderItem(ui, item, settings) {
  const id = String(item.id ?? "");
  const progress = Math.max(0, Math.min(100, Number(item.progress) || 0));
  const speed = Math.max(0, Number(item.speed) || 0);
  const status = typeof item.status === "string" ? item.status : "unknown";
  const statusText = STATUS_LABELS[status] || (status.charAt(0).toUpperCase() + status.slice(1));
  const knownSize = Number(item.known_size);
  const size = Number.isFinite(knownSize) && knownSize > 0 ? knownSize : (Number(item.file_size) || 0);
  const downloadedBytes = size > 0 ? size * (progress / 100) : 0;
  const errorMsg = item.error ? String(item.error) : "";
  const modelName = item.model_name || item.model?.name || "Unknown model";
  const versionName = item.version_name || "Unknown version";
  const filename = item.filename || "N/A";
  const thumbnail = safeUrl(item.thumbnail, { allowLocal: true }) || PLACEHOLDER_IMAGE_URL;
  const nsfwLevel = nsfwLevelOf(item.thumbnail_nsfw_level);
  const revealKey = `dl:${id}`;
  const blurrable = shouldBlur(nsfwLevel, settings);
  const blur = blurrable && !ui.revealedThumbs?.has(revealKey);
  const connectionType = item.connection_type ? String(item.connection_type) : "";
  const isHf = item.source === "huggingface" || item.source === "hf";
  const sourceBadge = isHf
    ? `<span class="civitai-source-badge hf" title="Hugging Face">${icon("hf")}Hugging Face</span>`
    : `<span class="civitai-source-badge civitai" title="Civitai">Civitai</span>`;
  const hfRepo = isHf && item.hf_repo ? String(item.hf_repo) : "";

  const timeParts = [];
  if (item.added_time) timeParts.push(`Added: ${formatTime(item.added_time)}`);
  if (item.start_time) timeParts.push(`Started: ${formatTime(item.start_time)}`);
  if (item.end_time) timeParts.push(`Ended: ${formatTime(item.end_time)}`);
  if (item.start_time && item.end_time) timeParts.push(`Duration: ${ui.formatDuration(item.start_time, item.end_time)}`);
  const timeTitle = timeParts.join("\n");

  const precisionParts = [
    item.file_precision ? `Precision: ${String(item.file_precision).toUpperCase()}` : "",
    item.file_model_size ? `Model size: ${item.file_model_size}` : "",
  ].filter(Boolean).join(" • ");

  const showProgress = status === "downloading" || status === "starting" || status === "completed";
  const progressClass = ["completed", "failed", "cancelled"].includes(status) ? status : "";
  const speedLine = status === "downloading"
    ? [speed > 0 ? ui.formatSpeed(speed) : "", size > 0 ? `(${ui.formatBytes(downloadedBytes)} / ${ui.formatBytes(size)})` : ""].filter(Boolean).join(" ")
    : "";

  let actions = "";
  if (status === "queued" || status === "downloading" || status === "starting") {
    actions += `<button type="button" class="civitai-button danger small icon-only civitai-cancel-button" data-id="${attr(id)}" title="Cancel download" aria-label="Cancel download">${icon("x")}</button>`;
  }
  if (status === "failed" || status === "cancelled") {
    actions += `<button type="button" class="civitai-button small icon-only civitai-retry-button" data-id="${attr(id)}" title="Retry download" aria-label="Retry download">${icon("retry")}</button>`;
  }
  if (status === "completed") {
    actions += `<button type="button" class="civitai-button small icon-only civitai-openpath-button" data-id="${attr(id)}" title="Open containing folder" aria-label="Open containing folder">${icon("folder-open")}</button>`;
  }

  const el = document.createElement("div");
  el.className = `civitai-download-item status-${status.replace(/[^a-z_-]/gi, "")}`;
  el.dataset.id = id;
  const thumbHtml = isHf
    ? `<div class="civitai-hf-avatar status" aria-hidden="true">${icon("hf")}</div>`
    : `<div class="civitai-thumbnail-container civitai-status-thumb${blur ? " blurred" : ""}" data-nsfw-level="${nsfwLevel}" data-blurrable="${blurrable ? "1" : "0"}" data-reveal-key="${attr(revealKey)}">
      <img src="${attr(thumbnail)}" alt="" class="civitai-download-thumbnail" loading="lazy" decoding="async" referrerpolicy="no-referrer">
      ${blur ? nsfwOverlayHtml(nsfwLevel) : ""}
    </div>`;
  el.innerHTML = `
    ${thumbHtml}
    <div class="civitai-download-info">
      <div class="civitai-download-title">${sourceBadge}<strong title="${attr(hfRepo || modelName)}">${esc(hfRepo || modelName)}</strong></div>
      <p>${isHf ? "Rev" : "Ver"}: ${esc(versionName)}</p>
      <p class="filename" title="${attr(`Filename: ${filename}`)}">${esc(filename)}</p>
      ${size > 0 ? `<p>Size: ${esc(ui.formatBytes(size))}</p>` : ""}
      ${item.file_format ? `<p>Format: ${esc(item.file_format)}</p>` : ""}
      ${precisionParts ? `<p>${esc(precisionParts)}</p>` : ""}
      ${errorMsg ? `<p class="error-message" title="${attr(truncate(errorMsg, 500))}">${icon("alert")}<span>${esc(truncate(errorMsg, 300))}</span></p>` : ""}
      ${showProgress ? `
        <div class="civitai-progress-container" title="${attr(`${statusText} - ${progress.toFixed(1)}%`)}">
          <div class="civitai-progress-bar ${progressClass}" style="width: ${progress}%;">${progress > 15 ? progress.toFixed(0) + "%" : ""}</div>
        </div>` : ""}
      ${speedLine ? `<div class="civitai-speed-indicator">${esc(speedLine)}</div>` : ""}
      <div class="status-line-simple" title="${attr(timeTitle)}">Status: ${esc(statusText)}${connectionType ? ` <span class="civitai-muted">(Conn: ${esc(connectionType)})</span>` : ""}</div>
    </div>
    <div class="civitai-download-actions">${actions}</div>
  `;
  return el;
}

export function renderDownloadList(ui, items, container, emptyMessage) {
  if (!container) return;
  if (!Array.isArray(items) || items.length === 0) {
    const p = document.createElement("p");
    p.className = "civitai-empty";
    p.textContent = emptyMessage;
    container.replaceChildren(p);
    return;
  }
  const settings = ui.settings;
  const fragment = document.createDocumentFragment();
  for (const item of items) {
    if (item && typeof item === "object") fragment.appendChild(renderItem(ui, item, settings));
  }
  container.replaceChildren(fragment);
}
