// Create › 3D (session A): image, multi-view and text to 3D, on this machine or on Civitai (polyGen: Hunyuan3D,
// Tripo, Meshy), in the Create style. The panel replaces the generic one; the "3d" renderer draws results as a poster
// with "Open in 3D viewer" (ComfyUI's own Load 3D node) and Download.
import { html } from "../../../html.js";
import { Icon } from "../../../components/index.js";
import { Model3DTile } from "../../../components/model3d.js";
import { Field } from "./generic.js";
import { modeEcosystem } from "./index.js";
import { pickImage } from "../Picker.js";
import { viewUrl, localRef, outputUrl, notesFor } from "../state.js";
import { postJson } from "../../../api.js";
import { MenuTrigger } from "../Generator.js";

const VIEWS = [["front", "Front"], ["left", "Left"], ["back", "Back"], ["right", "Right"]];

function ImageSlot({ value, label, required = false, onChange, big = false }) {
  const choose = async () => {
    const im = await pickImage(`Choose the ${label.toLowerCase()}`);
    if (im) onChange(im);
  };
  if (!value) {
    return html`<button type="button" class=${`cv3p-slot cv3p-slot--empty ${big ? "cv3p-slot--big" : ""}`} onClick=${choose}
      aria-label=${`Add ${label.toLowerCase()}${required ? " (required)" : ""}`}>
      <${Icon} name="plus" size=${18} /><span>${label}</span>
      <span class="cv-tiny cv-muted">${required ? "Required" : "Optional"}</span>
    </button>`;
  }
  return html`<div class=${`cv3p-slot ${big ? "cv3p-slot--big" : ""}`}>
    <img src=${viewUrl(value, { preview: true })} alt=${label} />
    <span class="cv-badge cv-badge--overlay cv3p-slot-label">${label}</span>
    <div class="cv3p-slot-actions">
      <button type="button" class="cv3p-chip" onClick=${choose} aria-label=${`Change the ${label.toLowerCase()}`}>Change</button>
      ${required ? null : html`<button type="button" class="cv3p-chip" onClick=${() => onChange(null)} aria-label=${`Remove the ${label.toLowerCase()}`}>Remove</button>`}
    </div>
  </div>`;
}

function Panel({ schema, mode, form, setForm, target, resolved }) {
  const civitai = target === "civitai";
  const fits = (e) => !!(civitai ? e?.targets?.civitai : e?.targets?.local);
  const eco = modeEcosystem(mode, form) || {};
  const ecos = mode.ecosystems || [];
  const op = form.operation || "image_to_3d";
  // Text to 3D is Civitai's (Meshy) only: its tab shows with Run on: Civitai.
  const ops = (mode.operations || []).filter((o) => civitai || !o.civitai_only || o.id === op);
  const kind = eco.kind || "hunyuan";
  const textured = !!form.texture && form.texture !== "none";

  const ecoPatch = (ecoId, opId) => {
    const next = ecos.find((e) => e.id === ecoId) || eco;
    const operation = next.operations.includes(opId) ? opId : next.operations[0];
    const values = (next.texture_options || []).map((o) => o.value);
    // The texture choice carries within a family (Meshy 6 -> 7.1); another family starts from its own default.
    const keep = next.family === eco.family && values.includes(form.texture) && !(next.kind === "hunyuan" && !civitai);
    return { ecosystem: next.id, operation, steps: next.default_steps, cfg: next.default_cfg,
      civitai_steps: next.default_civitai_steps || form.civitai_steps || 5,
      texture: keep ? form.texture : next.default_texture };
  };
  const switchTo = (ecoId) => setForm(ecoPatch(ecoId, op));
  const switchOp = (opId) => {
    // The single image becomes the front view (and back again), so nothing is lost.
    const carry = {};
    if (opId === "multiview_to_3d" && form.image && !form.views?.front) carry.views = { ...(form.views || {}), front: form.image };
    if (opId === "image_to_3d" && !form.image && form.views?.front) carry.image = form.views.front;
    if (eco.operations?.includes(opId) && fits(eco)) return setForm({ operation: opId, ...carry });
    // Keep the family when it can (Hunyuan3D 2.1 -> 2.0 multi-view), else the first model that does it here.
    const can = ecos.filter((e) => e.operations.includes(opId));
    const next = can.find((e) => e.family === eco.family && fits(e)) || can.find(fits) || can[0];
    setForm({ ...ecoPatch(next.id, opId), ...carry });
  };
  const ecoHint = (e) => {
    const tex = e.kind === "trellis" ? "Textured" : e.kind === "hunyuan" && !civitai ? "Shape only" : "Shape or textured";
    return [tex, !e.targets?.local ? "Civitai only" : null, !civitai && e.vram_gb ? `~${e.vram_gb} GB GPU` : null]
      .filter(Boolean).join(" · ");
  };
  // The menu lists what runs where you're running (Run on: Civitai adds Tripo, Meshy and Hunyuan3D 2.0 mini).
  const ecoItems = ecos.filter((e) => e.operations.includes(op) && (fits(e) || e.id === eco.id)).map((e) => ({
    value: e.id, label: e.label, checked: e.id === eco.id, hint: ecoHint(e),
  }));
  const views = form.views || {};
  const seedForm = { ...form, seed: Number(form.seed) >= 0 ? form.seed : null };
  const setSeedForm = (patch) => setForm("seed" in patch ? { seed: patch.seed == null ? -1 : patch.seed } : patch);
  const F = (field, extra = null) => field ? html`<${Field} field=${extra ? { ...field, ...extra } : field} form=${seedForm}
    setForm=${setSeedForm} mode=${mode} eco=${eco} target=${target} resolved=${resolved} />` : null;
  const fields = Object.fromEntries((mode.form_fields || []).map((f) => [f.key, f]));
  const missingWeights = !civitai ? (resolved?.files || []).filter((f) => f.state === "download") : [];
  const onCivitai = civitai && eco.targets?.civitai;
  const showTexture = kind === "trellis" ? !civitai : onCivitai;
  const meshy = kind === "meshy";
  const meshySeed = meshy && op === "text_to_3d" && eco.id !== "meshy_7";
  const geometry = (fields.geometry_resolution?.options || []).filter((o) => o.value !== "4k" || op !== "multiview_to_3d");

  const advanced = [];
  if (kind === "trellis" && !civitai) {
    if (form.texture === "baked") advanced.push(F(fields.texture_size));
    if (eco.id === "pixal3d" && op === "image_to_3d") advanced.push(F(fields.estimate_camera));
  } else if (onCivitai && (kind === "tripo" || meshy)) {
    if (meshy && textured) advanced.push(F(fields.texture_prompt));
    if (textured) advanced.push(F(fields.pbr));
    advanced.push(F(fields.polycount, { label: meshy ? "Target faces" : "Face limit" }));
    if (meshy) advanced.push(F(fields.topology), F(fields.symmetry));
    if (eco.id === "meshy_71") advanced.push(F(fields.geometry_resolution, { options: geometry }));
    if (eco.id === "meshy_7" && op === "image_to_3d") advanced.push(F(fields.ultra));
  }

  return html`<div class="cv3p">
    <style>${CSS}</style>
    <div class="cvc-ops" role="tablist" aria-label="Operation">
      ${ops.map((o) => html`<button type="button" role="tab" class="cvc-op" key=${o.id} aria-selected=${op === o.id ? "true" : "false"}
        title=${o.hint || ""} onClick=${() => switchOp(o.id)}>${o.label}</button>`)}
    </div>

    <div class="cvc-card cvc-eco">
      <div class="cvc-row cvc-eco-head"><span class="cv-muted">Model</span><span class="cv-strong">${eco.label || "—"}</span>
        ${textured ? html`<span class="cv-badge cv-badge--primary">Textured</span>` : html`<span class="cv-badge cv-badge--muted">Shape only</span>`}
        ${!eco.targets?.local ? html`<span class="cv-badge cv-badge--muted">Civitai only</span>` : null}
        <span class="cv-grow"></span>
        ${ecoItems.length > 1 ? html`<${MenuTrigger} label="3D model" align="end" items=${ecoItems} onSelect=${(id) => switchTo(id)}
          trigger=${(open, toggle) => html`<button type="button" class="cvc-lnk" aria-haspopup="menu" aria-expanded=${open ? "true" : "false"}
            onClick=${toggle}>Change ▾</button>`} />` : null}
      </div>
      ${notesFor(eco, target) ? html`<div class="cvc-hint" style="padding:8px 12px 10px">${notesFor(eco, target)}</div>` : null}
    </div>

    ${op === "text_to_3d" ? F(fields.prompt) : op === "multiview_to_3d" ? html`<div class="cvc-sec">
      <span class="cvc-lbl">Views of the same object</span>
      <div class="cv3p-views">
        ${VIEWS.map(([key, label]) => html`<${ImageSlot} key=${key} label=${`${label} view`} value=${views[key]}
          required=${(eco.views_required || ["front"]).includes(key)} onChange=${(im) => setForm({ views: { ...views, [key]: im } })} />`)}
      </div>
      <span class="cvc-hint">Same lighting and distance in every view works best. Missing sides are guessed.</span>
    </div>` : html`<div class="cvc-sec">
      <span class="cvc-lbl">Image</span>
      <${ImageSlot} big label="Image" required value=${form.image} onChange=${(im) => setForm({ image: im })} />
      <span class="cvc-hint">One object, fully in frame${kind === "hunyuan" ? ", on a plain background" : ". The background is removed for you"}.</span>
    </div>`}

    ${showTexture ? F(fields.texture) : null}
    ${kind === "trellis" ? F(fields.detail) : kind === "hunyuan" ? F(fields.octree_resolution) : null}
    ${kind === "hunyuan" && civitai ? F(fields.civitai_steps) : null}
    ${kind === "trellis" || (kind === "hunyuan" && !civitai) ? html`${F(fields.steps)}${F(fields.cfg)}` : null}
    ${!meshy || meshySeed ? F(fields.seed) : null}
    ${advanced.length ? html`<details class="cvc-adv">
      <summary class="cvc-row cvc-adv-head"><span class="cv-strong" style="flex:1">Advanced</span></summary>
      <div class="cvc-adv-body">${advanced}</div>
    </details>` : null}

    <div class="cvc-hint cv3p-out"><${Icon} name="box" size=${14} />
      ${civitai ? html`<span>Civitai sends back a .glb. Save it to <span class="cv-mono">output/civicomfy</span> from the result,
        or open it straight in ComfyUI's 3D viewer.</span>`
        : html`<span>Saves a .glb to <span class="cv-mono">output/Civicomfy/3d</span>. Open it in ComfyUI's 3D viewer from the result.
        ${missingWeights.length ? html` The first run downloads the model files listed below.` : null}</span>`}</div>
  </div>`;
}

/** Results: a poster (the source image, or Civitai's thumbnail) with "Open in 3D viewer" and Download. A Civitai
 * result is saved into output/civicomfy first, then opened. */
function Preview({ job, index, output, url, size }) {
  const f = job?.form || {};
  const local = localRef(job, index);
  const source = [output.poster, f.image, f.views?.front].find((p) => p?.filename);
  const thumbAt = (job?.outputs || []).findIndex((o) => o.role === "preview");
  const poster = source || (thumbAt >= 0 ? outputUrl(job, thumbAt, { preview: true }) : null);
  const ensureFile = local ? null : async () => {
    const res = await postJson(`/civicomfy/create/jobs/${encodeURIComponent(job.id)}/save`, { index });
    return res.saved[0];
  };
  const eco = f.ecosystem ? String(f.ecosystem) : "model";
  return html`<${Model3DTile} file=${local || output} ensureFile=${ensureFile} poster=${poster} url=${url}
    size=${size === "thumb" ? "thumb" : "full"} title=${`3D · ${eco}`} />`;
}

const CSS = `
.cv3p { display: flex; flex-direction: column; gap: 14px; }
.cv3p-views { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.cv3p-two { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; align-items: start; }
.cv3p-slot { position: relative; aspect-ratio: 1; border-radius: 10px; overflow: hidden; background: var(--cv-card);
  border: 1px solid var(--cv-border-soft); min-width: 0; }
.cv3p-slot--big { aspect-ratio: 4 / 3; }
.cv3p-slot img { width: 100%; height: 100%; object-fit: contain; display: block; background: var(--cv-bg); }
.cv3p-slot--empty { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px; width: 100%;
  border: 1px dashed var(--cv-border); background: transparent; color: var(--cv-fg); cursor: pointer; }
.cv3p-slot--empty:hover { background: var(--cv-accent); }
.cv3p-slot-label { position: absolute; left: 8px; top: 8px; }
.cv3p-slot-actions { position: absolute; right: 6px; bottom: 6px; display: flex; gap: 4px; }
.cv3p-chip { height: 24px; padding: 0 8px; border-radius: 9999px; border: 0; background: var(--cv-overlay); color: #fff; font-size: 12px; }
.cv3p-chip:hover { background: rgb(0 0 0 / 0.75); }
.cv3p-out { display: flex; gap: 6px; align-items: flex-start; }
`;

export default { id: "3d", Panel, renderers: { "3d": Preview } };
