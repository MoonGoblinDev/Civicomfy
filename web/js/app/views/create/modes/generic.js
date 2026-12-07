// The generic Create panel for modes (session C): renders MODE.form_fields in the Create style.
// Field kinds: ecosystem, operation, prompt, textarea, text, number, slider, select, segmented, checkbox, seed,
// image, images, loras, note. Optional per field: show_if {key: value | [values] | "ecosystem.<key>"} (the last
// reads the allowed values from the selected ecosystem; no such key there = always shown), advanced (goes under
// Advanced), hint, hint_on (checkbox, shown when checked), min / max / step / unit, `range_from: "ecosystem.<key>"`
// ({min, max, step, by_version?: {<form.version>: {...}}}), options [{value, label}] (or `options_from:
// "ecosystem.<key>"` to read them from the selected ecosystem, e.g. its sizes), `max_from: "ecosystem.<key>"` (images).
// The ecosystem menu hides Civitai-only ecosystems while Run on is This machine, and groups by `group`.
import { html, useState } from "../../../html.js";
import { Checkbox, Thumb, toast } from "../../../components/index.js";
import { viewUrl, thumbOf, notesFor } from "../state.js";
import { pickImage, pickResource } from "../Picker.js";
import { MenuTrigger, fileState } from "../Generator.js";
import { modeEcosystem } from "./index.js";

const ecoKey = (ref) => /^ecosystem\.(.+)$/.exec(typeof ref === "string" ? ref : "")?.[1] || null;

function visible(field, form, eco) {
  const cond = field.show_if;
  if (!cond) return true;
  return Object.entries(cond).every(([k, v]) => {
    const key = ecoKey(v);
    if (key) return !Array.isArray(eco?.[key]) || eco[key].includes(form[k]);
    return Array.isArray(v) ? v.includes(form[k]) : form[k] === v;
  });
}

function optionsOf(field, eco) {
  if (field.options) return field.options;
  const key = ecoKey(field.options_from);
  return key ? (eco?.[key] || []) : [];
}

function rangeOf(field, eco, form) {
  const r = eco?.[ecoKey(field.range_from)];
  const pick = r?.by_version?.[form.version] || r;
  return pick ? { min: pick.min, max: pick.max, step: pick.step || 1 } : { min: field.min, max: field.max, step: field.step || 1 };
}

const fmt = (v, step) => (step && step < 1 ? Number(v).toFixed(String(step).split(".")[1]?.length || 1) : String(v ?? ""));

export function Field({ field, form, setForm, mode, eco, target, resolved, onEcosystem }) {
  const v = form[field.key];
  const set = (val) => setForm({ [field.key]: val });
  const label = field.label ? html`<span class="cvc-lbl">${field.label}${field.unit ? html` <span class="cv-tiny cv-muted">(${field.unit})</span>` : null}</span>` : null;
  const hint = field.hint ? html`<span class="cvc-hint">${field.hint}</span>` : null;
  switch (field.kind) {
    case "ecosystem": {
      const ecos = (mode.ecosystems || []).filter((e) => target !== "local" || e.targets?.local !== false || e.id === eco?.id);
      const groups = [];
      for (const e of ecos) {
        const g = groups.find((x) => x.name === (e.group || ""));
        if (g) g.items.push(e); else groups.push({ name: e.group || "", items: [e] });
      }
      const menu = groups.flatMap((g) => [...(groups.length > 1 && g.name ? [{ head: g.name }] : []), ...g.items.map((e) => ({
        value: e.id, label: e.label, checked: e.id === eco?.id,
        hint: !e.targets?.local ? "Civitai only" : !e.targets?.civitai ? "Local only" : (e.hint || null) }))]);
      return html`<div class="cvc-card cvc-eco">
        <div class="cvc-row cvc-eco-head"><span class="cv-muted">${field.label || "Model"}</span><span class="cv-strong">${eco?.label || "—"}</span>
          <span class="cv-grow"></span>
          ${ecos.length > 1 ? html`<${MenuTrigger} label=${field.label || "Model"} align="end" items=${menu}
            onSelect=${(id) => (onEcosystem ? onEcosystem(id) : setForm({ ecosystem: id }))}
            trigger=${(open, toggle) => html`<button type="button" class="cvc-lnk" aria-haspopup="menu" aria-expanded=${open ? "true" : "false"}
              onClick=${toggle}>Change ▾</button>`} />` : null}
        </div>
        ${notesFor(eco, target) ? html`<div class="cvc-hint" style="padding:8px 12px 10px">${notesFor(eco, target)}</div>` : null}
        ${target === "local" && eco?.targets?.local === false ? html`<div class="cvc-hint" style="padding:0 12px 10px;color:var(--cv-warning)">
          ${eco.local_why || "Runs only on Civitai."}</div>` : null}
      </div>`;
    }
    case "operation": {
      const ops = (mode.operations || []).filter((o) => !eco?.operations || eco.operations.includes(o.id));
      return html`<div class="cvc-ops" role="tablist" aria-label=${field.label || "Operation"}>
        ${ops.map((o) => html`<button type="button" role="tab" class="cvc-op" key=${o.id} aria-selected=${form.operation === o.id ? "true" : "false"}
          onClick=${() => setForm({ operation: o.id })}>${o.label}</button>`)}
      </div>`;
    }
    case "prompt":
    case "textarea":
      return html`<label class="cvc-sec">
        <span class="cvc-row">${label}<span class="cv-grow"></span>
          ${field.kind === "prompt" ? html`<span class="cv-tiny cv-muted">${String(v || "").length.toLocaleString()} / ${(field.max || 10000).toLocaleString()}</span>` : null}</span>
        <textarea class="cvc-prompt" rows=${field.rows || (field.kind === "prompt" ? 3 : 2)} value=${v || ""} maxlength=${field.max || 10000}
          placeholder=${field.placeholder || ""} onInput=${(e) => set(e.currentTarget.value)}></textarea>${hint}</label>`;
    case "text":
      return html`<label class="cvc-sec">${label}<input class="cvc-fld" value=${v || ""} placeholder=${field.placeholder || ""}
        onInput=${(e) => set(e.currentTarget.value)} />${hint}</label>`;
    case "number":
      return html`<label class="cvc-sec">${label}<input class="cvc-fld cv-mono" type="number" min=${field.min} max=${field.max} step=${field.step || 1}
        value=${v ?? ""} onChange=${(e) => { const n = Number(e.currentTarget.value); if (Number.isFinite(n)) set(n); }} />${hint}</label>`;
    case "slider": {
      const presets = Object.entries(field.presets || {});
      const rg = rangeOf(field, eco, form);
      return html`<div class="cvc-sec">
        <div class="cvc-row"><span class="cvc-lbl" style="flex:1">${field.label}${field.unit ? html` <span class="cv-tiny cv-muted">(${field.unit})</span>` : null}</span>
          ${presets.map(([name, pv]) => html`<button type="button" class="cvc-preset" key=${name} aria-pressed=${Number(v) === Number(pv) ? "true" : "false"}
            onClick=${() => set(Number(pv))}>${name}</button>`)}</div>
        <div class="cvc-row">
          <input type="range" class="cvc-range" min=${rg.min} max=${rg.max} step=${rg.step} value=${v ?? rg.min} aria-label=${field.label}
            onInput=${(e) => set(Number(e.currentTarget.value))} />
          <input class="cvc-fld cvc-numfld cv-mono" type="number" min=${rg.min} max=${rg.max} step=${rg.step} value=${fmt(v, rg.step)}
            aria-label=${`${field.label} value`} onChange=${(e) => { const n = Number(e.currentTarget.value); if (Number.isFinite(n)) set(Math.min(rg.max, Math.max(rg.min, Math.round((n - rg.min) / rg.step) * rg.step + rg.min))); }} />
        </div>${hint}</div>`;
    }
    case "select": {
      const opts = optionsOf(field, eco);
      return html`<label class="cvc-sec">${label}<select class="cvc-fld" value=${v ?? ""} onChange=${(e) => {
        const o = opts.find((x) => String(x.value) === e.currentTarget.value); set(o ? o.value : e.currentTarget.value); }}>
        ${opts.map((o) => html`<option key=${String(o.value)} value=${String(o.value)}>${o.label}</option>`)}</select>${hint}</label>`;
    }
    case "segmented": {
      const opts = optionsOf(field, eco);
      const cards = opts.length > 4 || opts.some((o) => o.sub);
      return html`<div class="cvc-sec">${label}<div class=${cards ? "cvc-ratios" : "cvc-ops"}>
        ${opts.map((o) => html`<button type="button" key=${String(o.value)} class=${cards ? "cvc-ratio" : "cvc-op"}
          aria-pressed=${String(v) === String(o.value) ? "true" : "false"} aria-selected=${String(v) === String(o.value) ? "true" : "false"}
          onClick=${() => setForm(o.patch ? { [field.key]: o.value, ...o.patch } : { [field.key]: o.value })}>
          ${o.sub ? html`<span class="cv-strong">${o.label}</span><span>${o.sub}</span>` : o.label}</button>`)}
      </div>${hint}</div>`;
    }
    case "checkbox":
      return html`<div class="cvc-sec"><${Checkbox} checked=${!!v} label=${field.label} onChange=${set} />
        ${v && field.hint_on ? html`<span class="cvc-hint" style="color:var(--cv-warning)">${field.hint_on}</span>` : hint}</div>`;
    case "seed":
      return html`<div class="cvc-sec"><span class="cvc-lbl">${field.label || "Seed"}</span>
        <div class="cvc-row">
          <button type="button" class="cvc-btn2" aria-pressed=${v == null ? "true" : "false"} onClick=${() => set(null)}>Random</button>
          <button type="button" class="cvc-btn2" aria-pressed=${v != null ? "true" : "false"} onClick=${() => set(v ?? Math.floor(Math.random() * 2 ** 32))}>Custom</button>
          <input class="cvc-fld cv-mono" style="flex:1" placeholder="Random" aria-label="Seed" inputmode="numeric" value=${v ?? ""}
            onChange=${(e) => { const raw = e.currentTarget.value.trim(); set(raw === "" ? null : Math.max(0, Math.floor(Number(raw)) || 0)); }} />
        </div></div>`;
    case "image": {
      const choose = async () => { const im = await pickImage(field.label || "Choose an image"); if (im) set(im); };
      return html`<div class="cvc-sec">${label}
        ${v ? html`<div class="cvc-src"><img src=${viewUrl(v, { preview: true })} alt="" />
            <span class="cv-col cv-grow" style="min-width:0"><span class="cv-ellipsis">${v.filename}</span>${hint}</span>
            <button type="button" class="cvc-lnk" onClick=${choose}>Change</button>
            ${field.optional ? html`<button type="button" class="cvc-x" aria-label="Remove image" onClick=${() => set(null)}>×</button>` : null}</div>`
          : html`<button type="button" class="cvc-dashed" onClick=${choose}>+ Add an image: canvas, output folder or upload</button>`}
      </div>`;
    }
    case "images": {
      const list = Array.isArray(v) ? v : [];
      const max = Number(eco?.[ecoKey(field.max_from)] || field.max || 9);
      const add = async () => {
        if (list.length >= max) { toast(`Up to ${max}.`, "warning"); return; }
        const im = await pickImage(field.label || "Add an image");
        if (im) set([...list, im]);
      };
      return html`<div class="cvc-sec">
        <div class="cvc-row"><span class="cvc-lbl">${field.label || "Images"}</span><span class="cvc-count">${list.length} / ${max}</span>
          <span class="cv-grow"></span><button type="button" class="cvc-lnk" disabled=${list.length >= max} onClick=${add}>+ Add image…</button></div>
        ${list.length ? html`<div class="cvc-row" style="flex-wrap:wrap;gap:6px">${list.map((im, i) => html`
          <span class="cvc-refimg" key=${`${im.subfolder}/${im.filename}/${i}`} style="position:relative;display:inline-flex">
            <img src=${viewUrl(im, { preview: true })} alt=${im.filename} title=${im.filename}
              style="width:64px;height:64px;object-fit:cover;border-radius:6px;border:1px solid var(--cv-border)" />
            <button type="button" class="cvc-x" aria-label=${`Remove ${im.filename}`} style="position:absolute;top:-6px;right:-6px"
              onClick=${() => set(list.filter((_, j) => j !== i))}>×</button></span>`)}</div>`
          : html`<button type="button" class="cvc-dashed" onClick=${add}>+ Add an image: canvas, output folder or upload</button>`}
        ${hint}</div>`;
    }
    case "loras": {
      const list = Array.isArray(v) ? v : [];
      const max = field.max || 9;
      const files = resolved?.files || [];
      const add = async () => {
        if (list.length >= max) { toast(`Up to ${max}.`, "warning"); return; }
        const picked = await pickResource({ kinds: ["lora"], baseModels: eco?.base_models || [], title: `Add a ${eco?.label || ""} LoRA` });
        if (picked && !list.some((r) => r.version_id && r.version_id === picked.version_id)) set([...list, { ...picked, strength: 1 }]);
      };
      return html`<div class="cvc-sec">
        <div class="cvc-row"><span class="cvc-lbl">${field.label || "LoRAs"}</span><span class="cvc-count">${list.length} / ${max}</span>
          <span class="cv-grow"></span><button type="button" class="cvc-lnk" disabled=${list.length >= max} onClick=${add}>+ Add LoRA…</button></div>
        ${list.map((r, i) => {
          const f = files.find((x) => (r.version_id && x.version_id === r.version_id) || (r.source === "local" && x.filename === r.filename));
          const st = fileState(f, target);
          const th = thumbOf(f?.thumbnail) || thumbOf(r.thumbnail);
          return html`<div class="cvc-res" key=${r.version_id || r.filename || i}>
            <div class="cvc-row"><span class="cvc-res-thumb">${th ? html`<${Thumb} src=${th.url} type=${th.type} nsfwLevel=${th.nsfw_level} width=${96} alt="" />` : null}</span>
              <span class="cvc-res-name" title=${r.name}>${r.name}${r.version_name ? ` ${r.version_name}` : ""}</span>
              ${st ? html`<span class=${`cvc-state cvc-state--${st.tone}`} style="font-size:11px">${st.label}</span>` : null}
              <button type="button" class="cvc-x" aria-label=${`Remove ${r.name}`} onClick=${() => set(list.filter((_, j) => j !== i))}>×</button></div>
            <div class="cvc-row"><input type="range" class="cvc-range" min="-1" max="2" step="0.05" value=${r.strength ?? 1} aria-label=${`${r.name} strength`}
              onInput=${(e) => set(list.map((x, j) => (j === i ? { ...x, strength: Number(e.currentTarget.value) } : x)))} />
              <span class="cv-mono cvc-val">${Number(r.strength ?? 1).toFixed(2)}</span></div>
          </div>`;
        })}
      </div>`;
    }
    case "note":
      return html`<span class="cvc-hint">${field.label}</span>`;
    default:
      return null;
  }
}

export function GenericPanel({ schema, mode, form, setForm, target, resolved, onEcosystem }) {
  const eco = modeEcosystem(mode, form);
  const [advOpen, setAdvOpen] = useState(true);
  const fields = (mode.form_fields || []).filter((f) => visible(f, form, eco));
  const main = fields.filter((f) => !f.advanced);
  const adv = fields.filter((f) => f.advanced);
  const props = { form, setForm, mode, eco, target, resolved, onEcosystem };
  return html`
    ${main.map((f) => html`<${Field} key=${f.key + f.kind} field=${f} ...${props} />`)}
    ${adv.length ? html`<div class="cvc-adv">
      <button type="button" class="cvc-row cvc-adv-head" aria-expanded=${advOpen ? "true" : "false"} onClick=${() => setAdvOpen(!advOpen)}>
        <span class="cv-strong" style="flex:1">Advanced</span><span class="cv-muted">${advOpen ? "▴" : "▾"}</span></button>
      ${advOpen ? html`<div class="cvc-adv-body">${adv.map((f) => html`<${Field} key=${f.key + f.kind} field=${f} ...${props} />`)}</div>` : null}
    </div>` : null}`;
}
