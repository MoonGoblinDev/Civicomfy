// Discover search: one box (search text or a pasted Civitai / AIR / Hugging Face link), source switch, filter
// chips, results grid with cursor paging, Hide installed.
import { html, useEffect, useRef, useState, useCallback } from "../../html.js";
import { store, useStore, navigate, setUi, setPref } from "../../store.js";
import { getJson } from "../../api.js";
import {
  ViewHeader, Segmented, SearchInput, ChipSelect, Chip, Checkbox, ModelCard, EmptyState, Button, Skeleton, Spinner,
  Callout, Icon,
} from "../../components/index.js";
import { DownloadsFooter, errorState } from "./common.js";

const DEFAULT_FILTERS = Object.freeze({
  types: [], base: [], sort: "Most Downloaded", period: "all", rating: null, gguf: false, hide_paid: false,
  early_access: "", checkpoint_type: "", hf_sort: "downloads",
});

let filtersPromise = null;
function loadFilterOptions() {
  if (!filtersPromise) {
    filtersPromise = getJson("/civicomfy/discover/filters").catch((e) => {
      filtersPromise = null;
      throw e;
    });
  }
  return filtersPromise;
}

const FALLBACK_OPTIONS = {
  types: [{ value: "Checkpoint", label: "Checkpoint" }, { value: "LORA", label: "LoRA" }, { value: "TextualInversion", label: "Embedding" },
    { value: "VAE", label: "VAE" }, { value: "Controlnet", label: "ControlNet" }, { value: "Upscaler", label: "Upscaler" }],
  base_models: [], sorts: ["Most Downloaded", "Highest Rated", "Most Liked", "Newest"].map((s) => ({ value: s, label: s })),
  periods: [{ value: "all", label: "All time" }, { value: "year", label: "Year" }, { value: "month", label: "Month" }, { value: "week", label: "Week" }, { value: "day", label: "Day" }],
  ratings: [{ value: "pg", label: "PG" }, { value: "pg13", label: "PG-13" }, { value: "r", label: "R" }, { value: "x", label: "X" }, { value: "all", label: "Everything" }],
  checkpoint_types: [{ value: "Trained", label: "Trained" }, { value: "Merge", label: "Merge" }],
  hf_sorts: [{ value: "downloads", label: "Most downloaded" }, { value: "likes", label: "Most liked" }, { value: "trending", label: "Trending" }, { value: "updated", label: "Recently updated" }],
};

function GridSkeleton({ count = 8 }) {
  return html`<div class="cv-grid" aria-busy="true" aria-label="Loading results">
    ${Array.from({ length: count }, (_, i) => html`<div key=${i} class="cv-mcard" style="cursor:default">
      <${Skeleton} height=${148} radius=${0} />
      <div class="cv-mcard-body"><${Skeleton} width="70%" /><${Skeleton} width="50%" height=${11} /><${Skeleton} width="40%" height=${11} /></div>
    </div>`)}
  </div>`;
}

export function DiscoverSearch({ active, seed = null }) {
  const prefs = useStore((s) => s.prefs);
  const saved = store.get().ui.discover || {};
  const [source, setSource] = useState(saved.source || prefs.searchSource || "civitai");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");          // the text actually searched (debounced)
  const [filters, setFilters] = useState({ ...DEFAULT_FILTERS, ...(saved.filters || {}) });
  const [hideInstalled, setHideInstalled] = useState(!!saved.hideInstalled);
  const [runnableOnly, setRunnableOnly] = useState(!!saved.runnableOnly);
  const [options, setOptions] = useState(FALLBACK_OPTIONS);
  const [state, setState] = useState({ items: [], cursor: null, loading: true, more: false, error: null, notice: null });
  const abortRef = useRef(null);
  const sentinel = useRef(null);
  const inputRef = useRef(null);
  const rating = filters.rating || (prefs.hideMature ? "r" : "all");
  const runnableTip = [options.runnable?.rule || "Hides models this machine can't run: API-only and unsupported families, generation-only, early-access, paid and archived versions, and families too big for this GPU.",
    options.runnable?.gpu ? `This machine: ${options.runnable.gpu}.` : null].filter(Boolean).join(" ");

  // navigate("discover", {q, source, nonce}) from other views (e.g. Workflows' "Search Civitai").
  useEffect(() => {
    if (!seed) return;
    if (seed.source === "hf" || seed.source === "civitai") setSource(seed.source);
    setQ(seed.q || "");
    setQuery((seed.q || "").trim());
  }, [seed?.nonce, seed?.q]);
  useEffect(() => {
    loadFilterOptions().then((o) => setOptions({ ...FALLBACK_OPTIONS, ...o })).catch(() => {});
  }, []);
  useEffect(() => {
    if (active) requestAnimationFrame(() => inputRef.current?.focus({ preventScroll: true }));
  }, [active]);
  useEffect(() => {
    setUi({ discover: { source, filters, hideInstalled, runnableOnly } });
  }, [source, filters, hideInstalled, runnableOnly]);
  // Debounce typing; Enter searches at once.
  useEffect(() => {
    const t = setTimeout(() => setQuery(q.trim()), 450);
    return () => clearTimeout(t);
  }, [q]);

  const params = useCallback((cursor) => {
    const p = { q: query, source, cursor, limit: prefs.searchLimit || 24, host: prefs.civitaiHost };
    if (source === "hf") return { ...p, sort: filters.hf_sort };
    return {
      ...p, types: filters.types.join(","), base: filters.base.join(","), sort: filters.sort, period: filters.period,
      rating, gguf: filters.gguf, hide_paid: filters.hide_paid, early_access: filters.early_access,
      checkpoint_type: filters.checkpoint_type, hide_installed: hideInstalled, runnable: runnableOnly,
    };
  }, [query, source, filters, hideInstalled, runnableOnly, rating, prefs.searchLimit, prefs.civitaiHost]);

  const run = useCallback(async (cursor = null) => {
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setState((s) => (cursor ? { ...s, more: true, error: null } : { ...s, loading: true, error: null, notice: null }));
    try {
      const data = await getJson("/civicomfy/discover/search", params(cursor), { signal: ctrl.signal });
      if (ctrl.signal.aborted) return;
      if (data?.link) {
        setState((s) => ({ ...s, loading: false, more: false }));
        const l = data.link;
        if (l.kind === "civitai" && l.model_id) navigate("discover", { model: l.model_id, version: l.version_id || undefined });
        else if (l.kind === "hf") navigate("discover", { hf: l.repo, revision: l.revision, path: l.path || undefined, folder: l.target === "folder" ? l.path : undefined });
        else setState((s) => ({ ...s, error: { message: "That link doesn't point to a model.", fix: "Paste a model page link." } }));
        return;
      }
      setState((s) => ({
        items: cursor ? [...s.items, ...(data.items || []).filter((it) => !s.items.some((x) => x.source === it.source && x.id === it.id))] : (data.items || []),
        cursor: data.next_cursor || null, loading: false, more: false, error: null, notice: data.notice || null,
      }));
    } catch (e) {
      if (e?.name === "AbortError") return;
      setState((s) => ({ ...s, loading: false, more: false, error: errorState(e) }));
    }
  }, [params]);

  useEffect(() => {
    if (active || state.items.length === 0) run(null);
  }, [run]);

  // Load the next page when the end of the grid scrolls into view.
  useEffect(() => {
    const el = sentinel.current;
    if (!el || !state.cursor || !active) return undefined;
    const io = new IntersectionObserver((entries) => {
      if (entries.some((en) => en.isIntersecting) && !state.more && !state.loading) run(state.cursor);
    }, { rootMargin: "400px" });
    io.observe(el);
    return () => io.disconnect();
  }, [state.cursor, state.more, state.loading, active, run]);

  const setF = (patch) => setFilters((f) => ({ ...f, ...patch }));
  const hasFilters = source === "civitai" && (filters.types.length || filters.base.length || filters.gguf || filters.hide_paid
    || filters.early_access || filters.checkpoint_type || filters.period !== "all");
  const clearFilters = () => setFilters({ ...DEFAULT_FILTERS, sort: filters.sort, rating: filters.rating });
  const showCheckpointType = !filters.types.length || filters.types.includes("Checkpoint");

  const open = (item) => {
    if (item.source === "hf") navigate("discover", { hf: item.id });
    else navigate("discover", { model: item.id, version: item.version?.id || undefined });
  };

  let body;
  if (state.loading && !state.items.length) body = html`<${GridSkeleton} />`;
  else if (state.error && !state.items.length) {
    const e = state.error;
    body = html`<${EmptyState} icon=${e.code === "rate_limited" ? "clock" : "alert-circle"} tone=${e.code === "rate_limited" ? "warning" : "danger"}
      title=${e.message} text=${e.fix}>
      <${Button} icon="refresh" onClick=${() => run(null)}>Try again<//>
    <//>`;
  } else if (!state.items.length) {
    body = html`<${EmptyState} icon="search" title=${query ? `No models match “${query}”` : "No models match these filters"}
      text=${runnableOnly ? "Only what my setup can run is on: matches may all be API-only, gated or too big for this GPU."
        : hideInstalled ? "Hide installed is on: everything that matches may already be installed." : "Try fewer filters or other words."}>
      ${runnableOnly ? html`<${Button} variant="ghost" onClick=${() => setRunnableOnly(false)}>Show everything<//>` : null}
      ${hasFilters ? html`<${Button} onClick=${clearFilters}>Clear filters<//>` : null}
      ${hideInstalled ? html`<${Button} variant="ghost" onClick=${() => setHideInstalled(false)}>Show installed too<//>` : null}
    <//>`;
  } else {
    body = html`<div class="cv-grid" aria-live="polite">${state.items.map((item) => html`<${ModelCard} key=${`${item.source}-${item.id}`}
      item=${item} onOpen=${open} />`)}</div>
      <div ref=${sentinel} class="cv-row" style="justify-content:center;padding:16px 0 4px;min-height:40px">
        ${state.more ? html`<${Spinner} label="Loading more" />`
          : state.error ? html`<span class="cv-danger-text cv-small">${state.error.text}</span><${Button} size="sm" onClick=${() => run(state.cursor)}>Retry<//>`
            : state.cursor ? html`<${Button} size="sm" variant="ghost" onClick=${() => run(state.cursor)}>Load more<//>`
              : html`<span class="cv-muted cv-small">That's everything${source === "civitai" ? " (Civitai shows up to 1,000 results)" : ""}.</span>`}
      </div>`;
  }

  return html`<div class="cv-view">
    <${ViewHeader}>
      <${Segmented} label="Source" value=${source} onChange=${(v) => { setSource(v); setPref("searchSource", v === "hf" ? "huggingface" : "civitai").catch(() => {}); }}
        options=${[{ value: "civitai", label: "Civitai" }, { value: "hf", label: "Hugging Face" }]} />
      <${SearchInput} inputRef=${inputRef} value=${q} onChange=${setQ} onEnter=${(v) => { setQ(v); setQuery(v.trim()); if (v.trim() === query) run(null); }}
        placeholder=${source === "hf" ? "Search Hugging Face models — or paste a Hugging Face link" : "Search models, creators, tags — or paste a Civitai / Hugging Face link"} />
    <//>
    <div class="cv-row cv-wrap" style="padding:10px 16px;gap:6px">
      ${source === "civitai" ? html`
        <${ChipSelect} k="Type" multiple value=${filters.types} options=${options.types} onChange=${(types) => setF({ types })} />
        <${ChipSelect} k="Base" multiple value=${filters.base} options=${options.base_models} filterable onChange=${(base) => setF({ base })} />
        <${ChipSelect} k="Sort" value=${filters.sort} options=${options.sorts} clearable=${false} onChange=${(sort) => setF({ sort })} />
        <${ChipSelect} k="Period" value=${filters.period} options=${options.periods} clearable=${false} onChange=${(period) => setF({ period })} />
        <${ChipSelect} k="Rating" value=${rating} options=${options.ratings} clearable=${false} onChange=${(r) => setF({ rating: r })}
          label=${`Rating: shows models up to ${rating}`} />
        <${Chip} pressed=${filters.gguf} onClick=${() => setF({ gguf: !filters.gguf })}>Has GGUF<//>
        <${Chip} pressed=${filters.hide_paid} onClick=${() => setF({ hide_paid: !filters.hide_paid })}>Hide paid<//>
        <${ChipSelect} k="Early access" value=${filters.early_access || null} anyLabel="Show"
          options=${[{ value: "hide", label: "Hide" }, { value: "only", label: "Only" }]} onChange=${(v) => setF({ early_access: v || "" })} />
        ${showCheckpointType ? html`<${ChipSelect} k="Checkpoint" value=${filters.checkpoint_type || null} anyLabel="Any"
          options=${options.checkpoint_types} onChange=${(v) => setF({ checkpoint_type: v || "" })} />` : null}
        ${hasFilters ? html`<${Button} size="sm" variant="ghost" onClick=${clearFilters}>Clear<//>` : null}
        <span class="cv-spacer"></span>
        <${Checkbox} checked=${hideInstalled} onChange=${setHideInstalled} label="Hide installed" />
        <span class="cv-row" style="gap:4px;margin-left:10px" title=${runnableTip}>
          <${Checkbox} checked=${runnableOnly} onChange=${setRunnableOnly} label="Only what my setup can run"
            aria-describedby="cv-runnable-rule" />
          <${Icon} name="info" size=${14} class="cv-muted" />
          <span id="cv-runnable-rule" class="cv-sr">${runnableTip}</span>
        </span>
      ` : html`
        <${ChipSelect} k="Sort" value=${filters.hf_sort} options=${options.hf_sorts} clearable=${false} onChange=${(hf_sort) => setF({ hf_sort })} />
        <span class="cv-spacer"></span>
        <span class="cv-small cv-muted">Gated repos need your Hugging Face token (Settings).</span>
      `}
    </div>
    ${state.notice ? html`<div style="padding:0 16px 8px"><${Callout} tone="info">${state.notice}<//></div>` : null}
    <section class="cv-scroll" aria-label="Results" style="padding:4px 16px 16px">
      ${body}
    </section>
    <${DownloadsFooter} />
  </div>`;
}
