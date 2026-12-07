// Gallery (session D): Civitai's images and everything that made them. Feed / My images / This model, text search
// (Civitai's MCP search_images), sort and filters, a masonry grid with NSFW blur, and the detail panel.
//
// Params (navigate("gallery", {...})): {view?: "feed"|"mine"|"model", model_version_id?, model_id?, model_name?,
// image?: id} opens a tab, a model's images, or one image's detail.
import { html, useState, useEffect, useRef, useCallback } from "../html.js";
import {
  ViewHeader, Segmented, SearchInput, ChipSelect, Button, EmptyState, Callout, toast,
} from "../components/index.js";
import { store, useStore, navigate, setUi } from "../store.js";
import { getJson, errorText } from "../api.js";
import { useComfyEvent } from "../events.js";
import { Masonry, MasonrySkeleton } from "./gallery/Masonry.js";
import { Detail } from "./gallery/Detail.js";
import { openImageViewer, loadImageDetail, forgetDetail, prefetchDetail } from "./gallery/Viewer.js";
import { ensureGalleryStyles } from "./gallery/styles.js";

const SORTS = ["Most Reactions", "Most Comments", "Most Collected", "Newest"];
const PERIODS = [
  { value: "Day", label: "Today" }, { value: "Week", label: "This week" }, { value: "Month", label: "This month" },
  { value: "Year", label: "This year" }, { value: "AllTime", label: "All time" },
];
const TYPES = [{ value: "image", label: "Images" }, { value: "video", label: "Videos" }];

/** The Civitai browsingLevel bitmask from the user's settings: Hide mature keeps PG, PG-13 and R. */
function browsingLevel(prefs) {
  return prefs.hideMature ? 1 | 2 | 4 : 1 | 2 | 4 | 8 | 16;
}

let baseModelsCache = null;
async function loadBaseModels() {
  if (baseModelsCache) return baseModelsCache;
  try {
    const res = await getJson("/civicomfy/discover/filters");
    baseModelsCache = Array.isArray(res?.base_models) ? res.base_models : [];
  } catch (_) {
    try {
      const res = await getJson("/civitai/base_models");
      baseModelsCache = Array.isArray(res?.base_models) ? res.base_models : [];
    } catch (__) {
      baseModelsCache = [];
    }
  }
  return baseModelsCache;
}

function useGalleryStatus(active) {
  const [status, setStatus] = useState(store.get().gallery?.status || null);
  const account = useStore((s) => s.account?.has_key);
  useEffect(() => {
    if (!active) return;
    let gone = false;
    getJson("/civicomfy/gallery/status").then((st) => {
      if (gone) return;
      setStatus(st);
      store.set((s) => ({ gallery: { ...(s.gallery || {}), status: st } }));
    }).catch(() => { if (!gone) setStatus({ search: false, has_key: false, username: null, error: true }); });
    return () => { gone = true; };
  }, [active, account]);
  return status;
}

function GalleryView({ params, active }) {
  ensureGalleryStyles();
  const prefs = useStore((s) => s.prefs);
  const ui = store.get().ui || {};
  const [view, setView] = useState(params?.view || (params?.model_version_id || params?.model_id ? "model" : ui.galleryView || "feed"));
  const [model, setModel] = useState(params?.model_version_id || params?.model_id
    ? { version_id: params.model_version_id || null, model_id: params.model_id || null, name: params.model_name || null } : null);
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState(ui.gallerySort || "Most Reactions");
  const [period, setPeriod] = useState(ui.galleryPeriod || "Week");
  const [base, setBase] = useState(null);
  const [type, setType] = useState(null);
  const [baseModels, setBaseModels] = useState([]);
  const [items, setItems] = useState(null);
  const [cursor, setCursor] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [selected, setSelected] = useState(params?.image ? { id: Number(params.image) } : null);
  const [detail, setDetail] = useState(null);
  const [detailError, setDetailError] = useState(null);
  const req = useRef(0);
  const detailReq = useRef(0);
  const status = useGalleryStatus(active);

  // Params from navigate() (Discover "Images from this model", a deep link to one image).
  useEffect(() => {
    if (!params) return;
    if (params.model_version_id || params.model_id) {
      setModel({ version_id: params.model_version_id || null, model_id: params.model_id || null, name: params.model_name || null });
      setView("model");
      setQ("");
      setQuery("");
      setSelected(null);
    } else if (params.view) setView(params.view);
    if (params.image) setSelected({ id: Number(params.image) });
  }, [params]);

  useEffect(() => { if (active) loadBaseModels().then(setBaseModels); }, [active]);

  const level = browsingLevel(prefs);
  const filtersKey = JSON.stringify([view, model?.version_id, model?.model_id, query, sort, period, base, type, level, prefs.civitaiHost]);

  const load = useCallback(async (more = false) => {
    if (view === "model" && !model) {
      setItems([]);
      setCursor(null);
      return;
    }
    const id = ++req.current;
    setLoading(true);
    if (!more) setError(null);
    try {
      const res = await getJson("/civicomfy/gallery/images", {
        view, q: query || null, sort, period: view === "feed" ? period : (view === "model" ? "AllTime" : null),
        base_model: base, type, browsing_level: level, civitai_host: prefs.civitaiHost,
        model_version_id: view === "model" ? model?.version_id : null, model_id: view === "model" && !model?.version_id ? model?.model_id : null,
        cursor: more ? cursor : null, limit: 40,
      });
      if (id !== req.current) return;
      setItems((prev) => {
        if (!more || !prev) return res.items || [];
        const seen = new Set(prev.map((x) => x.id));
        return [...prev, ...(res.items || []).filter((x) => !seen.has(x.id))];
      });
      setCursor(res.next_cursor || null);
    } catch (e) {
      if (id !== req.current) return;
      if (more) toast(errorText(e), "error");
      else setError(e);
    } finally {
      if (id === req.current) setLoading(false);
    }
  }, [filtersKey, cursor]);

  const loadedKey = useRef(null);
  useEffect(() => {
    if (!active || loadedKey.current === filtersKey) return;
    loadedKey.current = filtersKey;
    setItems(null);
    setCursor(null);
    load(false);
  }, [filtersKey, active]);

  // Pick the first image when a list loads and nothing is selected (the design always shows a detail panel).
  useEffect(() => {
    if (items && items.length && !selected) setSelected(items[0]);
  }, [items]);

  // One detail cache with the viewer and the model images page (hovering a tile already fetches it).
  const loadDetail = useCallback(async (id, fresh = false) => {
    const rid = ++detailReq.current;
    setDetailError(null);
    if (fresh) forgetDetail(id);
    try {
      const d = await loadImageDetail(id);
      if (rid === detailReq.current) setDetail(d);
    } catch (e) {
      if (rid === detailReq.current) setDetailError(e);
    }
  }, []);

  useEffect(() => {
    if (!selected?.id) {
      setDetail(null);
      return;
    }
    setDetail(null);
    loadDetail(selected.id);
  }, [selected?.id]);

  // When a download finishes, refresh "Made with" so states flip to Installed.
  // Twice: the library and folder listings are cached for a few seconds after a file lands.
  const refreshTimers = useRef([]);
  useComfyEvent("civicomfy.download", (ev) => {
    const d = ev?.detail || ev;
    if (!selected?.id || !d || d.status !== "completed") return;
    const id = selected.id;
    refreshTimers.current.forEach(clearTimeout);
    refreshTimers.current = [1500, 6000].map((ms) => setTimeout(() => loadDetail(id, true), ms));
  });

  const pickView = (v) => {
    setView(v);
    setUi({ galleryView: v === "model" ? "feed" : v });
    setSelected(null);
  };
  const submitSearch = (value) => {
    const next = String(value ?? q).trim();
    if (next === query) return;
    setQuery(next);
    setSelected(null);
  };
  const searchable = status?.search !== false;
  const thisModelFromSelection = () => {
    const ck = (detail?.resources || []).find((r) => r.version_id && r.type === "Checkpoint")
      || (detail?.resources || []).find((r) => r.version_id);
    if (ck) {
      setModel({ version_id: ck.version_id, model_id: ck.model_id, name: ck.name });
      setView("model");
      setSelected(null);
    }
  };

  const tabs = [
    { value: "feed", label: "Feed" },
    { value: "mine", label: "My images" },
    { value: "model", label: "This model" },
  ];

  let body;
  if (view === "mine" && status && !status.has_key) {
    body = html`<${EmptyState} icon="key" title="My images needs your Civitai API key"
      text="Add a key in Accounts. It stays on the ComfyUI server."><${Button} variant="primary" onClick=${() => navigate("accounts")}>Open Accounts<//><//>`;
  } else if (view === "model" && !model) {
    const canPick = (detail?.resources || []).some((r) => r.version_id);
    body = html`<${EmptyState} icon="layers" title="Pick a model to see its images"
      text="Open a model in Discover and choose Images, or use the model of the image you're looking at.">
      ${canPick ? html`<${Button} variant="primary" onClick=${thisModelFromSelection}>Use this image's model<//>` : null}
      <${Button} onClick=${() => navigate("discover")}>Open Discover<//><//>`;
  } else if (error) {
    const code = error.code;
    if (code === "search_unavailable") {
      body = html`<${EmptyState} icon="search" tone="warning" title="Image search isn't available right now"
        text="Civitai's search server didn't answer. Browse the feed instead, or try again in a minute.">
        <${Button} onClick=${() => { setQ(""); setQuery(""); }}>Clear search<//><${Button} onClick=${() => load(false)}>Try again<//><//>`;
    } else if (code === "forbidden_scope") {
      body = html`<${EmptyState} icon="lock" tone="warning" title="This API key can't read your images" text=${errorText(error)}>
        <${Button} onClick=${() => navigate("accounts")}>Open Accounts<//><//>`;
    } else if (code === "no_key") {
      body = html`<${EmptyState} icon="key" title="Add your Civitai API key" text=${errorText(error)}>
        <${Button} variant="primary" onClick=${() => navigate("accounts")}>Open Accounts<//><//>`;
    } else {
      body = html`<${EmptyState} icon="alert" tone="danger" title=${code === "rate_limited" ? "Civitai is busy" : "Couldn't load images from Civitai"}
        text=${errorText(error)}><${Button} onClick=${() => load(false)}>Try again<//><//>`;
    }
  } else if (items === null) {
    body = html`<${MasonrySkeleton} />`;
  } else if (!items.length) {
    body = html`<${EmptyState} icon="image" title=${query ? `No images match "${query}"` : view === "mine" ? "You haven't posted any images yet" : "No images here"}
      text=${query ? "Try other words, or fewer filters." : view === "mine" ? "Post results from Create, and they'll show up here." : "Try another period or base model."}>
      ${base || type || query ? html`<${Button} onClick=${() => { setBase(null); setType(null); setQ(""); setQuery(""); }}>Clear filters<//>` : null}<//>`;
  } else {
    body = html`<${Masonry} items=${items} selectedId=${selected?.id} onPick=${setSelected} onHover=${prefetchDetail}
      onMore=${() => load(true)} hasMore=${!!cursor} loading=${loading} />`;
  }

  return html`<div class="cv-view">
    <${ViewHeader}>
      <${Segmented} label="Gallery views" value=${view} onChange=${pickView} options=${tabs} />
      ${searchable ? html`<${SearchInput} value=${q} onChange=${(v) => { setQ(v); if (!v && query) { setQuery(""); setSelected(null); } }}
        onEnter=${submitSearch} placeholder="Search prompts, styles, creators" class="cv-grow" />` : html`<span class="cv-spacer"></span>`}
    <//>
    <div class="cvg">
      <div class="cvg-main">
        <div class="cvg-filters">
          ${view === "model" && model ? html`<span class="cv-tag" title="Model">${model.name || `Version ${model.version_id || model.model_id}`}
            <button type="button" class="cvg-linkbtn" aria-label="Clear model" onClick=${() => setModel(null)}>×</button></span>` : null}
          <${ChipSelect} k="Sort" value=${sort} clearable=${false} options=${SORTS}
            onChange=${(v) => { setSort(v); setUi({ gallerySort: v }); setSelected(null); }} />
          ${view === "feed" ? html`<${ChipSelect} k="Period" value=${period} clearable=${false} options=${PERIODS}
            onChange=${(v) => { setPeriod(v); setUi({ galleryPeriod: v }); setSelected(null); }} />` : null}
          <${ChipSelect} k="Base" value=${base} options=${baseModels} filterable anyLabel="Any"
            onChange=${(v) => { setBase(v || null); setSelected(null); }} />
          <${ChipSelect} k="Type" value=${type} options=${TYPES} anyLabel="All"
            onChange=${(v) => { setType(v || null); setSelected(null); }} />
          <span class="cv-spacer"></span>
          ${query ? html`<span class="cv-tiny cv-muted">Search results from Civitai</span>` : null}
          ${prefs.hideMature ? html`<span class="cv-tiny cv-muted" title="Change it in Settings">Hiding X and XXX</span>` : null}
        </div>
        <div class="cvg-scroll">${body}</div>
      </div>
      <aside class="cvg-aside" aria-label="Image details">
        ${selected ? html`<${Detail} detail=${detail && detail.id === selected.id ? detail : null} preview=${selected} error=${detailError}
            onRetry=${() => loadDetail(selected.id, true)} onRefresh=${() => setTimeout(() => loadDetail(selected.id, true), 1500)}
            onExpand=${() => { const list = items || []; const i = list.findIndex((x) => x.id === selected.id);
              openImageViewer({ items: i >= 0 ? list : [selected], index: Math.max(0, i) }); }} />`
          : html`<div class="cvg-empty-aside"><${EmptyState} icon="image" title="Pick an image"
              text="See its prompt, settings and the models that made it." /></div>`}
      </aside>
    </div>
  </div>`;
}

export default { id: "gallery", label: "Gallery", icon: "gallery", order: 1, component: GalleryView };
