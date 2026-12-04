// Hugging Face repo detail: pick files (each with its folder), see what the family still needs, download.
import { html, useEffect, useMemo, useState } from "../../html.js";
import { useStore, back } from "../../store.js";
import { postJson, errorText } from "../../api.js";
import {
  ViewHeader, Button, Badge, Section, EmptyState, Skeleton, SearchInput, Checkbox, Callout, Select, StatusDot, toast,
} from "../../components/index.js";
import { formatBytes, formatCount, formatDate, plural } from "../../lib/format.js";
import { queueItems, useFolders, DownloadsFooter, errorState, RefusalCallout } from "./common.js";

const MODEL_EXT = /\.(safetensors|sft|gguf|ckpt|pt|pth|bin)$/i;

export function HfDetail({ repo, revision = "main", path = null, folder = null }) {
  const folders = useFolders();
  const hasToken = useStore((s) => s.hfToken?.has_token);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState(folder ? `${folder.replace(/\/+$/, "")}/` : "");
  const [onlyModels, setOnlyModels] = useState(true);
  const [picked, setPicked] = useState({});          // path -> folder
  const [comp, setComp] = useState({ data: null, loading: false });
  const [compPicks, setCompPicks] = useState({});
  const [busy, setBusy] = useState(false);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const d = await postJson("/civicomfy/hf/repo", { repo, revision });
      setData(d);
      const pre = {};
      const sel = path || d.selected_path;
      for (const f of d.files || []) if (sel && f.path === sel && f.allowed) pre[f.path] = f.suggested_folder || "";
      setPicked(pre);
    } catch (e) {
      setError(errorState(e));
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { load(); }, [repo, revision]);

  const paths = Object.keys(picked);
  useEffect(() => {
    if (!data || !paths.length) {
      setComp({ data: null, loading: false });
      return undefined;
    }
    let live = true;
    setComp((c) => ({ ...c, loading: true }));
    postJson("/civicomfy/companions", { source: "hf", repo: data.repo, revision: data.revision, paths: paths.slice(0, 20) })
      .then((d) => {
        if (!live) return;
        setComp({ data: d, loading: false });
        // Companions that live in this same repo are ticked in the file list instead of coming from the catalog.
        const inRepo = {};
        for (const c of d?.companions || []) {
          if (c.installed || !c.required) continue;
          const v = (c.variants || []).find((x) => x.default) || (c.variants || [])[0];
          const p = v?.same_repo_path || (c.same_repo && c.path);
          if (p && (data.files || []).some((f) => f.path === p) && picked[p] === undefined) inRepo[p] = c.folder || "";
        }
        if (Object.keys(inRepo).length) setPicked((cur) => ({ ...cur, ...inRepo }));
      })
      .catch(() => live && setComp({ data: null, loading: false }));
    return () => { live = false; };
  }, [data?.repo, paths.join("|")]);

  const files = useMemo(() => (data?.files || []).filter((f) => (!onlyModels || (f.allowed && MODEL_EXT.test(f.path)))
    && (!filter || f.path.toLowerCase().includes(filter.toLowerCase()))), [data, filter, onlyModels]);

  if (loading && !data) {
    return html`<div class="cv-view"><${ViewHeader} back=${{ label: "Discover", onClick: () => back("discover") }} title=${repo} />
      <div class="cv-body"><${Skeleton} height=${40} /><${Skeleton} height=${40} /><${Skeleton} height=${40} /></div></div>`;
  }
  if (error && !data) {
    const gated = error.code === "gated" || /gated|accept/i.test(error.message);
    return html`<div class="cv-view"><${ViewHeader} back=${{ label: "Discover", onClick: () => back("discover") }} title=${repo} />
      <${EmptyState} icon=${gated ? "lock" : "alert-circle"} tone=${gated ? "warning" : "danger"} title=${error.message} text=${error.fix}>
        <${Button} icon="refresh" onClick=${load}>Try again<//>
        <${Button} href=${`https://huggingface.co/${repo}`} iconRight="external">Open on Hugging Face<//>
      <//></div>`;
  }

  const companions = (comp.data?.companions || []).filter((c) => c.variants?.length);
  const compItems = [];
  for (const c of companions) {
    if (c.installed) continue;
    const pick = compPicks[c.key] || {};
    if (!(pick.checked ?? c.required)) continue;
    const v = c.variants.find((x) => x.id === pick.variantId) || c.variants.find((x) => x.default) || c.variants[0];
    const inRepo = v.same_repo_path && picked[v.same_repo_path] !== undefined;
    if (!inRepo) compItems.push({ item: { source: "catalog", variant_id: String(v.id) }, size: v.size || 0 });
  }
  const chosen = (data.files || []).filter((f) => picked[f.path] !== undefined);
  const total = chosen.reduce((a, f) => a + (f.size || 0), 0) + compItems.reduce((a, c) => a + c.size, 0);
  const count = chosen.length + compItems.length;
  const missingFolder = chosen.some((f) => !picked[f.path]);

  const download = async () => {
    setBusy(true);
    try {
      const items = chosen.map((f) => ({ source: "hf", repo: data.repo, revision: data.revision, path: f.path, folder: picked[f.path] }));
      for (const c of compItems) items.push(c.item);
      await queueItems(items, { where: [...new Set(chosen.map((f) => picked[f.path]))].join(", ") });
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setBusy(false);
    }
  };

  return html`<div class="cv-view">
    <${ViewHeader} back=${{ label: "Discover", onClick: () => back("discover") }} title=${data.repo}
      actions=${html`<${Button} href=${data.url || `https://huggingface.co/${data.repo}`} iconRight="external">Open on Hugging Face<//>`} />
    <div style="flex:1;min-height:0;display:flex">
      <section class="cv-scroll" aria-label="Files" style="padding:20px;display:flex;flex-direction:column;gap:12px">
        <div class="cv-row cv-wrap cv-muted" style="gap:14px">
          ${data.gated ? html`<${Badge} tone="warning" icon="lock">Gated<//>` : null}
          ${data.private ? html`<${Badge} tone="muted" icon="lock">Private<//>` : null}
          ${data.pipeline_tag ? html`<span class="cv-tag">${data.pipeline_tag}</span>` : null}
          ${data.library ? html`<span class="cv-tag">${data.library}</span>` : null}
          <span>↓ ${formatCount(data.downloads)}</span><span>♥ ${formatCount(data.likes)}</span>
          ${data.last_modified ? html`<span>Updated ${formatDate(data.last_modified)}</span>` : null}
          ${data.revision !== "main" ? html`<span class="cv-mono">@${data.revision}</span>` : null}
        </div>
        ${data.gated && !hasToken ? html`<${RefusalCallout} refusal=${{ code: "hf_gated", message: "This repo is gated: accept its terms on huggingface.co, and add your Hugging Face token in Settings.",
          action: { kind: "settings", label: "Open Settings" } }} />` : null}
        <div class="cv-row">
          <${SearchInput} value=${filter} onChange=${setFilter} placeholder="Filter files" />
          <${Checkbox} checked=${onlyModels} onChange=${setOnlyModels} label="Model files only" />
        </div>
        ${!files.length ? html`<${EmptyState} icon="file" title="No files match" text=${onlyModels ? "This repo may hold only configs or code; untick Model files only." : null} />`
          : html`<div class="cv-col" style="gap:6px">${files.slice(0, 400).map((f) => {
            const on = picked[f.path] !== undefined;
            return html`<div key=${f.path} class=${`cv-filerow ${on ? "cv-filerow--on" : ""}`} style="gap:10px">
              <input type="checkbox" checked=${on} disabled=${!f.allowed} aria-label=${`Download ${f.path}`}
                onChange=${(e) => {
                  const next = { ...picked };
                  if (e.currentTarget.checked) next[f.path] = f.suggested_folder || "";
                  else delete next[f.path];
                  setPicked(next);
                }} />
              <span class="cv-col cv-grow" style="gap:2px">
                <span class="cv-filerow-name cv-ellipsis" title=${f.path}>${f.path}</span>
                ${!f.allowed ? html`<span class="cv-filerow-meta">Not a model file Civicomfy downloads</span>` : null}
              </span>
              ${on ? html`<select class="cv-select" style="height:28px;width:170px;font-size:12px" aria-label=${`Folder for ${f.filename}`}
                  value=${picked[f.path]} onChange=${(e) => setPicked({ ...picked, [f.path]: e.currentTarget.value })}>
                <option value="" disabled>Choose folder…</option>
                ${[...new Set([picked[f.path], ...(folders?.folders || [])].filter(Boolean))].map((o) => html`<option value=${o}>${o}</option>`)}
              </select>` : null}
              <span class="cv-filerow-size">${f.size ? formatBytes(f.size) : ""}</span>
            </div>`;
          })}${files.length > 400 ? html`<span class="cv-small cv-muted">Showing 400 of ${files.length}; filter to find more.</span>` : null}</div>`}
      </section>
      <aside aria-label="Download" style="width:380px;flex-shrink:0;border-left:1px solid var(--cv-border);display:flex;flex-direction:column">
        <div class="cv-scroll" style="padding:18px 20px;display:flex;flex-direction:column;gap:14px">
          <${Section} title="Selected" meta=${chosen.length ? plural(chosen.length, "file") : null}>
            ${chosen.length ? chosen.map((f) => html`<div class="cv-row" key=${f.path} style="gap:8px">
              <span class="cv-mono cv-small cv-ellipsis cv-grow" title=${f.path}>${f.filename}</span>
              <span class="cv-small cv-muted">→ ${picked[f.path] || "choose folder"}</span></div>`)
              : html`<span class="cv-small cv-muted">Tick the files you want on the left.</span>`}
          <//>
          ${comp.data?.family ? html`<span class="cv-small cv-muted">${comp.data.family.label} family</span>` : null}
          ${companions.length ? html`<${Section} title="Needed to run">
            ${companions.map((c) => {
              const pick = compPicks[c.key] || {};
              const v = c.variants.find((x) => x.id === pick.variantId) || c.variants.find((x) => x.default) || c.variants[0];
              const checked = pick.checked ?? c.required;
              return html`<div key=${c.key} class="cv-row" style="gap:8px">
                <input type="checkbox" checked=${checked && !c.installed} disabled=${c.installed} aria-label=${`Download ${c.label}`}
                  onChange=${(e) => setCompPicks({ ...compPicks, [c.key]: { ...pick, checked: e.currentTarget.checked } })} />
                <span class="cv-grow cv-col" style="gap:2px"><span class="cv-ellipsis">${c.label}<span class="cv-muted"> · ${c.folder}</span></span>
                  ${c.variants.length > 1 && !c.installed ? html`<${Select} value=${v.id} style="height:28px;font-size:12px"
                    options=${c.variants.map((x) => ({ value: x.id, label: [x.filename, x.precision, x.size ? formatBytes(x.size) : null, x.source_label].filter(Boolean).join(" · ") }))}
                    onChange=${(id) => setCompPicks({ ...compPicks, [c.key]: { ...pick, variantId: id } })} />` : null}</span>
                <${StatusDot} tone=${c.installed ? "success" : "warning"}>${c.installed ? "Installed" : "Missing"}<//>
              </div>`;
            })}
          <//>` : null}
          ${(comp.data?.warnings || []).map((w) => html`<${Callout} tone="warning">${w}<//>`)}
        </div>
        <div style="padding:14px 20px 18px;border-top:1px solid var(--cv-border)" class="cv-col">
          ${missingFolder ? html`<span class="cv-small cv-warning-text">Choose a folder for every file.</span>` : null}
          <${Button} variant="primary" size="lg" block busy=${busy} disabled=${!count || missingFolder} icon="download" onClick=${download}>
            ${count ? `Download ${plural(count, "file")}${total ? ` · ${formatBytes(total)}` : ""}` : "Pick files to download"}<//>
          <span class="cv-tiny cv-muted" style="text-align:center">Files with a published SHA256 are verified when they finish.</span>
        </div>
      </aside>
    </div>
    <${DownloadsFooter} />
  </div>`;
}
