// Civitai model detail: gallery strip, trigger words, description, licence, versions; on the right the variant
// picker, extra files, "Needed to run" (companions catalog), where it's saved, and one Download button.
import { html, useEffect, useMemo, useRef, useState } from "../../html.js";
import { store, useStore, navigate, back } from "../../store.js";
import { getJson, postJson, routeAvailable, errorText } from "../../api.js";
import {
  ViewHeader, Button, Badge, StatusDot, Section, Card, EmptyState, Spinner, Skeleton, Thumb, FileRow, Select,
  ChipSelect, Callout, Icon, toast,
} from "../../components/index.js";
import { formatBytes, formatCount, formatDate, timeUntil, copyText, plural } from "../../lib/format.js";
import { SafeHtml, SaveTarget, RefusalCallout, queueItems, useFolders, DownloadsFooter, errorState } from "./common.js";
import { loadDiscover, readDiscover } from "./cache.js";
import { openImageViewer } from "../gallery/Viewer.js";

function fileMeta(f) {
  return [f.type !== "Model" ? f.type : null, f.format, f.fp, f.size && f.size !== "full" ? f.size : null, f.quant]
    .filter(Boolean).join(" · ");
}

function GatingBadges({ gating, installed }) {
  if (!gating) return null;
  const out = [];
  if (installed) out.push(html`<${Badge} tone="success" icon="check">Installed<//>`);
  if (gating.early_access) {
    const left = timeUntil(gating.early_access.ends_at);
    out.push(html`<${Badge} tone="warning" icon="clock" title=${`Free after ${formatDate(gating.early_access.ends_at)}`}>
      Early access${left ? ` · ${left} left` : ""}<//>`);
  }
  if (gating.paid) out.push(html`<${Badge} tone="warning" icon="coins">Paid on Civitai<//>`);
  if (gating.generation_only) out.push(html`<${Badge} tone="warning" icon="sparkles">Generation only<//>`);
  if (gating.archived) out.push(html`<${Badge} tone="muted" icon="archive">Archived<//>`);
  return out.length ? html`<div class="cv-row cv-wrap" style="gap:6px">${out}</div>` : null;
}

function gatingCallout(gating, url) {
  if (!gating) return null;
  if (gating.generation_only) {
    return { code: "generation_only", message: "Generation only: the creator allows this model only on Civitai's generator.",
      fix: "It can't be downloaded.", action: { kind: "open_civitai", label: "Open on Civitai", url } };
  }
  if (gating.archived) return { code: "archived", message: "Archived: the creator archived this model.", fix: "Its files may no longer download." };
  if (gating.paid) return { code: "paid", message: "Paid access: this model is sold on Civitai.",
    fix: "If you bought it with your key's account, Download works. Otherwise buy it on Civitai first.",
    action: { kind: "open_civitai", label: "Buy on Civitai", url } };
  if (gating.early_access) return { code: "early_access", message: `Early access until ${formatDate(gating.early_access.ends_at)}.`,
    fix: "If you bought early access, Download works. Otherwise buy it on Civitai or wait.",
    action: { kind: "open_civitai", label: "Open on Civitai", url } };
  return null;
}

/** Main-file variants: a radio list, narrowed by format / precision / quant chips when there are many. */
function VariantPicker({ files, value, onChange }) {
  const [fmt, setFmt] = useState(null);
  const [fp, setFp] = useState(null);
  const formats = [...new Set(files.map((f) => f.format).filter(Boolean))];
  const fps = [...new Set(files.filter((f) => !fmt || f.format === fmt).map((f) => f.quant || f.fp).filter(Boolean))];
  const shown = files.filter((f) => (!fmt || f.format === fmt) && (!fp || (f.quant || f.fp) === fp));
  return html`<${Section} title="Variant" meta=${plural(files.length, "file")}>
    ${files.length > 4 ? html`<div class="cv-row cv-wrap" style="gap:6px">
      ${formats.length > 1 ? html`<${ChipSelect} size="sm" k="Format" value=${fmt} options=${formats} onChange=${(v) => { setFmt(v); setFp(null); }} />` : null}
      ${fps.length > 1 ? html`<${ChipSelect} size="sm" k=${fmt === "GGUF" ? "Quant" : "Precision"} value=${fp} options=${fps} onChange=${setFp} />` : null}
    </div>` : null}
    <div class="cv-col" style="gap:6px" role="radiogroup" aria-label="Variant">
      ${shown.map((f) => html`<${FileRow} key=${f.id} radio group="cv-variant" name=${f.name} meta=${fileMeta(f) || "Model"}
        size=${f.size_bytes} checked=${value === f.id} onToggle=${() => onChange(f.id)}
        state=${f.installed ? { tone: "success", label: "Installed" } : f.scan?.danger ? { tone: "danger", label: "Failed scan" } : null} />`)}
    </div>
  <//>`;
}

function TriggerWords({ words }) {
  if (!words?.length) return null;
  const copy = async (text, what) => {
    if (await copyText(text)) toast(`Copied ${what}`, "success", { duration: 2000 });
    else toast("Couldn't copy: your browser blocked the clipboard.", "warning");
  };
  return html`<${Card} pad>
    <div class="cv-row"><span class="cv-strong">How to use</span><span class="cv-spacer"></span>
      ${words.length > 1 ? html`<${Button} size="sm" variant="secondary" icon="copy" onClick=${() => copy(words.join(", "), "all trigger words")}>Copy all<//>` : null}
    </div>
    <div class="cv-row cv-wrap" style="gap:6px">
      ${words.map((w) => html`<button type="button" class="cv-code cv-row" style="gap:6px;cursor:pointer" title="Copy"
        onClick=${() => copy(w, "trigger")} aria-label=${`Copy trigger ${w}`}>
        <span>${w}</span><${Icon} name="copy" size=${12} class="cv-muted" /></button>`)}
    </div>
  <//>`;
}

function Licence({ items }) {
  if (!items?.length) return null;
  return html`<${Section} title="Licence" class="cv-section--card">
    <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px 16px">
      ${items.map((l) => html`<div class="cv-row" key=${l.key} style="gap:6px">
        <${Icon} name=${l.allowed ? "check" : "x"} size=${14} class=${l.allowed ? "cv-success-text" : "cv-danger-text"} />
        <span class=${l.allowed ? "" : "cv-muted"}>${l.label}</span>
        <span class="cv-sr">${l.allowed ? "allowed" : "not allowed"}</span>
      </div>`)}
    </div>
  <//>`;
}

function Gallery({ images, model, version }) {
  if (!images?.length) {
    return html`<div class="cv-thumb" style="height:200px;border-radius:10px"><div class="cv-thumb-empty"><${Icon} name="image" size=${28} /></div></div>`;
  }
  const shown = images.slice(0, 4);
  const extra = images.length - shown.length;
  // "+N": every image of this version, on the model's own images page (laid out like Gallery).
  const more = () => navigate("discover", { model: model.id, version: version.id, gallery: 1 });
  // Civitai-style full view: every image of this version, with its prompt, settings and models beside it.
  const viewerItems = images.map((im) => ({ ...im, type: im.video ? "video" : "image", revealKey: `img-${im.url}` }));
  const view = (i) => openImageViewer({ items: viewerItems, index: i });
  const tile = (img, i) => html`<button type="button" key=${i} style=${`padding:0;border:0;background:none;${i === 0 ? "grid-row:span 2" : ""}`}
      aria-label=${`Open image ${i + 1}`} onClick=${() => view(i)}>
    <${Thumb} src=${img.url} type="image" nsfwLevel=${img.nsfw_level} rounded=${10} style="height:100%;width:100%"
      revealKey=${`img-${img.url}`} badges=${i === 0 && img.has_meta ? html`<${Badge} tone="overlay">Prompt & settings available<//>` : null} />
  </button>`;
  return html`<div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));grid-template-rows:200px 120px;gap:8px">
    ${shown.map(tile)}
    ${extra > 0 ? html`<button type="button" class="cvd-more" aria-label="See all of this version's images"
      onClick=${more}>
      <${Thumb} src=${images[shown.length].url} type="image" nsfwLevel=${images[shown.length].nsfw_level} rounded=${10}
        revealKey=${`img-${images[shown.length].url}`} style="height:100%;width:100%" />
      <span class="cvd-more-veil"><span class="cvd-more-n">+${extra}</span><span>See all</span></span>
    </button>` : null}
  </div>`;
}

const ROLE_LABEL = { text_encoder: "Text encoder", vae: "VAE", lora: "LoRA", clip_vision: "CLIP vision", upscaler: "Upscaler",
  controlnet: "ControlNet", audio_encoder: "Audio encoder", diffusion_model: "Diffusion model", checkpoint: "Checkpoint" };
const realPrecision = (p) => (p && p !== "default" ? p : null);

/** "Needed to run": the family's companion files from the catalog. picks[key] = {checked, variantId}. */
function NeededToRun({ data, loading, error, picks, setPicks }) {
  const companions = (data?.companions || []).filter((c) => Array.isArray(c.variants) && c.variants.length);
  const variantOf = (c) => c.variants.find((v) => v.id === picks[c.key]?.variantId) || c.variants.find((v) => v.default) || c.variants[0];
  // Precision applies to what still downloads, and only when those files offer a real choice of precision.
  const pending = companions.filter((c) => !c.installed);
  const precisions = [...new Set(pending.flatMap((c) => c.variants.map((v) => realPrecision(v.precision))).filter(Boolean))];
  const current = [...new Set(pending.map((c) => realPrecision(variantOf(c).precision)).filter(Boolean))];
  const pickPrecision = (p) => {
    const next = { ...picks };
    for (const c of pending) {
      const v = c.variants.find((x) => x.precision === p);
      if (v) next[c.key] = { ...(next[c.key] || {}), variantId: v.id };
    }
    setPicks(next);
  };
  const family = data?.family;
  return html`<${Section} title="Needed to run" meta=${family ? `${family.label} family` : null}
      actions=${precisions.length > 1 ? html`<${ChipSelect} size="sm" k="Precision" value=${current.length === 1 ? current[0] : null}
        anyLabel="Mixed" clearable=${false} options=${precisions} onChange=${(p) => p && pickPrecision(p)}
        label="Precision of the files still to download" />` : null}>
    ${loading ? html`<div class="cv-col" style="gap:6px"><${Skeleton} height=${58} radius=${10} /><${Skeleton} height=${58} radius=${10} /></div>`
      : error ? html`<span class="cv-small cv-muted">Couldn't check what this model needs: ${error}</span>`
        : !companions.length ? html`<span class="cv-small cv-muted">${family?.self_contained ? "Nothing else: this model is self-contained."
          : family ? "Nothing else listed for this family." : "Unknown family: check the model page for what it needs."}</span>`
          : html`<div class="cvd-needs">${companions.map((c) => {
            const pick = picks[c.key] || {};
            const variant = variantOf(c);
            const checked = !c.installed && (pick.checked ?? c.required);
            const set = (patch) => setPicks({ ...picks, [c.key]: { ...pick, ...patch } });
            const source = String(variant.source_label || "").replace(/^Hugging Face \((.+)\)$/, "Hugging Face · $1");
            const Tag = c.installed ? "div" : "label";
            return html`<${Tag} key=${c.key} class=${`cvd-need${c.installed ? " cvd-need--ok" : checked ? " cvd-need--on" : ""}`}
                title=${c.installed ? c.installed_path || "" : c.note || ""}>
              ${c.installed ? html`<span class="cvd-need-mark" aria-hidden="true"><${Icon} name="check" size=${13} /></span>`
                : html`<input type="checkbox" class="cvd-need-mark" checked=${checked} aria-label=${`Download ${c.label}`}
                    onChange=${(e) => set({ checked: e.currentTarget.checked })} />`}
              <span class="cvd-need-body">
                <span class="cvd-need-title"><span class="cvd-need-name">${c.label}</span>
                  <span class="cvd-need-kind">${ROLE_LABEL[c.role] || c.folder}</span>
                  ${c.required ? null : html`<span class="cvd-need-kind">Optional</span>`}</span>
                <span class="cvd-need-file">${(c.installed && c.installed_path ? c.installed_path.split(/[\\/]/).pop() : variant.filename)}</span>
                ${c.installed ? null : html`<span class="cvd-need-src">
                  ${c.variants.length > 1 ? html`<select class="cvd-need-variant" aria-label=${`Which ${c.label}`} value=${variant.id}
                      onClick=${(e) => e.stopPropagation()} onChange=${(e) => set({ variantId: e.currentTarget.value })}>
                      ${c.variants.map((v) => html`<option value=${v.id}>${[realPrecision(v.precision), v.size ? formatBytes(v.size) : null,
                        String(v.source_label || "").replace(/ \(.+\)$/, "")].filter(Boolean).join(" · ")}</option>`)}
                    </select>` : html`<span class="cv-ellipsis">${source}</span>`}
                  ${c.note ? html`<span class="cv-ellipsis">${c.note.replace(/^Optional:\s*/i, "")}</span>` : null}</span>`}
              </span>
              <span class=${`cvd-need-state${c.installed ? " cvd-need-state--ok" : ""}`}>
                ${c.installed ? "Installed" : variant.size ? formatBytes(variant.size) : "Missing"}</span>
            </${Tag}>`;
          })}</div>`}
    ${(data?.warnings || []).map((w) => html`<span class="cv-small cv-warning-text">${w}</span>`)}
  <//>`;
}

function primaryFile(detail) {
  const files = detail?.version?.files || [];
  const mains = files.filter((f) => f.kind === "model");
  return mains.find((f) => f.primary) || mains[0] || files[0];
}

export function CivitaiDetail({ modelId, versionId }) {
  const prefs = useStore((s) => s.prefs);
  const folders = useFolders();
  const cacheKey = (vid) => ["civitai", prefs.civitaiHost, String(modelId), String(vid ?? "")];
  const [detail, setDetail] = useState(() => readDiscover(cacheKey(versionId)));
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(!detail);
  const [fileId, setFileId] = useState(() => primaryFile(detail)?.id ?? null);
  const [extras, setExtras] = useState({});
  const defaultTarget = (data) => ({ folder: primaryFile(data)?.folder || prefs.defaultModelType || "", subdir: "", filename: "", force: false });
  const [target, setTarget] = useState(() => defaultTarget(detail));
  const [comp, setComp] = useState({ data: null, loading: false, error: null });
  const [picks, setPicks] = useState({});
  const [refusal, setRefusal] = useState(null);
  const [busy, setBusy] = useState(false);
  // on: true | false | null (unknown: no key, or the key can't read bookmarks; `why` says which).
  const [bookmark, setBookmark] = useState({ available: false, on: null, busy: false, why: null });
  const reqRef = useRef(0);

  const load = async (vid) => {
    const n = ++reqRef.current;
    const key = cacheKey(vid);
    const cached = readDiscover(key);
    setLoading(!cached);
    setError(null);
    setRefusal(null);
    try {
      const d = cached || await loadDiscover(key, () => getJson(`/civicomfy/discover/model/${modelId}`, {
        version: vid || undefined, host: prefs.civitaiHost,
      }));
      if (n !== reqRef.current) return;
      setDetail(d);
      setFileId(primaryFile(d)?.id ?? null);
      setExtras({});
      setTarget(defaultTarget(d));
    } catch (e) {
      if (n === reqRef.current) setError(errorState(e));
    } finally {
      if (n === reqRef.current) setLoading(false);
    }
  };

  useEffect(() => {
    load(versionId);
    return () => { reqRef.current++; };
  }, [modelId, versionId, prefs.civitaiHost]);
  useEffect(() => {
    let live = true;
    routeAvailable("/civicomfy/social/bookmark").then(async (ok) => {
      if (!live) return;
      setBookmark((b) => ({ ...b, available: ok }));
      if (!ok) return;
      try {
        const r = await getJson("/civicomfy/social/bookmark", { model_id: modelId });
        if (live) setBookmark((b) => ({ ...b, on: typeof r?.bookmarked === "boolean" ? r.bookmarked : null,
          why: r?.bookmarked === null || r?.bookmarked === undefined ? (r?.message || null) : null }));
      } catch (e) {
        if (live) setBookmark((b) => ({ ...b, on: null, why: e.message }));
      }
    });
    return () => { live = false; };
  }, [modelId]);

  // Companions follow the chosen version + file.
  useEffect(() => {
    if (!detail || !fileId) return;
    let live = true;
    const key = ["companions", "civitai", prefs.civitaiHost, detail.model.id, detail.version.id, fileId];
    const cached = readDiscover(key);
    setComp({ data: cached, loading: !cached, error: null });
    loadDiscover(key, () => postJson("/civicomfy/companions", {
      model_url_or_id: String(detail.model.id), model_version_id: detail.version.id, file_id: fileId, civitai_host: prefs.civitaiHost,
    }))
      .then((data) => live && setComp({ data, loading: false, error: null }))
      .catch((e) => live && setComp({ data: null, loading: false, error: e.message }));
    return () => { live = false; };
  }, [detail?.version?.id, fileId, prefs.civitaiHost]);

  const files = detail?.version?.files || [];
  const mains = files.filter((f) => f.kind === "model");
  const extraFiles = files.filter((f) => f.kind !== "model");
  const main = files.find((f) => f.id === fileId) || null;
  const companionItems = useMemo(() => {
    const out = [];
    for (const c of comp.data?.companions || []) {
      if (c.installed || !c.variants?.length) continue;
      const pick = picks[c.key] || {};
      const checked = pick.checked ?? c.required;
      if (!checked) continue;
      const v = c.variants.find((x) => x.id === pick.variantId) || c.variants.find((x) => x.default) || c.variants[0];
      out.push({ item: { source: "catalog", variant_id: String(v.id) }, size: v.size || 0, label: c.label });
    }
    return out;
  }, [comp.data, picks]);

  if (loading && !detail) {
    return html`<div class="cv-view"><${ViewHeader} back=${{ label: "Discover", onClick: () => back("discover") }} title="Loading…" />
      <div class="cv-body"><${Skeleton} height=${200} /><${Skeleton} width="60%" /><${Skeleton} width="40%" /></div></div>`;
  }
  if (error && !detail) {
    return html`<div class="cv-view"><${ViewHeader} back=${{ label: "Discover", onClick: () => back("discover") }} title="Model" />
      <${EmptyState} icon=${error.code === "unavailable" ? "ban" : "alert-circle"} tone=${error.code === "unavailable" || error.code === "archived" ? "warning" : "danger"}
        title=${error.message} text=${error.fix}>
        <${Button} icon="refresh" onClick=${() => load(versionId)}>Try again<//>
        <${Button} variant="ghost" onClick=${() => back("discover")}>Back to Discover<//>
      <//></div>`;
  }

  const { model, version, versions } = detail;
  const versionOptions = versions.map((v) => ({
    value: v.id,
    label: [v.name, v.base_model].filter(Boolean).join(" · "),
    hint: [v.installed && "Installed", v.early_access && "Early access", v.paid && "Paid"].filter(Boolean).join(" · "),
  }));
  const gating = version.gating;
  const blocked = gating.generation_only;
  const extraItems = extraFiles.filter((f) => extras[f.id]);
  const mainNeeded = main && (!main.installed || target.force);
  const count = (mainNeeded ? 1 : 0) + extraItems.length + companionItems.length;
  const total = (mainNeeded ? main.size_bytes || 0 : 0) + extraItems.reduce((a, f) => a + (f.size_bytes || 0), 0)
    + companionItems.reduce((a, c) => a + (c.size || 0), 0);
  const callout = refusal || gatingCallout(gating, version.url);
  const where = [target.folder, target.subdir].filter(Boolean).join(" / ");

  const download = async () => {
    if (!main || busy) return;
    setBusy(true);
    setRefusal(null);
    try {
      if (mainNeeded) {
        const pre = await postJson("/civicomfy/discover/precheck", { version_id: version.id, file_id: main.id, model_id: model.id,
          usage_control: gating.usage_control, civitai_host: prefs.civitaiHost });
        if (pre && pre.ok === false) {
          setRefusal(pre);
          return;
        }
      }
      const items = [];
      if (mainNeeded) {
        items.push({ source: "civitai", model_version_id: version.id, file_id: main.id, folder: target.folder || undefined,
          subdir: target.subdir || undefined, filename: target.filename || undefined });
      }
      for (const f of extraItems) items.push({ source: "civitai", model_version_id: version.id, file_id: f.id, folder: f.folder || target.folder || undefined });
      for (const c of companionItems) items.push(c.item);
      if (!items.length) {
        toast("Everything is already installed.", "info");
        return;
      }
      await queueItems(items, { where, force: target.force });
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const toggleBookmark = async () => {
    setBookmark((b) => ({ ...b, busy: true }));
    try {
      const r = await postJson("/civicomfy/social/bookmark", { model_id: model.id, version_id: version.id, set_to: !bookmark.on });
      const on = typeof r?.bookmarked === "boolean" ? r.bookmarked : !bookmark.on;
      setBookmark((b) => ({ ...b, on, busy: false, why: null }));
      toast(on ? `Bookmarked ${model.name}` : `Removed ${model.name} from bookmarks`, "success", { duration: 2500 });
    } catch (e) {
      setBookmark((b) => ({ ...b, busy: false }));
      toast(errorText(e), "error");
    }
  };

  const stats = model.stats || {};
  return html`<div class="cv-view">
    <${ViewHeader} back=${{ label: "Discover", onClick: () => back("discover") }} title=${model.name}
      actions=${html`
        ${bookmark.available ? html`<${Button} icon=${bookmark.on ? "check" : "bookmark"} busy=${bookmark.busy}
          variant=${bookmark.on ? "secondary" : "default"} aria-pressed=${bookmark.on ? "true" : "false"}
          title=${bookmark.why || (bookmark.on ? "In your Civitai bookmarks. Click to remove it." : "Add to your Civitai bookmarks")}
          onClick=${toggleBookmark}>${bookmark.on ? "Bookmarked" : "Bookmark"}<//>` : null}
        <${Button} href=${version.url} iconRight="external">Open on Civitai<//>`} />
    <div class="cv-detail-split">
      <section class="cv-scroll" aria-label="Gallery and description" style="padding:20px;display:flex;flex-direction:column;gap:14px">
        <${Gallery} images=${version.images} model=${model} version=${version} />
        <div class="cv-row cv-wrap cv-muted" style="gap:18px">
          <span class="cv-row" style="gap:8px"><span class="cv-avatar" style="width:24px;height:24px">${model.creator?.image
            ? html`<img src=${model.creator.image} alt="" referrerpolicy="no-referrer" />` : (model.creator?.username || "?").slice(0, 1).toUpperCase()}</span>
            <span style="color:var(--cv-fg);font-weight:500">${model.creator?.username || "Unknown creator"}</span></span>
          <span>↓ ${formatCount(stats.downloads)}</span><span>♥ ${formatCount(stats.likes)}</span>
          ${stats.rating ? html`<span>★ ${Number(stats.rating).toFixed(1)} (${formatCount(stats.rating_count)})</span>` : null}
          <span>${model.type}${version.base_model ? ` · ${version.base_model}` : ""}</span>
          ${version.published_at ? html`<span>Updated ${formatDate(version.updated_at || version.published_at)}</span>` : null}
        </div>
        ${model.tags?.length ? html`<div class="cv-row cv-wrap" style="gap:6px">${model.tags.slice(0, 16).map((t) => html`<span class="cv-tag">${t}</span>`)}</div>` : null}
        <${TriggerWords} words=${version.trained_words} />
        ${version.description ? html`<${Section} title="About this version" class="cv-section--card"><${SafeHtml} value=${version.description} collapsedHeight=${160} /><//>` : null}
        ${model.description ? html`<${Section} title="About" class="cv-section--card"><${SafeHtml} value=${model.description} collapsedHeight=${220} /><//>` : null}
        <${Licence} items=${model.licence} />
        ${model.poi ? html`<${Callout} tone="warning">This model depicts a real person. Civitai may remove it for everyone.<//>` : null}
      </section>

      <aside class="cv-detail-download" aria-label="Download">
         <div style="padding:18px 20px 12px" class="cv-col cv-version-picker">
           <${ChipSelect} k="Version" value=${version.id} options=${versionOptions} clearable=${false}
             disabled=${loading} onChange=${(id) => id !== version.id && load(id)} />
          <${GatingBadges} gating=${gating} installed=${version.installed} />
        </div>
        <div class="cv-scroll" style="padding:4px 20px 12px;display:flex;flex-direction:column;gap:16px">
          ${loading ? html`<div class="cv-row"><${Spinner} /><span class="cv-muted">Loading version…</span></div>` : null}
          ${callout ? html`<${RefusalCallout} refusal=${callout} onRetry=${download} onDismiss=${refusal ? () => setRefusal(null) : null} />` : null}
          ${main?.scan?.danger ? html`<${Callout} tone="danger" icon="shield-alert" title="This file failed Civitai's security scan.">${main.scan.message || "Don't download it."}<//>` : null}
          ${mains.length > 1 ? html`<${VariantPicker} files=${mains} value=${fileId} onChange=${(id) => {
            setFileId(id);
            const f = mains.find((x) => x.id === id);
            if (f?.folder && !target.subdir) setTarget((t) => ({ ...t, folder: f.folder }));
          }} />` : main ? html`<${Section} title="File">
            <${FileRow} name=${main.name} meta=${fileMeta(main) || model.type} folder=${target.folder} size=${main.size_bytes}
              state=${main.installed ? { tone: "success", label: "Installed" } : null} />
          <//>` : html`<${EmptyState} icon="file" title="No downloadable files" text="This version has no files on Civitai." />`}
          ${extraFiles.length ? html`<${Section} title="Other files in this version">
            <div class="cv-col" style="gap:6px">${extraFiles.map((f) => html`<${FileRow} key=${f.id} name=${f.name}
              meta=${fileMeta(f)} folder=${extras[f.id] ? (f.folder || target.folder) : "not downloaded"} size=${f.size_bytes}
              checked=${!!extras[f.id]} onToggle=${(on) => setExtras({ ...extras, [f.id]: on })}
              state=${f.installed ? { tone: "success", label: "Installed" } : null} />`)}</div>
          <//>` : null}
          ${model.civitai_type === "Workflows" || files.some((f) => /\.(json|zip)$/i.test(f.name || "") && f.type !== "Model") ? html`<${Callout} tone="info" icon="workflows"
            title="This is a workflow">Civicomfy can save it to your workflows folder and download every model it uses.
            <div style="margin-top:8px"><${Button} size="sm" variant="secondary" icon="workflows"
              onClick=${() => navigate("workflows", { source: { source: "civitai", model_version_id: version.id, file_id: (files.find((f) => /\.(json|zip)$/i.test(f.name || "")) || main)?.id } })}>Open in Workflows<//></div><//>` : null}
          <${NeededToRun} data=${comp.data} loading=${comp.loading} error=${comp.error} picks=${picks} setPicks=${setPicks} />
        </div>
        <div style="padding:14px 20px 18px;border-top:1px solid var(--cv-border)" class="cv-col">
          <${SaveTarget} value=${target} onChange=${setTarget} folders=${folders?.folders || []} />
           <${Button} variant="primary" size="lg" block busy=${busy} disabled=${loading || !main || blocked || !count}
            icon=${count ? "download" : "check"} onClick=${download}>
            ${blocked ? "Generation only" : !count ? "Everything is installed"
              : `Download ${plural(count, "file")}${total ? ` · ${formatBytes(total)}` : ""}`}
          <//>
          <span class="cv-tiny cv-muted" style="text-align:center">Each file is checked against its SHA256 when it finishes.</span>
        </div>
      </aside>
    </div>
    <${DownloadsFooter} />
  </div>`;
}
