// Masonry grid for gallery images (session D): CSS grid with 8 px rows, each tile spans rows by its aspect ratio.
import { html, useState, useEffect, useRef } from "../../html.js";
import { Thumb, Icon } from "../../components/index.js";

const ROW = 8;
const GAP = 10;
const MIN_COL = 190;

function useColumns(ref) {
  const [layout, setLayout] = useState({ cols: 4, colWidth: 200 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    const measure = () => {
      const w = el.clientWidth || 800;
      const cols = Math.max(1, Math.floor((w + GAP) / (MIN_COL + GAP)));
      setLayout({ cols, colWidth: (w - GAP * (cols - 1)) / cols });
    };
    measure();
    if (typeof ResizeObserver === "undefined") return undefined;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return layout;
}

function span(item, colWidth) {
  const ratio = item.width && item.height ? item.height / item.width : 1.25;
  const h = Math.min(Math.max(colWidth * ratio, 120), colWidth * 2.2);
  return Math.max(1, Math.ceil((h + GAP) / (ROW + GAP)));
}

/** onPick(item): select (click and arrow keys, Gallery's detail panel). onActivate(item): when set, a click or Enter
 * opens the item instead, and arrow keys only move focus. */
export function Masonry({ items, selectedId, onPick, onActivate = null, onHover = null, onMore, hasMore, loading }) {
  const ref = useRef(null);
  const sentinel = useRef(null);
  const { cols, colWidth } = useColumns(ref);
  useEffect(() => {
    if (!hasMore || !sentinel.current || typeof IntersectionObserver === "undefined") return undefined;
    const io = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting) && !loading) onMore?.();
    }, { rootMargin: "600px" });
    io.observe(sentinel.current);
    return () => io.disconnect();
  }, [hasMore, loading, onMore]);
  const onKey = (e, i) => {
    const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: cols, ArrowUp: -cols }[e.key];
    if (!step) return;
    e.preventDefault();
    const next = items[Math.max(0, Math.min(items.length - 1, i + step))];
    if (next) {
      if (!onActivate) onPick(next);
      ref.current?.querySelector(`[data-id="${next.id}"]`)?.focus();
    }
  };
  return html`<div>
    <div ref=${ref} class="cvg-masonry" role="list" aria-label="Images"
      style=${`grid-template-columns:repeat(${cols},minmax(0,1fr))`}>
      ${items.map((it, i) => html`<button type="button" role="listitem" key=${it.id} data-id=${it.id} class="cvg-tile"
          aria-current=${it.id === selectedId ? "true" : "false"} style=${`grid-row:span ${span(it, colWidth)}`}
          aria-label=${`Image by ${it.username || "unknown"}${it.base_model ? `, ${it.base_model}` : ""}${it.has_workflow ? ", has a ComfyUI workflow" : ""}`}
          onClick=${() => (onActivate || onPick)(it)} onKeyDown=${(e) => onKey(e, i)}
          onPointerEnter=${onHover ? () => onHover(it) : undefined}>
        <${Thumb} src=${it.thumb || it.url} type=${it.type === "audio" ? "image" : it.type} nsfwLevel=${it.nsfw_level} revealKey=${`gal-${it.id}`}
          width=${450} height="100%" />
        ${it.type === "video" || it.type === "audio" || it.has_workflow ? html`<span class="cvg-tile-foot">
          ${it.type === "video" ? html`<span class="cvg-pill"><${Icon} name="play" size=${10} />Video</span>` : null}
          ${it.type === "audio" ? html`<span class="cvg-pill"><${Icon} name="play" size=${10} />Audio</span>` : null}
          ${it.has_workflow ? html`<span class="cvg-pill"><${Icon} name="workflows" size=${11} />Workflow</span>` : null}
        </span>` : null}
      </button>`)}
    </div>
    ${hasMore ? html`<div ref=${sentinel} class="cvg-more"><button type="button" class="cv-btn" disabled=${loading}
      onClick=${() => onMore?.()}>${loading ? "Loading…" : "Load more"}</button></div>` : null}
  </div>`;
}

export function MasonrySkeleton() {
  const ref = useRef(null);
  const { cols } = useColumns(ref);
  const heights = [26, 18, 22, 30, 20, 24, 28, 18, 22, 26, 20, 24];
  return html`<div ref=${ref} class="cvg-masonry" aria-hidden="true" style=${`grid-template-columns:repeat(${cols},minmax(0,1fr))`}>
    ${heights.map((h, i) => html`<div key=${i} class="cv-skeleton" style=${`grid-row:span ${h};border-radius:12px`}></div>`)}
  </div>`;
}
