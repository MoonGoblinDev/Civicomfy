// Post to Civitai (session D). openPostDialog({files | jobId, modelVersionId?, title?}) -> Promise<{post_id, url,
// published} | null>. Used by Create (session C) and Gallery.
//
//   import { openPostDialog } from "../post/PostDialog.js";
//   openPostDialog({ jobId: job.id });                                    // a Create run (local or Civitai)
//   openPostDialog({ files: [{ filename, subfolder, type: "output" }] });  // files in ComfyUI's folders
//
// Flow: post/from_job (Civitai runs are saved with their workflow first) -> post/check (metadata, 1 MB workflow cap,
// 10 MB limit) -> post/resources (what Civitai will credit) -> post/create (upload_image + create_post, through the
// site MCP). "Posting as" comes from MCP whoami, which also catches accounts that aren't onboarded or are muted.
import { html, useState, useEffect, useRef, useMemo } from "../html.js";
import {
  Dialog, showDialog, Button, IconButton, Field, TextInput, TextArea, Checkbox, Callout, Spinner, Skeleton, Icon, toast,
  StatusDot, Popover,
} from "../components/index.js";
import { navigate } from "../store.js";
import { getJson, postJson, errorText } from "../api.js";
import { api } from "../comfy.js";
import { formatBytes, plural } from "../lib/format.js";

const MAX_FILES = 20;
const CSS = `
.cvp.cv-dialog { height: min(660px, calc(100vh - 48px)); display: flex; flex-direction: column; }
.cvp .cv-dialog-body { flex: 1; min-height: 0; padding: 0; flex-direction: row; gap: 0; overflow: hidden; border-top: 1px solid var(--cv-border); }
.cvp-left { width: 330px; flex-shrink: 0; border-right: 1px solid var(--cv-border); padding: 16px; display: flex; flex-direction: column; gap: 10px; overflow: auto; }
.cvp-right { flex: 1; min-width: 0; padding: 16px 18px; display: flex; flex-direction: column; gap: 12px; overflow: auto; }
.cvp-img { display: flex; gap: 10px; padding: 8px; border-radius: 10px; background: var(--cv-card); border: 1px solid color-mix(in srgb, var(--cv-border) 60%, transparent); position: relative; }
.cvp-img img, .cvp-img video { width: 84px; height: 108px; object-fit: cover; border-radius: 8px; flex-shrink: 0; background: var(--cv-muted); }
.cvp-audio { width: 84px; height: 108px; border-radius: 8px; flex-shrink: 0; background: var(--cv-muted); display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px; color: var(--cv-muted-fg); overflow: hidden; }
.cvp-audio audio { width: 80px; height: 28px; }
.cvp-pick video { width: 100%; height: 100%; object-fit: cover; display: block; }
.cvp-img-info { display: flex; flex-direction: column; gap: 3px; min-width: 0; flex: 1; }
.cvp-ok { font-size: 12px; font-weight: 600; color: var(--cv-success); }
.cvp-warn { font-size: 12px; font-weight: 600; color: var(--cv-warning); }
.cvp-bad { font-size: 12px; font-weight: 600; color: var(--cv-destructive); }
.cvp-remove { position: absolute; top: 4px; right: 4px; }
.cvp-add { height: 36px; border-radius: 8px; border: 1px dashed var(--cv-border); background: transparent; color: var(--cv-muted-fg); }
.cvp-add:hover { background: var(--cv-accent); color: var(--cv-fg); }
.cvp-tags { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.cvp-tag { height: 28px; display: inline-flex; align-items: center; gap: 4px; padding: 0 6px 0 10px; border-radius: 9999px; background: var(--cv-secondary); }
.cvp-tag button { background: none; border: 0; color: var(--cv-muted-fg); padding: 0 4px; cursor: pointer; }
.cvp-tag-input { height: 28px; width: 120px; border-radius: 9999px; border: 1px dashed var(--cv-border); background: transparent; padding: 0 10px; color: var(--cv-fg); }
.cvp-res { display: flex; align-items: center; gap: 8px; padding: 6px 10px; border-radius: 8px; border: 1px solid var(--cv-border); }
.cvp-picker { width: 460px; max-height: 420px; overflow: auto; padding: 10px; display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.cvp-pick { position: relative; border: 2px solid transparent; border-radius: 8px; padding: 0; background: var(--cv-muted); aspect-ratio: 1; overflow: hidden; cursor: pointer; }
.cvp-pick img { width: 100%; height: 100%; object-fit: cover; display: block; }
.cvp-pick[aria-pressed="true"] { border-color: var(--cv-primary); }
.cvp-pick-check { position: absolute; top: 4px; right: 4px; background: var(--cv-primary); color: var(--cv-on-primary, #fff); border-radius: 50%; width: 18px; height: 18px; display: flex; align-items: center; justify-content: center; }
.cvp-radio { display: flex; gap: 16px; }
.cvp-radio label { display: flex; align-items: center; gap: 6px; cursor: pointer; }
.cvp-radio input, .cvp input[type=checkbox] { accent-color: var(--cv-primary); }
.cvp-done { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 12px; padding: 32px; text-align: center; }
`;
let injected = false;
function ensureStyles() {
  if (injected || typeof document === "undefined") return;
  injected = true;
  const el = document.createElement("style");
  el.dataset.civicomfy = "session-d-post";
  el.textContent = CSS;
  document.head.appendChild(el);
}

const key = (f) => `${f.type || "output"}/${f.subfolder || ""}/${f.filename}`;
const VIDEO_RE = /\.(mp4|webm)$/i;
const AUDIO_RE = /\.(mp3|wav|flac|ogg)$/i;
const mediaKind = (f) => (VIDEO_RE.test(f.filename) ? "video" : AUDIO_RE.test(f.filename) ? "audio" : "image");

/** The small preview for a picked file: image, video (first frame, plays on hover) or an audio player. */
function Preview({ f }) {
  const kind = mediaKind(f);
  if (kind === "video") {
    return html`<video src=${viewUrl(f, false)} muted loop playsinline preload="metadata"
      onMouseEnter=${(e) => e.currentTarget.play?.().catch(() => {})} onMouseLeave=${(e) => e.currentTarget.pause?.()}></video>`;
  }
  if (kind === "audio") {
    return html`<div class="cvp-audio"><${Icon} name="play" size=${18} /><audio controls preload="none" src=${viewUrl(f, false)}></audio></div>`;
  }
  return html`<img src=${viewUrl(f)} alt="" loading="lazy" />`;
}

function viewUrl(f, preview = true) {
  const q = new URLSearchParams({ filename: f.filename, subfolder: f.subfolder || "", type: f.type || "output" });
  if (preview) q.set("preview", "webp;70");
  const path = `/view?${q.toString()}`;
  return typeof api?.apiURL === "function" ? api.apiURL(path) : `/api${path}`;
}

// ---------------------------------------------------------------------------------------------------------------
function ImageCard({ f, check, onRemove }) {
  let lines;
  if (!check) {
    lines = html`<${Skeleton} width="70%" height=${11} /><${Skeleton} width="50%" height=${11} />`;
  } else if (check.error) {
    lines = html`<span class="cvp-bad">${check.error}</span>${check.fix ? html`<span class="cv-tiny cv-muted">${check.fix}</span>` : null}`;
  } else {
    const warn = (code) => (check.warnings || []).find((w) => w.code === code);
    lines = html`
      ${check.kind && check.kind !== "image" ? html`<span class="cv-tiny cv-muted">${check.kind === "video" ? "Video" : "Audio"}${check.duration ? ` · ${check.duration} s` : ""}</span>` : null}
      ${check.has_prompt ? html`<span class="cvp-ok">✓ Prompt and settings</span>` : html`<span class="cvp-warn">No prompt or settings</span>`}
      ${check.has_workflow ? (check.workflow_too_big ? html`<span class="cvp-warn" title=${warn("workflow_too_big")?.message}>Workflow over 1 MB: posts without it</span>`
        : html`<span class="cvp-ok">✓ ComfyUI workflow</span>`) : check.has_prompt ? html`<span class="cv-tiny cv-muted">No UI workflow</span>` : null}
      ${warn("will_convert") ? html`<span class="cvp-warn" title=${warn("will_convert").message}>Over 10 MB: converts to JPEG</span>` : null}
      ${!check.ok ? html`<span class="cvp-bad">${(check.warnings || [])[0]?.message || "Civitai won't take this file"}</span>` : null}`;
  }
  const dims = check && check.width ? `${check.width} × ${check.height}` : null;
  return html`<div class="cvp-img">
    <${Preview} f=${f} />
    <div class="cvp-img-info">
      <span class="cv-mono cv-ellipsis" style="font-size:12px" title=${f.filename}>${f.filename}</span>
      <span class="cv-tiny cv-muted">${[dims, check?.size ? formatBytes(check.size) : null].filter(Boolean).join(" · ")}</span>
      ${lines}
    </div>
    <span class="cvp-remove"><${IconButton} icon="x" size="sm" label=${`Remove ${f.filename}`} onClick=${onRemove} /></span>
  </div>`;
}

function OutputPicker({ chosen, onAdd, onClose, anchor }) {
  const [list, setList] = useState(null);
  const [error, setError] = useState(null);
  const [sel, setSel] = useState(new Set());
  useEffect(() => {
    getJson("/civicomfy/post/outputs", { limit: 60 }).then((r) => setList(r.items || [])).catch(setError);
  }, []);
  const toggle = (f) => setSel((s) => {
    const n = new Set(s);
    if (n.has(key(f))) n.delete(key(f)); else n.add(key(f));
    return n;
  });
  const images = (list || []).filter((f) => !chosen.has(key(f)) && /\.(png|jpe?g|webp|gif|avif|mp4|webm|mp3|wav|flac|ogg)$/i.test(f.filename));
  return html`<${Popover} open anchor=${anchor} onClose=${onClose} label="Add from the output folder">
    ${error ? html`<div style="padding:12px;width:320px"><${Callout} tone="danger">${errorText(error)}<//></div>`
      : !list ? html`<div style="padding:24px;width:320px;display:flex;justify-content:center"><${Spinner} /></div>`
        : !images.length ? html`<div style="padding:16px;width:320px" class="cv-muted cv-small">No other images in ComfyUI's output folder.</div>`
          : html`<div class="cvp-picker" role="listbox" aria-multiselectable="true">
            ${images.map((f) => html`<button type="button" class="cvp-pick" key=${key(f)} aria-pressed=${sel.has(key(f)) ? "true" : "false"}
              title=${`${f.subfolder ? `${f.subfolder}/` : ""}${f.filename}`} onClick=${() => toggle(f)}>
              ${mediaKind(f) === "image" ? html`<img src=${viewUrl(f)} alt=${f.filename} loading="lazy" />`
                : mediaKind(f) === "video" ? html`<video src=${viewUrl(f, false)} muted preload="metadata"></video>`
                  : html`<span class="cvp-audio" style="width:100%;height:100%"><${Icon} name="play" size=${18} /><span class="cv-tiny cv-ellipsis" style="max-width:90%">${f.filename}</span></span>`}
              ${sel.has(key(f)) ? html`<span class="cvp-pick-check"><${Icon} name="check" size=${12} strokeWidth=${3} /></span>` : null}
            </button>`)}
          </div>`}
    <div class="cv-row" style="padding:8px 10px;border-top:1px solid var(--cv-border);gap:8px">
      <span class="cv-tiny cv-muted">${sel.size ? plural(sel.size, "image") + " picked" : "Pick images to add"}</span><span class="cv-spacer"></span>
      <${Button} size="sm" onClick=${onClose}>Cancel<//>
      <${Button} size="sm" variant="primary" disabled=${!sel.size}
        onClick=${() => { onAdd(images.filter((f) => sel.has(key(f)))); onClose(); }}>Add<//>
    </div>
  <//>`;
}

function TagEditor({ tags, setTags }) {
  const [draft, setDraft] = useState("");
  const add = () => {
    const t = draft.trim().replace(/^#/, "");
    if (t && !tags.some((x) => x.toLowerCase() === t.toLowerCase()) && tags.length < 20) setTags([...tags, t]);
    setDraft("");
  };
  return html`<div class="cvp-tags">
    ${tags.map((t) => html`<span class="cvp-tag" key=${t}>${t}<button type="button" aria-label=${`Remove tag ${t}`}
      onClick=${() => setTags(tags.filter((x) => x !== t))}>×</button></span>`)}
    <input class="cvp-tag-input" value=${draft} placeholder="+ Tag" aria-label="Add a tag" maxlength="50"
      onInput=${(e) => setDraft(e.currentTarget.value)}
      onKeyDown=${(e) => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(); } else if (e.key === "Backspace" && !draft && tags.length) setTags(tags.slice(0, -1)); }}
      onBlur=${add} />
  </div>`;
}

function whoFix(me) {
  if (!me) return null;
  if (me.code === "no_key") return html`<${Callout} tone="warning" title="Add your Civitai API key to post">
    Keys stay on the ComfyUI server. <button type="button" class="cvg-linkbtn" style="color:var(--cv-primary);background:none;border:0;padding:0"
      onClick=${() => navigate("accounts")}>Open Accounts</button><//>`;
  if (!me.can_post) return html`<${Callout} tone=${me.code === "unreachable" ? "warning" : "danger"} title=${me.message}>
    ${me.fix || ""} ${me.link ? html`<a href=${me.link} target="_blank" rel="noopener noreferrer">Open on Civitai</a>` : null}<//>`;
  return null;
}

// ---------------------------------------------------------------------------------------------------------------
function PostDialog({ close, files: initialFiles, jobId, index = null, modelVersionId, title: initialTitle }) {
  ensureStyles();
  const [files, setFiles] = useState(initialFiles || null);
  const [loadError, setLoadError] = useState(null);
  const [checks, setChecks] = useState({});
  const [resources, setResources] = useState(null);
  const [me, setMe] = useState(null);
  const [title, setTitle] = useState(initialTitle || "");
  const [detail, setDetail] = useState("");
  const [tags, setTags] = useState([]);
  const [includeWf, setIncludeWf] = useState(true);
  const [publish, setPublish] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [done, setDone] = useState(null);
  const [picker, setPicker] = useState(false);
  const addRef = useRef(null);

  useEffect(() => {
    getJson("/civicomfy/post/me").then(setMe).catch((e) => setMe({ can_post: false, code: e.code, message: errorText(e) }));
    if (jobId && !initialFiles) {
      postJson("/civicomfy/post/from_job", { job_id: jobId, index })
        .then((r) => setFiles((r.files || []).slice(0, MAX_FILES)))
        .catch((e) => { setLoadError(e); setFiles([]); });
    }
  }, []);

  const fileKeys = useMemo(() => (files || []).map(key).join("|"), [files]);
  useEffect(() => {
    if (!files || !files.length) return;
    const todo = files.filter((f) => !checks[key(f)]);
    if (todo.length) {
      postJson("/civicomfy/post/check", { files: todo }).then((r) => {
        const next = {};
        (r.files || []).forEach((c, i) => { next[key(todo[i])] = c; });
        setChecks((prev) => ({ ...prev, ...next }));
      }).catch((e) => {
        const next = {};
        todo.forEach((f) => { next[key(f)] = { ok: false, error: errorText(e) }; });
        setChecks((prev) => ({ ...prev, ...next }));
      });
    }
    setResources(null);
    postJson("/civicomfy/post/resources", { files }).then((r) => setResources(r.resources || []))
      .catch(() => setResources(false));
  }, [fileKeys]);

  const list = files || [];
  const checked = list.map((f) => checks[key(f)]);
  const allChecked = checked.every(Boolean);
  const bad = list.filter((f) => checks[key(f)] && (checks[key(f)].error || checks[key(f)].ok === false));
  const anyWorkflow = checked.some((c) => c?.has_workflow && !c.workflow_too_big);
  const anyTooBig = checked.some((c) => c?.workflow_too_big);
  const canPost = list.length > 0 && allChecked && !bad.length && me?.can_post && !busy;

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await postJson("/civicomfy/post/create", {
        title: title.trim() || null, detail: detail.trim() || null, tags, publish,
        model_version_id: modelVersionId || null, files: list, strip_workflow: !includeWf,
      });
      setDone(res);
      toast(res.published ? "Posted to Civitai" : "Saved as a draft on Civitai", "success",
        { action: { label: "Open", onClick: () => window.open(res.url, "_blank", "noopener") } });
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  const remove = (f) => setFiles(list.filter((x) => key(x) !== key(f)));
  const add = (more) => setFiles([...list, ...more].slice(0, MAX_FILES));
  const n = list.length;

  let footer;
  if (done) {
    footer = html`<span class="cv-spacer"></span><${Button} onClick=${() => close(done)}>Close<//>
      <${Button} variant="primary" href=${done.url} iconRight="external">${done.published ? "Open post on Civitai" : "Finish the draft on Civitai"}<//>`;
  } else {
    footer = html`
      <span class="cv-muted cv-small">${me === null ? html`<${Spinner} />` : me.can_post
        ? html`Posting as <span style="color:var(--cv-fg);font-weight:500">${me.username}</span>`
        : html`<${StatusDot} tone="danger">Can't post yet<//>`}</span>
      <span class="cv-spacer"></span>
      <${Button} onClick=${() => close(null)}>Cancel<//>
      <${Button} variant="primary" busy=${busy} disabled=${!canPost} onClick=${submit}>
        ${busy ? "Uploading…" : publish ? `Post ${plural(n, list.every((f) => mediaKind(f) === "image") ? "image" : "file")}` : `Save draft · ${plural(n, list.every((f) => mediaKind(f) === "image") ? "image" : "file")}`}<//>`;
  }

  const errorBox = error ? html`<${Callout} tone=${error.status === 409 ? "warning" : "danger"}
      title=${error.code === "remote_client" ? "Posting is off for other computers" : error.code === "not_onboarded" ? "Finish onboarding on Civitai first"
        : error.code === "muted" ? "Your Civitai account is muted" : error.code === "forbidden_scope" ? "This API key can't post"
          : error.code === "too_large" ? "An image is too large" : error.code === "rate_limited" ? "Civitai is busy" : "Couldn't post"}>
      ${errorText(error)} ${error.data?.link ? html`<a href=${error.data.link} target="_blank" rel="noopener noreferrer">Open on Civitai</a>` : null}
      ${error.code === "forbidden_scope" || error.code === "no_key" ? html` <button type="button" style="background:none;border:0;padding:0;color:var(--cv-primary)"
        onClick=${() => { close(null); navigate("accounts"); }}>Open Accounts</button>` : null}<//>` : null;

  return html`<${Dialog} open onClose=${() => !busy && close(done || null)} dismissable=${!busy} width=${900} class="cvp"
      title=${html`Post to Civitai <span class="cv-muted" style="font-weight:400;font-size:13px;margin-left:8px">${files ? plural(n, "image") : ""}</span>`}
      footer=${footer}>
    ${done ? html`<div class="cvp-done">
        <span class="cv-empty-icon" style="color:var(--cv-success)"><${Icon} name="check-circle" size=${28} /></span>
        <div class="cv-strong" style="font-size:16px">${done.published ? "Posted to Civitai" : "Saved as a draft"}</div>
        <div class="cv-muted" style="max-width:420px">${done.published
          ? "Civitai scans and rates each image now. Images rated above PG-13 appear on civitai.red only."
          : "Only you can see the draft. Publish it on Civitai when you're ready."}</div>
        ${(done.files || []).some((f) => f.converted) ? html`<div class="cv-tiny cv-muted">Converted to JPEG to fit the 10 MB limit:
          ${done.files.filter((f) => f.converted).map((f) => f.filename).join(", ")}</div>` : null}
      </div>`
      : html`
    <section class="cvp-left" aria-label="Images">
      ${files === null ? html`<${Skeleton} height=${124} radius=${10} /><${Skeleton} height=${124} radius=${10} />`
        : loadError ? html`<${Callout} tone="danger" title="Couldn't get this run's images">${errorText(loadError)}<//>`
          : !n ? html`<div class="cv-muted cv-small">Add images from ComfyUI's output folder.</div>` : null}
      ${list.map((f) => html`<${ImageCard} key=${key(f)} f=${f} check=${checks[key(f)]} onRemove=${() => remove(f)} />`)}
      ${n < MAX_FILES ? html`<button type="button" class="cvp-add" ref=${addRef} onClick=${() => setPicker(true)}>+ Add from ComfyUI's output folder</button>` : null}
      ${picker ? html`<${OutputPicker} anchor=${addRef.current} chosen=${new Set(list.map(key))} onAdd=${add} onClose=${() => setPicker(false)} />` : null}
    </section>
    <section class="cvp-right" aria-label="Post details">
      ${whoFix(me)}
      ${errorBox}
      ${bad.length ? html`<${Callout} tone="warning">Remove ${plural(bad.length, "image")} Civitai won't take before posting.<//>` : null}
      <${Field} label="Title"><${TextInput} value=${title} onChange=${setTitle} maxlength="255" placeholder="Optional" /><//>
      <${Field} label="Description (optional)"><${TextArea} rows=${3} value=${detail} onChange=${setDetail}
        placeholder="Anything people should know, in Markdown" /><//>
      <div class="cv-col" style="gap:6px"><span class="cv-label">Tags</span><${TagEditor} tags=${tags} setTags=${setTags} /></div>
      <div class="cv-col" style="gap:6px">
        <span class="cv-label">Resources Civitai will credit</span>
        ${resources === null ? html`<div class="cv-row cv-small cv-muted" style="gap:8px"><${Spinner} />Matching models by hash…</div>`
          : resources === false ? html`<span class="cv-small cv-muted">Couldn't check. Civitai still reads the prompt from each image.</span>`
            : !resources.length ? html`<span class="cv-small cv-muted">${checked.some((c) => c?.has_prompt)
              ? "No models found in these images' graphs." : "No ComfyUI graph in these images, so Civitai can't credit models automatically."}</span>`
              : resources.map((r) => html`<div class="cvp-res" key=${r.file}>
                  <span class=${`cv-dot cv-dot--${r.version_id ? "success" : "muted"}`}></span>
                  <span class="cv-grow cv-ellipsis" title=${r.file}>${r.name}</span>
                  <span class="cv-tiny cv-muted">${r.how}</span></div>`)}
      </div>
      <${Checkbox} checked=${includeWf && anyWorkflow} disabled=${!anyWorkflow} onChange=${setIncludeWf}
        label=${anyWorkflow ? "Include the ComfyUI workflow, so others can open it" : anyTooBig
          ? "Workflow is over Civitai's 1 MB limit: posting with the prompt only" : "No ComfyUI workflow in these images"} />
      <div class="cvp-radio" role="radiogroup" aria-label="When">
        <label><input type="radio" name="cvp-when" checked=${publish} onChange=${() => setPublish(true)} />Publish now</label>
        <label><input type="radio" name="cvp-when" checked=${!publish} onChange=${() => setPublish(false)} />Save as draft</label>
      </div>
      <p class="cv-tiny cv-muted" style="margin:0;line-height:1.5">Civitai scans and rates every image after upload. Images rated above PG-13 appear on civitai.red only.</p>
    </section>`}
  <//>`;
}

/**
 * Open the Post dialog. opts: {files?: [{filename, subfolder, type}], jobId?: string, index?: number (one output of
 * the job), modelVersionId?: number,
 * title?: string}. Resolves with {post_id, url, published} after a post, or null when cancelled.
 */
export function openPostDialog(opts = {}) {
  const files = Array.isArray(opts.files) ? opts.files.filter((f) => f && f.filename).slice(0, MAX_FILES) : null;
  const index = Number.isInteger(opts.index) ? opts.index : null;
  return showDialog((close) => html`<${PostDialog} close=${close} files=${files} jobId=${opts.jobId || null} index=${index}
    modelVersionId=${opts.modelVersionId || null} title=${opts.title || ""} />`);
}

export default openPostDialog;
