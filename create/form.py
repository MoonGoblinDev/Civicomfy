"""The Create form: schema, per-ecosystem rules, normalisation, and the Civitai (orchestration) mapping.

OWNER: session C. The UI renders the form from `schema()` (GET /civicomfy/create/schema), so these rules live in
one place. Session D's remote runner builds Civitai requests with `to_orchestration(form)`.

Form shape (what the UI sends; `normalize()` fills defaults and clamps):

    {"type": "image",
     "operation": "createImage" | "createVariant" | "editImage",
     "ecosystem": "sdxl",                         # an ECOSYSTEMS key
     "model": {"source": "civitai", "model_id", "version_id", "name", "version_name", "base_model", "air"?,
               "file_id"?, "filename"?, "size"?, "sha256"?}
            | {"source": "builtin", "id": "turbo"}            # one of the ecosystem's built-in models
            | {"source": "local", "folder": "checkpoints", "filename": "x.safetensors"},
     "resources": [{"source": "civitai"|"local", "type": "lora"|"embedding", "model_id", "version_id", "name",
                    "version_name", "air"?, "strength": 0.8, "trigger_words"?: [...], "negative"?: bool,
                    "folder"?, "filename"?}],                  # at most 9
     "prompt": str, "negative_prompt": str,
     "width": int, "height": int, "aspect": "1:1",
     "quantity": int,
     "cfg_scale": float, "steps": int, "sampler": str, "scheduler": str | None, "seed": int | None,
     "clip_skip": int | None,                                 # SD1 family only
     "vae": resource | None,
     "control_nets": [{"image": IMAGE, "preprocessor": "openpose", "weight": 0.8, "start": 0.0, "end": 1.0,
                       "model": resource | None}],            # at most 4, SD family only
     "image": IMAGE | None, "images": [IMAGE], "strength": 0.7,   # Variation / Edit sources
     "output_format": "png" | "jpeg" | "webP", "priority": "high"|"normal"|"low", "mature": bool,
     "save_to_output": bool}

    IMAGE = {"filename", "subfolder", "type": "input"|"output"|"temp"}  (a file ComfyUI can serve via /view)
"""
from __future__ import annotations

import copy
import math
import sys
import random
from typing import Any, Dict, List, Optional, Tuple

from . import samplers as S

OPERATIONS = [
    {"id": "createImage", "label": "Text to image"},
    {"id": "createVariant", "label": "Variation"},
    {"id": "editImage", "label": "Edit"},
]
TYPES = [
    {"id": "image", "label": "Image", "available": True},
    {"id": "video", "label": "Video", "available": False, "why": "Video comes in a later version."},
    {"id": "audio", "label": "Audio", "available": False, "why": "Audio comes in a later version."},
    {"id": "3d", "label": "3D", "available": False, "why": "3D comes in a later version."},
    {"id": "upscale", "label": "Upscale", "available": False, "why": "Use Upscale on a result in the queue."},
    {"id": "background", "label": "Remove background", "available": False, "why": "Comes in a later version."},
]

MAX_RESOURCES = 9
MAX_CONTROLNETS = 4
MAX_PROMPT = 10000
OUTPUT_FORMATS = [{"id": "png", "label": "PNG"}, {"id": "jpeg", "label": "JPEG"}, {"id": "webP", "label": "WebP"}]
# On Civitai, step priority "normal" adds a fixed 10 Buzz and "low" adds none (whatif, 2026-12-04), so "low" is the
# default and is shown as Standard. Locally, High puts the run at the front of ComfyUI's queue.
PRIORITIES = [{"id": "low", "label": "Standard", "civitai_fee": 0, "civitai_hint": "No extra Buzz · may wait longer in Civitai's queue"},
              {"id": "normal", "label": "Faster", "civitai_fee": 10, "civitai_hint": "+10 Buzz per run"},
              {"id": "high", "label": "Fastest", "civitai_fee": 20, "civitai_hint": "+20 Buzz per run"}]
SCHEDULERS = ["simple", "normal", "karras", "exponential", "sgm_uniform", "beta", "ddim_uniform"]

CONTROLNET_PREPROCESSORS = [
    # id (graph_builder.PREPROCESSORS), label, orchestration enum, needs comfyui_controlnet_aux locally
    {"id": "none", "label": "None (already a control map)", "civitai": None, "needs_aux": False},
    {"id": "canny", "label": "Canny", "civitai": "canny", "needs_aux": False},
    {"id": "depth", "label": "Depth", "civitai": "depthAnythingV2", "needs_aux": True},
    {"id": "openpose", "label": "OpenPose", "civitai": "openpose", "needs_aux": True},
    {"id": "dwpose", "label": "DWPose", "civitai": "dwpose", "needs_aux": True},
    {"id": "lineart", "label": "Lineart", "civitai": "lineartStandard", "needs_aux": True},
    {"id": "lineart_anime", "label": "Lineart (anime)", "civitai": "lineartAnime", "needs_aux": True},
    {"id": "scribble", "label": "Scribble", "civitai": "scribble", "needs_aux": True},
    {"id": "softedge", "label": "Soft edge", "civitai": "hed", "needs_aux": True},
    {"id": "mlsd", "label": "Lines (M-LSD)", "civitai": "mlsd", "needs_aux": True},
    {"id": "normal", "label": "Normal map", "civitai": "baeNormal", "needs_aux": True},
    {"id": "tile", "label": "Tile", "civitai": "tile", "needs_aux": True},
]
_PRE_BY_ID = {p["id"]: p for p in CONTROLNET_PREPROCESSORS}

# ------------------------------------------------------------------------------------------------
# sizes and samplers
# ------------------------------------------------------------------------------------------------
def _sizes(*rows) -> List[dict]:
    return [{"aspect": a, "width": w, "height": h} for a, w, h in rows]


SIZES_SD1 = _sizes(("3:2", 768, 512), ("1:1", 512, 512), ("2:3", 512, 768), ("4:3", 640, 480), ("3:4", 480, 640),
                   ("16:9", 896, 512), ("9:16", 512, 896), ("1:1 large", 768, 768))
SIZES_SDXL = _sizes(("3:2", 1216, 832), ("1:1", 1024, 1024), ("2:3", 832, 1216), ("4:3", 1152, 896),
                    ("3:4", 896, 1152), ("16:9", 1344, 768), ("9:16", 768, 1344), ("21:9", 1536, 640),
                    ("9:21", 640, 1536))
SIZES_FLUX1 = _sizes(("3:2", 1216, 832), ("1:1", 1024, 1024), ("2:3", 832, 1216), ("4:3", 1152, 896),
                     ("3:4", 896, 1152))
SIZES_MP1 = SIZES_SDXL
SIZES_QWEN = _sizes(("3:2", 1584, 1056), ("1:1", 1328, 1328), ("2:3", 1056, 1584), ("4:3", 1472, 1104),
                    ("3:4", 1104, 1472), ("16:9", 1664, 928), ("9:16", 928, 1664))
SIZES_WAN5B = _sizes(("16:9", 1280, 704), ("1:1", 1024, 1024), ("9:16", 704, 1280), ("3:2", 1152, 768),
                     ("2:3", 768, 1152))
SIZES_WAN14B = _sizes(("1:1", 1024, 1024), ("16:9", 1280, 720), ("9:16", 720, 1280), ("4:3", 1024, 768),
                      ("3:4", 768, 1024))
SIZES_API = _sizes(("1:1", 1024, 1024), ("3:2", 1536, 1024), ("2:3", 1024, 1536), ("16:9", 1344, 768),
                   ("9:16", 768, 1344))

_SD_ALL = ["Euler a", "Euler", "DPM++ 2M Karras", "DPM++ SDE Karras", "DPM++ 2M SDE Karras", "DPM++ 2M",
           "DPM++ SDE", "DPM++ 2M SDE", "DPM++ 3M SDE Karras", "DPM++ 2M SDE Exponential", "DPM++ 2S a",
           "DPM++ 2S a Karras", "Heun", "LMS", "LMS Karras", "DPM2", "DPM2 a", "DPM2 Karras", "DPM2 a Karras",
           "DDIM", "UniPC", "LCM", "DPM fast", "DPM adaptive"]
SAMPLERS_SD = ([{"value": v, "label": v, "groups": g} for v, g in [
    ("Euler a", ["fast", "popular"]), ("Euler", ["fast", "popular"]), ("DPM++ 2M Karras", ["popular"]),
    ("DPM++ SDE Karras", ["popular"]), ("DPM++ 2M SDE Karras", ["popular"]), ("LCM", ["fast"]),
    ("DPM++ 2M", ["fast"])]] +
    [{"value": v, "label": v, "groups": []} for v in _SD_ALL
     if v not in ("Euler a", "Euler", "DPM++ 2M Karras", "DPM++ SDE Karras", "DPM++ 2M SDE Karras", "LCM",
                  "DPM++ 2M")])


def _comfy_samplers(popular: List[str], fast: List[str]) -> List[dict]:
    labels = {"euler": "Euler", "euler_ancestral": "Euler a", "heun": "Heun", "dpmpp_2m": "DPM++ 2M",
              "dpmpp_2m_sde": "DPM++ 2M SDE", "uni_pc": "UniPC", "res_multistep": "Res Multistep",
              "deis": "DEIS", "lcm": "LCM", "er_sde": "ER SDE", "ddim": "DDIM", "dpmpp_sde": "DPM++ SDE",
              "ipndm": "iPNDM"}
    order = list(dict.fromkeys(popular + fast + list(labels)))
    return [{"value": v, "label": labels.get(v, v), "groups": [g for g, lst in (("fast", fast), ("popular", popular))
                                                              if v in lst]} for v in order]


SAMPLERS_FLUX = _comfy_samplers(["euler", "heun", "dpmpp_2m", "uni_pc", "deis"], ["euler"])
SAMPLERS_ZIMAGE = _comfy_samplers(["res_multistep", "euler", "dpmpp_2m"], ["res_multistep", "euler"])
SAMPLERS_QWEN = _comfy_samplers(["euler", "res_multistep", "dpmpp_2m", "uni_pc"], ["euler"])
SAMPLERS_WAN = _comfy_samplers(["uni_pc", "euler", "dpmpp_2m"], ["euler", "uni_pc"])


def _presets(cfg: Tuple[float, float, float], steps: Tuple[int, int, int]) -> Dict[str, Any]:
    return {"cfg": {"Creative": cfg[0], "Balanced": cfg[1], "Precise": cfg[2]},
            "steps": {"Fast": steps[0], "Balanced": steps[1], "High": steps[2]}}


# ------------------------------------------------------------------------------------------------
# ecosystems
# ------------------------------------------------------------------------------------------------
# local:  "core" (graph_builder core builder) | "template" (templates.py) | None (can't run here; see local_why)
# civitai: the orchestration engine/ecosystem to send, or None.
# controls: which form controls apply.
_SD_CONTROLS = {"negative": True, "cfg": True, "steps": True, "sampler": True, "scheduler": False, "seed": True,
                "clip_skip": False, "resources": ["lora", "embedding"], "vae": True, "controlnet": True,
                "sizes": "free"}
_TEMPLATE_CONTROLS = {"negative": True, "cfg": True, "steps": True, "sampler": True, "scheduler": True,
                      "seed": True, "clip_skip": False, "resources": ["lora"], "vae": False, "controlnet": False,
                      "sizes": "free"}
_API_CONTROLS = {"negative": False, "cfg": False, "steps": False, "sampler": False, "scheduler": False,
                 "seed": True, "clip_skip": False, "resources": [], "vae": False, "controlnet": False,
                 "sizes": "aspect"}


def _eco(id_, label, group, family, base_models, *, local, civitai, operations, sizes, samplers=None,
         presets=None, controls=None, quantity=(4, 4), size_step=16, size_range=(256, 2048),
         default_model=None, builtin_models=None, defaults=None, ops_civitai=None, local_why=None,
         civitai_why=None, notes=None, vram_gb=None, default_negative="", requires_model=None, size_mp=None):
    ctrl = dict(controls or _SD_CONTROLS)
    return {"id": id_, "label": label, "group": group, "family": family, "base_models": list(base_models),
            "local": local, "civitai": civitai, "operations": list(operations),
            "operations_civitai": list(ops_civitai if ops_civitai is not None else operations),
            "sizes": sizes, "size_step": size_step, "size_range": list(size_range),
            "size_mp": list(size_mp) if size_mp else None, "samplers": samplers or [],
            "presets": presets or _presets((4, 7, 10), (15, 25, 40)), "controls": ctrl,
            "quantity": {"local": quantity[0], "civitai": quantity[1]}, "default_model": default_model,
            "builtin_models": builtin_models or [], "defaults": defaults or {}, "local_why": local_why,
            "civitai_why": civitai_why, "notes": notes or "", "vram_gb": vram_gb, "default_negative": default_negative,
            "requires_model": bool(requires_model if requires_model is not None else (local == "core"))}


def _civ_model(model_id, version_id, name, version_name, base_model, air, filename=None, size=None):
    return {"source": "civitai", "model_id": model_id, "version_id": version_id, "name": name,
            "version_name": version_name, "base_model": base_model, "air": air, "type": "Checkpoint",
            "filename": filename, "size": size}


_SD_NEG = "worst quality, low quality, blurry"
_SD1 = dict(_SD_CONTROLS, clip_skip=True)

ECOSYSTEMS: Dict[str, dict] = {}


def _add(e: dict) -> None:
    ECOSYSTEMS[e["id"]] = e


_add(_eco("sd1", "SD 1.5", "Stable Diffusion", "sd1", ["SD 1.4", "SD 1.5", "SD 1.5 LCM", "SD 1.5 Hyper"],
          local="core", civitai={"engine": "sdcpp", "ecosystem": "sd1"},
          operations=["createImage", "createVariant"], sizes=SIZES_SD1, samplers=SAMPLERS_SD,
          presets=_presets((4, 7, 10), (15, 25, 40)), controls=_SD1, quantity=(8, 12), size_range=(256, 1024),
          default_model=_civ_model(4384, 128713, "DreamShaper", "8", "SD 1.5",
                                   "urn:air:sd1:checkpoint:civitai:4384@128713", "DreamShaper8_pruned.safetensors",
                                   2132626066),
          defaults={"cfg_scale": 7, "steps": 25, "sampler": "Euler a", "clip_skip": 2, "width": 512, "height": 512},
          vram_gb=4, default_negative=_SD_NEG))
for _id, _label, _bm, _model, _defaults in [
    ("sdxl", "SDXL", ["SDXL 1.0", "SDXL Lightning", "SDXL Hyper", "SDXL 0.9", "SDXL 1.0 LCM", "SDXL Turbo",
                      "SDXL Distilled"],
     _civ_model(101055, 128078, "SD XL", "v1.0 VAE fix", "SDXL 1.0", "urn:air:sdxl:checkpoint:civitai:101055@128078",
                "sd_xl_base_1.0_0.9vae.safetensors", 6938040682), {"cfg_scale": 7, "steps": 25}),
    ("pony", "Pony", ["Pony"],
     _civ_model(257749, 290640, "Pony Diffusion V6 XL", "V6 (start with this one)", "Pony",
                "urn:air:sdxl:checkpoint:civitai:257749@290640", "v6.safetensors", 6938040706),
     {"cfg_scale": 7, "steps": 25}),
    ("illustrious", "Illustrious", ["Illustrious"],
     _civ_model(795765, 889818, "Illustrious-XL", "v0.1", "Illustrious",
                "urn:air:sdxl:checkpoint:civitai:795765@889818", "Illustrious-XL-v0.1.safetensors", 6938040714),
     {"cfg_scale": 6, "steps": 28}),
    ("noobai", "NoobAI", ["NoobAI"],
     _civ_model(833294, 1116447, "NoobAI-XL (NAI-XL)", "Epsilon-pred 1.1-Version", "NoobAI",
                "urn:air:sdxl:checkpoint:civitai:833294@1116447", "NoobAI-XL-v1.1.safetensors", 7105349958),
     {"cfg_scale": 5, "steps": 28}),
]:
    _add(_eco(_id, _label, "Stable Diffusion XL", "sdxl" if _id == "sdxl" else _id, _bm, local="core",
              civitai={"engine": "sdcpp", "ecosystem": "sdxl"}, operations=["createImage", "createVariant"],
              sizes=SIZES_SDXL, samplers=SAMPLERS_SD, presets=_presets((4, _defaults["cfg_scale"], 10), (15, 25, 40)),
              quantity=(4, 12), default_model=_model,
              defaults=dict(_defaults, sampler="Euler a", width=1024, height=1024), vram_gb=8,
              default_negative=_SD_NEG))

_add(_eco("flux1", "Flux.1", "Flux", "flux1", ["Flux.1 D", "Flux.1 S", "Flux.1 Krea"], local="template",
          civitai={"engine": "sdcpp", "ecosystem": "flux1"}, operations=["createImage", "createVariant"],
          sizes=SIZES_FLUX1, samplers=SAMPLERS_FLUX, presets=_presets((2.5, 3.5, 5.0), (12, 20, 30)),
          controls=dict(_TEMPLATE_CONTROLS, negative=False, vae=False), quantity=(4, 4), size_range=(832, 1216),
          builtin_models=[
              {"id": "dev", "label": "Flux.1 Dev", "variant_id": "main:flux1:flux1-dev.safetensors",
               "recipe": "flux1_dev", "civitai_air": "urn:air:flux1:checkpoint:civitai:618692@691639",
               "license": "FLUX.1 [dev] non-commercial licence"},
              {"id": "krea", "label": "Flux.1 Krea Dev", "variant_id": "main:flux1:flux1-krea-dev_fp8_scaled.safetensors",
               "recipe": "flux1_dev", "civitai_air": "urn:air:flux1:checkpoint:civitai:618692@2068000",
               "license": "FLUX.1 [dev] non-commercial licence"},
              {"id": "schnell", "label": "Flux.1 Schnell (4 steps)", "variant_id": "main:flux1:flux1-schnell.safetensors",
               "recipe": "flux1_schnell", "civitai_air": "urn:air:flux1:checkpoint:civitai:618692@699279",
               "defaults": {"steps": 4}},
          ],
          default_model={"source": "builtin", "id": "krea"},
          defaults={"cfg_scale": 3.5, "steps": 20, "sampler": "euler", "scheduler": "simple", "width": 1024,
                    "height": 1024}, vram_gb=12,
          notes="Flux ignores the negative prompt. CFG here is Flux's guidance (3.5 is the model's own)."))
_add(_eco("flux1_kontext", "Flux.1 Kontext", "Flux", "flux1", ["Flux.1 Kontext"], local="template",
          civitai={"engine": "flux1-kontext", "model": "dev"}, operations=["editImage"],
          sizes=SIZES_FLUX1, samplers=SAMPLERS_FLUX, presets=_presets((2.0, 2.5, 4.0), (12, 20, 30)),
          controls=dict(_TEMPLATE_CONTROLS, negative=False), quantity=(4, 4),
          builtin_models=[{"id": "kontext_dev", "label": "Flux.1 Kontext Dev",
                           "variant_id": "main:flux1:flux1-dev-kontext_fp8_scaled.safetensors",
                           "recipe": "flux1_kontext", "license": "FLUX.1 [dev] non-commercial licence"}],
          default_model={"source": "builtin", "id": "kontext_dev"},
          defaults={"cfg_scale": 2.5, "steps": 20, "sampler": "euler", "scheduler": "simple", "width": 1024,
                    "height": 1024, "operation": "editImage"}, vram_gb=12,
          notes="Edits the source image from your prompt; the size follows the source."))
for _id, _label, _bm, _fam, _ver, _models in [
    ("flux2_klein_4b", "Flux.2 Klein 4B", ["Flux.2 Klein 4B", "Flux.2 Klein 4B-base"], "flux2_klein_4b", "4b", [
        {"id": "distilled", "label": "Klein 4B (4 steps)", "variant_id": "main:flux2_klein_4b:flux-2-klein-4b-fp8.safetensors",
         "recipe": "flux2_klein_4b", "civitai": {"modelVersion": "4b"}, "defaults": {"steps": 4, "cfg_scale": 1}},
        {"id": "base", "label": "Klein 4B base", "variant_id": "main:flux2_klein_4b:flux-2-klein-base-4b-fp8.safetensors",
         "recipe": "flux2_klein_4b_base", "civitai": {"modelVersion": "4b-base"},
         "defaults": {"steps": 20, "cfg_scale": 5}}]),
    ("flux2_klein_9b", "Flux.2 Klein 9B", ["Flux.2 Klein 9B", "Flux.2 Klein 9B-base"], "flux2_klein_9b", "9b", [
        {"id": "distilled", "label": "Klein 9B KV (4 steps)",
         "variant_id": "main:flux2_klein_9b:flux-2-klein-9b-kv-fp8.safetensors", "recipe": "flux2_klein_4b",
         "civitai": {"modelVersion": "9b"}, "defaults": {"steps": 4, "cfg_scale": 1}}]),
]:
    _add(_eco(_id, _label, "Flux", _fam, _bm, local="template",
              civitai={"engine": "sdcpp", "ecosystem": "flux2Klein"},
              operations=["createImage", "createVariant", "editImage"], sizes=SIZES_MP1, samplers=SAMPLERS_FLUX,
              presets=_presets((1.0, 1.0, 2.0) if _models[0]["id"] == "distilled" else (3.5, 5, 7), (4, 4, 8)),
              controls=dict(_TEMPLATE_CONTROLS), quantity=(4, 4), size_range=(512, 2048),
              builtin_models=_models, default_model={"source": "builtin", "id": _models[0]["id"]},
              defaults={"cfg_scale": 1, "steps": 4, "sampler": "euler", "scheduler": "simple", "width": 1024,
                        "height": 1024}, vram_gb=8 if _ver == "4b" else 14,
              notes="The 4-step models ignore the negative prompt; the base model uses it."))
_add(_eco("z_image", "Z-Image", "Z-Image", "z_image", ["ZImageTurbo", "ZImageBase"], local="template",
          civitai={"engine": "sdcpp", "ecosystem": "zImage"}, operations=["createImage", "createVariant"],
          ops_civitai=["createImage"], sizes=SIZES_MP1, samplers=SAMPLERS_ZIMAGE,
          presets=_presets((1.0, 1.0, 2.0), (6, 8, 12)), controls=dict(_TEMPLATE_CONTROLS), quantity=(4, 12),
          builtin_models=[
              {"id": "turbo", "label": "Z-Image Turbo", "variant_id": "main:z_image:z_image_turbo_int8_convrot.safetensors",
               "recipe": "z_image_turbo", "civitai": {"model": "turbo"}, "defaults": {"steps": 8, "cfg_scale": 1}},
              {"id": "base", "label": "Z-Image Base", "variant_id": "main:z_image:z_image_int8_convrot.safetensors",
               "recipe": "z_image_base", "civitai": {"model": "base"}, "defaults": {"steps": 25, "cfg_scale": 4}},
          ],
          default_model={"source": "builtin", "id": "turbo"},
          defaults={"cfg_scale": 1, "steps": 8, "sampler": "res_multistep", "scheduler": "simple", "width": 1024,
                    "height": 1024}, vram_gb=8, notes="Turbo ignores the negative prompt."))
_add(_eco("anima", "Anima", "Other open models", "anima", ["Anima"], local="template",
          civitai={"engine": "sdcpp", "ecosystem": "anima"}, operations=["createImage"], sizes=SIZES_MP1,
          samplers=SAMPLERS_FLUX, presets=_presets((3, 4, 6), (20, 30, 40)),
          controls=dict(_TEMPLATE_CONTROLS, scheduler=False), quantity=(4, 12),
          # The official model is on Civitai (CircleStone Labs x Comfy Org); Swap lists its other versions.
          default_model=_civ_model(2458426, 3499121, "Anima", "turbo-v1.2b", "Anima",
                                   "urn:air:anima:checkpoint:civitai:2458426@3499121", "anima-turbo-v1.2b.safetensors",
                                   4182230656),
          defaults={"cfg_scale": 1, "steps": 10, "sampler": "euler", "width": 1024, "height": 1024}, vram_gb=8,
          notes="A 2B anime model with the Qwen 0.6B text encoder and the Qwen Image VAE."))
_add(_eco("qwen_image", "Qwen Image", "Qwen", "qwen_image", ["Qwen"], local="template",
          civitai={"engine": "sdcpp", "ecosystem": "qwen", "model": "20b"},
          operations=["createImage", "createVariant", "editImage"], sizes=SIZES_QWEN, samplers=SAMPLERS_QWEN,
          presets=_presets((2.5, 4.0, 5.0), (12, 20, 40)), controls=dict(_TEMPLATE_CONTROLS), quantity=(2, 12),
          size_step=8, builtin_models=[
              {"id": "qwen_image", "label": "Qwen-Image", "variant_id": "main:qwen_image:qwen_image_fp8_e4m3fn.safetensors",
               "recipe": "qwen_image", "civitai": {"version": "latest"}},
              {"id": "qwen_image_2512", "label": "Qwen-Image 2512",
               "variant_id": "main:qwen_image:qwen_image_2512_fp8_e4m3fn.safetensors", "recipe": "qwen_image",
               "civitai": {"version": "2512"}},
          ],
          default_model={"source": "builtin", "id": "qwen_image"},
          defaults={"cfg_scale": 4.0, "steps": 20, "sampler": "euler", "scheduler": "simple", "width": 1328,
                    "height": 1328}, vram_gb=20,
          notes="Edit uses Qwen-Image-Edit 2511, downloaded separately."))
_add(_eco("wan22_5b", "Wan 2.2 5B", "Wan", "wan22_5b", ["Wan Video 2.2 TI2V-5B"], local="template",
          civitai={"engine": "wan", "version": "v2.2-5b", "provider": "fal"}, operations=["createImage"],
          sizes=SIZES_WAN5B, samplers=SAMPLERS_WAN, presets=_presets((3.5, 5.0, 7.0), (12, 20, 30)),
          controls=dict(_TEMPLATE_CONTROLS, resources=["lora"]), quantity=(2, 10), size_step=16,
          builtin_models=[{"id": "ti2v_5b", "label": "Wan 2.2 TI2V 5B",
                           "variant_id": "main:wan22_5b:wan2.2_ti2v_5B_fp16.safetensors", "recipe": "wan22_5b"}],
          default_model={"source": "builtin", "id": "ti2v_5b"},
          defaults={"cfg_scale": 5, "steps": 20, "sampler": "uni_pc", "scheduler": "simple", "width": 1280,
                    "height": 704}, vram_gb=12, notes="A still image from Wan's video model (one frame)."))
_add(_eco("wan22_a14b", "Wan 2.2 14B", "Wan", "wan22_a14b", ["Wan Video 2.2 T2V-A14B"], local="template",
          civitai={"engine": "wan", "version": "v2.2", "provider": "fal"}, operations=["createImage"],
          sizes=SIZES_WAN14B, samplers=SAMPLERS_WAN, presets=_presets((2.5, 3.5, 5.0), (12, 20, 30)),
          controls=dict(_TEMPLATE_CONTROLS), quantity=(1, 10),
          builtin_models=[{"id": "t2v_a14b", "label": "Wan 2.2 T2V A14B (high + low noise)",
                           "variant_id": "main:wan22_a14b:wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors",
                           "pair_variant_id": "main:wan22_a14b:wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors",
                           "recipe": "wan22_a14b"}],
          default_model={"source": "builtin", "id": "t2v_a14b"},
          defaults={"cfg_scale": 3.5, "steps": 20, "sampler": "euler", "scheduler": "simple", "width": 1024,
                    "height": 1024}, vram_gb=24,
          notes="Two 14B models (high and low noise), each about 14 GB."))

# Other open models, each rebuilt from its official ComfyUI template (create/templates.py).
_OPEN_CONTROLS = dict(_TEMPLATE_CONTROLS, scheduler=False)
_add(_eco("ernie", "ERNIE Image", "Other open models", "ernie_image", ["Ernie"], local="template",
          civitai={"engine": "comfy", "ecosystem": "ernie", "model": "ernie"}, operations=["createImage"],
          sizes=SIZES_MP1, samplers=SAMPLERS_FLUX, presets=_presets((1, 4, 5), (8, 20, 30)), controls=_OPEN_CONTROLS,
          quantity=(4, 12), builtin_models=[
              {"id": "turbo", "label": "ERNIE Image Turbo", "variant_id": "main:ernie_image:ernie-image-turbo.safetensors",
               "recipe": "ernie_turbo", "defaults": {"steps": 8, "cfg_scale": 1}},
              {"id": "base", "label": "ERNIE Image", "variant_id": "main:ernie_image:ernie-image.safetensors",
               "recipe": "ernie", "defaults": {"steps": 20, "cfg_scale": 4}}],
          default_model={"source": "builtin", "id": "turbo"},
          defaults={"cfg_scale": 1, "steps": 8, "sampler": "euler", "width": 1024, "height": 1024}, vram_gb=16,
          notes="Turbo ignores the negative prompt; the base model uses it."))
_add(_eco("chroma", "Chroma", "Other open models", "chroma", ["Chroma"], local="template",
          civitai={"engine": "comfy", "ecosystem": "chroma"}, operations=["createImage"], sizes=SIZES_MP1,
          samplers=SAMPLERS_FLUX, presets=_presets((3, 3.5, 5), (20, 26, 40)), controls=_OPEN_CONTROLS,
          quantity=(4, 12), builtin_models=[
              {"id": "chroma1_hd", "label": "Chroma1-HD", "variant_id": "main:chroma:Chroma1-HD-fp8mixed.safetensors",
               "recipe": "chroma"}],
          default_model={"source": "builtin", "id": "chroma1_hd"},
          defaults={"cfg_scale": 3.5, "steps": 26, "sampler": "euler", "width": 1024, "height": 1024}, vram_gb=12))
ECOSYSTEMS["chroma"]["civitai_needs_model"] = True
# Krea 2's ~1 MP buckets (Civitai's krea2.graph.ts): the sizes both its FAL tiers and its comfy builds take.
SIZES_KREA2 = _sizes(("16:9", 1376, 768), ("4:3", 1184, 896), ("3:2", 1248, 832), ("1:1", 1024, 1024),
                     ("4:5", 928, 1152), ("2:3", 832, 1248), ("9:16", 768, 1376))
_add(_eco("krea2", "Krea 2", "Other open models", "krea2", ["Krea 2", "Krea 2 Turbo"], local="template",
          civitai={"engine": "comfy", "ecosystem": "krea2"},
          operations=["createImage"], sizes=SIZES_KREA2, samplers=SAMPLERS_FLUX, presets=_presets((1, 1, 2), (6, 8, 12)),
          controls=_OPEN_CONTROLS, quantity=(4, 4), builtin_models=[
              {"id": "turbo", "label": "Krea 2 Turbo", "variant_id": "main:krea2:krea2_turbo_int8_convrot.safetensors",
               "recipe": "krea2"}],
          default_model={"source": "builtin", "id": "turbo"},
          defaults={"cfg_scale": 1, "steps": 8, "sampler": "euler", "width": 1024, "height": 1024}, vram_gb=16,
          notes="Turbo: 8 steps, ignores the negative prompt."))
# MiniMax H3 Image's 2K table (Civitai's minimax-h3-image.graph.ts): the engine takes 4 to 20 MP, so these are its
# smallest sizes at each ratio. Its official template runs at 2048 x 2048 too.
SIZES_H3_IMAGE = _sizes(("16:9", 2784, 1568), ("3:2", 2560, 1696), ("4:3", 2400, 1792), ("1:1", 2048, 2048),
                        ("3:4", 1792, 2400), ("2:3", 1696, 2560), ("9:16", 1568, 2784))
_add(_eco("minimax_h3_image", "MiniMax H3 Image", "Other open models", "minimax_h3_image", ["MiniMax H3 Image"],
          local="template", civitai={"engine": "comfy", "ecosystem": "h3-image"},
          operations=["createImage"], sizes=SIZES_H3_IMAGE, samplers=SAMPLERS_FLUX, presets=_presets((1, 1, 2), (4, 6, 10)),
          size_range=(512, 5120), size_mp=(4, 20), size_step=32,
          controls=_OPEN_CONTROLS, quantity=(2, 4), builtin_models=[
              {"id": "h3_image", "label": "MiniMax H3 Image",
               "variant_id": "main:minimax_h3_image:minimax_h3_image_pruned_int8_convrot.safetensors",
               "recipe": "minimax_h3_image"}],
          default_model={"source": "builtin", "id": "h3_image"},
          defaults={"cfg_scale": 1, "steps": 6, "sampler": "euler", "width": 2048, "height": 2048}, vram_gb=32,
          notes="Heavy: a 32B text encoder."))

# CFG / steps that suit each version, applied when the model changes (Create's Swap and version menu): keyed by
# Civitai version id, else by the version's base model. Krea 2 values are Civitai's own (krea2.graph.ts).
ECOSYSTEMS["krea2"]["model_defaults"] = {
    "3072329": {"cfg_scale": 3.5, "steps": 30}, "3072332": {"cfg_scale": 1, "steps": 8},
    "Krea 2": {"cfg_scale": 3.5, "steps": 30}, "Krea 2 Turbo": {"cfg_scale": 1, "steps": 8}}
# Anima: the turbo versions are distilled (CFG 1, ~10 steps); base / aesthetic are not (ComfyUI's template: 30 / 4).
ECOSYSTEMS["anima"]["model_defaults"] = {"turbo": {"cfg_scale": 1, "steps": 10}, "*": {"cfg_scale": 4, "steps": 30}}

# API-only models: they only run on their maker's servers (catalog classification "api_only").
for _id, _label, _fam, _civ, _ops in [
    ("gpt_image", "GPT Image (OpenAI)", "openai_api", {"engine": "openai", "model": "gpt-image-2"},
     ["createImage", "editImage"]),
    ("nano_banana", "Nano Banana (Google)", "google_api", {"engine": "google", "model": "nano-banana-2"},
     ["createImage", "editImage"]),
    ("seedream", "Seedream (ByteDance)", "seedream_api", {"engine": "seedream", "version": "v4.5"},
     ["createImage", "editImage"]),
    ("grok", "Grok Imagine (xAI)", "grok_api", {"engine": "grok"}, ["createImage", "editImage"]),
    ("flux2_pro", "Flux.2 Pro (BFL)", "flux_api", {"engine": "flux2", "model": "pro"}, ["createImage", "editImage"]),
    ("qwen_hosted", "Qwen Image 2.0 (Alibaba)", "qwen_api", {"engine": "qwen", "model": "2.0"},
     ["createImage", "editImage"]),
]:
    _add(_eco(_id, _label, "API-only models", _fam, [], local=None, civitai=_civ, operations=_ops,
              sizes=SIZES_API, controls=dict(_API_CONTROLS), quantity=(0, 4),
              defaults={"width": 1024, "height": 1024},
              local_why="API-only model: it only runs on its maker's servers, so it can't run on your GPU. "
                        "Run it on Civitai."))

# 2026 additions (MOSS, Flux.3 Klein, Lens, HiDream, Flux.3, MAI...): create/families_2026.py.
from . import families_2026 as F26  # noqa: E402
F26.register(_add, sys.modules[__name__])

# ---------------------------------------------------------------------------------------------------------------
# Controls per target and version: a field shows only where the model uses it. Each override is
# {"all": {...}, "local": {...}, "civitai": {...}} on the ecosystem ("control_overrides"), on a built-in model, or in
# the ecosystem's "model_control_overrides" (keyed like model_defaults: version id, base model, a word in the version
# name, "*"). tests/test_create_controls.py checks every shown field changes the graph or the Civitai request.
# "negative": "cfg>1" shows the negative prompt only when CFG is above 1 (the handler drops it at CFG 1).
# ---------------------------------------------------------------------------------------------------------------
def _ov(eid, model=None, **targets):
    e = ECOSYSTEMS[eid]
    if model is None:
        tgt = e.setdefault("control_overrides", {})
    else:
        bm = next((b for b in e["builtin_models"] if b["id"] == model), None)
        tgt = bm.setdefault("control_overrides", {}) if bm else e.setdefault("model_control_overrides", {}).setdefault(model, {})
    for t, v in targets.items():
        tgt.setdefault(t, {}).update(v)


_OFF = dict.fromkeys
# Ecosystem-wide
_ov("minimax_h3_image", all={"negative": False}, civitai=_OFF(["cfg", "steps", "sampler"], False))  # handler sends none
_ov("flux2_klein_4b", local={"scheduler": False})  # the template's Flux2Scheduler takes no scheduler name
_ov("flux2_klein_9b", local={"scheduler": False})
_ov("mage_flow", civitai={"negative": False})
_ov("flux1_kontext", civitai=_OFF(["steps", "sampler", "scheduler"], False))
for _e in ("z_image", "qwen_image", "krea2"):
    _ov(_e, civitai={"sampler": False})
for _e in ("wan22_5b", "wan22_a14b"):
    _ov(_e, civitai={"sampler": False, "scheduler": False})
_ov("flux3", all={"seed": False})
_ov("ming", local={"cfg": False, "negative": False}, civitai={"negative": "cfg>1"})  # local: BasicGuider, no CFG
# Distilled / turbo versions: the negative prompt is zeroed or unused
for _e in ("flux2_klein_4b", "flux2_klein_9b"):
    _ov(_e, "distilled", local={"negative": False})
    _ov(_e, _e.replace("flux2_klein_", "Flux.2 Klein ").replace("4b", "4B").replace("9b", "9B"), local={"negative": False})
_ov("z_image", "turbo", local={"negative": False})
_ov("z_image", "ZImageTurbo", local={"negative": False})
_ov("ernie", "turbo", local={"negative": False})
_ov("krea2", "turbo", all={"negative": False})
_ov("krea2", "Krea 2 Turbo", all={"negative": False})
_ov("flux3_klein", "klein", all={"negative": False}, civitai={"cfg": False, "steps": False})
_ov("flux3_klein", "Flux.3 Klein", all={"negative": False}, civitai={"cfg": False, "steps": False})
_ov("boogu", "turbo", all={"negative": False})
# HiDream on Civitai: Dev / Fast run at fixed settings with no negative prompt or LoRAs; Full at fixed CFG / steps
for _m in ("dev", "fast"):
    _ov("hidream", _m, civitai={"negative": False, "cfg": False, "steps": False, "resources": []})
_ov("hidream", "full", civitai={"cfg": False, "steps": False})


# Model notes: (both targets, local only, Civitai only). Field behaviour (no negative prompt, fixed steps...) isn't
# repeated here: the form hides what a model ignores.
_NOTES = {
    "flux1": ("CFG here is Flux's guidance; 3.5 is the model's own.", "", ""),
    "flux2_klein_4b": ("", "", ""), "flux2_klein_9b": ("", "", ""), "z_image": ("", "", ""), "ernie": ("", "", ""),
    "krea2": ("", "", ""), "flux3_klein": ("", "", ""), "mage_flow": ("", "", ""), "hidream": ("", "", ""),
    "anima": ("", "A 2B anime model with the Qwen 0.6B text encoder and the Qwen Image VAE.", ""),
    "qwen_image": ("", "Edit uses Qwen-Image-Edit 2511, downloaded separately.", ""),
    "wan22_a14b": ("", "Two 14B models (high and low noise), each about 14 GB.", ""),
    "minimax_h3_image": ("", "Heavy: a 32B text encoder.", ""),
    "moss_image": ("Strong at text and posters.", "A 9B Qwen 3.5 text encoder.", ""),
    "lens": ("", "Its text encoder is GPT-OSS 20B in NVFP4 (13 GB), fastest on recent NVIDIA GPUs.", ""),
    "hidream_o1": ("", "A pixel-space model: one checkpoint holds the model, its text encoder and its decoder.", ""),
    "ming": ("Designs and layouts with text.", "This runs ComfyUI's Ming Image 0.2 files; Civitai lists 0.1.", ""),
    "boogu": ("", "Only Turbo runs here; ComfyUI has no template for Base.", ""),
    "fibo2": ("", "", "Bria charges a licence fee per image."),
    "ideogram": ("Strong at typography.", "", "Ideogram 4.0 (open weights) is switched off on Civitai."),
}
for _id, (_both, _loc, _civ) in _NOTES.items():
    ECOSYSTEMS[_id].update(notes=_both, notes_local=_loc, notes_civitai=_civ)


def _model_override(e: dict, model: Optional[dict]) -> dict:
    bm = builtin_model(e, model)
    if bm is None and isinstance(model, dict) and model.get("version_id") is not None:
        bm = next((b for b in e.get("builtin_models") or [] if b.get("civitai_version") == model.get("version_id")), None)
    if bm is not None:
        return bm.get("control_overrides") or {}
    table = e.get("model_control_overrides") or {}
    if not table or not isinstance(model, dict):
        return {}
    name = str(model.get("version_name") or model.get("name") or model.get("filename") or "").lower()
    return (table.get(str(model.get("version_id"))) or table.get(model.get("base_model") or "")
            or next((v for k, v in table.items() if k != "*" and not k.isdigit() and k.lower() in name), None)
            or table.get("*") or {})


def controls_for(e: dict, form: Optional[dict], target: str) -> dict:
    """The controls that apply to this ecosystem, model version and target (see control_overrides above)."""
    c = copy.deepcopy(e["controls"])
    for ov in (e.get("control_overrides") or {}, _model_override(e, (form or {}).get("model"))):
        c.update(ov.get("all") or {})
        c.update(ov.get(target) or {})
    return c


DEFAULT_ECOSYSTEM = "sdxl"


# ------------------------------------------------------------------------------------------------
# schema
# ------------------------------------------------------------------------------------------------
def schema() -> dict:
    """Everything the UI needs to render the form (GET /civicomfy/create/schema)."""
    ecos = []
    for e in ECOSYSTEMS.values():
        d = copy.deepcopy(e)
        d["targets"] = {"local": bool(e["local"]), "civitai": bool(e["civitai"])}
        ecos.append(d)
    from . import modes as M
    return {
        "version": 1,
        "types": M.types(),
        "modes": M.schema(),
        "operations": OPERATIONS,
        "ecosystems": ecos,
        "default_ecosystem": DEFAULT_ECOSYSTEM,
        "limits": {"resources": MAX_RESOURCES, "control_nets": MAX_CONTROLNETS, "prompt": MAX_PROMPT,
                   "steps": [1, 150], "cfg": [0, 30], "strength": [-1, 2]},
        "output_formats": OUTPUT_FORMATS,
        "priorities": PRIORITIES,
        "schedulers": SCHEDULERS,
        "control_net_preprocessors": CONTROLNET_PREPROCESSORS,
        "local_output_note": "Runs here save PNG with the full workflow; JPEG and WebP are made when you save.",
    }


def ecosystem(eco_id: Optional[str]) -> dict:
    return ECOSYSTEMS.get(str(eco_id or "")) or ECOSYSTEMS[DEFAULT_ECOSYSTEM]


# Civitai's official Krea 2 versions (krea2.graph.ts) and MiniMax H3 Image's (minimax-h3-image.graph.ts).
KREA2_FAL_SIZES = {2983023: "medium", 2983022: "large"}
KREA2_COMFY_BUILDS = {3072329: "raw", 3072332: "turbo"}
H3_IMAGE_VERSION_ID = 3463368


def _workflow_meta(form: dict) -> dict:
    workflow = {"tags": ["civicomfy"], "upgradeMode": "manual" if not form.get("mature") else "automatic"}
    if form.get("mature"):
        workflow["allowMatureContent"] = True
        workflow["currencies"] = ["yellow"]
    else:
        workflow["allowMatureContent"] = False
    return workflow


def builtin_model(eco: dict, model: Optional[dict]) -> Optional[dict]:
    if not isinstance(model, dict) or model.get("source") != "builtin":
        return None
    for m in eco.get("builtin_models") or []:
        if m["id"] == model.get("id"):
            return m
    return None


def ecosystem_for_base_model(base_model: str) -> Optional[str]:
    """Civitai base model name ("Illustrious", "Flux.1 D") -> ecosystem id."""
    b = str(base_model or "").strip().lower()
    for e in ECOSYSTEMS.values():
        if any(b == x.lower() for x in e["base_models"]):
            return e["id"]
    return None


# ------------------------------------------------------------------------------------------------
# defaults and normalisation
# ------------------------------------------------------------------------------------------------
def default_form(eco_id: Optional[str] = None, type_id: Optional[str] = None) -> dict:
    """Defaults for the Image form (an ecosystem), or for another Create type (a mode) when `type_id` names one."""
    if type_id and type_id != "image":
        from . import modes as M
        mode = M.get(type_id)
        if mode:
            return M.default_form(mode, eco_id)
    e = ecosystem(eco_id)
    d = e["defaults"]
    form = {
        "type": "image", "operation": d.get("operation") or e["operations"][0], "ecosystem": e["id"],
        "model": copy.deepcopy(e["default_model"]) if e["default_model"] else None,
        "resources": [], "prompt": "", "negative_prompt": e.get("default_negative") or "",
        "width": d.get("width", 1024), "height": d.get("height", 1024), "aspect": "1:1",
        "quantity": 1, "cfg_scale": d.get("cfg_scale"), "steps": d.get("steps"),
        "sampler": d.get("sampler"), "scheduler": d.get("scheduler"), "seed": None,
        "clip_skip": d.get("clip_skip") if e["controls"].get("clip_skip") else None,
        "vae": None, "control_nets": [], "image": None, "images": [], "strength": 0.7,
        "output_format": "png", "priority": "low", "mature": False, "save_to_output": True,
    }
    for s in e["sizes"]:
        if s["width"] == form["width"] and s["height"] == form["height"]:
            form["aspect"] = s["aspect"]
            break
    return form


def _clamp(v, lo, hi, default):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    if x != x:  # NaN
        return default
    return max(lo, min(hi, x))


def _round_to(v: int, step: int) -> int:
    return max(step, int(v / step + 0.5) * step)


def _image(v) -> Optional[dict]:
    if not isinstance(v, dict) or not isinstance(v.get("filename"), str) or not v["filename"].strip():
        return None
    name = v["filename"].strip()
    sub = str(v.get("subfolder") or "").strip().strip("/")
    kind = v.get("type") if v.get("type") in ("input", "output", "temp") else "input"
    if ".." in name.split("/") or ".." in sub.split("/") or name.startswith("/") or "\\" in name + sub:
        return None
    out = {"filename": name, "subfolder": sub, "type": kind}
    for k in ("url", "width", "height"):
        if v.get(k) is not None:
            out[k] = v[k]
    return out


def _resource(v, allowed: List[str]) -> Optional[dict]:
    if not isinstance(v, dict):
        return None
    t = str(v.get("type") or "lora").lower()
    t = {"textualinversion": "embedding", "textual_inversion": "embedding", "locon": "lora", "dora": "lora",
         "lycoris": "lora"}.get(t, t)
    if t not in allowed:
        return None
    r = {k: v[k] for k in ("source", "model_id", "version_id", "name", "version_name", "air", "base_model",
                           "file_id", "filename", "folder", "size", "sha256", "trigger_words", "negative",
                           "thumbnail") if k in v}
    r["type"] = t
    r.setdefault("source", "civitai" if v.get("version_id") else "local")
    if t == "lora":
        r["strength"] = round(_clamp(v.get("strength", 1.0), -1.0, 2.0, 1.0), 3)
    if r["source"] == "civitai" and not r.get("version_id"):
        return None
    if r["source"] == "local" and not r.get("filename"):
        return None
    return r


def fill_seed(form: dict) -> dict:
    """A random seed when the form has none (the seed goes into the job, so Reuse settings repeats it)."""
    if form.get("seed") in (None, "", -1):
        form["seed"] = random.randint(1, 2 ** 50)
    return form


def normalize(raw: Optional[dict], target: str = "local") -> Tuple[dict, List[dict]]:
    """Fill defaults, clamp every number, drop controls the ecosystem doesn't use.
    -> (form, problems) where problems are [{"field","message"}] the user must fix (empty prompt, no image...)."""
    raw = raw if isinstance(raw, dict) else {}
    from . import modes as M
    mode = M.mode_of(raw)
    if mode:
        return M.normalize(mode, raw, target)
    if raw.get("type") not in (None, "", "image"):
        return default_form(), [{"field": "type", "message": f"{raw.get('type')} isn't available in this build."}]
    e = ecosystem(raw.get("ecosystem"))
    form = default_form(e["id"])
    problems: List[dict] = []
    ctrl = e["controls"]

    ops = e["operations"] if target != "civitai" else e["operations_civitai"]
    op = raw.get("operation") or form["operation"]
    if op not in [o["id"] for o in OPERATIONS]:
        op = form["operation"]
    if op not in e["operations"]:
        problems.append({"field": "operation", "message": f"{_op_label(op)} isn't available for {e['label']}."})
        op = e["operations"][0]
    elif op not in ops:
        problems.append({"field": "operation",
                         "message": f"{_op_label(op)} for {e['label']} only runs on this machine."})
    form["operation"] = op

    model = raw.get("model")
    if isinstance(model, dict) and model.get("source") in ("civitai", "builtin", "local"):
        if model["source"] == "builtin" and not builtin_model(e, model):
            model = form["model"]
        form["model"] = copy.deepcopy(model)
    if not form["model"] and e.get("requires_model"):
        problems.append({"field": "model", "message": "Choose a model."})
    bm = builtin_model(e, form["model"])
    if bm:
        for k, v in (bm.get("defaults") or {}).items():
            form[k] = v
    ctrl = controls_for(e, form, target)

    form["prompt"] = str(raw.get("prompt") or "")[:MAX_PROMPT]
    if not form["prompt"].strip() and op != "editImage":
        problems.append({"field": "prompt", "message": "Write a prompt."})
    if op == "editImage" and not form["prompt"].strip():
        problems.append({"field": "prompt", "message": "Say what to change in the image."})
    form["negative_prompt"] = (str(raw.get("negative_prompt") if raw.get("negative_prompt") is not None
                                   else form["negative_prompt"]))[:MAX_PROMPT] if ctrl["negative"] else ""

    lo, hi = e["size_range"]
    step = e["size_step"]
    w = int(_clamp(raw.get("width", form["width"]), lo, hi, form["width"]))
    h = int(_clamp(raw.get("height", form["height"]), lo, hi, form["height"]))
    if e.get("size_mp"):  # e.g. MiniMax H3 Image takes 4 to 20 MP: scale to fit, keeping the ratio
        mp_lo, mp_hi = (v * 1_048_576 for v in e["size_mp"])  # Civitai's megapixel is 2^20 pixels
        area = w * h
        if area < mp_lo or area > mp_hi:
            k = math.sqrt((mp_lo if area < mp_lo else mp_hi) / area)
            rnd = math.ceil if area < mp_lo else math.floor
            w = int(_clamp(rnd(w * k / step) * step, lo, hi, w))
            h = int(_clamp(rnd(h * k / step) * step, lo, hi, h))
    form["width"], form["height"] = _round_to(w, step), _round_to(h, step)
    form["aspect"] = str(raw.get("aspect") or form["aspect"])[:20]

    qmax = max(1, e["quantity"]["civitai" if target == "civitai" else "local"])
    form["quantity"] = int(_clamp(raw.get("quantity", 1), 1, qmax, 1))

    if ctrl["cfg"]:
        form["cfg_scale"] = round(_clamp(raw.get("cfg_scale", form["cfg_scale"]), 0, 30, form["cfg_scale"] or 7), 2)
    if ctrl["steps"]:
        form["steps"] = int(_clamp(raw.get("steps", form["steps"]), 1, 150, form["steps"] or 25))
    if ctrl["negative"] == "cfg>1" and not float(form.get("cfg_scale") or 0) > 1:
        form["negative_prompt"] = ""  # the handler drops it at CFG 1
    if ctrl["sampler"]:
        allowed = {s["value"] for s in e["samplers"]}
        s = raw.get("sampler")
        form["sampler"] = s if s in allowed else form["sampler"]
    if ctrl.get("scheduler"):
        sch = raw.get("scheduler")
        form["scheduler"] = sch if sch in SCHEDULERS else form["scheduler"]
    else:
        form["scheduler"] = None

    seed = raw.get("seed")
    try:
        form["seed"] = int(seed) if seed not in (None, "", -1) else None
        if form["seed"] is not None and not (0 <= form["seed"] < 2 ** 63):
            form["seed"] = None
    except (TypeError, ValueError):
        form["seed"] = None

    form["clip_skip"] = int(_clamp(raw.get("clip_skip", form["clip_skip"] or 2), 1, 12, 2)) if ctrl["clip_skip"] else None

    allowed_res = ctrl.get("resources") or []
    res = [r for r in (_resource(x, allowed_res) for x in (raw.get("resources") or [])) if r]
    if len(res) > MAX_RESOURCES:
        problems.append({"field": "resources", "message": f"Up to {MAX_RESOURCES} additional resources."})
        res = res[:MAX_RESOURCES]
    dropped = len([x for x in (raw.get("resources") or []) if x]) - len(res)
    if dropped > 0 and allowed_res:
        problems.append({"field": "resources",
                         "message": f"{dropped} resource(s) can't be used with {e['label']} and were left out."})
    form["resources"] = res

    form["vae"] = _resource(dict(raw["vae"], type="vae"), ["vae"]) if ctrl.get("vae") and isinstance(raw.get("vae"), dict) else None

    cns = []
    if ctrl.get("controlnet"):
        for cn in (raw.get("control_nets") or [])[:MAX_CONTROLNETS]:
            if not isinstance(cn, dict):
                continue
            img = _image(cn.get("image"))
            if not img:
                problems.append({"field": "control_nets", "message": "Each ControlNet needs an image."})
                continue
            pre = cn.get("preprocessor") if cn.get("preprocessor") in _PRE_BY_ID else "none"
            start = round(_clamp(cn.get("start", 0), 0, 1, 0), 3)
            end = round(_clamp(cn.get("end", 1), 0, 1, 1), 3)
            if end < start:
                start, end = end, start
            entry = {"image": img, "preprocessor": pre, "weight": round(_clamp(cn.get("weight", 1), 0, 2, 1), 3),
                     "start": start, "end": end}
            m = _resource(dict(cn["model"], type="controlnet"), ["controlnet"]) if isinstance(cn.get("model"), dict) else None
            if m:
                entry["model"] = m
            cns.append(entry)
    form["control_nets"] = cns

    if op in ("createVariant", "editImage"):
        imgs = [i for i in (_image(x) for x in (raw.get("images") or [])) if i]
        first = _image(raw.get("image")) or (imgs[0] if imgs else None)
        if not first:
            problems.append({"field": "image", "message": "Add a source image: from the canvas, the output folder or an upload."})
        form["image"] = first
        form["images"] = ([first] + [i for i in imgs if i != first])[:4] if first else []
        form["strength"] = round(_clamp(raw.get("strength", 0.7), 0.05, 1.0, 0.7), 3)
    else:
        form["image"], form["images"] = None, []

    fmt = raw.get("output_format")
    form["output_format"] = fmt if fmt in [f["id"] for f in OUTPUT_FORMATS] else "png"
    pr = raw.get("priority")
    form["priority"] = pr if pr in [p["id"] for p in PRIORITIES] else "low"
    form["mature"] = bool(raw.get("mature", False))
    form["save_to_output"] = True  # every result is saved to the output folder (Create has no opt-out)
    return form, problems


def _op_label(op: str) -> str:
    return next((o["label"] for o in OPERATIONS if o["id"] == op), op)


# ------------------------------------------------------------------------------------------------
# where a form can run (rules that need no network; resolve.py adds file and machine checks)
# ------------------------------------------------------------------------------------------------
def target_support(form: dict, version_info: Optional[dict] = None, family_class: Optional[str] = None) -> dict:
    """-> {"local": (bool, why|None), "civitai": (bool, why|None)} from the ecosystem, the operation, the
    catalog's family class and the chosen Civitai version's usageControl / availability."""
    from . import modes as M
    mode = M.mode_of(form)
    if mode:
        return M.target_support(mode, form)
    e = ecosystem(form.get("ecosystem"))
    local_ok, local_why = bool(e["local"]), e.get("local_why")
    civ_ok, civ_why = bool(e["civitai"]), e.get("civitai_why")
    if family_class == "api_only":
        local_ok, local_why = False, ("API-only model: it only runs on its maker's servers, so it can't run on "
                                      "your GPU. Run it on Civitai.")
    op = form.get("operation")
    if civ_ok and op not in e["operations_civitai"]:
        civ_ok, civ_why = False, f"Civitai can't do {_op_label(op)} for {e['label']}. Run it here."
    model = form.get("model") or {}
    if civ_ok and e.get("civitai_needs_model") and model.get("source") != "civitai":
        civ_ok, civ_why = False, f"On Civitai, {e['label']} runs a model picked from Civitai. Swap the model, or run it here."
    if model.get("source") == "local" or any(r.get("source") == "local" for r in form.get("resources") or []):
        civ_ok, civ_why = False, "A model from this machine isn't on Civitai, so it can't run there. Run it here."
    if isinstance(version_info, dict):
        uc = version_info.get("usageControl")
        if uc and uc != "Download" and local_ok:
            local_ok, local_why = False, ("Its creator allows generation only: it can't be downloaded. "
                                          "Run it on Civitai.")
        ea = version_info.get("earlyAccessEndsAt") or (version_info.get("availability") == "EarlyAccess")
        if ea and local_ok and not version_info.get("_purchased"):
            local_ok, local_why = False, "Early access: it can't be downloaded until you buy it on Civitai."
    return {"local": (local_ok, None if local_ok else local_why),
            "civitai": (civ_ok, None if civ_ok else civ_why)}


# ------------------------------------------------------------------------------------------------
# Civitai (orchestration) mapping, used by session D's remote runner
# ------------------------------------------------------------------------------------------------
_SDCPP_NATIVE = {"euler", "euler_ancestral", "heun", "dpm_2", "dpmpp_2s_ancestral", "dpmpp_2m", "ipndm", "ipndm_v",
                 "lcm", "ddim", "res_multistep", "er_sde"}


def _air(r: Optional[dict]) -> Optional[str]:
    if not isinstance(r, dict):
        return None
    if r.get("air"):
        return r["air"]
    return None


def to_orchestration(form: dict) -> dict:
    """A normalized form -> what session D sends to the orchestrator.

    -> {"step": {"$type": "imageGen", "priority", "input": {...}},
        "workflow": {"tags": ["civicomfy"], "allowMatureContent", "upgradeMode", "currencies"},
        "images": [{"path": ["input", "image"], "image": IMAGE}],   # local images D must upload or inline
        "unsupported": [str]}                                       # form settings Civitai can't honour

    `input` image fields hold None where `images` says a local image goes; D fills them with a URL or data URL.
    Resource AIRs come from the form (`air`); resources without one are listed in `unsupported`.
    Forms of other Create types (video, audio...) go to their mode's to_orchestration, which returns this same shape
    (a mode may return "steps" instead of "step" for several steps).
    """
    from . import modes as M
    mode = M.mode_of(form)
    if mode:
        out = dict(mode.to_orchestration(form) or {})
        out.setdefault("workflow", {"tags": ["civicomfy"]})
        out.setdefault("images", [])
        out.setdefault("unsupported", [])
        return out
    e = ecosystem(form.get("ecosystem"))
    civ = dict(e["civitai"] or {})
    if not civ:
        raise ValueError(f"{e['label']} can't run on Civitai.")
    op = form.get("operation") or "createImage"
    inp: Dict[str, Any] = {}
    images: List[dict] = []
    unsupported: List[str] = []
    engine = civ.get("engine")
    ctrl = controls_for(e, form, "civitai")
    bm = builtin_model(e, form.get("model"))

    def put_image(key: str, img: Optional[dict], index: Optional[int] = None):
        if not img:
            return
        if index is None:
            inp[key] = None
            images.append({"path": ["input", key], "image": img})
        else:
            inp.setdefault(key, [])
            inp[key].append(None)
            images.append({"path": ["input", key, index], "image": img})

    loras = {}
    for r in form.get("resources") or []:
        if r.get("type") == "lora":
            if r.get("air"):
                loras[r["air"]] = r.get("strength", 1.0)
            else:
                unsupported.append(f"{r.get('name') or 'A LoRA'} has no Civitai reference.")

    if civ.get("spec"):  # create/families_2026.py: the input Civitai's own handler builds
        inp.update(F26.civitai_input(e, form, bm, op, loras, put_image, _air, unsupported))
        inp.setdefault("outputFormat", form.get("output_format") or "png")
        return {"step": {"$type": "imageGen", "name": "civicomfy", "priority": form.get("priority") or "low",
                         "input": inp}, "workflow": _workflow_meta(form), "images": images, "unsupported": unsupported}
    if engine in ("sdcpp", "comfy") and civ.get("ecosystem") in ("sd1", "sdxl"):
        sampler_c, sched_c = S.to_comfy(form.get("sampler"), form.get("scheduler"))
        use_comfy = bool(form.get("control_nets")) or sampler_c not in _SDCPP_NATIVE
        engine = "comfy" if use_comfy else "sdcpp"
        inp.update({"engine": engine, "ecosystem": civ["ecosystem"], "operation": op})
        model_air = _air(form.get("model"))
        if model_air:
            inp["model"] = model_air
        if use_comfy:
            inp["sampler"], inp["scheduler"] = sampler_c, (sched_c if sched_c in
                                                            ("normal", "karras", "exponential", "sgm_uniform",
                                                             "simple", "ddim_uniform", "beta") else "normal")
        else:
            inp["sampleMethod"], inp["schedule"] = S.to_sdcpp(form.get("sampler"), form.get("scheduler"))
        if e["id"] == "sd1" and form.get("clip_skip"):
            inp["clipSkip"] = int(form["clip_skip"])
        embeddings = [r["air"] for r in form.get("resources") or [] if r.get("type") == "embedding" and r.get("air")]
        if embeddings:
            inp["embeddings"] = embeddings
        if _air(form.get("vae")):
            inp["vaeModel"] = _air(form["vae"])
        if form.get("control_nets"):
            cns = []
            for i, cn in enumerate(form["control_nets"]):
                pre = (_PRE_BY_ID.get(cn.get("preprocessor")) or {}).get("civitai")
                entry = {"weight": cn.get("weight", 1.0), "startStep": cn.get("start", 0.0),
                         "endStep": cn.get("end", 1.0), "image": None}
                if pre:
                    entry["preprocessor"] = pre
                cns.append(entry)
                images.append({"path": ["input", "controlNets", i, "image"], "image": cn["image"]})
            inp["controlNets"] = cns
    elif engine == "sdcpp" and civ.get("ecosystem") == "flux1":
        inp.update({"engine": "sdcpp", "ecosystem": "flux1", "operation": op})
        air = _air(form.get("model")) or (bm or {}).get("civitai_air")
        if air:
            inp["diffusionModel"] = air
        inp["sampleMethod"], inp["schedule"] = S.to_sdcpp(form.get("sampler"), form.get("scheduler") or "simple")
    elif engine == "sdcpp" and civ.get("ecosystem") == "flux2Klein":
        inp.update({"engine": "sdcpp", "ecosystem": "flux2Klein", "operation": op,
                    "modelVersion": ((bm or {}).get("civitai") or {}).get("modelVersion", "4b")})
        inp["sampleMethod"], inp["schedule"] = S.to_sdcpp(form.get("sampler"), form.get("scheduler") or "simple")
    elif engine == "sdcpp" and civ.get("ecosystem") == "zImage":
        inp.update({"engine": "sdcpp", "ecosystem": "zImage", "operation": op,
                    "model": ((bm or {}).get("civitai") or {}).get("model", "turbo")})
        inp["sampleMethod"], inp["schedule"] = S.to_sdcpp(form.get("sampler"), form.get("scheduler") or "simple")
    elif engine == "sdcpp" and civ.get("ecosystem") == "qwen":
        inp.update({"engine": "sdcpp", "ecosystem": "qwen", "operation": op, "model": "20b",
                    "version": "2511" if op == "editImage" else ((bm or {}).get("civitai") or {}).get("version", "latest")})
        inp["sampleMethod"], inp["schedule"] = S.to_sdcpp(form.get("sampler"), form.get("scheduler") or "simple")
    elif engine == "sdcpp" and civ.get("ecosystem") == "anima":
        inp.update({"engine": "sdcpp", "ecosystem": "anima", "operation": op})
        inp["sampleMethod"], inp["schedule"] = S.to_sdcpp(form.get("sampler"), form.get("scheduler") or "simple")
    elif engine == "comfy" and civ.get("ecosystem") == "krea2":
        # Civitai's krea2.handler.ts: Raw / Turbo and community fine-tunes run as comfy builds (euler / simple), a
        # fine-tune riding along as diffusionModel; the Medium / Large versions are FAL size tiers.
        m = form.get("model") if isinstance(form.get("model"), dict) else {}
        vid = m.get("version_id") if m.get("source") == "civitai" else None
        if vid in KREA2_FAL_SIZES:
            inp.update({"engine": "fal", "model": "krea2", "operation": "createImage", "size": KREA2_FAL_SIZES[vid],
                        "aspectRatio": _aspect(form.get("width"), form.get("height"),
                                               ["16:9", "4:3", "3:2", "1:1", "4:5", "2:3", "9:16"])})
            engine, op = "fal", None
            if loras:
                unsupported.append("Krea 2 Medium and Large don't take LoRAs on Civitai.")
                loras = {}
        else:
            build = KREA2_COMFY_BUILDS.get(vid) or ("turbo" if not vid or m.get("base_model") == "Krea 2 Turbo" else "raw")
            inp.update({"engine": "comfy", "ecosystem": "krea2", "model": build, "operation": op,
                        "sampler": "euler", "scheduler": "simple"})
            if vid and vid not in KREA2_COMFY_BUILDS and _air(m):
                inp["diffusionModel"] = _air(m)
    elif engine == "comfy" and civ.get("ecosystem") == "h3-image":
        # Civitai's minimax-h3-image.handler.ts: no sampler, scheduler, CFG, steps or negative prompt.
        inp.update({"engine": "comfy", "ecosystem": "h3-image", "operation": op})
        m = form.get("model") if isinstance(form.get("model"), dict) else {}
        if m.get("source") == "civitai" and m.get("version_id") != H3_IMAGE_VERSION_ID and _air(m):
            inp["diffusionModel"] = _air(m)
    elif engine == "comfy":
        inp.update({"engine": "comfy", "ecosystem": civ["ecosystem"], "operation": op})
        if civ.get("model"):
            inp["model"] = civ["model"]
        elif _air(form.get("model")):
            inp["model"] = _air(form["model"])
        inp["sampler"] = S.to_comfy(form.get("sampler"))[0]
        if civ["ecosystem"] != "chroma":
            inp["scheduler"] = form.get("scheduler") or "simple"
    elif engine == "wan":
        inp.update({"engine": "wan", "version": civ.get("version"), "provider": civ.get("provider", "fal"),
                    "imageSize": _fal_image_size(form.get("width"), form.get("height"))})
        if form.get("steps"):
            inp["steps"] = int(form["steps"])
        if form.get("cfg_scale") is not None:
            inp["guidanceScale"] = float(form["cfg_scale"])
        if loras:
            inp["loras"] = [{"air": a, "strength": s} for a, s in loras.items()]
        loras = {}
    elif engine == "flux1-kontext":
        inp.update({"engine": "flux1-kontext", "model": civ.get("model", "dev"),
                    "aspectRatio": _aspect(form.get("width"), form.get("height"),
                                           ["21:9", "16:9", "4:3", "3:2", "1:1", "2:3", "3:4", "9:16", "9:21"]),
                    "guidanceScale": float(form.get("cfg_scale") or 2.5)})
        for i, img in enumerate(form.get("images") or ([form["image"]] if form.get("image") else [])):
            put_image("images", img, i)
        op = None
    else:  # hosted API-only engines
        inp["engine"] = engine
        for k in ("model", "version"):
            if civ.get(k):
                inp[k] = civ[k]
        if engine in ("openai", "gemini", "grok", "qwen", "flux2"):
            inp["operation"] = op
        if engine in ("seedream",):
            inp["width"], inp["height"] = int(form["width"]), int(form["height"])
        elif engine in ("openai", "google", "grok"):
            inp["aspectRatio"] = _aspect(form.get("width"), form.get("height"),
                                         ["1:1", "3:2", "2:3", "16:9", "9:16", "4:3", "3:4"])
        else:
            inp["width"], inp["height"] = int(form["width"]), int(form["height"])
        if op == "editImage":
            for i, img in enumerate(form.get("images") or ([form["image"]] if form.get("image") else [])):
                put_image("images", img, i)
        op = None

    inp["prompt"] = form.get("prompt", "")
    bare = engine == "fal" or civ.get("ecosystem") == "h3-image"  # take no negative prompt, CFG or steps
    if ctrl.get("negative") and form.get("negative_prompt") and engine not in ("flux1-kontext",) and not bare:
        inp["negativePrompt"] = form["negative_prompt"]
    if engine not in ("wan", "flux1-kontext", "fal") and "width" not in inp and "aspectRatio" not in inp and "imageSize" not in inp:
        if op != "editImage":
            inp["width"], inp["height"] = int(form["width"]), int(form["height"])
    if ctrl.get("cfg") and form.get("cfg_scale") is not None and engine not in ("wan", "flux1-kontext") and not bare:
        inp["cfgScale"] = float(form["cfg_scale"])
    if ctrl.get("steps") and form.get("steps") and engine not in ("wan", "flux1-kontext") and not bare:
        inp["steps"] = int(form["steps"])
    if form.get("seed") is not None:
        inp["seed"] = int(form["seed"]) if engine in ("sdcpp", "comfy") else int(form["seed"]) % (2 ** 31)
    inp["quantity"] = int(form.get("quantity") or 1)
    if loras:
        inp["loras"] = loras
    if op == "createVariant":
        put_image("image", form.get("image"))
        inp["strength"] = float(form.get("strength", 0.7))
    elif op == "editImage" and engine in ("sdcpp", "comfy"):
        for i, img in enumerate(form.get("images") or ([form["image"]] if form.get("image") else [])):
            put_image("images", img, i)
    inp["outputFormat"] = form.get("output_format") or "png"

    workflow = _workflow_meta(form)
    return {"step": {"$type": "imageGen", "name": "civicomfy", "priority": form.get("priority") or "low",
                     "input": inp},
            "workflow": workflow, "images": images, "unsupported": unsupported}


_FAL_SIZES = {"square_hd": (1024, 1024), "portrait_4_3": (768, 1024), "portrait_16_9": (576, 1024),
              "landscape_4_3": (1024, 768), "landscape_16_9": (1024, 576)}


def _fal_image_size(w, h) -> str:
    try:
        r = float(w) / float(h)
    except (TypeError, ValueError, ZeroDivisionError):
        return "square_hd"
    return min(_FAL_SIZES, key=lambda k: abs(_FAL_SIZES[k][0] / _FAL_SIZES[k][1] - r))


def _aspect(w, h, options: List[str]) -> str:
    try:
        r = float(w) / float(h)
    except (TypeError, ValueError, ZeroDivisionError):
        return "1:1"

    def val(a):
        x, y = a.split(":")
        return float(x) / float(y)

    return min(options, key=lambda a: abs(val(a) - r))
