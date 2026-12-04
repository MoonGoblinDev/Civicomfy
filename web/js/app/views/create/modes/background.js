// Create → Remove background panel (session B): a batch of images (canvas, output folder, or several uploads at
// once), "also save the mask", and the Civitai file format. Results are transparent PNGs.
import { html, useState, useRef } from "../../../html.js";
import { Checkbox, toast } from "../../../components/index.js";
import { Field } from "./generic.js";
import { sizeText } from "./audio.js";
import { modeEcosystem } from "./index.js";
import { pickImage } from "../Picker.js";
import { viewUrl, uploadImage } from "../state.js";

const CSS = `
.cvb-bg-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(84px, 1fr)); gap: 8px; }
.cvb-bg-item { position: relative; aspect-ratio: 1; border-radius: 8px; overflow: hidden; background: var(--cv-muted); }
.cvb-bg-item img { width: 100%; height: 100%; object-fit: cover; display: block; }
.cvb-bg-item button { position: absolute; top: 4px; right: 4px; width: 22px; height: 22px; border-radius: 50%; border: 0;
  background: rgb(0 0 0 / 0.6); color: #fff; font-size: 14px; line-height: 1; cursor: pointer; }
.cvb-bg-add { aspect-ratio: 1; border-radius: 8px; border: 1px dashed var(--cv-border); background: transparent;
  color: var(--cv-muted-fg); display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 2px;
  font-size: 12px; cursor: pointer; }
.cvb-bg-add:hover { color: var(--cv-fg); border-color: var(--cv-muted-fg); }
`;
let styled = false;
function ensureStyles() {
  if (styled) return;
  styled = true;
  const el = document.createElement("style");
  el.dataset.civicomfy = "mode-background";
  el.textContent = CSS;
  document.head.appendChild(el);
}

function Images({ form, setForm, max }) {
  const ref = useRef(null);
  const [busy, setBusy] = useState(false);
  const list = Array.isArray(form.images) ? form.images : [];
  const room = max - list.length;
  const add = (items) => setForm({ images: [...list, ...items].slice(0, max) });
  const pickOne = async () => {
    const im = await pickImage("Add an image");
    if (im) add([im]);
  };
  const upload = async (files) => {
    const pics = [...(files || [])].filter((f) => /^image\//.test(f.type));
    if (!pics.length) return;
    if (pics.length > room) toast(`Up to ${max} images; added the first ${room}.`, "warning");
    setBusy(true);
    try {
      const done = [];
      for (const f of pics.slice(0, room)) done.push(await uploadImage(f));
      add(done);
    } catch (e) {
      toast(e.message || "Upload failed", "error");
    } finally {
      setBusy(false);
    }
  };
  return html`<div class="cvc-sec" onDragOver=${(e) => e.preventDefault()} onDrop=${(e) => { e.preventDefault(); upload(e.dataTransfer?.files); }}>
    <div class="cvc-row"><span class="cvc-lbl" style="flex:1">Images</span><span class="cvc-count">${list.length} / ${max}</span>
      ${list.length ? html`<button type="button" class="cvc-lnk" onClick=${() => setForm({ images: [] })}>Clear</button>` : null}</div>
    <input ref=${ref} type="file" accept="image/*" multiple style="display:none" onChange=${(e) => upload(e.currentTarget.files)} />
    <div class="cvb-bg-grid">
      ${list.map((im, i) => html`<div class="cvb-bg-item" key=${`${im.type}/${im.subfolder}/${im.filename}/${i}`} title=${im.filename}>
        <img src=${viewUrl(im, { preview: true })} alt=${im.filename} />
        <button type="button" aria-label=${`Remove ${im.filename}`} onClick=${() => setForm({ images: list.filter((_, j) => j !== i) })}>×</button>
      </div>`)}
      ${room > 0 ? html`<button type="button" class="cvb-bg-add" onClick=${pickOne} aria-label="Add an image from the canvas, outputs or upload">
          <span style="font-size:18px">+</span><span>Add image</span></button>
        <button type="button" class="cvb-bg-add" disabled=${busy} onClick=${() => ref.current?.click()} aria-label="Upload several images">
          <span style="font-size:18px">⇪</span><span>${busy ? "Uploading…" : "Upload several"}</span></button>` : null}
    </div>
    <span class="cvc-hint">Drop images here too. Each one is saved as a transparent PNG in your output folder.</span>
  </div>`;
}

function Panel({ mode, form, setForm, target, resolved, onEcosystem }) {
  ensureStyles();
  const eco = modeEcosystem(mode, form);
  const props = { form, setForm, mode, eco, target, resolved, onEcosystem };
  const civitai = target === "civitai";
  return html`
    ${html`<${Field} field=${{ key: "ecosystem", kind: "ecosystem", label: "Model" }} ...${props} />`}
    ${eco?.hint ? html`<span class="cvc-hint" style="margin-top:-4px">${eco.hint}${sizeText(eco).replace(" file.", " model.")}</span>` : null}
    <${Images} form=${form} setForm=${setForm} max=${mode.max_images || 16} />
    <div class="cvc-sec">
      <${Checkbox} checked=${!!form.save_mask} onChange=${(v) => setForm({ save_mask: v })} label="Also save the mask" />
      <span class="cvc-hint">${civitai ? "Civitai returns only the cutout, not the mask."
        : "A black-and-white image of what was kept, for editing in other tools."}</span>
    </div>
    ${civitai ? html`<${Field} field=${{ key: "format", kind: "segmented", label: "File from Civitai",
      options: [{ value: "png", label: "PNG" }, { value: "webp", label: "WebP (smaller)" }] }} ...${props} />` : null}`;
}

export default { id: "background", Panel };
