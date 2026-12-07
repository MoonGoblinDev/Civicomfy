// A model's images page, under the model in Discover (navigate("discover", {model, version, gallery: 1})): laid out
// like Gallery (masonry, the picked image's details beside it, full viewer on expand), for this model's versions only.
import { html, useState, useEffect, useRef, useCallback } from "../../html.js";
import { ViewHeader, ChipSelect, EmptyState, Button, toast } from "../../components/index.js";
import { useStore, navigate } from "../../store.js";
import { getJson, errorText } from "../../api.js";
import { Masonry, MasonrySkeleton } from "../gallery/Masonry.js";
import { Detail } from "../gallery/Detail.js";
import { ensureGalleryStyles } from "../gallery/styles.js";
import { openImageViewer, loadImageDetail, forgetDetail, prefetchDetail } from "../gallery/Viewer.js";
import { loadDiscover, readDiscover } from "./cache.js";

const SORTS = [{ value: "Most Reactions", label: "Most reactions" }, { value: "Newest", label: "Newest" },
  { value: "Most Comments", label: "Most comments" }, { value: "Most Collected", label: "Most collected" }];
const TYPES = [{ value: "image", label: "Images" }, { value: "video", label: "Videos" }];
const PAGE = 40;

/** A version's images, page by page. -> {items, cursor, loading, error, loadMore(), reload(), latest} */
function useVersionImages(versionId, sort, type) {
  const prefs = useStore((s) => s.prefs);
  const [items, setItems] = useState(null);
  const [cursor, setCursor] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  // The list as of the last page (a ref, so the viewer's loadMore always sees the latest).
  const latest = useRef({ items: null, cursor: null });
  const pending = useRef(null);
  const req = useRef(0);
  const level = prefs.hideMature ? 1 | 2 | 4 : 1 | 2 | 4 | 8 | 16;

  const load = useCallback(async (more) => {
    const id = ++req.current;
    setLoading(true);
    if (!more) setError(null);
    try {
      const res = await getJson("/civicomfy/gallery/images", {
        view: "model", sort, period: "AllTime", type, browsing_level: level, civitai_host: prefs.civitaiHost,
        model_version_id: versionId, cursor: more ? latest.current.cursor : null, limit: PAGE,
      });
      if (id !== req.current) return;
      const prev = more ? latest.current.items || [] : [];
      const seen = new Set(prev.map((x) => x.id));
      latest.current = { items: [...prev, ...(res.items || []).filter((x) => !seen.has(x.id))], cursor: res.next_cursor || null };
      setItems(latest.current.items);
      setCursor(latest.current.cursor);
    } catch (e) {
      if (id !== req.current) return;
      if (more) toast(errorText(e), "error");
      else setError(e);
    } finally {
      if (id === req.current) setLoading(false);
    }
  }, [versionId, sort, type, level, prefs.civitaiHost]);

  useEffect(() => {
    latest.current = { items: null, cursor: null };
    pending.current = null;
    setItems(null);
    setCursor(null);
    load(false);
  }, [load]);

  // One "next page" at a time, shared by scrolling and the viewer.
  const loadMore = useCallback(() => {
    if (!latest.current.cursor) return Promise.resolve();
    if (!pending.current) pending.current = load(true).finally(() => { pending.current = null; });
    return pending.current;
  }, [load]);

  return { items, cursor, loading, error, loadMore, reload: () => load(false), latest };
}

export function ModelGallery({ modelId, versionId }) {
  ensureGalleryStyles();
  const prefs = useStore((s) => s.prefs);
  const cacheKey = ["civitai", prefs.civitaiHost, String(modelId), String(versionId ?? "")];
  const [info, setInfo] = useState(() => readDiscover(cacheKey));
  const [sort, setSort] = useState("Most Reactions");
  const [type, setType] = useState(null);
  const [selected, setSelected] = useState(null);
  const [detail, setDetail] = useState(null);
  const [detailError, setDetailError] = useState(null);

  // The model's name and versions (Discover's cached model page; usually already loaded).
  useEffect(() => {
    if (info) return;
    loadDiscover(cacheKey, () => getJson(`/civicomfy/discover/model/${modelId}`, { version: versionId || undefined, host: prefs.civitaiHost }))
      .then(setInfo).catch(() => {});
  }, [modelId, versionId]);
  const vid = Number(versionId || info?.version?.id) || null;
  const list = useVersionImages(vid, sort, type);
  const items = list.items;

  useEffect(() => { if (items?.length && !items.some((x) => x.id === selected?.id)) setSelected(items[0]); }, [items]);
  useEffect(() => {
    if (!selected?.id) return undefined;
    let gone = false;
    setDetail(null);
    setDetailError(null);
    const t = setTimeout(() => loadImageDetail(selected.id).then((d) => !gone && setDetail(d)).catch((e) => !gone && setDetailError(e)), 120);
    return () => { gone = true; clearTimeout(t); };
  }, [selected?.id]);

  const model = info?.model || {};
  const versions = info?.versions || [];
  const toModel = () => navigate("discover", { model: modelId, version: versionId });
  const expand = () => {
    const all = list.latest.current.items || [];
    openImageViewer({ items: all, index: Math.max(0, all.findIndex((x) => x.id === selected?.id)),
      loadMore: () => list.loadMore().then(() => ({ items: list.latest.current.items || [], done: !list.latest.current.cursor })) });
  };

  let body;
  if (list.error) {
    body = html`<${EmptyState} icon="alert" tone="danger" title="Couldn't load this version's images" text=${errorText(list.error)}>
      <${Button} onClick=${list.reload}>Try again<//><//>`;
  } else if (!items) body = html`<${MasonrySkeleton} />`;
  else if (!items.length) {
    body = html`<${EmptyState} icon="image" title="No images"
      text=${prefs.hideMature ? "Nothing at your mature-content setting. Change it in Settings." : "Civitai has no images for this version yet."} />`;
  } else {
    body = html`<${Masonry} items=${items} selectedId=${selected?.id} onPick=${setSelected} onHover=${prefetchDetail} onMore=${list.loadMore}
      hasMore=${!!list.cursor} loading=${list.loading} />`;
  }

  return html`<div class="cv-view">
    <${ViewHeader} back=${{ label: model.name || "Model", onClick: toModel }} title="Images" />
    <div class="cvg">
      <div class="cvg-main">
        <div class="cvg-filters">
          ${versions.length > 1 ? html`<${ChipSelect} k="Version" value=${vid} clearable=${false} filterable
            options=${versions.map((v) => ({ value: v.id, label: v.name, hint: v.base_model }))}
            onChange=${(v) => v && v !== vid && navigate("discover", { model: modelId, version: v, gallery: 1 })} />` : null}
          <${ChipSelect} k="Sort" value=${sort} options=${SORTS} clearable=${false} onChange=${(v) => v && setSort(v)} />
          <${ChipSelect} k="Type" value=${type} options=${TYPES} anyLabel="All" onChange=${(v) => setType(v || null)} />
          <span class="cv-spacer"></span>
          ${items?.length ? html`<span class="cv-tiny cv-muted">${items.length}${list.cursor ? "+" : ""} loaded</span>` : null}
          ${prefs.hideMature ? html`<span class="cv-tiny cv-muted" title="Change it in Settings">Hiding X and XXX</span>` : null}
        </div>
        <div class="cvg-scroll">${body}</div>
      </div>
      <aside class="cvg-aside" aria-label="Image details">
        ${selected ? html`<${Detail} detail=${detail && detail.id === selected.id ? detail : null} preview=${selected} error=${detailError}
            onRetry=${() => { forgetDetail(selected.id); setSelected({ ...selected }); }}
            onRefresh=${() => setTimeout(() => { forgetDetail(selected.id); loadImageDetail(selected.id).then(setDetail).catch(() => {}); }, 1500)}
            onExpand=${expand} />`
          : html`<div class="cvg-empty-aside"><${EmptyState} icon="image" title="Pick an image"
              text="See its prompt, settings and the models that made it." /></div>`}
      </aside>
    </div>
  </div>`;
}
