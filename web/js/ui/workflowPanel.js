// "Workflow" panel (contracts W2-W4): the workflows in a Civitai / Hugging Face file (or the workflow on the
// canvas), the models they load (installed / downloadable / unknown), companion files, missing custom nodes,
// "Save workflow & download N models" and "Open on canvas".
// Every backend string is escaped; rows are addressed by index, never by backend strings.

import { CivitaiDownloaderAPI } from "../api/civitai.js";
import { escapeHtml as esc, escapeAttr as attr } from "../utils/sanitize.js";
import { formatBytes, positiveSize } from "../utils/format.js";
import { errorToastText, renderErrorBlock } from "../utils/errors.js";
import { openWorkflowOnCanvas, refreshWorkflowsSidebar, workflowTabsSupported } from "../utils/comfy.js";
import { icon, spinner, setButtonContent } from "./icons.js";
import { CompanionsSection, nextUid } from "./companionsSection.js";
import { submitDownloadEntries } from "./handlers/multiDownload.js";

const DOWNLOADABLE_KINDS = new Set(["catalog", "hf", "civitai"]);
const SOURCE_KIND_LABELS = { catalog: "Catalog", hf: "Hugging Face", civitai: "Civitai", link: "Link" };
const DEFAULT_SUBDIR = "civitai";

function toPositiveInt(value) {
  const n = Number(value);
  return Number.isInteger(n) && n > 0 ? n : null;
}

function str(value) {
  return typeof value === "string" ? value : value === null || value === undefined ? "" : String(value);
}

/** Split a workflow model name ("flux\\sub/x.safetensors") into {dir, base} with "/" separators. */
function splitModelName(name) {
  const parts = str(name).split(/[\\/]+/).filter((p) => p && p !== "." && p !== "..");
  const base = parts.pop() || "";
  return { dir: parts.join("/"), base };
}

/** A https link for a "link" source (shown as information only, never downloaded). */
function safeInfoLink(url) {
  if (typeof url !== "string") return null;
  try {
    const u = new URL(url.trim());
    if (u.protocol !== "https:" || u.username || u.password) return null;
    return u;
  } catch (_) {
    return null;
  }
}

function sizeText(total, unknown) {
  if (total > 0) return `${formatBytes(total)}${unknown ? "+" : ""}`;
  return unknown ? "size unknown" : "";
}

/** "Saved" results list (escaped). */
function renderSaveResults(container, saved) {
  if (!container) return;
  const labels = {
    saved: { text: "Saved", cls: "ok", icon: "check" },
    exists: { text: "Already exists", cls: "info", icon: "info" },
    error: { text: "Not saved", cls: "error", icon: "alert" },
  };
  container.innerHTML = `
    <h5 class="civitai-section-title">Saved workflows</h5>
    <ul class="civitai-result-list" role="list">
      ${saved.map((s) => {
        const status = typeof s?.status === "string" && labels[s.status] ? s.status : "error";
        const meta = labels[status];
        let detail = str(s?.path);
        if (status === "exists") detail = `${detail ? detail + " — " : ""}tick "Overwrite" to replace it${s?.suggested_name ? ` (or rename: ${str(s.suggested_name)})` : ""}`;
        if (status === "error") detail = str(s?.error || "Unknown error");
        const label = str(s?.name || s?.id || "workflow");
        return `<li class="civitai-result ${meta.cls}">
            ${icon(meta.icon)}
            <span class="civitai-result-status">${esc(meta.text)}</span>
            <span class="civitai-result-label" title="${attr(label)}">${esc(label)}</span>
            <span class="civitai-result-detail" title="${attr(detail)}">${esc(detail)}</span>
          </li>`;
      }).join("")}
    </ul>`;
}

export class WorkflowPanel {
  /**
   * opts:
   *   source       W1 source ({source: "civitai"|"hf"|"graph", ...})
   *   mode         "full" (save + download + open) | "canvas" (download only)
   *   title        heading shown above the panel (optional)
   *   getOptions   () => {numConnections, forceRedownload}
   *   onUnsupported()  the backend has no workflow routes (404): the caller falls back to the old flow
   */
  constructor(ui, container, { source, mode = "full", title = "", getOptions = null, onUnsupported = null } = {}) {
    this.ui = ui;
    this.container = container;
    this.source = source;
    this.mode = mode === "canvas" ? "canvas" : "full";
    this.title = title;
    this.getOptions = getOptions || (() => ({ numConnections: ui.settings.numConnections, forceRedownload: false }));
    this.onUnsupported = onUnsupported;
    this.data = null;
    this.workflows = [];
    this.models = [];
    this.modelRows = [];
    this.workflowRows = [];
    this.companions = null;
    this.savedPaths = new Map(); // workflow id -> "workflows/<subdir>/<name>.json"
    this.busy = false;
    this.destroyed = false;
    this.seq = 0;
  }

  destroy() {
    this.destroyed = true;
  }

  tokens() {
    const s = this.ui.settings;
    return { api_key: s.apiKey, hf_token: s.hfToken, civitai_host: s.civitaiHost };
  }

  errorSource() {
    return this.source?.source === "hf" ? "hf" : "civitai";
  }

  async load() {
    const seq = (this.seq += 1);
    this.container.innerHTML = `<p class="civitai-loading">${spinner()}<span>${this.mode === "canvas" ? "Checking the workflow…" : "Reading the workflow…"}</span></p>`;
    let data;
    try {
      data = await CivitaiDownloaderAPI.workflowInspect({ ...this.source, ...this.tokens() });
      if (this.destroyed || seq !== this.seq) return;
      if (!data || typeof data !== "object" || !Array.isArray(data.workflows)) throw new Error("Invalid workflow data received from the server.");
    } catch (error) {
      if (this.destroyed || seq !== this.seq) return;
      if (error?.routeMissing) {
        this.ui.workflowSupport = false;
        if (this.onUnsupported) {
          this.onUnsupported();
          return;
        }
        renderErrorBlock(this.container, { message: "This Civicomfy server has no workflow support. Update Civicomfy and restart ComfyUI." });
        return;
      }
      renderErrorBlock(this.container, error, "Could not read the workflow", { source: this.errorSource() });
      return;
    }
    this.ui.workflowSupport = true;
    this.data = data;
    this.render();
  }

  // --- Rendering ---

  render() {
    const d = this.data;
    this.workflows = d.workflows.filter((w) => w && typeof w === "object");
    this.models = (Array.isArray(d.models) ? d.models : []).filter((m) => m && typeof m === "object");
    const missingNodes = (Array.isArray(d.missing_nodes) ? d.missing_nodes : []).filter((n) => n && typeof n === "object");
    const warnings = (Array.isArray(d.warnings) ? d.warnings : []).filter((w) => w !== null && w !== undefined && str(w).trim());
    const full = this.mode === "full";
    const subdirId = nextUid("civitai-wf-subdir");
    const overwriteId = nextUid("civitai-wf-overwrite");

    this.container.innerHTML = `
      <div class="civitai-workflow-panel">
        ${this.title ? `<h4 class="civitai-workflow-title">${icon("layers")}<span>${esc(this.title)}</span></h4>` : ""}
        ${warnings.length ? `<ul class="civitai-warning-list" role="list">${warnings.map((w) => `<li>${icon("alert")}<span>${esc(str(w))}</span></li>`).join("")}</ul>` : ""}
        <h5 class="civitai-section-title">${this.mode === "canvas" ? "Workflow" : this.workflows.length === 1 ? "Workflow in this file" : `Workflows in this file (${this.workflows.length})`}</h5>
        <div class="civitai-pick-list civitai-wf-list">${this.workflowsHtml()}</div>
        <h5 class="civitai-section-title">Models this workflow needs</h5>
        <div class="civitai-wf-models-summary civitai-hint"></div>
        <div class="civitai-pick-list civitai-wf-models">${this.modelsHtml()}</div>
        <div class="civitai-wf-companions"></div>
        ${missingNodes.length ? `
          <h5 class="civitai-section-title">Missing custom nodes</h5>
          <p class="civitai-hint">Install these with ComfyUI-Manager (Civicomfy doesn't install custom nodes), then restart ComfyUI.</p>
          <ul class="civitai-wf-nodes" role="list">
            ${missingNodes.map((n) => {
              const count = toPositiveInt(n.count);
              return `<li><code>${esc(str(n.type) || "unknown node")}</code>${count && count > 1 ? ` <span class="civitai-muted">× ${count}</span>` : ""}</li>`;
            }).join("")}
          </ul>` : ""}
        ${full ? `
          <div class="civitai-form-row civitai-wf-options">
            <div class="civitai-form-group">
              <label for="${subdirId}">Save into workflows subfolder</label>
              <input type="text" id="${subdirId}" class="civitai-input civitai-wf-subdir" value="${attr(DEFAULT_SUBDIR)}" placeholder="(workflows root)" autocomplete="off" spellcheck="false" maxlength="64">
              <p class="civitai-hint">Saved to your ComfyUI workflows folder, so it shows up in the Workflows sidebar.</p>
            </div>
            <div class="civitai-form-group inline civitai-wf-overwrite-group">
              <input type="checkbox" id="${overwriteId}" class="civitai-checkbox civitai-wf-overwrite">
              <label for="${overwriteId}">Overwrite a workflow with the same name</label>
            </div>
          </div>` : ""}
        <div class="civitai-hf-actions civitai-wf-actions">
          <button type="button" class="civitai-button primary civitai-wf-primary">${icon("download")}<span></span></button>
          ${this.mode === "canvas" ? `<button type="button" class="civitai-button secondary civitai-wf-recheck">${icon("retry")}<span>Check again</span></button>` : ""}
        </div>
        <div class="civitai-wf-save-results" aria-live="polite"></div>
        <div class="civitai-hf-results civitai-wf-download-results" aria-live="polite"></div>
      </div>`;

    const q = (sel) => this.container.querySelector(sel);
    this.primaryButton = q(".civitai-wf-primary");
    this.subdirInput = q(".civitai-wf-subdir");
    this.overwriteCheckbox = q(".civitai-wf-overwrite");
    this.saveResultsEl = q(".civitai-wf-save-results");
    this.downloadResultsEl = q(".civitai-wf-download-results");
    this.modelsSummaryEl = q(".civitai-wf-models-summary");

    this.workflowRows = this.workflows.map((w, idx) => ({
      workflow: w,
      checkbox: q(`.civitai-wf-check[data-index="${idx}"]`),
      openButton: q(`.civitai-wf-open[data-index="${idx}"]`),
    }));
    this.modelRows = this.models.map((m, idx) => ({
      model: m,
      row: q(`.civitai-wf-model[data-index="${idx}"]`),
      checkbox: q(`.civitai-wf-model-check[data-index="${idx}"]`),
      select: q(`.civitai-wf-source-select[data-index="${idx}"]`),
      sizeEl: q(`.civitai-wf-model-size[data-index="${idx}"]`),
      sources: this.downloadableSources(m),
    }));

    const companions = Array.isArray(d.companions) ? d.companions : [];
    if (companions.length) {
      this.companions = new CompanionsSection(this.ui, { companions, family: null }, { onChange: () => this.updateSummary() });
      q(".civitai-wf-companions").appendChild(this.companions.element);
    } else {
      this.companions = null;
    }

    q(".civitai-wf-list")?.addEventListener("change", () => this.updateModelVisibility());
    q(".civitai-wf-list")?.addEventListener("click", (event) => {
      const button = event.target.closest(".civitai-wf-open");
      if (button) this.openOnCanvas(Number(button.dataset.index), button);
    });
    q(".civitai-wf-models")?.addEventListener("change", (event) => {
      const t = event.target;
      const row = this.modelRows[Number(t?.dataset?.index)];
      if (row && t.classList.contains("civitai-wf-source-select")) this.updateRowSize(row);
      this.updateSummary();
    });
    q(".civitai-wf-models")?.addEventListener("click", (event) => {
      const button = event.target.closest(".civitai-wf-search");
      if (!button) return;
      const row = this.modelRows[Number(button.dataset.index)];
      if (row) this.searchFor(row.model, button.dataset.target === "hf" ? "huggingface" : "civitai");
    });
    this.primaryButton.addEventListener("click", () => this.primaryAction());
    // The panel lives inside the Download form: Enter in its fields must not submit that form.
    this.container.querySelector(".civitai-workflow-panel")?.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && event.target instanceof HTMLInputElement) event.preventDefault();
    });
    q(".civitai-wf-recheck")?.addEventListener("click", () => this.ui.analyzeCurrentWorkflow?.());

    this.modelRows.forEach((row) => this.updateRowSize(row));
    this.updateModelVisibility();
  }

  workflowsHtml() {
    if (!this.workflows.length) return `<p class="civitai-hint">No workflow found in this file.</p>`;
    const full = this.mode === "full";
    const multi = this.workflows.length > 1;
    return this.workflows.map((w, idx) => {
      const id = nextUid("civitai-wf");
      const failed = !!w.error;
      const nodes = Number(w.node_count);
      const meta = [
        w.filename && str(w.filename) !== str(w.name) ? `<span title="File">${icon("file")}${esc(str(w.filename))}</span>` : "",
        Number.isFinite(nodes) && nodes >= 0 ? `<span>${esc(`${nodes} node${nodes === 1 ? "" : "s"}`)}</span>` : "",
        positiveSize(w.size) ? `<span>${esc(formatBytes(w.size))}</span>` : "",
        w.format === "api" ? `<span class="civitai-chip" title="API-format workflow: opens as a new graph, node layout is generated">API format</span>` : "",
      ].filter(Boolean).join("");
      const checkbox = full && multi
        ? `<input type="checkbox" class="civitai-checkbox civitai-wf-check" id="${id}" data-index="${idx}"${failed ? " disabled" : " checked"}>`
        : `<span class="civitai-wf-icon">${icon(failed ? "alert" : "file")}</span>`;
      const canOpen = !failed && (this.mode === "full" ? !!w.id : false);
      return `
        <div class="civitai-pick-row${failed ? " is-disabled" : ""}" data-index="${idx}">
          ${checkbox}
          <div class="civitai-pick-main">
            <label${full && multi ? ` for="${id}"` : ""} class="civitai-pick-label">
              <strong title="${attr(str(w.name || w.filename))}">${esc(str(w.name || w.filename) || "Untitled workflow")}</strong>
            </label>
            ${meta ? `<div class="civitai-pick-meta">${meta}</div>` : ""}
            ${failed ? `<p class="civitai-error-text">${esc(str(w.error))}</p>` : ""}
          </div>
          <div class="civitai-pick-control">
            ${canOpen ? `<button type="button" class="civitai-button small civitai-wf-open" data-index="${idx}" title="Open this workflow in a new tab on the canvas">${icon("external-link")}<span>Open on canvas</span></button>` : ""}
          </div>
        </div>`;
    }).join("");
  }

  /** Sources that can be queued through /civicomfy/download_files. */
  downloadableSources(model) {
    const sources = Array.isArray(model?.sources) ? model.sources : [];
    return sources.filter((s) => s && typeof s === "object" && DOWNLOADABLE_KINDS.has(s.kind) && this.itemFor(model, s));
  }

  sourceLabel(s) {
    const bits = [str(s.label) || SOURCE_KIND_LABELS[s.kind] || str(s.kind)];
    const size = positiveSize(s.size);
    if (size) bits.push(formatBytes(size));
    return bits.join(" • ");
  }

  modelsHtml() {
    if (!this.models.length) return `<p class="civitai-hint">This workflow doesn't load any model files.</p>`;
    return this.models.map((m, idx) => {
      const id = nextUid("civitai-wf-model");
      const sources = this.downloadableSources(m);
      const installed = m.installed === true || m.status === "installed";
      const downloadable = !installed && sources.length > 0;
      const unknown = !installed && !downloadable;
      const usedBy = (Array.isArray(m.used_by) ? m.used_by : []).map(str).filter(Boolean);
      const links = (Array.isArray(m.sources) ? m.sources : []).filter((s) => s && s.kind === "link");
      const linkHtml = links.map((s) => {
        const u = safeInfoLink(s.url);
        const text = str(s.label) || (u ? u.hostname : str(s.url));
        return u
          ? `<a href="${attr(u.href)}" target="_blank" rel="noopener noreferrer nofollow" title="${attr(u.href)}">${icon("external-link")}${esc(text)}</a>`
          : `<span>${esc(text)}</span>`;
      }).join("");
      const hint = str(m.search_hint) || splitModelName(m.name).base;

      let control = "";
      if (downloadable) {
        control = sources.length > 1
          ? `<select class="civitai-select civitai-wf-source-select" data-index="${idx}" aria-label="${attr(`Download source for ${str(m.name)}`)}">
               ${sources.map((s, i) => `<option value="${i}"${i === 0 ? " selected" : ""}>${esc(this.sourceLabel(s))}</option>`).join("")}
             </select>`
          : `<span class="civitai-variant-single">${esc(this.sourceLabel(sources[0]))}</span>`;
      } else if (unknown) {
        control = `
          <div class="civitai-wf-search-buttons">
            <button type="button" class="civitai-button small civitai-wf-search" data-index="${idx}" data-target="civitai" title="${attr(`Search Civitai for “${hint}”`)}">${icon("search")}<span>Search Civitai</span></button>
            <button type="button" class="civitai-button small civitai-wf-search" data-index="${idx}" data-target="hf" title="${attr(`Search Hugging Face for “${hint}”`)}">${icon("hf")}<span>Search Hugging Face</span></button>
          </div>`;
      }

      return `
        <div class="civitai-pick-row civitai-wf-model${installed ? " is-installed" : ""}" data-index="${idx}">
          <input type="checkbox" class="civitai-checkbox civitai-wf-model-check" id="${id}" data-index="${idx}"${downloadable ? " checked" : " disabled"}${installed ? ` checked title="Already installed"` : unknown ? ` title="No download source known"` : ""}>
          <div class="civitai-pick-main">
            <label for="${id}" class="civitai-pick-label">
              <strong title="${attr(str(m.name))}">${esc(str(m.name) || "unnamed model")}</strong>
              ${installed
                ? `<span class="civitai-chip ok" title="${attr(str(m.installed_path))}">${icon("check")}Installed</span>`
                : downloadable ? `<span class="civitai-chip missing">Missing</span>` : `<span class="civitai-chip required">Unknown source</span>`}
            </label>
            <div class="civitai-pick-meta">
              <span title="Folder">${icon("folder")}${esc(str(m.folder) || "unknown folder")}</span>
              ${usedBy.length ? `<span title="${attr(`Used by: ${usedBy.join(", ")}`)}">${icon("layers")}${esc(usedBy.slice(0, 3).join(", "))}${usedBy.length > 3 ? esc(` +${usedBy.length - 3}`) : ""}</span>` : ""}
              ${downloadable ? `<span class="civitai-wf-model-size" data-index="${idx}"></span>` : ""}
              ${installed && m.installed_path ? `<span class="civitai-wf-path" title="${attr(str(m.installed_path))}">${esc(str(m.installed_path))}</span>` : ""}
              ${linkHtml ? `<span class="civitai-wf-links">${linkHtml}</span>` : ""}
            </div>
            ${unknown && !links.length ? `<p class="civitai-hint">No known download source. Search for it, or check where the workflow's author got it.</p>` : ""}
            ${unknown && links.length ? `<p class="civitai-hint">The workflow links to a site Civicomfy doesn't download from: get it there.</p>` : ""}
          </div>
          <div class="civitai-pick-control">${control}</div>
        </div>`;
    }).join("");
  }

  selectedSource(row) {
    if (!row.sources.length) return null;
    const i = row.select ? Number(row.select.value) : 0;
    return row.sources[Number.isInteger(i) && row.sources[i] ? i : 0];
  }

  updateRowSize(row) {
    if (!row.sizeEl) return;
    const s = this.selectedSource(row);
    const size = positiveSize(s?.size);
    row.sizeEl.textContent = size ? formatBytes(size) : "size unknown";
  }

  selectedWorkflowIds() {
    return this.workflowRows
      .filter((r) => !r.workflow.error && (!r.checkbox || r.checkbox.checked))
      .map((r) => str(r.workflow.id))
      .filter(Boolean);
  }

  /** Models used only by unticked workflows are hidden (and not downloaded). */
  updateModelVisibility() {
    const selected = new Set(this.selectedWorkflowIds());
    const filter = this.mode === "full" && this.workflowRows.some((r) => r.checkbox);
    for (const row of this.modelRows) {
      const wfs = (Array.isArray(row.model.workflows) ? row.model.workflows : []).map(str);
      const visible = !filter || !wfs.length || wfs.some((id) => selected.has(id));
      if (row.row) row.row.hidden = !visible;
      row.visible = visible;
    }
    this.updateSummary();
  }

  /** C7 item for a model source; null when it isn't usable. */
  itemFor(model, s) {
    const { dir, base } = splitModelName(model.name);
    const folder = str(model.folder);
    let item = null;
    if (s.kind === "catalog" && str(s.variant_id)) {
      item = { source: "catalog", variant_id: str(s.variant_id) };
    } else if (s.kind === "hf" && str(s.repo) && str(s.path)) {
      item = { source: "hf", repo: str(s.repo), revision: str(s.revision) || "main", path: str(s.path) };
      // The workflow refers to the file by this name: keep it.
      if (base) item.filename = base;
    } else if (s.kind === "civitai" && toPositiveInt(s.model_version_id)) {
      item = { source: "civitai", model_version_id: toPositiveInt(s.model_version_id), file_id: toPositiveInt(s.file_id) };
      if (base) item.filename = base;
    }
    if (!item) return null;
    if (folder) item.folder = folder;
    if (dir) item.subdir = dir;
    return item;
  }

  /** [{item, label, size}] for the ticked, visible models plus companions. */
  entries() {
    const out = [];
    for (const row of this.modelRows) {
      if (row.visible === false || !row.checkbox?.checked || row.checkbox.disabled) continue;
      const s = this.selectedSource(row);
      const item = s ? this.itemFor(row.model, s) : null;
      if (!item) continue;
      out.push({ item, label: str(row.model.name) || "model", size: positiveSize(s.size) });
    }
    return this.companions ? out.concat(this.companions.getEntries()) : out;
  }

  updateSummary() {
    if (!this.primaryButton) return;
    const entries = this.entries();
    let total = 0;
    let unknown = 0;
    for (const e of entries) {
      if (e.size) total += e.size;
      else unknown += 1;
    }
    const n = entries.length;
    const size = sizeText(total, unknown);
    const models = `${n} model${n === 1 ? "" : "s"}${size ? ` (${size})` : ""}`;
    const label = this.mode === "canvas"
      ? (n ? `Download ${models}` : "Nothing to download")
      : (n ? `Save workflow & download ${models}` : "Save workflow");
    const span = this.primaryButton.querySelector("span");
    if (span && !this.busy) span.textContent = label;
    const noWorkflows = this.mode === "full" && this.selectedWorkflowIds().length === 0;
    if (!this.busy) this.primaryButton.disabled = this.mode === "canvas" ? n === 0 : noWorkflows;

    if (this.modelsSummaryEl) {
      const visible = this.modelRows.filter((r) => r.visible !== false);
      const installed = visible.filter((r) => r.model.installed === true || r.model.status === "installed").length;
      const unknownCount = visible.filter((r) => !(r.model.installed === true || r.model.status === "installed") && !r.sources.length).length;
      const missing = visible.length - installed - unknownCount;
      this.modelsSummaryEl.textContent = visible.length
        ? `${installed} installed, ${missing} to download, ${unknownCount} without a known source.`
        : "";
    }
  }

  // --- Actions ---

  searchFor(model, target) {
    const hint = str(model.search_hint) || splitModelName(model.name).base.replace(/\.[A-Za-z0-9]+$/, "");
    this.ui.searchForHint?.(hint, target);
  }

  async primaryAction() {
    if (this.busy) return;
    const opts = this.getOptions?.() || {};
    const entries = this.entries();
    this.busy = true;
    this.primaryButton.disabled = true;
    const span = this.primaryButton.querySelector("span");
    this.primaryButton.innerHTML = spinner();
    this.primaryButton.appendChild(span);
    span.textContent = this.mode === "canvas" ? "Starting downloads…" : "Saving…";
    try {
      if (this.mode === "full") {
        const ok = await this.save();
        if (!ok) return;
      }
      if (entries.length) {
        span.textContent = "Starting downloads…";
        await submitDownloadEntries(this.ui, entries.map(({ item, label }) => ({ item, label })), {
          resultsContainer: this.downloadResultsEl,
          numConnections: opts.numConnections,
          forceRedownload: opts.forceRedownload,
          source: this.errorSource(),
        });
      }
    } finally {
      this.busy = false;
      setButtonContent(this.primaryButton, "download", " ");
      this.updateSummary();
    }
  }

  /** POST /civicomfy/workflow/save. Returns false when nothing could be saved (downloads are skipped then). */
  async save() {
    let subdir = str(this.subdirInput?.value).trim().replace(/^[\\/]+|[\\/]+$/g, "");
    if (/[\\/]/.test(subdir) || subdir === "." || subdir === "..") {
      this.ui.showToast("Use a single folder name for the workflows subfolder (no slashes).", "error", 5000);
      this.subdirInput?.focus();
      return false;
    }
    const ids = this.selectedWorkflowIds();
    if (!ids.length) {
      this.ui.showToast("No workflow to save.", "error");
      return false;
    }
    const body = { ...this.source, workflow_ids: ids, subdir, overwrite: !!this.overwriteCheckbox?.checked, ...this.tokens() };
    let response;
    try {
      response = await CivitaiDownloaderAPI.workflowSave(body);
    } catch (error) {
      if (this.destroyed) return false;
      if (error?.routeMissing) this.ui.workflowSupport = false;
      renderErrorBlock(this.saveResultsEl, error, "Could not save the workflow", { source: this.errorSource() });
      this.ui.showToast(errorToastText(error, "Could not save the workflow", { source: this.errorSource() }), "error", 7000);
      return false;
    }
    const saved = (Array.isArray(response?.saved) ? response.saved : []).filter((s) => s && typeof s === "object");
    renderSaveResults(this.saveResultsEl, saved);
    let count = 0;
    for (const s of saved) {
      // An identical file already in the workflows folder is the saved file too: open its tab, not a copy.
      const onDisk = s.status === "saved" || (s.status === "exists" && s.identical === true);
      if (onDisk && typeof s.path === "string" && s.id !== undefined) this.savedPaths.set(str(s.id), s.path);
      if (s.status === "saved") count += 1;
    }
    if (count) {
      const refreshed = await refreshWorkflowsSidebar();
      this.ui.showToast(`Saved ${count} workflow${count === 1 ? "" : "s"}${refreshed ? ": find it in the Workflows sidebar" : " (refresh the Workflows sidebar to see it)"}.`, "success", 5000);
    } else if (saved.some((s) => s.status === "exists")) {
      this.ui.showToast("A workflow with that name already exists. Tick \"Overwrite\" to replace it.", "info", 6000);
    }
    // A failed save of every workflow skips the downloads; "exists" still downloads the models.
    return saved.some((s) => s.status === "saved" || s.status === "exists");
  }

  async openOnCanvas(index, button) {
    const row = this.workflowRows[index];
    const id = str(row?.workflow?.id);
    if (!row || !id || this.opening) return;
    this.opening = true;
    if (button) button.disabled = true;
    try {
      let content;
      try {
        content = await CivitaiDownloaderAPI.workflowContent(id);
      } catch (error) {
        if (error?.status === 404 && !error.routeMissing) {
          this.ui.showToast("The server forgot this workflow (it keeps them for about 30 minutes). Reloading it…", "info", 5000);
          this.load();
          return;
        }
        this.ui.showToast(errorToastText(error, "Could not open the workflow"), "error", 7000);
        return;
      }
      if (this.destroyed) return;
      const name = str(content?.name || row.workflow.name || row.workflow.filename);
      const result = await openWorkflowOnCanvas(content?.workflow, name, {
        savedPath: this.savedPaths.get(id) || null,
        confirmReplace: workflowTabsSupported() ? null : () => this.ui.confirm({
          title: "Replace the current workflow?",
          message: "This ComfyUI version opens the workflow in place of the one on the canvas. Unsaved changes there are lost.",
          confirmLabel: "Open workflow",
        }),
      });
      if (!result.opened) return;
      this.ui.showToast(`Opened “${result.name}” on the canvas.`, "success", 4000);
      this.ui.closeModal();
    } catch (error) {
      this.ui.showToast(errorToastText(error, "Could not open the workflow"), "error", 7000);
    } finally {
      this.opening = false;
      if (button) button.disabled = false;
    }
  }
}

/** True for Civitai model types that are workflows. */
export function isWorkflowType(type) {
  const t = str(type).toLowerCase().replace(/[\s_-]+/g, "");
  return t === "workflows" || t === "comfyworkflows" || t === "workflow";
}

/** True for a Hugging Face path that can hold a workflow (.json or .zip). */
export function isWorkflowPath(path) {
  return /\.(json|zip)$/i.test(str(path));
}

