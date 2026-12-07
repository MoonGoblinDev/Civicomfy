// Gallery image detail panel (session D): prompt with copy, settings, "Made with" against the library, and the
// three actions from the design: Download missing, Open workflow on canvas, Remix in Create.
import { html, useState } from "../../html.js";
import { Button, IconButton, Thumb, Skeleton, EmptyState, Callout, Icon, toast, Badge } from "../../components/index.js";
import { navigate, store } from "../../store.js";
import { getJson, postJson, errorText } from "../../api.js";
import { openWorkflowOnCanvas } from "../../comfy.js";
import { refreshDownloads } from "../../lib/downloads.js";
import { formatBytes, formatCount, timeAgo, copyText, plural } from "../../lib/format.js";

const TYPE_LABEL = { Checkpoint: "checkpoint", LORA: "LoRA", LoCon: "LoCon", DoRA: "DoRA", TextualInversion: "embedding",
  VAE: "VAE", Controlnet: "ControlNet", Upscaler: "upscaler", UNet: "diffusion model" };

function resourceState(r) {
  if (r.state === "installed") return { tone: "success", label: "Installed" };
  if (r.state === "missing") {
    if (r.download?.early_access) return { tone: "warning", label: "Early access" };
    return { tone: "warning", label: r.download?.size_bytes ? `Missing · ${formatBytes(r.download.size_bytes)}` : "Missing" };
  }
  if (r.state === "unmatched") return { tone: "muted", label: null };
  if (r.state === "gated") {
    const labels = { early_access: "Early access", paid: "Paid on Civitai", sign_in: "Needs API key",
      scope: "Key can't download", generation_only: "Generation only", region_blocked: "Not in your region",
      archived: "Archived", unavailable: "Unavailable", hf_gated: "Accept license" };
    return { tone: "warning", label: labels[r.gate?.code] || "Can't download" };
  }
  if (r.why && /generation only/i.test(r.why)) return { tone: "muted", label: "Generation only" };
  return { tone: "danger", label: "Unavailable" };
}

function settingsLine(m) {
  if (!m) return "";
  const bits = [];
  if (m.sampler) bits.push(m.sampler + (m.scheduler && !m.sampler.toLowerCase().includes(m.scheduler.toLowerCase()) ? ` ${m.scheduler}` : ""));
  if (m.steps) bits.push(`${m.steps} steps`);
  if (m.cfg !== null && m.cfg !== undefined) bits.push(`CFG ${m.cfg}`);
  if (m.size) bits.push(`${m.size.width}×${m.size.height}`);
  if (m.clip_skip) bits.push(`clip skip ${m.clip_skip}`);
  if (m.seed !== null && m.seed !== undefined) bits.push(`seed ${m.seed}`);
  return bits.join(" · ");
}

function CopyBlock({ label, text }) {
  const copy = async () => {
    const ok = await copyText(text);
    toast(ok === false ? "Couldn't copy: select the text and copy it yourself." : `${label} copied`, ok === false ? "error" : "success");
  };
  return html`<div class="cv-col" style="gap:6px">
    <div class="cv-row"><span class="cv-label">${label}</span><span class="cv-spacer"></span>
      <button type="button" class="cvg-linkbtn" onClick=${copy} aria-label=${`Copy ${label.toLowerCase()}`}>Copy</button></div>
    <p class="cvg-prompt">${text}</p>
  </div>`;
}

// Text encoders, VAEs and the like mostly live on Hugging Face, not Civitai.
const HF_KINDS = new Set(["Text encoder", "VAE", "CLIP vision", "Audio encoder"]);

function ResourceRow({ r }) {
  const st = resourceState(r);
  // A file found on Hugging Face by name says where it comes from: community repos aren't vetted like the catalog.
  const hfRepo = r.download?.source === "hf" ? r.download.repo : null;
  const kind = TYPE_LABEL[r.type] || r.type;
  const weight = r.weight !== null && r.weight !== undefined ? `weight ${Number(Number(r.weight).toFixed(2))}` : null;
  const version = hfRepo || r.version_name;
  const open = r.model_id ? () => navigate("discover", { model: r.model_id, version: r.version_id })
    : r.download?.repo ? () => navigate("discover", { hf: r.download.repo, revision: r.download.revision, path: r.download.path }) : null;
  let action = null;
  if (r.state === "unmatched" && r.search) {
    action = r.type === "Upscaler"
      ? html`<a class="cvg-act" target="_blank" rel="noopener noreferrer" href=${`https://openmodeldb.info/?q=${encodeURIComponent(r.search)}`}
          title="Search OpenModelDB for this upscaler">Find</a>`
      : html`<button type="button" class="cvg-act" title=${HF_KINDS.has(r.type) ? "Search Hugging Face" : "Search Civitai"}
          onClick=${() => navigate("discover", { q: r.search, source: HF_KINDS.has(r.type) ? "hf" : "civitai", nonce: Date.now() })}>Find</button>`;
  } else if (r.state === "gated" && (r.model_id || r.gate?.action?.url)) {
    action = html`<a class="cvg-act" target="_blank" rel="noopener noreferrer"
      href=${r.gate?.action?.url || `https://civitai.com/models/${r.model_id}?modelVersionId=${r.version_id}`}
      title=${[r.gate?.message, r.gate?.fix].filter(Boolean).join(" ")}>${r.gate?.action?.url ? (r.gate.action.label || "Open") : "Open on Civitai"}</a>`;
  }
  return html`<div class="cvg-res" title=${r.why || ""}>
    <span class=${`cv-dot cv-dot--${st.tone}`} aria-hidden="true" style="margin-top:6px"></span>
    <span class="cvg-res-body">
      ${open ? html`<button type="button" class="cvg-res-name" onClick=${open} title=${`${r.name} · open in Discover`}>${r.name}</button>`
        : html`<span class="cvg-res-name" title=${r.name}>${r.name}</span>`}
      <span class="cvg-res-tags">
        ${kind ? html`<span class="cvg-res-tag">${kind}</span>` : null}
        ${version ? html`<span class="cvg-res-meta" title=${version}>${version}</span>` : null}
        ${weight ? html`<span class="cvg-res-meta">${weight}</span>` : null}
      </span>
      ${st.label || action ? html`<span class="cvg-res-foot">
        ${st.label ? html`<span class=${`cvg-res-state cvg-res-state--${st.tone}`}>${st.label}</span>` : null}
        ${action}</span>` : null}
    </span>
  </div>`;
}

export function DetailSkeleton() {
  return html`<div class="cvg-aside-body" aria-busy="true">
    <${Skeleton} height=${220} radius=${10} />
    <${Skeleton} width="60%" />
    <${Skeleton} height=${90} radius=${8} />
    <${Skeleton} width="80%" height=${11} />
    <${Skeleton} height=${34} radius=${8} /><${Skeleton} height=${34} radius=${8} />
  </div>`;
}

/** detail: the full image detail (null while loading). preview: the grid item, which already carries the creator,
 * prompt and settings: shown at once, with only "Made with" and its buttons waiting for the full detail. */
export function Detail({ detail: full, preview = null, error, onRetry, onRefresh, hero = true, onExpand = null }) {
  const [busy, setBusy] = useState(null);
  if (error) {
    return html`<div class="cvg-empty-aside"><${EmptyState} icon="alert" tone="danger" title="Couldn't load this image"
      text=${errorText(error)}><${Button} onClick=${onRetry}>Try again<//><//></div>`;
  }
  const detail = full || (preview && preview.meta !== undefined ? preview : null);
  if (!detail) return html`<${DetailSkeleton} />`;
  const resolving = !full;  // the preview: models not resolved yet
  const m = detail.meta || {};
  const resources = full?.resources || [];
  const missing = resources.filter((r) => r.download);
  const missingBytes = missing.reduce((n, r) => n + (r.download.size_bytes || 0), 0);
  const wf = detail.workflow || { has_prompt: !!detail.has_workflow };
  const host = store.get().prefs.civitaiHost;

  const downloadMissing = async () => {
    setBusy("download");
    try {
      const items = missing.map((r) => {
        const d = r.download;
        const sub = d.subdir ? { subdir: d.subdir } : {};
        if (d.source === "hf") {
          return { source: "hf", repo: d.repo, revision: d.revision || "main", path: d.path, folder: d.folder,
            ...(d.filename ? { filename: d.filename } : {}), ...sub };
        }
        if (d.source === "catalog") {
          return { source: "catalog", variant_id: d.variant_id, folder: d.folder, ...(d.save_as ? { filename: d.save_as } : {}), ...sub };
        }
        const it = { source: "civitai", model_version_id: d.model_version_id, file_id: d.file_id };
        if (d.folder) it.folder = d.folder;
        if (d.save_as) it.filename = d.save_as;
        if (d.subdir) it.subdir = d.subdir;
        return it;
      });
      const res = await postJson("/civicomfy/download_files", { items, civitai_host: host });
      const results = res?.results || [];
      const queued = results.filter((x) => x.status === "queued").length;
      const exists = results.filter((x) => x.status === "exists").length;
      const failed = results.filter((x) => x.status === "error");
      refreshDownloads();
      if (failed.length) {
        const first = failed[0];
        toast(`${queued ? `Queued ${plural(queued, "file")}. ` : ""}${failed.length} couldn't start: ${first.error}${first.details ? ` (${first.details})` : ""}`,
          "error", { action: { label: "Downloads", onClick: () => navigate("downloads") } });
      } else {
        toast(queued ? `Downloading ${plural(queued, "model")}${exists ? `, ${exists} already here` : ""}` : "Everything is already here",
          "success", { action: queued ? { label: "Downloads", onClick: () => navigate("downloads") } : undefined });
      }
      onRefresh?.();
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setBusy(null);
    }
  };

  const openWorkflow = async () => {
    setBusy("workflow");
    try {
      const res = await getJson(`/civicomfy/gallery/image/${detail.id}/workflow`, { civitai_host: host });
      const data = res.workflow || res.prompt;
      const name = `Civitai image ${detail.id}`;
      const out = await openWorkflowOnCanvas(data, name);
      if (out?.opened) {
        toast(res.workflow ? `Opened "${out.name}" on the canvas` : `Opened "${out.name}" (rebuilt from its API graph)`, "success");
        store.set({ open: false });
      }
    } catch (e) {
      toast(errorText(e) || "Couldn't open this workflow.", "error");
    } finally {
      setBusy(null);
    }
  };

  const remix = () => {
    navigate("create", { remix: {
      source: "gallery", image_id: detail.id, thumb: detail.thumb, page_url: detail.page_url,
      prompt: m.prompt || "", negative_prompt: m.negative || "", width: m.size?.width ?? detail.width,
      height: m.size?.height ?? detail.height, steps: m.steps ?? null, cfg_scale: m.cfg ?? null, seed: m.seed ?? null,
      sampler: m.sampler || null, scheduler: m.scheduler || null, clip_skip: m.clip_skip ?? null,
      denoise: m.denoise ?? null, base_model: detail.base_model || null,
      resources: resources.filter((r) => r.version_id).map((r) => ({ version_id: r.version_id, model_id: r.model_id,
        name: r.name, version_name: r.version_name, type: r.type, weight: r.weight, air: r.air || null,
        base_model: r.base_model || null, installed: !!r.installed })),
    } });
  };

  const stats = detail.stats || {};
  return html`
    <div class="cvg-aside-body">
      ${hero ? html`<div class=${onExpand ? "cvg-hero cvg-hero--zoom" : "cvg-hero"} onClick=${onExpand}
        title=${onExpand ? "Open the full view" : ""}>
        ${onExpand && detail.type !== "audio" ? html`<span class="cvg-hero-zoom" aria-hidden="true">⤢</span>` : null}
        ${detail.type === "audio"
          ? html`<div class="cv-col" style="width:100%;justify-content:center;padding:16px;gap:10px">
              ${detail.thumb ? html`<${Thumb} src=${detail.thumb} type="image" nsfwLevel=${detail.nsfw_level} revealKey=${`gal-${detail.id}`} height=${180} />` : null}
              <audio controls preload="metadata" src=${detail.original || detail.url} style="width:100%"></audio></div>`
          : html`<${Thumb} src=${detail.thumb || detail.url} type=${detail.type} nsfwLevel=${detail.nsfw_level} revealKey=${`gal-${detail.id}`}
              width=${450} />`}
      </div>` : null}
      <div class="cvg-who">
        <span class="cv-avatar" style="width:24px;height:24px;font-size:11px">${(detail.username || "?").slice(0, 1).toUpperCase()}</span>
        <span class="cv-strong cv-ellipsis">${detail.username || "Unknown creator"}</span>
        <span class="cv-spacer"></span>
        <span class="cv-tiny cv-muted">♥ ${formatCount(stats.reactions || 0)}${detail.created_at ? ` · ${timeAgo(detail.created_at)}` : ""}</span>
        <${IconButton} icon="external" size="sm" label="Open on Civitai" href=${detail.page_url} />
      </div>
      ${detail.base_model ? html`<div class="cv-row cv-wrap" style="gap:6px"><${Badge}>${detail.base_model}<//>
        ${wf.has_ui ? html`<${Badge} tone="primary" icon="workflows">ComfyUI workflow<//>` : wf.has_prompt ? html`<${Badge} icon="workflows">ComfyUI graph<//>` : null}</div>` : null}
      ${m.prompt ? html`<${CopyBlock} label="Prompt" text=${m.prompt} />`
        : html`<${Callout} tone="info">The creator didn't publish this image's prompt or settings.<//>`}
      ${m.negative ? html`<${CopyBlock} label="Negative prompt" text=${m.negative} />` : null}
      ${settingsLine(m) ? html`<span class="cv-mono cvg-settings">${settingsLine(m)}</span>` : null}
      <div class="cv-col" style="gap:6px">
        <span class="cv-label">Made with</span>
        ${resolving ? html`<div class="cv-col" style="gap:6px" aria-busy="true"><${Skeleton} height=${34} radius=${8} />
            <${Skeleton} height=${34} radius=${8} /></div>`
          : resources.length ? resources.map((r, i) => html`<${ResourceRow} key=${r.version_id || r.name || i} r=${r} />`)
          : html`<span class="cv-small cv-muted">Civitai lists no models for this image.</span>`}
      </div>
    </div>
    <div class="cvg-aside-foot">
      ${resolving ? html`<${Skeleton} height=${36} radius=${8} />` : missing.length ? html`<${Button} variant="primary" icon="download" busy=${busy === "download"} onClick=${downloadMissing}>
          Download ${plural(missing.length, "missing model")}${missingBytes ? ` · ${formatBytes(missingBytes)}` : ""}<//>`
        : resources.length && resources.every((r) => r.installed)
          ? html`<${Button} variant="secondary" icon="check" disabled>Everything is installed<//>` : null}
      <div class="cv-row" style="gap:8px">
        ${wf.has_ui || wf.has_prompt ? html`<${Button} variant="secondary" class="cv-grow" busy=${busy === "workflow"} onClick=${openWorkflow}
          title=${wf.has_ui ? "Open the creator's ComfyUI workflow in a new tab" : "Only the API graph was published: it opens auto-laid-out"}>
           ${wf.has_ui ? "Open workflow" : "Open as graph"}<//>` : null}
        <${Button} variant="secondary" class="cv-grow" icon="create" onClick=${remix} disabled=${!m.prompt || resolving}
          title=${m.prompt ? "Prefill Create with this prompt, settings and models" : "No prompt to remix"}>Remix in Create<//>
      </div>
    </div>`;
}
