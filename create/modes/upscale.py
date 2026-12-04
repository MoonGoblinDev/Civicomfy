"""Create type "Upscale" (session C): upscale any image 4x, from the canvas, the output folder or an upload.

Here: RealESRGAN x4plus from the companion catalog (64 MB, downloaded once), UpscaleModelLoader ->
ImageUpscaleWithModel -> SaveImage. On Civitai: one `imageUpscaler` step (4x-Remacri), run by session D.
The result action "Upscale" on a finished batch uses the same graph (create/local_runner.start_upscale).
"""
from __future__ import annotations

from typing import Dict, List, Tuple

from .. import graph_builder as GB
from . import common as C

ECOSYSTEM = {"id": "upscale4x", "label": "4× upscale", "targets": {"local": True, "civitai": True},
             "local_model": "RealESRGAN x4plus", "civitai_model": "4x-Remacri", "vram_gb": 2}

MODE = {
    "id": "upscale", "label": "Upscale", "icon": "zap", "order": 40,
    "operations": [{"id": "upscale", "label": "Upscale 4×"}],
    "ecosystems": [ECOSYSTEM],
    "form_fields": [
        {"key": "image", "kind": "image", "label": "Image to upscale"},
        {"key": "note", "kind": "note",
         "label": "Here: RealESRGAN x4plus (64 MB, downloaded once). On Civitai: 4x-Remacri, about 2–4 Buzz an image."},
    ],
    "output_kinds": ["image"],
}


def default_form(ecosystem=None) -> dict:
    return {"type": "upscale", "operation": "upscale", "ecosystem": ECOSYSTEM["id"], "image": None, "images": [],
            "prompt": "", "quantity": 1, "seed": None, "priority": "low", "save_to_output": True,
            "upscaler": {"name": ECOSYSTEM["local_model"], "scale": 4}}


def normalize(raw: dict, target: str = "local") -> Tuple[dict, List[dict]]:
    form = default_form()
    problems = []
    img = C.image(raw.get("image")) or C.image((raw.get("images") or [None])[0])
    if not img:
        problems.append(C.problem("image", "Add an image to upscale: from the canvas, the output folder or an upload."))
    form["image"] = img
    form["images"] = [img] if img else []
    pr = raw.get("priority")
    form["priority"] = pr if pr in ("low", "normal", "high") else "low"
    form["save_to_output"] = True
    form["upscaler"] = {"name": ECOSYSTEM["civitai_model" if target == "civitai" else "local_model"], "scale": 4}
    return form, problems


def resolve_files(form: dict, env) -> Dict:
    up = C.catalog_file(env, GB.UPSCALER_VARIANT, role="upscale_model", name="RealESRGAN x4plus")
    return {"files": [up], "plan": {"upscaler": up.get("load_name")}, "blockers": []}


def build_graph(form: dict, plan: dict) -> Dict:
    return GB.build_upscale([form.get("image")] if form.get("image") else [], (plan or {}).get("upscaler"))


def to_orchestration(form: dict) -> Dict:
    return {"step": {"$type": "imageUpscaler", "name": "upscale-0", "priority": form.get("priority") or "low",
                     "input": {"image": None, "numberOfRepeats": 1}},
            "workflow": {"tags": ["civicomfy", "civicomfy-upscale"]},
            "images": [{"path": ["input", "image"], "image": form.get("image")}] if form.get("image") else [],
            "unsupported": [] if form.get("image") else ["Add an image to upscale."]}


def output_kinds(form: dict) -> List[str]:
    return ["image"]
