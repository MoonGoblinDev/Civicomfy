// Workflows: check the workflow on the canvas for missing models and custom nodes, or read a workflow from a
// Civitai / Hugging Face link, save it to ComfyUI's workflows folder, download what it needs, open it on the canvas.
//   navigate("workflows", {analyzeCanvas: Date.now()})            the "Find missing models" command
//   navigate("workflows", {source: {source: "civitai", model_version_id, file_id?} | {source: "hf", repo, revision, path}})
import { html, useEffect, useMemo, useState } from "../html.js";
import { store, useStore, navigate, actions } from "../store.js";
import { getJson, postJson, errorText } from "../api.js";
import {
  ViewHeader, Tabs, Button, Section, EmptyState, StatusDot, Badge, Checkbox, TextInput, Field, Callout, Spinner,
  Skeleton, SearchInput, Icon, toast, confirm,
} from "../components/index.js";
import { currentCanvasWorkflow, openWorkflowOnCanvas, refreshWorkflowsSidebar, workflowTabsSupported } from "../comfy.js";
import { formatBytes, plural } from "../lib/format.js";
import { queueItems, errorState } from "./discover/common.js";

const DOWNLOADABLE = new Set(["catalog", "hf", "civitai"]);
const KIND_LABELS = { catalog: "Catalog", hf: "Hugging Face", civitai: "Civitai", link: "Link" };
const str = (v) => (typeof v === "string" ? v : v === null || v === undefined ? "" : String(v));
const posInt = (v) => (Number.isInteger(Number(v)) && Number(v) > 0 ? Number(v) : null);

function splitName(name) {
  const parts = str(name).split(/[\\/]+/).filter((p) => p && p !== "." && p !== "..");
  const base = parts.pop() || "";
  return { dir: parts.join("/"), base };
}

/** The /civicomfy/download_files item for one model source, keeping the name the workflow uses. */
function itemFor(model, s) {
  const { dir, base } = splitName(model.name);
  let item = null;
  if (s.kind === "catalog" && str(s.variant_id)) item = { source: "catalog", variant_id: str(s.variant_id) };
  else if (s.kind === "hf" && str(s.repo) && str(s.path)) item = { source: "hf", repo: str(s.repo), revision: str(s.revision) || "main", path: str(s.path), filename: base || undefined };
  else if (s.kind === "civitai" && posInt(s.model_version_id)) item = { source: "civitai", model_version_id: posInt(s.model_version_id), file_id: posInt(s.file_id) || undefined, filename: base || undefined };
  if (!item) return null;
  if (model.folder) item.folder = str(model.folder);
  if (dir) item.subdir = dir;
  return item;
}

function sourcesOf(m) {
  return (Array.isArray(m?.sources) ? m.sources : []).filter((s) => s && DOWNLOADABLE.has(s.kind) && itemFor(m, s));
}

function ModelRow({ m, pick, setPick, mode }) {
  const sources = sourcesOf(m);
  const installed = m.installed === true || m.status === "installed";
  const downloadable = !installed && sources.length > 0;
  const links = (m.sources || []).filter((s) => s && s.kind === "link" && /^https:\/\//.test(str(s.url)));
  const hint = str(m.search_hint) || splitName(m.name).base.replace(/\.[A-Za-z0-9]+$/, "");
  const src = sources[pick?.source || 0] || sources[0];
  const usedBy = (m.used_by || []).map(str).filter(Boolean);
  const unavailable = m.status === "unavailable" || m.unavailable;
  return html`<div class="cv-filerow" style="align-items:flex-start;gap:10px">
    <input type="checkbox" style="margin-top:3px" checked=${installed || (downloadable && pick?.checked !== false)} disabled=${!downloadable}
      aria-label=${`Download ${m.name}`} onChange=${(e) => setPick({ ...pick, checked: e.currentTarget.checked })} />
    <div class="cv-col cv-grow" style="gap:3px">
      <div class="cv-row" style="gap:8px;min-width:0">
        <span class="cv-filerow-name cv-ellipsis" title=${m.name}>${m.name || "unnamed model"}</span>
        ${installed ? html`<${StatusDot} tone="success" title=${m.installed_path}>Installed<//>`
          : unavailable ? html`<${StatusDot} tone="muted">No longer available<//>`
            : downloadable ? html`<${StatusDot} tone="warning">Missing${src?.size ? ` · ${formatBytes(src.size)}` : ""}<//>`
              : html`<${StatusDot} tone="danger">Unknown source<//>`}
      </div>
      <span class="cv-filerow-meta cv-ellipsis">→ ${m.folder || "unknown folder"}${usedBy.length ? ` · used by ${usedBy.slice(0, 3).join(", ")}${usedBy.length > 3 ? ` +${usedBy.length - 3}` : ""}` : ""}</span>
      ${downloadable && sources.length > 1 ? html`<select class="cv-select" style="height:28px;font-size:12px;max-width:420px" aria-label=${`Source for ${m.name}`}
          value=${pick?.source || 0} onChange=${(e) => setPick({ ...pick, source: Number(e.currentTarget.value) })}>
        ${sources.map((s, i) => html`<option value=${i}>${[str(s.label) || KIND_LABELS[s.kind], s.size ? formatBytes(s.size) : null].filter(Boolean).join(" · ")}</option>`)}
      </select>` : downloadable ? html`<span class="cv-tiny cv-muted">${str(src.label) || KIND_LABELS[src.kind]}</span>` : null}
      ${!installed && !downloadable ? html`<div class="cv-row cv-wrap" style="gap:6px;margin-top:2px">
        ${links.map((s) => html`<${Button} size="sm" href=${s.url} iconRight="external">${str(s.label) || new URL(s.url).hostname}<//>`)}
        ${!unavailable ? html`<${Button} size="sm" icon="search" onClick=${() => navigate("discover", { q: hint, source: "civitai", nonce: Date.now() })}>Search Civitai<//>
          <${Button} size="sm" icon="hf" onClick=${() => navigate("discover", { q: hint, source: "hf", nonce: Date.now() })}>Search Hugging Face<//>` : null}
      </div>` : null}
    </div>
  </div>`;
}

/** The inspect result: workflows (open / save), models, companions, missing nodes, one primary action. */
function WorkflowPanel({ source, mode, onRecheck }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [picks, setPicks] = useState({});
  const [wfPicks, setWfPicks] = useState({});
  const [compPicks, setCompPicks] = useState({});
  const [subdir, setSubdir] = useState("civitai");
  const [overwrite, setOverwrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState([]);
  const [savedPaths, setSavedPaths] = useState({});

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const d = await postJson("/civicomfy/workflow/inspect", source);
      setData(d);
      setPicks({});
      setWfPicks({});
      setSaved([]);
    } catch (e) {
      setError(errorState(e));
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { load(); }, [JSON.stringify(source)]);

  const workflows = (data?.workflows || []).filter((w) => w && typeof w === "object");
  const selectedIds = workflows.filter((w) => !w.error && wfPicks[w.id] !== false).map((w) => str(w.id)).filter(Boolean);
  const models = (data?.models || []).filter((m) => m && typeof m === "object").filter((m) => {
    if (mode !== "full" || workflows.length < 2) return true;
    const wfs = (m.workflows || []).map(str);
    return !wfs.length || wfs.some((id) => selectedIds.includes(id));
  });
  const companions = (data?.companions || []).filter((c) => c?.variants?.length);
  const entries = useMemo(() => {
    const out = [];
    for (const m of models) {
      const sources = sourcesOf(m);
      const installed = m.installed === true || m.status === "installed";
      const pick = picks[m.name] || {};
      if (installed || !sources.length || pick.checked === false) continue;
      const s = sources[pick.source || 0] || sources[0];
      out.push({ item: itemFor(m, s), size: Number(s.size) || 0 });
    }
    for (const c of companions) {
      if (c.installed) continue;
      const p = compPicks[c.key] || {};
      if (!(p.checked ?? c.required)) continue;
      const v = c.variants.find((x) => x.id === p.variantId) || c.variants.find((x) => x.default) || c.variants[0];
      out.push({ item: { source: "catalog", variant_id: String(v.id) }, size: v.size || 0 });
    }
    return out;
  }, [data, picks, compPicks, wfPicks]);

  if (loading && !data) {
    return html`<div class="cv-col" style="gap:8px"><div class="cv-row"><${Spinner} /><span class="cv-muted">${mode === "canvas" ? "Checking the workflow…" : "Reading the workflow…"}</span></div>
      <${Skeleton} height=${44} /><${Skeleton} height=${44} /><${Skeleton} height=${44} /></div>`;
  }
  if (error) {
    return html`<${EmptyState} icon="alert-circle" tone="danger" title=${error.message} text=${error.fix}>
      <${Button} icon="refresh" onClick=${load}>Try again<//><//>`;
  }

  const installedCount = models.filter((m) => m.installed === true || m.status === "installed").length;
  const unknownCount = models.filter((m) => !(m.installed === true || m.status === "installed") && !sourcesOf(m).length).length;
  const total = entries.reduce((a, e) => a + e.size, 0);
  const unknownSize = entries.some((e) => !e.size);
  const sizeText = total ? `${formatBytes(total)}${unknownSize ? "+" : ""}` : "";
  const n = entries.length;
  const missingNodes = (data.missing_nodes || []).filter(Boolean);

  const save = async () => {
    const clean = subdir.trim().replace(/^[\\/]+|[\\/]+$/g, "");
    if (/[\\/]/.test(clean) || clean === "." || clean === "..") {
      toast("Use one folder name for the workflows subfolder (no slashes).", "error");
      return false;
    }
    const r = await postJson("/civicomfy/workflow/save", { ...source, workflow_ids: selectedIds, subdir: clean, overwrite });
    const list = (r?.saved || []).filter((s) => s && typeof s === "object");
    setSaved(list);
    const paths = { ...savedPaths };
    for (const s of list) {
      if ((s.status === "saved" || (s.status === "exists" && s.identical)) && s.path) paths[str(s.id)] = s.path;
    }
    setSavedPaths(paths);
    const count = list.filter((s) => s.status === "saved").length;
    if (count) {
      const refreshed = await refreshWorkflowsSidebar();
      toast(`Saved ${plural(count, "workflow")} to workflows${clean ? ` / ${clean}` : ""}`, "success",
        { detail: refreshed ? "Find it in ComfyUI's Workflows sidebar." : "Refresh the Workflows sidebar to see it." });
    } else if (list.some((s) => s.status === "exists")) {
      toast("A workflow with that name already exists. Tick Overwrite to replace it.", "info");
    }
    return list.some((s) => s.status === "saved" || s.status === "exists");
  };

  const primary = async () => {
    setBusy(true);
    try {
      if (mode === "full" && !(await save())) return;
      if (n) await queueItems(entries.map((e) => e.item));
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const openOnCanvas = async (w) => {
    try {
      let content;
      try {
        content = await postJson("/civicomfy/workflow/content", { id: w.id });
      } catch (e) {
        if (e?.status === 404 && !e.routeMissing) {
          toast("The server forgot this workflow (it keeps them about 30 minutes). Reading it again…", "info");
          load();
          return;
        }
        throw e;
      }
      const result = await openWorkflowOnCanvas(content?.workflow, str(content?.name || w.name || w.filename), {
        savedPath: savedPaths[str(w.id)] || null,
        confirmReplace: workflowTabsSupported() ? null : () => confirm({ title: "Replace the current workflow?",
          message: "This ComfyUI version opens the workflow in place of the one on the canvas. Unsaved changes there are lost.", confirmLabel: "Open workflow" }),
      });
      if (!result.opened) return;
      toast(`Opened “${result.name}” on the canvas`, "success");
      actions.close();
    } catch (e) {
      toast(errorText(e), "error");
    }
  };

  return html`<div class="cv-col" style="gap:20px">
    ${(data.warnings || []).filter(Boolean).map((w) => html`<${Callout} tone="warning">${str(w)}<//>`)}
    ${mode === "full" ? html`<${Section} title=${workflows.length === 1 ? "Workflow in this file" : `Workflows in this file · ${workflows.length}`}>
      ${!workflows.length ? html`<span class="cv-muted">No workflow found in this file.</span>` : workflows.map((w) => html`<div class="cv-filerow" key=${w.id || w.name}>
        ${workflows.length > 1 ? html`<input type="checkbox" checked=${!w.error && wfPicks[w.id] !== false} disabled=${!!w.error}
          aria-label=${`Include ${w.name}`} onChange=${(e) => setWfPicks({ ...wfPicks, [w.id]: e.currentTarget.checked })} />` : html`<${Icon} name=${w.error ? "alert" : "workflows"} class="cv-muted" />`}
        <span class="cv-col cv-grow" style="gap:2px">
          <span class="cv-strong cv-ellipsis">${w.name || w.filename || "Untitled workflow"}</span>
          <span class="cv-filerow-meta">${[w.filename && w.filename !== w.name ? w.filename : null, Number.isFinite(Number(w.node_count)) ? plural(Number(w.node_count), "node") : null, w.size ? formatBytes(w.size) : null].filter(Boolean).join(" · ")}
            ${w.format === "api" ? html` · <${Badge} tone="muted" title="API format: opens as a new graph with a generated layout">API format<//>` : null}</span>
          ${w.error ? html`<span class="cv-small cv-danger-text">${w.error}</span>` : null}
        </span>
        ${!w.error && w.id ? html`<${Button} size="sm" icon="external" onClick=${() => openOnCanvas(w)}>Open on canvas<//>` : null}
      </div>`)}
    <//>` : null}

    <${Section} title="Models this workflow needs"
      meta=${models.length ? `${installedCount} installed · ${models.length - installedCount - unknownCount} to download · ${unknownCount} without a known source` : null}>
      ${!models.length ? html`<span class="cv-muted">This workflow doesn't load any model files.</span>`
        : models.map((m) => html`<${ModelRow} key=${m.name} m=${m} mode=${mode} pick=${picks[m.name]} setPick=${(p) => setPicks({ ...picks, [m.name]: p })} />`)}
    <//>

    ${companions.length ? html`<${Section} title="Also needed to run">
      ${companions.map((c) => {
        const p = compPicks[c.key] || {};
        const v = c.variants.find((x) => x.id === p.variantId) || c.variants.find((x) => x.default) || c.variants[0];
        return html`<div class="cv-filerow cv-filerow--plain" key=${c.key}>
          <input type="checkbox" checked=${!c.installed && (p.checked ?? c.required)} disabled=${c.installed} aria-label=${`Download ${c.label}`}
            onChange=${(e) => setCompPicks({ ...compPicks, [c.key]: { ...p, checked: e.currentTarget.checked } })} />
          <span class="cv-grow cv-ellipsis">${c.label}<span class="cv-muted"> · ${c.folder} · ${v.filename}</span></span>
          <${StatusDot} tone=${c.installed ? "success" : "warning"}>${c.installed ? "Installed" : `Missing${v.size ? ` · ${formatBytes(v.size)}` : ""}`}<//>
        </div>`;
      })}
    <//>` : null}

    ${missingNodes.length ? html`<${Section} title="Missing custom nodes">
      <${Callout} tone="warning">Install these with ComfyUI-Manager (Civicomfy doesn't install custom nodes), then restart ComfyUI.<//>
      <div class="cv-row cv-wrap" style="gap:6px">${missingNodes.map((nd) => html`<span class="cv-code">${str(nd.type) || "unknown node"}${Number(nd.count) > 1 ? html` <span class="cv-muted">× ${nd.count}</span>` : null}</span>`)}</div>
    <//>` : null}

    ${mode === "full" ? html`<div class="cv-row" style="gap:16px;align-items:flex-end">
      <${Field} label="Save into workflows subfolder" hint="Saved in your ComfyUI workflows folder, so it shows in the Workflows sidebar.">
        <${TextInput} value=${subdir} onChange=${setSubdir} placeholder="(workflows root)" maxlength="64" style="max-width:260px" />
      <//>
      <${Checkbox} fg checked=${overwrite} onChange=${setOverwrite} label="Overwrite a workflow with the same name" />
    </div>` : null}

    ${saved.length ? html`<${Section} title="Saved">${saved.map((s) => html`<div class="cv-row cv-small" style="gap:8px">
      <${StatusDot} tone=${s.status === "saved" ? "success" : s.status === "exists" ? "primary" : "danger"}>${s.status === "saved" ? "Saved" : s.status === "exists" ? "Already there" : "Not saved"}<//>
      <span class="cv-strong">${str(s.name || s.id)}</span>
      <span class="cv-muted cv-ellipsis">${s.status === "error" ? str(s.error) : s.status === "exists" && !s.identical ? `tick Overwrite to replace it${s.suggested_name ? ` (or rename: ${s.suggested_name})` : ""}` : str(s.path)}</span>
    </div>`)}<//>` : null}

    <div class="cv-row">
      <${Button} variant="primary" size="lg" icon="download" busy=${busy}
        disabled=${mode === "canvas" ? !n : !selectedIds.length} onClick=${primary}>
        ${mode === "canvas" ? (n ? `Download ${plural(n, "model")}${sizeText ? ` · ${sizeText}` : ""}` : "Nothing to download")
          : (n ? `Save workflow & download ${plural(n, "model")}${sizeText ? ` · ${sizeText}` : ""}` : "Save workflow")}
      <//>
      ${onRecheck ? html`<${Button} icon="refresh" onClick=${onRecheck}>Check again<//>` : null}
    </div>
  </div>`;
}

async function sourceFromLink(text) {
  const t = text.trim();
  if (!t) return null;
  const r = await getJson("/civicomfy/discover/search", { q: t, limit: 1 });
  const link = r?.link;
  if (!link) throw new Error("Paste a Civitai model link, an AIR, or a Hugging Face link to a .json workflow.");
  if (link.kind === "hf") {
    if (!link.path || !/\.(json|zip)$/i.test(link.path)) throw new Error("Hugging Face workflows are .json or .zip files: link to the file itself.");
    return { source: "hf", repo: link.repo, revision: link.revision || "main", path: link.path };
  }
  let vid = link.version_id;
  if (!vid && link.model_id) {
    const d = await getJson(`/civicomfy/discover/model/${link.model_id}`);
    vid = d?.version?.id;
  }
  if (!vid) throw new Error("Couldn't find a version of that model.");
  return { source: "civitai", model_version_id: vid };
}

function Workflows({ params = {}, active }) {
  const [tab, setTab] = useState(params.source ? "link" : "canvas");
  const [canvasSource, setCanvasSource] = useState(null);
  const [canvasError, setCanvasError] = useState(null);
  const [link, setLink] = useState("");
  const [linkSource, setLinkSource] = useState(params.source || null);
  const [linkError, setLinkError] = useState(null);
  const [resolving, setResolving] = useState(false);

  const checkCanvas = () => {
    const wf = currentCanvasWorkflow();
    if (!wf) {
      setCanvasError("There's no workflow on the canvas.");
      setCanvasSource(null);
      return;
    }
    setCanvasError(null);
    setCanvasSource({ source: "graph", workflow: wf.workflow, name: wf.name, _nonce: Date.now() });
  };
  useEffect(() => {
    if (params.analyzeCanvas) {
      setTab("canvas");
      checkCanvas();
    }
  }, [params.analyzeCanvas]);
  useEffect(() => {
    if (params.source) {
      setTab("link");
      setLinkSource(params.source);
    }
  }, [JSON.stringify(params.source || null)]);
  useEffect(() => {
    if (active && tab === "canvas" && !canvasSource && !canvasError) checkCanvas();
  }, [active, tab]);

  const resolve = async () => {
    setResolving(true);
    setLinkError(null);
    try {
      setLinkSource(await sourceFromLink(link));
    } catch (e) {
      setLinkError(errorText(e));
    } finally {
      setResolving(false);
    }
  };

  const panelSource = canvasSource ? { source: "graph", workflow: canvasSource.workflow, name: canvasSource.name } : null;
  return html`<div class="cv-view">
    <${ViewHeader} title="Workflows" />
    <div style="padding:0 24px"><${Tabs} label="Workflow source" value=${tab} onChange=${setTab}
      tabs=${[{ id: "canvas", label: "This canvas" }, { id: "link", label: "From Civitai or Hugging Face" }]} /></div>
    <div class="cv-scroll"><div class="cv-body" style="max-width:980px">
      ${tab === "canvas" ? html`
        <p class="cv-muted">Every model the open workflow loads, whether it's installed, and where to get what's missing.${canvasSource ? html` Checking <span style="color:var(--cv-fg)">${canvasSource.name}</span>.` : null}</p>
        ${canvasError ? html`<${EmptyState} icon="workflows" title=${canvasError} text="Open or build a workflow, then check it here."><${Button} icon="refresh" onClick=${checkCanvas}>Check again<//><//>`
          : panelSource ? html`<${WorkflowPanel} key=${canvasSource._nonce} source=${panelSource} mode="canvas" onRecheck=${checkCanvas} />` : null}`
      : html`
        <p class="cv-muted">Paste a workflow from Civitai (a model of type Workflow) or a .json workflow on Hugging Face. Civicomfy saves it to your workflows folder and downloads the models it uses.</p>
        <div class="cv-row">
          <${SearchInput} value=${link} onChange=${setLink} onEnter=${resolve} placeholder="https://civitai.com/models/… or https://huggingface.co/…/workflow.json" label="Workflow link" />
          <${Button} variant="primary" busy=${resolving} disabled=${!link.trim()} onClick=${resolve}>Read workflow<//>
        </div>
        ${linkError ? html`<${Callout} tone="danger">${linkError}<//>` : null}
        ${linkSource ? html`<${WorkflowPanel} key=${JSON.stringify(linkSource)} source=${linkSource} mode="full" />`
          : !linkError ? html`<${EmptyState} icon="workflows" title="No workflow yet" text="Paste a link above, or open a Workflow model from Discover." />` : null}`}
    </div></div>
  </div>`;
}

export default { id: "workflows", label: "Workflows", icon: "workflows", order: 3, component: Workflows };
