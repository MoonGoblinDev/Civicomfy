"""Form -> ComfyUI graph (2.0 Create). OWNER: session C.

`build(form, files)` returns the API graph ("prompt") for a normalized form (see create/form.py) and the concrete
file names the resolver picked (`files`, see below). SD1 / SDXL / Pony / Illustrious / NoobAI use the core-node
builder here; the newer families use the template recipes in create/templates.py. `to_ui(prompt, object_info)`
turns an API graph into a UI workflow for "Open as workflow" and for the PNG's `workflow` chunk.

`files` (all names are ComfyUI-relative file names, as the loader nodes take them):
    {"recipe": "sd" | "flux1_dev" | "flux2_klein_4b" | ...,   # which recipe / variant
     "checkpoint": "x.safetensors",          # CheckpointLoaderSimple (SD family, all-in-one checkpoints)
     "unet": "x.safetensors" | [high, low],  # UNETLoader (template families)
     "clip": ["a.safetensors", ...],         # text encoders (template families)
     "vae": "ae.safetensors",                # the family's VAE (template families)
     "vae_override": "y.safetensors" | None, # the form's VAE choice
     "loras": [{"name": "l.safetensors", "strength": 0.8}],
     "embeddings": [{"name": "easynegative", "triggers": ["easynegative"], "negative": bool}],
     "controlnets": [{"name": "cn.safetensors", "union_type": "openpose" | None}],  # one per form.control_nets
     "save_prefix": "Civicomfy/create"}
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import templates
from .templates import Graph, image_ref, model_clip_loras, save_node, _denoise, _qty, _seed
from .samplers import to_comfy

CORE_ECOSYSTEMS = ("sd1", "sdxl", "pony", "illustrious", "noobai")

# ControlNet preprocessors. "none" means the image is already a control map; "canny" runs ComfyUI's own Canny
# node; the others run comfyui_controlnet_aux's AIO_Preprocessor with the named preprocessor class.
PREPROCESSORS: Dict[str, Dict[str, Any]] = {
    "none": {"label": "None (already processed)", "aux": None, "union": "auto"},
    "canny": {"label": "Canny", "aux": None, "core": "Canny", "union": "canny/lineart/anime_lineart/mlsd"},
    "depth": {"label": "Depth (Depth Anything V2)", "aux": "DepthAnythingV2Preprocessor", "union": "depth"},
    "depth_midas": {"label": "Depth (MiDaS)", "aux": "MiDaS-DepthMapPreprocessor", "union": "depth"},
    "openpose": {"label": "OpenPose", "aux": "OpenposePreprocessor", "union": "openpose"},
    "dwpose": {"label": "DWPose", "aux": "DWPreprocessor", "union": "openpose"},
    "lineart": {"label": "Lineart", "aux": "LineArtPreprocessor", "union": "canny/lineart/anime_lineart/mlsd"},
    "lineart_anime": {"label": "Lineart (anime)", "aux": "AnimeLineArtPreprocessor",
                      "union": "canny/lineart/anime_lineart/mlsd"},
    "scribble": {"label": "Scribble", "aux": "ScribblePreprocessor", "union": "hed/pidi/scribble/ted"},
    "softedge": {"label": "Soft edge (HED)", "aux": "HEDPreprocessor", "union": "hed/pidi/scribble/ted"},
    "mlsd": {"label": "M-LSD lines", "aux": "M-LSDPreprocessor", "union": "canny/lineart/anime_lineart/mlsd"},
    "normal": {"label": "Normal map", "aux": "BAE-NormalMapPreprocessor", "union": "normal"},
    "tile": {"label": "Tile", "aux": "TilePreprocessor", "union": "tile"},
}
AUX_PACK = "comfyui_controlnet_aux"
AUX_NODE = "AIO_Preprocessor"

# ecosystem -> recipe builder key for the template families.
TEMPLATE_RECIPES = {
    "flux1": "flux1", "flux1_kontext": "flux1_kontext", "flux2_klein_4b": "flux2_klein",
    "flux2_klein_9b": "flux2_klein", "z_image": "z_image", "anima": "anima", "chroma": "chroma", "ernie": "ernie", "krea2": "krea2", "minimax_h3_image": "minimax_h3_image", "qwen_image": "qwen_image",
    "wan22_5b": "wan22_5b", "wan22_a14b": "wan22_a14b",
}


# 2026 open families (create/templates_2026.py): one builder per eco, picking its recipe from the plan.
from . import templates_2026 as _T26  # noqa: E402
templates.BUILDERS.update(_T26.BUILDERS)
TEMPLATE_RECIPES.update({eco: eco for eco in _T26.BUILDERS})


class BuildError(ValueError):
    """The form can't be turned into a graph (missing source image, unsupported ecosystem...)."""


# ------------------------------------------------------------------------------------------------
# embeddings
# ------------------------------------------------------------------------------------------------
def apply_embeddings(prompt: str, negative: str, embeddings: List[dict]) -> Tuple[str, str]:
    """Write each embedding as `embedding:<name>`: replace its trigger words where the user typed them, else add
    it to the negative prompt (negative embeddings) or the end of the prompt."""
    for emb in embeddings or []:
        name = str(emb.get("name") or "").strip()
        if not name:
            continue
        token = f"embedding:{name}"
        triggers = [t for t in (emb.get("triggers") or []) if isinstance(t, str) and t.strip()]
        triggers = sorted({t.strip() for t in triggers + [name]}, key=len, reverse=True)
        already = re.compile(r"embedding:" + re.escape(name) + r"(?![\w.-])", re.IGNORECASE)
        found = bool(already.search(prompt) or already.search(negative))
        for t in ([] if found else triggers):
            rx = re.compile(r"(?<![\w:])" + re.escape(t) + r"(?![\w])", re.IGNORECASE)
            if rx.search(prompt):
                prompt, found = rx.sub(lambda _m: token, prompt), True
            if rx.search(negative):
                negative, found = rx.sub(lambda _m: token, negative), True
        if not found:
            if emb.get("negative"):
                negative = f"{negative}, {token}" if negative.strip() else token
            else:
                prompt = f"{prompt}, {token}" if prompt.strip() else token
    return prompt, negative


# ------------------------------------------------------------------------------------------------
# core builder: SD1 / SDXL / Pony / Illustrious / NoobAI
# ------------------------------------------------------------------------------------------------
def build_core(form: dict, files: dict) -> Graph:
    """CheckpointLoaderSimple -> LoraLoader x N -> CLIPSetLastLayer (SD1) -> CLIPTextEncode x2 (embeddings as
    embedding:name) -> EmptyLatentImage, or LoadImage + VAEEncode for a Variation -> ControlNetApplyAdvanced x N ->
    KSampler -> (VAELoader) VAEDecode -> SaveImage."""
    if not files.get("checkpoint"):
        raise BuildError("No checkpoint chosen.")
    if form.get("operation") == "editImage":
        raise BuildError("Edit isn't available for this ecosystem.")
    g = Graph()
    ck = g.add("CheckpointLoaderSimple", title="Checkpoint", ckpt_name=files["checkpoint"])
    model, clip, vae = Graph.o(ck, 0), Graph.o(ck, 1), Graph.o(ck, 2)
    model, clip = model_clip_loras(g, model, clip, files.get("loras"))
    clip_skip = form.get("clip_skip")
    if form.get("ecosystem") == "sd1" and clip_skip and int(clip_skip) > 1:
        clip = Graph.o(g.add("CLIPSetLastLayer", clip=clip, stop_at_clip_layer=-int(clip_skip)))
    if files.get("vae_override"):
        vae = Graph.o(g.add("VAELoader", title="VAE", vae_name=files["vae_override"]))
    prompt, negative = apply_embeddings(str(form.get("prompt") or ""), str(form.get("negative_prompt") or ""),
                                        files.get("embeddings") or [])
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=prompt, clip=clip))
    neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt", text=negative, clip=clip))

    for i, cn in enumerate(form.get("control_nets") or []):
        cn_file = (files.get("controlnets") or [None] * (i + 1))[i] if i < len(files.get("controlnets") or []) else None
        if not cn_file:
            raise BuildError("A ControlNet has no model.")
        ref = image_ref(cn.get("image"))
        if not ref:
            raise BuildError("A ControlNet has no image.")
        img = Graph.o(g.add("LoadImage", title=f"ControlNet image {i + 1}", image=ref))
        pre = PREPROCESSORS.get(str(cn.get("preprocessor") or "none"), PREPROCESSORS["none"])
        if pre.get("core") == "Canny":
            img = Graph.o(g.add("Canny", image=img, low_threshold=0.4, high_threshold=0.8))
        elif pre.get("aux"):
            img = Graph.o(g.add(AUX_NODE, image=img, preprocessor=pre["aux"],
                                resolution=int(cn.get("resolution") or 512)))
        net = Graph.o(g.add("ControlNetLoader", control_net_name=cn_file["name"]))
        if cn_file.get("union_type"):
            union = pre.get("union") if cn_file["union_type"] == "auto" else cn_file["union_type"]
            net = Graph.o(g.add("SetUnionControlNetType", control_net=net, type=union or "auto"))
        applied = g.add("ControlNetApplyAdvanced", positive=pos, negative=neg, control_net=net, image=img,
                        strength=float(cn.get("weight", 1.0)), start_percent=float(cn.get("start", 0.0)),
                        end_percent=float(cn.get("end", 1.0)), vae=vae)
        pos, neg = Graph.o(applied, 0), Graph.o(applied, 1)

    if form.get("operation") == "createVariant":
        img = g.add("LoadImage", title="Source image", image=image_ref(form.get("image")) or _missing_image())
        scaled = g.add("ImageScale", image=Graph.o(img), upscale_method="lanczos", width=int(form["width"]),
                       height=int(form["height"]), crop="center")
        latent = Graph.o(g.add("VAEEncode", pixels=Graph.o(scaled), vae=vae))
        if _qty(form) > 1:
            latent = Graph.o(g.add("RepeatLatentBatch", samples=latent, amount=_qty(form)))
        denoise = _denoise(form)
    else:
        latent = Graph.o(g.add("EmptyLatentImage", width=int(form["width"]), height=int(form["height"]),
                               batch_size=_qty(form)))
        denoise = 1.0
    sampler, scheduler = to_comfy(form.get("sampler"), form.get("scheduler"), default=("euler_ancestral", "normal"))
    ks = g.add("KSampler", model=model, seed=_seed(form), steps=int(form.get("steps") or 25),
               cfg=float(form.get("cfg_scale") if form.get("cfg_scale") is not None else 7.0),
               sampler_name=sampler, scheduler=scheduler, positive=pos, negative=neg, latent_image=latent,
               denoise=float(denoise))
    dec = g.add("VAEDecode", samples=Graph.o(ks), vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


def _missing_image():
    raise BuildError("Variation needs a source image.")


# ------------------------------------------------------------------------------------------------
# dispatch
# ------------------------------------------------------------------------------------------------
def build(form: dict, files: dict) -> Dict[str, Any]:
    """-> {"prompt": api_graph, "output_node": id, "output_nodes": [ids]}. Raises BuildError.
    Forms of other Create types (video, audio...) are built by their mode's build_graph."""
    from . import modes as M
    mode = M.mode_of(form)
    if mode:
        try:
            built = dict(mode.build_graph(form, files) or {})
        except BuildError:
            raise
        except ValueError as e:
            raise BuildError(str(e))
        if not built.get("prompt"):
            raise BuildError(f"{mode.MODE['label']} returned no graph.")
        outs = built.get("output_nodes") or [nid for nid, n in built["prompt"].items()
                                             if str(n.get("class_type", "")).startswith(("Save", "Preview"))]
        built["output_nodes"] = [str(o) for o in outs]
        built.setdefault("output_node", built["output_nodes"][-1] if built["output_nodes"] else None)
        return built
    eco = form.get("ecosystem")
    try:
        if eco in CORE_ECOSYSTEMS:
            g = build_core(form, files)
        elif eco in TEMPLATE_RECIPES:
            g = templates.BUILDERS[TEMPLATE_RECIPES[eco]](form, files)
        else:
            raise BuildError(f"{eco or 'This ecosystem'} can't run on this machine.")
    except BuildError:
        raise
    except ValueError as e:
        raise BuildError(str(e))
    out = [nid for nid, n in g.nodes.items() if n["class_type"] in ("SaveImage", "PreviewImage")]
    return {"prompt": g.nodes, "output_node": out[-1] if out else None, "output_nodes": out}


UPSCALER_VARIANT = "main:upscaler:RealESRGAN_x4plus.safetensors"
UPSCALE_PREFIX = "Civicomfy/upscale"


def build_upscale(images: List[dict], model_name: str, save_prefix: str = UPSCALE_PREFIX) -> Dict[str, Any]:
    """Upscale each image with an ESRGAN-style model: UpscaleModelLoader, then per image LoadImage ->
    ImageUpscaleWithModel -> SaveImage. -> {"prompt", "output_nodes": [save node per image, in order]}."""
    refs = [image_ref(im) for im in images or []]
    if not refs or not all(refs):
        raise BuildError("Nothing to upscale.")
    if not model_name:
        raise BuildError("No upscale model.")
    g = Graph()
    loader = g.add("UpscaleModelLoader", title="Upscale model", model_name=model_name)
    outs = []
    for i, ref in enumerate(refs):
        img = g.add("LoadImage", title=f"Image {i + 1}", image=ref)
        up = g.add("ImageUpscaleWithModel", upscale_model=Graph.o(loader), image=Graph.o(img))
        outs.append(g.add("SaveImage", title=f"Save upscaled {i + 1}", images=Graph.o(up), filename_prefix=save_prefix))
    return {"prompt": g.nodes, "output_node": outs[-1], "output_nodes": outs}


def node_classes(prompt: Dict[str, dict]) -> List[str]:
    return sorted({n["class_type"] for n in prompt.values()})


# ------------------------------------------------------------------------------------------------
# API graph -> UI workflow
# ------------------------------------------------------------------------------------------------
_WIDGET_TYPES = ("INT", "FLOAT", "STRING", "BOOLEAN", "COMBO")


def object_info_for(classes) -> Dict[str, dict]:
    """{class: {"input": {"required","optional"}, "input_order", "output", "output_name"}} from ComfyUI's
    loaded nodes (in-process). Classes that can't be described are left out."""
    out: Dict[str, dict] = {}
    try:
        import nodes  # type: ignore  # ComfyUI
    except Exception:
        return out
    for cls in classes:
        obj = nodes.NODE_CLASS_MAPPINGS.get(cls)
        if obj is None:
            continue
        try:
            inputs = obj.INPUT_TYPES()
            ret = list(getattr(obj, "RETURN_TYPES", ()) or ())
            names = list(getattr(obj, "RETURN_NAMES", None) or ret)
            out[cls] = {"input": {"required": inputs.get("required") or {}, "optional": inputs.get("optional") or {}},
                        "output": ret, "output_name": names,
                        "display_name": (getattr(nodes, "NODE_DISPLAY_NAME_MAPPINGS", {}) or {}).get(cls, cls)}
        except Exception:
            continue
    return out


def _is_widget(spec) -> bool:
    if not isinstance(spec, (list, tuple)) or not spec:
        return False
    t = spec[0]
    opts = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
    if opts.get("forceInput"):
        return False
    return isinstance(t, list) or t in _WIDGET_TYPES


def _has_control(spec, name: str) -> bool:
    opts = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
    if "control_after_generate" in opts:
        return bool(opts["control_after_generate"])
    return spec[0] == "INT" and name in ("seed", "noise_seed")


def to_ui(prompt: Dict[str, dict], object_info: Optional[Dict[str, dict]] = None) -> Dict[str, Any]:
    """API graph -> UI workflow (litegraph JSON, version 0.4), laid out left to right by depth.

    Widget values follow each node's input order (required, then optional); seeds get a "fixed"
    control_after_generate value so the graph reproduces the same image when queued from the canvas.
    """
    info = object_info if object_info is not None else object_info_for(node_classes(prompt))
    ids = list(prompt.keys())
    num = {nid: i + 1 for i, nid in enumerate(ids)}

    # depth for layout
    depth: Dict[str, int] = {}

    def dep(nid: str, seen=()) -> int:
        if nid in depth:
            return depth[nid]
        if nid in seen:
            return 0
        best = 0
        for v in prompt[nid]["inputs"].values():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and v[0] in prompt:
                best = max(best, dep(v[0], seen + (nid,)) + 1)
        depth[nid] = best
        return best

    for nid in ids:
        dep(nid)

    links: List[list] = []
    nodes_out: List[dict] = []
    out_links: Dict[Tuple[str, int], List[int]] = {}
    col_y: Dict[int, float] = {}
    for order, nid in enumerate(sorted(ids, key=lambda n: (depth[n], num[n]))):
        node = prompt[nid]
        cls = node["class_type"]
        meta = info.get(cls) or {}
        spec_in = {**(meta.get("input", {}).get("required") or {}), **(meta.get("input", {}).get("optional") or {})}
        order_names = list(spec_in.keys()) or list(node["inputs"].keys())
        inputs, widgets = [], []
        def walk(pairs, prefix=""):
            """Widgets and input slots in input order. A dynamic combo (COMFY_DYNAMICCOMBO_V3) contributes its own
            value, then the selected option's inputs, named "<combo>.<input>" in API format, recursively."""
            for name, spec in pairs:
                full = f"{prefix}{name}"
                val = node["inputs"].get(full)
                linked = isinstance(val, list) and len(val) == 2 and isinstance(val[0], str) and val[0] in prompt
                if spec is not None and _is_dynamic_combo(spec):
                    chosen = val if full in node["inputs"] and not linked else _dynamic_default(spec)
                    widgets.append(chosen)
                    walk(_dynamic_option_inputs(spec, chosen), prefix=f"{full}.")
                elif spec is not None and _is_widget(spec):
                    if linked:
                        inputs.append({"name": full, "type": spec[0] if isinstance(spec[0], str) else "COMBO",
                                       "widget": {"name": full}, "link": None, "_src": val})
                        widgets.append(_default_of(spec))
                    else:
                        widgets.append(val if full in node["inputs"] else _default_of(spec))
                    if _has_control(spec, name):
                        widgets.append("fixed")
                else:
                    if full not in node["inputs"] and spec is not None:
                        inputs.append({"name": full, "type": spec[0] if isinstance(spec[0], str) else "*", "link": None})
                        continue
                    if linked:
                        t = spec[0] if spec is not None and isinstance(spec[0], str) else "*"
                        inputs.append({"name": full, "type": t, "link": None, "_src": val})
                    elif full in node["inputs"]:
                        widgets.append(val)

        walk([(n, spec_in.get(n)) for n in order_names])
        outputs = []
        for i, t in enumerate(meta.get("output") or []):
            names = meta.get("output_name") or []
            outputs.append({"name": names[i] if i < len(names) else t, "type": t, "links": [], "slot_index": i})
        h = 46 + 22 * (len(inputs) + len(widgets)) + 22 * max(0, len(outputs) - len(inputs))
        col = depth[nid]
        y = col_y.get(col, 0.0)
        col_y[col] = y + h + 40
        entry = {"id": num[nid], "type": cls, "pos": [col * 360.0, y], "size": [320, h], "flags": {},
                 "order": order, "mode": 0, "inputs": inputs, "outputs": outputs,
                 "properties": {"Node name for S&R": cls}, "widgets_values": widgets}
        title = (node.get("_meta") or {}).get("title")
        if title and title != cls:
            entry["title"] = title
        nodes_out.append(entry)

    by_id = {n["id"]: n for n in nodes_out}
    for n in nodes_out:
        for slot, inp in enumerate(n["inputs"]):
            src = inp.pop("_src", None)
            if not src:
                continue
            origin = num[src[0]]
            oslot = int(src[1])
            lid = len(links) + 1
            origin_node = by_id[origin]
            while len(origin_node["outputs"]) <= oslot:
                origin_node["outputs"].append({"name": inp["type"], "type": inp["type"], "links": [],
                                               "slot_index": len(origin_node["outputs"])})
            ltype = origin_node["outputs"][oslot]["type"]
            links.append([lid, origin, oslot, n["id"], slot, ltype])
            inp["link"] = lid
            origin_node["outputs"][oslot]["links"].append(lid)
            out_links.setdefault((src[0], oslot), []).append(lid)
    for n in nodes_out:
        for o in n["outputs"]:
            if not o["links"]:
                o["links"] = None if False else []
    return {"last_node_id": len(ids), "last_link_id": len(links), "nodes": nodes_out, "links": links,
            "groups": [], "config": {}, "extra": {"ds": {"scale": 0.75, "offset": [40, 40]},
                                                 "civicomfy": {"source": "create"}}, "version": 0.4}


_DYNAMIC = ("COMFY_DYNAMICCOMBO_V3",)


def _is_dynamic_combo(spec) -> bool:
    return isinstance(spec, (list, tuple)) and bool(spec) and spec[0] in _DYNAMIC


def _dynamic_options(spec) -> list:
    opts = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
    return [o for o in opts.get("options") or [] if isinstance(o, dict)]


def _dynamic_default(spec):
    opts = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
    if "default" in opts:
        return opts["default"]
    options = _dynamic_options(spec)
    return options[0].get("key") if options else None


def _dynamic_option_inputs(spec, key) -> list:
    """The selected option's inputs as [(name, spec)], required then optional, in their declared order."""
    for o in _dynamic_options(spec):
        if o.get("key") == key:
            ins = o.get("inputs") or {}
            return list((ins.get("required") or {}).items()) + list((ins.get("optional") or {}).items())
    return []


def _default_of(spec):
    opts = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
    if "default" in opts:
        return opts["default"]
    if isinstance(spec[0], list):
        return spec[0][0] if spec[0] else None
    return {"INT": 0, "FLOAT": 0.0, "STRING": "", "BOOLEAN": False}.get(spec[0])
