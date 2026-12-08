// Discover search: one box (search text or a pasted Civitai / AIR / Hugging Face link), source switch, filter
// chips, visibility filters and cursor paging.
import { html, useEffect, useLayoutEffect, useRef, useState, useCallback } from "../../html.js";
import { store, useStore, navigate, setUi, setPref } from "../../store.js";
import { getJson } from "../../api.js";
import { formatCount, formatDate } from "../../lib/format.js";
import {
  ViewHeader, Segmented, SearchInput, ChipSelect, ModelCard, EmptyState, Button, Skeleton, Spinner,
  Badge, Callout, Icon,
} from "../../components/index.js";
import { DownloadsFooter, errorState } from "./common.js";
import { readDiscover, saveDiscoverSnapshot } from "./cache.js";

const DEFAULT_FILTERS = Object.freeze({
  types: [], base: [], sort: "Most Downloaded", period: "all", rating: null, gguf: false, hide_paid: false, hide_generation_only: false,
  early_access: "", checkpoint_type: "", hf_sort: "trending", hf_task: null, hf_library: null,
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

const HF_TASKS = [
  ["text-to-image", "Text-to-Image"], ["image-to-image", "Image-to-Image"], ["image-to-video", "Image-to-Video"],
  ["text-to-video", "Text-to-Video"], ["text-generation", "Text Generation"], ["image-text-to-text", "Image-Text-to-Text"],
  ["text-to-speech", "Text-to-Speech"], ["automatic-speech-recognition", "Automatic Speech Recognition"],
].map(([value, label]) => ({ value, label }));
const HF_LIBRARIES = ["diffusers", "transformers", "gguf", "pytorch", "safetensors", "sentence-transformers"]
  .map((value) => ({ value, label: value === "gguf" ? "GGUF" : value }));
const HF_AVATAR_CACHE = new Map();

function hfOwnerAvatar(owner) {
  const key = owner.toLowerCase();
  if (!HF_AVATAR_CACHE.has(key)) {
    const lookup = fetch(`https://huggingface.co/api/quicksearch?q=${encodeURIComponent(owner)}`, { credentials: "omit" })
      .then((response) => response.ok ? response.json() : null)
      .then((data) => {
        const profile = data?.orgs?.find((org) => org.name?.toLowerCase() === key)
          || data?.users?.find((user) => user.user?.toLowerCase() === key);
        if (!profile?.avatarUrl) return null;
        const url = new URL(profile.avatarUrl, "https://huggingface.co");
        if (url.protocol !== "https:" || url.username || url.password || url.port) return null;
        const allowed = url.hostname === "cdn-avatars.huggingface.co"
          || (url.hostname === "huggingface.co" && url.pathname.startsWith("/avatars/"))
          || (url.hostname === "www.gravatar.com" && url.pathname.startsWith("/avatar/"));
        return allowed ? url.href : null;
      }).catch(() => null);
    HF_AVATAR_CACHE.set(key, lookup);
    if (HF_AVATAR_CACHE.size > 256) HF_AVATAR_CACHE.delete(HF_AVATAR_CACHE.keys().next().value);
  }
  return HF_AVATAR_CACHE.get(key);
}

function HfOwnerAvatar({ owner }) {
  const ref = useRef(null);
  const [src, setSrc] = useState(null);
  useEffect(() => {
    if (!ref.current || !/^[a-z0-9][a-z0-9._-]{0,95}$/i.test(owner)) return undefined;
    let live = true;
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return;
      observer.disconnect();
      hfOwnerAvatar(owner).then((url) => { if (live) setSrc(url); });
    }, { rootMargin: "100px" });
    observer.observe(ref.current);
    return () => {
      live = false;
      observer.disconnect();
    };
  }, [owner]);

  return html`<span ref=${ref} class="cv-hf-avatar" aria-hidden="true">
    ${src ? html`<img src=${src} alt="" decoding="async" referrerpolicy="no-referrer" onError=${() => setSrc(null)} />`
      : owner.slice(0, 2).toUpperCase()}
  </span>`;
}

function GridSkeleton({ count = 8 }) {
  return html`<div class="cv-grid" aria-busy="true" aria-label="Loading results">
    ${Array.from({ length: count }, (_, i) => html`<div key=${i} class="cv-mcard" style="cursor:default">
      <${Skeleton} height=${176} radius=${0} />
      <div class="cv-mcard-body"><${Skeleton} width="70%" /><${Skeleton} width="50%" height=${11} /></div>
    </div>`)}
  </div>`;
}

function HfResult({ item, onOpen }) {
  const task = HF_TASKS.find((option) => option.value === item.type)?.label || item.type?.replaceAll("-", " ");
  const owner = item.id.split("/", 1)[0];
  return html`<li><button type="button" class="cv-hf-result" onClick=${() => onOpen(item)}>
    <span class="cv-row" style="gap:8px">
      <${HfOwnerAvatar} owner=${owner} />
      <span class="cv-hf-result-name cv-ellipsis" title=${item.id}>${item.id}</span>
      ${item.flags?.private ? html`<${Badge} icon="lock">Private<//>` : null}
      ${item.flags?.gated ? html`<${Badge} tone="warning" icon="lock">Gated<//>` : null}
    </span>
    <span class="cv-hf-result-meta">
      ${task && task !== "Model" ? html`<span class="cv-hf-task">${task}</span>` : null}
      ${item.base_model && item.base_model !== item.type ? html`<span>${item.base_model}</span>` : null}
      ${item.updated ? html`<span>Updated ${formatDate(item.updated)}</span>` : null}
      <span title="Downloads">↓ ${formatCount(item.stats?.downloads)}</span>
      <span title="Likes">♡ ${formatCount(item.stats?.likes)}</span>
    </span>
  </button></li>`;
}

// The last first page of results, kept in this browser: the next time Discover opens with the same search it shows
// them at once and refreshes underneath (Civitai's search takes 1 to 5 s).
const LAST_KEY = "civicomfy.discover.last";
const LAST_TTL = 24 * 3600 * 1000;
function readLast(key) {
  try {
    const v = JSON.parse(localStorage.getItem(LAST_KEY) || "null");
    return v && v.key === key && Date.now() - v.t < LAST_TTL && Array.isArray(v.items) && v.items.length ? v : null;
  } catch (_) { return null; }
}
function writeLast(snapshot) {
  try {
    localStorage.setItem(LAST_KEY, JSON.stringify({ key: snapshot.key, source: snapshot.source, items: snapshot.items.slice(0, 48),
      cursor: snapshot.cursor, notice: snapshot.notice, t: Date.now() }));
  } catch (_) { /* storage full or off */ }
}

export function DiscoverSearch({ active, seed = null }) {
  const prefs = useStore((s) => s.prefs);
  const saved = store.get().ui.discover || {};
  const [source, setSource] = useState(saved.source || (prefs.searchSource === "huggingface" ? "hf" : "civitai"));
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
  const resultsRef = useRef(null);
  const visits = useRef({});
  const loaded = useRef(null);
  const restoreScroll = useRef(null);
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

  const base = { q: query, source, limit: prefs.searchLimit || 24, host: prefs.civitaiHost };
  const requestKey = JSON.stringify(source === "hf" ? {
    ...base, sort: filters.hf_sort, pipeline_tag: filters.hf_task, library: filters.hf_library,
  } : {
    ...base, types: filters.types.join(","), base: filters.base.join(","), sort: filters.sort, period: filters.period,
    rating, gguf: filters.gguf, hide_paid: filters.hide_paid, hide_generation_only: filters.hide_generation_only, early_access: filters.early_access,
    checkpoint_type: filters.checkpoint_type, hide_installed: hideInstalled, runnable: runnableOnly,
  });

  const run = useCallback(async (cursor = null, force = false) => {
    abortRef.current?.abort();
    const key = ["search", requestKey];
    if (!cursor) {
      const cached = !force && readDiscover(key);
      const visit = visits.current[source];
      restoreScroll.current = !force && visit?.key === requestKey ? visit.scrollTop : 0;
      if (cached) {
        loaded.current = cached;
        setState(cached);
        return;
      }
    }
    const last = !cursor && !force ? readLast(requestKey) : null;
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const save = saveDiscoverSnapshot(key);
    setState((s) => (cursor ? { ...s, more: true, error: null }
      : last ? { ...last, more: false, loading: true, error: null }
      : { ...s, items: s.source === source ? s.items : [], source, cursor: null, loading: true, error: null, notice: null }));
    try {
      const data = await getJson("/civicomfy/discover/search", { ...JSON.parse(requestKey), cursor }, { signal: ctrl.signal });
      if (ctrl.signal.aborted) return;
      if (data?.link) {
        setState((s) => ({ ...s, loading: false, more: false }));
        const l = data.link;
        if (l.kind === "civitai" && l.model_id) navigate("discover", { model: l.model_id, version: l.version_id || undefined });
        else if (l.kind === "hf") navigate("discover", { hf: l.repo, revision: l.revision, path: l.path || undefined, folder: l.target === "folder" ? l.path : undefined });
        else setState((s) => ({ ...s, error: { message: "That link doesn't point to a model.", fix: "Paste a model page link." } }));
        return;
      }
      const previous = cursor && loaded.current?.key === requestKey ? loaded.current.items : [];
      const previousIds = new Set(previous.map((item) => item.id));
      const snapshot = {
        items: [...previous, ...(data.items || []).filter((item) => !previousIds.has(item.id))],
        key: requestKey, source, cursor: data.next_cursor || null, loading: false, more: false, error: null, notice: data.notice || null,
      };
      loaded.current = snapshot;
      save(snapshot);
      if (!cursor) writeLast(snapshot);
      setState(snapshot);
    } catch (e) {
      if (e?.name === "AbortError") return;
      setState((s) => ({ ...s, loading: false, more: false, error: errorState(e) }));
    }
  }, [requestKey, source]);

  useLayoutEffect(() => {
    if (active || state.items.length === 0) run(null);
  }, [run]);
  useLayoutEffect(() => {
    if (state.key === requestKey && !state.loading && restoreScroll.current !== null && resultsRef.current) {
      resultsRef.current.scrollTop = restoreScroll.current;
      restoreScroll.current = null;
    }
  }, [requestKey, state]);

  // Load the next page when the end of the grid scrolls into view.
  useEffect(() => {
    const el = sentinel.current;
    if (!el || !state.cursor || !active || state.key !== requestKey) return undefined;
    const io = new IntersectionObserver((entries) => {
      if (entries.some((en) => en.isIntersecting) && !state.more && !state.loading) run(state.cursor);
    }, { rootMargin: "400px" });
    io.observe(el);
    return () => io.disconnect();
  }, [state.key, state.cursor, state.more, state.loading, active, requestKey, run]);

  const changeSource = (next) => {
    if (source === next) return;
    visits.current[source] = { q, key: requestKey, scrollTop: resultsRef.current?.scrollTop || 0 };
    const nextQuery = visits.current[next]?.q ?? q;
    setSource(next);
    setQ(nextQuery);
    setQuery(nextQuery.trim());
    setPref("searchSource", next === "hf" ? "huggingface" : "civitai").catch(() => {});
  };

  const setF = (patch) => setFilters((f) => ({ ...f, ...patch }));
  const visibility = [
    filters.gguf && "gguf", filters.hide_paid && "paid", filters.hide_generation_only && "generation", filters.early_access, hideInstalled && "installed", runnableOnly && "runnable",
  ].filter(Boolean);
  const setVisibility = (values) => {
    // The menu appends a new selection; if both early-access choices were checked, keep the latest one.
    const earlyAccess = values.filter((value) => value === "hide" || value === "only").at(-1) || "";
    setF({ gguf: values.includes("gguf"), hide_paid: values.includes("paid"),
      hide_generation_only: values.includes("generation"), early_access: earlyAccess });
    setHideInstalled(values.includes("installed"));
    setRunnableOnly(values.includes("runnable"));
  };
  const hasFilters = source === "civitai" && (filters.types.length || filters.base.length || visibility.length
    || filters.checkpoint_type || filters.period !== "all");
  const clearFilters = () => {
    setFilters({ ...DEFAULT_FILTERS, sort: filters.sort, rating: filters.rating,
      hf_sort: filters.hf_sort, hf_task: filters.hf_task, hf_library: filters.hf_library });
    setHideInstalled(false);
    setRunnableOnly(false);
  };
  const showCheckpointType = !filters.types.length || filters.types.includes("Checkpoint");

  const open = (item) => {
    if (item.source === "hf") navigate("discover", { hf: item.id });
    else navigate("discover", { model: item.id, version: item.version?.id || undefined });
  };

  // A new search over results already shown: they stay (dimmed) under a progress bar until the new ones arrive.
  const refreshing = state.loading && state.items.length > 0 && state.source === source;
  // Dimmed only when what's shown is for other filters; remembered results for this search stay bright.
  const stale = refreshing && state.key !== requestKey;
  let body;
  if (state.source !== source || (state.loading && !state.items.length)) body = source === "hf"
    ? html`<div class="cv-hf-results" aria-busy="true" aria-label="Loading results">
      ${Array.from({ length: 8 }, (_, i) => html`<${Skeleton} key=${i} height=${58} />`)}
    </div>` : html`<${GridSkeleton} />`;
  else if (state.error && !state.items.length) {
    const e = state.error;
    body = html`<${EmptyState} icon=${e.code === "rate_limited" ? "clock" : "alert-circle"} tone=${e.code === "rate_limited" ? "warning" : "danger"}
      title=${e.message} text=${e.fix}>
      <${Button} icon="refresh" onClick=${() => run(null, true)}>Try again<//>
    <//>`;
  } else if (!state.items.length) {
    body = html`<${EmptyState} icon="search" title=${query ? `No models match “${query}”` : "No models match these filters"}
      text=${source === "civitai" && runnableOnly ? "Only what my setup can run is on: matches may all be API-only, gated or too big for this GPU."
        : source === "civitai" && hideInstalled ? "Hide installed is on: everything that matches may already be installed." : "Try fewer filters or other words."}>
      ${source === "civitai" && runnableOnly ? html`<${Button} variant="ghost" onClick=${() => setRunnableOnly(false)}>Show everything<//>` : null}
      ${hasFilters ? html`<${Button} onClick=${clearFilters}>Clear filters<//>` : null}
      ${source === "civitai" && hideInstalled ? html`<${Button} variant="ghost" onClick=${() => setHideInstalled(false)}>Show installed too<//>` : null}
    <//>`;
  } else {
    body = html`${source === "hf"
      ? html`<ul class="cv-hf-results" aria-label="Hugging Face models" aria-live="polite">${state.items.map((item) => html`<${HfResult} key=${item.id} item=${item} onOpen=${open} />`)}</ul>`
      : html`<div class="cv-grid" aria-live="polite">${state.items.map((item) => html`<${ModelCard} key=${item.id} item=${item} onOpen=${open} />`)}</div>`}
      <div ref=${sentinel} class="cv-row" style="justify-content:center;padding:16px 0 4px;min-height:40px">
        ${state.more ? html`<${Spinner} label="Loading more" />`
         : state.error ? html`<span class="cv-danger-text cv-small">${state.error.text}</span><${Button} size="sm" onClick=${() => run(state.cursor, true)}>Retry<//>`
            : state.cursor ? html`<${Button} size="sm" variant="ghost" onClick=${() => run(state.cursor)}>Load more<//>`
              : html`<span class="cv-muted cv-small">That's everything${source === "civitai" ? " (Civitai shows up to 1,000 results)" : ""}.</span>`}
      </div>`;
  }

  return html`<div class="cv-view">
    <${ViewHeader}>
      <${Segmented} label="Source" value=${source} onChange=${changeSource}
        options=${[{ value: "civitai", label: "Civitai" }, { value: "hf", label: "Hugging Face" }]} />
      <${SearchInput} inputRef=${inputRef} value=${q} onChange=${setQ} onEnter=${(v) => { setQ(v); setQuery(v.trim()); if (v.trim() === query) run(null, true); }}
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
        <${ChipSelect} k="Visibility" icon="eye" multiple showCount value=${visibility} anyLabel="All"
          options=${[
            { value: "gguf", label: "Has GGUF" },
            { value: "paid", label: "Hide paid" },
            { value: "generation", label: "Hide generation-only",
              tip: "Hides models whose creator only allows generating on Civitai: their files can't be downloaded." },
            { value: "hide", label: "Hide early access" },
            { value: "only", label: "Only early access" },
            { value: "installed", label: "Hide installed" },
            { value: "runnable", label: "Only what my setup can run", tip: runnableTip },
          ]} onChange=${setVisibility} />
        ${showCheckpointType ? html`<${ChipSelect} k="Checkpoint" value=${filters.checkpoint_type || null} anyLabel="Any"
          options=${options.checkpoint_types} onChange=${(v) => setF({ checkpoint_type: v || "" })} />` : null}
        ${hasFilters ? html`<${Button} size="sm" variant="ghost" onClick=${clearFilters}>Clear<//>` : null}
       ` : html`
        <${ChipSelect} k="Task" value=${filters.hf_task} options=${HF_TASKS} onChange=${(hf_task) => setF({ hf_task })} />
        <${ChipSelect} k="Library" value=${filters.hf_library} options=${HF_LIBRARIES} onChange=${(hf_library) => setF({ hf_library })} />
        <${ChipSelect} k="Sort" value=${filters.hf_sort} options=${options.hf_sorts} clearable=${false} onChange=${(hf_sort) => setF({ hf_sort })} />
        <span class="cv-spacer"></span>
        <span class="cv-small cv-muted">Gated repos need your Hugging Face token (Settings).</span>
      `}
    </div>
    ${state.notice ? html`<div style="padding:0 16px 8px"><${Callout} tone="info">${state.notice}<//></div>` : null}
    <div class=${`cv-loadbar${refreshing ? " cv-loadbar--on" : ""}`} role="progressbar" aria-hidden=${refreshing ? "false" : "true"}
      aria-label="Searching"></div>
    <section ref=${resultsRef} class=${`cv-scroll${stale ? " cv-stale" : ""}`} aria-label="Results" aria-busy=${refreshing ? "true" : "false"}
      style="padding:4px 16px 16px">
      ${body}
    </section>
    <${DownloadsFooter} />
  </div>`;
}
