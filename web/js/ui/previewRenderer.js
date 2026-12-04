// Renders the download preview panel. Descriptions are sanitized; everything else is escaped.

import { escapeHtml as esc, escapeAttr as attr, safeUrl, civitaiModelUrl, setSanitizedHtml } from "../utils/sanitize.js";
import { nsfwLevelOf, shouldBlur, nsfwOverlayHtml } from "../utils/nsfw.js";
import { icon } from "./icons.js";
import { PLACEHOLDER_IMAGE_URL } from "./searchRenderer.js";

function formatCount(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n.toLocaleString() : "0";
}

function formatSizeKb(ui, sizeKb) {
  const n = Number(sizeKb);
  return Number.isFinite(n) && n > 0 ? ui.formatBytes(n * 1024) : "N/A";
}

function parseDate(value) {
  if (!value) return null;
  const d = new Date(value);
  return isNaN(d.getTime()) ? null : d;
}

/**
 * Renders the preview and returns the model's access state:
 * {blocked: bool, reason: string|null}. Archived models can't be downloaded.
 */
export function renderDownloadPreview(ui, data) {
  const area = ui.downloadPreviewArea;
  if (!area) return { blocked: false, reason: null };

  const settings = ui.settings;
  const modelId = Number(data.model_id);
  const versionId = Number(data.version_id);
  const modelName = data.model_name || "Untitled model";
  const creator = data.creator_username || "Unknown creator";
  const modelType = data.model_type || "N/A";
  const versionName = data.version_name || "N/A";
  const baseModel = data.base_model || "N/A";
  const stats = data.stats || {};
  const fileInfo = data.file_info || {};
  const files = Array.isArray(data.files) ? data.files : [];
  const thumbnail = safeUrl(data.thumbnail_url, { allowLocal: true }) || PLACEHOLDER_IMAGE_URL;
  const nsfwLevel = nsfwLevelOf(data.nsfw_level);
  const revealKey = `m:${Number.isInteger(modelId) ? modelId : ""}`;
  const blurrable = shouldBlur(nsfwLevel, settings);
  const blur = blurrable && !ui.revealedThumbs?.has(revealKey);
  const civitaiLink = safeUrl(data.civitai_url) || civitaiModelUrl(settings.civitaiHost, modelId, versionId);

  // Access state (contract §5)
  const archived = data.archived === true;
  const paid = data.requires_paid_access === true;
  const eaDate = parseDate(data.early_access_deadline);
  const earlyAccess = !!eaDate && eaDate.getTime() > Date.now();
  const badges = [];
  if (archived) badges.push(`<span class="civitai-state-badge danger" title="Archived on Civitai: files are no longer available">${icon("archive-box")}Archived</span>`);
  if (earlyAccess) badges.push(`<span class="civitai-state-badge warning" title="Early access versions need purchase or membership until the deadline">${icon("clock")}Early access until ${esc(eaDate.toLocaleString())}</span>`);
  if (paid) badges.push(`<span class="civitai-state-badge warning" title="This version requires paid access on Civitai">${icon("lock")}Paid access</span>`);

  const fileOptions = files.map((f) => {
    const id = Number(f?.id);
    if (!Number.isInteger(id)) return "";
    const extras = [String(f.precision || "").toUpperCase(), f.model_size || ""].filter(Boolean).join(" • ");
    const label = `#${id} • ${f.name || "unnamed"} • ${f.format || "N/A"}${extras ? " • " + extras : ""} • ${formatSizeKb(ui, f.size_kb)}${f.downloadable === false ? " (not downloadable)" : ""}`;
    return `<option value="${id}" ${f.downloadable === false ? "disabled" : ""}>${esc(label)}</option>`;
  }).join("");

  area.innerHTML = `
    <div class="civitai-search-item civitai-preview-item">
      <div class="civitai-thumbnail-container${blur ? " blurred" : ""}" data-nsfw-level="${nsfwLevel}" data-blurrable="${blurrable ? "1" : "0"}" data-reveal-key="${attr(revealKey)}">
        <img src="${attr(thumbnail)}" alt="${attr(`${modelName} thumbnail`)}" class="civitai-search-thumbnail" loading="lazy" decoding="async" referrerpolicy="no-referrer">
        ${blur ? nsfwOverlayHtml(nsfwLevel) : ""}
        <div class="civitai-type-badge">${esc(modelType)}</div>
      </div>
      <div class="civitai-search-info">
        <h4 title="${attr(modelName)}">${esc(modelName)} <span class="civitai-by">by ${esc(creator)}</span></h4>
        <p class="civitai-version-line">Version: ${esc(versionName)} <span class="base-model-badge">${esc(baseModel)}</span></p>
        ${badges.length ? `<div class="civitai-state-badges">${badges.join("")}</div>` : ""}
        <div class="civitai-search-stats">
          <span title="Downloads">${icon("download")}${formatCount(stats.downloads)}</span>
          <span title="Likes">${icon("thumbs-up")}${formatCount(stats.likes)}</span>
          <span title="Dislikes">${icon("thumbs-down")}${formatCount(stats.dislikes)}</span>
          <span title="Buzz">${icon("bolt")}${formatCount(stats.buzz)}</span>
        </div>
        <p class="civitai-subheading">Primary file</p>
        <dl class="civitai-file-info">
          <dt>Name</dt><dd>${esc(fileInfo.name || "N/A")}</dd>
          <dt>Size</dt><dd>${esc(formatSizeKb(ui, fileInfo.size_kb))}</dd>
          <dt>Format</dt><dd>${esc(fileInfo.format || "N/A")}</dd>
          <dt>Precision</dt><dd>${esc(fileInfo.precision || "N/A")}</dd>
          <dt>Model size</dt><dd>${esc(fileInfo.model_size || "N/A")}</dd>
        </dl>
        ${fileOptions ? `
          <div class="civitai-form-group civitai-file-select-group">
            <label for="civitai-file-select">Choose file (optional)</label>
            <select id="civitai-file-select" class="civitai-select">
              <option value="">Auto (primary / best)</option>
              ${fileOptions}
            </select>
          </div>` : ""}
        ${civitaiLink ? `<a href="${attr(civitaiLink)}" target="_blank" rel="noopener noreferrer" class="civitai-button small civitai-view-link" title="Open on Civitai"><span>View on Civitai</span>${icon("external-link")}</a>` : ""}
      </div>
    </div>
    <div class="civitai-companions-area" data-role="companions"></div>
    <div class="civitai-description-block">
      <h5>Model description</h5>
      <div class="model-description-content" data-role="model-description"></div>
    </div>
    <div class="civitai-description-block">
      <h5>Version description</h5>
      <div class="model-description-content" data-role="version-description"></div>
    </div>
  `;

  const noDescription = "<p><em>No description.</em></p>";
  setSanitizedHtml(area.querySelector('[data-role="model-description"]'), data.description_html || noDescription);
  setSanitizedHtml(area.querySelector('[data-role="version-description"]'), data.version_description_html || noDescription);

  if (archived) {
    return { blocked: true, reason: "This model is archived on Civitai, so its files can no longer be downloaded." };
  }
  return { blocked: false, reason: null };
}
