// Create modes, browser side (session C framework).
//
// A mode may ship `views/create/modes/<file>.js` (file: video, audio, three_d, upscale, background) with
//   export default { id: "video", Panel?: Component, renderers?: { [kind]: Component } }
// Panel gets {schema, mode, form, setForm, target, resolved} and replaces the generic panel (generic.js), which
// renders MODE.form_fields. renderers draw a result of that kind in the queue and the image view and get
// {job, index, output, url, size: "thumb" | "full"}. Without a module, the generic panel and the built-in
// renderers (image, video, audio, a 3D download tile) are used.
import { useEffect, useState } from "../../../html.js";

const FILES = { "3d": "three_d" };
const loaded = new Map();          // mode id -> module default (or null when there is none)
const renderers = new Map();       // kind -> Component
const subs = new Set();

export function registerKindRenderer(kind, Component) {
  renderers.set(kind, Component);
  subs.forEach((fn) => fn());
}

export function kindRenderer(kind) {
  return renderers.get(kind) || null;
}

/** Load the browser modules of every mode the schema lists (once). Missing files are fine. */
export async function loadModeModules(schema) {
  const ids = (schema?.modes || []).map((m) => m.id).filter((id) => !loaded.has(id));
  await Promise.all(ids.map(async (id) => {
    try {
      const mod = (await import(`./${FILES[id] || id}.js`)).default || null;
      loaded.set(id, mod);
      for (const [kind, comp] of Object.entries(mod?.renderers || {})) registerKindRenderer(kind, comp);
    } catch (e) {
      loaded.set(id, null);
      if (!/Failed to fetch|Importing a module script failed|404/.test(String(e?.message || e))) {
        console.warn(`[Civicomfy] Create mode ${id}: its panel didn't load; using the generic one.`, e);
      }
    }
  }));
  subs.forEach((fn) => fn());
}

export function modePanel(id) {
  return loaded.get(id)?.Panel || null;
}

/** Re-render when mode modules or renderers arrive. */
export function useModesVersion() {
  const [n, setN] = useState(0);
  useEffect(() => {
    const fn = () => setN((x) => x + 1);
    subs.add(fn);
    return () => subs.delete(fn);
  }, []);
  return n;
}

export function modeOf(schema, form) {
  const t = form?.type || "image";
  if (t === "image") return null;
  return (schema?.modes || []).find((m) => m.id === t) || null;
}

export function modeEcosystem(mode, form) {
  const ecos = mode?.ecosystems || [];
  return ecos.find((e) => e.id === form?.ecosystem) || ecos[0] || null;
}
