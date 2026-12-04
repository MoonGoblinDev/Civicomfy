// Hugging Face search results (contract C2 /civicomfy/hf/search). Every value is escaped; links are
// rebuilt from a validated repo id (or allowlisted). Cards are addressed by index.

import { escapeHtml as esc, escapeAttr as attr, safeUrl, hfRepoUrl, isValidHfRepoId } from "../utils/sanitize.js";
import { formatCount, formatDate } from "../utils/format.js";
import { icon } from "./icons.js";
import { repoBadgesHtml } from "./hfBrowser.js";

const MAX_TAGS = 5;

function renderRepo(item, index) {
  const repo = typeof item.repo === "string" ? item.repo : "";
  const valid = isValidHfRepoId(repo);
  const author = item.author || (repo.includes("/") ? repo.split("/")[0] : "Unknown");
  const link = hfRepoUrl(repo) || safeUrl(item.url);
  const tags = (Array.isArray(item.tags) ? item.tags : [])
    .filter((t) => typeof t === "string" && t && !t.includes(":")) // skip "license:…", "base_model:…" noise
    .slice(0, MAX_TAGS);
  const updated = formatDate(item.last_modified);

  const el = document.createElement("div");
  el.className = "civitai-search-item civitai-hf-item";
  el.innerHTML = `
    <div class="civitai-hf-avatar large" aria-hidden="true">${icon("hf")}</div>
    <div class="civitai-search-info">
      <h4 title="${attr(repo)}">${esc(repo || "Unknown repo")}</h4>
      <div class="civitai-search-meta-info">
        <span title="${attr(`Author: ${author}`)}">${icon("user")}${esc(author)}</span>
        <span title="${attr(`Updated: ${updated}`)}">${icon("calendar")}${esc(updated)}</span>
        ${item.pipeline_tag ? `<span class="civitai-chip" title="Task">${esc(item.pipeline_tag)}</span>` : ""}
        ${item.library ? `<span class="civitai-chip" title="Library">${esc(item.library)}</span>` : ""}
      </div>
      <div class="civitai-search-stats">
        <span title="Downloads">${icon("download")}${formatCount(item.downloads)}</span>
        <span title="Likes">${icon("thumbs-up")}${formatCount(item.likes)}</span>
      </div>
      ${repoBadgesHtml(item) ? `<div class="civitai-state-badges">${repoBadgesHtml(item)}</div>` : ""}
      ${tags.length ? `<div class="civitai-search-tags">${tags.map((t) => `<span class="civitai-search-tag" title="${attr(t)}">${esc(t)}</span>`).join("")}</div>` : ""}
    </div>
    <div class="civitai-search-actions">
      ${link ? `<a href="${attr(link)}" target="_blank" rel="noopener noreferrer" class="civitai-button small" title="Open on Hugging Face"><span>Open on Hugging Face</span>${icon("external-link")}</a>` : ""}
      <button type="button" class="civitai-button primary small civitai-hf-browse" data-index="${index}"${valid ? "" : " disabled title=\"Invalid repo id\""}>${icon("folder-open")}<span>Browse files</span></button>
    </div>`;
  return el;
}

export function renderHfSearchResults(ui, items) {
  const container = ui.searchResultsContainer;
  if (!container) return;
  ui.hfSearchItems = Array.isArray(items) ? items.filter((i) => i && typeof i === "object") : [];
  if (!ui.hfSearchItems.length) {
    const p = document.createElement("p");
    p.className = "civitai-empty";
    p.textContent = "No Hugging Face repos found matching your search.";
    container.replaceChildren(p);
    return;
  }
  const fragment = document.createDocumentFragment();
  ui.hfSearchItems.forEach((item, i) => fragment.appendChild(renderRepo(item, i)));
  container.replaceChildren(fragment);
}

/** Prev / Next pagination from metadata.hasMore. */
export function renderHfPagination(ui, metadata) {
  const container = ui.searchPaginationContainer;
  if (!container) return;
  const page = Number(metadata?.currentPage) || ui.searchPagination.currentPage || 1;
  const hasMore = metadata?.hasMore === true;
  ui.searchPagination.currentPage = page;
  if (page <= 1 && !hasMore) {
    container.replaceChildren();
    return;
  }
  const make = (label, target, disabled, aria) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "civitai-button small civitai-page-button";
    b.dataset.page = String(target);
    b.disabled = disabled;
    b.textContent = label;
    b.setAttribute("aria-label", aria);
    return b;
  };
  const info = document.createElement("span");
  info.className = "civitai-muted";
  info.textContent = `Page ${page}`;
  container.replaceChildren(make("‹ Prev", page - 1, page <= 1, "Previous page"), info, make("Next ›", page + 1, !hasMore, "Next page"));
}
