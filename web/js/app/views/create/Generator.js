// The Create generator form (session C): type and operation, ecosystem and model, additional resources, the source
// image, prompts, size, format / priority / mature, and every Advanced control. Rendered from create/schema.
import { html, useState, useRef, useEffect } from "../../html.js";
import { Popover, Menu, Icon, Checkbox, Thumb, toast, confirm } from "../../components/index.js";
import { postJson, getJson, errorText } from "../../api.js";
import { formatBytes } from "../../lib/format.js";
import { ecoOf, builtinOf, controlsFor, notesFor, isRefused, defaultsFor, viewUrl, thumbOf } from "./state.js";
import { pickResource, pickSize, pickImage } from "./Picker.js";

/** Any trigger element plus a Menu in a Popover. trigger(open, toggle) returns the button. */
/** The Civitai model's versions (the ecosystem's base models only), newest first; null while loading. */
function useVersions(modelId, baseModels) {
  const [list, setList] = useState(null);
  useEffect(() => {
    setList(null);
    if (!modelId) return;
    let gone = false;
    getJson(`/civicomfy/discover/model/${modelId}`).then((d) => {
      if (gone) return;
      const all = (d.versions || []).map((v) => ({ id: v.id, name: v.name, base_model: v.base_model, air: v.air || null }));
      const fit = all.filter((v) => !v.base_model || !baseModels?.length || baseModels.includes(v.base_model));
      setList(fit.length ? fit : all);
    }).catch(() => { if (!gone) setList([]); });
    return () => { gone = true; };
  }, [modelId]);
  return list;
}

/** CFG / steps that suit a model version (eco.model_defaults: version id, base model, a word in the version
 * name such as "turbo", or "*"), so switching Krea 2 Raw <-> Turbo or Anima base <-> turbo doesn't keep the
 * other one's settings. */
function modelDefaults(eco, m) {
  const map = eco?.model_defaults;
  if (!map || !m) return {};
  const name = String(m.version_name || "").toLowerCase();
  return map[String(m.version_id)] || map[m.base_model]
    || Object.entries(map).find(([k]) => k !== "*" && !/^\d+$/.test(k) && name.includes(k.toLowerCase()))?.[1]
    || map["*"] || {};
}

export function MenuTrigger({ items, onSelect, trigger, label, align = "start", filterable = false }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  return html`<span ref=${ref} style="display:inline-flex">
    ${trigger(open, () => setOpen(!open))}
    <${Popover} open=${open} anchor=${ref.current} align=${align} onClose=${() => setOpen(false)} label=${label} role="presentation">
      <${Menu} items=${items} label=${label} filterable=${filterable} onSelect=${(v, item) => { setOpen(false); onSelect(v, item); }} />
    <//>
  </span>`;
}

const fmtNum = (v, step) => (step < 1 ? Number(v).toFixed(String(step).split(".")[1]?.length || 1) : String(v));

/** State of a file the resolver listed, for a model or resource row. */
export function fileState(file, target) {
  if (!file) return null;
  if (target === "civitai") {
    return file.source === "local" ? { tone: "danger", label: "Not on Civitai" } : { tone: "success", label: "On Civitai" };
  }
  if (file.state === "installed") return { tone: "success", label: "Installed" };
  if (file.state === "unavailable") return { tone: "danger", label: "Can't download" };
  return { tone: "warning", label: `Downloads first · ${formatBytes(file.size)}` };
}

function Tuner({ label, presets, value, min, max, step, onChange }) {
  const entries = Object.entries(presets || {});
  return html`<div class="cvc-sec">
    <div class="cvc-row"><span class="cvc-lbl" style="flex:1">${label}</span>
      ${entries.map(([name, v]) => html`<button type="button" class="cvc-preset" key=${name}
        aria-pressed=${Number(value) === Number(v) ? "true" : "false"} onClick=${() => onChange(Number(v))}>${name}</button>`)}
    </div>
    <div class="cvc-row">
      <input type="range" class="cvc-range" min=${min} max=${max} step=${step} value=${value ?? min} aria-label=${label}
        onInput=${(e) => onChange(Number(e.currentTarget.value))} />
      <input class="cvc-fld cvc-numfld cv-mono" type="number" min=${min} max=${max} step=${step} value=${value ?? ""}
        aria-label=${`${label} value`} onChange=${(e) => {
          const n = Number(e.currentTarget.value);
          if (Number.isFinite(n)) onChange(Math.min(max, Math.max(min, n)));
        }} />
    </div>
  </div>`;
}

function Strength({ value, onChange, min = -1, max = 2, step = 0.05, label = "Strength" }) {
  return html`<div class="cvc-row">
    <input type="range" class="cvc-range" min=${min} max=${max} step=${step} value=${value} aria-label=${label}
      onInput=${(e) => onChange(Number(e.currentTarget.value))} />
    <span class="cv-mono cvc-val">${fmtNum(value, 0.01)}</span>
  </div>`;
}

const TYPE_ICON = html`<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
  stroke-linecap="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/></svg>`;

const MODE_ICONS = { video: "play", audio: "send", "3d": "box", upscale: "zap", background: "wand" };

/** The Type card: the current type, every type in the subtitle, and "Change ▾" to switch. Children go below. */
export function TypeCard({ schema, typeId = "image", onType, children }) {
  const types = schema.types || [];
  const cur = types.find((t) => t.id === typeId) || types[0] || { id: "image", label: "Image" };
  const mode = (schema.modes || []).find((m) => m.id === typeId);
  const icon = typeId === "image" ? TYPE_ICON : html`<${Icon} name=${mode?.icon || MODE_ICONS[typeId] || "sparkles"} size=${18} />`;
  return html`<div class="cvc-card cvc-type">
    <div class="cvc-row">
      <span class="cvc-tile">${icon}</span>
      <span class="cv-strong cv-grow">${cur.label}</span>
      <${MenuTrigger} label="Type" align="end" items=${types.map((t) => ({ value: t.id, label: t.label,
        checked: t.id === typeId, disabled: !t.available, hint: t.available ? null : t.why }))}
        onSelect=${(id) => id !== typeId && onType?.(id)} trigger=${(open, toggle) => html`<button type="button" class="cvc-lnk"
          aria-haspopup="menu" aria-expanded=${open ? "true" : "false"} onClick=${toggle}>Change ▾</button>`} />
    </div>
    ${children}
  </div>`;
}

export function Generator({ schema, form, setForm, target, resolved, onEcosystem, onType }) {
  const eco = ecoOf(schema, form.ecosystem);
  const ctrl = controlsFor(eco, form, target);
  const files = resolved?.files || [];
  const [advOpen, setAdvOpen] = useState(true);
  const [samplerGroup, setSamplerGroup] = useState("all");
  const [enhancing, setEnhancing] = useState(false);
  const opsHere = target === "civitai" ? eco.operations_civitai : eco.operations;
  // Only the operations this model supports; a single one needs no switcher.
  const ops = (schema.operations || []).filter((o) => eco.operations.includes(o.id));

  // ------------------------------------------------------------------ ecosystem and model
  const groups = [];
  for (const e of schema.ecosystems) {
    if (!groups.find((g) => g.name === e.group)) groups.push({ name: e.group, items: [] });
    groups.find((g) => g.name === e.group).items.push(e);
  }
  const ecoItems = groups.flatMap((g) => [{ head: g.name }, ...g.items.map((e) => ({
    value: e.id, label: e.label, checked: e.id === eco.id,
    hint: !e.targets.local ? "Civitai only" : !e.targets.civitai ? "Local only" : null,
  }))]);

  const model = form.model || null;
  const bm = builtinOf(eco, model);
  const mainFile = files.find((f) => f.role === "checkpoint" || f.role === "diffusion_model");
  const modelName = bm ? bm.label : model?.source === "local" ? model.filename : model ? model.name : null;
  const modelVersion = model?.source === "civitai" ? model.version_name : null;
  // Versions Civitai's generator won't run (canGenerate false on Civitai): Local only.
  const refusedIds = new Set(resolved?.civitai_refused || []);
  let modelStatus = null;
  if (target === "civitai" && model?.version_id && refusedIds.has(model.version_id)) {
    modelStatus = { tone: "danger", label: "Local only: not on Civitai's generator" };
  } else if (target === "civitai") {
    modelStatus = model?.source === "local" ? { tone: "danger", label: "Not on Civitai" }
      : { tone: "success", label: "● Ready on Civitai" };
  } else if (mainFile) {
    modelStatus = mainFile.state === "installed" ? { tone: "success", label: `● Installed · ${mainFile.folder}` }
      : mainFile.state === "unavailable" ? { tone: "danger", label: mainFile.why || "Can't download" }
      : { tone: "warning", label: `● Downloads first · ${formatBytes(mainFile.size)} → ${mainFile.folder}` };
    const companions = files.filter((f) => f.role === "text_encoder" || f.role === "vae");
    const missing = companions.filter((f) => f.state === "download");
    if (mainFile.state === "installed" && missing.length) {
      modelStatus = { tone: "warning", label: `● Installed · ${missing.length} companion file${missing.length > 1 ? "s" : ""} to download` };
    }
  } else if (!eco.targets.local) {
    modelStatus = { tone: "muted", label: "Runs on Civitai" };
  }

  const modelThumb = thumbOf(mainFile?.thumbnail) || thumbOf(model?.thumbnail);
  const versions = useVersions(model?.source === "civitai" ? model.model_id : null, eco.base_models);
  const pickVersion = (id) => {
    const v = (versions || []).find((x) => String(x.id) === String(id));
    if (v && v.id !== model.version_id) {
      const next = { ...model, version_id: v.id, version_name: v.name, base_model: v.base_model || model.base_model,
        air: v.air || null };
      setForm({ model: next, ...modelDefaults(eco, next) });
    }
  };

  // Swap: the current Civitai model's versions first, then built-ins, then search.
  const versionItems = versions?.length > 1 ? versions.map((v) => ({ value: `ver:${v.id}`, label: v.name,
    checked: v.id === model.version_id, hint: new Set(versions.map((x) => x.base_model)).size > 1 ? v.base_model : null })) : [];
  const swapItems = [
    ...versionItems,
    ...(versionItems.length && (eco.builtin_models || []).length ? [{ sep: true }] : []),
    ...(eco.builtin_models || []).map((m) => ({ value: `builtin:${m.id}`, label: m.label, checked: bm?.id === m.id,
      hint: m.license || null })),
    // Any ecosystem with Civitai base models can use a Civitai model (fine-tunes, turbo versions); API-only ones can't.
    ...((eco.base_models || []).length
      ? [...((eco.builtin_models || []).length || versionItems.length ? [{ sep: true }] : []),
        { value: "search", label: versionItems.length ? "Another model…" : "Search Civitai…", icon: "search" }]
      : []),
  ];

  const swap = async (v) => {
    if (v.startsWith("ver:")) return pickVersion(v.slice(4));
    if (v.startsWith("builtin:")) {
      const m = (eco.builtin_models || []).find((x) => x.id === v.slice(8));
      setForm({ model: { source: "builtin", id: m.id }, ...(m.defaults || {}) });
      return;
    }
    const picked = await pickResource({ kinds: ["checkpoint"], baseModels: eco.base_models, title: `Choose ${/^[aeiou]/i.test(eco.label) ? "an" : "a"} ${eco.label} model` });
    if (picked) setForm({ model: { ...picked, type: "Checkpoint" }, ...modelDefaults(eco, picked) });
  };

  // ------------------------------------------------------------------ resources
  const resources = form.resources || [];
  const allowedKinds = ctrl.resources || [];
  const maxRes = schema.limits?.resources || 9;
  const resFile = (r) => files.find((f) => (r.version_id && f.version_id === r.version_id && f.role === r.type)
    || (r.source === "local" && f.filename === r.filename));
  const addResource = async () => {
    if (resources.length >= maxRes) {
      toast(`Up to ${maxRes} additional resources.`, "warning");
      return;
    }
    const picked = await pickResource({ kinds: allowedKinds, baseModels: eco.base_models,
      title: `Add ${allowedKinds.includes("embedding") ? "a LoRA or embedding" : "a LoRA"}` });
    if (!picked) return;
    if (resources.some((r) => r.version_id && r.version_id === picked.version_id)) {
      toast("It's already in the list.", "info");
      return;
    }
    setForm({ resources: [...resources, { ...picked, strength: picked.type === "lora" ? 1 : undefined }] });
  };
  const setRes = (i, patch) => setForm({ resources: resources.map((r, j) => (j === i ? { ...r, ...patch } : r)) });

  // ------------------------------------------------------------------ prompt
  const enhance = async (confirmed = false) => {
    setEnhancing(true);
    try {
      const out = await postJson("/civicomfy/create/enhance", { ecosystem: eco.id, prompt: form.prompt,
        negative_prompt: ctrl.negative ? form.negative_prompt : undefined, confirm: confirmed });
      const patch = {};
      if (out.prompt) patch.prompt = out.prompt;
      if (out.negative_prompt && ctrl.negative) patch.negative_prompt = out.negative_prompt;
      setForm(patch);
      const buzz = out.cost?.buzz;
      const tips = (out.issues || []).map((i) => i.message).filter(Boolean).slice(0, 2).join(" ");
      toast(buzz ? `Prompt enhanced on Civitai (${buzz} Buzz).` : "Prompt enhanced on Civitai.", "success",
        tips ? { detail: tips } : {});
    } catch (e) {
      if (e.status === 409 && e.data?.needs_confirm && !confirmed) {
        setEnhancing(false);
        if (await confirm({ title: "Spend Buzz on Enhance?", message: e.message, confirmLabel: "Enhance" })) enhance(true);
        return;
      }
      toast(errorText(e), "error");
    } finally {
      setEnhancing(false);
    }
  };

  // ------------------------------------------------------------------ size
  const sizes = eco.sizes || [];
  const cards = sizes.slice(0, 3);
  const isCard = cards.some((s) => s.width === form.width && s.height === form.height);
  const moreSize = async () => {
    const s = await pickSize(eco, form);
    if (s) setForm({ width: s.width, height: s.height, aspect: s.aspect });
  };
  const sizeNote = form.operation === "editImage" ? "The size follows the source image." : null;

  // ------------------------------------------------------------------ pills

  // ------------------------------------------------------------------ advanced
  const samplers = (eco.samplers || []).filter((s) => samplerGroup === "all" || (s.groups || []).includes(samplerGroup));
  const cns = form.control_nets || [];
  const preprocessors = schema.control_net_preprocessors || [];
  const addCn = async () => {
    if (cns.length >= (schema.limits?.control_nets || 4)) return;
    const img = await pickImage("ControlNet image");
    if (img) setForm({ control_nets: [...cns, { image: img, preprocessor: "openpose", weight: 0.8, start: 0, end: 1 }] });
  };
  const setCn = (i, patch) => setForm({ control_nets: cns.map((c, j) => (j === i ? { ...c, ...patch } : c)) });
  const chooseVae = async () => {
    const picked = await pickResource({ kinds: ["vae"], baseModels: eco.base_models, title: "Choose a VAE" });
    if (picked) setForm({ vae: { ...picked, type: "vae" } });
  };
  const vaeFile = form.vae ? files.find((f) => f.role === "vae" && (f.version_id === form.vae.version_id)) : null;
  const cnFiles = files.filter((f) => f.role === "controlnet");

  const sourceImg = form.image;
  const needsImage = form.operation === "createVariant" || form.operation === "editImage";

  return html`
    <${TypeCard} schema=${schema} typeId="image" onType=${onType}>
      ${ops.length > 1 ? html`<div class="cvc-ops" role="tablist" aria-label="Operation">
        ${ops.map((o) => {
          const on = form.operation === o.id;
          const label = opsHere.includes(o.id) ? o.label : `${o.label} · Local only`;
          return html`<button type="button" role="tab" class="cvc-op" key=${o.id} aria-selected=${on ? "true" : "false"}
            title=${label} onClick=${() => setForm({ operation: o.id })}>${label}</button>`;
        })}
      </div>` : null}
    <//>

    <div class="cvc-card cvc-eco">
      <div class="cvc-row cvc-eco-head"><span class="cv-muted">Ecosystem</span><span class="cv-strong">${eco.label}</span>
        <span class="cv-grow"></span>
        <${MenuTrigger} label="Ecosystem" align="end" filterable items=${ecoItems} onSelect=${(v) => onEcosystem(v)}
          trigger=${(open, toggle) => html`<button type="button" class="cvc-lnk" aria-haspopup="menu"
            aria-expanded=${open ? "true" : "false"} onClick=${toggle}>Change ▾</button>`} />
      </div>
      ${model || eco.targets.local ? html`<div class="cvc-row cvc-model">
        <span class="cvc-model-thumb">${modelThumb ? html`<${Thumb} src=${modelThumb.url} type=${modelThumb.type}
          nsfwLevel=${modelThumb.nsfw_level} width=${120} alt=${modelName || ""} />` : null}</span>
        <span class="cvc-model-name">
          <span>${modelName || "Choose a model"} ${modelVersion ? html`<span class="cv-muted" style="font-weight:400">${modelVersion}</span>` : null}</span>
          ${modelStatus ? html`<span class=${`cvc-state cvc-state--${modelStatus.tone}`}>${modelStatus.label}</span>` : null}
          ${bm?.license ? html`<span class="cv-tiny cv-muted">${bm.license}</span>` : null}
        </span>
        ${swapItems.length ? html`<${MenuTrigger} label="Swap model" align="end" items=${swapItems} onSelect=${swap}
          trigger=${(open, toggle) => html`<button type="button" class="cvc-lnk" aria-haspopup="menu"
            aria-expanded=${open ? "true" : "false"} onClick=${toggle}>Swap</button>`} />` : null}
      </div>` : html`<div class="cvc-row cvc-model" style="align-items:flex-start"><${Icon} name="cloud" size=${16} />
          <span class="cvc-hint">${eco.local_why || notesFor(eco, target) || `${eco.label} runs on Civitai.`}</span></div>`}
      ${notesFor(eco, target) && (model || eco.targets.local) ? html`<div class="cvc-hint" style="padding:0 12px 10px">${notesFor(eco, target)}</div>` : null}
    </div>

    ${allowedKinds.length ? html`<div class="cvc-sec">
      <div class="cvc-row"><span class="cvc-lbl">Additional resources</span><span class="cvc-count">${resources.length} / ${maxRes}</span>
        <span class="cv-grow"></span>
        <button type="button" class="cvc-lnk" disabled=${resources.length >= maxRes} onClick=${addResource}>
          + Add ${allowedKinds.includes("embedding") ? "LoRA, embedding…" : "LoRA…"}</button></div>
      ${resources.map((r, i) => {
        const off = refusedIds.has(r.version_id) || (target === "civitai" && isRefused(r));
        const st = off ? { tone: target === "civitai" ? "danger" : "muted", label: "Local only" } : fileState(resFile(r), target);
        const th = thumbOf(resFile(r)?.thumbnail) || thumbOf(r.thumbnail);
        return html`<div class="cvc-res" key=${r.version_id || r.filename || i}>
          <div class="cvc-row"><span class="cvc-res-thumb">${th ? html`<${Thumb} src=${th.url} type=${th.type}
            nsfwLevel=${th.nsfw_level} width=${96} alt="" />` : null}</span><span class="cvc-res-name" title=${r.name}>${r.name}${r.version_name ? ` ${r.version_name}` : ""} · ${r.type === "embedding" ? "Embedding" : "LoRA"}</span>
            ${st ? html`<span class=${`cvc-state cvc-state--${st.tone}`} style="font-size:11px">${st.label}</span>` : null}
            <button type="button" class="cvc-x" aria-label=${`Remove ${r.name}`}
              onClick=${() => setForm({ resources: resources.filter((_, j) => j !== i) })}>×</button></div>
          ${r.type === "lora" ? html`<${Strength} value=${r.strength ?? 1} onChange=${(v) => setRes(i, { strength: v })}
            label=${`${r.name} strength`} />` : null}
          ${r.type === "embedding" ? html`<${Checkbox} checked=${!!r.negative} label="Use in the negative prompt"
            onChange=${(v) => setRes(i, { negative: v })} />` : null}
        </div>`;
      })}
    </div>` : null}

    ${needsImage ? html`<div class="cvc-sec">
      <span class="cvc-lbl">${form.operation === "editImage" ? "Image to edit" : "Source image"}</span>
      ${sourceImg ? html`<div class="cvc-src">
          <img src=${viewUrl(sourceImg, { preview: true })} alt="" />
          <span class="cv-col cv-grow" style="min-width:0;gap:6px">
            <span class="cv-ellipsis">${sourceImg.filename}</span>
            ${form.operation === "createVariant" ? html`<span class="cv-small cv-muted">How much to change it</span>
              <${Strength} value=${form.strength ?? 0.7} min=${0.05} max=${1} step=${0.05} label="Strength"
                onChange=${(v) => setForm({ strength: v })} />` : null}
          </span>
          <button type="button" class="cvc-lnk" onClick=${async () => { const im = await pickImage(); if (im) setForm({ image: im, images: [im] }); }}>Change</button>
        </div>`
        : html`<button type="button" class="cvc-dashed" onClick=${async () => { const im = await pickImage(); if (im) setForm({ image: im, images: [im] }); }}>
          + Add an image: canvas, output folder or upload</button>`}
    </div>` : null}

    <label class="cvc-sec">
      <span class="cvc-row"><span class="cvc-lbl">Prompt</span><span class="cv-grow"></span>
        <span class="cv-tiny cv-muted">${(form.prompt || "").length.toLocaleString()} / ${(schema.limits?.prompt || 10000).toLocaleString()}</span>
        <button type="button" class="cvc-lnk" style="margin-left:8px" disabled=${!form.prompt || enhancing}
          title="Rewrite the prompt for this ecosystem on Civitai (costs a little Buzz)"
          onClick=${(e) => { e.preventDefault(); enhance(); }}>${enhancing ? "Enhancing…" : "✦ Enhance"}</button></span>
      <textarea class="cvc-prompt" rows="3" value=${form.prompt || ""} maxlength=${schema.limits?.prompt || 10000}
        placeholder=${form.operation === "editImage" ? "Say what to change in the image" : "Describe the image"}
        onInput=${(e) => setForm({ prompt: e.currentTarget.value })}></textarea>
    </label>
    ${ctrl.negative ? html`<label class="cvc-sec">
      <span class="cvc-lbl">Negative prompt</span>
      <textarea class="cvc-prompt" rows="2" value=${form.negative_prompt || ""} placeholder="What to avoid"
        onInput=${(e) => setForm({ negative_prompt: e.currentTarget.value })}></textarea>
    </label>` : null}

    ${form.operation !== "editImage" ? html`<div class="cvc-sec">
      <span class="cvc-lbl">Aspect ratio</span>
      <div class="cvc-ratios">
        ${cards.map((s) => html`<button type="button" class="cvc-ratio" key=${s.aspect}
          aria-pressed=${s.width === form.width && s.height === form.height ? "true" : "false"}
          onClick=${() => setForm({ width: s.width, height: s.height, aspect: s.aspect })}>
          <span class="cv-strong">${s.aspect}</span><span>${s.width}×${s.height}</span></button>`)}
        <button type="button" class="cvc-ratio" aria-pressed=${isCard ? "false" : "true"} onClick=${moreSize}>
          <span class="cv-strong">${isCard ? "More" : form.aspect === "custom" ? "Custom" : form.aspect}</span>
          <span>${isCard ? `${sizes.length} sizes` : `${form.width}×${form.height}`}</span></button>
      </div>
    </div>` : html`<span class="cvc-hint">${sizeNote}</span>`}


    <div class="cvc-adv">
      <button type="button" class="cvc-row cvc-adv-head" aria-expanded=${advOpen ? "true" : "false"} onClick=${() => setAdvOpen(!advOpen)}>
        <span class="cv-strong" style="flex:1">Advanced</span><span class="cv-muted">${advOpen ? "▴" : "▾"}</span></button>
      ${advOpen ? html`<div class="cvc-adv-body">
        ${ctrl.cfg ? html`<${Tuner} label=${eco.id.startsWith("flux1") ? "Guidance (CFG)" : "CFG scale"} presets=${eco.presets?.cfg}
          value=${form.cfg_scale} min=${0} max=${30} step=${0.5} onChange=${(v) => setForm({ cfg_scale: v })} />` : null}
        ${ctrl.steps ? html`<${Tuner} label="Steps" presets=${eco.presets?.steps} value=${form.steps} min=${1} max=${150} step=${1}
          onChange=${(v) => setForm({ steps: v })} />` : null}
        ${ctrl.clip_skip ? html`<${Tuner} label="CLIP skip · SD 1.5 only" presets=${{ 1: 1, 2: 2 }} value=${form.clip_skip ?? 2}
          min=${1} max=${12} step=${1} onChange=${(v) => setForm({ clip_skip: v })} />` : null}
        ${ctrl.sampler ? html`<div class="cvc-sec">
          <div class="cvc-row"><span class="cvc-lbl" style="flex:1">Sampler</span>
            ${["fast", "popular", "all"].map((g, i) => html`${i ? html`<span class="cv-tiny cv-muted">·</span>` : null}
              <button type="button" class="cvc-lnk cvc-lnk--plain" style=${samplerGroup === g ? "color:var(--cv-fg)" : "font-weight:500"}
                aria-pressed=${samplerGroup === g ? "true" : "false"} onClick=${() => setSamplerGroup(g)}>${g[0].toUpperCase() + g.slice(1)}</button>`)}
          </div>
          <select class="cvc-fld" aria-label="Sampler" value=${form.sampler || ""} onChange=${(e) => setForm({ sampler: e.currentTarget.value })}>
            ${samplers.some((s) => s.value === form.sampler) ? null : html`<option value=${form.sampler || ""}>${form.sampler || "Default"}</option>`}
            ${samplers.map((s) => html`<option key=${s.value} value=${s.value}>${s.label}</option>`)}
          </select>
        </div>` : null}
        ${ctrl.scheduler ? html`<div class="cvc-sec"><span class="cvc-lbl">Scheduler</span>
          <select class="cvc-fld" aria-label="Scheduler" value=${form.scheduler || "simple"} onChange=${(e) => setForm({ scheduler: e.currentTarget.value })}>
            ${(schema.schedulers || []).map((s) => html`<option key=${s} value=${s}>${s}</option>`)}
          </select></div>` : null}
        ${ctrl.seed ? html`<div class="cvc-sec"><span class="cvc-lbl">Seed</span>
          <div class="cvc-row">
            <button type="button" class="cvc-btn2" aria-pressed=${form.seed == null ? "true" : "false"} onClick=${() => setForm({ seed: null })}>Random</button>
            <button type="button" class="cvc-btn2" aria-pressed=${form.seed != null ? "true" : "false"}
              onClick=${() => setForm({ seed: form.seed ?? Math.floor(Math.random() * 2 ** 32) })}>Custom</button>
            <input class="cvc-fld cv-mono" style="flex:1" placeholder="Random" aria-label="Seed" inputmode="numeric"
              value=${form.seed ?? ""} onChange=${(e) => {
                const raw = e.currentTarget.value.trim();
                setForm({ seed: raw === "" ? null : Math.max(0, Math.floor(Number(raw)) || 0) });
              }} />
          </div></div>` : null}
        ${ctrl.vae ? html`<div class="cvc-sec"><span class="cvc-lbl">VAE</span>
          ${form.vae ? html`<div class="cvc-res"><div class="cvc-row"><span class="cvc-res-name">${form.vae.name} ${form.vae.version_name || ""}</span>
              ${fileState(vaeFile, target) ? html`<span class=${`cvc-state cvc-state--${fileState(vaeFile, target).tone}`} style="font-size:11px">${fileState(vaeFile, target).label}</span>` : null}
              <button type="button" class="cvc-x" aria-label="Use the checkpoint's VAE" onClick=${() => setForm({ vae: null })}>×</button></div></div>`
            : html`<button type="button" class="cvc-dashed" onClick=${chooseVae}>Use the checkpoint's VAE · Choose another</button>`}
        </div>` : null}
        ${ctrl.controlnet ? html`<div class="cvc-sec">
          <div class="cvc-row"><span class="cvc-lbl">ControlNet</span><span class="cvc-count">${cns.length} / ${schema.limits?.control_nets || 4}</span></div>
          ${cns.map((cn, i) => {
            const pre = preprocessors.find((p) => p.id === cn.preprocessor);
            const f = cnFiles[i] || cnFiles[0];
            const st = target === "local" ? fileState(f, target) : null;
            return html`<div class="cvc-row cvc-cn" key=${i}>
              <img class="cvc-cn-img" src=${viewUrl(cn.image, { preview: true })} alt="" />
              <span class="cv-col cv-grow" style="min-width:0;gap:4px">
                <span class="cvc-row">
                  <select class="cvc-fld" style="height:26px;flex:1" aria-label="Preprocessor" value=${cn.preprocessor}
                    onChange=${(e) => setCn(i, { preprocessor: e.currentTarget.value })}>
                    ${preprocessors.map((p) => html`<option key=${p.id} value=${p.id}>${p.label}</option>`)}
                  </select>
                  <button type="button" class="cvc-x" aria-label="Remove ControlNet" onClick=${() => setForm({ control_nets: cns.filter((_, j) => j !== i) })}>×</button>
                </span>
                <span class="cv-tiny cv-muted cv-ellipsis">${pre?.label || ""} · ${cn.image.filename}${st ? html` · <span class=${`cvc-state--${st.tone}`}>${st.label}</span>` : null}</span>
                <span class="cvc-row" style="gap:6px"><span class="cv-tiny cv-muted">Weight</span>
                  <input type="range" class="cvc-range" min="0" max="2" step="0.05" value=${cn.weight} aria-label="Weight"
                    onInput=${(e) => setCn(i, { weight: Number(e.currentTarget.value) })} />
                  <span class="cv-mono cv-tiny">${Number(cn.weight).toFixed(2)} · ${Math.round(cn.start * 100)}–${Math.round(cn.end * 100)}%</span></span>
                <span class="cvc-row" style="gap:6px"><span class="cv-tiny cv-muted">Start</span>
                  <input type="range" class="cvc-range" min="0" max="1" step="0.05" value=${cn.start} aria-label="Start"
                    onInput=${(e) => setCn(i, { start: Math.min(Number(e.currentTarget.value), cn.end) })} />
                  <span class="cv-tiny cv-muted">End</span>
                  <input type="range" class="cvc-range" min="0" max="1" step="0.05" value=${cn.end} aria-label="End"
                    onInput=${(e) => setCn(i, { end: Math.max(Number(e.currentTarget.value), cn.start) })} /></span>
              </span>
            </div>`;
          })}
          ${cns.length < (schema.limits?.control_nets || 4) ? html`<button type="button" class="cvc-dashed" onClick=${addCn}>
            + Add ControlNet image: canvas, output folder or upload</button>` : null}
          ${pre_aux_note(cns, preprocessors, target, resolved)}
        </div>` : null}
      </div>` : null}
    </div>`;
}

function pre_aux_note(cns, preprocessors, target, resolved) {
  if (target !== "local" || !cns.some((c) => preprocessors.find((p) => p.id === c.preprocessor)?.needs_aux)) return null;
  const missing = (resolved?.missing_nodes || []).some((m) => m.pack === "comfyui_controlnet_aux");
  if (!missing) return null;
  return html`<span class="cvc-hint"><${Icon} name="alert" size=${12} /> This preprocessor needs the comfyui_controlnet_aux
    node pack: install it with ComfyUI-Manager, or pick None and use an image that is already a control map.</span>`;
}

export { defaultsFor };
