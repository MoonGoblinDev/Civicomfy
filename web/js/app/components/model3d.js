// Model3DTile: a 3D result as a poster (or a mesh icon) with "Open in 3D viewer" and Download.
//   html`<${Model3DTile} file=${{filename, subfolder, type, format}} poster=${{filename, subfolder, type} | url} />`
// size "thumb" (a square card, no buttons) or "full" (poster plus actions). Uses ComfyUI's own 3D viewer.
// ensureFile: optional async () => {filename, subfolder, type}, for a file that isn't in ComfyUI's folders yet.
import { html, useState } from "../html.js";
import { Icon } from "./Icon.js";
import { Button } from "./core.js";
import { toast } from "./overlay.js";
import { fileUrl, openIn3DViewer } from "../lib/three_d.js";

function posterUrl(poster) {
  if (!poster) return null;
  if (typeof poster === "string") return poster;
  if (poster.url && !poster.filename) return poster.url;
  return poster.filename ? `${fileUrl(poster)}&preview=webp;80` : null;
}

export function Model3DTile({ file, poster = null, size = "full", url = null, title = null, ensureFile = null }) {
  const [broken, setBroken] = useState(false);
  const [busy, setBusy] = useState(false);
  const src = broken ? null : posterUrl(poster);
  const fmt = (file?.format || String(file?.filename || "").split(".").pop() || "glb").toUpperCase();
  const href = url || (file?.filename ? fileUrl(file) : null);
  const open = async () => {
    try {
      let f = file;
      if (ensureFile) {  // e.g. a Civitai result: saved into the output folder first
        setBusy(true);
        f = await ensureFile();
      }
      openIn3DViewer(f, { title });
      toast(`Opened ${f.filename} in ComfyUI's 3D viewer`, "success", { duration: 2500 });
    } catch (e) {
      toast(e?.message || String(e), "error");
    } finally {
      setBusy(false);
    }
  };
  const art = html`<div class="cv3d-art">
    ${src ? html`<img src=${src} alt="" loading="lazy" onError=${() => setBroken(true)} />`
      : html`<div class="cv3d-icon"><${Icon} name="box" size=${size === "thumb" ? 26 : 44} strokeWidth=${1.6} /></div>`}
    <span class="cv-badge cv-badge--overlay cv3d-badge"><${Icon} name="box" size=${11} />${fmt}</span>
  </div>`;
  return html`<div class=${`cv3d cv3d--${size}`}>
    <style>${CSS}</style>
    ${art}
    ${size !== "thumb" ? html`<div class="cv-row cv-wrap cv3d-actions">
      <span class="cv-mono cv-small cv-ellipsis cv-grow" title=${file?.filename}>${file?.filename}</span>
      <${Button} size="sm" variant="primary" icon="box" busy=${busy} onClick=${open}>Open in 3D viewer<//>
      ${href ? html`<${Button} size="sm" icon="download" href=${href} download=${file?.filename}>Download<//>` : null}
    </div>` : null}
  </div>`;
}

const CSS = `
.cv3d { display: flex; flex-direction: column; gap: 10px; width: 100%; height: 100%; min-width: 0; }
.cv3d-art { position: relative; flex: 1; min-height: 0; border-radius: 10px; overflow: hidden;
  background: color-mix(in srgb, var(--cv-primary) 10%, var(--cv-muted)); display: flex; align-items: center; justify-content: center; }
.cv3d--thumb .cv3d-art { border-radius: inherit; }
.cv3d--full .cv3d-art { min-height: 280px; }
.cv3d-art img { width: 100%; height: 100%; object-fit: contain; display: block; }
.cv3d-icon { color: var(--cv-muted-fg); display: flex; }
.cv3d-badge { position: absolute; left: 8px; bottom: 8px; gap: 4px; }
.cv3d-actions { gap: 8px; }
`;
