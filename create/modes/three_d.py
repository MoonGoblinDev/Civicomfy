"""Create mode "3D" (session A): image, multi-view and text to 3D, on this machine with ComfyUI's own 3D nodes or on
Civitai (the polyGen step: Hunyuan3D 2.0 / 2.1 / 2.0 mini, Tripo 2.5, Meshy 6 / 7 / 7.1; see to_orchestration).

Every recipe rebuilds, in ComfyUI API format, the compute path of an official ComfyUI template (the
`comfyui_workflow_templates_json` package ComfyUI ships), the way create/templates.py does for images:

    ecosystem            operation          template
    hunyuan3d_2          image_to_3d        3d_hunyuan3d_image_to_model.json
    hunyuan3d_2_mv       multiview_to_3d    3d_hunyuan3d_multiview_to_model.json
    hunyuan3d_2_mv_turbo multiview_to_3d    3d_hunyuan3d_multiview_to_model_turbo.json
    hunyuan3d_21         image_to_3d        3d_hunyuan3d-v2.1.json
    pixal3d              image_to_3d        3d_pixal3d_trellis2_image_to_model.json (switch = Pixal3D)
    pixal3d              multiview_to_3d    3d_pixal3d_multi_views.json
    trellis2             image_to_3d        3d_pixal3d_trellis2_image_to_model.json (switch = TRELLIS.2)

The templates' viewers (PreviewImage, MaskPreview, Preview3DAdvanced) and the switch/primitive plumbing are left
out: only the chosen branch's compute nodes are kept, with the template's values (`TEMPLATE_DEFAULTS`).
`tests/test_create_three_d.py` checks those values against the installed templates. Every graph ends in ComfyUI's
SaveGLB, so a run leaves a .glb in the output folder; the source image is the result's poster.

Pure Python except resolve_files (the catalog and the library): no ComfyUI imports, so the graph tests run anywhere.
"""
from __future__ import annotations

import copy
import random
from typing import Any, Dict, List, Optional, Tuple

from ..templates import Graph, image_ref

SAVE_PREFIX = "Civicomfy/3d/create"
VIEWS = ("front", "left", "back", "right")

# ------------------------------------------------------------------------------------------------
# What each official template does (values read from the installed templates; see the test)
# ------------------------------------------------------------------------------------------------
_HUNYUAN_COMMON = {"sampler": "euler", "scheduler": "normal", "shift": 1.0, "sampling": "flow", "num_chunks": 8000,
                   "octree_resolution": 256, "algorithm": "surface net", "threshold": 0.6}

TEMPLATE_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "hunyuan3d_2": dict(_HUNYUAN_COMMON, template="3d_hunyuan3d_image_to_model.json",
                        ckpt="hunyuan3d-dit-v2_fp16.safetensors", steps=20, cfg=8.0, resolution=3072, crop="center"),
    # 2.0 mini: no template of its own; the same graph as 2.0 (Tencent's file is in the same combined format).
    "hunyuan3d_2_mini": dict(_HUNYUAN_COMMON, template="3d_hunyuan3d_image_to_model.json",
                             ckpt="hunyuan3d-dit-v2-mini_fp16.safetensors", steps=20, cfg=8.0, resolution=3072,
                             crop="center"),
    "hunyuan3d_2_mv": dict(_HUNYUAN_COMMON, template="3d_hunyuan3d_multiview_to_model.json",
                           ckpt="hunyuan3d-dit-v2-mv_fp16.safetensors", steps=20, cfg=7.5, resolution=3072,
                           crop="none"),
    "hunyuan3d_2_mv_turbo": dict(_HUNYUAN_COMMON, template="3d_hunyuan3d_multiview_to_model_turbo.json",
                                 ckpt="hunyuan3d-dit-v2-mv-turbo_fp16.safetensors", steps=20, cfg=4.0,
                                 resolution=3072, crop="none", guidance=3.5),
    "hunyuan3d_21": dict(_HUNYUAN_COMMON, template="3d_hunyuan3d-v2.1.json", ckpt="hunyuan_3d_v2.1.safetensors",
                         steps=30, cfg=5.0, resolution=4096, crop="center"),
    # Pixal3D / TRELLIS.2: one pipeline, four samplers (structure, shape, upsample, texture) + mesh clean-up and
    # texture baking.
    "trellis_pipeline": {
        "template": "3d_pixal3d_trellis2_image_to_model.json",
        "multiview_template": "3d_pixal3d_multi_views.json",
        "unet": {"pixal3d": "pixal3d_int8_convrot.safetensors", "trellis2": "trellis_2_int8_convrot.safetensors",
                 "pixal3d_mv": "pixal3d_multiview_int8_convrot.safetensors"},
        "clip_vision": "dino_v3_L_naf_fp32.safetensors",
        "shape_vae": "trellis_2_shape_vae_bf16.safetensors",
        "texture_vae": "trellis_2_texture_vae_bf16.safetensors",
        "moge": "moge_2_vitl_normal_fp16.safetensors",
        "bg_model": "birefnet.safetensors",
        "crop": {"width": 1024, "height": 1024, "pad_factor": 1.1, "grow_mask": 0, "background": "#000000"},
        "moge_inference": {"resolution_level": 9, "fov_x_degrees": 0.0, "batch_size": 4, "force_projection": True,
                           "apply_mask": True, "refine_steps": 3},
        "camera_angle_x": 49.13, "multiview_fov": 20.0,
        "structure": {"seed": 56, "steps": 12, "cfg": 7.5, "sampler": "euler", "scheduler": "normal"},
        "shape": {"seed": 42, "steps": 20, "cfg": 7.5, "sampler": "euler", "scheduler": "normal"},
        "upsample": {"seed": 42, "steps": 12, "cfg": 7.5, "sampler": "euler", "scheduler": "simple"},
        "texture": {"seed": 43, "steps": 12, "cfg": 1.0, "sampler": "euler", "scheduler": "normal"},
        "structure_model": {"cfg_override": [1.0, 0.667, 1.0], "rescale": 0.7, "shift": 5.0},
        "shape_model": {"cfg_override": [1.0, 0.769, 1.0], "rescale": 0.5},
        "structure_resolution": "32",
        "target_resolution": 1536,
        "remesh": {"resolution": 768, "sign_mode": "solid", "sign_mode.fill": 20.0, "sign_mode.qef": False,
                   "band": 1.0, "project_back": 0.0, "fix_poles": False, "smooth_iters": 20,
                   "drop_small_components": 0.01, "precluster_max_verts": 20000000},
        "decimate": {"target_face_count": 700000, "placement_mode": "midpoint"},
        "crease_angle": 180.0,
        "unwrap": {"segmenter": "pec", "padding": 1, "weld_distance": 0.0002},
        "texture_size": 4096,
        "normal_map": {"resolution": 2048, "cage_distance": 0.05, "ignore_backfaces": True},
        "occlusion": {"resolution": 1024, "samples": 64, "max_distance": 0.71, "strength": 1.0, "bias": 0.01},
    },
}
_T = TEMPLATE_DEFAULTS["trellis_pipeline"]

# ------------------------------------------------------------------------------------------------
# The mode
# ------------------------------------------------------------------------------------------------
OPERATIONS = [
    {"id": "image_to_3d", "label": "Image to 3D", "hint": "One picture of the object."},
    {"id": "multiview_to_3d", "label": "Multi-view to 3D", "hint": "Front, plus left, back and right if you have them."},
    {"id": "text_to_3d", "label": "Text to 3D", "hint": "Describe the object. Runs on Civitai.", "civitai_only": True},
]
OP_LABEL = {o["id"]: o["label"] for o in OPERATIONS}

_CIVITAI_WHY = "Civitai doesn't run this 3D model. Run it on this machine."
_LOCAL_WHY = "{label} runs on Civitai only."

# Texture choices. Hunyuan3D is shape-only on this machine; Civitai can texture it.
TEXTURE_OPTIONS = [{"value": "baked", "label": "Baked textures"}, {"value": "vertex", "label": "Vertex colours"},
                   {"value": "none", "label": "Shape only"}]
CIVITAI_TEXTURE_OPTIONS = [{"value": "textured", "label": "Textured"}, {"value": "none", "label": "Shape only"}]
TRIPO_TEXTURE_OPTIONS = [{"value": "standard", "label": "Textured"}, {"value": "hd", "label": "HD textures"},
                         {"value": "none", "label": "Shape only"}]

# polyGen (developer.civitai.com/orchestration/recipes/3d): Hunyuan3D on Civitai's Comfy workers, Tripo and Meshy
# through FAL. "steps" is Civitai's own default for that version (the price scales from it).
_HY = {"engine": "comfy", "model": "hunyuan3D"}
_FAL = {"engine": "fal"}

ECOSYSTEMS: List[Dict[str, Any]] = [
    {"id": "hunyuan3d_2", "label": "Hunyuan3D 2.0", "family": "hunyuan3d", "operations": ["image_to_3d"],
     "main": "main:hunyuan3d:hunyuan3d-dit-v2_fp16.safetensors", "vram_gb": 8, "kind": "hunyuan",
     "civitai": dict(_HY, version="v2", steps=5),
     "notes": "Works best with a clean object on a plain background.", "notes_local": "Shape only here; Civitai can add textures."},
    {"id": "hunyuan3d_21", "label": "Hunyuan3D 2.1", "family": "hunyuan3d", "operations": ["image_to_3d"],
     "main": "main:hunyuan3d:hunyuan_3d_v2.1.safetensors", "vram_gb": 10, "kind": "hunyuan",
     "civitai": dict(_HY, version="v2.1", steps=30),
     "notes": "Sharper shapes than 2.0.", "notes_local": "Shape only here; Civitai can add textures."},
    {"id": "hunyuan3d_2_mini", "label": "Hunyuan3D 2.0 mini", "family": "hunyuan3d", "operations": ["image_to_3d"],
     "main": "main:hunyuan3d:hunyuan3d-dit-v2-mini_fp16.safetensors", "vram_gb": 6,
     "kind": "hunyuan", "civitai": dict(_HY, version="v2-mini", steps=5),
     "notes": "The smallest, quickest Hunyuan3D: good for trying an image out."},
    {"id": "hunyuan3d_2_mv", "label": "Hunyuan3D 2.0 multi-view", "family": "hunyuan3d",
     "operations": ["multiview_to_3d"], "main": "main:hunyuan3d:hunyuan3d-dit-v2-mv_fp16.safetensors",
     "vram_gb": 8, "kind": "hunyuan", "views_required": ["front"],
     "notes": "Uses up to four views of the same object. Shape only (no texture)."},
    {"id": "hunyuan3d_2_mv_turbo", "label": "Hunyuan3D 2.0 multi-view turbo", "family": "hunyuan3d",
     "operations": ["multiview_to_3d"], "main": "main:hunyuan3d:hunyuan3d-dit-v2-mv-turbo_fp16.safetensors",
     "vram_gb": 8, "kind": "hunyuan", "views_required": ["front"],
     "notes": "Faster multi-view model. Shape only (no texture)."},
    {"id": "pixal3d", "label": "Pixal3D", "family": "pixal3d", "operations": ["image_to_3d", "multiview_to_3d"],
     "main": "main:pixal3d:pixal3d_int8_convrot.safetensors",
     "main_multiview": "main:pixal3d:pixal3d_multiview_int8_convrot.safetensors",
     "vram_gb": 16, "kind": "trellis", "textures": True, "views_required": ["front"],
     "notes": "Textured models (PBR maps baked in). Removes the background for you.", "notes_local": "Heavy: about 16 GB of GPU memory."},
    {"id": "trellis2", "label": "TRELLIS.2", "family": "trellis2", "operations": ["image_to_3d"],
     "main": "main:trellis2:trellis_2_int8_convrot.safetensors",
     "vram_gb": 16, "kind": "trellis", "textures": True,
     "notes": "Textured models (PBR maps baked in). Removes the background for you.", "notes_local": "Heavy: about 16 GB of GPU memory."},
    {"id": "tripo", "label": "Tripo 2.5", "family": "tripo", "operations": ["image_to_3d"], "kind": "tripo",
     "textures": True, "civitai": dict(_FAL, model="tripo"),
     "notes": "Fast, clean textured models from one picture."},
    {"id": "meshy_6", "label": "Meshy 6", "family": "meshy", "operations": ["text_to_3d", "image_to_3d"],
     "kind": "meshy", "textures": True, "civitai": dict(_FAL, model="meshy", version="v6"),
     "notes": "One flat price, whatever the settings."},
    {"id": "meshy_7", "label": "Meshy 7", "family": "meshy", "operations": ["image_to_3d", "multiview_to_3d"],
     "kind": "meshy", "textures": True, "views_required": ["front"], "civitai": dict(_FAL, model="meshy", version="v7"),
     "notes": "From one picture or up to four views. Ultra mode adds detail."},
    {"id": "meshy_71", "label": "Meshy 7.1", "family": "meshy",
     "operations": ["text_to_3d", "image_to_3d", "multiview_to_3d"], "kind": "meshy", "textures": True,
     "views_required": ["front"], "civitai": dict(_FAL, model="meshy", version="v7.1"),
     "notes": "Text, one picture or up to four views. Up to 4K geometry."},
]
# On Civitai every model starts at its cheapest choice (shape only); texturing is one click and the footer shows the
# price (Tripo 260 -> 390 / 520 Buzz, Meshy 7 / 7.1 1040 -> 1560, Hunyuan3D 60 -> 160).
_TEXTURES_BY_KIND = {"hunyuan": (CIVITAI_TEXTURE_OPTIONS, "none"), "trellis": (TEXTURE_OPTIONS, "baked"),
                     "tripo": (TRIPO_TEXTURE_OPTIONS, "none"), "meshy": (CIVITAI_TEXTURE_OPTIONS, "none")}
for _e in ECOSYSTEMS:
    _e["targets"] = {"local": bool(_e.get("main")), "civitai": bool(_e.get("civitai"))}
    if not _e["targets"]["civitai"]:
        _e["civitai_why"] = _CIVITAI_WHY
    if not _e["targets"]["local"]:
        _e["local_why"] = _LOCAL_WHY.format(label=_e["label"])
    _e["defaults"] = copy.deepcopy(TEMPLATE_DEFAULTS.get(_e["id"]) or {})
    _e["texture_options"], _e["default_texture"] = _TEXTURES_BY_KIND[_e["kind"]]
    if _e.get("civitai", {}).get("steps"):
        _e["default_civitai_steps"] = _e["civitai"]["steps"]
ECO_BY_ID = {e["id"]: e for e in ECOSYSTEMS}
DEFAULT_ECOSYSTEM = "hunyuan3d_21"

OCTREE_OPTIONS = [{"value": v, "label": str(v)} for v in (128, 192, 256, 320, 384, 448, 512)]
DETAIL_OPTIONS = [{"value": v, "label": l} for v, l in ((1024, "Standard"), (1536, "High"), (2048, "Highest"))]
TEXTURE_SIZE_OPTIONS = [{"value": v, "label": f"{v} px"} for v in (1024, 2048, 4096)]
POLYCOUNT_OPTIONS = [{"value": 0, "label": "Automatic"}] + [
    {"value": v, "label": f"{v // 1000}k faces"} for v in (5000, 10000, 30000, 50000, 100000, 300000)]
TOPOLOGY_OPTIONS = [{"value": "triangle", "label": "Triangles"}, {"value": "quad", "label": "Quads"}]
SYMMETRY_OPTIONS = [{"value": "auto", "label": "Automatic"}, {"value": "on", "label": "On"},
                    {"value": "off", "label": "Off"}]
GEOMETRY_OPTIONS = [{"value": "standard", "label": "Standard"}, {"value": "2k", "label": "2K (+260 Buzz)"},
                    {"value": "4k", "label": "4K (+520 Buzz)"}]
PROMPT_MAX = 600
CIVITAI_SEED_MAX = 2147483647

_HUNYUAN_IDS = [e["id"] for e in ECOSYSTEMS if e["kind"] == "hunyuan"]
_MESHY_IDS = [e["id"] for e in ECOSYSTEMS if e["kind"] == "meshy"]
FORM_FIELDS = [
    {"key": "operation", "kind": "operation", "label": "Operation"},
    {"key": "ecosystem", "kind": "ecosystem", "label": "Model"},
    {"key": "prompt", "kind": "prompt", "label": "Describe the object", "max": PROMPT_MAX,
     "show_if": {"operation": "text_to_3d"}},
    {"key": "image", "kind": "image", "label": "Image", "show_if": {"operation": "image_to_3d"}},
    *[{"key": f"views.{v}", "kind": "image", "label": f"{v.capitalize()} view", "show_if": {"operation": "multiview_to_3d"}}
      for v in VIEWS],
    {"key": "texture", "kind": "segmented", "label": "Texture", "options_from": "ecosystem.texture_options"},
    {"key": "texture_prompt", "kind": "textarea", "label": "Texture description", "max": PROMPT_MAX,
     "hint": "Optional: what the surface should look like.", "show_if": {"ecosystem": _MESHY_IDS}, "advanced": True},
    {"key": "steps", "kind": "slider", "label": "Steps", "min": 1, "max": 100, "step": 1},
    {"key": "civitai_steps", "kind": "slider", "label": "Steps", "min": 1, "max": 100, "step": 1,
     "hint": "Civitai's price scales with the steps.", "show_if": {"ecosystem": _HUNYUAN_IDS}},
    {"key": "cfg", "kind": "slider", "label": "CFG", "min": 1, "max": 15, "step": 0.5},
    {"key": "octree_resolution", "kind": "select", "label": "Mesh resolution", "options": OCTREE_OPTIONS,
     "hint": "Octree resolution: higher is finer and slower.", "show_if": {"ecosystem": _HUNYUAN_IDS}},
    {"key": "detail", "kind": "select", "label": "Detail", "options": DETAIL_OPTIONS,
     "hint": "Voxel resolution of the shape.", "show_if": {"ecosystem": ["pixal3d", "trellis2"]}},
    {"key": "texture_size", "kind": "select", "label": "Texture size", "options": TEXTURE_SIZE_OPTIONS,
     "show_if": {"texture": "baked"}, "advanced": True},
    {"key": "estimate_camera", "kind": "checkbox", "label": "Estimate the camera angle (MoGe-2)", "advanced": True,
     "show_if": {"ecosystem": "pixal3d", "operation": "image_to_3d"}},
    {"key": "pbr", "kind": "checkbox", "label": "PBR materials (metal, roughness, normal maps)", "advanced": True,
     "show_if": {"ecosystem": ["tripo", *_MESHY_IDS]}},
    {"key": "polycount", "kind": "select", "label": "Faces", "options": POLYCOUNT_OPTIONS, "advanced": True,
     "show_if": {"ecosystem": ["tripo", *_MESHY_IDS]}},
    {"key": "topology", "kind": "segmented", "label": "Mesh", "options": TOPOLOGY_OPTIONS, "advanced": True,
     "show_if": {"ecosystem": _MESHY_IDS}},
    {"key": "symmetry", "kind": "segmented", "label": "Symmetry", "options": SYMMETRY_OPTIONS, "advanced": True,
     "show_if": {"ecosystem": _MESHY_IDS}},
    {"key": "geometry_resolution", "kind": "select", "label": "Geometry", "options": GEOMETRY_OPTIONS,
     "advanced": True, "show_if": {"ecosystem": "meshy_71"}},
    {"key": "ultra", "kind": "checkbox", "label": "Ultra mode: more detail (+260 Buzz)", "advanced": True,
     "show_if": {"ecosystem": "meshy_7", "operation": "image_to_3d"}},
    {"key": "seed", "kind": "seed", "label": "Seed"},
]

for _e in ECOSYSTEMS:  # what the panel switches to when you pick a model
    _e["default_steps"], _e["default_cfg"] = (
        (TEMPLATE_DEFAULTS[_e["id"]]["steps"], TEMPLATE_DEFAULTS[_e["id"]]["cfg"]) if _e["id"] in TEMPLATE_DEFAULTS
        else (_T["shape"]["steps"], _T["shape"]["cfg"]))

MODE = {
    "id": "3d", "label": "3D", "icon": "box", "order": 30,
    "operations": OPERATIONS,
    "ecosystems": ECOSYSTEMS,
    "form_fields": FORM_FIELDS,
    "output_kinds": ["3d"],
    "save_prefix": SAVE_PREFIX,
}


# ------------------------------------------------------------------------------------------------
# Form
# ------------------------------------------------------------------------------------------------
def _eco(eco_id: Optional[str]) -> dict:
    return ECO_BY_ID.get(str(eco_id or "")) or ECO_BY_ID[DEFAULT_ECOSYSTEM]


def _eco_defaults(eco: dict) -> Tuple[int, float]:
    return eco["default_steps"], eco["default_cfg"]


def default_form(ecosystem: Optional[str] = None) -> dict:
    eco = _eco(ecosystem)
    steps, cfg = _eco_defaults(eco)
    return {
        "type": "3d", "ecosystem": eco["id"], "operation": eco["operations"][0],
        "prompt": "", "image": None, "views": {v: None for v in VIEWS},
        "steps": steps, "cfg": cfg, "seed": -1,
        "octree_resolution": _HUNYUAN_COMMON["octree_resolution"],
        "texture": eco["default_texture"],
        "detail": _T["target_resolution"], "texture_size": _T["texture_size"], "estimate_camera": True,
        # Civitai only
        "civitai_steps": eco.get("default_civitai_steps") or 5, "texture_prompt": "", "pbr": False, "polycount": 0,
        "topology": "triangle", "symmetry": "auto", "geometry_resolution": "standard", "ultra": False,
        "priority": "low",
    }


def allowed_textures(eco: dict, target: str = "local") -> List[str]:
    """Texture values this model takes on that target (Hunyuan3D is shape-only on this machine)."""
    if eco["kind"] == "hunyuan" and target != "civitai":
        return ["none"]
    return [o["value"] for o in eco["texture_options"]]


def _clean_image(img: Any) -> Optional[dict]:
    if not isinstance(img, dict) or not isinstance(img.get("filename"), str) or not img["filename"].strip():
        return None
    name = img["filename"].strip()
    if "/" in name or "\\" in name or name.startswith("."):
        return None
    sub = str(img.get("subfolder") or "").strip().strip("/")
    if ".." in sub.split("/"):
        return None
    kind = str(img.get("type") or "input")
    if kind not in ("input", "output", "temp"):
        kind = "input"
    return {"filename": name, "subfolder": sub, "type": kind}


def _num(value: Any, default: float, lo: float, hi: float, integer: bool = False):
    try:
        n = float(value)
    except (TypeError, ValueError):
        n = float(default)
    n = min(hi, max(lo, n))
    return int(round(n)) if integer else round(n, 3)


def _pick(value: Any, options: list, default: Any) -> Any:
    allowed = [o["value"] for o in options]
    try:
        v = type(default)(value)
    except (TypeError, ValueError):
        return default
    return v if v in allowed else default


def _text(value: Any, field: str, label: str, problems: list) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if len(text) > PROMPT_MAX:
        problems.append({"field": field, "message": f"{label} is {len(text)} characters; Civitai takes up to "
                                                    f"{PROMPT_MAX}."})
    return text


def normalize(raw: dict, target: str = "local") -> Tuple[dict, list]:
    """-> (form, problems [{"field", "message"}]). Clamps every number to what the nodes (or Civitai) accept."""
    raw = raw if isinstance(raw, dict) else {}
    target = "civitai" if target == "civitai" else "local"
    problems: List[dict] = []
    eco = _eco(raw.get("ecosystem"))
    if raw.get("ecosystem") and raw.get("ecosystem") not in ECO_BY_ID:
        problems.append({"field": "ecosystem", "message": f"Unknown 3D model {raw.get('ecosystem')!r}."})
    form = default_form(eco["id"])
    op = raw.get("operation") or eco["operations"][0]
    if op not in eco["operations"]:
        hint = {"multiview_to_3d": "Pick a multi-view model.", "text_to_3d": "Pick Meshy 6 or Meshy 7.1 on Civitai."
                }.get(op, "Pick a single-image model.")
        problems.append({"field": "operation", "message": f"{eco['label']} can't do {OP_LABEL.get(op, op)}. {hint}"})
        op = eco["operations"][0]
    form["operation"] = op
    d_steps, d_cfg = _eco_defaults(eco)
    form["steps"] = _num(raw.get("steps", d_steps), d_steps, 1, 100, integer=True)
    form["cfg"] = _num(raw.get("cfg", d_cfg), d_cfg, 0.0, 30.0)
    d_civ = form["civitai_steps"]
    form["civitai_steps"] = _num(raw.get("civitai_steps", d_civ), d_civ, 1, 100, integer=True)
    try:
        seed = int(raw.get("seed", -1))
    except (TypeError, ValueError):
        seed = -1
    form["seed"] = seed if 0 <= seed <= 0xFFFFFFFFFFFFFFFF else -1
    if target == "civitai" and form["seed"] > CIVITAI_SEED_MAX:
        problems.append({"field": "seed", "message": f"Civitai takes seeds up to {CIVITAI_SEED_MAX}."})
    form["octree_resolution"] = _num(raw.get("octree_resolution", 256), 256, 16, 512, integer=True)
    form["detail"] = _pick(raw.get("detail", _T["target_resolution"]), DETAIL_OPTIONS, _T["target_resolution"])
    form["texture_size"] = _pick(raw.get("texture_size", _T["texture_size"]), TEXTURE_SIZE_OPTIONS, _T["texture_size"])
    allowed = allowed_textures(eco, target)
    texture = raw.get("texture", form["texture"])
    form["texture"] = texture if texture in allowed else (form["texture"] if form["texture"] in allowed else allowed[0])
    form["estimate_camera"] = bool(raw.get("estimate_camera", True))
    form["pbr"] = bool(raw.get("pbr", False))
    form["polycount"] = _pick(raw.get("polycount", 0), POLYCOUNT_OPTIONS, 0)
    form["topology"] = _pick(raw.get("topology", "triangle"), TOPOLOGY_OPTIONS, "triangle")
    form["symmetry"] = _pick(raw.get("symmetry", "auto"), SYMMETRY_OPTIONS, "auto")
    form["geometry_resolution"] = _pick(raw.get("geometry_resolution", "standard"), GEOMETRY_OPTIONS, "standard")
    if form["geometry_resolution"] == "4k" and op == "multiview_to_3d":
        problems.append({"field": "geometry_resolution", "message": "4K geometry needs one picture or text; "
                                                                    "multi-view goes up to 2K."})
    form["ultra"] = bool(raw.get("ultra", False))
    form["priority"] = raw.get("priority") if raw.get("priority") in ("low", "normal", "high") else "low"
    form["prompt"] = _text(raw.get("prompt"), "prompt", "The description", problems)
    form["texture_prompt"] = _text(raw.get("texture_prompt"), "texture_prompt", "The texture description", problems)
    form["image"] = _clean_image(raw.get("image"))
    views = dict(raw.get("views")) if isinstance(raw.get("views"), dict) else {}
    for v in VIEWS:  # the generic panel (fallback) sends flat "views.front" keys
        if views.get(v) is None and raw.get(f"views.{v}") is not None:
            views[v] = raw.get(f"views.{v}")
    form["views"] = {v: _clean_image(views.get(v)) for v in VIEWS}
    if op == "image_to_3d" and not form["image"]:
        problems.append({"field": "image", "message": "Pick the picture to turn into a 3D model."})
    if op == "multiview_to_3d":
        for v in eco.get("views_required") or ["front"]:
            if not form["views"].get(v):
                problems.append({"field": f"views.{v}", "message": f"Pick the {v} view."})
    if op == "text_to_3d" and not form["prompt"]:
        problems.append({"field": "prompt", "message": "Describe the object to make."})
    return form, problems


def output_kinds(form: dict) -> List[str]:
    return ["3d"]


def target_support(form: dict) -> dict:
    eco = _eco(form.get("ecosystem"))
    t = eco["targets"]
    return {"local": (bool(t["local"]), None if t["local"] else eco.get("local_why")),
            "civitai": (bool(t["civitai"]), None if t["civitai"] else eco.get("civitai_why"))}


def source_images(form: dict) -> List[dict]:
    """The pictures a form uses, front first (the result's poster is the first one)."""
    if form.get("operation") == "multiview_to_3d":
        return [form["views"][v] for v in VIEWS if (form.get("views") or {}).get(v)]
    if form.get("operation") == "text_to_3d":
        return []
    return [form["image"]] if form.get("image") else []


# ------------------------------------------------------------------------------------------------
# Files: the catalog's variants, checked against the library
# ------------------------------------------------------------------------------------------------
def required_variants(form: dict) -> List[Tuple[str, str]]:
    """[(role, catalog variant id)] the form's graph loads."""
    eco = _eco(form.get("ecosystem"))
    if not eco["targets"]["local"]:
        return []
    if eco["kind"] == "hunyuan":
        return [("checkpoint", eco["main"])]
    multiview = form.get("operation") == "multiview_to_3d"
    main = eco.get("main_multiview") if multiview and eco.get("main_multiview") else eco["main"]
    out = [("unet", main), ("clip_vision", "dino_v3_l_naf@fp32"), ("shape_vae", "trellis2_shape_vae@bf16"),
           ("bg_model", "birefnet@default")]
    if form.get("texture") in ("baked", "vertex"):
        out.append(("texture_vae", "trellis2_texture_vae@bf16"))
    if eco["id"] == "pixal3d" and not multiview and form.get("estimate_camera", True):
        out.append(("moge", "moge2@fp16"))
    return out


def resolve_files(form: dict, env) -> dict:
    """{"files": [the create/resolve.py file entries], "plan": {"files": {role: load name}}, "blockers": [...]}"""
    from ...companions import catalog
    from .. import resolve as R
    files, plan_files, blockers = [], {}, []
    for role, vid in required_variants(form):
        v = catalog.get_variant(vid)
        if not v:
            blockers.append({"code": "catalog", "message": f"The companion catalog has no {vid}. Update Civicomfy."})
            continue
        e = R._catalog_entry(env, v, role, name=v.get("label") if role != "checkpoint" and role != "unet" else None)
        if role in ("checkpoint", "unet"):
            e["name"] = f"{_eco(form.get('ecosystem'))['label']} ({v.get('filename')})"
        files.append(e)
        plan_files[role] = e.get("load_name") or v.get("filename")
    return {"files": files, "plan": {"files": plan_files}, "blockers": blockers}


# ------------------------------------------------------------------------------------------------
# Graphs
# ------------------------------------------------------------------------------------------------
def _seed(form: dict) -> int:
    s = form.get("seed", -1)
    try:
        s = int(s)
    except (TypeError, ValueError):
        s = -1
    return s if s >= 0 else random.randint(0, 2 ** 50)


def _load_image(g: Graph, img: Optional[dict], what: str) -> str:
    ref = image_ref(img)
    if not ref:
        raise ValueError(f"Pick the {what}.")
    return g.add("LoadImage", title=f"Load {what}", image=ref)


def _save(g: Graph, mesh: list, form: dict, plan: dict) -> str:
    return g.add("SaveGLB", title="Save 3D model", mesh=mesh, filename_prefix=plan.get("save_prefix") or SAVE_PREFIX)


def build_hunyuan(form: dict, plan: dict) -> Graph:
    """Hunyuan3D 2.0 / 2.1 / 2.0 multi-view (turbo): ImageOnlyCheckpointLoader -> CLIPVisionEncode per view ->
    Hunyuan3Dv2Conditioning(MultiView) [-> FluxGuidance for turbo] -> EmptyLatentHunyuan3Dv2 ->
    ModelSamplingAuraFlow -> KSampler -> VAEDecodeHunyuan3D -> VoxelToMesh -> SaveGLB."""
    eco = _eco(form.get("ecosystem"))
    d = TEMPLATE_DEFAULTS[eco["id"]]
    g = Graph()
    ckpt = g.add("ImageOnlyCheckpointLoader", ckpt_name=(plan.get("files") or {}).get("checkpoint") or d["ckpt"])
    model = Graph.o(g.add("ModelSamplingAuraFlow", model=Graph.o(ckpt, 0), shift=d["shift"], sampling=d["sampling"]))
    if form.get("operation") == "multiview_to_3d":
        enc = {}
        for v in VIEWS:
            img = (form.get("views") or {}).get(v)
            if not img:
                continue
            load = _load_image(g, img, f"{v} view")
            enc[v] = Graph.o(g.add("CLIPVisionEncode", title=f"Encode {v} view", clip_vision=Graph.o(ckpt, 1),
                                   image=Graph.o(load), crop=d["crop"]))
        if "front" not in enc:
            raise ValueError("Pick the front view.")
        cond = g.add("Hunyuan3Dv2ConditioningMultiView", **enc)
    else:
        load = _load_image(g, form.get("image"), "image")
        enc = Graph.o(g.add("CLIPVisionEncode", clip_vision=Graph.o(ckpt, 1), image=Graph.o(load), crop=d["crop"]))
        cond = g.add("Hunyuan3Dv2Conditioning", clip_vision_output=enc)
    positive, negative = Graph.o(cond, 0), Graph.o(cond, 1)
    if d.get("guidance") is not None:
        positive = Graph.o(g.add("FluxGuidance", conditioning=positive, guidance=d["guidance"]))
    latent = g.add("EmptyLatentHunyuan3Dv2", resolution=d["resolution"], batch_size=1)
    ks = g.add("KSampler", model=model, seed=_seed(form), steps=int(form.get("steps") or d["steps"]),
               cfg=float(form.get("cfg") if form.get("cfg") is not None else d["cfg"]), sampler_name=d["sampler"],
               scheduler=d["scheduler"], positive=positive, negative=negative, latent_image=Graph.o(latent),
               denoise=1.0)
    voxel = g.add("VAEDecodeHunyuan3D", samples=Graph.o(ks), vae=Graph.o(ckpt, 2), num_chunks=d["num_chunks"],
                  octree_resolution=int(form.get("octree_resolution") or d["octree_resolution"]))
    mesh = g.add("VoxelToMesh", voxel=Graph.o(voxel), algorithm=d["algorithm"], threshold=d["threshold"])
    _save(g, Graph.o(mesh), form, plan)
    return g


def _ks(g: Graph, model, positive, negative, latent, stage: dict, seed: int, steps: Optional[int] = None,
        cfg: Optional[float] = None) -> str:
    return g.add("KSampler", model=model, seed=seed, steps=int(steps or stage["steps"]),
                 cfg=float(stage["cfg"] if cfg is None else cfg), sampler_name=stage["sampler"],
                 scheduler=stage["scheduler"], positive=positive, negative=negative, latent_image=latent, denoise=1.0)


def _masked(g: Graph, image: list, bg_model: list) -> list:
    """RemoveBackground -> ImageCropToMask (the template's object crop, 1024² with 10% padding on black)."""
    mask = g.add("RemoveBackground", bg_removal_model=bg_model, image=image)
    c = _T["crop"]
    return Graph.o(g.add("ImageCropToMask", images=image, masks=Graph.o(mask), width=c["width"], height=c["height"],
                         pad_factor=c["pad_factor"], grow_mask=c["grow_mask"], background=c["background"]))


def build_trellis(form: dict, plan: dict) -> Graph:
    """Pixal3D / TRELLIS.2 (and Pixal3D multi-view): background removal and crop -> image conditioning -> structure
    sampler -> shape stage sampler -> upsample stage sampler -> shape decode; mesh clean-up (remesh, decimate,
    smooth normals, UV unwrap); texture stage sampler -> texture decode -> baked PBR maps (or vertex colours, or
    none) -> SaveGLB."""
    eco = _eco(form.get("ecosystem"))
    files = plan.get("files") or {}
    multiview = form.get("operation") == "multiview_to_3d"
    seed = _seed(form)
    g = Graph()
    unet_name = files.get("unet") or _T["unet"]["pixal3d_mv" if multiview else eco["id"]]
    unet = Graph.o(g.add("UNETLoader", unet_name=unet_name, weight_dtype="default"))
    clip_vision = Graph.o(g.add("CLIPVisionLoader", clip_name=files.get("clip_vision") or _T["clip_vision"]))
    shape_vae = Graph.o(g.add("VAELoader", title="Shape VAE", vae_name=files.get("shape_vae") or _T["shape_vae"]))
    bg_model = Graph.o(g.add("LoadBackgroundRemovalModel", bg_removal_name=files.get("bg_model") or _T["bg_model"]))

    if multiview:
        views = {}
        for v in VIEWS:
            img = (form.get("views") or {}).get(v)
            if img:
                views[v] = _masked(g, Graph.o(_load_image(g, img, f"{v} view")), bg_model)
        if "front" not in views:
            raise ValueError("Pick the front view.")
        cond = g.add("Pixal3DMultiViewConditioning", clip_vision_model=clip_vision, fov=_T["multiview_fov"], **views)
    else:
        crop = _masked(g, Graph.o(_load_image(g, form.get("image"), "image")), bg_model)
        if eco["id"] == "trellis2":
            cond = g.add("Trellis2Conditioning", clip_vision_model=clip_vision, image=crop)
        else:
            if form.get("estimate_camera", True):
                moge = g.add("LoadMoGeModel", model_name=files.get("moge") or _T["moge"])
                geo = g.add("MoGeInference", moge_model=Graph.o(moge), image=crop, **_T["moge_inference"])
                fov = Graph.o(g.add("MoGeGeometryToFOV", moge_geometry=Graph.o(geo), axis="horizontal", unit="degrees"))
            else:
                fov = _T["camera_angle_x"]
            cond = g.add("Pixal3DConditioning", clip_vision_model=clip_vision, image=crop, camera_angle_x=fov)
    positive, negative = Graph.o(cond, 0), Graph.o(cond, 1)

    # Structure: its own CFG schedule and shift.
    sm = _T["structure_model"]
    s_model = Graph.o(g.add("CFGOverride", model=unet, cfg=sm["cfg_override"][0], start_percent=sm["cfg_override"][1],
                            end_percent=sm["cfg_override"][2]))
    s_model = Graph.o(g.add("RescaleCFG", model=s_model, multiplier=sm["rescale"]))
    s_model = Graph.o(g.add("ModelSamplingSD3", model=s_model, shift=sm["shift"]))
    empty = g.add("EmptyTrellis2LatentStructure", batch_size=1)
    ks_structure = _ks(g, s_model, positive, negative, Graph.o(empty), _T["structure"], seed)
    voxel = g.add("VaeDecodeStructureTrellis2", samples=Graph.o(ks_structure), vae=shape_vae,
                  resolution=_T["structure_resolution"])

    # Shape and upsample: the main CFG schedule; the form's steps / CFG drive the shape sampler.
    hm = _T["shape_model"]
    h_model = Graph.o(g.add("CFGOverride", model=unet, cfg=hm["cfg_override"][0], start_percent=hm["cfg_override"][1],
                            end_percent=hm["cfg_override"][2]))
    h_model = Graph.o(g.add("RescaleCFG", model=h_model, multiplier=hm["rescale"]))
    shape_stage = g.add("Trellis2ShapeStage", positive=positive, negative=negative, voxel=Graph.o(voxel))
    ks_shape = _ks(g, h_model, Graph.o(shape_stage, 0), Graph.o(shape_stage, 1), Graph.o(shape_stage, 2), _T["shape"],
                   seed, steps=form.get("steps"), cfg=form.get("cfg"))
    up = g.add("Trellis2UpsampleStage", positive=Graph.o(shape_stage, 0), negative=Graph.o(shape_stage, 1),
               shape_latent=Graph.o(ks_shape), vae=shape_vae, target_resolution=int(form.get("detail") or _T["target_resolution"]))
    ks_up = _ks(g, h_model, Graph.o(up, 0), Graph.o(up, 1), Graph.o(up, 2), _T["upsample"], seed)
    shape = g.add("VaeDecodeShapeTrellis", samples=Graph.o(ks_up), vae=shape_vae)

    # Mesh clean-up.
    info = g.add("GetMeshInfo", mesh=Graph.o(shape, 0))
    remesh = g.add("RemeshMesh", mesh=Graph.o(info, 0), **_T["remesh"])
    dec = _T["decimate"]
    decimated = g.add("DecimateMesh", mesh=Graph.o(remesh), target_face_count=dec["target_face_count"],
                      placement_mode=dec["placement_mode"])
    smooth = g.add("MeshSmoothNormals", mesh=Graph.o(decimated), crease_angle=_T["crease_angle"])

    texture = form.get("texture") or "baked"
    if texture == "none":
        out_mesh = Graph.o(smooth)
    else:
        tex_stage = g.add("Trellis2TextureStage", positive=Graph.o(up, 0), negative=Graph.o(up, 1),
                          shape_latent=Graph.o(ks_up))
        ks_tex = _ks(g, unet, Graph.o(tex_stage, 0), Graph.o(tex_stage, 1), Graph.o(tex_stage, 2), _T["texture"], seed)
        tex_vae = Graph.o(g.add("VAELoader", title="Texture VAE", vae_name=files.get("texture_vae") or _T["texture_vae"]))
        colors = g.add("VaeDecodeTextureTrellis", samples=Graph.o(ks_tex), vae=tex_vae, shape_subdivides=Graph.o(shape, 1))
        if texture == "vertex":
            out_mesh = Graph.o(g.add("PaintMesh", mesh=Graph.o(smooth), voxel_colors=Graph.o(colors)))
        else:
            size = int(form.get("texture_size") or _T["texture_size"])
            uw = _T["unwrap"]
            unwrapped = g.add("UnwrapMesh", mesh=Graph.o(smooth), segmenter=uw["segmenter"], resolution=size,
                              padding=uw["padding"], weld_distance=uw["weld_distance"])
            baked = g.add("BakeTextureFromVoxel", mesh=Graph.o(unwrapped), voxel_colors=Graph.o(colors),
                          texture_size=size, reference_mesh=Graph.o(shape, 0))
            normal = g.add("BakeNormalMapFromMesh", low_poly=Graph.o(unwrapped), high_poly=Graph.o(remesh),
                           **_T["normal_map"])
            occlusion = g.add("BakeAmbientOcclusion", low_poly=Graph.o(unwrapped), high_poly=Graph.o(remesh),
                              **_T["occlusion"])
            textured = g.add("ApplyTextureToMesh", mesh=Graph.o(unwrapped), base_color=Graph.o(baked, 0),
                             metallic=Graph.o(baked, 1), roughness=Graph.o(baked, 2), occlusion=Graph.o(occlusion),
                             normal_map=Graph.o(normal))
            out_mesh = Graph.o(g.add("MeshSmoothNormals", mesh=Graph.o(textured), crease_angle=_T["crease_angle"]))
    glb = g.add("MeshToFile3D", mesh=out_mesh)
    _save(g, Graph.o(glb), form, plan)
    return g


def build_graph(form: dict, plan: dict) -> dict:
    """-> {"prompt": API graph, "output_nodes": [SaveGLB id]}. Raises ValueError with a message for the user."""
    eco = _eco(form.get("ecosystem"))
    if not eco["targets"]["local"]:
        raise ValueError(eco["local_why"])
    if form.get("operation") not in eco["operations"]:
        raise ValueError(f"{eco['label']} can't do that operation.")
    g = build_hunyuan(form, plan or {}) if eco["kind"] == "hunyuan" else build_trellis(form, plan or {})
    out = [nid for nid, n in g.nodes.items() if n["class_type"] == "SaveGLB"]
    return {"prompt": g.nodes, "output_nodes": out, "output_node": out[-1] if out else None}


# ------------------------------------------------------------------------------------------------
# Civitai (session D consumes this) and results
# ------------------------------------------------------------------------------------------------
WORKFLOW_TAGS = ["civicomfy", "civicomfy-3d"]


def _civitai_seed(form: dict) -> Optional[int]:
    try:
        seed = int(form.get("seed", -1))
    except (TypeError, ValueError):
        return None
    return seed if 0 <= seed <= CIVITAI_SEED_MAX else None


def _polygen_input(form: dict, eco: dict) -> Tuple[Dict[str, Any], List[dict]]:
    """(polyGen input, images [{"path", "image"}]) for one form. Image fields are None; session D fills them."""
    civ = eco["civitai"]
    op = form.get("operation")
    textured = form.get("texture", "none") != "none"
    seed = _civitai_seed(form)
    images: List[dict] = []
    inp: Dict[str, Any] = {"engine": civ["engine"], "model": civ["model"]}
    if eco["kind"] == "hunyuan":
        # Texture off -> shapeGen (the mesh only, 60 Buzz at the defaults); on -> imageTo3D + texGen (+100).
        inp.update({"operation": "imageTo3D" if textured else "shapeGen", "modelVersion": civ["version"],
                    "imageUrl": None, "octreeResolution": int(form["octree_resolution"]),
                    "steps": int(form["civitai_steps"])})
        if textured:
            inp["shouldTexture"] = True
        images.append({"path": ["input", "imageUrl"], "image": form["image"]})
    elif eco["kind"] == "tripo":
        inp.update({"imageUrl": None, "texture": {"none": "no", "standard": "standard", "hd": "HD"}[form["texture"]]})
        if form.get("pbr") and textured:
            inp["pbr"] = True
        if form.get("polycount"):
            inp["faceLimit"] = int(form["polycount"])
        images.append({"path": ["input", "imageUrl"], "image": form["image"]})
    else:  # meshy
        version = civ["version"]
        inp["version"] = version
        if op == "text_to_3d":
            inp.update({"operation": "textTo3D", "prompt": form["prompt"], "mode": "full" if textured else "preview"})
        elif op == "multiview_to_3d":
            views = source_images(form)
            inp.update({"operation": "multiImageTo3D", "imageUrls": [None] * len(views), "shouldTexture": textured})
            images += [{"path": ["input", "imageUrls", i], "image": im} for i, im in enumerate(views)]
        else:
            inp.update({"operation": "imageTo3D", "imageUrl": None, "shouldTexture": textured})
            images.append({"path": ["input", "imageUrl"], "image": form["image"]})
        if textured and form.get("texture_prompt"):
            inp["texturePrompt"] = form["texture_prompt"]
        if textured and form.get("pbr"):
            inp["enablePbr"] = True
        inp["topology"] = form.get("topology") or "triangle"
        if form.get("polycount"):
            inp["targetPolycount"] = int(form["polycount"])
        inp["symmetryMode"] = form.get("symmetry") or "auto"
        if version == "v7" and op == "image_to_3d" and form.get("ultra"):
            inp["ultraMode"] = True
        if version == "v7.1" and form.get("geometry_resolution", "standard") != "standard":
            inp["geometryResolution"] = form["geometry_resolution"]
        if op != "text_to_3d" or version == "v7":
            seed = None  # Meshy documents a seed for text to 3D only
    if seed is not None:
        inp["seed"] = seed
    return inp, images


def to_orchestration(form: dict) -> dict:
    """{"step": {"$type": "polyGen", "priority", "input"}, "workflow": {tags, allowMatureContent}, "images": [{"path",
    "image"}], "unsupported": []} for the models Civitai runs (Hunyuan3D 2.0 / 2.1 / 2.0 mini, Tripo, Meshy).
    Session D uploads the source pictures into the None image fields and prices the step from octreeResolution and
    steps (Hunyuan3D), texture / pbr (Tripo) or version / shouldTexture / ultraMode / geometryResolution (Meshy).
    Models that run only on this machine return no step and say why in "unsupported"."""
    eco = _eco(form.get("ecosystem"))
    if not eco["targets"]["civitai"]:
        return {"step": None, "workflow": None, "images": [], "unsupported": [eco.get("civitai_why") or _CIVITAI_WHY]}
    inp, images = _polygen_input(form, eco)
    return {"step": {"$type": "polyGen", "priority": form.get("priority") or "low", "input": inp},
            "workflow": {"tags": list(WORKFLOW_TAGS), "allowMatureContent": False},
            "images": images, "unsupported": []}


def output_entry(filename: str, subfolder: str = "", type_: str = "output", poster: Optional[dict] = None,
                 url: Optional[str] = None) -> dict:
    """The job output for one 3D file: {"kind": "3d", "filename", "subfolder", "type", "format", "poster"?, "url"?}.
    Session D: use it for Civitai .glb results once they're saved into the output folder."""
    fmt = filename.rsplit(".", 1)[-1].lower() if "." in filename else "glb"
    out = {"kind": "3d", "filename": filename, "subfolder": subfolder or "", "type": type_ or "output", "format": fmt}
    if poster:
        out["poster"] = poster
    if url:
        out["url"] = url
    return out


def outputs_from_history(node_outputs: dict, form: Optional[dict] = None) -> List[dict]:
    """ComfyUI history `outputs` ({node id: {"3d": [{filename, subfolder, type}], ...}}) -> job outputs, with the
    form's first source image as the poster."""
    images = source_images(form or {})
    poster = images[0] if images else None
    out = []
    for node_out in (node_outputs or {}).values():
        for f in (node_out or {}).get("3d") or []:
            if isinstance(f, dict) and f.get("filename"):
                out.append(output_entry(f["filename"], f.get("subfolder") or "", f.get("type") or "output", poster))
    return out
