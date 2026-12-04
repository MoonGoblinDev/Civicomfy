// "Needed to run" (contract C6 companions) plus the family / main-kind / warnings header.
// Shared by the Civitai preview, the Hugging Face file browser and the HF single-file card.
// Every value from the backend is escaped; rows are addressed by index, never by backend strings.

import { escapeHtml as esc, escapeAttr as attr } from "../utils/sanitize.js";
import { formatBytes, positiveSize } from "../utils/format.js";
import { icon } from "./icons.js";

let uid = 0;
export function nextUid(prefix) {
  uid += 1;
  return `${prefix}-${uid}`;
}

/** <option> list for a folder select. `selected` not in `folders` is added; allowEmpty adds a "Choose folder…" entry. */
export function folderOptionsHtml(folders, selected, { allowEmpty = false } = {}) {
  const list = Array.isArray(folders) ? folders.slice() : [];
  if (selected && !list.includes(selected)) list.unshift(selected);
  const opts = [];
  if (allowEmpty || !selected) opts.push(`<option value=""${selected ? "" : " selected"}>Choose folder…</option>`);
  for (const f of list) {
    opts.push(`<option value="${attr(f)}"${f === selected ? " selected" : ""}>${esc(f)}</option>`);
  }
  return opts.join("");
}

const ROLE_LABELS = {
  text_encoder: "Text encoder",
  vae: "VAE",
  clip_vision: "CLIP vision",
  upscaler: "Upscaler",
  lora: "LoRA",
  audio_encoder: "Audio encoder",
  other: "Other",
};

function roleLabel(role) {
  const r = typeof role === "string" ? role : "";
  return ROLE_LABELS[r] || (r ? r.replace(/_/g, " ") : "Component");
}

/** Path of the file inside the browsed repo when the backend marks a variant / companion as same-repo. */
function sameRepoPath(companion, variant) {
  for (const obj of [variant, companion]) {
    if (!obj || typeof obj !== "object") continue;
    if (typeof obj.same_repo_path === "string" && obj.same_repo_path) return obj.same_repo_path;
    if (obj.same_repo === true && typeof obj.path === "string" && obj.path) return obj.path;
  }
  return null;
}

const MAIN_KIND_HINTS = {
  diffusion_model: "Diffusion model only — needs the files below to run.",
  checkpoint: "All-in-one checkpoint — text encoder and VAE are included.",
};

/** Family label + notes, main-kind hint and warnings (escaped HTML). */
export function companionInfoHtml(data) {
  const family = data && typeof data.family === "object" && data.family ? data.family : null;
  const parts = [];
  const familyLabel = family?.label || "";
  const baseModel = typeof data?.base_model === "string" ? data.base_model : "";
  if (familyLabel || baseModel) {
    parts.push(`<p class="civitai-family-line">${icon("package")}<span>Model family: <strong>${esc(familyLabel || "Unknown")}</strong>${baseModel && baseModel !== familyLabel ? ` <span class="civitai-muted">(${esc(baseModel)})</span>` : ""}</span></p>`);
  }
  if (family?.notes) parts.push(`<p class="civitai-hint civitai-family-note">${esc(family.notes)}</p>`);
  const hint = MAIN_KIND_HINTS[data?.main_kind];
  if (hint) parts.push(`<p class="civitai-main-kind ${data.main_kind === "diffusion_model" ? "needs" : ""}">${icon("info")}<span>${esc(hint)}</span></p>`);
  const warnings = Array.isArray(data?.warnings) ? data.warnings.filter((w) => w !== null && w !== undefined && String(w).trim()) : [];
  if (warnings.length) {
    parts.push(`<ul class="civitai-warning-list" role="list">${warnings.map((w) => `<li>${icon("alert")}<span>${esc(String(w))}</span></li>`).join("")}</ul>`);
  }
  return parts.join("");
}

/**
 * The "Needed to run" list. options:
 *   onChange()                      called whenever the selection changes
 *   repoLink: {has(path), isChecked(path), setChecked(path, bool), seen: Set}  (HF browser only) same-repo companions
 *       are ticked in the file list instead of being downloaded as catalog items.
 */
export class CompanionsSection {
  constructor(ui, data, { onChange = null, repoLink = null, prevState = null } = {}) {
    this.ui = ui;
    this.prevState = prevState instanceof Map ? prevState : null;
    this.onChange = onChange;
    this.repoLink = repoLink;
    this.family = data?.family || null;
    this.companions = (Array.isArray(data?.companions) ? data.companions : [])
      .filter((c) => c && typeof c === "object")
      .map((c) => ({ ...c, variants: Array.isArray(c.variants) ? c.variants.filter((v) => v && typeof v === "object" && v.id) : [] }))
      .filter((c) => c.variants.length);
    this.rows = []; // {companion, checkbox, select, sizeEl, linkedPath}
    this.element = document.createElement("div");
    this.element.className = "civitai-companions";
    this.render();
  }

  /** Paths of every same-repo variant (whatever is selected); the browser leaves them out of `paths`. */
  sameRepoPaths() {
    const out = new Set();
    for (const c of this.companions) for (const v of c.variants) {
      const p = sameRepoPath(c, v);
      if (p) out.add(p);
    }
    return out;
  }

  defaultVariantIndex(c) {
    const i = c.variants.findIndex((v) => v.default === true);
    return i >= 0 ? i : 0;
  }

  variantOptionLabel(v) {
    const bits = [v.filename || v.id];
    if (v.precision) bits.push(String(v.precision));
    const size = positiveSize(v.size);
    if (size) bits.push(formatBytes(size));
    if (v.source_label) bits.push(String(v.source_label));
    return bits.join(" • ");
  }

  render() {
    if (!this.companions.length) {
      const msg = this.family?.self_contained
        ? "Nothing else needed: this model is self-contained."
        : this.family
          ? "No extra files listed for this model family."
          : "Unknown model family: no companion list. Check the model page for the files it needs.";
      this.element.innerHTML = `<h5 class="civitai-section-title">Needed to run</h5><p class="civitai-hint">${esc(msg)}</p>`;
      return;
    }
    const rowsHtml = this.companions.map((c, idx) => {
      const id = nextUid("civitai-comp");
      const installed = c.installed === true;
      const required = c.required === true;
      const vIdx = this.defaultVariantIndex(c);
      const v = c.variants[vIdx];
      const variantControl = c.variants.length > 1
        ? `<select class="civitai-select civitai-variant-select" data-index="${idx}" aria-label="${attr(`Variant for ${c.label || c.key || "component"}`)}">
             ${c.variants.map((vv, i) => `<option value="${i}"${i === vIdx ? " selected" : ""}>${esc(this.variantOptionLabel(vv))}</option>`).join("")}
           </select>`
        : `<span class="civitai-variant-single" title="${attr(v.filename || v.id)}">${esc(this.variantOptionLabel(v))}</span>`;
      return `
        <div class="civitai-pick-row${installed ? " is-installed" : ""}" data-index="${idx}">
          <input type="checkbox" class="civitai-checkbox civitai-comp-check" id="${id}" data-index="${idx}"${required && !installed ? " checked" : ""}>
          <div class="civitai-pick-main">
            <label for="${id}" class="civitai-pick-label">
              <strong>${esc(c.label || c.key || "Component")}</strong>
              <span class="civitai-chip">${esc(roleLabel(c.role))}</span>
              <span class="civitai-chip ${required ? "required" : "optional"}">${required ? "Required" : "Optional"}</span>
              ${installed
                ? `<span class="civitai-chip ok" title="${attr(c.installed_path || "")}">${icon("check")}Installed</span>`
                : `<span class="civitai-chip missing">Missing</span>`}
            </label>
            <div class="civitai-pick-meta">
              <span title="Save folder">${icon("folder")}${esc(c.folder || "auto")}</span>
              <span class="civitai-comp-size" data-index="${idx}">${esc(positiveSize(v.size) ? formatBytes(v.size) : "size unknown")}</span>
              <span class="civitai-comp-source" data-index="${idx}">${esc(v.source_label || "")}</span>
              <span class="civitai-comp-inrepo" data-index="${idx}" hidden>${icon("hf")}${esc(this.repoLink?.linkedText || "In this repo (ticked in the file list)")}</span>
            </div>
            ${c.note ? `<p class="civitai-hint">${esc(c.note)}</p>` : ""}
          </div>
          <div class="civitai-pick-control">${variantControl}</div>
        </div>`;
    }).join("");
    this.element.innerHTML = `
      <h5 class="civitai-section-title">Needed to run</h5>
      <div class="civitai-pick-list">${rowsHtml}</div>`;

    this.rows = this.companions.map((c, idx) => ({
      companion: c,
      checkbox: this.element.querySelector(`.civitai-comp-check[data-index="${idx}"]`),
      select: this.element.querySelector(`.civitai-variant-select[data-index="${idx}"]`),
      sizeEl: this.element.querySelector(`.civitai-comp-size[data-index="${idx}"]`),
      sourceEl: this.element.querySelector(`.civitai-comp-source[data-index="${idx}"]`),
      inRepoEl: this.element.querySelector(`.civitai-comp-inrepo[data-index="${idx}"]`),
      linkedPath: null,
    }));

    this.element.addEventListener("change", (event) => {
      const t = event.target;
      const idx = Number(t?.dataset?.index);
      const row = this.rows[idx];
      if (!row) return;
      if (t.classList.contains("civitai-variant-select")) this.updateVariant(row);
      this.syncRepoLink(row);
      this.onChange?.();
    });

    // Same-repo companions: mirror the file list. Only rows the user hasn't seen before are auto-ticked.
    // Keep the user's choices across refreshes (HF browser re-queries as the selection changes).
    if (this.prevState) {
      for (const row of this.rows) {
        const prev = this.prevState.get(String(row.companion.key ?? row.companion.label ?? ""));
        if (!prev) continue;
        if (row.select) {
          const i = row.companion.variants.findIndex((v) => String(v.id) === prev.variantId);
          if (i >= 0) row.select.value = String(i);
        }
        if (row.checkbox) row.checkbox.checked = prev.checked;
      }
    }

    // A path offered before keeps the file list's state (so unticking it sticks across refreshes).
    for (const row of this.rows) {
      this.updateVariant(row);
      const path = this.linkedPathFor(row);
      if (!path) continue;
      const seen = this.repoLink.seen;
      if (!seen.has(path)) {
        seen.add(path);
        if (row.checkbox.checked) this.repoLink.setChecked(path, true);
      }
      row.checkbox.checked = this.repoLink.isChecked(path);
      row.linkedPath = path;
    }
  }

  selectedVariant(row) {
    const c = row.companion;
    const i = row.select ? Number(row.select.value) : this.defaultVariantIndex(c);
    return c.variants[Number.isInteger(i) && c.variants[i] ? i : 0];
  }

  linkedPathFor(row) {
    if (!this.repoLink) return null;
    const p = sameRepoPath(row.companion, this.selectedVariant(row));
    return p && this.repoLink.has(p) ? p : null;
  }

  updateVariant(row) {
    const v = this.selectedVariant(row);
    if (row.sizeEl) row.sizeEl.textContent = positiveSize(v.size) ? formatBytes(v.size) : "size unknown";
    if (row.sourceEl) row.sourceEl.textContent = v.source_label ? String(v.source_label) : "";
    const linked = this.linkedPathFor(row);
    if (row.inRepoEl) row.inRepoEl.hidden = !linked;
  }

  /** Tick / untick the same-repo file in the browser to match this row. */
  syncRepoLink(row) {
    if (!this.repoLink) return;
    const path = this.linkedPathFor(row);
    if (row.linkedPath && row.linkedPath !== path) this.repoLink.setChecked(row.linkedPath, false);
    row.linkedPath = path;
    if (path) this.repoLink.setChecked(path, !!row.checkbox?.checked);
  }

  /** Map of companion key -> {checked, variantId}, fed back as prevState on the next refresh. */
  getState() {
    const state = new Map();
    for (const row of this.rows) {
      state.set(String(row.companion.key ?? row.companion.label ?? ""), {
        checked: !!row.checkbox?.checked,
        variantId: String(this.selectedVariant(row).id),
      });
    }
    return state;
  }

  /** The browser calls this when the user toggles a file that a companion row mirrors. */
  syncFromRepo(path, checked) {
    for (const row of this.rows) {
      if (row.linkedPath === path && row.checkbox) row.checkbox.checked = checked;
    }
  }

  /**
   * Selected catalog items for /civicomfy/download_files, with labels and sizes:
   * [{item: {source: "catalog", variant_id}, label, size}]. Same-repo picks are left to the file list.
   */
  getEntries() {
    const out = [];
    for (const row of this.rows) {
      if (!row.checkbox?.checked || row.linkedPath) continue;
      const v = this.selectedVariant(row);
      out.push({
        item: { source: "catalog", variant_id: String(v.id) },
        label: `${row.companion.label || row.companion.key || "Component"} (${v.filename || v.id})`,
        size: positiveSize(v.size),
      });
    }
    return out;
  }
}
