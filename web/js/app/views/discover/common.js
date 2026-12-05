// Pieces shared by Discover's search, the Civitai detail and the Hugging Face detail.
import { html, useEffect, useRef, useState } from "../../html.js";
import { store, useStore, navigate } from "../../store.js";
import { getJson, postJson, errorText } from "../../api.js";
import { Button, Callout, Field, Select, TextInput, Checkbox, Popover, ProgressBar, toast } from "../../components/index.js";
import { formatBytes, formatSpeed, plural } from "../../lib/format.js";
import { setSanitizedHtml } from "../../lib/sanitize.js";

/** Sanitized creator HTML (descriptions), collapsed to `collapsedHeight` px with "Show more". */
export function SafeHtml({ value, collapsedHeight = 0, class: cls = "", linkBase, imageBase }) {
  const ref = useRef(null);
  const [open, setOpen] = useState(false);
  const [overflow, setOverflow] = useState(false);
  useEffect(() => {
    if (!ref.current) return;
    setSanitizedHtml(ref.current, value || "", { linkBase, imageBase });
    setOverflow(collapsedHeight > 0 && ref.current.scrollHeight > collapsedHeight + 24);
  }, [value, collapsedHeight, linkBase, imageBase]);
  const style = collapsedHeight && !open ? `max-height:${collapsedHeight}px;overflow:hidden` : "";
  return html`<div>
    <div ref=${ref} class=${`cv-prose ${cls}`} style=${style}></div>
    ${overflow ? html`<a role="button" tabindex="0" style="display:inline-block;margin-top:6px"
      onClick=${() => setOpen(!open)} onKeyDown=${(e) => e.key === "Enter" && setOpen(!open)}>${open ? "Show less" : "Show more"}</a>` : null}
  </div>`;
}

// ---------------------------------------------------------------- folders

let foldersPromise = null;

/** Model folders downloads may target (cached for the page). -> {folders, civitai_type_to_folder, default_folder} */
export function loadFolders(force = false) {
  if (!foldersPromise || force) {
    foldersPromise = getJson("/civitai/model_types").catch((e) => {
      foldersPromise = null;
      throw e;
    });
  }
  return foldersPromise;
}

export function useFolders() {
  const [data, setData] = useState(null);
  useEffect(() => {
    let live = true;
    loadFolders().then((d) => live && setData(d)).catch(() => live && setData({ folders: [], civitai_type_to_folder: {} }));
    return () => { live = false; };
  }, []);
  return data;
}

/**
 * "Saving to loras / flux · Change": a popover with folder, subfolder, file name and force re-download.
 * value = {folder, subdir, filename, force}; onChange(next).
 */
export function SaveTarget({ value, onChange, folders = [], allowFilename = true, label = "Saving to" }) {
  const [open, setOpen] = useState(false);
  const [subdirs, setSubdirs] = useState([]);
  const anchor = useRef(null);
  useEffect(() => {
    if (!open || !value.folder) return;
    getJson("/civitai/model_dirs", { type: value.folder })
      .then((d) => setSubdirs(Array.isArray(d?.subdirs) ? d.subdirs.filter(Boolean) : []))
      .catch(() => setSubdirs([]));
  }, [open, value.folder]);
  const [creating, setCreating] = useState(null);
  const createFolder = async () => {
    const name = (creating || "").trim();
    if (!name) return;
    try {
      const r = await postJson("/civitai/create_model_type", { name });
      const folder = r?.model_type || r?.name || name;
      await loadFolders(true);
      setCreating(null);
      onChange({ ...value, folder, subdir: "" });
      toast(`Created the ${folder} folder`, "success", { duration: 2500 });
    } catch (e) {
      toast(errorText(e), "error");
    }
  };
  const where = [value.folder || "choose a folder", value.subdir].filter(Boolean).join(" / ");
  const opts = [...new Set([value.folder, ...folders].filter(Boolean))];
  return html`<div class="cv-row" style="color:var(--cv-muted-fg)">
    <span class="cv-grow cv-ellipsis">${label} <span style="color:var(--cv-fg)">${where}</span>
      ${value.filename ? html` as <span class="cv-mono" style="color:var(--cv-fg)">${value.filename}</span>` : null}
      ${value.force ? html` · overwrite` : null}</span>
    <span ref=${anchor}><a role="button" tabindex="0" onClick=${() => setOpen(!open)}
      onKeyDown=${(e) => e.key === "Enter" && setOpen(!open)} aria-haspopup="dialog" aria-expanded=${open}>Change</a></span>
    <${Popover} open=${open} anchor=${anchor.current} align="end" onClose=${() => setOpen(false)} label="Where to save" minWidth=${300}>
      <div class="cv-col" style="padding:10px;gap:10px">
        <${Field} label="Folder"><${Select} value=${value.folder || ""} options=${[...opts, { value: "__new__", label: "New folder…" }]} placeholder="Choose a folder"
          onChange=${(folder) => (folder === "__new__" ? setCreating("") : onChange({ ...value, folder, subdir: "" }))} /><//>
        ${creating !== null ? html`<div class="cv-row">
          <${TextInput} autoFocus value=${creating} onChange=${setCreating} placeholder="new model folder, e.g. ipadapter" aria-label="New model folder"
            onEnter=${createFolder} />
          <${Button} size="sm" variant="secondary" disabled=${!creating.trim()} onClick=${createFolder}>Create<//>
        </div>` : null}
        <${Field} label="Subfolder" hint="Optional. Created if it doesn't exist.">
          <${TextInput} value=${value.subdir || ""} list="cv-subdirs" placeholder="e.g. flux"
            onChange=${(subdir) => onChange({ ...value, subdir: subdir.replace(/^[\\/]+/, "") })} /><//>
        <datalist id="cv-subdirs">${subdirs.map((d) => html`<option value=${d} />`)}</datalist>
        ${allowFilename ? html`<${Field} label="File name" hint="Leave empty to keep the creator's name.">
          <${TextInput} value=${value.filename || ""} mono placeholder="keep original"
            onChange=${(filename) => onChange({ ...value, filename })} /><//>` : null}
        <${Checkbox} fg checked=${!!value.force} onChange=${(force) => onChange({ ...value, force })}
          label="Download again even if the file exists" />
        <${Button} size="sm" onClick=${() => setOpen(false)}>Done<//>
      </div>
    <//>
  </div>`;
}

// ---------------------------------------------------------------- refusals

/** Run a refusal action: {kind: open_civitai|open_hf|accounts|settings|retry|retry_at, url?}. */
export function runAction(action, { onRetry } = {}) {
  if (!action) return;
  if ((action.kind === "open_civitai" || action.kind === "open_hf") && action.url) window.open(action.url, "_blank", "noopener");
  else if (action.kind === "accounts") navigate(store.get().viewsReady?.includes("accounts") ? "accounts" : "settings");
  else if (action.kind === "settings") navigate("settings");
  else if (action.kind === "retry" || action.kind === "retry_at") onRetry?.();
}

/** A refusal ({code, message, fix, action}) as a callout with its one action button. */
export function RefusalCallout({ refusal, onRetry = null, onDismiss = null }) {
  if (!refusal) return null;
  const tone = ["early_access", "paid", "generation_only", "rate_limited", "scope", "sign_in"].includes(refusal.code)
    ? "warning" : refusal.code === "archived" || refusal.code === "unavailable" ? "info" : "danger";
  const icon = { early_access: "clock", paid: "coins", sign_in: "key", scope: "key", rate_limited: "clock",
    region_blocked: "globe", scan_failed: "shield-alert", generation_only: "sparkles", archived: "archive" }[refusal.code];
  return html`<${Callout} tone=${tone} icon=${icon} title=${refusal.message}>
    ${refusal.fix ? html`<div class="cv-small" style="margin-top:2px">${refusal.fix}</div>` : null}
    ${refusal.action || onDismiss ? html`<div class="cv-row" style="margin-top:8px">
      ${refusal.action ? html`<${Button} size="sm" variant=${tone === "danger" ? "default" : "secondary"}
        iconRight=${refusal.action.url ? "external" : null} onClick=${() => runAction(refusal.action, { onRetry })}>${refusal.action.label}<//>` : null}
      ${onDismiss ? html`<${Button} size="sm" variant="ghost" onClick=${onDismiss}>Dismiss<//>` : null}
    </div>` : null}
  <//>`;
}

// ---------------------------------------------------------------- queueing

/**
 * Queue items through /civicomfy/download_files and say what happened. -> {queued, exists, errors, results}.
 * `where` is a label for the toast ("loras / flux").
 */
export async function queueItems(items, { where = null, force = false, group = undefined } = {}) {
  const res = await postJson("/civicomfy/download_files", {
    items, force_redownload: force, num_connections: store.get().prefs.numConnections,
    civitai_host: store.get().prefs.civitaiHost, ...(group ? { group } : {}),
  });
  const results = Array.isArray(res?.results) ? res.results : [];
  const queued = results.filter((r) => r.status === "queued" && !r.duplicate_of);
  const exists = results.filter((r) => r.status === "exists");
  const errors = results.filter((r) => r.status === "error");
  const autoOpen = store.get().prefs.autoOpenDownloads;
  if (queued.length) {
    const what = queued.length === 1 ? queued[0].filename : plural(queued.length, "file");
    toast(`Downloading ${what}${where ? ` → ${where}` : ""}`, "success", {
      detail: exists.length ? `${plural(exists.length, "file")} already installed.` : null,
      action: autoOpen ? null : { label: "Open downloads", onClick: () => navigate("downloads", { from: store.get().view }) },
    });
    if (autoOpen) navigate("downloads", { from: store.get().view });
  } else if (exists.length && !errors.length) {
    toast(exists.length === 1 ? `Already installed: ${exists[0].filename}` : `All ${exists.length} files are already installed.`, "info");
  }
  for (const err of errors.slice(0, 3)) {
    toast(`${err.filename ? `${err.filename}: ` : ""}${err.error}`, "error", { detail: typeof err.details === "string" && err.details !== err.error ? err.details : null });
  }
  return { queued, exists, errors, results };
}

// ---------------------------------------------------------------- downloads footer

/** "2 downloading · 1 queued ▬▬▬ 2.4 / 6.3 GB · 48 MB/s   Open downloads" */
export function DownloadsFooter() {
  const d = useStore((s) => s.downloads);
  const active = d.active || [];
  const queued = (d.queue || []).length;
  if (!active.length && !queued) return null;
  let done = 0;
  let total = 0;
  let speed = 0;
  for (const a of active) {
    const size = Number(a.known_size || a.file_size || 0);
    total += size;
    done += size * (Number(a.progress || 0) / 100);
    speed += Number(a.speed || 0);
  }
  const parts = [active.length ? `${active.length} downloading` : null, queued ? `${queued} queued` : null].filter(Boolean);
  return html`<footer class="cv-footer">
    <span style="font-weight:500">${parts.join(" · ")}</span>
    <div style="flex:1;max-width:360px"><${ProgressBar} thin value=${total ? done / total : null} label="Download progress" /></div>
    <span class="cv-mono cv-muted cv-small">${total ? `${formatBytes(done)} / ${formatBytes(total)}` : ""}${speed ? ` · ${formatSpeed(speed)}` : ""}</span>
    <span class="cv-spacer"></span>
    <a role="button" tabindex="0" style="font-weight:500" onClick=${() => navigate("downloads", { from: store.get().view })}
      onKeyDown=${(e) => e.key === "Enter" && navigate("downloads", { from: store.get().view })}>Open downloads</a>
  </footer>`;
}

export function errorState(err) {
  return { message: err?.message || String(err), fix: err?.fix || null, code: err?.code || null,
    retryAfter: err?.retryAfter || null, action: err?.data?.action || null, text: errorText(err) };
}
