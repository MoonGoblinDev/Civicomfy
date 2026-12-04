// "Run canvas workflow" mode (session C's UI over session D's routes): the workflow open on the canvas, what of it
// is on Civitai, GPU memory, a cost ceiling and the log toggle. "Run here" queues it in ComfyUI as usual.
import { html, useState, useEffect, useRef } from "../../html.js";
import { Spinner, Callout, Button } from "../../components/index.js";
import { postJson, errorText } from "../../api.js";
import { app, currentCanvasWorkflow } from "../../comfy.js";

export async function canvasPrompt() {
  if (typeof app.graphToPrompt !== "function") throw new Error("This ComfyUI version can't export the canvas.");
  const p = await app.graphToPrompt();
  return { prompt: p.output, workflow: p.workflow };
}

/** POST create/run_canvas/check for the canvas workflow (re-checked when the mode opens or on Refresh). */
export function useCanvasCheck(active) {
  const [state, setState] = useState({ data: null, loading: false, error: null, name: null });
  const [tick, setTick] = useState(0);
  const req = useRef(0);
  useEffect(() => {
    if (!active) return;
    const id = ++req.current;
    const cur = currentCanvasWorkflow();
    setState((s) => ({ ...s, loading: true, name: cur?.name || null }));
    canvasPrompt().then(({ prompt }) => postJson("/civicomfy/create/run_canvas/check", { prompt }))
      .then((data) => { if (id === req.current) setState({ data, loading: false, error: null, name: cur?.name || null }); })
      .catch((error) => { if (id === req.current) setState({ data: null, loading: false, error, name: cur?.name || null }); });
  }, [active, tick]);
  return { ...state, refresh: () => setTick((t) => t + 1) };
}

const VRAM = [16, 24, 48, 80];

export function RunCanvas({ check, opts, setOpts, target }) {
  const d = check.data;
  const models = d?.models || [];
  const packs = d?.node_packs || [];
  const stateOf = (m) => (m.state === "on_civitai" ? { tone: "success", label: "On Civitai" } : { tone: "danger", label: "Not on Civitai" });
  return html`
    <div class="cvc-card" style="padding:10px 12px;display:flex;flex-direction:column;gap:2px;background:var(--cv-secondary);border:0">
      <span class="cv-row" style="gap:8px"><span class="cv-strong cv-grow cv-ellipsis">${check.name || "The canvas workflow"}</span>
        <button type="button" class="cvc-lnk" onClick=${check.refresh}>Refresh</button></span>
      <span class="cv-small cv-muted">${target === "civitai" ? "The workflow open on the canvas, run on Civitai's GPUs instead of yours."
        : "The workflow open on the canvas, queued in this ComfyUI."}</span>
    </div>
    ${target === "civitai" ? html`
    <div class="cvc-sec">
      <span class="cvc-lbl">Found on Civitai</span>
      ${check.loading ? html`<div class="cv-row" style="padding:8px"><${Spinner} /><span class="cv-small cv-muted">Matching models by SHA256…</span></div>` : null}
      ${check.error ? html`<${Callout} tone=${check.error.routeMissing ? "info" : "danger"} title=${check.error.routeMissing ? "Not available yet" : "Couldn't check the workflow"}>
        ${check.error.routeMissing ? "Running canvas workflows on Civitai isn't in this build yet." : errorText(check.error)}<//>` : null}
      ${models.map((m) => {
        const s = stateOf(m);
        return html`<div class="cvc-row" key=${m.name} style="padding:6px 10px;border-radius:8px;border:1px solid var(--cv-border)">
          <span class=${`cvc-dot cvc-dot--${s.tone}`}></span><span class="cvc-ell">${m.name}${m.folder ? html` <span class="cv-muted">· ${m.folder}</span>` : null}</span>
          <span class=${`cvc-state cvc-state--${s.tone}`}>${s.label}</span></div>`;
      })}
      ${packs.map((p) => html`<div class="cvc-row" key=${p.name} style="padding:6px 10px;border-radius:8px;border:1px solid var(--cv-border)">
        <span class=${`cvc-dot cvc-dot--${p.urn ? "success" : "danger"}`}></span><span class="cvc-ell">${p.name} <span class="cv-muted">· node pack</span></span>
        <span class=${`cvc-state cvc-state--${p.urn ? "success" : "danger"}`}>${p.urn ? "Available" : "Not on Civitai"}</span></div>`)}
      ${d && !models.length && !packs.length ? html`<span class="cvc-hint">This workflow uses no models or custom nodes.</span>` : null}
      <span class="cvc-hint">Models are matched by their SHA256. A model that isn't on Civitai can't run in the cloud: swap it for one that
        is, or run locally.</span>
    </div>
    <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px">
      <label class="cvc-sec"><span class="cvc-lbl">GPU memory</span>
        <select class="cvc-fld" value=${opts.min_vram_gb} onChange=${(e) => setOpts({ min_vram_gb: Number(e.currentTarget.value) })}>
          ${VRAM.map((v) => html`<option key=${v} value=${v}>At least ${v} GB</option>`)}
        </select></label>
      <label class="cvc-sec"><span class="cvc-lbl">Stop if it costs more than</span>
        <span class="cvc-row"><input class="cvc-fld" style="flex:1;width:0" type="number" min="1" value=${opts.max_buzz}
          onChange=${(e) => setOpts({ max_buzz: Math.max(1, Number(e.currentTarget.value) || 1) })} /><span class="cv-small cv-muted">Buzz</span></span></label>
    </div>
    <label class="cvc-row cv-small cv-muted" style="gap:6px"><input type="checkbox" checked=${opts.trace}
      style="accent-color:var(--cv-primary)" onChange=${(e) => setOpts({ trace: e.currentTarget.checked })} />Show ComfyUI's log while it runs</label>
    ${d?.per_second != null ? html`<span class="cvc-hint">Billed at ${d.per_second} Buzz per second of ComfyUI runtime; Civicomfy stops
      it at ${opts.max_buzz} Buzz.</span>` : null}` : html`<span class="cvc-hint">Run here queues the canvas workflow in this ComfyUI,
      exactly as the Queue button does. Switch to Civitai to run it on Civitai's GPUs.</span>`}
  `;
}

export async function runCanvas(target, opts) {
  const { prompt, workflow } = await canvasPrompt();
  if (target === "local") {
    await app.queuePrompt(0, 1);
    return null;
  }
  const { job } = await postJson("/civicomfy/create/run_canvas", { workflow, prompt, min_vram_gb: opts.min_vram_gb,
    max_buzz: opts.max_buzz, trace: opts.trace });
  return job;
}

export { Button };
