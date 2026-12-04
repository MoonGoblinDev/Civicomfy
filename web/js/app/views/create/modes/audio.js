// Create → Audio panel (session B). Style, lyrics with section markers, length, musical settings, file format.
// Fields that are generic come from C's generic panel (Field); the rest is specific to music.
import { html, useState, useRef } from "../../../html.js";
import { AudioPlayer, Checkbox, toast } from "../../../components/index.js";
import { api } from "../../../comfy.js";
import { ApiError } from "../../../api.js";
import { formatBytes } from "../../../lib/format.js";
import { Field } from "./generic.js";
import { modeEcosystem } from "./index.js";
import { viewUrl } from "../state.js";

const STYLE_PRESETS = [
  ["Lo-fi", "Lo-fi hip-hop: mellow Rhodes, dusty drums, vinyl crackle, relaxed and warm"],
  ["Pop", "Pop: bright synths, punchy drums, catchy hook, upbeat and polished"],
  ["Rock", "Rock: driving electric guitars, live drums, bass, energetic and anthemic"],
  ["Cinematic", "Cinematic orchestral: sweeping strings, bold brass, timpani, epic and emotional"],
  ["Jazz", "Jazz: upright bass, brushed drums, piano trio, smoky late-night mood"],
  ["Ambient", "Ambient: evolving pads, soft textures, field recordings, calm and spacious"],
];
const SECTIONS = ["[Intro]", "[Verse]", "[Pre-Chorus]", "[Chorus]", "[Bridge]", "[Outro]"];

async function uploadAudio(file) {
  const body = new FormData();
  body.append("image", file);          // ComfyUI's upload route takes any file under "image"
  body.append("type", "input");
  body.append("subfolder", "civicomfy");
  const r = await api.fetchApi("/upload/image", { method: "POST", body });
  if (!r.ok) throw new ApiError({ status: r.status, message: `Upload failed (HTTP ${r.status}).` });
  const d = await r.json();
  return { filename: d.name, subfolder: d.subfolder || "", type: d.type || "input" };
}

function SourceAudio({ form, setForm }) {
  const ref = useRef(null);
  const [busy, setBusy] = useState(false);
  const v = form.source_audio;
  const pick = async (file) => {
    if (!file) return;
    if (!/^audio\//.test(file.type) && !/\.(mp3|flac|wav|ogg|opus|m4a)$/i.test(file.name)) {
      toast("Pick an audio file: MP3, FLAC, WAV, OGG or M4A.", "warning");
      return;
    }
    setBusy(true);
    try {
      setForm({ source_audio: await uploadAudio(file) });
    } catch (e) {
      toast(e.message || "Upload failed", "error");
    } finally {
      setBusy(false);
    }
  };
  return html`<div class="cvc-sec" onDragOver=${(e) => e.preventDefault()} onDrop=${(e) => { e.preventDefault(); pick(e.dataTransfer?.files?.[0]); }}>
    <span class="cvc-lbl">Track to rework</span>
    <input ref=${ref} type="file" accept="audio/*,.mp3,.flac,.wav,.ogg,.opus,.m4a" style="display:none"
      onChange=${(e) => pick(e.currentTarget.files?.[0])} />
    ${v ? html`<${AudioPlayer} src=${viewUrl(v)} title=${v.filename} />
        <div class="cvc-row"><button type="button" class="cvc-lnk" onClick=${() => ref.current?.click()}>Replace</button>
          <button type="button" class="cvc-lnk" onClick=${() => setForm({ source_audio: null })}>Remove</button></div>`
      : html`<button type="button" class="cvc-dashed" disabled=${busy} onClick=${() => ref.current?.click()}>
          ${busy ? "Uploading…" : "+ Upload a track (or drop it here)"}</button>`}
    <span class="cvc-hint">The model keeps the track's structure and restyles it with your words.</span>
  </div>`;
}

function Lyrics({ form, setForm, eco }) {
  const ref = useRef(null);
  if (!eco?.lyrics) return null;
  const insert = (tag) => {
    const ta = ref.current;
    const text = form.lyrics || "";
    const at = ta ? ta.selectionStart : text.length;
    const before = text.slice(0, at);
    const pre = before && !before.endsWith("\n") ? "\n\n" : before.endsWith("\n\n") || !before ? "" : "\n";
    const next = `${before}${pre}${tag}\n${text.slice(at)}`;
    setForm({ lyrics: next });
    requestAnimationFrame(() => {
      if (!ta) return;
      const pos = (before + pre + tag + "\n").length;
      ta.focus();
      ta.setSelectionRange(pos, pos);
    });
  };
  return html`<div class="cvc-sec">
    <div class="cvc-row"><span class="cvc-lbl" style="flex:1">Lyrics</span>
      <${Checkbox} checked=${!!form.instrumental} label="Instrumental" onChange=${(v) => setForm({ instrumental: v })} /></div>
    ${form.instrumental ? html`<span class="cvc-hint">No vocals: the style text alone shapes the track.</span>` : html`
      <div class="cvc-row" style="flex-wrap:wrap;gap:4px">${SECTIONS.map((s) => html`<button type="button" class="cvc-preset" key=${s}
        onClick=${() => insert(s)} title=${`Insert ${s}`}>${s}</button>`)}</div>
      <textarea ref=${ref} class="cvc-prompt" rows="8" value=${form.lyrics || ""} maxlength="8000" spellcheck="true"
        placeholder=${"[Verse]\nCity lights are fading slow\n\n[Chorus]\nSing it back to me"}
        onInput=${(e) => setForm({ lyrics: e.currentTarget.value })}></textarea>
      <span class="cvc-hint">Mark sections with [Verse], [Chorus], [Bridge]. Each line is sung roughly as written.</span>`}
  </div>`;
}

function Style({ form, setForm, eco }) {
  const v = form.prompt || "";
  return html`<label class="cvc-sec">
    <span class="cvc-row"><span class="cvc-lbl" style="flex:1">${eco?.lyrics ? "Style" : "Describe the sound"}</span>
      <span class="cv-tiny cv-muted">${v.length.toLocaleString()} / 4,000</span></span>
    <textarea class="cvc-prompt" rows="3" value=${v} maxlength="4000"
      placeholder=${eco?.lyrics ? "Genre, instruments, mood, vocals: e.g. Neo-soul, warm Rhodes, brushed drums, smooth female vocals"
        : "e.g. Rain on a tin roof with distant thunder, or Upbeat synthwave loop, 120 BPM"}
      onInput=${(e) => setForm({ prompt: e.currentTarget.value })}></textarea>
    <div class="cvc-row" style="flex-wrap:wrap;gap:4px">${STYLE_PRESETS.map(([name, text]) => html`<button type="button" class="cvc-preset" key=${name}
      onClick=${(e) => { e.preventDefault(); setForm({ prompt: text }); }}>${name}</button>`)}</div>
  </label>`;
}

/** " One 9.3 GB file." / " 4 files, 15.2 GB." from the catalog sizes the "Before it runs here" list uses. */
export function sizeText(eco) {
  const n = eco?.download_files, b = eco?.download_bytes;
  if (!n || !b) return "";
  return n === 1 ? ` One ${formatBytes(b)} file.` : ` ${n} files, ${formatBytes(b)} in all.`;
}

function Panel({ mode, form, setForm, target, resolved, onEcosystem }) {
  const eco = modeEcosystem(mode, form);
  const [adv, setAdv] = useState(false);
  const props = { form, setForm, mode, eco, target, resolved, onEcosystem };
  const F = (f) => html`<${Field} field=${f} ...${props} />`;
  const dur = eco?.duration || { min: 1, max: 600 };
  const civitai = target === "civitai";
  const formats = civitai ? [{ value: "mp3", label: "MP3" }] : mode.formats;
  const quality = form.format === "mp3" ? mode.mp3_quality : form.format === "opus" ? mode.opus_quality : null;
  const ops = (mode.operations || []).filter((o) => !o.ecosystems || o.ecosystems.includes(eco?.id));
  return html`
    ${F({ key: "ecosystem", kind: "ecosystem", label: "Model" })}
    ${eco?.hint ? html`<span class="cvc-hint" style="margin-top:-4px">${eco.hint}${sizeText(eco)}</span>` : null}
    ${ops.length > 1 ? html`<div class="cvc-ops" role="tablist" aria-label="Operation">
      ${ops.map((o) => html`<button type="button" role="tab" class="cvc-op" key=${o.id} aria-selected=${form.operation === o.id ? "true" : "false"}
        onClick=${() => setForm({ operation: o.id })}>${o.label}</button>`)}</div>` : null}
    ${form.operation === "edit_audio" ? html`<${SourceAudio} form=${form} setForm=${setForm} />` : null}
    <${Style} form=${form} setForm=${setForm} eco=${eco} />
    <${Lyrics} form=${form} setForm=${setForm} eco=${eco} />
    ${form.operation === "edit_audio" ? F({ key: "denoise", kind: "slider", label: "How much to change", min: 0.05, max: 1, step: 0.05,
      hint: "Low keeps the original close; high follows your words more." })
      : F({ key: "duration", kind: "slider", label: "Length", unit: "seconds", min: dur.min, max: civitai ? Math.min(190, dur.max) : dur.max, step: 1,
        presets: { "30s": 30, "1 min": 60, "2 min": 120 } })}
    ${eco?.bpm ? html`<div class="cvc-row" style="gap:10px;align-items:flex-end">
        <div style="flex:1">${F({ key: "bpm", kind: "number", label: "BPM", min: civitai ? 40 : 10, max: civitai ? 200 : 300 })}</div>
        <div style="flex:1.3">${F({ key: "keyscale", kind: "select", label: "Key", options: (mode.keys || []).map((k) => ({ value: k, label: k })) })}</div>
      </div>
      <div class="cvc-row" style="gap:10px;align-items:flex-end">
        <div style="flex:1">${F({ key: "timesignature", kind: "segmented", label: "Beats per bar", options: ["2", "3", "4", "6"].map((v) => ({ value: v, label: v })) })}</div>
        <div style="flex:1.3">${F({ key: "language", kind: "select", label: "Lyrics language", options: mode.languages || [] })}</div>
      </div>` : null}
    ${eco?.id?.startsWith("stable_audio3") ? html`<div class="cvc-sec">
        <${Checkbox} checked=${!!form.reprompt} onChange=${(v) => setForm({ reprompt: v })}
          label="Rewrite my description into a detailed prompt first" />
        ${form.reprompt ? html`<div class="cvc-ops">${(mode.categories || []).map((c) => html`<button type="button" class="cvc-op" key=${c}
          aria-selected=${form.category === c ? "true" : "false"} onClick=${() => setForm({ category: c })}>${c}</button>`)}</div>` : null}
        <span class="cvc-hint">Uses Qwen 3.5 2B on this machine${eco?.reprompt_bytes ? ` (${formatBytes(eco.reprompt_bytes)} more to download the first time)` : ""}, as the official template does.</span>
      </div>` : null}
    ${F({ key: "seed", kind: "seed", label: "Seed" })}
    <div class="cvc-row" style="gap:10px;align-items:flex-end">
      <div style="flex:1">${F({ key: "format", kind: "segmented", label: "File", options: formats })}</div>
      ${quality && !civitai ? html`<div style="flex:1">${F({ key: "quality", kind: "select", label: "Quality", options: quality.map((q) => ({ value: q, label: q })) })}</div>` : null}
    </div>
    ${civitai ? html`<span class="cvc-hint">Civitai returns an MP3 and uses its own steps for ACE-Step.</span>` : null}
    <div class="cvc-adv">
      <button type="button" class="cvc-row cvc-adv-head" aria-expanded=${adv ? "true" : "false"} onClick=${() => setAdv(!adv)}>
        <span class="cv-strong" style="flex:1">Advanced</span><span class="cv-muted">${adv ? "▴" : "▾"}</span></button>
      ${adv ? html`<div class="cvc-adv-body">
        ${F({ key: "steps", kind: "number", label: "Steps", min: 1, max: 200, hint: `This model's default is ${eco?.steps}.` })}
        ${F({ key: "cfg", kind: "number", label: "Guidance", min: 0, max: 30, step: 0.1, hint: `This model's default is ${eco?.cfg}.` })}
        ${eco?.id?.startsWith("ace15") ? html`<div class="cvc-sec"><${Checkbox} checked=${form.generate_codes !== false}
          onChange=${(v) => setForm({ generate_codes: v })} label="Plan the song with the language model first (slower, better)" /></div>` : null}
        ${eco?.id?.startsWith("stable_audio") ? F({ key: "negative", kind: "textarea", label: "Avoid" }) : null}
      </div>` : null}
    </div>`;
}

/** Create's renderer for results of kind "audio" (queue tiles and the result view). */
function AudioResult({ output, url, size }) {
  return html`<${AudioPlayer} src=${url} title=${output?.filename || null} compact=${size === "thumb"}
    durationHint=${output?.duration || null} />`;
}

export default { id: "audio", Panel, renderers: { audio: AudioResult } };
