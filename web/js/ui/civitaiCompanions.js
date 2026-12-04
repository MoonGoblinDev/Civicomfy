// Civitai preview add-on (contract C6 /civicomfy/companions): "Files in this version", "Needed to run",
// the high/low-noise pair offer and warnings. Produces C7 items for /civicomfy/download_files.
//
// Form options in this mode:
//   - "Save to folder" is kept in sync with the primary file's folder select (both directions).
//   - Subfolder applies to the primary file and to every other version file saved in the same folder
//     (e.g. a LoRA pack); companions and files in other folders go to their folder root.
//   - Custom filename applies to the primary file only.
//   - Force re-download applies to the whole request (C7 force_redownload is request-wide).

import { CivitaiDownloaderAPI } from "../api/civitai.js";
import { escapeHtml as esc, escapeAttr as attr } from "../utils/sanitize.js";
import { formatBytes, positiveSize, selectionSummary } from "../utils/format.js";
import { errorToastText } from "../utils/errors.js";
import { icon, spinner } from "./icons.js";
import { CompanionsSection, companionInfoHtml, folderOptionsHtml, nextUid } from "./companionsSection.js";
import { submitDownloadEntries } from "./handlers/multiDownload.js";

function toPositiveInt(value) {
  const n = Number(value);
  return Number.isInteger(n) && n > 0 ? n : null;
}

const PAIR_ROLE_LABELS = { low_noise: "LOW-noise", high_noise: "HIGH-noise" };

export class CivitaiCompanionsPanel {
  /**
   * data: C6 response. details: the /civitai/get_model_details result shown in the preview.
   * opts.onChange(): selection changed (update the submit label).
   */
  constructor(ui, container, data, details, { onChange = null } = {}) {
    this.ui = ui;
    this.container = container;
    this.data = data;
    this.details = details;
    this.onChange = onChange;
    this.modelId = toPositiveInt(details?.model_id);
    this.versionId = toPositiveInt(details?.version_id);
    this.files = (Array.isArray(data?.version_files) ? data.version_files : [])
      .filter((f) => f && typeof f === "object" && toPositiveInt(f.file_id));
    this.pair = data?.pair && toPositiveInt(data.pair.version_id) ? data.pair : null;
    this.pairFile = null; // {file_id, name, size} once fetched
    this.pairPromise = null;
    this.destroyed = false;
    this.render();
  }

  destroy() {
    this.destroyed = true;
  }

  /** True when the version file list is usable for the multi-file flow. */
  get usable() {
    return this.files.length > 0 && !!this.versionId;
  }

  primaryIndex() {
    const i = this.files.findIndex((f) => f.is_primary === true);
    return i >= 0 ? i : 0;
  }

  render() {
    const primary = this.primaryIndex();
    const filesHtml = this.files.map((f, idx) => {
      const id = nextUid("civitai-vfile");
      const installed = f.installed === true;
      const isWorkflow = f.is_workflow === true;
      const allowed = f.allowed !== false && !isWorkflow;
      const isPrimary = idx === primary;
      const checked = allowed && !installed && (isPrimary || f.required === true);
      const sizeBytes = positiveSize(f.size_kb) ? f.size_kb * 1024 : null;
      const fmt = [f.fp ? String(f.fp).toUpperCase() : "", f.format || ""].filter(Boolean).join(" • ");
      return `
        <div class="civitai-pick-row${installed ? " is-installed" : ""}${allowed ? "" : " is-disabled"}" data-index="${idx}">
          <input type="checkbox" class="civitai-checkbox civitai-vfile-check" id="${id}" data-index="${idx}"${checked ? " checked" : ""}${allowed ? "" : ` disabled title="${isWorkflow ? "Workflow file: use the workflow section below" : "This file type can't be saved into a model folder"}"`}>
          <div class="civitai-pick-main">
            <label for="${id}" class="civitai-pick-label">
              <strong title="${attr(f.name || "")}">${esc(f.name || "unnamed file")}</strong>
              ${isPrimary ? `<span class="civitai-chip primary">Main file</span>` : ""}
              ${f.type ? `<span class="civitai-chip">${esc(f.type)}</span>` : ""}
              ${isWorkflow ? `<span class="civitai-chip workflow">Workflow</span>` : ""}
              ${f.required === true && !isPrimary ? `<span class="civitai-chip required">Required</span>` : ""}
              ${installed ? `<span class="civitai-chip ok" title="${attr(f.installed_path || "")}">${icon("check")}Installed</span>` : ""}
            </label>
            <div class="civitai-pick-meta">
              <span>${esc(sizeBytes ? formatBytes(sizeBytes) : "size unknown")}</span>
              ${fmt ? `<span>${esc(fmt)}</span>` : ""}
            </div>
          </div>
          <div class="civitai-pick-control">
            ${allowed ? `<select class="civitai-select civitai-folder-select civitai-vfile-folder" data-index="${idx}" aria-label="${attr(`Save folder for ${f.name || "file"}`)}">${folderOptionsHtml(this.ui.folders, f.folder || "", { allowEmpty: !f.folder })}</select>` : ""}
          </div>
        </div>`;
    }).join("");

    const pairId = nextUid("civitai-pair");
    const pairRole = PAIR_ROLE_LABELS[this.pair?.role] || (this.pair?.role ? String(this.pair.role).replace(/_/g, " ") : "paired");
    const pairHtml = this.pair ? `
      <div class="civitai-pair-offer">
        <input type="checkbox" class="civitai-checkbox civitai-pair-check" id="${pairId}">
        <label for="${pairId}">Also get the <strong>${esc(pairRole)}</strong> version <span class="civitai-muted">(${esc(this.pair.name || `version ${this.pair.version_id}`)})</span></label>
        <span class="civitai-pair-status civitai-muted"></span>
      </div>` : "";

    this.container.innerHTML = `
      <div class="civitai-companion-panel">
        <div class="civitai-companion-info">${companionInfoHtml(this.data)}</div>
        <h5 class="civitai-section-title">Files in this version</h5>
        <div class="civitai-pick-list civitai-version-files">${filesHtml || `<p class="civitai-hint">No downloadable files listed.</p>`}</div>
        ${pairHtml}
        <div class="civitai-companions-slot"></div>
        <div class="civitai-hf-results" aria-live="polite"></div>
      </div>`;

    this.rows = this.files.map((f, idx) => ({
      file: f,
      checkbox: this.container.querySelector(`.civitai-vfile-check[data-index="${idx}"]`),
      select: this.container.querySelector(`.civitai-vfile-folder[data-index="${idx}"]`),
    }));
    this.resultsEl = this.container.querySelector(".civitai-hf-results");
    this.pairCheckbox = this.container.querySelector(".civitai-pair-check");
    this.pairStatus = this.container.querySelector(".civitai-pair-status");

    this.section = new CompanionsSection(this.ui, this.data, { onChange: () => this.changed() });
    this.container.querySelector(".civitai-companions-slot").appendChild(this.section.element);

    this.container.querySelector(".civitai-version-files")?.addEventListener("change", (event) => {
      const t = event.target;
      const idx = Number(t?.dataset?.index);
      if (t.classList.contains("civitai-vfile-folder") && idx === this.primaryIndex() && t.value) {
        this.ui.setDownloadFolder(t.value); // keep "Save to folder" in sync
      }
      this.changed();
    });
    this.pairCheckbox?.addEventListener("change", () => {
      if (this.pairCheckbox.checked) this.loadPairFile();
      this.changed();
    });
  }

  changed() {
    this.onChange?.();
  }

  primaryFolder() {
    return this.rows[this.primaryIndex()]?.select?.value || "";
  }

  /** Called when the form's "Save to folder" select changes. */
  setPrimaryFolder(folder) {
    const sel = this.rows[this.primaryIndex()]?.select;
    if (!sel || !folder || sel.value === folder) return;
    if (!Array.from(sel.options).some((o) => o.value === folder)) {
      const opt = document.createElement("option");
      opt.value = folder;
      opt.textContent = folder;
      sel.appendChild(opt);
    }
    sel.value = folder;
    this.changed();
  }

  /** Fetch the sibling version's primary file (id + size) via /civitai/get_model_details. */
  loadPairFile() {
    if (this.pairFile || this.pairPromise) return this.pairPromise;
    const settings = this.ui.settings;
    if (this.pairStatus) this.pairStatus.innerHTML = `${spinner()}`;
    this.pairPromise = CivitaiDownloaderAPI.getModelDetails({
      model_url_or_id: String(this.modelId ?? this.details?.model_id ?? ""),
      model_version_id: Number(this.pair.version_id),
      api_key: settings.apiKey,
      civitai_host: settings.civitaiHost,
    }).then((res) => {
      const fid = toPositiveInt(res?.file_info?.id);
      if (!res || res.success === false || !fid) throw new Error(res?.error || "No downloadable file in the paired version.");
      this.pairFile = {
        file_id: fid,
        name: String(res.file_info.name || `version ${this.pair.version_id}`),
        size: positiveSize(res.file_info.size_kb) ? res.file_info.size_kb * 1024 : null,
      };
      if (this.pairStatus) this.pairStatus.textContent = `${this.pairFile.name}${this.pairFile.size ? ` • ${formatBytes(this.pairFile.size)}` : ""}`;
      this.changed();
      return this.pairFile;
    }).catch((error) => {
      this.pairPromise = null;
      if (this.destroyed) return null;
      if (this.pairCheckbox) this.pairCheckbox.checked = false;
      if (this.pairStatus) this.pairStatus.textContent = "";
      this.ui.showToast(errorToastText(error, "Could not load the paired version"), "error", 6000);
      this.changed();
      return null;
    });
    return this.pairPromise;
  }

  /**
   * Entries for /civicomfy/download_files. opts: {subdir, filename} from the form.
   * Returns [{item, label, size}].
   */
  entries({ subdir = "", filename = "" } = {}) {
    const primary = this.primaryIndex();
    const primaryFolder = this.primaryFolder();
    const out = [];
    this.rows.forEach((r, idx) => {
      if (!r.checkbox?.checked || r.checkbox.disabled) return;
      const folder = r.select?.value || "";
      const item = { source: "civitai", model_version_id: this.versionId, file_id: toPositiveInt(r.file.file_id), folder };
      if (subdir && folder && folder === primaryFolder) item.subdir = subdir;
      if (idx === primary && filename) item.filename = filename;
      out.push({ item, label: r.file.name || `file ${r.file.file_id}`, size: positiveSize(r.file.size_kb) ? r.file.size_kb * 1024 : null, needsFolder: !folder });
    });
    if (this.pairCheckbox?.checked) {
      const item = { source: "civitai", model_version_id: toPositiveInt(this.pair.version_id), file_id: this.pairFile?.file_id ?? null, folder: primaryFolder };
      if (subdir && primaryFolder) item.subdir = subdir;
      out.push({ item, label: this.pairFile?.name || String(this.pair.name || "Paired version"), size: this.pairFile?.size ?? null, pair: true, needsFolder: !primaryFolder });
    }
    return out.concat(this.section.getEntries());
  }

  summary() {
    const entries = this.entries();
    let total = 0;
    let unknown = 0;
    for (const e of entries) {
      if (e.size) total += e.size;
      else unknown += 1;
    }
    return { count: entries.length, text: selectionSummary(entries.length, total, unknown) };
  }

  /** Download the selection. opts: {subdir, filename, numConnections, forceRedownload}. */
  async submit(opts) {
    if (this.pairCheckbox?.checked && !this.pairFile) await this.loadPairFile();
    const entries = this.entries(opts);
    const noFolder = entries.find((e) => e.needsFolder);
    if (noFolder) {
      this.ui.showToast(`Pick a save folder for ${noFolder.label}.`, "error", 5000);
      return;
    }
    const usable = entries.filter((e) => !e.pair || e.item.file_id);
    await submitDownloadEntries(this.ui, usable.map(({ item, label }) => ({ item, label })), {
      resultsContainer: this.resultsEl,
      numConnections: opts.numConnections,
      forceRedownload: opts.forceRedownload,
      source: "civitai",
    });
  }
}
