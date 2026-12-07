// Pickers for Create (session C): a model or additional resource from Civitai search or this machine's library,
// a size ("More"), and a source / control image (canvas, output folder, upload).
import { html, useState, useEffect, useRef } from "../../html.js";
import { Icon, showDialog, SearchInput, Segmented, Button, EmptyState, Spinner, Badge, Thumb, Popover, Menu, toast } from "../../components/index.js";
import { postJson, getJson, errorText, routeAvailable } from "../../api.js";
import { app } from "../../comfy.js";
import { formatBytes, formatCount } from "../../lib/format.js";
import { viewUrl, uploadImage, recentOutputs } from "./state.js";

const KIND_TYPES = {
  checkpoint: ["Checkpoint"],
  lora: ["LORA", "LoCon", "DoRA"],
  embedding: ["TextualInversion"],
  vae: ["VAE"],
  controlnet: ["Controlnet"],
};
const KIND_FOLDERS = { checkpoint: "checkpoints", lora: "loras", embedding: "embeddings", vae: "vae", controlnet: "controlnet" };
const KIND_LABEL = { checkpoint: "model", lora: "LoRA", embedding: "embedding", vae: "VAE", controlnet: "ControlNet model" };

function thumbOf(item) {
  if (item.thumbnailUrl) return item.thumbnailUrl;
  const im = (item.images || [])[0];
  if (im?.url && !String(im.url).startsWith("http")) {
    return `https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7QA/${im.url}/width=120`;
  }
  return im?.url || null;
}

/** Enter / Space on a div role="button". */
function activate(e, fn) {
  if (e.target !== e.currentTarget) return;
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    fn();
  }
}

/** Discover item (A's GET /civicomfy/discover/search) or a 1.x /civitai/search hit -> one shape for the list. */
function normalizeHit(item, discover) {
  if (discover) {
    return { id: item.id, name: item.name, type: item.civitai_type || item.type, label: item.type,
      base_model: item.base_model, downloads: item.stats?.downloads || 0,
      creator: typeof item.creator === "string" ? item.creator : item.creator?.username || item.creator?.name || null,
      thumb: item.image?.url ? { url: item.image.url, type: item.image.type || "image", nsfw_level: Number(item.image.nsfw_level ?? item.nsfw_level) || 0 } : null,
      version: item.version, version_count: (item.version_ids || []).length || 1, installed: !!item.installed,
      generation_only: !!item.flags?.generation_only, early_access: !!item.flags?.early_access, paid: !!item.flags?.paid };
  }
  const v = item.version || (item.versions || [])[0] || {};
  const im0 = (item.images || [])[0];
  return { id: item.id, name: item.name, type: item.type, label: item.type, base_model: v.baseModel,
    thumb: thumbOf(item) ? { url: thumbOf(item), type: im0?.type || "image", nsfw_level: Number(im0?.nsfwLevel ?? item.thumbnailNsfwLevel) || 0 } : null,
    downloads: item.metrics?.downloadCount || 0, creator: item.creator?.username || null, version: { id: v.id, name: v.name }, versions: item.versions || null,
    version_count: (item.versions || []).length || 1, installed: false, trained: v.trainedWords || item.triggerWords || [],
    generation_only: !!(v.usageControl && v.usageControl !== "Download") };
}

/** The row's version: the newest by default; the menu loads every version (this ecosystem's base models only). */
function VersionChip({ hit, baseModels, onPick }) {
  const [open, setOpen] = useState(false);
  const [list, setList] = useState(hit.versions
    ? hit.versions.map((v) => ({ id: v.id, name: v.name, base_model: v.baseModel, trained_words: v.trainedWords })) : null);
  const ref = useRef(null);
  const toggle = async (e) => {
    e.stopPropagation();
    setOpen(!open);
    if (list || open) return;
    try {
      const d = await getJson(`/civicomfy/discover/model/${hit.id}`);
      const all = (d.versions || []).map((v) => ({ id: v.id, name: v.name, base_model: v.base_model, air: v.air || null }));
      const fit = baseModels?.length ? all.filter((v) => !v.base_model || baseModels.includes(v.base_model)) : all;
      setList(fit.length ? fit : all);
    } catch (err) {
      setOpen(false);
      toast(errorText(err), "error");
    }
  };
  const mixed = list && new Set(list.map((v) => v.base_model)).size > 1;
  const items = list ? list.map((v) => ({ value: String(v.id), label: v.name, checked: v.id === hit.version?.id,
    hint: mixed ? v.base_model : null })) : [{ value: "", label: "Loading versions…", disabled: true }];
  return html`<span ref=${ref} style="display:inline-flex;flex-shrink:0" onClick=${(e) => e.stopPropagation()}
      onKeyDown=${(e) => e.stopPropagation()}>
    <button type="button" class="cvc-verchip" aria-haspopup="menu" aria-expanded=${open ? "true" : "false"}
      aria-label=${`Version ${hit.version?.name || ""}. Choose another`} title="Choose a version" onClick=${toggle}>
      <span class="cv-ellipsis">${hit.version?.name || "Version"}</span><${Icon} name="chevron-down" size=${13} /></button>
    <${Popover} open=${open} anchor=${ref.current} align="end" onClose=${() => setOpen(false)} label="Version" role="presentation">
      <${Menu} items=${items} label="Version" filterable=${(list || []).length > 8}
        onSelect=${(id) => { setOpen(false); const v = (list || []).find((x) => String(x.id) === id); if (v) onPick(v); }} />
    <//>
  </span>`;
}

function CivitaiSearch({ kinds, baseModels, onPick }) {
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [items, setItems] = useState(null);
  const [cursor, setCursor] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);
  const req = useRef(0);
  const types = kinds.flatMap((k) => KIND_TYPES[k] || []);

  const load = async (more = false) => {
    const id = ++req.current;
    setLoading(true);
    setError(null);
    try {
      let list;
      let next = null;
      if (await routeAvailable("/civicomfy/discover/search")) {
        const d = await getJson("/civicomfy/discover/search", { q: query, source: "civitai", types: types.join(","),
          base: (baseModels || []).join(",") || undefined, sort: query ? "Relevancy" : "Most Downloaded", limit: 30,
          cursor: more ? cursor : undefined });
        list = (d.items || []).map((it) => normalizeHit(it, true));
        next = d.next_cursor || null;
      } else {
        const d = await postJson("/civitai/search", { query, model_types: types, limit: 30, sort: "Most Downloaded",
          base_models: baseModels?.length ? baseModels : undefined });
        list = (d.items || []).map((it) => normalizeHit(it, false));
      }
      if (id !== req.current) return;
      setItems((prev) => (more && prev ? prev.concat(list) : list));
      setCursor(next);
    } catch (e) {
      if (id === req.current) setError(e);
    } finally {
      if (id === req.current) setLoading(false);
    }
  };
  useEffect(() => { load(false); }, [query]);

  const typeToKind = (t) => Object.keys(KIND_TYPES).find((k) => KIND_TYPES[k].includes(t)) || kinds[0];
  const pick = (h, v) => onPick({
    source: "civitai", type: typeToKind(h.type), model_id: h.id, version_id: v.id, name: h.name,
    version_name: v.name, base_model: v.base_model || h.base_model, air: v.air || null, thumbnail: h.thumb,
    trigger_words: v.trained_words || h.trained || [], civitai_type: h.type,
  });
  return html`<div class="cvc-pick">
    <${SearchInput} value=${q} onChange=${setQ} onEnter=${setQuery} autoFocus
      placeholder=${`Search Civitai for a ${kinds.map((k) => KIND_LABEL[k]).join(" or ")}`} />
    ${baseModels?.length ? html`<span class="cvc-hint">Showing ${baseModels.join(", ")} only.</span>` : null}
    ${loading && !items ? html`<div class="cv-row" style="justify-content:center;padding:24px"><${Spinner} /></div>` : null}
    ${error ? html`<${EmptyState} icon="alert" title="Search didn't work" text=${errorText(error)} tone="danger" />` : null}
    ${items && !items.length && !loading ? html`<${EmptyState} title="Nothing found" text="Try other words." />` : null}
    <div class="cvc-pick-list" role="list">
      ${(items || []).map((h) => html`<div key=${h.id} role="listitem" tabindex="0" class="cvc-pick-item"
          onClick=${() => pick(h, h.version)} onKeyDown=${(e) => activate(e, () => pick(h, h.version))}>
          ${h.thumb ? html`<${Thumb} class="cvc-pick-thumb" src=${h.thumb.url} type=${h.thumb.type} nsfwLevel=${h.thumb.nsfw_level}
            width=${120} alt="" />` : html`<span class="cvc-pick-ph"></span>`}
          <span class="cv-col cv-grow" style="min-width:0;gap:3px">
            <span class="cv-strong cv-ellipsis">${h.name}</span>
            <span class="cv-small cv-muted cv-ellipsis">${[h.creator, `${formatCount(h.downloads)} downloads`].filter(Boolean).join(" · ")}</span>
          </span>
          ${h.installed ? html`<${Badge} tone="success">Installed<//>` : null}
          ${h.generation_only ? html`<${Badge} tone="warning">Civitai only<//>` : null}
          ${h.early_access || h.paid ? html`<${Badge} tone="warning">${h.paid ? "Paid" : "Early access"}<//>` : null}
          <${VersionChip} hit=${h} baseModels=${baseModels} onPick=${(v) => pick(h, v)} />
        </div>`)}
      ${cursor ? html`<div class="cv-row" style="justify-content:center;padding:6px">
        <${Button} busy=${loading} onClick=${() => load(true)}>Load more<//></div>` : null}
    </div>
  </div>`;
}

function LocalFiles({ kinds, onPick }) {
  const folder = KIND_FOLDERS[kinds[0]];
  const [q, setQ] = useState("");
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    let gone = false;
    getJson("/civicomfy/library/files", { folder, q }).then((d) => { if (!gone) setItems(d.items || []); })
      .catch((e) => { if (!gone) setError(e); });
    return () => { gone = true; };
  }, [q]);
  return html`<div class="cvc-pick">
    <${SearchInput} value=${q} onChange=${setQ} placeholder=${`Search ${folder} on this machine`} />
    ${error ? html`<${EmptyState} icon="alert" title="Couldn't list this machine's files" text=${errorText(error)} />` : null}
    ${items && !items.length ? html`<${EmptyState} icon="folder" title=${`Nothing in ${folder} yet`} />` : null}
    <div class="cvc-pick-list">
      ${(items || []).map((f) => html`<div role="button" tabindex="0" class="cvc-pick-item" key=${f.path}
        onKeyDown=${(e) => activate(e, () => e.currentTarget.click())}
        onClick=${() => onPick(f.civitai?.version_id
          ? { source: "civitai", type: kinds[0], model_id: f.civitai.model_id, version_id: f.civitai.version_id,
              name: f.civitai.name, version_name: f.civitai.version_name, base_model: f.civitai.base_model,
              thumbnail: f.civitai.thumbnail, filename: f.filename }
          : { source: "local", type: kinds[0], folder: f.folder, filename: f.subdir ? `${f.subdir}/${f.filename}` : f.filename,
              name: f.filename })}>
        ${f.civitai?.thumbnail?.url ? html`<${Thumb} class="cvc-pick-thumb" src=${f.civitai.thumbnail.url} type=${f.civitai.thumbnail.type}
          nsfwLevel=${f.civitai.thumbnail.nsfw_level} width=${120} alt="" />` : html`<span class="cvc-pick-ph"></span>`}
        <span class="cv-col cv-grow" style="min-width:0;gap:2px">
          <span class="cv-strong cv-ellipsis">${f.civitai?.name || f.filename}</span>
          <span class="cv-small cv-muted cv-ellipsis">${f.subdir ? `${f.subdir}/` : ""}${f.filename} · ${formatBytes(f.size)}${f.civitai?.base_model ? ` · ${f.civitai.base_model}` : ""}</span>
        </span>
        <${Badge} tone="success">Installed<//>
      </div>`)}
    </div>
  </div>`;
}

function PickerBody({ kinds, baseModels, close }) {
  const [tab, setTab] = useState("civitai");
  const [hasLibrary, setHasLibrary] = useState(false);
  useEffect(() => { routeAvailable("/civicomfy/library/files").then(setHasLibrary); }, []);
  return html`<div class="cv-col" style="gap:10px">
    ${hasLibrary ? html`<${Segmented} label="Source" value=${tab} onChange=${setTab}
      options=${[{ value: "civitai", label: "Civitai" }, { value: "local", label: "On this machine" }]} />` : null}
    ${tab === "civitai" ? html`<${CivitaiSearch} kinds=${kinds} baseModels=${baseModels} onPick=${close} />`
      : html`<${LocalFiles} kinds=${kinds} onPick=${close} />`}
  </div>`;
}

/** -> a resource / model dict, or null when cancelled. */
export function pickResource({ kinds, baseModels = [], title }) {
  return showDialog((close) => html`<${PickerBody} kinds=${kinds} baseModels=${baseModels} close=${close} />`,
    { title, width: 640 });
}

function SizeBody({ eco, current, close }) {
  const [w, setW] = useState(current.width);
  const [h, setH] = useState(current.height);
  const [lo, hi] = eco.size_range || [256, 2048];
  return html`<div class="cv-col" style="gap:12px">
    <div class="cvc-sizes">
      ${(eco.sizes || []).map((s) => html`<button type="button" class="cvc-ratio" key=${s.aspect}
        aria-pressed=${s.width === current.width && s.height === current.height ? "true" : "false"}
        onClick=${() => close(s)}><span class="cv-strong">${s.aspect}</span><span>${s.width}×${s.height}</span></button>`)}
    </div>
    <div class="cvc-lbl">Custom (multiples of ${eco.size_step}, ${lo}–${hi}${eco.size_mp ? `, ${eco.size_mp[0]}–${eco.size_mp[1]} MP` : ""})</div>
    <div class="cvc-row">
      <input class="cvc-fld cvc-numfld" type="number" value=${w} min=${lo} max=${hi} step=${eco.size_step}
        aria-label="Width" onInput=${(e) => setW(Number(e.currentTarget.value))} />
      <span class="cv-muted">×</span>
      <input class="cvc-fld cvc-numfld" type="number" value=${h} min=${lo} max=${hi} step=${eco.size_step}
        aria-label="Height" onInput=${(e) => setH(Number(e.currentTarget.value))} />
      <span class="cv-grow"></span>
      <${Button} variant="primary" onClick=${() => close({ aspect: "custom", width: w, height: h })}>Use this size<//>
    </div>
  </div>`;
}

/** Every recommended size plus a custom one. -> {aspect, width, height} | null */
export function pickSize(eco, current) {
  return showDialog((close) => html`<${SizeBody} eco=${eco} current=${current} close=${close} />`,
    { title: "Size", width: 480 });
}

function canvasImages() {
  const out = [];
  try {
    const graph = app.rootGraph || app.graph;
    const nodes = graph?._nodes || graph?.nodes || [];
    const selected = Object.values(app.canvas?.selected_nodes || {});
    for (const n of [...selected, ...nodes]) {
      if (!n) continue;
      const w = (n.widgets || []).find((x) => x.name === "image" && typeof x.value === "string");
      if (n.type?.startsWith("LoadImage") && w?.value) {
        const m = /^(.*?)(?: \[(input|output|temp)\])?$/.exec(w.value);
        const full = m[1];
        const i = full.lastIndexOf("/");
        const ref = { filename: full.slice(i + 1), subfolder: i >= 0 ? full.slice(0, i) : "", type: m[2] || "input" };
        if (!out.some((o) => o.filename === ref.filename && o.subfolder === ref.subfolder)) out.push(ref);
      }
      for (const im of n.images || []) {
        if (im?.filename && !out.some((o) => o.filename === im.filename && o.subfolder === (im.subfolder || ""))) {
          out.push({ filename: im.filename, subfolder: im.subfolder || "", type: im.type || "output" });
        }
      }
    }
  } catch (_) { /* no canvas */ }
  return out;
}

function ImageBody({ close }) {
  const [tab, setTab] = useState("canvas");
  const [items, setItems] = useState(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef(null);
  useEffect(() => {
    setItems(null);
    if (tab === "canvas") setItems(canvasImages());
    else if (tab === "output") recentOutputs().then(setItems).catch(() => setItems([]));
  }, [tab]);
  const upload = async (file) => {
    if (!file) return;
    setBusy(true);
    try {
      close(await uploadImage(file));
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setBusy(false);
    }
  };
  return html`<div class="cv-col" style="gap:10px">
    <${Segmented} label="From" value=${tab} onChange=${setTab} options=${[
      { value: "canvas", label: "The canvas" }, { value: "output", label: "Output folder" }, { value: "upload", label: "Upload" }]} />
    ${tab === "upload" ? html`<div class="cv-col" style="gap:10px;align-items:flex-start;padding:16px 0"
        onDragOver=${(e) => e.preventDefault()} onDrop=${(e) => { e.preventDefault(); upload(e.dataTransfer?.files?.[0]); }}>
        <input ref=${fileRef} type="file" accept="image/*" style="display:none" onChange=${(e) => upload(e.currentTarget.files?.[0])} />
        <${Button} icon="upload" busy=${busy} onClick=${() => fileRef.current?.click()}>Choose an image<//>
        <span class="cvc-hint">Or drop one here. It's saved to ComfyUI's input folder (input/civicomfy).</span>
      </div>`
      : items === null ? html`<div class="cv-row" style="justify-content:center;padding:24px"><${Spinner} /></div>`
      : !items.length ? html`<${EmptyState} icon="image" title=${tab === "canvas" ? "No images on the canvas" : "No outputs yet"}
          text=${tab === "canvas" ? "Add a Load Image node, or pick from the output folder." : "Generate something first, or upload an image."} />`
      : html`<div class="cvc-pick-grid">${items.map((im) => html`<button type="button" key=${`${im.subfolder}/${im.filename}`}
          title=${im.filename} onClick=${() => close(im)}><img src=${viewUrl(im, { preview: true })} alt=${im.filename} loading="lazy" /></button>`)}</div>`}
  </div>`;
}

/** -> {filename, subfolder, type} | null */
export function pickImage(title = "Choose an image") {
  return showDialog((close) => html`<${ImageBody} close=${close} />`, { title, width: 640 });
}
