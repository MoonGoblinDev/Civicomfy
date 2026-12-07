// The Create footer (session C): Run on Local / Civitai, "Before it runs here" with the GPU line and
// Open as workflow, the Civitai cost and balance, QTY, Generate and Reset.
import { html, useRef, useState } from "../../html.js";
import { Icon, Spinner, Popover, Menu, confirm, toast } from "../../components/index.js";
import { postJson, errorText } from "../../api.js";
import { formatBytes } from "../../lib/format.js";
import { openWorkflowOnCanvas } from "../../comfy.js";
import { ecoOf, noteRefused, isRefused } from "./state.js";
import { MenuTrigger } from "./Generator.js";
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

function costText(estimate) {
  if (estimate?.buzz != null) return Math.round(estimate.buzz).toLocaleString();
  if (estimate?.per_second != null) return `${estimate.per_second}/s`;
  return null;
}

// Buzz: a filled, rounded lightning bolt (the stroke icon set's zap looks thin on the blue button).
const BuzzIcon = () => html`<svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true" style="flex-shrink:0">
  <path fill="currentColor" d="M13.6 1.9c.5-.9-.6-1.7-1.3-1L3.4 11.6c-.6.7-.1 1.7.8 1.7h5.9l-1.7 8.8c-.2 1 1 1.6 1.7.8l9.9-11.6c.6-.7.1-1.7-.8-1.7h-5.6z"/></svg>`;

// Balance chips: each Buzz type in its own colour, what it pays for on hover.
const BUZZ_KINDS = [
  { id: "blue", tip: "Blue Buzz. It can't make mature images without a Civitai membership." },
  { id: "green", tip: "Green Buzz." },
  { id: "yellow", tip: "Yellow Buzz. Civitai charges it for mature images." },
];

function OutputOptions({ schema, form, setForm, target }) {
  const fmt = (schema.output_formats || []).find((f) => f.id === form.output_format) || { label: "PNG" };
  const pri = (schema.priorities || []).find((p) => p.id === form.priority) || { label: "Standard" };
  return html`<span class="cvc-row" style="gap:4px">
      <${MenuTrigger} label="Format" items=${(schema.output_formats || []).map((f) => ({ value: f.id, label: f.label,
        checked: f.id === form.output_format, hint: f.id === "png" ? "Keeps the prompt and workflow" : null }))}
        onSelect=${(v) => setForm({ output_format: v })}
        trigger=${(open, toggle) => html`<button type="button" class="cvc-pill" aria-haspopup="menu" aria-expanded=${open ? "true" : "false"}
          title=${target === "local" && form.output_format !== "png" ? schema.local_output_note || "" : ""}
          onClick=${toggle}><span>Format</span> ${fmt.label}</button>`} />
      <${MenuTrigger} label="Priority" items=${(schema.priorities || []).map((p) => ({ value: p.id, label: p.label,
        checked: p.id === form.priority, hint: target === "civitai" ? p.civitai_hint
          : (p.id === "high" ? "Here: runs before the rest of ComfyUI's queue" : p.civitai_fee ? `On Civitai: ${p.civitai_hint}` : null) }))}
        onSelect=${(v) => setForm({ priority: v })}
        trigger=${(open, toggle) => html`<button type="button" class="cvc-pill" aria-haspopup="menu" aria-expanded=${open ? "true" : "false"}
          onClick=${toggle}><span>Priority</span> ${pri.label}${target === "civitai" && pri.civitai_fee ? html` <span class="cv-tiny" style="color:var(--cv-warning)">+${pri.civitai_fee} Buzz</span>` : null}</button>`} />
      <${MenuTrigger} label="Mature" items=${[{ value: false, label: "Off", checked: !form.mature },
        { value: true, label: "On", checked: !!form.mature, hint: "On Civitai, mature images need yellow Buzz" }]}
        onSelect=${(v) => setForm({ mature: v })}
        trigger=${(open, toggle) => html`<button type="button" class="cvc-pill" aria-haspopup="menu" aria-expanded=${open ? "true" : "false"}
          onClick=${toggle}><span>Mature</span> ${form.mature ? "On" : "Off"}</button>`} />
  </span>`;
}

export function Footer({ schema, form, setForm, target, setTarget, resolved, resolving, estimate, buzz, mode,
  onGenerate, busy, onReset, canvasCheck }) {
  const typeMode = modeOf(schema, form);
  const eco = typeMode ? (modeEcosystem(typeMode, form) || { label: typeMode.label }) : ecoOf(schema, form?.ecosystem);
  const canRun = resolved?.can_run || {};
  const why = canRun.why || {};
  const [opening, setOpening] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const costRef = useRef(null);
  const canvasMode = mode === "canvas";
  // A form problem (no prompt yet) isn't a reason the target is unavailable: it's shown once, above Generate.
  const formOnly = (resolved?.blockers || []).length > 0 && (resolved.blockers || []).every((b) => b.code === "form");
  const localOk = canvasMode ? true : canRun.local !== false || formOnly;
  const civOk = canvasMode ? canvasCheck?.data?.can_run !== false : canRun.civitai !== false || formOnly;

  const options = [
    { id: "local", label: "Local", sub: "Runs on your GPU", ok: localOk, why: why.local },
    { id: "civitai", label: "Civitai", sub: "Runs on Civitai for Buzz", ok: civOk, why: why.civitai },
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
  // A resource Civitai's generator refuses: name it on its row, block Generate here, offer the two ways out.
  const refused = target === "civitai" && estimate?.data?.code === "resource_disabled" ? estimate.data.resource || "" : null;
  if (refused) noteRefused(refused);
  const refusedRes = refused != null ? (form?.resources || []).filter(isRefused) : [];
  const blocked = !canvasMode && (target === "local" ? !localOk : !civOk || refused != null);
  const runnable = canvasMode || (target === "local" ? canRun.local : canRun.civitai);
  const insufficient = target === "civitai" && estimate?.data?.insufficient;
  // Modes: the ecosystem's quantity limit, and no QTY box when the form has no quantity.
  const qtyMax = (eco?.quantity?.[target] ?? eco?.limits?.quantity?.[target]) || (typeMode ? 1 : 4);
  const showQty = !canvasMode && (!typeMode || (form?.quantity != null && qtyMax > 1));
  const account = buzzAccount(estimate?.data);
  // Format / Priority / Mature: the image form's output options (every result is saved to the output folder).
  const outputOpts = canvasMode || typeMode || !form ? null : html`<${OutputOptions} schema=${schema} form=${form}
    setForm=${setForm} target=${target} />`;

  return html`<div class="cvc-foot">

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
      ${refused != null ? html`<div class="cvc-refused cv-small">
          <span>${estimate.data.note} <span class="cv-muted">${estimate.data.fix || ""}</span></span>
          <span class="cvc-row" style="gap:6px;margin-top:6px">
            ${refusedRes.length ? html`<button type="button" class="cvc-lnk" onClick=${() => setForm({ resources:
              (form.resources || []).filter((r) => !isRefused(r)) })}>Remove ${refusedRes.length > 1 ? `${refusedRes.length} resources` : "it"}</button>` : null}
            ${localOk ? html`<button type="button" class="cvc-lnk" onClick=${() => setTarget("local")}>Run locally</button>` : null}
          </span></div>`
      : estimate?.data?.note ? html`<span class="cv-small cv-muted">${estimate.data.note}</span>`
        : estimate?.error ? html`<span class="cv-small cv-muted">Cost unknown: ${errorText(estimate.error)}</span>`
        : canvasMode ? html`<span class="cv-small cv-muted">Billed by ComfyUI runtime on Civitai.</span>` : null}
      ${insufficient ? html`<span class="cv-small" style="color:var(--cv-destructive)">Not enough Buzz for this run.
        <a class="cvc-lnk" href="https://civitai.com/purchase/buzz" target="_blank" rel="noopener">Get Buzz</a></span>` : null}
      ${!civOk && why.civitai ? html`<span class="cv-small" style="color:var(--cv-destructive)">${why.civitai}</span>` : null}
    </div>` : null}

    ${outputOpts || (target === "civitai" && buzz) ? html`<div class="cvc-row cvc-outopts">
      ${outputOpts}<span class="cv-grow"></span>
      ${target === "civitai" && buzz ? html`<span class="cvc-balance cv-small">${BUZZ_KINDS.filter((k) => k.id === "blue" || (k.id === "green" ? buzz.green > 0 : buzz[k.id] != null)).map((k) => html`
        <span key=${k.id} class=${`cvc-buzz-${k.id}`} title=${k.tip}><${BuzzIcon} />${(buzz[k.id] ?? 0).toLocaleString()}</span>`)}</span>` : null}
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
      <span ref=${costRef} style="display:inline-flex">
        <button type="button" class="cvc-cost" aria-haspopup="menu" aria-expanded=${menuOpen ? "true" : "false"}
          aria-label=${`Run on ${target === "civitai" ? "Civitai" : "Local"}. Change`} disabled=${busy}
          title=${target === "civitai" ? (estimate?.data?.accounts?.length ? estimate.data.accounts.map((a) => `${a.amount} ${a.account} Buzz`).join(", ") : `Cost in ${account} Buzz`) : "Runs on your GPU"}
          onClick=${() => setMenuOpen(!menuOpen)}>
          ${target === "civitai" ? html`<${BuzzIcon} />${costText(estimate?.data) ?? (estimate?.loading ? html`<${Spinner} size="sm" label="Pricing" />` : "Buzz")}` : html`<${Icon} name="cpu" size=${15} />Local`}
          <${Icon} name="chevron-down" size=${12} strokeWidth=${2.4} /></button>
        <${Popover} open=${menuOpen} anchor=${costRef.current} align="end" onClose=${() => setMenuOpen(false)} label="Run on" role="presentation">
          <${Menu} label="Run on" items=${options.map((o) => ({ value: o.id, label: o.label, checked: target === o.id,
              hint: o.ok ? o.sub : (o.why || "Not available here"), icon: o.id === "civitai" ? "zap" : "cpu" }))}
            onSelect=${(v) => { setMenuOpen(false); setTarget(v); }} />
        <//>
      </span>
      ${!canvasMode ? html`<button type="button" class="cvc-reset" aria-label="Reset settings" title="Reset settings" onClick=${onReset}><${Icon} name="history" size=${17} /></button>` : null}
    </div>
  </div>`;
}
