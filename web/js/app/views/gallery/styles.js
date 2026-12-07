// Gallery view styles (session D). Only --cv-* tokens; dark overlays on images are the one allowed exception.
const CSS = `
.cvg { flex: 1; min-height: 0; display: flex; }
.cvg-main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.cvg-filters { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 10px 16px; border-bottom: 1px solid var(--cv-border); }
.cvg-scroll { flex: 1; min-height: 0; overflow: auto; padding: 14px 16px; }
.cvg-masonry { display: grid; gap: 10px; grid-auto-rows: 8px; align-content: start; }
.cvg-tile { position: relative; border: 2px solid transparent; border-radius: 12px; padding: 0; background: var(--cv-muted);
  overflow: hidden; cursor: pointer; display: block; width: 100%; text-align: left; }
.cvg-tile:focus-visible { outline: 2px solid var(--cv-ring, var(--cv-primary)); outline-offset: 1px; }
.cvg-tile[aria-current="true"] { border-color: var(--cv-primary); }
.cvg-tile .cv-thumb { width: 100%; height: 100%; border-radius: 10px; }
.cvg-tile-foot { position: absolute; left: 0; right: 0; bottom: 0; display: flex; gap: 4px; padding: 8px; pointer-events: none;
  align-items: flex-end; }
.cvg-pill { font-size: 11px; font-weight: 600; background: rgb(0 0 0 / 0.6); color: #fff; border-radius: 9999px; padding: 2px 8px;
  display: inline-flex; align-items: center; gap: 4px; }
.cvg-aside { width: 360px; flex-shrink: 0; border-left: 1px solid var(--cv-border); display: flex; flex-direction: column; min-height: 0; }
.cvg-aside-body { flex: 1; min-height: 0; overflow: auto; padding: 16px; display: flex; flex-direction: column; gap: 14px; }
.cvg-aside-foot { padding: 12px 16px 16px; border-top: 1px solid var(--cv-border); display: flex; flex-direction: column; gap: 8px; }
.cvg-aside-body > * { flex-shrink: 0; }
.cvg-hero { border-radius: 10px; overflow: hidden; background: var(--cv-muted); height: 260px; }
.cvg-hero .cv-thumb { width: 100%; height: 100%; }
.cvg-hero--zoom { cursor: zoom-in; position: relative; }
.cvg-hero-zoom { position: absolute; right: 8px; top: 8px; z-index: 3; width: 28px; height: 28px; border-radius: 9999px;
  background: rgb(0 0 0 / 0.55); color: #fff; display: flex; align-items: center; justify-content: center; font-size: 14px;
  pointer-events: none; }
.cvg-hero img { object-fit: contain !important; }
.cvg-prompt { margin: 0; line-height: 1.5; background: var(--cv-secondary); border-radius: 8px; padding: 8px 10px; white-space: pre-wrap;
  word-break: break-word; max-height: 168px; overflow: auto; user-select: text; }
.cvg-settings { font-size: 11.5px; color: var(--cv-muted-fg); line-height: 1.6; }
.cvg-res { display: flex; align-items: flex-start; gap: 10px; padding: 10px 12px; border-radius: 10px; border: 1px solid var(--cv-border);
  background: color-mix(in srgb, var(--cv-fg) 2%, transparent); }
.cvg-res-body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 5px; }
.cvg-res-name { font-size: 13px; font-weight: 500; color: var(--cv-fg); line-height: 1.35; text-align: left; background: none; border: 0;
  padding: 0; font-family: inherit; overflow-wrap: anywhere; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden; }
button.cvg-res-name { cursor: pointer; }
button.cvg-res-name:hover { text-decoration: underline; text-underline-offset: 2px; }
.cvg-res-tags { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.cvg-res-tag { font-size: 10.5px; font-weight: 600; padding: 1px 7px; border-radius: 9999px; background: var(--cv-secondary);
  color: var(--cv-muted-fg); white-space: nowrap; }
.cvg-res-meta { font-size: 11.5px; color: var(--cv-muted-fg); max-width: 100%; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cvg-res-foot { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 1px; }
.cvg-act { display: inline-flex; align-items: center; height: 22px; padding: 0 8px; border-radius: 6px; border: 0; font-size: 11.5px;
  font-weight: 600; color: var(--cv-fg); background: color-mix(in srgb, var(--cv-fg) 8%, transparent); cursor: pointer;
  text-decoration: none; font-family: inherit; }
.cvg-act:hover { background: color-mix(in srgb, var(--cv-fg) 15%, transparent); }
.cvg-res-state { font-size: 12px; font-weight: 600; white-space: nowrap; }
.cvg-res-state--success { color: var(--cv-success); }
.cvg-res-state--warning { color: var(--cv-warning); }
.cvg-res-state--muted { color: var(--cv-muted-fg); }
.cvg-res-state--danger { color: var(--cv-destructive); }
.cvg-linkbtn { display: inline-flex; align-items: center; height: 22px; padding: 0 8px; border-radius: 6px; border: 0; font-size: 11.5px;
  font-weight: 600; color: var(--cv-fg); background: color-mix(in srgb, var(--cv-fg) 8%, transparent); cursor: pointer; font-family: inherit; }
.cvg-linkbtn:hover { background: color-mix(in srgb, var(--cv-fg) 15%, transparent); }
.cvg-who { display: flex; align-items: center; gap: 8px; }
.cvg-empty-aside { flex: 1; display: flex; align-items: center; justify-content: center; padding: 24px; }
.cvg-more { display: flex; justify-content: center; padding: 16px 0 4px; }
`;

let injected = false;
export function ensureGalleryStyles() {
  if (injected || typeof document === "undefined") return;
  injected = true;
  const el = document.createElement("style");
  el.dataset.civicomfy = "session-d-gallery";
  el.textContent = CSS;
  document.head.appendChild(el);
}
