# ================================================
# File: create/families_2026.py
# ================================================
"""Image ecosystems Civitai's generator added in 2026, each matching Civitai's own form graph and handler
(github.com/civitai/civitai: src/shared/form-graph/generation/image/<name>.graph.ts and
src/server/services/orchestrator/form-graph/<name>.handler.ts).

`register(add)` adds them to Create's ecosystems; `civitai_input(e, form, ...)` builds the `imageGen` input the
handler would send. Official versions are built-in models: their `civitai` dict says how the handler names them.
The open ones also run locally (create/templates.py rebuilds ComfyUI's official template for each); the hosted
ones (Flux 3, Krea 3, Muse Image, MAI, Wan Image 2.7, Ideogram 4.5 / 4.6) only run on Civitai.
"""
from typing import Any, Callable, Dict, List, Optional

# Civitai's sdxlFullAspectRatioBuckets (defs.ts), the size table most of these families use.
SIZES_BUCKETS = [("21:9", 1536, 640), ("16:9", 1344, 768), ("3:2", 1216, 832), ("4:3", 1152, 896),
                 ("1:1", 1024, 1024), ("3:4", 896, 1152), ("2:3", 832, 1216), ("9:16", 768, 1344),
                 ("9:21", 640, 1536)]
SIZES_FLUX3 = [("21:9", 1536, 656), ("16:9", 1360, 768), ("3:2", 1248, 832), ("4:3", 1152, 864), ("1:1", 1024, 1024),
               ("3:4", 864, 1152), ("2:3", 832, 1248), ("9:16", 768, 1360)]
SIZES_KREA3 = [("21:9", 1568, 672), ("16:9", 1360, 768), ("3:2", 1248, 832), ("4:3", 1184, 880), ("1:1", 1024, 1024),
               ("3:4", 880, 1184), ("2:3", 832, 1248), ("9:16", 768, 1360)]
SIZES_MUSE = [("21:9", 2048, 878), ("16:9", 2048, 1152), ("3:2", 2048, 1365), ("4:3", 2048, 1536), ("1:1", 2048, 2048),
              ("3:4", 1536, 2048), ("2:3", 1365, 2048), ("9:16", 1152, 2048), ("9:21", 878, 2048)]
# MAI Image 2.7's 1K presets and their 2K doubles (mai.graph.ts); 2.5 only gets the nearest ratio label.
_MAI27_1K = [("16:9", 1360, 768), ("3:2", 1248, 832), ("4:3", 1152, 864), ("1:1", 1024, 1024), ("3:4", 864, 1152),
             ("2:3", 832, 1248), ("9:16", 768, 1360)]
SIZES_MAI = _MAI27_1K + [(a, w * 2, h * 2) for a, w, h in _MAI27_1K]
SIZES_MING = [("16:9", 1024, 576), ("4:3", 1024, 768), ("1:1", 1024, 1024), ("3:4", 768, 1024), ("9:16", 576, 1024),
              ("16:9", 2048, 1152), ("1:1", 2048, 2048), ("9:16", 1152, 2048)]
SIZES_MAGE = [("16:9", 1344, 768), ("3:2", 1248, 832), ("4:3", 1200, 896), ("1:1", 1024, 1024), ("3:4", 896, 1200),
              ("2:3", 832, 1248), ("9:16", 768, 1344)]
SIZES_LENS = [("2:1", 1440, 720), ("16:9", 1376, 768), ("3:2", 1248, 832), ("4:3", 1184, 880), ("1:1", 1024, 1024),
              ("3:4", 880, 1184), ("2:3", 832, 1248), ("9:16", 768, 1376), ("1:2", 720, 1440)]
SIZES_O1 = [("16:9", 1408, 768), ("3:2", 1216, 832), ("4:3", 1152, 896), ("1:1", 1024, 1024), ("3:4", 896, 1152),
            ("2:3", 832, 1216), ("9:16", 768, 1408), ("1:1", 2048, 2048)]
SIZES_WAN27 = [("1:1", 1024, 1024), ("4:3", 1024, 768), ("3:4", 768, 1024), ("16:9", 1024, 576), ("9:16", 576, 1024)]

# Ratio labels the hosted engines take.
_AR_FLUX3 = ["21:9", "2:1", "16:9", "3:2", "7:5", "4:3", "5:4", "1:1", "4:5", "3:4", "5:7", "2:3", "9:16", "1:2"]
_AR_KREA3 = ["21:9", "16:9", "3:2", "4:3", "5:4", "1:1", "4:5", "3:4", "2:3", "9:16"]
_AR_MUSE = ["21:9", "16:9", "3:2", "4:3", "1:1", "3:4", "2:3", "9:16", "9:21"]
_AR_MAI25 = ["21:9", "16:9", "3:2", "4:3", "5:4", "1:1", "4:5", "3:4", "2:3", "9:16"]
_WAN27_SIZE = {"1:1": "square_hd", "4:3": "landscape_4_3", "3:4": "portrait_4_3", "16:9": "landscape_16_9",
               "9:16": "portrait_16_9"}


def _bm(id_, label, version_id, civitai, *, variant=None, recipe=None, defaults=None, air=None) -> dict:
    """A built-in model: an official Civitai version (and its catalog file when it also runs locally)."""
    out = {"id": id_, "label": label, "civitai_version": version_id, "civitai": civitai}
    if variant:
        out["variant_id"], out["recipe"] = variant, recipe
    if defaults:
        out["defaults"] = defaults
    if air:
        out["civitai_air"] = air
    return out


def register(add: Callable[[dict], None], F) -> None:
    """Add the ecosystems. `F` is create.form (its _eco / _sizes / _presets / control sets)."""
    eco, sizes, presets = F._eco, F._sizes, F._presets
    open_ctrl = dict(F._TEMPLATE_CONTROLS, scheduler=False, sampler=False)
    api_ctrl = dict(F._API_CONTROLS)

    def opened(id_, label, family, base_models, *, builtins, ops, size_rows, defaults, cfg, steps, notes="",
               vram=None, local="template", ctrl=None, quantity=(4, 4), civ_ops=None, **kw):
        e = eco(id_, label, "Other open models", family, base_models, local=local,
                civitai={"engine": "comfy", "spec": id_}, operations=ops, ops_civitai=civ_ops,
                sizes=sizes(*size_rows), samplers=F.SAMPLERS_FLUX, presets=presets(cfg, steps),
                controls=ctrl or open_ctrl, quantity=quantity, builtin_models=builtins,
                default_model={"source": "builtin", "id": builtins[0]["id"]}, defaults=defaults, vram_gb=vram,
                notes=notes, **kw)
        e["model_defaults"] = {str(b["civitai_version"]): b["defaults"] for b in builtins if b.get("defaults")}
        add(e)

    def hosted(id_, label, family, *, builtins, ops, size_rows, defaults=None, notes="", ctrl=None, quantity=(0, 4),
               **kw):
        e = eco(id_, label, "API-only models", family, [], local=None, civitai={"engine": "hosted", "spec": id_},
                operations=ops, sizes=sizes(*size_rows), controls=ctrl or api_ctrl, quantity=quantity,
                builtin_models=builtins, default_model={"source": "builtin", "id": builtins[0]["id"]},
                defaults=defaults or {"width": 1024, "height": 1024}, notes=notes,
                local_why="API-only model: it only runs on its maker's servers, so it can't run on your GPU. "
                          "Run it on Civitai.", **kw)
        add(e)

    # ------------------------------------------------------------------ open weights
    opened("moss_image", "MOSS Image", "moss_image", ["MOSS Image"], ops=["createImage"], size_rows=SIZES_BUCKETS,
           builtins=[_bm("sft", "MOSS Image SFT", 3409867, {"model": "sft"},
                         variant="main:moss_image:moss_image_sft_int8_convrot.safetensors", recipe="moss_image",
                         defaults={"cfg_scale": 2.5, "steps": 25}),
                     _bm("base", "MOSS Image Base", 3409868, {"model": "base"},
                         variant="main:moss_image:moss_image_base_int8_convrot.safetensors", recipe="moss_image",
                         defaults={"cfg_scale": 2.5, "steps": 25})],
           defaults={"cfg_scale": 2.5, "steps": 25, "sampler": "euler", "width": 1024, "height": 1024},
           cfg=(2, 2.5, 4), steps=(15, 25, 40), vram=12, quantity=(4, 12),
           default_negative="nsfw, worst quality, bad anatomy, watermark, jpeg artifact",
           notes="A 9B Qwen 3.5 text encoder. Strong at text and posters.")
    opened("flux3_klein", "Flux.3 Klein", "flux3_klein", ["Flux.3 Klein", "Flux.3 Klein-base"],
           ops=["createImage"], size_rows=SIZES_BUCKETS,
           builtins=[_bm("klein", "Flux.3 Klein", 3407486, {"model": "distilled"},
                         variant="main:flux3_klein:flux3-image-klein-int8-convrot.safetensors", recipe="flux3_klein",
                         defaults={"cfg_scale": 1, "steps": 16}),
                     _bm("base", "Flux.3 Klein Base", 3407485, {"model": "base"},
                         variant="main:flux3_klein:flux3-image-klein-base-int8-convrot.safetensors",
                         recipe="flux3_klein_base", defaults={"cfg_scale": 3.5, "steps": 50})],
           defaults={"cfg_scale": 1, "steps": 16, "sampler": "euler", "width": 1024, "height": 1024},
           cfg=(1, 1, 3.5), steps=(8, 16, 50), vram=12, quantity=(4, 12),
           notes="Klein is distilled (no negative prompt, CFG 1); Klein Base takes CFG, steps and a negative prompt.")
    opened("lens", "Lens (Microsoft)", "lens", ["Lens"], ops=["createImage"], size_rows=SIZES_LENS,
           builtins=[_bm("lens", "Lens", 2982236, {"model": "normal"}, variant="main:lens:lens_bf16.safetensors",
                         recipe="lens", defaults={"cfg_scale": 5, "steps": 20}),
                     _bm("turbo", "Lens Turbo", 2982241, {"model": "turbo"},
                         variant="main:lens:lens_turbo_bf16.safetensors", recipe="lens_turbo",
                         defaults={"cfg_scale": 1, "steps": 4})],
           defaults={"cfg_scale": 5, "steps": 20, "sampler": "euler", "width": 1024, "height": 1024},
           cfg=(1, 5, 8), steps=(4, 20, 40), vram=24, quantity=(4, 12),
           notes="Its text encoder is GPT-OSS 20B in NVFP4 (13 GB), fastest on recent NVIDIA GPUs.")
    opened("mage_flow", "Mage Flow", "mage_flow", ["MageFlow"], ops=["createImage"], size_rows=SIZES_MAGE,
           builtins=[_bm("4b", "Mage Flow 4B", 3172038, {"model": "4b"},
                         variant="main:mage_flow:mage_flow_int8_convrot.safetensors", recipe="mage_flow",
                         defaults={"cfg_scale": 5, "steps": 30}, air="urn:air:mageflow:checkpoint:civitai:2812690@3172038"),
                     _bm("turbo", "Mage Flow 4B Turbo", 3172039, {"model": "4b-turbo"},
                         variant="main:mage_flow:mage_flow_turbo_int8_convrot.safetensors", recipe="mage_flow_turbo",
                         defaults={"cfg_scale": 1, "steps": 4},
                         air="urn:air:mageflow:diffusionmodel:civitai:2812690@3172039")],
           defaults={"cfg_scale": 5, "steps": 30, "sampler": "euler", "width": 1024, "height": 1024},
           cfg=(1, 5, 8), steps=(4, 30, 50), vram=10, quantity=(4, 12), ctrl=dict(open_ctrl, resources=[]),
           notes="No LoRAs on Civitai.")
    opened("hidream", "HiDream I1", "hidream", ["HiDream"], ops=["createImage"], size_rows=SIZES_BUCKETS,
           builtins=[_bm("dev", "HiDream I1 Dev (fp8)", 1771369, {"variant": "dev", "precision": "fp8"},
                         variant="main:hidream:hidream_i1_dev_fp8.safetensors", recipe="hidream_dev",
                         defaults={"cfg_scale": 1, "steps": 28}),
                     _bm("fast", "HiDream I1 Fast (fp8)", 1770945, {"variant": "fast", "precision": "fp8"},
                         variant="main:hidream:hidream_i1_fast_fp8.safetensors", recipe="hidream_fast",
                         defaults={"cfg_scale": 1, "steps": 16}),
                     # Civitai runs Full in fp16 only ("The full variant is only available in fp16"); here it's fp8.
                     _bm("full", "HiDream I1 Full", 1768354, {"variant": "full", "precision": "fp16"},
                         variant="main:hidream:hidream_i1_full_fp8.safetensors", recipe="hidream_full",
                         defaults={"cfg_scale": 5, "steps": 50})],
           defaults={"cfg_scale": 1, "steps": 28, "sampler": "euler", "width": 1024, "height": 1024},
           cfg=(1, 1, 5), steps=(16, 28, 50), vram=24, quantity=(4, 12),
           default_negative="bad ugly jpeg artifacts",
           notes="On Civitai, Fast and Dev run at fixed settings (16 / 28 steps, CFG 1) and take no negative prompt "
                 "or LoRAs; Full runs at 50 steps and CFG 5.")
    opened("hidream_o1", "HiDream-O1", "hidream_o1", ["HiDream-O1"], ops=["createImage"], size_rows=SIZES_O1,
           builtins=[_bm("dev", "HiDream-O1 Dev", 2939964, {"model": "HiDream-O1-Image-dev"},
                         variant="main:hidream_o1:hidream_o1_image_dev_fp8_scaled.safetensors", recipe="hidream_o1_dev",
                         defaults={"cfg_scale": 1, "steps": 28},
                         air="urn:air:hidream-o1:checkpoint:civitai:2618495@2939964"),
                     _bm("full", "HiDream-O1", 2939946, {"model": "HiDream-O1-Image"},
                         variant="main:hidream_o1:hidream_o1_image_bf16.safetensors", recipe="hidream_o1",
                         defaults={"cfg_scale": 5, "steps": 40},
                         air="urn:air:hidream-o1:checkpoint:civitai:2618495@2939946")],
           defaults={"cfg_scale": 1, "steps": 28, "sampler": "euler", "width": 1024, "height": 1024},
           cfg=(1, 4.5, 6), steps=(20, 28, 50), vram=16, quantity=(4, 12),
           notes="A pixel-space model: one checkpoint holds the model, its text encoder and its decoder.")
    opened("ming", "Ming Image Design", "ming_image", ["Ming Image Design 0.1"], ops=["createImage"],
           size_rows=SIZES_MING,
           builtins=[_bm("design", "Ming Image Design", 3355635, {"model": "design"},
                         variant="main:ming_image:ming_image_0.2_design_int8_convrot.safetensors", recipe="ming",
                         defaults={"cfg_scale": 1, "steps": 12},
                         air="urn:air:ming:diffusionmodel:civitai:2961930@3355635")],
           defaults={"cfg_scale": 1, "steps": 12, "sampler": "euler", "width": 1024, "height": 1024},
           cfg=(1, 1, 3), steps=(8, 12, 30), vram=24, quantity=(4, 12),
           notes="Designs and layouts with text. Here it runs ComfyUI's Ming Image 0.2 files; Civitai lists 0.1.")
    opened("boogu", "Boogu", "boogu", ["Boogu"], ops=["createImage"], size_rows=SIZES_BUCKETS,
           builtins=[_bm("turbo", "Boogu Turbo", 3050010, {"model": "turbo"},
                         variant="main:boogu:boogu_image_turbo_fp8_scaled.safetensors", recipe="boogu_turbo",
                         defaults={"cfg_scale": 1, "steps": 4}),
                     _bm("base", "Boogu Base", 3049541, {"model": "base"}, defaults={"cfg_scale": 4, "steps": 35})],
           defaults={"cfg_scale": 1, "steps": 4, "sampler": "euler", "width": 1024, "height": 1024},
           cfg=(1, 1, 4), steps=(4, 8, 35), vram=12, quantity=(4, 12),
           notes="Turbo also runs here; Base runs on Civitai only (ComfyUI has no template for it).")
    opened("fibo2", "Fibo 2.0 (Bria)", "fibo2", ["Fibo 2.0"], ops=["createImage"], size_rows=SIZES_BUCKETS, local=None,
           builtins=[_bm("dev", "Fibo 2.0 Dev", 3469179, {"model": "dev"}, defaults={"cfg_scale": 5, "steps": 30},
                         air="urn:air:fibo2:diffusionmodel:civitai:3050642@3469179")],
           defaults={"cfg_scale": 5, "steps": 30, "sampler": "euler", "width": 1024, "height": 1024},
           cfg=(3, 5, 7), steps=(15, 30, 50), quantity=(0, 12),
           local_why="ComfyUI's Fibo 2.0 templates are edit + prompt-enhancer graphs only. Run it on Civitai.",
           notes="Bria charges a licence fee per image on Civitai.")
    opened("pony_v7", "Pony V7", "pony_v7", ["Pony V7"], ops=["createImage"], size_rows=SIZES_BUCKETS, local=None,
           builtins=[_bm("v7", "Pony V7", 2152373, {}, defaults={"cfg_scale": 3.5, "steps": 40},
                         air="urn:air:auraflow:checkpoint:civitai:1901521@2152373")],
           defaults={"cfg_scale": 3.5, "steps": 40, "sampler": "euler", "width": 1024, "height": 1024},
           cfg=(2, 3.5, 7), steps=(25, 40, 50), quantity=(0, 12), ctrl=dict(open_ctrl, negative=False),
           local_why="ComfyUI has no official Pony V7 template yet. Run it on Civitai.",
           notes="AuraFlow-based. Works best at 40+ steps.")

    # ------------------------------------------------------------------ hosted
    hosted("flux3", "Flux.3 (BFL)", "flux_api", ops=["createImage", "editImage"], size_rows=SIZES_FLUX3,
           builtins=[_bm("3.1", "Flux.3.1", 3502625, {"version": "3.1"}), _bm("3", "Flux.3", 3376170, {})])
    hosted("krea3", "Krea 3", "krea_api", ops=["createImage", "editImage"], size_rows=SIZES_KREA3,
           builtins=[_bm("krea3", "Krea 3", 3405360, {})], ctrl=dict(api_ctrl, seed=False))
    hosted("muse_image", "Muse Image", "muse_api", ops=["createImage", "editImage"], size_rows=SIZES_MUSE,
           builtins=[_bm("muse", "Muse Image", 3291238, {})], ctrl=dict(api_ctrl, seed=False),
           defaults={"width": 2048, "height": 2048}, size_step=1)
    hosted("mai", "MAI Image (Microsoft)", "mai_api", ops=["createImage", "editImage"], size_rows=SIZES_MAI,
           builtins=[_bm("2.7", "MAI Image 2.7", 3478899, {"model": "maiImage27", "variant": "standard"}),
                     _bm("2.7-flash", "MAI Image 2.7 Flash", 3478900, {"model": "maiImage27", "variant": "flash"}),
                     _bm("2.5", "MAI Image 2.5", 3002140, {"model": "maiImage"})], ctrl=dict(api_ctrl, seed=False),
           size_range=(256, 2720), size_mp=(0, 4))  # fal: multiples of 16, at most 2048 x 2048 pixels
    hosted("ideogram", "Ideogram", "ideogram_api", ops=["createImage", "editImage"], size_rows=SIZES_BUCKETS,
           builtins=[_bm("4.6", "Ideogram 4.6", 3480351, {"model": "ideogram46"}),
                     _bm("4.5", "Ideogram 4.5", 3375798, {"model": "ideogram45"})],
           notes="Strong at typography. Ideogram 4.0 (open weights) is switched off on Civitai.")
    hosted("wan_image27", "Wan Image 2.7", "wan_image_api", ops=["createImage", "editImage"], size_rows=SIZES_WAN27,
           builtins=[_bm("v2.7", "Wan Image 2.7", 2828170, {})],
           ctrl=dict(api_ctrl, negative=True, cfg=True), defaults={"cfg_scale": 3.5, "width": 1024, "height": 1024})


# ---------------------------------------------------------------------------------------------------------------
# Civitai input
# ---------------------------------------------------------------------------------------------------------------
def _closest(w, h, labels: List[str]) -> str:
    try:
        r = float(w) / float(h)
    except (TypeError, ValueError, ZeroDivisionError):
        return "1:1"

    def val(lbl):
        a, b = lbl.split(":")
        return float(a) / float(b)
    return min(labels, key=lambda lbl: abs(val(lbl) - r))


def civitai_input(e: dict, form: dict, bm: Optional[dict], op: str, loras: Dict[str, float],
                  put_image: Callable, air_of: Callable[[Any], Optional[str]], unsupported: List[str]) -> dict:
    """The `input` of one imageGen step, as Civitai's handler for this ecosystem builds it."""
    spec = e["civitai"]["spec"]
    civ = dict((bm or {}).get("civitai") or {})
    model = form.get("model") if isinstance(form.get("model"), dict) else {}
    community = model.get("source") == "civitai"
    official = {b.get("civitai_version"): b for b in e.get("builtin_models") or []}
    if community and model.get("version_id") in official:  # an official version picked from Civitai search
        bm, community = official[model["version_id"]], False
        civ = dict(bm.get("civitai") or {})
    w, h = int(form.get("width") or 1024), int(form.get("height") or 1024)
    prompt = form.get("prompt", "")
    neg = form.get("negative_prompt") or None
    cfg = form.get("cfg_scale")
    steps = form.get("steps")
    seed = int(form["seed"]) if form.get("seed") is not None else None
    qty = int(form.get("quantity") or 1)
    edit = op == "editImage"
    images = form.get("images") or ([form["image"]] if form.get("image") else [])
    inp: Dict[str, Any] = {}

    def add_images():
        for i, img in enumerate(images):
            put_image("images", img, i)

    def checkpoint_air():
        return air_of(model) if community else (bm or {}).get("civitai_air")

    if spec == "moss_image":
        inp = {"engine": "comfy", "ecosystem": "mossImage", "model": civ.get("model", "sft"), "operation": "createImage",
               "prompt": prompt, "negativePrompt": neg, "width": w, "height": h, "steps": steps, "cfgScale": cfg,
               "sampler": "er_sde", "scheduler": "simple", "quantity": qty, "seed": seed}
        if community:
            inp["diffusionModel"] = air_of(model)
    elif spec == "flux3_klein":
        base = civ.get("model") == "base" or model.get("base_model") == "Flux.3 Klein-base"
        inp = {"engine": "comfy", "ecosystem": "flux3Klein", "model": "base" if base else "distilled",
               "operation": "createImage", "prompt": prompt, "width": w, "height": h, "quantity": qty, "seed": seed}
        if base:
            inp.update(negativePrompt=neg, steps=steps, cfgScale=cfg)
        if community:
            unsupported.append("Civitai runs the official Flux.3 Klein weights; a fine-tune only runs here.")
    elif spec == "lens":
        turbo = civ.get("model") == "turbo"
        inp = {"engine": "comfy", "ecosystem": "lens", "operation": "createImage", "model": "turbo" if turbo else "normal",
               "prompt": prompt, "negativePrompt": neg, "width": w, "height": h, "cfgScale": cfg, "steps": steps,
               "sampler": "euler", "scheduler": "simple", "seed": seed, "quantity": qty}
    elif spec == "mage_flow":
        name = civ.get("model", "4b")
        inp = {"engine": "comfy", "ecosystem": "mageflow", "model": name, "operation": "createImage", "prompt": prompt,
               "width": w, "height": h, "steps": steps, "cfgScale": cfg, "quantity": qty, "seed": seed,
               "diffusionModel": checkpoint_air()}
        loras = {}
    elif spec == "hidream":
        variant = civ.get("variant", "dev")
        # Civitai's getHiDreamInput pins each variant's settings.
        fixed = {"fast": (1, 16, "lcm"), "dev": (1, 28, "lcm"), "full": (5, 50, "uni_pc")}[variant]
        inp = {"engine": "comfy", "ecosystem": "hidream", "operation": "createImage", "variant": variant,
               "precision": civ.get("precision", "fp8"), "prompt": prompt, "width": w, "height": h, "cfgScale": fixed[0],
               "steps": fixed[1], "sampler": fixed[2], "seed": seed, "quantity": qty}
        if variant == "full":
            inp["negativePrompt"] = neg
        else:
            loras = {}
    elif spec == "hidream_o1":
        inp = {"engine": "comfy", "ecosystem": "hidream-o1", "model": civ.get("model", "HiDream-O1-Image-dev"),
               "operation": "createImage", "prompt": prompt, "negativePrompt": neg, "width": w, "height": h,
               "steps": steps, "cfgScale": cfg, "seed": seed, "quantity": qty, "checkpointModel": checkpoint_air()}
    elif spec == "ming":
        inp = {"engine": "comfy", "ecosystem": "ming", "model": "design", "operation": "createImage", "prompt": prompt,
               "cfgScale": cfg, "steps": steps, "seed": seed, "quantity": qty, "scheduler": "simple", "sampler": "euler",
               "width": w, "height": h, "diffusionModel": checkpoint_air()}
        if cfg not in (None, 1, 1.0):
            inp["negativePrompt"] = neg
    elif spec == "boogu":
        mode = civ.get("model", "turbo")
        inp = {"engine": "comfy", "ecosystem": "boogu", "model": mode, "operation": "createImage", "prompt": prompt,
               "width": w, "height": h, "cfgScale": cfg, "steps": steps, "quantity": qty, "seed": seed}
        if mode == "base":
            inp["negativePrompt"] = neg
        if community:
            unsupported.append("Civitai runs the official Boogu weights; a fine-tune only runs here.")
    elif spec == "fibo2":
        inp = {"engine": "comfy", "ecosystem": "fibo2", "model": "dev", "operation": "createImage",
               "diffusionModel": checkpoint_air(), "prompt": prompt, "negativePrompt": neg, "width": w, "height": h,
               "steps": steps, "cfgScale": cfg, "quantity": qty, "seed": seed}
    elif spec == "pony_v7":
        inp = {"engine": "comfy", "ecosystem": "ponyV7", "operation": "createImage", "model": checkpoint_air(),
               "prompt": prompt, "width": w, "height": h, "steps": steps, "cfgScale": cfg, "sampler": "euler",
               "seed": seed, "quantity": qty}
    elif spec == "flux3":
        inp = {"engine": "fal", "model": "flux3", "operation": op, "prompt": prompt, "quantity": qty,
               "resolution": "1k", "enhancePrompt": False}
        if civ.get("version"):
            inp["version"] = civ["version"]
        if edit:
            inp["aspectRatio"] = "auto"
            add_images()
        else:
            inp["aspectRatio"] = _closest(w, h, _AR_FLUX3)
        loras = {}
    elif spec == "krea3":
        inp = {"engine": "krea3", "prompt": prompt, "quantity": qty, "resolution": "1k", "thinkingMode": "instant",
               "images": []}
        if edit:
            inp.pop("images")
            add_images()
        else:
            inp["aspectRatio"] = _closest(w, h, _AR_KREA3)
        loras = {}
    elif spec == "muse_image":
        inp = {"engine": "fal", "model": "museImage", "operation": op, "prompt": prompt, "quantity": qty}
        if edit:
            inp["aspectRatio"] = "auto"
            add_images()
        else:
            inp["aspectRatio"] = _closest(w, h, _AR_MUSE)
        loras = {}
    elif spec == "mai":
        inp = {"engine": "fal", "model": civ.get("model", "maiImage27"), "operation": op, "prompt": prompt,
               "quantity": qty}
        if inp["model"] == "maiImage27":
            inp.update(variant=civ.get("variant", "standard"), resolution="2K" if max(w, h) > 1536 else "1K")
            if not edit:
                inp.update(width=w, height=h)
        elif not edit:
            inp["aspectRatio"] = _closest(w, h, _AR_MAI25)
        if edit:
            add_images()
        loras = {}
    elif spec == "ideogram":
        inp = {"engine": "fal", "model": civ.get("model", "ideogram46"), "operation": op, "prompt": prompt,
               "quantity": qty, "seed": seed, "quality": "medium", "enhancePrompt": False}
        if edit:
            add_images()
        else:
            inp.update(width=w, height=h)
        loras = {}
    elif spec == "wan_image27":
        inp = {"engine": "wan", "version": "v2.7", "provider": "fal", "operation": op, "prompt": prompt,
               "negativePrompt": (neg or "")[:500] or None, "cfgScale": cfg, "seed": seed, "quantity": qty,
               "enhancePrompt": False}
        if edit:
            add_images()
        else:
            size = _WAN27_SIZE.get(_closest(w, h, list(_WAN27_SIZE)))
            if size:
                inp["imageSize"] = size
        loras = {}
    else:
        raise ValueError(f"{e['label']} can't run on Civitai.")

    if loras:
        inp["loras"] = loras
    elif any(r.get("type") == "lora" for r in form.get("resources") or []):
        unsupported.append(f"{e['label']} doesn't take LoRAs on Civitai.")
    if inp.get("seed") is not None and inp.get("engine") not in ("comfy",):
        inp["seed"] = int(inp["seed"]) % (2 ** 31)
    return {k: v for k, v in inp.items() if v is not None}
