// 3D files: ComfyUI's own viewer instead of a vendored three.js.
//   openIn3DViewer({filename, subfolder, type})  adds a "Load 3D" node to the canvas showing that file
//   is3DFile(name)                                .glb/.gltf/.obj/.ply/.stl/.fbx/.usdz
// For Create's 3D results and session D's Civitai 3D outputs once they're saved into the output folder.
import { app, api } from "../comfy.js";
import { actions } from "../store.js";
import { closeAllOverlays } from "../components/overlay.js";

export const MODEL_3D_EXT = /\.(glb|gltf|obj|ply|stl|fbx|usdz)$/i;

export function is3DFile(name) {
  return MODEL_3D_EXT.test(String(name || ""));
}

/** "sub/name.glb [output]": how Load3D names a file outside input/3d (its own folder needs no annotation). */
export function annotatedPath(file) {
  if (!file?.filename) return "";
  const sub = String(file.subfolder || "").replace(/^\/+|\/+$/g, "");
  const name = sub ? `${sub}/${file.filename}` : file.filename;
  const type = file.type || "output";
  return type === "input" ? name : `${name} [${type}]`;
}

/** A /view URL for a local file ({filename, subfolder, type}). */
export function fileUrl(file) {
  const q = new URLSearchParams({ filename: file.filename, subfolder: file.subfolder || "", type: file.type || "output" });
  return api.apiURL(`/view?${q.toString()}`);
}

function liteGraph() {
  return globalThis.LiteGraph || window.LiteGraph || null;
}

/**
 * Put ComfyUI's "Load 3D" node on the canvas with this file, select it and bring it into view, then close the
 * Civicomfy window. Returns the node, or throws an Error the caller can show.
 */
export function openIn3DViewer(file, { title = null, close = true } = {}) {
  if (!file?.filename || !["input", "output", "temp"].includes(file.type || "output")) {
    throw new Error("Save the 3D model into ComfyUI's output folder first.");
  }
  const LG = liteGraph();
  const graph = app?.canvas?.graph || app?.graph;
  if (!LG || !graph) throw new Error("The canvas isn't ready yet.");
  const node = LG.createNode("Load3D");
  if (!node) throw new Error("This ComfyUI has no Load 3D node (update ComfyUI).");
  const canvas = app.canvas;
  const [cx, cy] = canvas?.ds ? [(-canvas.ds.offset[0] + (canvas.canvas?.width || 1200) / 2 / canvas.ds.scale) - 150,
    (-canvas.ds.offset[1] + (canvas.canvas?.height || 800) / 2 / canvas.ds.scale) - 300] : [100, 100];
  node.pos = [Math.round(cx), Math.round(cy)];
  if (title) node.title = title;
  graph.add(node);
  const widget = node.widgets?.find((w) => w.name === "model_file");
  if (!widget) throw new Error("The Load 3D node has no model_file input in this ComfyUI version.");
  widget.value = annotatedPath(file);
  widget.callback?.(widget.value, canvas, node);
  canvas?.selectNode?.(node);
  canvas?.centerOnNode?.(node);
  graph.setDirtyCanvas?.(true, true);
  if (close) {
    closeAllOverlays();
    actions.close();
  }
  return node;
}
