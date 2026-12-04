// The Create results (session C): Queue and My generations, with per-batch and per-image actions:
// To canvas, Save, Post (session D's dialog), Upscale (on Civitai, when D offers it), Reuse settings, Retry, Delete.
import { html, useState, useEffect, useRef } from "../../html.js";
import { EmptyState, ProgressBar, Button, Icon, toast, confirm, showDialog, Spinner, Callout } from "../../components/index.js";
import { postJson, fetchJson, getJson, errorText } from "../../api.js";
import { navigate } from "../../store.js";
import { app } from "../../comfy.js";
import { timeAgo } from "../../lib/format.js";
import { TERMINAL, outputUrl, localRef, loadImageValue, upsertJob, removeJob, ecoOf } from "./state.js";
import { MenuTrigger } from "./Generator.js";
import { kindRenderer } from "./modes/index.js";

const STATE = {
  queued: { label: "Queued", tone: "muted" },
  downloading: { label: "Downloading", tone: "primary" },
  generating: { label: "Generating", tone: "primary" },
  done: { label: "Done", tone: "success" },
  failed: { label: "Failed", tone: "destructive" },
  cancelled: { label: "Cancelled", tone: "muted" },
};
const COLOR = { muted: "var(--cv-muted-fg)", primary: "var(--cv-primary)", success: "var(--cv-success)",
  destructive: "var(--cv-destructive)" };
const OPS = { createImage: "Text to image", createVariant: "Variation", editImage: "Edit" };

const KIND_WORD = { image: "image", video: "video", audio: "audio clip", "3d": "3D model" };

/** One result, drawn by its kind: a mode's renderer when it registered one, else image / video / audio / a 3D tile. */
function Media({ job, index, size = "thumb" }) {
  const o = job.outputs[index] || {};
  const kind = o.kind || "image";
  const url = outputUrl(job, index, { preview: size === "thumb" && kind === "image" });
  const Custom = kindRenderer(kind);
  if (Custom) return html`<${Custom} job=${job} index=${index} output=${o} url=${url} size=${size} />`;
  if (kind === "video") {
    return size === "thumb"
      ? html`<video class="cvc-media" src=${url} muted loop playsinline preload="metadata"
          onMouseEnter=${(e) => e.currentTarget.play?.().catch(() => {})} onMouseLeave=${(e) => e.currentTarget.pause?.()}></video>`
      : html`<video class="cvc-lightbox" src=${url} controls autoplay loop playsinline></video>`;
  }
  if (kind === "audio") {
    return html`<div class=${size === "thumb" ? "cvc-audio" : "cvc-audio cvc-audio--full"}>
      <${Icon} name="play" size=${size === "thumb" ? 18 : 28} /><span class="cv-small cv-ellipsis">${o.filename}</span>
      <audio src=${url} controls preload="metadata" onClick=${(e) => e.stopPropagation()}></audio></div>`;
  }
  if (kind === "3d") {
    return html`<div class=${size === "thumb" ? "cvc-3d" : "cvc-3d cvc-3d--full"}>
      <${Icon} name="box" size=${size === "thumb" ? 22 : 36} /><span class="cv-small">${(o.format || "glb").toUpperCase()} 3D model</span>
      ${size !== "thumb" ? html`<a class="cvc-lnk" href=${url} download=${o.filename}>Download ${o.filename}</a>` : null}</div>`;
  }
  return size === "thumb"
    ? html`<img src=${url} alt="" loading="lazy" onError=${(e) => { e.currentTarget.closest(".cvc-img")?.classList.add("cvc-img--broken"); }} />`
    : html`<img class="cvc-lightbox" src=${url} alt=${o.filename || "Result"} />`;
}

let postDialog;
async function openPost(arg) {
  try {
    postDialog = postDialog || (await import("../../post/PostDialog.js")).openPostDialog;
    postDialog(arg);
  } catch (e) {
    toast("Posting to Civitai isn't available in this build.", "warning");
  }
}

function meta(job, schema) {
  const f = job.form || {};
  const n = (job.outputs || []).length;
  const size = n && job.outputs[0].width ? `${job.outputs[0].width}×${job.outputs[0].height}`
    : f.width && f.height ? `${f.width}×${f.height}` : null;
  if (job.state === "done") {
    const parts = [];
    if (job.target === "local") parts.push("Free");
    if (f.mode === "upscale") parts.push(`Upscale ${f.upscaler?.scale || 4}×`);
    else if (f.operation && f.operation !== "createImage") parts.push(OPS[f.operation]);
    const counts = {};
    for (const o of job.outputs || []) counts[o.kind || "image"] = (counts[o.kind || "image"] || 0) + 1;
    for (const [k, c] of Object.entries(counts)) parts.push(`${c} ${KIND_WORD[k] || k}${c === 1 ? "" : "s"}`);
    if (!n) parts.push("0 images");
    if (size) parts.push(size);
    const eco = f.ecosystem ? ecoOf(schema, f.ecosystem) : null;
    if (eco) parts.push(eco.label);
    if (job.cost?.buzz != null) parts.push(`${job.cost.buzz} ${job.cost.account || ""} Buzz`.replace("  ", " "));
    return parts.join(" · ");
  }
  if (job.state === "failed") return job.error?.message || "Failed";
  if (job.state === "cancelled") return "Cancelled";
  return job.progress?.label || (job.state === "queued" ? "Waiting to start" : "");
}

function progressValue(job) {
  const p = job.progress || {};
  if (job.state === "downloading" && p.bytes_total) return Math.min(1, (p.bytes_done || 0) / p.bytes_total);
  if (p.total) return Math.min(1, (p.done || 0) / p.total);
  return null;
}

/** Make sure an output exists as a ComfyUI file (Civitai outputs get saved first). -> file ref */
async function ensureLocal(job, index) {
  const ref = localRef(job, index);
  if (ref) return ref;
  const res = await postJson(`/civicomfy/create/jobs/${job.id}/save`, { index });
  return res.saved[0];
}

async function toCanvas(job, indexes) {
  try {
    const refs = [];
    for (const i of indexes) refs.push(await ensureLocal(job, i));
    const LG = window.LiteGraph || globalThis.LiteGraph;
    const graph = app.canvas?.graph || app.graph;
    if (!LG || !graph) throw new Error("The canvas isn't ready.");
    const [cx, cy] = app.canvas?.canvas_mouse || app.canvas?.graph_mouse || [100, 100];
    refs.forEach((ref, k) => {
      const node = LG.createNode("LoadImage");
      node.pos = [cx + k * 30, cy + k * 30];
      graph.add(node);
      const w = (node.widgets || []).find((x) => x.name === "image");
      if (w) {
        w.value = loadImageValue(ref);
        w.callback?.(w.value);
      }
    });
    app.canvas?.setDirty?.(true, true);
    toast(`Added ${refs.length} Load Image node${refs.length > 1 ? "s" : ""} to the canvas.`, "success");
  } catch (e) {
    toast(errorText(e), "error");
  }
}

async function save(job, index = null) {
  try {
    const res = await postJson(`/civicomfy/create/jobs/${job.id}/save`, index == null ? {} : { index });
    const n = res.saved?.length || 0;
    const existing = (res.saved || []).filter((x) => x.existing).length;
    toast(existing === n && n ? `Already in ${res.saved[0].subfolder ? `output/${res.saved[0].subfolder}` : "the output folder"}.`
      : `Saved ${n} image${n === 1 ? "" : "s"} to ${res.folder || "output/Civicomfy"}.`, "success");
  } catch (e) {
    toast(errorText(e), "error");
  }
}

/** POST create/upscale; asks before spending over the limit, and offers "here" when Civitai can't. */
async function upscale(job, index = null, { confirmed = false, target = null } = {}) {
  try {
    const body = { job_id: job.source_job_id || job.id, confirm: confirmed };
    if (index != null) body.index = index;
    if (target) body.target = target;
    const { job: j } = await postJson("/civicomfy/create/upscale", body);
    upsertJob(j);
    if (j.state === "failed") toast(j.error?.message || "The upscale didn't start.", "error", j.error?.fix ? { detail: j.error.fix } : {});
    else toast(j.target === "local" ? "Upscaling 4× on this machine." : "Upscaling 4× on Civitai.", "success");
  } catch (e) {
    if (e.status === 409 && e.data?.needs_confirm && !confirmed) {
      if (await confirm({ title: "Spend Buzz on the upscale?", message: e.message, confirmLabel: "Upscale" })) {
        upscale(job, index, { confirmed: true, target });
      }
      return;
    }
    const here = e.data?.switch_to === "local";
    toast(errorText(e), "error", here ? { action: { label: "Upscale here", onClick: () => upscale(job, index, { target: "local" }) } } : {});
  }
}

function Lightbox({ job, index, close, onReuse }) {
  const o = job.outputs[index];
  if (job.remote_only) {
    return html`<div class="cv-col" style="gap:12px"><img class="cvc-lightbox" src=${outputUrl(job, index)} alt="Result" />
      <span class="cv-small cv-muted">Made on Civitai outside this ComfyUI. Open it on civitai.com to save or post it.</span></div>`;
  }
  const isImage = (o.kind || "image") === "image";
  return html`<div class="cv-col" style="gap:12px">
    <${Media} job=${job} index=${index} size="full" />
    <div class="cvc-acts">
      ${isImage ? html`<button type="button" class="cvc-act" onClick=${() => { close(); toCanvas(job, [index]); }}>To canvas</button>` : null}
      <button type="button" class="cvc-act" onClick=${() => save(job, index)}>Save</button>
      <button type="button" class="cvc-act" onClick=${() => { close(); openPost({ jobId: job.id, index }); }}>Post</button>
      ${job.form?.mode !== "upscale" && isImage ? html`<button type="button" class="cvc-act" onClick=${() => { close(); upscale(job, index); }}>Upscale</button>` : null}
      ${job.form?.mode !== "upscale" ? html`<button type="button" class="cvc-act" onClick=${() => { close(); onReuse(job); }}>Reuse settings</button>` : null}
      <span class="cv-grow"></span>
      <span class="cv-small cv-muted">${o.width ? `${o.width}×${o.height} · ` : ""}seed ${job.form?.seed ?? "?"}</span>
    </div>
  </div>`;
}

/** ComfyUI's log for a canvas run on Civitai (session D's trace route), polled while it runs. */
function TraceLog({ job }) {
  const [text, setText] = useState("");
  const [note, setNote] = useState("Waiting for the log…");
  const ref = useRef(null);
  useEffect(() => {
    let offset = 0;
    let gone = false;
    let timer = null;
    const tick = async () => {
      try {
        const d = await getJson(`/civicomfy/create/remote/trace/${job.id}`, { offset });
        if (gone) return;
        if (d.available) {
          offset = d.offset || offset;
          if (d.text) setText((t) => (t + d.text).slice(-40000));
          setNote(null);
        }
      } catch (e) {
        if (!gone) setNote(errorText(e));
      }
      if (!gone && !TERMINAL.includes(job.state)) timer = setTimeout(tick, 3000);
    };
    tick();
    return () => { gone = true; clearTimeout(timer); };
  }, [job.id, job.state]);
  useEffect(() => { if (ref.current) ref.current.scrollTop = ref.current.scrollHeight; }, [text]);
  return html`<pre class="cvc-log" ref=${ref} aria-label="ComfyUI log">${text || note || ""}</pre>`;
}

function Batch({ job, schema, onReuse, onRetry }) {
  const st = STATE[job.state] || STATE.queued;
  const running = !TERMINAL.includes(job.state);
  const outs = job.outputs || [];
  const qty = Number(job.form?.quantity || 1);
  const [busy, setBusy] = useState(false);
  const isCanvas = job.form?.mode === "canvas";
  const isUpscale = job.form?.mode === "upscale";
  const [showLog, setShowLog] = useState(isCanvas && job.target === "civitai" && job.form?.trace !== false && !TERMINAL.includes(job.state));
  const remoteOnly = !!job.remote_only;
  const showSlots = running && job.state === "generating" && outs.length < qty;

  const cancel = async () => {
    setBusy(true);
    try {
      const { job: j } = await postJson(`/civicomfy/create/jobs/${job.id}/cancel`);
      upsertJob(j);
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setBusy(false);
    }
  };
  const del = async () => {
    let files = false;
    if (job.target === "local" && outs.length) {
      const choice = await showDialog((close) => html`<div class="cv-col" style="gap:12px">
        <p class="cv-prose" style="margin:0">Remove this batch from the queue. Its ${outs.length} image${outs.length > 1 ? "s" : ""}
          ${job.form?.save_to_output === false ? "are temporary previews." : "are in ComfyUI's output folder."}</p>
        <div class="cv-row" style="justify-content:flex-end;gap:8px">
          <${Button} onClick=${() => close(null)}>Cancel<//>
          <${Button} onClick=${() => close("keep")}>Remove, keep files<//>
          <${Button} variant="danger" onClick=${() => close("files")}>Delete the files too<//>
        </div></div>`, { title: "Delete this batch?", width: 460 });
      if (!choice) return;
      files = choice === "files";
    } else if (!(await confirm({ title: "Delete this batch?", message: job.target === "civitai"
      ? "It's removed here and from your generations on Civitai." : "It's removed from the queue.", confirmLabel: "Delete", danger: true }))) {
      return;
    }
    try {
      await fetchJson(`/civicomfy/create/jobs/${job.id}`, { method: "DELETE", query: files ? { files: 1 } : undefined });
      removeJob(job.id);
    } catch (e) {
      toast(errorText(e), "error");
    }
  };
  const open = (i) => showDialog((close) => html`<${Lightbox} job=${job} index=${i} close=${close} onReuse=${onReuse} />`,
    { title: `${(KIND_WORD[outs[i]?.kind || "image"] || "result").replace(/^./, (c) => c.toUpperCase())} ${i + 1} of ${outs.length}`, width: 880 });

  const actions = [];
  if (remoteOnly) {
    // Made on civitai.com (or by an earlier Civicomfy): view only.
  } else if (running) {
    actions.push(html`<button type="button" class="cvc-act" disabled=${busy} onClick=${cancel}>Cancel</button>`);
    if (job.state === "downloading") actions.push(html`<button type="button" class="cvc-act" onClick=${() => navigate("downloads")}>Show in Downloads</button>`);
  } else if (job.state === "done" && outs.length) {
    const imageIdx = outs.map((o, i) => ((o.kind || "image") === "image" ? i : -1)).filter((i) => i >= 0);
    if (imageIdx.length) actions.push(html`<button type="button" class="cvc-act" onClick=${() => toCanvas(job, imageIdx)}>To canvas</button>`);
    actions.push(html`<button type="button" class="cvc-act" onClick=${() => save(job)}>Save all</button>`);
    actions.push(html`<button type="button" class="cvc-act" onClick=${() => openPost({ jobId: job.id })}>Post</button>`);
    if (!isUpscale && imageIdx.length === outs.length) actions.push(html`<button type="button" class="cvc-act" onClick=${() => upscale(job)}>Upscale</button>`);
    if (!isUpscale) actions.push(html`<button type="button" class="cvc-act" onClick=${() => onReuse(job)}>Reuse settings</button>`);
    actions.push(html`<button type="button" class="cvc-act cvc-act--danger" onClick=${del}>Delete</button>`);
  } else {
    actions.push(html`<button type="button" class="cvc-act" onClick=${() => (isUpscale
      ? upscale({ id: job.form.source_job }, job.form.source_indexes?.length === 1 ? job.form.source_indexes[0] : null, { target: job.target })
      : onRetry(job))}>Retry</button>`);
    if (!isUpscale) actions.push(html`<button type="button" class="cvc-act" onClick=${() => onReuse(job)}>Reuse settings</button>`);
    actions.push(html`<button type="button" class="cvc-act cvc-act--danger" onClick=${del}>Delete</button>`);
  }
  if (isCanvas && job.target === "civitai" && !remoteOnly) {
    actions.push(html`<button type="button" class="cvc-act" aria-pressed=${showLog ? "true" : "false"}
      onClick=${() => setShowLog(!showLog)}>${showLog ? "Hide log" : "Show log"}</button>`);
  }
  if (isCanvas || remoteOnly) {
    // Reuse settings doesn't apply to canvas runs or to runs made elsewhere.
    const i = actions.findIndex((a) => String(a?.props?.children || "").includes("Reuse"));
    if (i >= 0) actions.splice(i, 1);
  }

  return html`<article class="cvc-batch" aria-label=${`${st.label}: ${job.form?.prompt || ""}`}>
    <div class="cvc-row cvc-batch-head">
      <span class="cvc-dot" style=${`width:8px;height:8px;background:${COLOR[st.tone]}`}></span>
      <span class="cvc-batch-state" style=${`color:${COLOR[st.tone]}`}>${st.label}</span>
      <span class="cv-small cv-muted cvc-ell" title=${meta(job, schema)}>${meta(job, schema)}</span>
      <span class="cvc-where">${job.target === "local" ? "This machine" : "Civitai"}</span>
      <span class="cv-small cv-muted" style="white-space:nowrap">${timeAgo(job.created_at)}</span>
    </div>
    <span class="cv-muted cv-ellipsis" title=${job.form?.prompt}>${isUpscale ? `Upscale ${job.form?.upscaler?.scale || 4}× (${job.form?.upscaler?.name || "upscaler"})${job.form?.prompt ? ` · ${job.form.prompt}` : ""}`
      : isCanvas ? `Canvas workflow: ${job.form?.name || "workflow"}`
      : (typeof job.form?.prompt === "string" && job.form.prompt) || "(no prompt)"}</span>
    ${running ? html`<${ProgressBar} value=${progressValue(job)} thin label=${job.progress?.label || st.label} />` : null}
    ${job.state === "failed" && job.error?.fix ? html`<span class="cvc-err"><b>Fix:</b> ${job.error.fix}</span>` : null}
    ${job.state === "failed" && job.error?.details?.length ? html`<span class="cvc-err">${job.error.details.join(" · ")}</span>` : null}
    ${outs.length || showSlots ? html`<div class="cvc-imgs">
      ${outs.map((o, i) => o.available === false || o.blocked ? html`<div class="cvc-img cvc-img--ph cvc-img--note" key=${o.filename || o.url || i}>
          <span>${o.blocked ? "Blocked by Civitai" : "Civitai didn't release this image"}</span></div>`
        : html`<div class=${`cvc-img cvc-img--${o.kind || "image"}`} key=${o.filename || o.url || i}>
        ${(o.kind || "image") === "audio" ? html`<${Media} job=${job} index=${i} />`
          : html`<button type="button" style="all:unset;display:block;width:100%;height:100%;cursor:zoom-in"
          aria-label=${`Open ${KIND_WORD[o.kind || "image"] || "result"} ${i + 1}`} onClick=${() => open(i)}><${Media} job=${job} index=${i} /></button>`}
        ${job.state === "done" && !remoteOnly ? html`<span class="cvc-img-acts">
          ${(o.kind || "image") === "image" ? html`<button type="button" class="cvc-img-act" onClick=${() => toCanvas(job, [i])}>To canvas</button>` : null}
          <button type="button" class="cvc-img-act" onClick=${() => save(job, i)}>Save</button>
          <button type="button" class="cvc-img-act" onClick=${() => openPost({ jobId: job.id, index: i })}>Post</button>
        </span>` : null}
      </div>`)}
      ${showSlots ? Array.from({ length: Math.min(4, qty - outs.length) }, (_, i) => html`<div class="cvc-img cvc-img--ph" key=${`ph${i}`}></div>`) : null}
    </div>` : null}
    ${showLog ? html`<${TraceLog} job=${job} />` : null}
    ${actions.length ? html`<div class="cvc-acts">${actions}</div>` : null}
  </article>`;
}

/** Civitai runs for My generations (session D's route), shaped like jobs; made on civitai.com included. */
function useRemoteGenerations(enabled) {
  const [state, setState] = useState({ items: null, error: null });
  useEffect(() => {
    if (!enabled) return;
    let gone = false;
    getJson("/civicomfy/create/remote/generations", { take: 30 }).then((d) => {
      if (gone) return;
      const items = (d.items || []).filter((w) => w.status === "succeeded" && (w.outputs || []).length).map((w) => ({
        id: `wf:${w.id}`, remote_id: w.id, remote_only: true, target: "civitai", state: "done",
        created_at: (Date.parse(w.created_at) || 0) / 1000,
        form: { prompt: w.prompt || "", width: w.input?.width, height: w.input?.height, quantity: (w.outputs || []).length,
          ...(String(w.type || "").toLowerCase().includes("comfy") ? { mode: "canvas", name: "ComfyUI workflow" } : {}) },
        outputs: (w.outputs || []).map((o) => ({ kind: o.kind || "image", url: o.url || null, thumb: o.thumb || null,
          width: o.width, height: o.height, available: o.available !== false && !!o.url, blocked: o.blocked || null })),
        cost: w.cost ? { buzz: w.cost.buzz, account: w.cost.account } : null,
      }));
      setState({ items, error: null });
    }).catch((error) => { if (!gone) setState({ items: [], error }); });
    return () => { gone = true; };
  }, [enabled]);
  return state;
}

export function Results({ schema, jobs, jobsError, onReuse, onRetry }) {
  const [tab, setTab] = useState("queue");
  const [order, setOrder] = useState("newest");
  const [where, setWhere] = useState("all");

  const remote = useRemoteGenerations(tab === "mine");
  let list = (jobs || []).slice();
  if (tab === "mine") {
    list = list.filter((j) => j.state === "done" && (j.outputs || []).length);
    const known = new Set((jobs || []).map((j) => j.remote_id).filter(Boolean));
    list = list.concat((remote.items || []).filter((r) => !known.has(r.remote_id)))
      .sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
  }
  if (where !== "all") list = list.filter((j) => j.target === where);
  if (order === "oldest") list.reverse();
  const running = (jobs || []).filter((j) => !TERMINAL.includes(j.state)).length;

  return html`<main class="cvc-main" aria-label="Results">
    <header class="cvc-mainhead">
      <div class="cvc-seg" role="tablist" aria-label="Results" style="flex:0 0 auto">
        <button type="button" role="tab" aria-selected=${tab === "queue" ? "true" : "false"} style="padding:0 12px"
          onClick=${() => setTab("queue")}>Queue${running ? ` · ${running}` : ""}</button>
        <button type="button" role="tab" aria-selected=${tab === "mine" ? "true" : "false"} style="padding:0 12px"
          onClick=${() => setTab("mine")}>My generations</button>
      </div>
      <span class="cv-grow"></span>
      <${MenuTrigger} label="Order" align="end" items=${[{ value: "newest", label: "Newest", checked: order === "newest" },
        { value: "oldest", label: "Oldest", checked: order === "oldest" }]} onSelect=${setOrder}
        trigger=${(o, toggle) => html`<button type="button" class="cvc-pill" aria-haspopup="menu" aria-expanded=${o ? "true" : "false"}
          onClick=${toggle}>${order === "newest" ? "Newest" : "Oldest"} ▾</button>`} />
      <${MenuTrigger} label="Filters" align="end" items=${[{ value: "all", label: "Everywhere", checked: where === "all" },
        { value: "local", label: "This machine", checked: where === "local" }, { value: "civitai", label: "Civitai", checked: where === "civitai" }]}
        onSelect=${setWhere} trigger=${(o, toggle) => html`<button type="button" class="cvc-pill" aria-haspopup="menu"
          aria-expanded=${o ? "true" : "false"} onClick=${toggle}>${where === "all" ? "Filters" : where === "local" ? "This machine" : "Civitai"} ▾</button>`} />
    </header>
    <div class="cvc-results">
      ${jobsError ? html`<${Callout} tone="danger" title="Couldn't load the queue">${errorText(jobsError)}<//>` : null}
      ${jobs === null && !jobsError ? html`<div class="cv-row" style="justify-content:center;padding:40px"><${Spinner} size="lg" /></div>` : null}
      ${tab === "mine" && remote.error && !remote.error.routeMissing ? html`<span class="cvc-hint">Civitai runs made elsewhere aren't listed: ${errorText(remote.error)}</span>` : null}
      ${jobs && !list.length ? html`<${EmptyState} icon=${tab === "queue" ? "sparkles" : "image"}
          title=${tab === "queue" ? "Nothing generated yet" : "No finished images yet"}
          text=${tab === "queue" ? "Write a prompt and press Generate. Runs on this machine are free; missing models download first."
            : "Finished batches from this machine and Civitai show up here."} />` : null}
      ${list.map((j) => html`<${Batch} key=${j.id} job=${j} schema=${schema} onReuse=${onReuse} onRetry=${onRetry} />`)}
    </div>
  </main>`;
}
