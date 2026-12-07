// Hugging Face repo detail: pick files (each with its folder), see what the family still needs, download.
import { html, useEffect, useMemo, useState } from "../../html.js";
import { useStore, back, navigate } from "../../store.js";
import { postJson, errorText } from "../../api.js";
import {
  ViewHeader, Button, Badge, Section, EmptyState, Skeleton, SearchInput, Checkbox, Callout, Select, StatusDot, toast,
} from "../../components/index.js";
import { formatBytes, formatCount, formatDate, plural } from "../../lib/format.js";
import { queueItems, useFolders, DownloadsFooter, errorState, RefusalCallout, SafeHtml } from "./common.js";
import { loadDiscover, readDiscover } from "./cache.js";

const MODEL_EXT = /\.(safetensors|sft|gguf|ckpt|pt|pth|bin)$/i;
// .json files that are configs, not ComfyUI workflows.
const NOT_WORKFLOW = /(^|\/)(config|model_index|generation_config|preprocessor_config|scheduler_config|special_tokens_map|added_tokens|vocab|merges|adapter_config|tokenizer[\w.-]*|[\w.-]*\.index|[\w.-]*_config)\.json$/i;

/** ComfyUI workflows in a repo (.json / .zip, minus configs), the linked file first. */
function workflowFiles(files, path) {
  const dir = (p) => p.includes("/") ? p.slice(0, p.lastIndexOf("/")) : "";
  // A folder with config.json / tokenizer.json holds a model: none of its .json files are workflows.
  const modelDirs = new Set((files || []).filter((f) => /(^|\/)(config|tokenizer|model_index)\.json$/i.test(f.path)).map((f) => dir(f.path)));
  const out = (files || []).filter((f) => /\.(json|zip)$/i.test(f.path) && !NOT_WORKFLOW.test(f.path) && !modelDirs.has(dir(f.path))
    && !/(^|\/)(text_encoder|tokenizer|vae|unet|transformer|scheduler)s?\//i.test(f.path)
    && !/(^|\/)(modules|unigram|config_[\w.-]+)\.json$/i.test(f.path));
  return out.sort((a, b) => (b.path === path) - (a.path === path) || a.path.localeCompare(b.path));
}

function HfModelCard({ repo, revision, url, children }) {
  const key = ["readme", repo, revision];
  const [result, setResult] = useState(() => readDiscover(key));
  useEffect(() => {
    let live = true;
    loadDiscover(key, () => postJson("/civicomfy/hf/readme", { repo, revision }))
      .then((data) => { if (live) setResult(data); })
      .catch((e) => {
        if (!live) return;
        // ComfyUI's static fallback can answer an unregistered POST route with a plain-text 405.
        const needsRestart = e.routeMissing || (e.status === 405 && !e.data);
        setResult({ error: needsRestart
          ? { message: "Restart your local ComfyUI instance to load the Civicomfy model-card update." }
          : errorState(e) });
      });
    return () => { live = false; };
  }, [repo, revision]);

  const rev = encodeURIComponent(revision);
  return html`<section class="cv-scroll" aria-label="Model card" style="padding:20px">
    ${children}
    ${!result ? html`<div class="cv-col" aria-busy="true" aria-label="Loading model card">
      <${Skeleton} width="45%" height=${24} /><${Skeleton} height=${16} /><${Skeleton} width="75%" height=${16} />
    </div>` : result.html ? html`
      <${SafeHtml} value=${result.html} class="cv-hf-readme" linkBase=${`${url}/blob/${rev}/README.md`}
        imageBase=${`${url}/resolve/${rev}/README.md`} />
      ${result.truncated ? html`<${Callout} tone="info">This preview is shortened. Open it on Hugging Face to read the full model card.<//>` : null}
    ` : html`<${EmptyState} icon="file" title=${result.error ? "Couldn't load the model card" : "No model card"}
      text=${result.error?.message || "This repository doesn't have a README with a description."}>
      <${Button} href=${url} iconRight="external">Open on Hugging Face<//>
    <//>`}
  </section>`;
}

function picksFromLink(data, path) {
  const selected = path || data?.selected_path;
  // A linked workflow (.json / .zip) opens in Workflows from the list above; it isn't a model to download.
  const file = selected && !/\.(json|zip)$/i.test(selected) && data?.files?.find((f) => f.path === selected && f.allowed);
  return file ? { [file.path]: file.suggested_folder || "" } : {};
}

export function HfDetail({ repo, revision = "main", path = null, folder = null }) {
  const folders = useFolders();
  const hasToken = useStore((s) => s.hfToken?.has_token);
  const key = ["repo", repo, revision];
  const [data, setData] = useState(() => readDiscover(key));
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(!data);
  const [filter, setFilter] = useState(folder ? `${folder.replace(/\/+$/, "")}/` : "");
  const [onlyModels, setOnlyModels] = useState(true);
  const [picked, setPicked] = useState(() => picksFromLink(data, path)); // path -> folder
  const [comp, setComp] = useState({ data: null, loading: false });
  const [compPicks, setCompPicks] = useState({});
  const [busy, setBusy] = useState(false);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const d = await loadDiscover(key, () => postJson("/civicomfy/hf/repo", { repo, revision }));
      setData(d);
      setPicked(picksFromLink(d, path));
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
    const selected = paths.slice(0, 20);
    const cacheKey = ["companions", "hf", data.repo, data.revision, ...selected];
    let live = true;
    const cached = readDiscover(cacheKey);
    setComp((c) => cached ? { data: cached, loading: false } : { ...c, loading: true });
    loadDiscover(cacheKey, () => postJson("/civicomfy/companions", {
      source: "hf", repo: data.repo, revision: data.revision, paths: selected,
    }))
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
  }, [data?.repo, data?.revision, paths.join("|")]);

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
  const repoUrl = `https://huggingface.co/${data.repo}`;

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
      actions=${html`<${Button} href=${repoUrl} iconRight="external">Open on Hugging Face<//>`} />
    <div class="cv-detail-split">
      <${HfModelCard} repo=${data.repo} revision=${data.revision} url=${repoUrl}>
        <div class="cv-col" style="gap:10px;margin-bottom:14px">
          <div class="cv-row cv-wrap cv-muted" style="gap:14px">
            ${data.gated ? html`<${Badge} tone="warning" icon="lock">Gated<//>` : null}
            ${data.private ? html`<${Badge} tone="muted" icon="lock">Private<//>` : null}
            ${data.pipeline_tag ? html`<span class="cv-tag">${data.pipeline_tag}</span>` : null}
            ${data.library ? html`<span class="cv-tag">${data.library}</span>` : null}
            <span>↓ ${formatCount(data.downloads)}</span><span>♥ ${formatCount(data.likes)}</span>
            ${data.last_modified ? html`<span>Updated ${formatDate(data.last_modified)}</span>` : null}
            ${data.revision !== "main" ? html`<span class="cv-mono">@${data.revision}</span>` : null}
          </div>
          ${(() => {
            const wfs = workflowFiles(data.files, path);
            return wfs.length ? html`<${Callout} tone="info" icon="workflows" title=${wfs.length === 1 ? "A workflow in this repo" : `${wfs.length} workflows in this repo`}>
              Civicomfy can save it to your workflows folder and download every model it uses.
              <div class="cv-col" style="gap:6px;margin-top:8px">${wfs.slice(0, 12).map((f) => html`<div class="cv-row" key=${f.path} style="gap:8px">
                <span class="cv-mono cv-small cv-ellipsis cv-grow" title=${f.path}>${f.path}</span>
                <${Button} size="sm" variant=${f.path === path ? "primary" : "secondary"} icon="workflows"
                  onClick=${() => navigate("workflows", { source: { source: "hf", repo: data.repo, revision: data.revision, path: f.path } })}>Open in Workflows<//>
              </div>`)}${wfs.length > 12 ? html`<span class="cv-small cv-muted">Showing 12 of ${wfs.length}.</span>` : null}</div>
            <//>` : null;
          })()}
          ${data.gated && !hasToken ? html`<${RefusalCallout} refusal=${{ code: "hf_gated", message: "This repo is gated: accept its terms on huggingface.co, and add your Hugging Face token in Settings.",
            action: { kind: "settings", label: "Open Settings" } }} />` : null}
        </div>
      <//>
      <aside class="cv-detail-download" aria-label="Download">
        <div class="cv-scroll" style="padding:18px 20px;display:flex;flex-direction:column;gap:14px">
          <${Section} title="Files" meta=${plural(files.length, "file")}>
            <${SearchInput} value=${filter} onChange=${setFilter} placeholder="Filter files" />
            <${Checkbox} checked=${onlyModels} onChange=${setOnlyModels} label="Model files only" />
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
                  ${on ? html`<select class="cv-select" style="height:28px;width:min(145px,40%);font-size:12px" aria-label=${`Folder for ${f.filename}`}
                      value=${picked[f.path]} onChange=${(e) => setPicked({ ...picked, [f.path]: e.currentTarget.value })}>
                    <option value="" disabled>Choose folder…</option>
                    ${[...new Set([picked[f.path], ...(folders?.folders || [])].filter(Boolean))].map((o) => html`<option value=${o}>${o}</option>`)}
                  </select>` : null}
                  <span class="cv-filerow-size">${f.size ? formatBytes(f.size) : ""}</span>
                </div>`;
              })}${files.length > 400 ? html`<span class="cv-small cv-muted">Showing 400 of ${files.length}; filter to find more.</span>` : null}</div>`}
          <//>
          ${chosen.length ? html`<${Section} title="Selected" meta=${plural(chosen.length, "file")}>
            ${chosen.map((f) => html`<div class="cv-row" key=${f.path} style="gap:8px">
              <span class="cv-mono cv-small cv-ellipsis cv-grow" title=${f.path}>${f.filename}</span>
              <span class="cv-small cv-muted">→ ${picked[f.path] || "choose folder"}</span></div>`)}
          <//>` : null}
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
