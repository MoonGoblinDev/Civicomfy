// Rendering of search results. Every value from Civitai is escaped or allowlisted.
// Usage: renderSearchResults(uiInstance, itemsArray)

import { escapeHtml as esc, escapeAttr as attr, safeUrl, civitaiModelUrl } from "../utils/sanitize.js";
import { hitNsfwLevel, shouldBlur, nsfwOverlayHtml } from "../utils/nsfw.js";
import { icon } from "./icons.js";
import { isWorkflowType } from "./workflowPanel.js";

export const PLACEHOLDER_IMAGE_URL = `/extensions/Civicomfy/images/placeholder.jpeg`;
const MAX_VISIBLE_VERSIONS = 3;
const MAX_TAGS = 5;

function toPositiveInt(value) {
  const n = Number(value);
  return Number.isInteger(n) && n > 0 ? n : null;
}

function formatCount(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n.toLocaleString() : "0";
}

function formatDate(value) {
  if (!value) return "N/A";
  const d = new Date(value);
  return isNaN(d.getTime()) ? "N/A" : d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

function tagNames(tags) {
  if (!Array.isArray(tags)) return [];
  return tags
    .map((t) => (typeof t === "string" ? t : t?.name))
    .filter((t) => typeof t === "string" && t.trim());
}

function isFutureDate(value) {
  if (!value) return false;
  const d = new Date(value);
  return !isNaN(d.getTime()) && d.getTime() > Date.now();
}

function versionButtonHtml(modelId, modelType, version) {
  const versionId = toPositiveInt(version?.id);
  const versionName = version?.name || "Unknown version";
  const baseModel = version?.baseModel || "N/A";
  const disabled = versionId ? "" : "disabled";
  const workflow = isWorkflowType(modelType);
  const title = !versionId ? "Version ID missing" : workflow ? `Get workflow: ${versionName} (shows the models it needs)` : `Fill the Download tab with ${versionName}`;
  return `
    <button type="button" class="civitai-button primary small civitai-search-download-button${workflow ? " civitai-get-workflow" : ""}"
            data-model-id="${modelId}" data-version-id="${versionId ?? ""}" data-model-type="${attr(modelType)}"
            title="${attr(title)}" ${disabled}>
      ${workflow ? `<span class="civitai-get-workflow-label">Get workflow</span>` : ""}<span class="base-model-badge">${esc(baseModel)}</span><span class="civitai-version-name">${esc(versionName)}</span>${icon(workflow ? "layers" : "download")}
    </button>`;
}

function thumbnailHtml(hit, modelName) {
  const url = safeUrl(hit.thumbnailUrl);
  const isVideo = (hit.thumbnailType || (Array.isArray(hit.images) ? hit.images[0]?.type : null)) === "video";
  if (url && isVideo) {
    return `<video class="civitai-search-thumbnail" src="${attr(url)}" autoplay loop muted playsinline preload="metadata" title="${attr(`Video preview for ${modelName}`)}"></video>`;
  }
  return `<img src="${attr(url || PLACEHOLDER_IMAGE_URL)}" alt="${attr(`${modelName} thumbnail`)}" class="civitai-search-thumbnail" loading="lazy" decoding="async" referrerpolicy="no-referrer">`;
}

function renderHit(ui, hit, settings) {
  const modelId = toPositiveInt(hit?.id);
  if (!modelId) return null;

  const creator = hit.user?.username || "Unknown creator";
  const modelName = hit.name || "Untitled model";
  const modelType = typeof hit.type === "string" && hit.type ? hit.type : "Other";
  const isWorkflow = isWorkflowType(modelType);
  const stats = hit.metrics || {};
  const tags = tagNames(hit.tags);

  const nsfwLevel = hitNsfwLevel(hit);
  const revealKey = `m:${modelId}`;
  const blurrable = shouldBlur(nsfwLevel, settings);
  const blur = blurrable && !ui.revealedThumbs?.has(revealKey);

  const allVersions = Array.isArray(hit.versions) ? hit.versions : [];
  const primaryVersion = hit.version || allVersions[0] || {};
  const primaryVersionId = toPositiveInt(primaryVersion.id);

  const baseModels = [...new Set((allVersions.length ? allVersions : [primaryVersion]).map((v) => v?.baseModel).filter(Boolean))];
  const baseModelsDisplay = baseModels.length ? baseModels.join(", ") : "N/A";
  const published = formatDate(hit.publishedAt || hit.lastVersionAt);

  const visibleVersions = [];
  if (primaryVersionId) visibleVersions.push({ ...primaryVersion, name: primaryVersion.name || "Primary version" });
  for (const v of allVersions) {
    if (visibleVersions.length >= MAX_VISIBLE_VERSIONS) break;
    if (toPositiveInt(v?.id) !== primaryVersionId) visibleVersions.push(v);
  }
  const hiddenVersions = allVersions.filter((v) => !visibleVersions.some((vis) => toPositiveInt(vis?.id) === toPositiveInt(v?.id)));

  const versionButtons = visibleVersions.map((v) => versionButtonHtml(modelId, modelType, v)).join("");
  const moreButton = hiddenVersions.length
    ? `<button type="button" class="civitai-button secondary small show-all-versions-button" data-model-id="${modelId}" data-total-versions="${allVersions.length}" aria-expanded="false">
         <span>All versions (${allVersions.length})</span>${icon("chevron-down")}
       </button>`
    : "";
  const hiddenVersionsHtml = hiddenVersions.length
    ? `<div class="all-versions-container" id="civitai-all-versions-${modelId}" hidden>
         ${hiddenVersions.map((v) => versionButtonHtml(modelId, modelType, v)).join("")}
       </div>`
    : "";

  const viewUrl = safeUrl(hit.civitaiUrl) || civitaiModelUrl(settings.civitaiHost, modelId, primaryVersionId);

  const earlyAccess = isFutureDate(primaryVersion.earlyAccessDeadline || hit.earlyAccessDeadline);
  const stateBadges = [
    earlyAccess ? `<span class="civitai-state-badge warning" title="Early access: may need purchase or membership">${icon("clock")}Early access</span>` : "",
    hit.availability === "Private" ? `<span class="civitai-state-badge">${icon("lock")}Private</span>` : "",
  ].join("");

  const item = document.createElement("div");
  item.className = "civitai-search-item";
  item.dataset.modelId = String(modelId);
  item.innerHTML = `
    <div class="civitai-thumbnail-container${blur ? " blurred" : ""}" data-nsfw-level="${nsfwLevel}" data-blurrable="${blurrable ? "1" : "0"}" data-reveal-key="${attr(revealKey)}">
      ${thumbnailHtml(hit, modelName)}
      ${blur ? nsfwOverlayHtml(nsfwLevel) : ""}
      <div class="civitai-type-badge${isWorkflow ? " workflow" : ""}">${esc(isWorkflow ? "Workflow" : modelType)}</div>
    </div>
    <div class="civitai-search-info">
      <h4 title="${attr(modelName)}">${esc(modelName)}</h4>
      <div class="civitai-search-meta-info">
        <span title="${attr(`Creator: ${creator}`)}">${icon("user")}${esc(creator)}</span>
        <span title="${attr(`Base models: ${baseModelsDisplay}`)}">${icon("layers")}${esc(baseModelsDisplay)}</span>
        <span title="${attr(`Published: ${published}`)}">${icon("calendar")}${esc(published)}</span>
      </div>
      <div class="civitai-search-stats">
        <span title="Downloads">${icon("download")}${formatCount(stats.downloadCount)}</span>
        <span title="Thumbs up">${icon("thumbs-up")}${formatCount(stats.thumbsUpCount)}</span>
        <span title="Collected">${icon("bookmark")}${formatCount(stats.collectedCount)}</span>
        <span title="Buzz tipped">${icon("bolt")}${formatCount(stats.tippedAmountCount)}</span>
      </div>
      ${stateBadges ? `<div class="civitai-state-badges">${stateBadges}</div>` : ""}
      ${tags.length ? `
      <div class="civitai-search-tags" title="${attr(tags.join(", "))}">
        ${tags.slice(0, MAX_TAGS).map((t) => `<span class="civitai-search-tag">${esc(t)}</span>`).join("")}
        ${tags.length > MAX_TAGS ? `<span class="civitai-search-tag">+${tags.length - MAX_TAGS}</span>` : ""}
      </div>` : ""}
    </div>
    <div class="civitai-search-actions">
      ${viewUrl ? `<a href="${attr(viewUrl)}" target="_blank" rel="noopener noreferrer" class="civitai-button small" title="Open on Civitai"><span>View</span>${icon("external-link")}</a>` : ""}
      <div class="version-buttons-container">
        ${versionButtons}
        ${moreButton}
      </div>
      ${hiddenVersionsHtml}
    </div>
  `;
  return item;
}

export function renderSearchResults(ui, items) {
  const container = ui.searchResultsContainer;
  if (!container) return;

  if (!Array.isArray(items) || items.length === 0) {
    const p = document.createElement("p");
    p.className = "civitai-empty";
    p.textContent = "No models found matching your search.";
    container.replaceChildren(p);
    return;
  }

  const settings = ui.settings;
  const fragment = document.createDocumentFragment();
  for (const hit of items) {
    const el = renderHit(ui, hit, settings);
    if (el) fragment.appendChild(el);
  }
  container.replaceChildren(fragment);
}
