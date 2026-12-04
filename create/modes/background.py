"""Create → Remove background (session B).

Mirrors ComfyUI's official template `utility_birefnet_remove_background.json` (its "Remove Background (BiRefNet)"
subgraph, flattened): LoadBackgroundRemovalModel → RemoveBackground → InvertMask → JoinImageWithAlpha. One model
loader serves a batch of images; each image gets its own chain because sizes differ. Results are saved to ComfyUI's
output folder as transparent PNGs (SaveImage keeps the alpha channel), plus the mask as a greyscale PNG if asked.

On Civitai this is the orchestrator's `imageBackgroundRemoval` step (BiRefNet too), one step per image.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from . import common as C
from ..templates import Graph

SAVE_PREFIX = "Civicomfy/cutout"
MASK_PREFIX = "Civicomfy/cutout_mask"
MAX_IMAGES = 16

TEMPLATE_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "birefnet": {"template": "utility_birefnet_remove_background.json", "model": "birefnet.safetensors",
                 "folder": "background_removal",
                 "chain": ["LoadBackgroundRemovalModel", "RemoveBackground", "InvertMask", "JoinImageWithAlpha"]},
}

ECOSYSTEMS = [{
    "id": "birefnet", "label": "BiRefNet", "family": "birefnet", "targets": {"local": True, "civitai": True},
    "hint": "Clean cutouts of people, products and objects.", "max_images": MAX_IMAGES,
}]
OPERATIONS = [{"id": "remove_background", "label": "Remove background"}]


def _download_size() -> int:
    """BiRefNet's size from the companion catalog (what the "Before it runs here" list shows too)."""
    try:
        cat = C._catalog()
        return int((cat.get_variant("main:birefnet:birefnet.safetensors") or {}).get("size") or 0) if cat else 0
    except Exception:
        return 0


ECOSYSTEMS[0].update({"download_files": 1, "download_bytes": _download_size()})
FORM_FIELDS = [
    {"key": "images", "kind": "images", "label": "Images", "max": MAX_IMAGES},
    {"key": "save_mask", "kind": "checkbox", "label": "Also save the mask"},
    {"key": "format", "kind": "segmented", "label": "Civitai file", "advanced": True,
     "options": [{"value": "png", "label": "PNG"}, {"value": "webp", "label": "WebP"}]},
]
MODE = {"id": "background", "label": "Remove background", "icon": "image", "order": 50,
        "operations": OPERATIONS, "ecosystems": ECOSYSTEMS, "form_fields": FORM_FIELDS,
        "output_kinds": ["image"], "max_images": MAX_IMAGES}
OUTPUT_KINDS = ["image"]


def default_form(ecosystem=None) -> dict:
    return {"type": "background", "ecosystem": "birefnet", "operation": "remove_background", "images": [],
            "save_mask": False, "format": "png"}


def normalize(raw: dict, target: str = "local") -> Tuple[dict, list]:
    raw = raw if isinstance(raw, dict) else {}
    form = default_form()
    problems: List[dict] = []
    imgs = raw.get("images")
    if not isinstance(imgs, list):
        imgs = [raw["image"]] if raw.get("image") else []
    clean = [i for i in (C.image(x) for x in imgs) if i]
    if len(clean) > MAX_IMAGES:
        problems.append(C.problem("images", f"Up to {MAX_IMAGES} images at once; the rest were left out."))
        clean = clean[:MAX_IMAGES]
    if not clean:
        problems.append(C.problem("images", "Add an image: from the canvas, your outputs, or upload one."))
    form["images"] = clean
    form["save_mask"] = bool(raw.get("save_mask"))
    form["format"] = raw.get("format") if raw.get("format") in ("png", "webp") else "png"
    return form, problems


def output_kinds(form: dict) -> List[str]:
    return ["image"]


def resolve_files(form: dict, env) -> dict:
    d = TEMPLATE_DEFAULTS["birefnet"]
    model = C.catalog_file(env, f"main:birefnet:{d['model']}", role="background_removal", name="BiRefNet")
    return {"files": [model], "plan": {"model": model["load_name"] or d["model"]}, "blockers": []}


def build_graph(form: dict, plan: dict) -> dict:
    d = TEMPLATE_DEFAULTS["birefnet"]
    g = Graph()
    model = g.add("LoadBackgroundRemovalModel", bg_removal_name=(plan or {}).get("model") or d["model"])
    outputs = []
    for img in form.get("images") or []:
        load = g.add("LoadImage", image=C.image_ref(img))
        mask = g.add("RemoveBackground", bg_removal_model=g.o(model), image=g.o(load))
        inv = g.add("InvertMask", mask=g.o(mask))
        rgba = g.add("JoinImageWithAlpha", image=g.o(load), alpha=g.o(inv))
        outputs.append(g.add("SaveImage", images=g.o(rgba), filename_prefix=SAVE_PREFIX))
        if form.get("save_mask"):
            as_img = g.add("MaskToImage", mask=g.o(mask))
            outputs.append(g.add("SaveImage", images=g.o(as_img), filename_prefix=MASK_PREFIX))
    return {"prompt": g.nodes, "output_nodes": outputs}


def estimate_buzz(width: int, height: int) -> int:
    """Civitai's documented price for one image: max(1, round((4.7 + 0.6 × MP) × 10 / 8))."""
    mp = max(int(width or 1024), 1) * max(int(height or 1024), 1) / 1_000_000
    return max(1, round((4.7 + 0.6 * mp) * 10 / 8))


def to_orchestration(form: dict) -> dict:
    """One `imageBackgroundRemoval` step per image.

    -> {"step": steps[0], "steps": [...], "workflow", "images": [{"step": i, "path": ["input","image"], "image"}],
        "unsupported": [...], "buzz": documented price (sum over images)}
    `input.image` is None where a local image goes; session D uploads it and fills in the URL."""
    steps, images = [], []
    for i, img in enumerate(form.get("images") or []):
        steps.append({"$type": "imageBackgroundRemoval", "name": f"civicomfy-{i}", "priority": form.get("priority") or "low",
                      "input": {"image": None, "format": form.get("format") or "png"}})
        images.append({"step": i, "path": ["input", "image"], "image": img})
    if not steps:
        raise ValueError("Add an image first.")
    unsupported = ["Civitai doesn't return the mask; only the cutout."] if form.get("save_mask") else []
    buzz = sum(estimate_buzz(img.get("width"), img.get("height")) for img in form.get("images") or [])
    return {"step": steps[0], "steps": steps,
            "workflow": {"tags": ["civicomfy", "civicomfy-background"], "upgradeMode": "manual",
                         "allowMatureContent": False},
            "images": images, "unsupported": unsupported, "buzz": buzz}
