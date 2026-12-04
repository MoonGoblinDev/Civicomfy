// The Create footer (session C): Run on This machine / Civitai, "Before it runs here" with the GPU line and
// Open as workflow, the Civitai cost and balance, QTY, Generate and Reset.
import { html, useState } from "../../html.js";
import { Icon, Spinner, confirm, toast } from "../../components/index.js";
import { postJson, errorText } from "../../api.js";
import { formatBytes } from "../../lib/format.js";
import { openWorkflowOnCanvas } from "../../comfy.js";
import { ecoOf } from "./state.js";
import { modeOf, modeEcosystem } from "./modes/index.js";

const TONE = { installed: "success", download: "warning", unavailable: "danger" };

function fileLabel(f) {
  if (f.state === "installed") return "Installed";
  if (f.state === "unavailable") return "Can't download";
  return formatBytes(f.size);
}

export function buzzAccount(estimate) {
  const a = (estimate?.accounts || [])[0];
  return a?.account || "blue";
}

function costText(estimate, loading) {
  if (loading && !estimate) return "…";
  if (!estimate) return "—";
  if (estimate.buzz != null) return `${Math.round(estimate.buzz).toLocaleString()}`;
  if (estimate.per_second != null) return `${estimate.per_second}/s`;
  return "—";
}

export function Footer({ schema, form, setForm, target, setTarget, resolved, resolving, estimate, buzz, mode,
  onGenerate, busy, onReset, canvasCheck }) {
  const typeMode = modeOf(schema, form);
  const eco = typeMode ? (modeEcosystem(typeMode, form) || { label: typeMode.label }) : ecoOf(schema, form?.ecosystem);
  const canRun = resolved?.can_run || {};
  const why = canRun.why || {};
  const [opening, setOpening] = useState(false);
  const canvasMode = mode === "canvas";
  // A form problem (no prompt yet) isn't a reason the target is unavailable: it's shown once, above Generate.
  const formOnly = (resolved?.blockers || []).length > 0 && (resolved.blockers || []).every((b) => b.code === "form");
  const localOk = canvasMode ? true : canRun.local !== false || formOnly;
  const civOk = canvasMode ? canvasCheck?.data?.can_run !== false : canRun.civitai !== false || formOnly;

  const options = [
    { id: "local", label: "This machine", sub: "Free · uses your GPU", ok: localOk, why: why.local },
    { id: "civitai", label: "Civitai", sub: "Buzz · uses Civitai's GPUs", ok: civOk, why: why.civitai },
  ];

  const files = resolved?.files || [];
  const toDownload = files.filter((f) => f.state === "download");
  const blockers = (resolved?.blockers || []).filter((b) => b.code !== "form");
  const formProblems = (resolved?.blockers || []).filter((b) => b.code === "form");
  const warnings = resolved?.warnings || [];

  const openAsWorkflow = async () => {
    setOpening(true);
    try {
      const out = await postJson("/civicomfy/create/graph", { form });
      const name = `Create · ${typeMode ? `${typeMode.label} · ` : ""}${eco.label}`;
      const res = await openWorkflowOnCanvas(out.workflow || out.prompt, name, {
        confirmReplace: () => confirm({ title: "Replace the canvas?", message: "This ComfyUI opens workflows in place of the current one.", confirmLabel: "Replace" }),
      });
      if (res.opened) {
        const missing = (out.files || []).length;
        toast(missing ? `Opened "${res.name}". ${missing} file${missing > 1 ? "s" : ""} still to download: Generate here downloads them.`
          : `Opened "${res.name}" on the canvas.`, "success");
      }
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setOpening(false);
    }
  };

  // Generate button label and state
  let goLabel;
  if (canvasMode) goLabel = target === "local" ? "Run here" : "Run on Civitai";
  else if (target === "local") {
    goLabel = toDownload.length ? `Download ${toDownload.length} file${toDownload.length > 1 ? "s" : ""} & generate` : "Generate";
  } else goLabel = "Generate";
  const blocked = !canvasMode && (target === "local" ? !localOk : !civOk);
  const runnable = canvasMode || (target === "local" ? canRun.local : canRun.civitai);
  const insufficient = target === "civitai" && estimate?.data?.insufficient;
  // Modes: the ecosystem's quantity limit, and no QTY box when the form has no quantity.
  const qtyMax = (eco?.quantity?.[target] ?? eco?.limits?.quantity?.[target]) || (typeMode ? 1 : 4);
  const showQty = !canvasMode && (!typeMode || (form?.quantity != null && qtyMax > 1));
  const account = buzzAccount(estimate?.data);

  return html`<div class="cvc-foot">
    <div class="cvc-runon" role="radiogroup" aria-label="Run on">
      ${options.map((o) => html`<button type="button" role="radio" class="cvc-runopt" key=${o.id}
        aria-checked=${target === o.id ? "true" : "false"} data-off=${o.ok ? "false" : "true"}
        title=${!o.ok && o.why ? o.why : ""} onClick=${() => setTarget(o.id)}>
        <span class="cv-strong">${o.label}</span>
        <span>${o.ok ? o.sub : `Not available${o.id === "local" ? " here" : ""}`}</span></button>`)}
    </div>

    ${!canvasMode && target === "local" ? html`<div class="cvc-card cvc-before">
      <div class="cvc-row"><span class="cvc-lbl" style="flex:1">Before it runs here</span>
        ${resolving ? html`<${Spinner} />` : null}
        ${resolved?.disk_free != null ? html`<span class="cv-small cv-muted">${formatBytes(resolved.disk_free)} free</span>` : null}</div>
      ${!localOk && why.local && !formOnly ? html`<div class="cvc-row cvc-check" style="align-items:flex-start">
          <span class="cvc-dot cvc-dot--danger" style="margin-top:5px"></span>
          <span class="cv-grow">${why.local}</span>
          ${blockers.find((b) => b.switch_to === "civitai") && civOk ? html`<button type="button" class="cvc-lnk"
            onClick=${() => setTarget("civitai")}>Run on Civitai</button>` : null}
        </div>` : null}
      ${files.map((f) => html`<div class="cvc-row cvc-check" key=${`${f.folder}/${f.filename}`} title=${f.why || ""}>
        <span class=${`cvc-dot cvc-dot--${TONE[f.state] || "muted"}`}></span>
        <span class="cvc-ell">${f.name} <span class="cv-muted">→ ${f.folder}</span></span>
        <span class=${`cvc-state cvc-state--${TONE[f.state] || "muted"}`}>${fileLabel(f)}</span></div>`)}
      ${(resolved?.missing_nodes || []).map((m) => html`<div class="cvc-row cvc-check" key=${m.class}>
        <span class="cvc-dot cvc-dot--danger"></span>
        <span class="cvc-ell">${m.pack || m.class} <span class="cv-muted">→ node pack</span></span>
        <span class="cvc-state cvc-state--danger">Not installed</span></div>`)}
      ${!files.length && !resolving && localOk ? html`<span class="cvc-hint">Nothing to download.</span>` : null}
      ${warnings.map((w) => html`<div class="cvc-row cvc-check cv-muted" key=${w.message}>
        <${Icon} name="alert" size=${12} /><span class="cv-grow">${w.message}</span>
        ${w.switch_to === "civitai" && civOk ? html`<button type="button" class="cvc-lnk" onClick=${() => setTarget("civitai")}>Run on Civitai</button>` : null}</div>`)}
      <div class="cvc-sep"></div>
      <div class="cvc-row cv-small cv-muted">
        <span style="flex:1">${resolved?.gpu?.label || "Your GPU: unknown."}${toDownload.length
          ? ` Downloads ${formatBytes(resolved.download_bytes)} first.` : ""}</span>
        <button type="button" class="cvc-lnk" disabled=${opening || !resolved?.can_run?.local && !(resolved?.files || []).length}
          onClick=${openAsWorkflow}>${opening ? "Opening…" : "Open as workflow"}</button>
      </div>
    </div>` : null}

    ${target === "civitai" ? html`<div class="cv-col" style="gap:4px">
      <div class="cvc-row cv-small cv-muted">
        ${estimate?.data?.note ? html`<span class="cv-grow">${estimate.data.note}</span>`
          : estimate?.error ? html`<span class="cv-grow">Cost unknown: ${errorText(estimate.error)}</span>`
          : html`<span class="cv-grow">${canvasMode ? "Billed by ComfyUI runtime on Civitai." : "Nothing is downloaded."}</span>`}
        ${buzz ? html`<span>Balance <span class="cvc-buzz-blue">${(buzz.blue ?? 0).toLocaleString()}</span>
          ${buzz.yellow != null ? html` · <span class="cvc-buzz-yellow">${buzz.yellow.toLocaleString()}</span>` : null}</span>` : null}
      </div>
      ${insufficient ? html`<span class="cv-small" style="color:var(--cv-destructive)">Not enough Buzz for this run.
        <a class="cvc-lnk" href="https://civitai.com/purchase/buzz" target="_blank" rel="noopener">Get Buzz</a></span>`
        : html`<span class="cv-small cv-muted">${form?.mature ? "Mature on: Civitai charges yellow Buzz." : "Blue Buzz can't make mature images without a Civitai membership."}</span>`}
      ${!civOk && why.civitai ? html`<span class="cv-small" style="color:var(--cv-destructive)">${why.civitai}</span>` : null}
    </div>` : null}

    ${formProblems.length && !canvasMode ? html`<span class="cv-small" style="color:var(--cv-warning)">${formProblems[0].message}</span>` : null}

    <div class="cvc-go">
      ${showQty ? html`<label class="cvc-qty" title=${`1 to ${qtyMax}`}>
        <input type="number" min="1" max=${qtyMax} value=${form?.quantity || 1} aria-label="Quantity"
          onChange=${(e) => setForm({ quantity: Math.min(qtyMax, Math.max(1, Math.floor(Number(e.currentTarget.value) || 1))) })} />
        <span>QTY</span></label>` : null}
      <button type="button" class="cvc-gen" data-split="true"
        disabled=${busy || blocked || insufficient || !runnable}
        title=${blocked ? (target === "local" ? why.local : why.civitai) || "" : ""}
        onClick=${onGenerate}>${busy ? "Starting…" : goLabel}</button>
      ${target === "civitai" ? html`<button type="button" class="cvc-cost" aria-label="Cost" disabled=${busy}
        title=${estimate?.data?.accounts?.length ? estimate.data.accounts.map((a) => `${a.amount} ${a.account} Buzz`).join(", ") : `Cost in ${account} Buzz`}>
        <span aria-hidden="true">⚡</span> ${costText(estimate?.data, estimate?.loading)}</button>`
        : html`<button type="button" class="cvc-cost" aria-label="Cost" disabled=${busy} title="Runs on your GPU: free"
            onClick=${onGenerate}>Free</button>`}
      ${!canvasMode ? html`<button type="button" class="cvc-reset" aria-label="Reset settings" title="Reset settings" onClick=${onReset}>↺</button>` : null}
    </div>
  </div>`;
}
