"""Template filler for the newer families: Flux.1 (incl. Kontext), Flux.2 Klein, Z-Image, Qwen Image, Wan 2.2.

Each recipe rebuilds, in ComfyUI API format, the graph of the family's official ComfyUI template (the
`comfyui_workflow_templates_json` package ComfyUI ships), with the form's prompt, size, seed, steps, CFG, sampler and
LoRAs filled in. The official templates are UI graphs with subgraphs, switch nodes and primitives, so they can't be
queued as they are; the recipes below keep exactly their nodes and defaults (loaders, text-encoder type, shift,
sampler, scheduler, steps, CFG), which `TEMPLATE_DEFAULTS` records next to the template each one comes from.
`tests/test_create_templates.py` checks those values against the installed templates, so a template update that
changes them shows up as a failing test instead of a silent drift.

Pure Python: no ComfyUI imports, so the golden tests run anywhere.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .samplers import to_comfy

# family recipe -> the official template it mirrors and that template's defaults (non-Lightning path).
TEMPLATE_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "flux1_dev": {"template": "flux_dev_full_text_to_image.json", "unet": "flux1-dev.safetensors",
                  "clip": ["clip_l.safetensors", "t5xxl_fp16.safetensors"], "clip_type": "flux",
                  "vae": "ae.safetensors", "steps": 20, "cfg": 1.0, "guidance": 3.5,
                  "sampler": "euler", "scheduler": "simple", "width": 1024, "height": 1024},
    "flux1_schnell": {"template": "flux_schnell_full_text_to_image.json", "unet": "flux1-schnell.safetensors",
                      "clip": ["clip_l.safetensors", "t5xxl_fp16.safetensors"], "clip_type": "flux",
                      "vae": "ae.safetensors", "steps": 4, "cfg": 1.0, "guidance": 3.5,
                      "sampler": "euler", "scheduler": "simple", "width": 1024, "height": 1024},
    "flux1_kontext": {"template": "flux_kontext_dev_basic.json", "unet": "flux1-dev-kontext_fp8_scaled.safetensors",
                      "clip": ["clip_l.safetensors", "t5xxl_fp8_e4m3fn_scaled.safetensors"], "clip_type": "flux",
                      "vae": "ae.safetensors", "steps": 20, "cfg": 1.0, "guidance": 2.5,
                      "sampler": "euler", "scheduler": "simple"},
    "flux2_klein_4b_base": {"template": "image_flux2_klein_text_to_image.json",
                            "unet": "flux-2-klein-base-4b.safetensors", "clip": ["qwen_3_4b.safetensors"],
                            "clip_type": "flux2", "vae": "flux2-vae.safetensors", "steps": 20, "cfg": 5.0,
                            "sampler": "euler", "width": 1024, "height": 1024},
    "flux2_klein_4b": {"template": "image_flux2_klein_text_to_image.json", "unet": "flux-2-klein-4b.safetensors",
                       "clip": ["qwen_3_4b.safetensors"], "clip_type": "flux2", "vae": "flux2-vae.safetensors",
                       "steps": 4, "cfg": 1.0, "sampler": "euler", "width": 1024, "height": 1024},
    "flux2_klein_edit": {"template": "image_flux2_klein_image_edit_4b_distilled.json",
                         "unet": "flux-2-klein-4b-fp8.safetensors", "clip": ["qwen_3_4b.safetensors"],
                         "clip_type": "flux2", "vae": "flux2-vae.safetensors", "steps": 4, "cfg": 1.0,
                         "sampler": "euler"},
    "z_image_turbo": {"template": "image_z_image_turbo.json", "unet": "z_image_turbo_bf16.safetensors",
                      "clip": ["qwen_3_4b.safetensors"], "clip_type": "lumina2", "vae": "ae.safetensors",
                      "shift": 3.0, "steps": 8, "cfg": 1.0, "sampler": "res_multistep", "scheduler": "simple",
                      "width": 1024, "height": 1024},
    "z_image_base": {"template": "image_z_image.json", "unet": "z_image_bf16.safetensors",
                     "clip": ["qwen_3_4b.safetensors"], "clip_type": "lumina2", "vae": "ae.safetensors",
                     "shift": 3.0, "steps": 25, "cfg": 4.0, "sampler": "res_multistep", "scheduler": "simple",
                     "width": 1024, "height": 1024},
    "anima": {"template": "image_anima_base_v1.json", "unet": "anima-base-v1.0.safetensors",
              "clip": ["qwen_3_06b_base.safetensors"], "clip_type": "stable_diffusion",
              "vae": "qwen_image_vae.safetensors", "steps": 30, "cfg": 4.0, "sampler": "euler",
              "scheduler": "simple", "width": 1024, "height": 1024},
    "chroma": {"template": "image_chroma_text_to_image.json", "unet": "Chroma1-HD-fp8mixed.safetensors",
               "clip": ["t5xxl_fp8_e4m3fn_scaled.safetensors"], "clip_type": "chroma", "vae": "ae.safetensors",
               "shift": 1.0, "steps": 26, "cfg": 3.5, "sampler": "euler", "scheduler": "beta",
               "width": 1024, "height": 1024},
    "ernie": {"template": "image_ernie_image.json", "unet": "ernie-image.safetensors",
              "clip": ["ministral-3-3b.safetensors"], "clip_type": "flux2", "vae": "flux2-vae.safetensors",
              "steps": 20, "cfg": 4.0, "sampler": "euler", "scheduler": "simple", "width": 1024, "height": 1024},
    "ernie_turbo": {"template": "image_ernie_image_turbo.json", "unet": "ernie-image-turbo.safetensors",
                    "clip": ["ministral-3-3b.safetensors"], "clip_type": "flux2", "vae": "flux2-vae.safetensors",
                    "steps": 8, "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "width": 1024, "height": 1024},
    "krea2": {"template": "image_krea2_turbo_t2i.json", "unet": "krea2_turbo_fp8_scaled.safetensors",
              "clip": ["qwen3vl_4b_fp8_scaled.safetensors"], "clip_type": "krea2", "vae": "qwen_image_vae.safetensors",
              "steps": 8, "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "width": 1024, "height": 1024},
    "minimax_h3_image": {"template": "image_minimax_h3_image_t2i.json",
                         "unet": "minimax_h3_image_pruned_int8_convrot.safetensors",
                         "clip": ["qwen3vl_32b_minimax_h3_int8_convrot.safetensors"], "clip_type": "minimax",
                         "vae": "minimax_h3_image_vae_fp16.safetensors", "steps": 6, "cfg": 1.0, "sampler": "euler",
                         "scheduler": "simple", "width": 2048, "height": 2048},
    "qwen_image": {"template": "image_qwen_image.json", "unet": "qwen_image_fp8_e4m3fn.safetensors",
                   "clip": ["qwen_2.5_vl_7b_fp8_scaled.safetensors"], "clip_type": "qwen_image",
                   "vae": "qwen_image_vae.safetensors", "shift": 3.1, "steps": 20, "cfg": 4.0,
                   "sampler": "euler", "scheduler": "simple", "width": 1328, "height": 1328},
    "qwen_image_edit": {"template": "image_qwen_image_edit_2511.json",
                        "unet": "qwen_image_edit_2511_fp8mixed.safetensors",
                        "clip": ["qwen_2.5_vl_7b_fp8_scaled.safetensors"], "clip_type": "qwen_image",
                        "vae": "qwen_image_vae.safetensors", "shift": 3.1, "steps": 40, "cfg": 4.0,
                        "sampler": "euler", "scheduler": "simple"},
    "wan22_5b": {"template": "video_wan2_2_5B_ti2v.json", "unet": "wan2.2_ti2v_5B_fp16.safetensors",
                 "clip": ["umt5_xxl_fp8_e4m3fn_scaled.safetensors"], "clip_type": "wan",
                 "vae": "wan2.2_vae.safetensors", "shift": 8.0, "steps": 20, "cfg": 5.0, "sampler": "uni_pc",
                 "scheduler": "simple", "width": 1280, "height": 704},
    "wan22_a14b": {"template": "video_wan2_2_14B_t2v.json",
                   "unet": ["wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors",
                            "wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors"],
                   "clip": ["umt5_xxl_fp8_e4m3fn_scaled.safetensors"], "clip_type": "wan",
                   "vae": "wan_2.1_vae.safetensors", "shift": 5.0, "steps": 20, "cfg": 3.5, "switch_at": 10,
                   "sampler": "euler", "scheduler": "simple", "width": 640, "height": 640},
}

# Wan's official negative prompt (from both Wan 2.2 templates), used when the form leaves it empty.
WAN_DEFAULT_NEGATIVE = ("色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，"
                        "JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，"
                        "手指融合，静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走")

SAVE_PREFIX = "Civicomfy/create"


class Graph:
    """Tiny API-graph builder with deterministic string ids ("1", "2", ...)."""

    def __init__(self) -> None:
        self.nodes: Dict[str, dict] = {}
        self._n = 0

    def add(self, class_type: str, title: Optional[str] = None, **inputs: Any) -> str:
        self._n += 1
        nid = str(self._n)
        node: Dict[str, Any] = {"class_type": class_type, "inputs": inputs}
        if title:
            node["_meta"] = {"title": title}
        self.nodes[nid] = node
        return nid

    def set(self, nid: str, **inputs: Any) -> None:
        self.nodes[nid]["inputs"].update(inputs)

    @staticmethod
    def o(nid: str, slot: int = 0) -> list:
        return [nid, slot]


# ------------------------------------------------------------------------------------------------
# shared pieces
# ------------------------------------------------------------------------------------------------
def image_ref(img: Optional[dict]) -> Optional[str]:
    """A form image {"filename","subfolder","type"} -> LoadImage's value ("sub/name.png [output]")."""
    if not isinstance(img, dict) or not img.get("filename"):
        return None
    name = str(img["filename"])
    sub = str(img.get("subfolder") or "").strip("/")
    if sub:
        name = f"{sub}/{name}"
    kind = str(img.get("type") or "input")
    return name if kind == "input" else f"{name} [{kind}]"


def save_node(g: Graph, images: list, form: dict, files: dict) -> str:
    if form.get("save_to_output", True):
        return g.add("SaveImage", title="Save image", images=images,
                     filename_prefix=files.get("save_prefix") or SAVE_PREFIX)
    return g.add("PreviewImage", title="Preview image", images=images)


def model_loras(g: Graph, model: list, loras: List[dict]) -> list:
    for lora in loras or []:
        nid = g.add("LoraLoaderModelOnly", model=model, lora_name=lora["name"],
                    strength_model=float(lora.get("strength", 1.0)))
        model = Graph.o(nid)
    return model


def model_clip_loras(g: Graph, model: list, clip: list, loras: List[dict]):
    for lora in loras or []:
        s = float(lora.get("strength", 1.0))
        nid = g.add("LoraLoader", model=model, clip=clip, lora_name=lora["name"], strength_model=s,
                    strength_clip=s)
        model, clip = Graph.o(nid, 0), Graph.o(nid, 1)
    return model, clip


def _sampler(form: dict, d: dict):
    """(sampler_name, scheduler) from the form, falling back to the template's pair."""
    default = (d.get("sampler", "euler"), d.get("scheduler", "simple"))
    if not form.get("sampler"):
        return default
    return to_comfy(form.get("sampler"), form.get("scheduler"), default=default)


def _num(form: dict, key: str, default: float) -> float:
    v = form.get(key)
    return default if v is None or v == "" else v


def _seed(form: dict) -> int:
    return int(form.get("seed") or 0)


def _qty(form: dict) -> int:
    return max(1, int(form.get("quantity") or 1))


def _source_image(g: Graph, form: dict):
    ref = image_ref(form.get("image"))
    if not ref:
        raise ValueError("This operation needs a source image.")
    return g.add("LoadImage", title="Source image", image=ref)


def _ksampler(g: Graph, form: dict, d: dict, model, pos, neg, latent, denoise: float = 1.0) -> str:
    sampler, scheduler = _sampler(form, d)
    return g.add("KSampler", model=model, seed=_seed(form), steps=int(_num(form, "steps", d["steps"])),
                 cfg=float(_num(form, "cfg_scale", d["cfg"])), sampler_name=sampler, scheduler=scheduler,
                 positive=pos, negative=neg, latent_image=latent, denoise=float(denoise))


def _variation_latent(g: Graph, form: dict, vae: list):
    """LoadImage -> ImageScale to the form size -> VAEEncode -> RepeatLatentBatch (quantity)."""
    img = _source_image(g, form)
    scaled = g.add("ImageScale", image=Graph.o(img), upscale_method="lanczos", width=int(form["width"]),
                   height=int(form["height"]), crop="center")
    enc = g.add("VAEEncode", pixels=Graph.o(scaled), vae=vae)
    latent = Graph.o(enc)
    if _qty(form) > 1:
        latent = Graph.o(g.add("RepeatLatentBatch", samples=latent, amount=_qty(form)))
    return latent


def _denoise(form: dict) -> float:
    s = form.get("strength")
    return 0.7 if s is None else float(s)


def _clip_loader(g: Graph, files: dict, d: dict) -> list:
    clips = files.get("clip") or d["clip"]
    if len(clips) == 2:
        return Graph.o(g.add("DualCLIPLoader", clip_name1=clips[0], clip_name2=clips[1], type=d["clip_type"],
                             device="default"))
    return Graph.o(g.add("CLIPLoader", clip_name=clips[0], type=d["clip_type"], device="default"))


def _unet(g: Graph, name: str) -> list:
    return Graph.o(g.add("UNETLoader", unet_name=name, weight_dtype="default"))


def _vae(g: Graph, files: dict, d: dict) -> list:
    return Graph.o(g.add("VAELoader", vae_name=files.get("vae_override") or files.get("vae") or d["vae"]))


# ------------------------------------------------------------------------------------------------
# recipes
# ------------------------------------------------------------------------------------------------
def build_flux1(form: dict, files: dict) -> Graph:
    """Flux.1 Dev / Schnell / Krea (UNet + DualCLIP + ae), or an all-in-one Flux checkpoint.

    Template: flux_dev_full_text_to_image / flux_schnell_full_text_to_image (KSampler cfg 1, euler/simple,
    ConditioningZeroOut negative). Guidance is the form's CFG scale (Civitai's Flux "CFG" is the distilled
    guidance); FluxGuidance is added only when it differs from the model's built-in 3.5.
    """
    variant = files.get("recipe") or "flux1_dev"
    d = TEMPLATE_DEFAULTS[variant if variant in TEMPLATE_DEFAULTS else "flux1_dev"]
    g = Graph()
    if files.get("checkpoint"):
        ck = g.add("CheckpointLoaderSimple", ckpt_name=files["checkpoint"])
        model, clip, vae = Graph.o(ck, 0), Graph.o(ck, 1), Graph.o(ck, 2)
        if files.get("vae_override"):
            vae = Graph.o(g.add("VAELoader", vae_name=files["vae_override"]))
    else:
        model = _unet(g, files.get("unet") or d["unet"])
        clip = _clip_loader(g, files, d)
        vae = _vae(g, files, d)
    model, clip = model_clip_loras(g, model, clip, files.get("loras"))
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
    guidance = float(_num(form, "cfg_scale", d["guidance"]))
    if abs(guidance - d["guidance"]) > 1e-6:
        pos = Graph.o(g.add("FluxGuidance", conditioning=pos, guidance=guidance))
    neg = Graph.o(g.add("ConditioningZeroOut", conditioning=pos))
    if form.get("operation") == "createVariant":
        latent, denoise = _variation_latent(g, form, vae), _denoise(form)
    else:
        latent = Graph.o(g.add("EmptySD3LatentImage", width=int(form["width"]), height=int(form["height"]),
                               batch_size=_qty(form)))
        denoise = 1.0
    sampler, scheduler = _sampler(form, d)
    ks = g.add("KSampler", model=model, seed=_seed(form), steps=int(_num(form, "steps", d["steps"])), cfg=d["cfg"],
               sampler_name=sampler, scheduler=scheduler, positive=pos, negative=neg, latent_image=latent,
               denoise=float(denoise))
    dec = g.add("VAEDecode", samples=Graph.o(ks), vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


def build_flux1_kontext(form: dict, files: dict) -> Graph:
    """Flux.1 Kontext Dev image edit. Template: flux_kontext_dev_basic (ImageStitch of one image ->
    FluxKontextImageScale -> VAEEncode -> ReferenceLatent -> FluxGuidance 2.5; KSampler on the encoded latent)."""
    d = TEMPLATE_DEFAULTS["flux1_kontext"]
    g = Graph()
    model = _unet(g, files.get("unet") or d["unet"])
    clip = _clip_loader(g, files, d)
    vae = _vae(g, files, d)
    model, clip = model_clip_loras(g, model, clip, files.get("loras"))
    img = _source_image(g, form)
    image = Graph.o(img)
    extra = [image_ref(x) for x in (form.get("images") or [])[1:2]]
    if extra and extra[0]:
        img2 = g.add("LoadImage", title="Second image", image=extra[0])
        image = Graph.o(g.add("ImageStitch", image1=image, direction="right", match_image_size=True,
                              spacing_width=0, spacing_color="white", image2=Graph.o(img2)))
    scaled = g.add("FluxKontextImageScale", image=image)
    enc = g.add("VAEEncode", pixels=Graph.o(scaled), vae=vae)
    latent = Graph.o(enc)
    if _qty(form) > 1:
        latent = Graph.o(g.add("RepeatLatentBatch", samples=latent, amount=_qty(form)))
    text = g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip)
    ref = g.add("ReferenceLatent", conditioning=Graph.o(text), latent=Graph.o(enc))
    pos = g.add("FluxGuidance", conditioning=Graph.o(ref), guidance=float(_num(form, "cfg_scale", d["guidance"])))
    neg = g.add("ConditioningZeroOut", conditioning=Graph.o(text))
    sampler, scheduler = _sampler(form, d)
    ks = g.add("KSampler", model=model, seed=_seed(form), steps=int(_num(form, "steps", d["steps"])), cfg=d["cfg"],
               sampler_name=sampler, scheduler=scheduler, positive=Graph.o(pos), negative=Graph.o(neg),
               latent_image=latent, denoise=1.0)
    dec = g.add("VAEDecode", samples=Graph.o(ks), vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


def build_flux2_klein(form: dict, files: dict) -> Graph:
    """Flux.2 Klein 4B / 9B, distilled or base. Template: image_flux2_klein_text_to_image (and the image-edit
    templates for Edit): UNet + CLIPLoader(flux2) + flux2 VAE, SamplerCustomAdvanced with Flux2Scheduler,
    KSamplerSelect, CFGGuider, RandomNoise and EmptyFlux2LatentImage. Distilled: ConditioningZeroOut negative and
    CFG 1 (4 steps); base: an encoded negative prompt and CFG 5 (20 steps).

    Variation encodes the source image and starts part-way down the schedule (SplitSigmasDenoise);
    Edit adds the source image as a ReferenceLatent on both conditionings, as the edit templates do.
    """
    recipe = files.get("recipe") or "flux2_klein_4b"
    d = TEMPLATE_DEFAULTS.get(recipe) or TEMPLATE_DEFAULTS["flux2_klein_4b"]
    distilled = not recipe.endswith("_base")
    g = Graph()
    model = _unet(g, files.get("unet") or d["unet"])
    clip = _clip_loader(g, files, d)
    vae = _vae(g, files, d)
    model = model_loras(g, model, files.get("loras"))
    op = form.get("operation")
    width, height = int(form["width"]), int(form["height"])
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
    if distilled:
        neg = Graph.o(g.add("ConditioningZeroOut", conditioning=pos))
    else:
        neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt", text=form.get("negative_prompt", ""),
                            clip=clip))
    size_w, size_h = width, height
    latent = None
    if op == "editImage":
        img = _source_image(g, form)
        scaled = g.add("ImageScaleToTotalPixels", image=Graph.o(img), upscale_method="nearest-exact",
                       megapixels=1.0, resolution_steps=1)
        size = g.add("GetImageSize", image=Graph.o(scaled))
        size_w, size_h = Graph.o(size, 0), Graph.o(size, 1)
        enc = g.add("VAEEncode", pixels=Graph.o(scaled), vae=vae)
        pos = Graph.o(g.add("ReferenceLatent", conditioning=pos, latent=Graph.o(enc)))
        neg = Graph.o(g.add("ReferenceLatent", conditioning=neg, latent=Graph.o(enc)))
    elif op == "createVariant":
        latent = _variation_latent(g, form, vae)
    if latent is None:
        latent = Graph.o(g.add("EmptyFlux2LatentImage", width=size_w, height=size_h, batch_size=_qty(form)))
    sampler, _ = _sampler(form, d)
    sel = g.add("KSamplerSelect", sampler_name=sampler)
    sched = g.add("Flux2Scheduler", steps=int(_num(form, "steps", d["steps"])), width=size_w, height=size_h)
    sigmas = Graph.o(sched)
    if op == "createVariant":
        sigmas = Graph.o(g.add("SplitSigmasDenoise", sigmas=sigmas, denoise=_denoise(form)), 1)
    guider = g.add("CFGGuider", model=model, positive=pos, negative=neg, cfg=float(_num(form, "cfg_scale", d["cfg"])))
    noise = g.add("RandomNoise", noise_seed=_seed(form))
    sample = g.add("SamplerCustomAdvanced", noise=Graph.o(noise), guider=Graph.o(guider), sampler=Graph.o(sel),
                   sigmas=sigmas, latent_image=latent)
    dec = g.add("VAEDecode", samples=Graph.o(sample), vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


def build_z_image(form: dict, files: dict) -> Graph:
    """Z-Image Turbo / Base. Template: image_z_image_turbo / image_z_image: UNet + CLIPLoader(lumina2) + ae,
    ModelSamplingAuraFlow(3), EmptySD3LatentImage, KSampler res_multistep/simple. Turbo zeroes the negative."""
    recipe = files.get("recipe") or "z_image_turbo"
    d = TEMPLATE_DEFAULTS.get(recipe) or TEMPLATE_DEFAULTS["z_image_turbo"]
    g = Graph()
    model = _unet(g, files.get("unet") or d["unet"])
    clip = _clip_loader(g, files, d)
    vae = _vae(g, files, d)
    model = model_loras(g, model, files.get("loras"))
    model = Graph.o(g.add("ModelSamplingAuraFlow", model=model, shift=d["shift"]))
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
    if recipe == "z_image_turbo":
        neg = Graph.o(g.add("ConditioningZeroOut", conditioning=pos))
    else:
        neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt", text=form.get("negative_prompt", ""),
                            clip=clip))
    if form.get("operation") == "createVariant":
        latent, denoise = _variation_latent(g, form, vae), _denoise(form)
    else:
        latent = Graph.o(g.add("EmptySD3LatentImage", width=int(form["width"]), height=int(form["height"]),
                               batch_size=_qty(form)))
        denoise = 1.0
    ks = _ksampler(g, form, d, model, pos, neg, latent, denoise)
    dec = g.add("VAEDecode", samples=Graph.o(ks), vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


def build_anima(form: dict, files: dict) -> Graph:
    """Anima. Template image_anima_base_v1: UNet + CLIPLoader(qwen_3_06b_base, stable_diffusion) + Qwen Image
    VAE, EmptyLatentImage, KSampler euler/simple. LoRAs are model-only (LoraLoaderModelOnly)."""
    d = TEMPLATE_DEFAULTS["anima"]
    g = Graph()
    model = model_loras(g, _unet(g, files.get("unet") or d["unet"]), files.get("loras"))
    clip = _clip_loader(g, files, d)
    vae = _vae(g, files, d)
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
    neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt", text=form.get("negative_prompt", ""), clip=clip))
    latent = Graph.o(g.add("EmptyLatentImage", width=int(form["width"]), height=int(form["height"]),
                           batch_size=_qty(form)))
    ks = _ksampler(g, form, d, model, pos, neg, latent, 1.0)
    dec = g.add("VAEDecode", samples=Graph.o(ks), vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


def build_chroma(form: dict, files: dict) -> Graph:
    """Chroma 1 HD. Template image_chroma_text_to_image: UNet + CLIPLoader(chroma) through T5TokenizerOptions(0, 0),
    ModelSamplingAuraFlow(1), CFGGuider, BasicScheduler beta, SamplerCustomAdvanced, EmptySD3LatentImage."""
    d = TEMPLATE_DEFAULTS["chroma"]
    g = Graph()
    model = model_loras(g, _unet(g, files.get("unet") or d["unet"]), files.get("loras"))
    clip = Graph.o(g.add("T5TokenizerOptions", clip=_clip_loader(g, files, d), min_padding=0, min_length=0))
    vae = _vae(g, files, d)
    model = Graph.o(g.add("ModelSamplingAuraFlow", model=model, shift=d["shift"]))
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
    neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt", text=form.get("negative_prompt", ""), clip=clip))
    latent = g.add("EmptySD3LatentImage", width=int(form["width"]), height=int(form["height"]), batch_size=_qty(form))
    sampler, scheduler = _sampler(form, d)
    guider = g.add("CFGGuider", model=model, positive=pos, negative=neg, cfg=_num(form, "cfg_scale", d["cfg"]))
    sched = g.add("BasicScheduler", model=model, scheduler=scheduler, steps=int(_num(form, "steps", d["steps"])),
                  denoise=1.0)
    s = g.add("SamplerCustomAdvanced", noise=Graph.o(g.add("RandomNoise", noise_seed=_seed(form))),
              guider=Graph.o(guider), sampler=Graph.o(g.add("KSamplerSelect", sampler_name=sampler)),
              sigmas=Graph.o(sched), latent_image=Graph.o(latent))
    dec = g.add("VAEDecode", samples=Graph.o(s), vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


def build_ernie(form: dict, files: dict) -> Graph:
    """ERNIE-Image and ERNIE-Image Turbo. Templates image_ernie_image / _turbo: UNet + CLIPLoader(flux2, Ministral 3B)
    + Flux.2 VAE, EmptyFlux2LatentImage, KSampler. Turbo zeroes the negative. The optional prompt-enhancer LLM is
    left off, as it is by default in the templates."""
    recipe = files.get("recipe") if files.get("recipe") in ("ernie", "ernie_turbo") else "ernie"
    d = TEMPLATE_DEFAULTS[recipe]
    g = Graph()
    model = model_loras(g, _unet(g, files.get("unet") or d["unet"]), files.get("loras"))
    clip = _clip_loader(g, files, d)
    vae = _vae(g, files, d)
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
    if recipe == "ernie_turbo":
        neg = Graph.o(g.add("ConditioningZeroOut", conditioning=pos))
    else:
        neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt", text=form.get("negative_prompt", ""), clip=clip))
    latent = Graph.o(g.add("EmptyFlux2LatentImage", width=int(form["width"]), height=int(form["height"]),
                           batch_size=_qty(form)))
    ks = _ksampler(g, form, d, model, pos, neg, latent, 1.0)
    dec = g.add("VAEDecode", samples=Graph.o(ks), vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


def build_krea2(form: dict, files: dict) -> Graph:
    """Krea 2 Turbo. Template image_krea2_turbo_t2i: UNet + CLIPLoader(krea2, Qwen3-VL 4B) + Qwen Image VAE,
    EmptyLatentImage, KSampler 8 steps CFG 1, negative zeroed. The optional style LoRA and prompt LLM are left off."""
    d = TEMPLATE_DEFAULTS["krea2"]
    g = Graph()
    model = model_loras(g, _unet(g, files.get("unet") or d["unet"]), files.get("loras"))
    clip = _clip_loader(g, files, d)
    vae = _vae(g, files, d)
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
    neg = Graph.o(g.add("ConditioningZeroOut", conditioning=pos))
    latent = Graph.o(g.add("EmptyLatentImage", width=int(form["width"]), height=int(form["height"]),
                           batch_size=_qty(form)))
    ks = _ksampler(g, form, d, model, pos, neg, latent, 1.0)
    dec = g.add("VAEDecode", samples=Graph.o(ks), vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


def build_minimax_h3_image(form: dict, files: dict) -> Graph:
    """MiniMax H3 Image. Template image_minimax_h3_image_t2i: UNet + CLIPLoader(minimax, Qwen3-VL 32B) + its VAE;
    MiniMaxH3ImageConditioning gives the conditioning and the latent, negative zeroed, KSampler 6 steps CFG 1.
    The optional Qwen 3.5 prompt expander is left off."""
    d = TEMPLATE_DEFAULTS["minimax_h3_image"]
    g = Graph()
    model = model_loras(g, _unet(g, files.get("unet") or d["unet"]), files.get("loras"))
    clip = _clip_loader(g, files, d)
    vae = _vae(g, files, d)
    cond = g.add("MiniMaxH3ImageConditioning", title="Prompt", clip=clip, vae=vae, prompt=form.get("prompt", ""),
                 width=int(form["width"]), height=int(form["height"]))
    neg = Graph.o(g.add("ConditioningZeroOut", conditioning=Graph.o(cond, 0)))
    latent = Graph.o(cond, 1)
    if _qty(form) > 1:
        latent = Graph.o(g.add("RepeatLatentBatch", samples=latent, amount=_qty(form)))
    ks = _ksampler(g, form, d, model, Graph.o(cond, 0), neg, latent, 1.0)
    dec = g.add("VAEDecode", samples=Graph.o(ks), vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


def build_qwen_image(form: dict, files: dict) -> Graph:
    """Qwen-Image (and 2512), and Qwen-Image-Edit for Edit. Templates: image_qwen_image (UNet + CLIPLoader
    qwen_image + qwen VAE, ModelSamplingAuraFlow 3.1, EmptySD3LatentImage 1328², KSampler euler/simple) and
    image_qwen_image_edit_2511 (CFGNorm, TextEncodeQwenImageEditPlus with the image on both prompts,
    FluxKontextMultiReferenceLatentMethod index_timestep_zero, latent from the encoded source)."""
    edit = form.get("operation") == "editImage"
    d = TEMPLATE_DEFAULTS["qwen_image_edit" if edit else "qwen_image"]
    g = Graph()
    model = _unet(g, files.get("unet") or d["unet"])
    clip = _clip_loader(g, files, d)
    vae = _vae(g, files, d)
    model = Graph.o(g.add("ModelSamplingAuraFlow", model=model, shift=d["shift"]))
    if edit:
        model = Graph.o(g.add("CFGNorm", model=model, strength=1.0, pre_cfg=False))
    model = model_loras(g, model, files.get("loras"))
    if edit:
        img = _source_image(g, form)
        scaled = g.add("FluxKontextImageScale", image=Graph.o(img))
        extra: Dict[str, Any] = {}
        for i, ref in enumerate([image_ref(x) for x in (form.get("images") or [])[1:3]], start=2):
            if ref:
                extra[f"image{i}"] = Graph.o(g.add("LoadImage", title=f"Image {i}", image=ref))
        enc_neg = g.add("TextEncodeQwenImageEditPlus", clip=clip, prompt=form.get("negative_prompt", ""), vae=vae,
                        image1=Graph.o(scaled), **extra)
        enc_pos = g.add("TextEncodeQwenImageEditPlus", clip=clip, prompt=form.get("prompt", ""), vae=vae,
                        image1=Graph.o(scaled), **extra)
        neg = Graph.o(g.add("FluxKontextMultiReferenceLatentMethod", conditioning=Graph.o(enc_neg),
                            reference_latents_method="index_timestep_zero"))
        pos = Graph.o(g.add("FluxKontextMultiReferenceLatentMethod", conditioning=Graph.o(enc_pos),
                            reference_latents_method="index_timestep_zero"))
        latent = Graph.o(g.add("VAEEncode", pixels=Graph.o(scaled), vae=vae))
        if _qty(form) > 1:
            latent = Graph.o(g.add("RepeatLatentBatch", samples=latent, amount=_qty(form)))
        denoise = 1.0
    else:
        pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
        neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt", text=form.get("negative_prompt", ""),
                            clip=clip))
        if form.get("operation") == "createVariant":
            latent, denoise = _variation_latent(g, form, vae), _denoise(form)
        else:
            latent = Graph.o(g.add("EmptySD3LatentImage", width=int(form["width"]), height=int(form["height"]),
                                   batch_size=_qty(form)))
            denoise = 1.0
    ks = _ksampler(g, form, d, model, pos, neg, latent, denoise)
    dec = g.add("VAEDecode", samples=Graph.o(ks), vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


def build_wan22_5b(form: dict, files: dict) -> Graph:
    """Wan 2.2 TI2V 5B as an image (one frame). Template: video_wan2_2_5B_ti2v: UNet + CLIPLoader(wan) +
    Wan 2.2 VAE, ModelSamplingSD3(8), Wan22ImageToVideoLatent, KSampler uni_pc/simple 20 steps CFG 5. The frame
    count is 1 and the decoded frame is saved as an image instead of a video."""
    d = TEMPLATE_DEFAULTS["wan22_5b"]
    g = Graph()
    model = _unet(g, files.get("unet") or d["unet"])
    clip = _clip_loader(g, files, d)
    vae = _vae(g, files, d)
    model = model_loras(g, model, files.get("loras"))
    model = Graph.o(g.add("ModelSamplingSD3", model=model, shift=d["shift"]))
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
    neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt",
                        text=form.get("negative_prompt") or WAN_DEFAULT_NEGATIVE, clip=clip))
    extra = {}
    if form.get("operation") == "createVariant":
        extra["start_image"] = Graph.o(_source_image(g, form))
    latent = Graph.o(g.add("Wan22ImageToVideoLatent", vae=vae, width=int(form["width"]), height=int(form["height"]),
                           length=1, batch_size=_qty(form), **extra))
    ks = _ksampler(g, form, d, model, pos, neg, latent, 1.0)
    dec = g.add("VAEDecode", samples=Graph.o(ks), vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


def build_wan22_a14b(form: dict, files: dict) -> Graph:
    """Wan 2.2 T2V A14B as an image (one frame). Template: video_wan2_2_14B_t2v (non-Lightning path): high-
    and low-noise UNets, each with ModelSamplingSD3(5), two KSamplerAdvanced passes split at half the steps."""
    d = TEMPLATE_DEFAULTS["wan22_a14b"]
    g = Graph()
    unets = files.get("unet") or d["unet"]
    if isinstance(unets, str):
        unets = [unets, unets]
    high = _unet(g, unets[0])
    low = _unet(g, unets[1])
    clip = _clip_loader(g, files, d)
    vae = _vae(g, files, d)
    high = model_loras(g, high, files.get("loras"))
    low = model_loras(g, low, files.get("loras"))
    high = Graph.o(g.add("ModelSamplingSD3", model=high, shift=d["shift"]))
    low = Graph.o(g.add("ModelSamplingSD3", model=low, shift=d["shift"]))
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
    neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt",
                        text=form.get("negative_prompt") or WAN_DEFAULT_NEGATIVE, clip=clip))
    latent = g.add("EmptyHunyuanLatentVideo", width=int(form["width"]), height=int(form["height"]), length=1,
                   batch_size=_qty(form))
    steps = int(_num(form, "steps", d["steps"]))
    split = max(1, steps // 2)
    cfg = float(_num(form, "cfg_scale", d["cfg"]))
    sampler, scheduler = _sampler(form, d)
    k1 = g.add("KSamplerAdvanced", model=high, add_noise="enable", noise_seed=_seed(form), steps=steps, cfg=cfg,
               sampler_name=sampler, scheduler=scheduler, positive=pos, negative=neg, latent_image=Graph.o(latent),
               start_at_step=0, end_at_step=split, return_with_leftover_noise="enable")
    k2 = g.add("KSamplerAdvanced", model=low, add_noise="disable", noise_seed=0, steps=steps, cfg=cfg,
               sampler_name=sampler, scheduler=scheduler, positive=pos, negative=neg, latent_image=Graph.o(k1),
               start_at_step=split, end_at_step=steps, return_with_leftover_noise="disable")
    dec = g.add("VAEDecode", samples=Graph.o(k2), vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


BUILDERS = {
    "flux1": build_flux1,
    "flux1_kontext": build_flux1_kontext,
    "flux2_klein": build_flux2_klein,
    "z_image": build_z_image,
    "anima": build_anima,
    "chroma": build_chroma,
    "ernie": build_ernie,
    "krea2": build_krea2,
    "minimax_h3_image": build_minimax_h3_image,
    "qwen_image": build_qwen_image,
    "wan22_5b": build_wan22_5b,
    "wan22_a14b": build_wan22_a14b,
}
