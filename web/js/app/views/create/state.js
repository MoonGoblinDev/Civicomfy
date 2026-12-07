// Create view state (session C): schema, the form, resolve / estimate, and the job queue.
// The form lives in store.create.form (and in this browser's UI memory), so it survives switching views.
import { useEffect, useRef, useState, useCallback } from "../../html.js";
import { store, useStore, setUi } from "../../store.js";
import { getJson, postJson, ApiError, routeAvailable } from "../../api.js";
import { useComfyEvent, onReconnect } from "../../events.js";
import { api } from "../../comfy.js";

export const TERMINAL = ["done", "failed", "cancelled"];

export function slice() {
  return store.get().create || {};
}

export function setCreate(patch) {
  store.set((s) => ({ create: { ...(s.create || {}), ...(typeof patch === "function" ? patch(s.create || {}) : patch) } }));
}

// ---------------------------------------------------------------------------------------------- schema

let schemaPromise = null;
export function loadSchema() {
  if (!schemaPromise) {
    schemaPromise = getJson("/civicomfy/create/schema").then((s) => {
      setCreate({ schema: s, schemaError: null });
      return s;
    }).catch((e) => {
      schemaPromise = null;
      setCreate({ schemaError: e });
      throw e;
    });
  }
  return schemaPromise;
}

export function ecoOf(schema, id) {
  const list = schema?.ecosystems || [];
  return list.find((e) => e.id === id) || list.find((e) => e.id === schema?.default_ecosystem) || list[0] || null;
}

/** The controls for this ecosystem, model version and target: create/form.py controls_for, mirrored. Overrides are
 * {all, local, civitai} on the ecosystem, the built-in model, or eco.model_control_overrides (version id, base model,
 * a word in the version name, "*"). negative: "cfg>1" shows the negative prompt only above CFG 1. */
export function controlsFor(eco, form, target) {
  const c = { ...(eco?.controls || {}) };
  const model = form?.model;
  let bm = builtinOf(eco, model);
  if (!bm && model?.version_id != null) bm = (eco?.builtin_models || []).find((b) => b.civitai_version === model.version_id) || null;
  let mo = bm ? bm.control_overrides || {} : {};
  if (!bm && model) {
    const table = eco?.model_control_overrides || {};
    const name = String(model.version_name || model.name || model.filename || "").toLowerCase();
    mo = table[String(model.version_id)] || table[model.base_model || ""]
      || Object.entries(table).find(([k]) => k !== "*" && !/^\d+$/.test(k) && name.includes(k.toLowerCase()))?.[1]
      || table["*"] || {};
  }
  for (const ov of [eco?.control_overrides || {}, mo]) Object.assign(c, ov.all || {}, ov[target] || {});
  if (c.negative === "cfg>1") c.negative = Number(form?.cfg_scale) > 1;
  return c;
}

/** A model's note for this target: eco.notes plus notes_local or notes_civitai. */
export function notesFor(eco, target) {
  return [eco?.notes, target === "civitai" ? eco?.notes_civitai : eco?.notes_local].filter(Boolean).join(" ");
}

/** Resources Civitai's generator refused ("<model> - <version> is not enabled for generation"), for the session. */
const refusedOnCivitai = new Set();
export function noteRefused(name) { if (name) refusedOnCivitai.add(String(name).trim().toLowerCase()); }
export function isRefused(r) {
  if (!r?.name || !refusedOnCivitai.size) return false;
  const full = `${r.name}${r.version_name ? ` - ${r.version_name}` : ""}`.trim().toLowerCase();
  return refusedOnCivitai.has(full) || [...refusedOnCivitai].some((n) => n.startsWith(`${String(r.name).trim().toLowerCase()} - `)
    && (!r.version_name || n.endsWith(` - ${String(r.version_name).trim().toLowerCase()}`)));
}

export function builtinOf(eco, model) {
  if (!eco || !model || model.source !== "builtin") return null;
  return (eco.builtin_models || []).find((m) => m.id === model.id) || null;
}

export function ecoForBaseModel(schema, baseModel) {
  const b = String(baseModel || "").trim().toLowerCase();
  if (!b) return null;
  for (const e of schema?.ecosystems || []) {
    if ((e.base_models || []).some((x) => x.toLowerCase() === b)) return e.id;
  }
  if (b.startsWith("sdxl")) return "sdxl";
  if (b.startsWith("sd 1")) return "sd1";
  if (b.startsWith("flux.1")) return "flux1";
  return null;
}

/** A fresh form for an ecosystem (the server's defaults), keeping the prompts the user already wrote. */
export async function defaultsFor(ecoId, keep = null) {
  const { form } = await getJson("/civicomfy/create/defaults", { ecosystem: ecoId });
  if (keep) {
    if (keep.prompt) form.prompt = keep.prompt;
    if (keep.negative_prompt != null && keep.negative_prompt !== "" && form.negative_prompt !== undefined) {
      form.negative_prompt = keep.negative_prompt;
    }
    if (keep.quantity) form.quantity = keep.quantity;
    for (const k of ["save_to_output", "output_format", "priority", "mature"]) if (k in keep) form[k] = keep[k];
  }
  return form;
}

// ---------------------------------------------------------------------------------------------- form

export function useForm() {
  const form = useStore((s) => s.create?.form || null, (a, b) => a === b);
  const setForm = useCallback((patch) => {
    setCreate((c) => {
      const next = { ...(c.form || {}), ...(typeof patch === "function" ? patch(c.form || {}) : patch) };
      try { setUi({ createForm: next }); } catch (_) { /* storage full */ }
      return { form: next };
    });
  }, []);
  return [form, setForm];
}

export function replaceForm(form) {
  setCreate({ form });
  try { setUi({ createForm: form }); } catch (_) { /* ignore */ }
}

// ---------------------------------------------------------------------------------------------- resolve / estimate

function useDebounced(value, ms) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** POST create/resolve for the current form and target (debounced); refreshes when downloads finish. */
export function useResolve(form, target, active) {
  const [state, setState] = useState({ data: null, loading: false, error: null });
  const key = form ? JSON.stringify([form, target]) : "";
  const debounced = useDebounced(key, 350);
  const [tick, setTick] = useState(0);
  const req = useRef(0);
  useComfyEvent("civicomfy.download", (d) => {
    if (d && (d.status === "completed" || d.status === "failed")) setTick((t) => t + 1);
  });
  useEffect(() => {
    if (!debounced || !active) return;
    const id = ++req.current;
    const [f, t] = JSON.parse(debounced);
    setState((s) => ({ ...s, loading: true }));
    postJson("/civicomfy/create/resolve", { form: f, target: t }).then((data) => {
      if (id === req.current) setState({ data, loading: false, error: null });
    }).catch((error) => {
      if (id === req.current) setState({ data: null, loading: false, error });
    });
  }, [debounced, active, tick]);
  return { ...state, refresh: () => setTick((t) => t + 1) };
}

/** POST create/estimate when running on Civitai (debounced, only when the form can run there). */
export function useEstimate(form, enabled) {
  const [state, setState] = useState({ data: null, loading: false, error: null });
  const debounced = useDebounced(enabled && form ? JSON.stringify(form) : "", 700);
  const req = useRef(0);
  useEffect(() => {
    if (!debounced) {
      setState({ data: null, loading: false, error: null });
      return;
    }
    const id = ++req.current;
    setState((s) => ({ ...s, loading: true }));
    postJson("/civicomfy/create/estimate", { form: JSON.parse(debounced) }).then((data) => {
      if (id === req.current) setState({ data, loading: false, error: null });
    }).catch((error) => {
      if (id === req.current) setState({ data: null, loading: false, error });
    });
  }, [debounced]);
  return state;
}

/** Buzz balance for the footer (session B's route); hidden when unavailable. */
export function useBuzz(enabled) {
  const [buzz, setBuzz] = useState(null);
  useEffect(() => {
    if (!enabled) return;
    let gone = false;
    getJson("/civicomfy/account/buzz").then((b) => { if (!gone) setBuzz(b?.available ? b : null); })
      .catch(() => { if (!gone) setBuzz(null); });
    return () => { gone = true; };
  }, [enabled]);
  return buzz;
}

// ---------------------------------------------------------------------------------------------- jobs

let jobsLoaded = false;
export async function loadJobs() {
  const { jobs } = await getJson("/civicomfy/create/jobs", { limit: 200 });
  setCreate({ jobs: Array.isArray(jobs) ? jobs : [], jobsLoaded: true, jobsError: null });
  jobsLoaded = true;
}

export function upsertJob(job) {
  if (!job || !job.id) return;
  setCreate((c) => {
    const list = Array.isArray(c.jobs) ? c.jobs.slice() : [];
    const i = list.findIndex((j) => j.id === job.id);
    if (i >= 0) list[i] = job;
    else list.unshift(job);
    list.sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
    return { jobs: list };
  });
}

export function removeJob(id) {
  setCreate((c) => ({ jobs: (c.jobs || []).filter((j) => j.id !== id) }));
}

/** Keeps store.create.jobs current: loads once, then follows civicomfy.create events (and reloads on reconnect). */
export function useJobs() {
  const jobs = useStore((s) => s.create?.jobs || null, (a, b) => a === b);
  useComfyEvent("civicomfy.create", (job) => upsertJob(job));
  useEffect(() => {
    if (!jobsLoaded) loadJobs().catch((e) => setCreate({ jobsError: e, jobsLoaded: true }));
    return onReconnect(() => loadJobs().catch(() => {}));
  }, []);
  return jobs;
}

export function runningCount(state) {
  return (state.create?.jobs || []).filter((j) => !TERMINAL.includes(j.state)).length || null;
}

// ---------------------------------------------------------------------------------------------- images

export function viewUrl(img, { preview = false } = {}) {
  if (!img) return "";
  if (img.url && !img.filename) return img.url;
  const q = new URLSearchParams({ filename: img.filename, subfolder: img.subfolder || "", type: img.type || "output" });
  if (preview) q.set("preview", "webp;80");
  return api.apiURL(`/view?${q.toString()}`);
}

/** A thumbnail as {url, type, nsfw_level} (Library's shape) from that object or a bare URL; null if none. */
export function thumbOf(v) {
  if (v && typeof v === "object" && v.url) return { url: v.url, type: v.type || "image", nsfw_level: Number(v.nsfw_level) || 0 };
  if (typeof v === "string" && v) return { url: v, type: "image", nsfw_level: 0 };
  return null;
}

const COMFY_TYPES = ["output", "temp", "input"];

/** URL for result `index` of a job. ComfyUI files go through /view; Civitai results (and their saved copies) through
 * Create's own route, which caches the blob and refreshes expired links. Runs made on civitai.com use their URL. */
export function outputUrl(job, index, { preview = false } = {}) {
  const o = (job.outputs || [])[index];
  if (!o) return "";
  if (job.remote_only) return o.thumb && preview ? o.thumb : o.url || "";
  // Saved (a Civitai result once it's in output/civicomfy): ComfyUI's own /view, the file the Assets tab shows.
  if (o.saved?.filename && COMFY_TYPES.includes(o.saved.type || "output")) return viewUrl(o.saved, { preview });
  if (COMFY_TYPES.includes(o.type)) return viewUrl(o, { preview });
  return api.apiURL(`/civicomfy/create/jobs/${encodeURIComponent(job.id)}/outputs/${index}`);
}

/** A ComfyUI file ref for result `index` (the file itself, or the saved copy of a Civitai result), or null. */
export function localRef(job, index) {
  const o = (job.outputs || [])[index];
  if (!o) return null;
  if (o.saved) return o.saved;
  return COMFY_TYPES.includes(o.type) ? o : null;
}

/** LoadImage's value for a ComfyUI file ref ("sub/name.png [output]"). */
export function loadImageValue(img) {
  const name = img.subfolder ? `${img.subfolder}/${img.filename}` : img.filename;
  return (img.type || "input") === "input" ? name : `${name} [${img.type}]`;
}

export async function uploadImage(file) {
  const body = new FormData();
  body.append("image", file);
  body.append("type", "input");
  body.append("subfolder", "civicomfy");
  const r = await api.fetchApi("/upload/image", { method: "POST", body });
  if (!r.ok) throw new ApiError({ status: r.status, message: `Upload failed (HTTP ${r.status}).` });
  const d = await r.json();
  return { filename: d.name, subfolder: d.subfolder || "", type: d.type || "input" };
}

/** Recent images ComfyUI produced (its /history), newest first, for the "output folder" picker. */
export async function recentOutputs(limit = 60) {
  const r = await api.fetchApi(`/history?max_items=${limit}`);
  if (!r.ok) return [];
  const hist = await r.json();
  const seen = new Set();
  const out = [];
  const entries = Object.values(hist || {}).sort((a, b) => (b?.prompt?.[0] ?? 0) - (a?.prompt?.[0] ?? 0));
  for (const h of entries) {
    for (const node of Object.values(h?.outputs || {})) {
      for (const im of node?.images || []) {
        if (im?.type !== "output") continue;
        const k = `${im.subfolder}/${im.filename}`;
        if (seen.has(k)) continue;
        seen.add(k);
        out.push({ filename: im.filename, subfolder: im.subfolder || "", type: "output" });
      }
    }
  }
  return out;
}

// ---------------------------------------------------------------------------------------------- remix

const RESOURCE_TYPES = { lora: "lora", locon: "lora", dora: "lora", lycoris: "lora", textualinversion: "embedding",
  embedding: "embedding" };

/** Gallery "Remix in Create" params -> a form for the image's ecosystem. */
export async function formFromRemix(schema, remix) {
  const ecoId = ecoForBaseModel(schema, remix.base_model) || schema.default_ecosystem;
  const eco = ecoOf(schema, ecoId);
  const form = await defaultsFor(eco.id);
  form.prompt = remix.prompt || "";
  if (eco.controls?.negative) form.negative_prompt = remix.negative_prompt || "";
  for (const k of ["steps", "cfg_scale", "seed"]) if (remix[k] != null && remix[k] !== "") form[k] = Number(remix[k]);
  if (remix.clip_skip != null && eco.controls?.clip_skip) form.clip_skip = Number(remix.clip_skip);
  if (remix.width && remix.height) {
    form.width = Number(remix.width);
    form.height = Number(remix.height);
    const hit = (eco.sizes || []).find((s) => s.width === form.width && s.height === form.height);
    form.aspect = hit ? hit.aspect : "custom";
  }
  if (remix.sampler) {
    const want = String(remix.sampler).toLowerCase();
    const hit = (eco.samplers || []).find((s) => s.value.toLowerCase() === want || s.label.toLowerCase() === want);
    if (hit) form.sampler = hit.value;
  }
  const resources = [];
  for (const r of remix.resources || []) {
    const type = String(r.type || "").toLowerCase();
    if (type === "checkpoint" && r.version_id) {
      form.model = { source: "civitai", model_id: r.model_id, version_id: r.version_id, name: r.name,
        version_name: r.version_name, base_model: r.base_model || remix.base_model, air: r.air || null,
        type: "Checkpoint" };
    } else if (RESOURCE_TYPES[type] && r.version_id && (eco.controls?.resources || []).includes(RESOURCE_TYPES[type])) {
      resources.push({ source: "civitai", type: RESOURCE_TYPES[type], model_id: r.model_id, version_id: r.version_id,
        name: r.name, version_name: r.version_name, air: r.air || null, base_model: r.base_model || null,
        strength: r.weight != null ? Number(r.weight) : 1 });
    } else if (type === "vae" && r.version_id && eco.controls?.vae) {
      form.vae = { source: "civitai", type: "vae", model_id: r.model_id, version_id: r.version_id, name: r.name,
        version_name: r.version_name, air: r.air || null };
    }
  }
  form.resources = resources.slice(0, schema.limits?.resources || 9);
  return form;
}

export { routeAvailable };
