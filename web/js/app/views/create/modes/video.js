// Create type "Video" (session C): the generic fields (MODE.form_fields from create/modes/video.py) plus a summary
// of what will be made, so the frame count the model needs is never a surprise. Civitai-hosted families
// (create/modes/video_hosted.py) get a length · resolution · shape · tier line instead.
import { html } from "../../../html.js";
import { GenericPanel } from "./generic.js";
import { modeEcosystem } from "./index.js";

function frames(eco, seconds, fps) {
  let n = Math.round(Number(seconds) * Number(fps)) + 1;
  const rule = Number(eco?.frames_rule || 0);
  if (rule) n = Math.max(rule + 1, Math.floor((n - 1 + Math.floor(rule / 2)) / rule) * rule + 1);
  return n;
}

function HostedSummary({ eco, form }) {
  const ownLength = Array.isArray(eco.duration_versions) && !eco.duration_versions.includes(form.version);
  const draft = Array.isArray(eco.resolution_tiers) && !eco.resolution_tiers.includes(form.tier);
  const aspectShown = !Array.isArray(eco.aspect_ops) || eco.aspect_ops.includes(form.operation);
  const aspect = (eco.aspect_options || []).find((o) => o.value === form.aspect_ratio)?.label;
  const res = (eco.resolution_options || []).find((o) => o.value === form.resolution)?.label;
  const parts = [ownLength ? "Length picked by the model (up to 10 s)" : `${form.duration} s`,
    draft ? "draft" : res, aspectShown && aspect ? aspect : null,
    (eco.tier_options || []).length && !draft ? (eco.tier_options.find((o) => o.value === form.tier)?.label || null) : null].filter(Boolean);
  return html`<div class="cvc-card" style="padding:10px 12px;display:flex;flex-direction:column;gap:4px">
    <span class="cv-strong">${eco.label} · ${parts.join(" · ")}</span>
    <span class="cvc-hint">Runs on Civitai and you get an MP4. Hosted video costs a lot more Buzz than images: length,
      resolution and tier set the price, which shows on Generate before anything runs.</span>
  </div>`;
}

function VideoPanel(props) {
  const { mode, form, target } = props;
  const eco = modeEcosystem(mode, form);
  if (eco?.hosted) return html`<${GenericPanel} ...${props} /><${HostedSummary} eco=${eco} form=${form} />`;
  const n = frames(eco, form.duration, form.fps);
  const secs = (n - 1) / Number(form.fps || 1);
  const size = form.size ? form.size.replace("x", "×") : `${form.width}×${form.height}`;
  return html`
    <${GenericPanel} ...${props} />
    <div class="cvc-card" style="padding:10px 12px;display:flex;flex-direction:column;gap:4px">
      <span class="cv-strong">${n} frames · ${secs.toFixed(secs % 1 ? 1 : 0)} s at ${form.fps} fps · ${size}</span>
      <span class="cvc-hint">${target === "civitai"
        ? "Civitai renders it and you get an MP4. Video runs cost more Buzz than images; the price shows on Generate."
        : `Saved as MP4 to output/Civicomfy${eco?.audio && form.generate_audio ? ", with a soundtrack" : ""}. Video needs a lot of GPU memory and time: start short.`}</span>
    </div>`;
}

export default { id: "video", Panel: VideoPanel };
