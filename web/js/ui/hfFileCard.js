// Single Hugging Face file (contract C2 /civicomfy/hf/file) in the Download tab: file facts, a save
// folder select, "Needed to run" for that file, and a Download button. Values are escaped.

import { CivitaiDownloaderAPI } from "../api/civitai.js";
import { escapeHtml as esc, escapeAttr as attr, safeUrl, hfRepoUrl } from "../utils/sanitize.js";
import { formatBytes, positiveSize, selectionSummary, shortSha } from "../utils/format.js";
import { renderErrorBlock } from "../utils/errors.js";
import { icon, spinner } from "./icons.js";
import { CompanionsSection, companionInfoHtml, folderOptionsHtml, nextUid } from "./companionsSection.js";
import { repoBadgesHtml } from "./hfBrowser.js";
import { submitDownloadEntries } from "./handlers/multiDownload.js";

export class HfFileCard {
  /** opts: {parsed: {repo, revision, path}, getOptions: () => {numConnections, forceRedownload, filename}} */
  constructor(ui, container, { parsed, getOptions }) {
    this.ui = ui;
    this.container = container;
    this.parsed = parsed;
    this.getOptions = getOptions;
    this.data = null;
    this.companions = null;
    this.destroyed = false;
  }

  destroy() {
    this.destroyed = true;
  }

  async load() {
    this.container.innerHTML = `<p class="civitai-loading">${spinner()}<span>Loading file details…</span></p>`;
    const hfToken = this.ui.settings.hfToken;
    let data;
    try {
      data = await CivitaiDownloaderAPI.hfFile({
        repo: this.parsed.repo,
        revision: this.parsed.revision,
        path: this.parsed.path,
        hf_token: hfToken,
      });
      if (this.destroyed) return;
      if (!data || typeof data.path !== "string") throw new Error("Invalid file data received from the server.");
    } catch (error) {
      if (!this.destroyed) renderErrorBlock(this.container, error, "Could not load the file", { source: "hf" });
      return;
    }
    this.data = data;
    this.render();
    this.loadCompanions(hfToken);
  }

  render() {
    const d = this.data;
    const repo = typeof d.repo === "string" ? d.repo : this.parsed.repo;
    const revision = typeof d.revision === "string" && d.revision ? d.revision : this.parsed.revision;
    const filename = d.filename || d.path.split("/").pop();
    const size = positiveSize(d.size);
    const sha = shortSha(d.sha256);
    const allowed = d.allowed !== false;
    const link = hfRepoUrl(repo, { revision, path: d.path, kind: "file" }) || safeUrl(d.url);
    const folderId = nextUid("civitai-hf-card-folder");
    this.container.innerHTML = `
      <div class="civitai-hf-card">
        <div class="civitai-hf-header">
          <span class="civitai-hf-avatar">${icon("hf")}</span>
          <div class="civitai-hf-header-info">
            <h4 title="${attr(d.path)}">${esc(filename)}</h4>
            <div class="civitai-state-badges">${repoBadgesHtml(d)}</div>
          </div>
          ${link ? `<a href="${attr(link)}" target="_blank" rel="noopener noreferrer" class="civitai-button small" title="Open on Hugging Face"><span>Open on Hugging Face</span>${icon("external-link")}</a>` : ""}
        </div>
        <dl class="civitai-file-info">
          <dt>Repo</dt><dd>${esc(repo)} <span class="civitai-muted">@ ${esc(revision)}</span></dd>
          <dt>Path</dt><dd>${esc(d.path)}</dd>
          <dt>Size</dt><dd>${esc(size ? formatBytes(size) : "unknown")}</dd>
          <dt>SHA256</dt><dd>${sha ? `<code title="${attr(String(d.sha256))}">${esc(sha)}…</code>` : "not available"}</dd>
        </dl>
        ${allowed ? `
          <div class="civitai-form-group civitai-hf-card-folder">
            <label for="${folderId}">Save to folder</label>
            <select id="${folderId}" class="civitai-select civitai-folder-select">${folderOptionsHtml(this.ui.folders, d.suggested_folder || "", { allowEmpty: !d.suggested_folder })}</select>
          </div>` : `<p class="civitai-blocked-reason">This file type can't be downloaded into a model folder.</p>`}
        <div class="civitai-hf-companions" aria-live="polite"></div>
        <div class="civitai-hf-actions">
          <button type="button" class="civitai-button primary civitai-hf-download"${allowed ? "" : " disabled"}>${icon("download")}<span>Download</span></button>
        </div>
        <div class="civitai-hf-results" aria-live="polite"></div>
      </div>`;
    this.repo = repo;
    this.revision = revision;
    this.folderSelect = this.container.querySelector(".civitai-folder-select");
    this.companionsEl = this.container.querySelector(".civitai-hf-companions");
    this.resultsEl = this.container.querySelector(".civitai-hf-results");
    this.downloadButton = this.container.querySelector(".civitai-hf-download");
    this.downloadButton.addEventListener("click", () => this.download());
    this.updateSummary();
  }

  async loadCompanions(hfToken) {
    if (!this.data || this.data.allowed === false) return;
    try {
      const data = await CivitaiDownloaderAPI.companions({
        source: "hf",
        repo: this.repo,
        revision: this.revision,
        paths: [this.data.path],
        hf_token: hfToken,
      });
      if (this.destroyed || !this.companionsEl) return;
      // A companion that is this very file (same repo + path) is already covered by the main download.
      const ownPath = this.data.path;
      const repoLink = {
        seen: new Set(),
        linkedText: "This is the file above",
        has: (path) => path === ownPath,
        isChecked: () => true,
        setChecked: () => {},
      };
      this.companions = new CompanionsSection(this.ui, data, { onChange: () => this.updateSummary(), repoLink });
      const info = document.createElement("div");
      info.className = "civitai-companion-info";
      info.innerHTML = companionInfoHtml({ ...data, main_kind: null });
      this.companionsEl.replaceChildren(info, this.companions.element);
    } catch (error) {
      if (this.destroyed || !this.companionsEl || error?.status === 404) return; // older backend: single file only
      const p = document.createElement("p");
      p.className = "civitai-hint";
      p.textContent = `Could not check companion files: ${error?.message || "unknown error"}`;
      this.companionsEl.replaceChildren(p);
    }
    this.updateSummary();
  }

  entries() {
    const opts = this.getOptions?.() || {};
    const item = { source: "hf", repo: this.repo, revision: this.revision, path: this.data.path, folder: this.folderSelect?.value || "" };
    if (opts.filename) item.filename = opts.filename;
    const main = { item, label: this.data.path, size: positiveSize(this.data.size) };
    return [main, ...(this.companions ? this.companions.getEntries() : [])];
  }

  updateSummary() {
    if (!this.downloadButton || !this.data) return;
    const entries = this.entries();
    let total = 0;
    let unknown = 0;
    for (const e of entries) {
      if (e.size) total += e.size;
      else unknown += 1;
    }
    const span = this.downloadButton.querySelector("span");
    span.textContent = entries.length > 1 ? `Download selected (${selectionSummary(entries.length, total, unknown)})` : `Download${total ? ` (${formatBytes(total)})` : ""}`;
  }

  async download() {
    if (!this.data || this.data.allowed === false || this.busy) return;
    if (!this.folderSelect?.value) {
      this.ui.showToast("Pick a save folder first.", "error");
      this.folderSelect?.focus();
      return;
    }
    const opts = this.getOptions?.() || {};
    this.busy = true;
    this.downloadButton.disabled = true;
    try {
      await submitDownloadEntries(this.ui, this.entries().map(({ item, label }) => ({ item, label })), {
        resultsContainer: this.resultsEl,
        numConnections: opts.numConnections,
        forceRedownload: opts.forceRedownload,
        source: "hf",
      });
    } finally {
      this.busy = false;
      this.downloadButton.disabled = false;
    }
  }
}
