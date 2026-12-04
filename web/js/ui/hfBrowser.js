// Hugging Face repo file browser (contract C2 /civicomfy/hf/repo), used from HF search and the
// Download tab. Files are grouped by folder, each with a checkbox (model files only) and a save
// folder select. "Needed to run" comes from /civicomfy/companions {source: "hf"} for the selection.
// Rows are addressed by index; backend strings only reach the DOM escaped.

import { CivitaiDownloaderAPI } from "../api/civitai.js";
import { escapeHtml as esc, escapeAttr as attr, safeUrl, hfRepoUrl } from "../utils/sanitize.js";
import { formatBytes, formatCount, formatDate, positiveSize, selectionSummary } from "../utils/format.js";
import { renderErrorBlock } from "../utils/errors.js";
import { icon, spinner } from "./icons.js";
import { CompanionsSection, companionInfoHtml, folderOptionsHtml, nextUid } from "./companionsSection.js";
import { submitDownloadEntries } from "./handlers/multiDownload.js";

const COMPANION_DEBOUNCE_MS = 600;

function dirname(path) {
  const i = path.lastIndexOf("/");
  return i > 0 ? path.slice(0, i) : "";
}

function basename(path) {
  const i = path.lastIndexOf("/");
  return i >= 0 ? path.slice(i + 1) : path;
}

/** Gated / private badges for a repo or file response. */
export function repoBadgesHtml(data) {
  const out = [];
  if (data?.gated && data.gated !== "false") {
    out.push(`<span class="civitai-state-badge warning" title="Gated repo: accept the license on huggingface.co and add a Hugging Face token in Settings">${icon("lock")}Needs license / token</span>`);
  }
  if (data?.private === true) out.push(`<span class="civitai-state-badge">${icon("lock")}Private</span>`);
  return out.join("");
}

export class HfFileBrowser {
  /**
   * opts: {repo, revision, pathPrefix, onBack (adds a Back button), getOptions () => {numConnections, forceRedownload}}
   */
  constructor(ui, container, { repo, revision = "main", pathPrefix = null, onBack = null, getOptions = null } = {}) {
    this.ui = ui;
    this.container = container;
    this.repo = repo;
    this.revision = revision || "main";
    this.pathPrefix = pathPrefix || null;
    this.onBack = onBack;
    this.getOptions = getOptions || (() => ({ numConnections: ui.settings.numConnections, forceRedownload: false }));
    this.data = null;
    this.files = [];
    this.rows = []; // {file, row, checkbox, select, statusEl}
    this.pathIndex = new Map();
    this.companions = null;
    this.companionsKey = "";
    this.companionsSeq = 0;
    this.companionsTimer = null;
    this.seenSameRepo = new Set();
    this.destroyed = false;
  }

  destroy() {
    this.destroyed = true;
    clearTimeout(this.companionsTimer);
  }

  async load() {
    const backButton = this.onBack ? `<button type="button" class="civitai-button small civitai-hf-back">${icon("chevron-left")}<span>Back to results</span></button>` : "";
    this.container.innerHTML = `${backButton}<p class="civitai-loading">${spinner()}<span>Loading files…</span></p>`;
    this.bindBack();
    const settings = this.ui.settings;
    try {
      const data = await CivitaiDownloaderAPI.hfRepo({
        repo: this.repo,
        revision: this.revision,
        path_prefix: this.pathPrefix || undefined,
        hf_token: settings.hfToken,
      });
      if (this.destroyed) return;
      if (!data || !Array.isArray(data.files)) throw new Error("Invalid repo data received from the server.");
      this.data = data;
      if (typeof data.repo === "string" && data.repo) this.repo = data.repo; // follows HF repo renames
      if (typeof data.revision === "string" && data.revision) this.revision = data.revision;
      this.render();
    } catch (error) {
      if (this.destroyed) return;
      this.container.innerHTML = backButton;
      this.bindBack();
      const box = document.createElement("div");
      this.container.appendChild(box);
      renderErrorBlock(box, error, "Could not load the repo", { source: "hf" });
    }
  }

  bindBack() {
    this.container.querySelector(".civitai-hf-back")?.addEventListener("click", () => this.onBack?.());
  }

  render() {
    const d = this.data;
    const repoLink = safeUrl(d.url) || hfRepoUrl(this.repo);
    this.files = d.files
      .filter((f) => f && typeof f.path === "string" && f.path)
      .map((f) => ({ ...f, filename: typeof f.filename === "string" && f.filename ? f.filename : basename(f.path) }));

    // Group by folder path: root first, then alphabetical; files sorted by name.
    const groups = new Map();
    this.files.forEach((f, i) => {
      const dir = dirname(f.path);
      if (!groups.has(dir)) groups.set(dir, []);
      groups.get(dir).push(i);
    });
    const dirs = [...groups.keys()].sort((a, b) => (a === "" ? -1 : b === "" ? 1 : a.localeCompare(b)));
    const folders = this.ui.folders;

    const groupHtml = dirs.map((dir) => {
      const idxs = groups.get(dir).sort((a, b) => this.files[a].filename.localeCompare(this.files[b].filename));
      const anyAllowed = idxs.some((i) => this.files[i].allowed === true);
      const rowsHtml = idxs.map((i) => {
        const f = this.files[i];
        const id = nextUid("civitai-hf-file");
        const allowed = f.allowed === true;
        const size = positiveSize(f.size);
        return `
          <div class="civitai-file-row${allowed ? "" : " is-disabled"}" data-index="${i}">
            <input type="checkbox" class="civitai-checkbox civitai-file-check" id="${id}" data-index="${i}"${allowed ? "" : ` disabled title="Not a model file type"`}>
            <label for="${id}" class="civitai-file-name" title="${attr(f.path)}">${icon("file")}<span>${esc(f.filename)}</span></label>
            <span class="civitai-file-size">${esc(size ? formatBytes(size) : "")}</span>
            ${allowed
              ? `<select class="civitai-select civitai-folder-select" data-index="${i}" aria-label="${attr(`Save folder for ${f.filename}`)}">${folderOptionsHtml(folders, f.suggested_folder || "", { allowEmpty: !f.suggested_folder })}</select>`
              : `<span class="civitai-muted civitai-file-na">not a model file</span>`}
            <span class="civitai-file-status" data-index="${i}"></span>
          </div>`;
      }).join("");
      return `
        <details class="civitai-file-group"${anyAllowed ? " open" : ""}>
          <summary>${icon("folder")}<span class="civitai-file-group-name">${esc(dir ? dir + "/" : "(repo root)")}</span> <span class="civitai-muted">(${idxs.length})</span></summary>
          ${rowsHtml}
        </details>`;
    }).join("");

    const filterId = nextUid("civitai-hf-filter");
    this.container.innerHTML = `
      ${this.onBack ? `<button type="button" class="civitai-button small civitai-hf-back">${icon("chevron-left")}<span>Back to results</span></button>` : ""}
      <div class="civitai-hf-browser">
        <div class="civitai-hf-header">
          <span class="civitai-hf-avatar">${icon("hf")}</span>
          <div class="civitai-hf-header-info">
            <h4 title="${attr(this.repo)}">${esc(this.repo)} <span class="civitai-muted">@ ${esc(this.revision)}${this.pathPrefix ? ` / ${esc(this.pathPrefix)}` : ""}</span></h4>
            <div class="civitai-search-stats">
              <span title="Downloads">${icon("download")}${formatCount(d.downloads)}</span>
              <span title="Likes">${icon("thumbs-up")}${formatCount(d.likes)}</span>
              ${d.pipeline_tag ? `<span class="civitai-chip">${esc(d.pipeline_tag)}</span>` : ""}
              <span>${esc(`${this.files.length} files`)}</span>
            </div>
            <div class="civitai-state-badges">${repoBadgesHtml(d)}</div>
          </div>
          ${repoLink ? `<a href="${attr(repoLink)}" target="_blank" rel="noopener noreferrer" class="civitai-button small" title="Open on Hugging Face"><span>Open on Hugging Face</span>${icon("external-link")}</a>` : ""}
        </div>
        <div class="civitai-hf-toolbar">
          <label for="${filterId}" class="civitai-visually-hidden">Filter files</label>
          <input type="search" id="${filterId}" class="civitai-input civitai-hf-filter" placeholder="Filter files (e.g. fp8, vae, gguf)…" autocomplete="off" spellcheck="false">
          <button type="button" class="civitai-button small civitai-hf-select-suggested" title="Tick every model file (matching the filter) that has a suggested folder">Select all suggested</button>
          <button type="button" class="civitai-button small civitai-hf-select-none">Clear selection</button>
        </div>
        <div class="civitai-file-groups">${groupHtml || `<p class="civitai-empty">No files in this repo${this.pathPrefix ? " folder" : ""}.</p>`}</div>
        <div class="civitai-hf-companions" aria-live="polite"></div>
        <div class="civitai-hf-actions">
          <button type="button" class="civitai-button primary civitai-hf-download" disabled>${icon("download")}<span>Download selected (0 files)</span></button>
        </div>
        <div class="civitai-hf-results" aria-live="polite"></div>
      </div>`;

    this.bindBack();
    this.rows = this.files.map((file, i) => ({
      file,
      row: this.container.querySelector(`.civitai-file-row[data-index="${i}"]`),
      checkbox: this.container.querySelector(`.civitai-file-check[data-index="${i}"]`),
      select: this.container.querySelector(`.civitai-folder-select[data-index="${i}"]`),
      statusEl: this.container.querySelector(`.civitai-file-status[data-index="${i}"]`),
    }));
    this.pathIndex = new Map(this.files.map((f, i) => [f.path, i]));
    this.companionsEl = this.container.querySelector(".civitai-hf-companions");
    this.resultsEl = this.container.querySelector(".civitai-hf-results");
    this.downloadButton = this.container.querySelector(".civitai-hf-download");
    this.filterInput = this.container.querySelector(".civitai-hf-filter");

    const root = this.container.querySelector(".civitai-hf-browser");
    root.addEventListener("change", (event) => {
      const t = event.target;
      if (t.classList?.contains("civitai-file-check")) {
        const r = this.rows[Number(t.dataset.index)];
        if (r) this.companions?.syncFromRepo(r.file.path, t.checked);
        this.selectionChanged();
      }
    });
    this.filterInput.addEventListener("input", () => this.applyFilter());
    root.querySelector(".civitai-hf-select-suggested").addEventListener("click", () => this.selectSuggested());
    root.querySelector(".civitai-hf-select-none").addEventListener("click", () => {
      for (const r of this.rows) if (r.checkbox) r.checkbox.checked = false;
      this.selectionChanged();
    });
    this.downloadButton.addEventListener("click", () => this.download());
    this.updateSummary();
  }

  visible(r) {
    return r.row && !r.row.hidden;
  }

  applyFilter() {
    const q = this.filterInput.value.trim().toLowerCase();
    for (const r of this.rows) {
      if (r.row) r.row.hidden = !!q && !r.file.path.toLowerCase().includes(q);
    }
    for (const group of this.container.querySelectorAll(".civitai-file-group")) {
      const rows = group.querySelectorAll(".civitai-file-row");
      const shown = Array.from(rows).filter((el) => !el.hidden).length;
      group.hidden = shown === 0;
      if (q && shown) group.open = true;
    }
  }

  selectSuggested() {
    let n = 0;
    for (const r of this.rows) {
      if (r.checkbox && !r.checkbox.disabled && r.file.suggested_folder && this.visible(r)) {
        if (!r.checkbox.checked) n += 1;
        r.checkbox.checked = true;
        this.companions?.syncFromRepo(r.file.path, true);
      }
    }
    if (n === 0) this.ui.showToast("No more files with a suggested folder to select.", "info");
    this.selectionChanged();
  }

  checkedRows() {
    return this.rows.filter((r) => r.checkbox?.checked && !r.checkbox.disabled);
  }

  selectionChanged() {
    this.updateSummary();
    clearTimeout(this.companionsTimer);
    this.companionsTimer = setTimeout(() => this.refreshCompanions(), COMPANION_DEBOUNCE_MS);
  }

  /** Selected entries: hf files + catalog companions. */
  entries() {
    const out = this.checkedRows().map((r) => ({
      item: { source: "hf", repo: this.repo, revision: this.revision, path: r.file.path, folder: r.select?.value || "" },
      label: r.file.path,
      size: positiveSize(r.file.size),
      row: r,
    }));
    return out.concat(this.companions ? this.companions.getEntries() : []);
  }

  updateSummary() {
    if (!this.downloadButton) return;
    const entries = this.entries();
    let total = 0;
    let unknown = 0;
    for (const e of entries) {
      if (e.size) total += e.size;
      else unknown += 1;
    }
    const label = this.downloadButton.querySelector("span");
    label.textContent = `Download selected (${selectionSummary(entries.length, total, unknown)})`;
    this.downloadButton.disabled = entries.length === 0 || this.busy === true;
  }

  async refreshCompanions() {
    if (this.destroyed || !this.companionsEl) return;
    const linked = this.companions ? this.companions.sameRepoPaths() : new Set();
    const paths = this.checkedRows().map((r) => r.file.path).filter((p) => !linked.has(p)).sort();
    const key = paths.join("\n");
    if (key === this.companionsKey) return;
    this.companionsKey = key;
    const seq = ++this.companionsSeq;
    if (!paths.length) {
      this.companions = null;
      this.companionsEl.replaceChildren();
      this.updateSummary();
      return;
    }
    this.companionsEl.innerHTML = `<p class="civitai-loading">${spinner()}<span>Checking what else these files need…</span></p>`;
    try {
      const data = await CivitaiDownloaderAPI.companions({
        source: "hf",
        repo: this.repo,
        revision: this.revision,
        paths,
        hf_token: this.ui.settings.hfToken,
      });
      if (seq !== this.companionsSeq || this.destroyed) return;
      this.showCompanions(data);
    } catch (error) {
      if (seq !== this.companionsSeq || this.destroyed) return;
      this.companions = null;
      if (error?.status === 404) {
        this.companionsEl.replaceChildren(); // older backend: no companion route
      } else {
        this.companionsEl.innerHTML = "";
        const p = document.createElement("p");
        p.className = "civitai-hint";
        p.textContent = `Could not check companion files: ${error?.message || "unknown error"}`;
        this.companionsEl.appendChild(p);
      }
    }
    this.updateSummary();
  }

  showCompanions(data) {
    const prevState = this.companions?.getState() || null;
    const self = this;
    const repoLink = {
      seen: this.seenSameRepo,
      has: (path) => self.pathIndex.has(path) && !!self.rows[self.pathIndex.get(path)]?.checkbox && !self.rows[self.pathIndex.get(path)].checkbox.disabled,
      isChecked: (path) => !!self.rows[self.pathIndex.get(path)]?.checkbox?.checked,
      setChecked: (path, value) => {
        const r = self.rows[self.pathIndex.get(path)];
        if (r?.checkbox && !r.checkbox.disabled) r.checkbox.checked = !!value;
        self.updateSummary();
      },
    };
    this.companions = new CompanionsSection(this.ui, data, { onChange: () => this.updateSummary(), repoLink, prevState });
    const info = document.createElement("div");
    info.className = "civitai-companion-info";
    info.innerHTML = companionInfoHtml({ ...data, main_kind: null }); // main_kind is about Civitai files
    this.companionsEl.replaceChildren(info, this.companions.element);
    this.updateSummary();
  }

  async download() {
    const entries = this.entries();
    const missingFolder = entries.find((e) => e.item.source === "hf" && !e.item.folder);
    if (missingFolder) {
      this.ui.showToast(`Pick a save folder for ${missingFolder.label}.`, "error", 5000);
      missingFolder.row?.select?.focus();
      return;
    }
    // Download exactly what is on screen; a pending companion refresh runs again afterwards.
    const refreshPending = !!this.companionsTimer;
    clearTimeout(this.companionsTimer);
    this.companionsTimer = null;
    this.busy = true;
    this.downloadButton.disabled = true;
    const label = this.downloadButton.querySelector("span");
    const before = label.textContent;
    label.textContent = "Starting…";
    const opts = this.getOptions();
    try {
      const results = await submitDownloadEntries(this.ui, entries.map(({ item, label: l }) => ({ item, label: l })), {
        resultsContainer: this.resultsEl,
        numConnections: opts.numConnections,
        forceRedownload: opts.forceRedownload,
        source: "hf",
      });
      results.forEach(({ result }, i) => {
        const row = entries[i]?.row;
        if (!row?.statusEl) return;
        const status = result?.status;
        row.statusEl.className = `civitai-file-status ${status === "queued" ? "ok" : status === "exists" ? "info" : "error"}`;
        row.statusEl.textContent = status === "queued" ? "queued" : status === "exists" ? "installed" : "error";
        row.statusEl.title = status === "error" ? String(result?.error || "") : "";
      });
    } finally {
      this.busy = false;
      label.textContent = before;
      this.updateSummary();
      if (refreshPending) this.selectionChanged();
    }
  }
}
