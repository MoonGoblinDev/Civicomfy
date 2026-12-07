# ================================================
# File: create/templates_2026.py
# ================================================
"""Local graphs for the 2026 open image families (create/families_2026.py), each rebuilt from ComfyUI's official
template (comfyui_workflow_templates_json). Only the sampling path is rebuilt; the templates' optional prompt
rewriters (TextGenerateV2 with an extra LLM), layout boxes and image inputs are left off, like the other recipes.

DEFAULTS mirror the values each template actually runs with (its subgraph instance widgets, which the inner
nodes' stale widget values don't show); tests/test_create_templates_2026.py checks the file names against the
installed templates.
"""
from typing import Dict

from .templates import Graph, _qty, _seed, _num, model_loras, save_node

DEFAULTS: Dict[str, dict] = {
    # image_moss_image_t2i / _base_t2i: UNet -> SkipLayerGuidanceDiTSimple("", "22", 0, 0.5) -> KSampler
    "moss_image": {"template": "image_moss_image_t2i.json", "unet": "moss_image_sft_int8_convrot.safetensors",
                   "clip": ["qwen3.5_9b_w4a8_gptq.safetensors"], "clip_type": "moss_image",
                   "vae": "flux2-vae_small.safetensors", "steps": 25, "cfg": 2.5, "sampler": "er_sde",
                   "scheduler": "simple"},
    # image_flux3_klein_distilled_t2i (16 steps, euler / simple, cfg 1) and image_flux3_klein_t2i (50, 3.5)
    "flux3_klein": {"template": "image_flux3_klein_distilled_t2i.json", "unet": "flux3-image-klein-int8-convrot.safetensors",
                    "clip": ["qwen3vl_4b_int8_convrot.safetensors"], "clip_type": "flux3", "vae": "flux2-vae.safetensors",
                    "steps": 16, "cfg": 1.0, "sampler": "euler", "scheduler": "simple"},
    "flux3_klein_base": {"template": "image_flux3_klein_t2i.json", "unet": "flux3-image-klein-base-int8-convrot.safetensors",
                         "clip": ["qwen3vl_4b_int8_convrot.safetensors"], "clip_type": "flux3",
                         "vae": "flux2-vae.safetensors", "steps": 50, "cfg": 3.5, "sampler": "euler", "scheduler": "simple"},
    # image_lens_t2i / image_lens_turbo_t2i: ModelSamplingFlux(1.15, 0.5) -> CFGNorm(1) -> SamplerCustom, euler / simple
    "lens": {"template": "image_lens_t2i.json", "unet": "lens_bf16.safetensors", "clip": ["gpt_oss_20b_nvfp4.safetensors"],
             "clip_type": "lens", "vae": "flux2-vae.safetensors", "steps": 20, "cfg": 5.0, "sampler": "euler",
             "scheduler": "simple"},
    "lens_turbo": {"template": "image_lens_turbo_t2i.json", "unet": "lens_turbo_bf16.safetensors",
                   "clip": ["gpt_oss_20b_nvfp4.safetensors"], "clip_type": "lens", "vae": "flux2-vae.safetensors",
                   "steps": 4, "cfg": 1.0, "sampler": "euler", "scheduler": "simple"},
    # image_mage_flow_t2i_int8 / _turbo_t2i_int8: TextEncodeMageFlowEdit gives both conditionings and the latent
    "mage_flow": {"template": "image_mage_flow_t2i_int8.json", "unet": "mage_flow_int8_convrot.safetensors",
                  "clip": ["qwen3vl_4b_bf16.safetensors"], "clip_type": "mage", "vae": "mage_flow_vae_bf16.safetensors",
                  "steps": 30, "cfg": 5.0, "sampler": "euler", "scheduler": "simple"},
    "mage_flow_turbo": {"template": "image_mage_flow_turbo_t2i_int8.json", "unet": "mage_flow_turbo_int8_convrot.safetensors",
                        "clip": ["qwen3vl_4b_bf16.safetensors"], "clip_type": "mage", "vae": "mage_flow_vae_bf16.safetensors",
                        "steps": 4, "cfg": 1.0, "sampler": "euler", "scheduler": "simple"},
    # hidream_i1_dev / _fast / _full: QuadrupleCLIPLoader, ModelSamplingSD3, KSampler
    "hidream_dev": {"template": "hidream_i1_dev.json", "unet": "hidream_i1_dev_fp8.safetensors",
                    "clip": ["clip_l_hidream.safetensors", "clip_g_hidream.safetensors",
                             "t5xxl_fp8_e4m3fn_scaled.safetensors", "llama_3.1_8b_instruct_fp8_scaled.safetensors"],
                    "vae": "ae.safetensors", "shift": 6.0, "steps": 28, "cfg": 1.0, "sampler": "lcm", "scheduler": "normal"},
    "hidream_fast": {"template": "hidream_i1_fast.json", "unet": "hidream_i1_fast_fp8.safetensors",
                     "clip": ["clip_l_hidream.safetensors", "clip_g_hidream.safetensors",
                              "t5xxl_fp8_e4m3fn_scaled.safetensors", "llama_3.1_8b_instruct_fp8_scaled.safetensors"],
                     "vae": "ae.safetensors", "shift": 3.0, "steps": 16, "cfg": 1.0, "sampler": "lcm", "scheduler": "normal"},
    "hidream_full": {"template": "hidream_i1_full.json", "unet": "hidream_i1_full_fp8.safetensors",
                     "clip": ["clip_l_hidream.safetensors", "clip_g_hidream.safetensors",
                              "t5xxl_fp8_e4m3fn_scaled.safetensors", "llama_3.1_8b_instruct_fp8_scaled.safetensors"],
                     "vae": "ae.safetensors", "shift": 3.0, "steps": 50, "cfg": 5.0, "sampler": "uni_pc", "scheduler": "simple"},
    # image_hidream_o1 / _dev: one checkpoint (model + text encoder + decoder) -> ModelNoiseScale -> SamplerCustom
    "hidream_o1": {"template": "image_hidream_o1.json", "ckpt": "hidream_o1_image_bf16.safetensors", "noise_scale": 8.0,
                   "steps": 40, "cfg": 5.0, "sampler": "dpmpp_2m_sde_gpu", "scheduler": "normal"},
    "hidream_o1_dev": {"template": "image_hidream_o1_dev.json", "ckpt": "hidream_o1_image_dev_fp8_scaled.safetensors",
                       "noise_scale": 7.6, "steps": 28, "cfg": 1.0, "sampler": None, "sampler_node": "SamplerLCM",
                       "scheduler": "normal"},
    # image_ming_image_01_design_t2i: ModelSamplingFlux -> BasicGuider -> SamplerCustomAdvanced, euler / simple, 12 steps
    "ming": {"template": "image_ming_image_01_design_t2i.json", "unet": "ming_image_0.2_design_int8_convrot.safetensors",
             "clip": ["ming_image_0.2_ling_mini_2.0_int8_convrot.safetensors"], "clip_type": "qwen_image",
             "vae": "ming_image_vae_bf16.safetensors", "steps": 12, "cfg": 1.0, "sampler": "euler", "scheduler": "simple"},
    # image_boogu_image_0_1_turbo_t2i: KSampler 4 steps, cfg 1, lcm / sgm_uniform, negative zeroed
    "boogu_turbo": {"template": "image_boogu_image_0_1_turbo_t2i.json", "unet": "boogu_image_turbo_fp8_scaled.safetensors",
                    "clip": ["qwen3vl_8b_fp8_scaled.safetensors"], "clip_type": "boogu", "vae": "ae.safetensors",
                    "steps": 4, "cfg": 1.0, "sampler": "lcm", "scheduler": "sgm_uniform"},
}

# eco id -> the recipe used when the plan names none (a fine-tune picked from Civitai, a local file)
ECO_RECIPES = {"moss_image": "moss_image", "flux3_klein": "flux3_klein", "lens": "lens", "mage_flow": "mage_flow",
               "hidream": "hidream_dev", "hidream_o1": "hidream_o1_dev", "ming": "ming", "boogu": "boogu_turbo"}


def recipe_for(eco_id: str, text: str) -> str:
    """The recipe for a Civitai version or a file of this family, from its version name / file name."""
    t = text.lower()
    if eco_id == "flux3_klein":
        return "flux3_klein_base" if "base" in t else "flux3_klein"
    if eco_id == "lens":
        return "lens_turbo" if "turbo" in t else "lens"
    if eco_id == "mage_flow":
        return "mage_flow_turbo" if "turbo" in t else "mage_flow"
    if eco_id == "hidream":
        return "hidream_fast" if "fast" in t else "hidream_full" if "full" in t else "hidream_dev"
    if eco_id == "hidream_o1":
        return "hidream_o1_dev" if "dev" in t else "hidream_o1"
    return ECO_RECIPES.get(eco_id, eco_id)


def _d(files: dict, eco_id: str) -> dict:
    r = files.get("recipe")
    return DEFAULTS[r] if r in DEFAULTS else DEFAULTS[ECO_RECIPES[eco_id]]


def _unet_name(files: dict, d: dict) -> str:
    u = files.get("unet") or d["unet"]
    return u[0] if isinstance(u, list) else u


def _clip(g: Graph, files: dict, d: dict) -> list:
    clips = files.get("clip") or d["clip"]
    return Graph.o(g.add("CLIPLoader", clip_name=clips[0], type=d["clip_type"], device="default"))


def _encode(g: Graph, clip: list, text: str, title: str) -> list:
    return Graph.o(g.add("CLIPTextEncode", title=title, text=text or "", clip=clip))


def _ks(g: Graph, form: dict, d: dict, model, pos, neg, latent) -> str:
    """KSampler with the template's sampler / scheduler (the form shows no sampler for these families)."""
    return g.add("KSampler", model=model, seed=_seed(form), steps=int(_num(form, "steps", d["steps"])),
                 cfg=float(_num(form, "cfg_scale", d["cfg"])), sampler_name=d["sampler"], scheduler=d["scheduler"],
                 positive=pos, negative=neg, latent_image=latent, denoise=1.0)


def _decode_save(g: Graph, samples, vae, form: dict, files: dict) -> Graph:
    dec = g.add("VAEDecode", samples=samples, vae=vae)
    save_node(g, Graph.o(dec), form, files)
    return g


def build_moss_image(form: dict, files: dict) -> Graph:
    d = _d(files, "moss_image")
    g = Graph()
    model = model_loras(g, Graph.o(g.add("UNETLoader", unet_name=_unet_name(files, d), weight_dtype="default")),
                        files.get("loras"))
    model = Graph.o(g.add("SkipLayerGuidanceDiTSimple", model=model, double_layers="", single_layers="22",
                          start_percent=0.0, end_percent=0.5))
    clip = _clip(g, files, d)
    pos = _encode(g, clip, form.get("prompt", ""), "Prompt")
    neg = _encode(g, clip, form.get("negative_prompt", ""), "Negative prompt")
    latent = Graph.o(g.add("EmptyFlux2LatentImage", width=int(form["width"]), height=int(form["height"]),
                           batch_size=_qty(form)))
    ks = _ks(g, form, d, model, pos, neg, latent)
    return _decode_save(g, Graph.o(ks), Graph.o(g.add("VAELoader", vae_name=files.get("vae") or d["vae"])), form, files)


def build_flux3_klein(form: dict, files: dict) -> Graph:
    d = _d(files, "flux3_klein")
    base = (files.get("recipe") or "") == "flux3_klein_base"
    g = Graph()
    model = model_loras(g, Graph.o(g.add("UNETLoader", unet_name=_unet_name(files, d), weight_dtype="default")),
                        files.get("loras"))
    clip = _clip(g, files, d)
    pos = _encode(g, clip, form.get("prompt", ""), "Prompt")
    neg = _encode(g, clip, form.get("negative_prompt", "") if base else "", "Negative prompt")
    latent = Graph.o(g.add("EmptyFlux2LatentImage", width=int(form["width"]), height=int(form["height"]),
                           batch_size=_qty(form)))
    ks = _ks(g, form, d, model, pos, neg, latent)
    return _decode_save(g, Graph.o(ks), Graph.o(g.add("VAELoader", vae_name=files.get("vae") or d["vae"])), form, files)


def build_lens(form: dict, files: dict) -> Graph:
    d = _d(files, "lens")
    g = Graph()
    w, h = int(form["width"]) // 8 * 8, int(form["height"]) // 8 * 8
    unet = model_loras(g, Graph.o(g.add("UNETLoader", unet_name=_unet_name(files, d), weight_dtype="default")),
                       files.get("loras"))
    sampling = Graph.o(g.add("ModelSamplingFlux", model=unet, max_shift=1.15, base_shift=0.5, width=w, height=h))
    model = Graph.o(g.add("CFGNorm", model=sampling, strength=1.0, pre_cfg=False))
    clip = _clip(g, files, d)
    pos = _encode(g, clip, form.get("prompt", ""), "Prompt")
    neg = _encode(g, clip, form.get("negative_prompt", ""), "Negative prompt")
    latent = g.add("EmptyLatentImage", width=w, height=h, batch_size=_qty(form))
    sched = g.add("BasicScheduler", model=sampling, scheduler=d["scheduler"],
                  steps=int(_num(form, "steps", d["steps"])), denoise=1.0)
    s = g.add("SamplerCustom", model=model, add_noise=True, noise_seed=_seed(form),
              cfg=float(_num(form, "cfg_scale", d["cfg"])), positive=pos, negative=neg,
              sampler=Graph.o(g.add("KSamplerSelect", sampler_name=d["sampler"])), sigmas=Graph.o(sched),
              latent_image=Graph.o(latent))
    return _decode_save(g, Graph.o(s), Graph.o(g.add("VAELoader", vae_name=files.get("vae") or d["vae"])), form, files)


def build_mage_flow(form: dict, files: dict) -> Graph:
    d = _d(files, "mage_flow")
    g = Graph()
    model = Graph.o(g.add("UNETLoader", unet_name=_unet_name(files, d), weight_dtype="default"))
    clip = _clip(g, files, d)
    vae = Graph.o(g.add("VAELoader", vae_name=files.get("vae") or d["vae"]))
    enc = g.add("TextEncodeMageFlowEdit", title="Prompt", clip=clip, vae=vae, prompt=form.get("prompt", ""),
                negative_prompt=form.get("negative_prompt", "") or "", width=int(form["width"]),
                height=int(form["height"]), batch_size=_qty(form))
    ks = _ks(g, form, d, model, Graph.o(enc, 0), Graph.o(enc, 1), Graph.o(enc, 2))
    return _decode_save(g, Graph.o(ks), vae, form, files)


def build_hidream(form: dict, files: dict) -> Graph:
    d = _d(files, "hidream")
    g = Graph()
    unet = model_loras(g, Graph.o(g.add("UNETLoader", unet_name=_unet_name(files, d), weight_dtype="default")),
                       files.get("loras"))
    model = Graph.o(g.add("ModelSamplingSD3", model=unet, shift=d["shift"]))
    c = files.get("clip") if len(files.get("clip") or []) == 4 else d["clip"]  # clip_l, clip_g, t5xxl, llama
    clip = Graph.o(g.add("QuadrupleCLIPLoader", clip_name1=c[0], clip_name2=c[1], clip_name3=c[2], clip_name4=c[3]))
    pos = _encode(g, clip, form.get("prompt", ""), "Prompt")
    neg = _encode(g, clip, form.get("negative_prompt", ""), "Negative prompt")
    latent = Graph.o(g.add("EmptySD3LatentImage", width=int(form["width"]), height=int(form["height"]),
                           batch_size=_qty(form)))
    ks = _ks(g, form, d, model, pos, neg, latent)
    return _decode_save(g, Graph.o(ks), Graph.o(g.add("VAELoader", vae_name=files.get("vae") or d["vae"])), form, files)


def build_hidream_o1(form: dict, files: dict) -> Graph:
    d = _d(files, "hidream_o1")
    dev = (files.get("recipe") or "hidream_o1_dev") == "hidream_o1_dev"
    g = Graph()
    ckpt = g.add("CheckpointLoaderSimple", ckpt_name=files.get("checkpoint") or _unet_name(files, {"unet": d["ckpt"]}))
    model = model_loras(g, Graph.o(ckpt, 0), files.get("loras"))
    scaled = Graph.o(g.add("ModelNoiseScale", model=model, noise_scale=d["noise_scale"]))
    sampling = scaled if dev else Graph.o(g.add(
        "HiDreamO1PatchSeamSmoothing", model=scaled, start_percent=0.8, end_percent=1.0, pattern="single_shift",
        passes="ramp_2_4", blend="median", strength=1.0))
    pos = _encode(g, Graph.o(ckpt, 1), form.get("prompt", ""), "Prompt")
    neg = _encode(g, Graph.o(ckpt, 1), form.get("negative_prompt", ""), "Negative prompt")
    latent = g.add("EmptyHiDreamO1LatentImage", width=int(form["width"]), height=int(form["height"]),
                   batch_size=_qty(form))
    sampler = (g.add("SamplerLCM", s_noise=1.0, s_noise_end=1.0, noise_clip_std=2.5) if dev
               else g.add("KSamplerSelect", sampler_name=d["sampler"]))
    sched = g.add("BasicScheduler", model=scaled, scheduler=d["scheduler"], steps=int(_num(form, "steps", d["steps"])),
                  denoise=1.0)
    s = g.add("SamplerCustom", model=sampling, add_noise=True, noise_seed=_seed(form),
              cfg=float(_num(form, "cfg_scale", d["cfg"])), positive=pos, negative=neg, sampler=Graph.o(sampler),
              sigmas=Graph.o(sched), latent_image=Graph.o(latent))
    return _decode_save(g, Graph.o(s), Graph.o(ckpt, 2), form, files)


def build_ming(form: dict, files: dict) -> Graph:
    d = _d(files, "ming")
    g = Graph()
    w, h = int(form["width"]), int(form["height"])
    unet = model_loras(g, Graph.o(g.add("UNETLoader", unet_name=_unet_name(files, d), weight_dtype="default")),
                       files.get("loras"))
    model = Graph.o(g.add("ModelSamplingFlux", model=unet, max_shift=1.15, base_shift=0.5, width=w, height=h))
    clip = _clip(g, files, d)
    cond = _encode(g, clip, form.get("prompt", ""), "Prompt")
    guider = g.add("BasicGuider", model=model, conditioning=cond)
    sched = g.add("BasicScheduler", model=model, scheduler=d["scheduler"], steps=int(_num(form, "steps", d["steps"])),
                  denoise=1.0)
    latent = g.add("EmptyLatentImage", width=w, height=h, batch_size=_qty(form))
    s = g.add("SamplerCustomAdvanced", noise=Graph.o(g.add("RandomNoise", noise_seed=_seed(form))),
              guider=Graph.o(guider), sampler=Graph.o(g.add("KSamplerSelect", sampler_name=d["sampler"])),
              sigmas=Graph.o(sched), latent_image=Graph.o(latent))
    return _decode_save(g, Graph.o(s), Graph.o(g.add("VAELoader", vae_name=files.get("vae") or d["vae"])), form, files)


def build_boogu(form: dict, files: dict) -> Graph:
    d = _d(files, "boogu")
    g = Graph()
    model = model_loras(g, Graph.o(g.add("UNETLoader", unet_name=_unet_name(files, d), weight_dtype="default")),
                        files.get("loras"))
    clip = _clip(g, files, d)
    pos = _encode(g, clip, form.get("prompt", ""), "Prompt")
    neg = Graph.o(g.add("ConditioningZeroOut", conditioning=pos))
    latent = Graph.o(g.add("EmptyLatentImage", width=int(form["width"]), height=int(form["height"]),
                           batch_size=_qty(form)))
    ks = _ks(g, form, d, model, pos, neg, latent)
    return _decode_save(g, Graph.o(ks), Graph.o(g.add("VAELoader", vae_name=files.get("vae") or d["vae"])), form, files)


BUILDERS = {"moss_image": build_moss_image, "flux3_klein": build_flux3_klein, "lens": build_lens,
            "mage_flow": build_mage_flow, "hidream": build_hidream, "hidream_o1": build_hidream_o1,
            "ming": build_ming, "boogu": build_boogu}
