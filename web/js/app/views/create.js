// Create (session C): generate images free on this machine (missing models download first) or on Civitai for Buzz,
// or run the canvas workflow on Civitai. Matches the design board's Create screen.
//
// Params (navigate("create", {...})): {remix: {...}} from Gallery's "Remix in Create" prefills the form.
import { html, useState, useEffect, useRef } from "../html.js";
import { ViewHeader, EmptyState, Spinner, Button, toast, confirm } from "../components/index.js";
import { store, useStore, setUi } from "../store.js";
import { postJson, getJson, errorText } from "../api.js";
import { ensureCreateStyles } from "./create/styles.js";
import {
  loadSchema, ecoOf, defaultsFor, useForm, replaceForm, useResolve, useEstimate, useBuzz, useJobs, upsertJob,
  runningCount, formFromRemix,
} from "./create/state.js";
import { Generator, TypeCard } from "./create/Generator.js";
import { loadModeModules, modePanel, useModesVersion, modeOf, modeEcosystem } from "./create/modes/index.js";
import { GenericPanel } from "./create/modes/generic.js";
import { Footer } from "./create/Footer.js";
import { Results } from "./create/Results.js";
import { RunCanvas, useCanvasCheck, runCanvas } from "./create/RunCanvas.js";

function CreateView({ params, active }) {
  ensureCreateStyles();
  const schema = useStore((s) => s.create?.schema || null, (a, b) => a === b);
  const schemaError = useStore((s) => s.create?.schemaError || null, (a, b) => a === b);
  const jobsError = useStore((s) => s.create?.jobsError || null, (a, b) => a === b);
  const [form, setForm] = useForm();
  const ui = store.get().ui || {};
  const [target, setTargetState] = useState(ui.createTarget === "civitai" ? "civitai" : "local");
  const [mode, setModeState] = useState(ui.createMode === "canvas" ? "canvas" : "generator");
  const [busy, setBusy] = useState(false);
  const [canvasOpts, setCanvasOptsState] = useState({ min_vram_gb: 24, max_buzz: 50, trace: true });
  const jobs = useJobs();
  const seenRemix = useRef(null);
  const remixCheck = useRef(false);

  const setTarget = (t) => { setTargetState(t); setUi({ createTarget: t }); };
  const setMode = (m) => { setModeState(m); setUi({ createMode: m }); };
  const setCanvasOpts = (p) => setCanvasOptsState((o) => ({ ...o, ...p }));

  useModesVersion();
  useEffect(() => {
    loadSchema().then(async (s) => {
      loadModeModules(s);
      // A remix (Gallery's "Remix in Create") brings its own form: the start form must never replace it.
      const taken = () => !!store.get().create?.form || !!store.get().params?.remix;
      if (taken()) return;
      const saved = store.get().ui?.createForm;
      if (saved && saved.ecosystem && s.ecosystems.some((e) => e.id === saved.ecosystem)) replaceForm(saved);
      else {
        // First open in this browser: the last-used installed model, else one already on disk (server decides).
        let start = null;
        try { start = (await getJson("/civicomfy/create/start")).form; } catch (_) { /* fall back to the defaults */ }
        if (start) delete start.start_reason;
        const first = start && start.ecosystem ? start : await defaultsFor(s.default_ecosystem);
        if (!taken()) replaceForm(first);
      }
    }).catch(() => {});
  }, []);

  // Gallery "Remix in Create"
  useEffect(() => {
    const remix = params?.remix;
    if (!remix || !schema || seenRemix.current === remix) return;
    seenRemix.current = remix;
    formFromRemix(schema, remix).then((f) => {
      replaceForm(f);
      setMode("generator");
      const eco = ecoOf(schema, f.ecosystem);
      if (!eco.targets.local) setTarget("civitai");
      remixCheck.current = true;  // once resolved: warn if Civitai's generator can't run its models
      toast(`Settings from the Civitai image are in the form (${eco.label}).`, "success");
    }).catch((e) => toast(errorText(e), "error"));
  }, [params?.remix, schema]);

  const generator = mode === "generator";
  const resolve = useResolve(form, target, active && generator && !!schema);
  const resolved = resolve.data;
  // A remix whose model or LoRAs Civitai's generator won't run: it can only run here, so say so and switch.
  useEffect(() => {
    if (!remixCheck.current || !resolved || resolve.loading) return;
    remixCheck.current = false;
    if (!(resolved.civitai_refused || []).length) return;
    if (target === "civitai") setTarget("local");
    toast(resolved.can_run?.why?.civitai || "Civitai's generator can't run this image's models: it can only run locally.",
      "warning", { duration: 9000 });
  }, [resolved, resolve.loading]);
  const estimate = useEstimate(form, generator && target === "civitai" && !!resolved?.can_run?.civitai);
  const buzz = useBuzz(active && target === "civitai");
  const canvasCheck = useCanvasCheck(active && mode === "canvas" && target === "civitai");

  if (schemaError) {
    return html`<div class="cv-view"><${ViewHeader} title="Create" />
      <${EmptyState} icon="alert" tone="danger" title="Create couldn't load" text=${errorText(schemaError)}>
        <${Button} onClick=${() => location.reload()}>Reload<//><//></div>`;
  }
  if (!schema || !form) {
    return html`<div class="cv-view"><${ViewHeader} title="Create" />
      <div class="cv-row" style="justify-content:center;padding:48px"><${Spinner} size="lg" /></div></div>`;
  }
  const typeMode = modeOf(schema, form);
  const eco = typeMode ? (modeEcosystem(typeMode, form) || {}) : ecoOf(schema, form.ecosystem);
  const typeLabel = typeMode ? typeMode.label : eco.label;

  const fitTarget = (targets) => {
    if (!targets) return;
    if (!targets.local && target === "local" && targets.civitai) setTarget("civitai");
    if (!targets.civitai && target === "civitai" && targets.local) setTarget("local");
  };

  const keepCommon = (next) => {
    for (const k of ["prompt", "negative_prompt"]) if (form[k] && k in next) next[k] = form[k];
    for (const k of ["save_to_output", "priority"]) if (k in form && k in next) next[k] = form[k];
    return next;
  };

  const onEcosystem = async (id) => {
    try {
      if (typeMode) {
        const { form: next } = await getJson("/civicomfy/create/defaults", { type: typeMode.id, ecosystem: id });
        replaceForm(keepCommon(next));
        fitTarget((typeMode.ecosystems || []).find((e) => e.id === id)?.targets);
        return;
      }
      const next = await defaultsFor(id, form);
      replaceForm(next);
      fitTarget(ecoOf(schema, id).targets);
    } catch (e) {
      toast(errorText(e), "error");
    }
  };

  const onType = async (typeId) => {
    try {
      // Image: the last-used installed model (or another installed one), like a first open.
      const { form: next } = typeId === "image"
        ? await getJson("/civicomfy/create/start")
        : await getJson("/civicomfy/create/defaults", { type: typeId });
      delete next.start_reason;
      if (form.prompt && "prompt" in next) next.prompt = form.prompt;  // a new type keeps only the prompt
      replaceForm(next);
      setMode("generator");
      const m = (schema.modes || []).find((x) => x.id === typeId);
      fitTarget(m ? modeEcosystem(m, next)?.targets : ecoOf(schema, next.ecosystem).targets);
    } catch (e) {
      toast(errorText(e), "error");
    }
  };

  const submit = async (f, t, confirmed = false) => {
    try {
      const { job } = await postJson("/civicomfy/create/run", { form: f, target: t, confirm: confirmed });
      upsertJob(job);
      return job;
    } catch (e) {
      if (e.status === 409 && e.data?.needs_confirm) {
        const ok = await confirm({ title: "Spend this much Buzz?", message: e.message || "This run costs more than your limit.",
          confirmLabel: estimate.data?.buzz != null ? `Spend ${Math.round(estimate.data.buzz)} Buzz` : "Run it" });
        return ok ? submit(f, t, true) : null;
      }
      const switchTo = e.data?.switch_to;
      toast(errorText(e), "error", switchTo ? { action: { label: switchTo === "civitai" ? "Run on Civitai" : "Run here",
        onClick: () => setTarget(switchTo) } } : {});
      return null;
    }
  };

  const onGenerate = async () => {
    setBusy(true);
    try {
      if (mode === "canvas") {
        const job = await runCanvas(target, canvasOpts);
        if (job) upsertJob(job);
        toast(target === "local" ? "Queued in ComfyUI." : "Running the canvas workflow on Civitai.", "success");
      } else {
        const job = await submit(form, target);
        if (job && job.state === "failed") toast(job.error?.message || "It failed to start.", "error");
      }
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const onReset = async () => {
    if (!(await confirm({ title: "Reset the form?", message: `Back to ${eco.label || typeLabel}'s defaults. Your prompt is cleared too.`,
      confirmLabel: "Reset" }))) return;
    replaceForm(typeMode ? (await getJson("/civicomfy/create/defaults", { type: typeMode.id, ecosystem: eco.id })).form
      : await defaultsFor(eco.id));
  };

  const onReuse = (job) => {
    const f = { ...job.form };
    delete f.mode;
    replaceForm(f);
    setMode("generator");
    setTarget(job.target);
    toast("Settings reused, seed included.", "info");
  };

  const onRetry = async (job) => {
    setBusy(true);
    try {
      await submit(job.form, job.target);
    } finally {
      setBusy(false);
    }
  };

  return html`<div class="cv-view">
    <${ViewHeader} title="Create" />
    <div class="cvc">
      <section class="cvc-panel" aria-label="Generator settings">
        <div class="cvc-form">
          <div class="cvc-seg" role="radiogroup" aria-label="Mode">
            ${[["generator", "Generator"], ["canvas", "Run canvas workflow"]].map(([id, label]) => html`<button type="button"
              role="radio" key=${id} aria-checked=${mode === id ? "true" : "false"} onClick=${() => setMode(id)}>${label}</button>`)}
          </div>
          ${generator && typeMode ? html`<${TypeCard} schema=${schema} typeId=${typeMode.id} onType=${onType} />
              ${(() => {
                const Panel = modePanel(typeMode.id) || GenericPanel;
                return html`<${Panel} schema=${schema} mode=${typeMode} form=${form} setForm=${setForm} target=${target}
                  resolved=${resolved} onEcosystem=${onEcosystem} />`;
              })()}`
            : generator ? html`<${Generator} schema=${schema} form=${form} setForm=${setForm} target=${target}
              resolved=${resolved} onEcosystem=${onEcosystem} onType=${onType} />`
            : html`<${RunCanvas} check=${canvasCheck} opts=${canvasOpts} setOpts=${setCanvasOpts} target=${target} />`}
        </div>
        <${Footer} schema=${schema} form=${form} setForm=${setForm} target=${target} setTarget=${setTarget}
          resolved=${generator ? resolved : null} resolving=${resolve.loading} estimate=${estimate} buzz=${buzz}
          mode=${mode} onGenerate=${onGenerate} busy=${busy} onReset=${onReset} canvasCheck=${canvasCheck} />
      </section>
      <${Results} schema=${schema} jobs=${jobs} jobsError=${jobsError} onReuse=${onReuse} onRetry=${onRetry} />
    </div>
  </div>`;
}

export default { id: "create", label: "Create", icon: "create", order: 2, component: CreateView, badge: (s) => runningCount(s) };
