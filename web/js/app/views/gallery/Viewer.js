// Full image viewer, like Civitai's: the image (or video) large on a dark stage, previous / next through the list it
// was opened from, and the Gallery detail panel beside it (creator, prompt, settings, "Made with", download missing,
// open workflow, remix). openImageViewer({items, index, actions}) from anywhere; Esc / ← / → work.
import { html, useState, useEffect, useRef } from "../../html.js";
import { IconButton, Button, Thumb, EmptyState, showDialog, useLayer, civitaiImageUrl } from "../../components/index.js";
import { store, useStore } from "../../store.js";
import { getJson, errorText } from "../../api.js";
import { Detail } from "./Detail.js";
import { ensureGalleryStyles } from "./styles.js";

const CSS = `
.cvv { position: fixed; inset: 0; z-index: 1150; display: flex; background: rgb(8 8 10); color: var(--cv-fg); }
.cvv-stage { flex: 1; min-width: 0; position: relative; display: flex; flex-direction: column; }
.cvv-top { display: flex; align-items: center; gap: 8px; padding: 12px 16px; z-index: 2; }
.cvv-count { font-size: 12px; color: var(--cv-muted-fg); font-variant-numeric: tabular-nums; }
.cvv-media { flex: 1; min-height: 0; position: relative; display: flex; align-items: center; justify-content: center; padding: 0 64px 24px; }
.cvv-frame { position: relative; max-width: 100%; max-height: 100%; height: 100%; width: 100%; display: flex; align-items: center;
  justify-content: center; }
.cvv-frame .cv-thumb { background: transparent; width: 100%; height: 100%; }
.cvv-frame .cv-thumb > img, .cvv-frame .cv-thumb > video { object-fit: contain; }
.cvv-low { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; } /* the thumbnail, under the full image while it loads */
.cvv-nav { position: absolute; top: 50%; transform: translateY(-50%); width: 44px; height: 44px; border-radius: 9999px; border: 0;
  background: rgb(255 255 255 / 0.08); color: #fff; display: flex; align-items: center; justify-content: center; cursor: pointer; z-index: 2; }
.cvv-nav:hover { background: rgb(255 255 255 / 0.16); }
.cvv-nav:disabled { opacity: .25; cursor: default; }
.cvv-prev { left: 12px; } .cvv-next { right: 12px; }
.cvv-side { width: 420px; flex-shrink: 0; display: flex; flex-direction: column; min-height: 0; background: var(--cv-bg, #161616);
  border-left: 1px solid var(--cv-border); }
.cvv-side .cvg-aside-body { padding: 18px; }
.cvv--noside .cvv-side { display: none; }
@media (max-width: 900px) { .cvv-side { width: 340px; } .cvv-media { padding: 0 52px 16px; } }
`;
let injected = false;
function ensureStyles() {
  ensureGalleryStyles();
  if (injected || typeof document === "undefined") return;
  injected = true;
  const el = document.createElement("style");
  el.dataset.civicomfy = "image-viewer";
  el.textContent = CSS;
  document.head.appendChild(el);
}

// Image details, shared by the viewer and kept for the session: reopening or stepping back is instant.
const details = new Map();
const pending = new Map();
function loadDetail(id) {
  if (details.has(id)) return Promise.resolve(details.get(id));
  if (pending.has(id)) return pending.get(id);
  const p = getJson(`/civicomfy/gallery/image/${id}`, { civitai_host: store.get().prefs.civitaiHost })
    .then((d) => { details.set(id, d); if (details.size > 200) details.delete(details.keys().next().value); return d; })
    .finally(() => pending.delete(id));
  pending.set(id, p);
  return p;
}
export function forgetDetail(id) { details.delete(id); }
export const loadImageDetail = loadDetail;
/** Fetch an image's details ahead of a click (tile hover): only after the pointer rests 150 ms, and quietly. */
let hoverTimer = null;
export function prefetchDetail(it) {
  clearTimeout(hoverTimer);
  if (!it?.id || details.has(it.id) || pending.has(it.id)) return;
  hoverTimer = setTimeout(() => loadDetail(it.id).catch(() => {}), 150);
}

const isVideo = (it) => !!(it?.video || it?.type === "video");
const fullUrl = (it) => (isVideo(it) ? it.original || it.url : civitaiImageUrl(it.full || it.url, 1600));

function preload(it) {
  if (!it || isVideo(it)) return;
  const img = new Image();
  img.decoding = "async";
  img.referrerPolicy = "no-referrer";
  img.src = fullUrl(it);
}

function Viewer({ items: initial, start, close, actions, loadMore }) {
  ensureStyles();
  const [idx, setIdx] = useState(start);
  const [items, setItems] = useState(initial);
  const [more, setMore] = useState(!!loadMore);  // false once loadMore has nothing left
  const fetching = useRef(false);
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState(null);
  const [side, setSide] = useState(true);
  const ref = useRef(null);
  const it = items[idx] || {};
  const view = useStore((s) => `${s.view}|${s.open}`, (a, b) => a === b);
  const first = useRef(view);
  useEffect(() => { if (view !== first.current) close(); }, [view]);  // Remix, Discover links: leave the viewer
  useLayer(ref, { onEscape: close });

  const go = (d) => setIdx((i) => Math.min(items.length - 1, Math.max(0, i + d)));
  const onKey = (e) => {
    if (e.target?.closest?.("input, textarea, [contenteditable]")) return;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      e.stopPropagation();  // ComfyUI's canvas shortcuts don't get them
      go(e.key === "ArrowLeft" ? -1 : 1);
    }
  };
  // Keys go to the viewer, not to ComfyUI's canvas, which keeps focus otherwise.
  // ComfyUI hands focus back to its canvas (after the click that opened the viewer, and at other times): while the
  // viewer is open, focus that lands on the canvas or the bare page comes back here. Dialogs and menus opened over the
  // viewer keep theirs.
  useEffect(() => {
    const grab = () => ref.current?.focus({ preventScroll: true });
    const onFocusIn = (e) => {
      const t = e.target;
      if (!ref.current || ref.current.contains(t)) return;
      if (t === document.body || t?.tagName === "CANVAS" || t?.closest?.(".litegraph, .graph-canvas-container, #graph-canvas")) grab();
    };
    document.addEventListener("focusin", onFocusIn, true);
    grab();
    const timer = setTimeout(() => { if (!ref.current?.contains(document.activeElement)) grab(); }, 60);
    return () => { document.removeEventListener("focusin", onFocusIn, true); clearTimeout(timer); };
  }, []);

  useEffect(() => {
    let gone = false;
    setError(null);
    setDetail(it.id && details.has(it.id) ? details.get(it.id) : null);
    // Details only for the image you stop on: flicking through doesn't queue a lookup for every image passed.
    const timers = [];
    if (it.id) {
      const fetchIt = () => loadDetail(it.id).then((d) => { if (!gone) setDetail(d); }).catch((e) => { if (!gone) setError(e); });
      if (details.has(it.id) || pending.has(it.id)) fetchIt();
      else timers.push(setTimeout(fetchIt, 200));
    }
    // Near the end of what's loaded: ask the opener for the next page (a model page's images, say).
    if (more && !fetching.current && idx >= items.length - 3) {
      fetching.current = true;
      Promise.resolve(loadMore()).then((res) => {
        // {items: the whole list so far, done}: the opener's list may also have grown by its own scrolling.
        if (res?.items?.length > items.length) setItems(res.items);
        if (!res || res.done) setMore(false);
      }).catch(() => setMore(false)).finally(() => { fetching.current = false; });
    }
    preload(items[idx + 1]);
    preload(items[idx - 1]);
    // The next image's details once you've rested here: stepping forward then shows them at once.
    if (items[idx + 1]?.id) timers.push(setTimeout(() => !gone && loadDetail(items[idx + 1].id).catch(() => {}), 900));
    return () => { gone = true; timers.forEach(clearTimeout); };
  }, [idx]);

  const retry = () => { if (it.id) { forgetDetail(it.id); setError(null); loadDetail(it.id).then(setDetail).catch(setError); } };
  const page = detail?.page_url || (it.id ? `https://${store.get().prefs.civitaiHost || "civitai.com"}/images/${it.id}` : null);
  const low = isVideo(it) ? null : civitaiImageUrl(it.thumb || it.url, 450);

  return html`<div ref=${ref} class=${`cvv${side ? "" : " cvv--noside"}`} role="dialog" aria-modal="true" aria-label="Image viewer"
    tabindex="-1" style="outline:none" onKeyDown=${onKey}
    onPointerUp=${(e) => { if (!e.target.closest("button, a, input, textarea, video")) ref.current?.focus({ preventScroll: true }); }}>
    <div class="cvv-stage">
      <div class="cvv-top">
        <${IconButton} icon="x" label="Close (Esc)" onClick=${close} />
        ${items.length > 1 ? html`<span class="cvv-count">${idx + 1} / ${items.length}${more ? "+" : ""}</span>` : null}
        <span class="cv-spacer"></span>
        ${actions ? actions(it, close) : null}
        ${page ? html`<${Button} size="sm" href=${page} iconRight="external">Open on Civitai<//>` : null}
        <${IconButton} icon=${side ? "chevron-right" : "chevron-left"} label=${side ? "Hide details" : "Show details"}
          onClick=${() => setSide(!side)} />
      </div>
      <div class="cvv-media">
        ${items.length > 1 ? html`<button type="button" class="cvv-nav cvv-prev" aria-label="Previous (←)" disabled=${idx === 0}
          onClick=${() => go(-1)}>‹</button>` : null}
        <div class="cvv-frame" key=${idx}>
          ${low ? html`<img class="cvv-low" src=${low} alt="" aria-hidden="true" referrerpolicy="no-referrer" />` : null}
          <${Thumb} src=${fullUrl(it)} type=${isVideo(it) ? "video" : "image"} width=${1600} controls=${isVideo(it)}
            nsfwLevel=${it.nsfw_level} revealKey=${it.revealKey || (it.id ? `gal-${it.id}` : `img-${it.url}`)} style="background:none" />
        </div>
        ${items.length > 1 ? html`<button type="button" class="cvv-nav cvv-next" aria-label="Next (→)" disabled=${idx >= items.length - 1}
          onClick=${() => go(1)}>›</button>` : null}
      </div>
    </div>
    <aside class="cvv-side" aria-label="Image details">
      ${it.id ? html`<${Detail} detail=${detail} preview=${it} error=${error} onRetry=${retry} hero=${false}
          onRefresh=${() => setTimeout(() => { forgetDetail(it.id); loadDetail(it.id).then(setDetail).catch(() => {}); }, 1500)} />`
        : html`<div class="cvg-empty-aside"><${EmptyState} icon="image" title="No details for this image"
            text="Civitai didn't say which image this is. Open it on Civitai for its prompt and settings." /></div>`}
    </aside>
  </div>`;
}

/** Open the viewer on items[index]. items: [{id, url, full?, thumb?, video?/type, original?, nsfw_level, revealKey?}].
 * actions(item, close): extra buttons in the top bar. loadMore(): Promise of {items: the whole list so far, done},
 * asked for near the end. */
let viewerOpen = false;
export function openImageViewer({ items, index = 0, actions = null, loadMore = null }) {
  if (!items?.length || viewerOpen) return Promise.resolve();  // one viewer at a time
  viewerOpen = true;
  return showDialog((close) => html`<${Viewer} items=${items} start=${Math.max(0, Math.min(index, items.length - 1))}
    close=${() => close()} actions=${actions} loadMore=${loadMore} />`).finally(() => { viewerOpen = false; });
}
