"""Create type "Video" (session C): text to video and image to video, on this machine or on Civitai.

Local graphs rebuild ComfyUI's official templates in API format (see TEMPLATE_DEFAULTS; tests/test_create_video.py
checks the recipes against the installed templates):
- Wan 2.1 1.3B / 14B (text_to_video_wan, image_to_video_wan), Wan 2.2 TI2V 5B (video_wan2_2_5B_ti2v), Wan 2.2
  A14B (video_wan2_2_14B_t2v / _i2v, the non-Lightning path);
- LTX-Video 0.9 (ltxv_text_to_video / ltxv_image_to_video);
- LTX-2 19B dev and distilled, LTX-2.3 22B and LTX-2.5 22B (video_ltx2_*, video_ltx2_3_*, video_ltx2_5_*: the
  two-stage graphs with the audio latent and the 2x latent upsampler; the optional LLM prompt rewrite is left off);
- HunyuanVideo 1.0 (hunyuan_video_text_to_video) and 1.5 720p (video_hunyuan_video_1.5_720p_t2v / _i2v, without the
  optional 1080p super-resolution pass).
On Civitai: one `videoGen` step (engines wan, ltx2 / ltx2.3, hunyuan) built by `to_orchestration`, run by session D.
Civitai-only families (Kling 3, Veo 3, Seedance, Grok, Vidu, Happy-Horse, FLUX-3, MiniMax H3, Gemini Omni) live in
video_hosted.py: their own fields, no local recipe.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from ..samplers import to_comfy
from ..templates import Graph, image_ref, model_loras
from . import common as C
from . import video_hosted as H

WAN_NEG = ("色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，JPEG压缩残留，丑陋的，"
           "残缺的，多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，"
           "背景人很多，倒着走")
LTXV_NEG = ("low quality, worst quality, deformed, distorted, disfigured, motion smear, motion artifacts, fused fingers, "
            "bad anatomy, weird hand, ugly")
LTX2_NEG = "blurry, low quality, still frame, frames, watermark, overlay, titles, has blurbox, has subtitles"
LTX23_NEG = "pc game, console game, video game, cartoon, childish, ugly"
SAVE_PREFIX = "Civicomfy/video"

T2V, I2V, FLF, REF = H.T2V, H.I2V, H.FLF, H.REF
OPERATIONS = H.OPERATIONS

LTX_SIGMAS_FULL = "1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0"
LTX2_SIGMAS_STAGE2 = "0.909375, 0.725, 0.421875, 0.0"
LTX23_SIGMAS_STAGE2 = "0.85, 0.7250, 0.4219, 0.0"


def _sizes(*rows) -> List[dict]:
    return [{"value": f"{w}x{h}", "label": a, "sub": f"{w}×{h}", "width": w, "height": h} for a, w, h in rows]


def _fps(*vals) -> List[dict]:
    return [{"value": v, "label": f"{v} fps"} for v in vals]


def _eco(id_, label, recipe, **kw) -> dict:
    e = {"id": id_, "label": label, "recipe": recipe, "operations": [T2V], "negative": True, "loras": False,
         "steps": None, "cfg": None, "frames_rule": 4, "max_seconds": 10, "default_seconds": 5, "vram_gb": 12,
         "targets": {"local": True, "civitai": False}, "civitai": None, "audio": False, "group": "Open models"}
    e.update(kw)
    e["duration_range"] = {"min": 1, "max": e["max_seconds"], "step": 1}
    e["size_options"] = e.pop("sizes")
    e["fps_options"] = e.pop("fps")
    if not e["civitai"]:
        e["targets"] = dict(e["targets"], civitai=False)
        e.setdefault("civitai_why", f"Civitai doesn't offer {label}. Run it on this machine.")
    else:
        e["targets"] = dict(e["targets"], civitai=True)
    return e


ECOSYSTEMS: List[dict] = [
    _eco("wan22_5b", "Wan 2.2 5B", "wan", operations=[T2V, I2V], family="wan22_5b",
         main={T2V: "main:wan22_5b:wan2.2_ti2v_5B_fp16.safetensors", I2V: "main:wan22_5b:wan2.2_ti2v_5B_fp16.safetensors"},
         clip="umt5_xxl", vae="wan22_vae", latent="wan22", sizes=_sizes(("16:9", 1280, 704), ("9:16", 704, 1280),
                                                                         ("1:1", 960, 960)),
         fps=_fps(24), default_fps=24, steps=20, cfg=5.0, sampler="uni_pc", scheduler="simple", shift=8.0,
         default_negative=WAN_NEG, loras=True, vram_gb=12, max_seconds=5,
         civitai={"engine": "wan", "version": "v2.2-5b", "provider": "fal"},
         notes="One model for both text and image to video, 720p at 24 fps."),
    _eco("wan22_a14b", "Wan 2.2 14B", "wan_a14b", operations=[T2V, I2V], family="wan22_a14b",
         main={T2V: ["main:wan22_a14b:wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors",
                     "main:wan22_a14b:wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors"],
               I2V: ["main:wan22_a14b:wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors",
                     "main:wan22_a14b:wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors"]},
         clip="umt5_xxl", vae="wan21_vae", sizes=_sizes(("1:1", 640, 640), ("16:9", 832, 480), ("9:16", 480, 832),
                                                         ("720p", 1280, 720)),
         fps=_fps(16), default_fps=16, steps=20, cfg=3.5, sampler="euler", scheduler="simple", shift=5.0,
         default_negative=WAN_NEG, loras=True, vram_gb=24, max_seconds=5,
         civitai={"engine": "wan", "version": "v2.2", "provider": "comfy"},
         notes="High- and low-noise experts (two 14B models, about 14 GB each)."),
    _eco("wan21_1_3b", "Wan 2.1 1.3B", "wan", family="wan21",
         main={T2V: "main:wan21:wan2.1_t2v_1.3B_fp16.safetensors"}, clip="umt5_xxl", vae="wan21_vae", latent="hunyuan",
         sizes=_sizes(("16:9", 832, 480), ("9:16", 480, 832), ("1:1", 624, 624)), fps=_fps(16), default_fps=16,
         default_seconds=2, steps=30, cfg=6.0, sampler="uni_pc", scheduler="simple", shift=8.0, default_negative=WAN_NEG,
         loras=True, vram_gb=6, max_seconds=5, civitai={"engine": "wan", "version": "v2.1", "provider": "civitai"},
         notes="Small and quick: text to video at 480p."),
    _eco("wan21_14b", "Wan 2.1 14B", "wan", operations=[T2V, I2V], family="wan21",
         main={T2V: "main:wan21:wan2.1_t2v_14B_fp8_scaled.safetensors",
               I2V: "main:wan21:wan2.1_i2v_480p_14B_fp16.safetensors"},
         clip="umt5_xxl", vae="wan21_vae", clip_vision={I2V: "clip_vision_h"}, latent="hunyuan",
         sizes=_sizes(("16:9", 832, 480), ("9:16", 480, 832), ("1:1", 512, 512)), fps=_fps(16), default_fps=16,
         default_seconds=2, steps=30, steps_i2v=20, cfg=6.0, sampler="uni_pc", scheduler="simple", shift=8.0,
         default_negative=WAN_NEG, loras=True, vram_gb=18, max_seconds=5,
         civitai={"engine": "wan", "version": "v2.1", "provider": "civitai"}),
    _eco("ltx23", "LTX-2.3 22B", "ltx2", operations=[T2V, I2V], family="ltx23",
         main={T2V: "main:ltx23:ltx-2.3-22b-dev-fp8.safetensors", I2V: "main:ltx23:ltx-2.3-22b-dev-fp8.safetensors"},
         text_encoder="gemma3_12b", upscaler="ltx23_spatial_upscaler", distilled_lora=("ltx23_distilled_lora", 0.5),
         sizes=_sizes(("16:9", 1280, 720), ("9:16", 720, 1280), ("1:1", 1024, 1024)), fps=_fps(25, 24, 30),
         default_fps=25, frames_rule=0, default_seconds=5, max_seconds=20, default_negative=LTX23_NEG, loras=True,
         audio=True, vram_gb=24, steps=20, ltx={"version": "2.3", "stage1_sigmas": LTX_SIGMAS_FULL,
                                      "stage2_sigmas": LTX23_SIGMAS_STAGE2, "sampler1": "euler", "sampler2": "euler",
                                      "cfg1": 1.0, "cfg2": 1.0, "inplace1": 0.7, "inplace2": 1.0, "crop": True,
                                      "decode": (768, 64, 4096, 4), "preprocess": 18, "half_method": None},
         enhancer={"lora": "gemma3_abliterated_lora", "max_length": 2048, "repetition_penalty": 1.05},
         civitai={"engine": "ltx2.3", "model": "22b-dev"},
         notes="Video with a soundtrack. Two passes: half size, then a 2× latent upscale. Steps apply on Civitai; "
               "here the template's fixed schedule runs."),
    _eco("ltx23_distilled", "LTX-2.3 22B distilled", "ltx2", operations=[T2V, I2V], family="ltx23",
         main={T2V: "main:ltx23:ltx-2.3-22b-distilled-fp8.safetensors",
               I2V: "main:ltx23:ltx-2.3-22b-distilled-fp8.safetensors"},
         text_encoder="gemma3_12b", upscaler="ltx23_spatial_upscaler",
         sizes=_sizes(("16:9", 1280, 720), ("9:16", 720, 1280), ("1:1", 1024, 1024)), fps=_fps(24, 25, 30),
         default_fps=24, frames_rule=0, default_seconds=3, max_seconds=20, default_negative=LTX23_NEG, loras=True,
         audio=True, vram_gb=24, steps=8, ltx={"version": "2.3", "stage1_sigmas": LTX_SIGMAS_FULL,
                                               "stage2_sigmas": LTX23_SIGMAS_STAGE2, "sampler1": "euler",
                                               "sampler2": "euler", "cfg1": 1.0, "cfg2": 1.0, "inplace1": 0.7,
                                               "inplace2": 1.0, "crop": True, "decode": (768, 64, 4096, 4),
                                               "preprocess": 18, "half_method": None},
         enhancer={"lora": "gemma3_abliterated_lora", "max_length": 2048, "repetition_penalty": 1.05},
         civitai={"engine": "ltx2.3", "model": "22b-distilled"},
         notes="The fast LTX-2.3: the cheapest video on Civitai. Here: the 2.3 two-pass graph with the distilled "
               "checkpoint and no extra LoRA (there's no official template for it)."),
    _eco("ltx2", "LTX-2 19B", "ltx2", operations=[T2V, I2V], family="ltx2",
         main={T2V: "main:ltx2:ltx-2-19b-dev-fp8.safetensors", I2V: "main:ltx2:ltx-2-19b-dev-fp8.safetensors"},
         text_encoder="gemma3_12b", upscaler="ltx2_spatial_upscaler", distilled_lora=("ltx2_distilled_lora", 1.0),
         sizes=_sizes(("16:9", 1280, 720), ("9:16", 720, 1280), ("1:1", 1024, 1024)), fps=_fps(24, 25),
         default_fps=24, frames_rule=0, max_seconds=5, default_negative=LTX2_NEG, loras=True, audio=True, steps=20,
         cfg=4.0, vram_gb=24, ltx={"version": "2", "stage2_sigmas": LTX2_SIGMAS_STAGE2, "sampler1": "euler_ancestral",
                                   "sampler2": "euler_ancestral", "sampler1_i2v": "euler",
                                   "sampler2_i2v": "gradient_estimation", "cfg2": 1.0, "inplace1": 1.0,
                                   "inplace2": 1.0, "crop": True, "decode": (512, 64, 4096, 8), "preprocess": 33,
                                   "half_method": "lanczos"},
         civitai={"engine": "ltx2", "model": "19b-dev"}),
    _eco("ltx2_distilled", "LTX-2 19B distilled", "ltx2", family="ltx2",
         main={T2V: "main:ltx2:ltx-2-19b-distilled.safetensors"}, text_encoder="gemma3_12b",
         upscaler="ltx2_spatial_upscaler", sizes=_sizes(("16:9", 1280, 720), ("9:16", 720, 1280), ("1:1", 1024, 1024)),
         fps=_fps(24, 25), default_fps=24, frames_rule=0, max_seconds=5, negative=False, loras=True, audio=True,
         vram_gb=24, steps=8, ltx={"version": "2-distilled", "stage1_sigmas": LTX_SIGMAS_FULL, "stage2_sigmas": LTX2_SIGMAS_STAGE2,
                          "sampler1": "euler_ancestral", "sampler2": "euler_ancestral", "cfg1": 1.0, "cfg2": 1.0,
                          "crop": False, "decode": (512, 64, 4096, 8), "half_method": "nearest-exact",
                          "stage2_seed": 420},
         civitai={"engine": "ltx2", "model": "19b-distilled"}, notes="Fast: 8 + 3 steps, no negative prompt."),
    _eco("ltx25", "LTX-2.5 22B", "ltx2", operations=[T2V, I2V], family="ltx25",
         main={T2V: "main:ltx25:ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors",
               I2V: "main:ltx25:ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors"},
         text_encoder="gemma4_12b_ltx25", video_vae="ltx25_video_vae", audio_vae="ltx25_audio_vae",
         upscaler="ltx25_spatial_upscaler", sizes=_sizes(("16:9", 1280, 720), ("9:16", 720, 1280), ("1:1", 1024, 1024)),
         fps=_fps(24, 25), default_fps=24, frames_rule=0, default_negative=LTX23_NEG, audio=True, vram_gb=24,
         ltx={"version": "2.5", "stage1_sigmas": LTX_SIGMAS_FULL, "stage2_sigmas": LTX23_SIGMAS_STAGE2,
              "sampler1": "euler_ancestral", "sampler2": "euler_ancestral", "cfg1": 1.0, "cfg2": 1.0, "dual_cfg": True,
              "inplace1": 0.7, "inplace2": 1.0, "crop": False, "decode": (512, 64, 64, 16), "preprocess": 18,
              "half_method": None},
         enhancer={"clip": "gemma4_e2b", "max_length": 600, "repetition_penalty": 1.15}),
    _eco("ltxv", "LTX-Video 0.9", "ltxv", operations=[T2V, I2V], family="ltxv",
         main={T2V: "main:ltxv:ltx-video-2b-v0.9.safetensors", I2V: "main:ltxv:ltx-video-2b-v0.9.5.safetensors"},
         text_encoder="t5xxl", sizes=_sizes(("3:2", 768, 512), ("2:3", 512, 768), ("16:9", 768, 432)), fps=_fps(24, 25),
         default_fps=24, frames_rule=8, default_seconds=4, steps=30, cfg=3.0, default_negative=LTXV_NEG, vram_gb=8,
         notes="Light and quick."),
    _eco("hunyuan_video15", "HunyuanVideo 1.5", "hunyuan15", operations=[T2V, I2V], family="hunyuan_video15",
         main={T2V: "main:hunyuan_video15:hunyuanvideo1.5_720p_t2v_fp16.safetensors",
               I2V: "main:hunyuan_video15:hunyuanvideo1.5_720p_i2v_fp16.safetensors"},
         clips=["qwen25_vl_7b", "byt5_glyph"], vae="hunyuan_video15_vae", clip_vision={I2V: "sigclip_384"},
         sizes=_sizes(("16:9", 1280, 720), ("9:16", 720, 1280), ("16:9 small", 848, 480)), fps=_fps(24), default_fps=24,
         steps=20, cfg=6.0, shift=7.0, default_negative="", vram_gb=20,
         super_resolution={"unet": "hyv15_sr", "upsampler": "hyv15_latent_upsampler", "steps": 8, "split": 4,
                           "shift": 2.0, "noise_augmentation": 0.7, "scale": 1.5}),
    _eco("hunyuan_video", "HunyuanVideo 1.0", "hunyuan", family="hunyuan_video",
         main={T2V: "main:hunyuan_video:hunyuan_video_t2v_720p_bf16.safetensors"}, clips=["clip_l", "llava_llama3"],
         vae="hunyuan_video_vae", sizes=_sizes(("16:9", 848, 480), ("9:16", 480, 848), ("720p", 1280, 720)),
         fps=_fps(24), default_fps=24, default_seconds=3, steps=20, cfg=6.0, shift=7.0, negative=False, loras=True,
         vram_gb=24, civitai={"engine": "hunyuan"}),
    # MiniMax H3's open weights (video_minimax_h3_t2v / _i2v): video and sound from one model. The hosted MiniMax H3
    # (2K, Civitai) is a separate entry in video_hosted.py.
    _eco("minimax_h3_local", "MiniMax H3 (local)", "minimax_h3", operations=[T2V, I2V, FLF], family="minimax_h3",
         main={T2V: "main:minimax_h3:minimax_h3_fl2va_pruned_int8_convrot.safetensors"},
         text_encoder="qwen3vl_32b_h3", video_vae="minimax_h3_video_vae", audio_vae="minimax_h3_audio_vae",
         sizes=_sizes(("16:9", 864, 480), ("9:16", 480, 864), ("1:1", 640, 640)), fps=_fps(24), default_fps=24,
         frames_grid=(17, 5), max_seconds=15, default_seconds=5, steps=20, negative=False, loras=True, audio=True,
         vram_gb=32, notes="Video with sound from one model. Heavy: a 32B text encoder and a 20 GB video model."),
]
ECOSYSTEMS += H.HOSTED
for _e in ECOSYSTEMS:  # (both targets, local only, Civitai only): see Create's model card
    _n = {"wan22_a14b": ("High- and low-noise experts.", "Two 14B models, about 14 GB each.", ""),
          "ltx23": ("Video with a soundtrack.", "Two passes: half size, then a 2× latent upscale. The template's "
                    "fixed schedule runs, so Steps don't apply here.", ""),
          "ltx23_distilled": ("The fast LTX-2.3.", "The 2.3 two-pass graph with the distilled checkpoint and no extra "
                              "LoRA (there's no official template for it).", "The cheapest video on Civitai."),
          "minimax_h3_local": ("Video with sound from one model.", "Heavy: a 32B text encoder and a 20 GB video model.",
                               "")}.get(_e["id"])
    if _n:
        _e["notes"], _e["notes_local"], _e["notes_civitai"] = _n
_BY_ID = {e["id"]: e for e in ECOSYSTEMS}
_LOCAL_IDS = [e["id"] for e in ECOSYSTEMS if not e.get("hosted")]
_HOSTED_IDS = [e["id"] for e in ECOSYSTEMS if e.get("hosted")]
_RES_IDS = [e["id"] for e in H.HOSTED if e["resolution_options"]]
_ASPECT_IDS = [e["id"] for e in H.HOSTED if e["aspect_options"]]
_TIER_IDS = [e["id"] for e in H.HOSTED if e["tier_options"]]
_VERSION_IDS = [e["id"] for e in H.HOSTED if e["version_options"]]
_SEED_IDS = _LOCAL_IDS + [e["id"] for e in H.HOSTED if e["seed"]]
_NEG_IDS = [e["id"] for e in ECOSYSTEMS if e["negative"]]
_LORA_IDS = [e["id"] for e in ECOSYSTEMS if e["loras"]]
_STEPS_IDS = [e["id"] for e in ECOSYSTEMS if e.get("steps")]
_CFG_IDS = [e["id"] for e in ECOSYSTEMS if e.get("cfg")]
_AUDIO_IDS = [e["id"] for e in ECOSYSTEMS if e["audio"]]
_ENHANCE_IDS = [e["id"] for e in ECOSYSTEMS if e.get("enhancer")]
_SR_IDS = [e["id"] for e in ECOSYSTEMS if e.get("super_resolution")]

MODE = {
    "id": "video", "label": "Video", "icon": "play", "order": 10,
    "operations": OPERATIONS,
    "ecosystems": ECOSYSTEMS,
    "output_kinds": ["video"],
    "form_fields": [
        {"key": "ecosystem", "kind": "ecosystem", "label": "Model"},
        {"key": "version", "kind": "select", "label": "Version", "options_from": "ecosystem.version_options",
         "show_if": {"ecosystem": _VERSION_IDS}},
        {"key": "operation", "kind": "operation", "label": "Operation"},
        {"key": "image", "kind": "image", "label": "Start image", "show_if": {"operation": [I2V, FLF], "ecosystem": _LOCAL_IDS},
         "hint": "The first frame. The size follows the resolution below."},
        {"key": "image", "kind": "image", "label": "Start image (first frame)",
         "show_if": {"operation": [I2V, FLF], "ecosystem": _HOSTED_IDS}},
        {"key": "end_image", "kind": "image", "label": "Last frame", "show_if": {"operation": FLF}},
        {"key": "reference_images", "kind": "images", "label": "Reference images", "show_if": {"operation": REF},
         "max_from": "ecosystem.max_reference_images",
         "hint": "Characters, objects or styles to keep. Cite them in the prompt as the model's note says."},
        {"key": "prompt", "kind": "prompt", "label": "Prompt", "placeholder": "What happens, and how the camera moves"},
        {"key": "negative_prompt", "kind": "textarea", "label": "Negative prompt", "show_if": {"ecosystem": _NEG_IDS}},
        {"key": "size", "kind": "segmented", "label": "Resolution", "options_from": "ecosystem.size_options",
         "show_if": {"ecosystem": _LOCAL_IDS}},
        {"key": "tier", "kind": "segmented", "label": "Tier", "options_from": "ecosystem.tier_options",
         "show_if": {"ecosystem": _TIER_IDS, "version": "ecosystem.tier_versions"}},
        {"key": "resolution", "kind": "segmented", "label": "Resolution", "options_from": "ecosystem.resolution_options",
         "show_if": {"ecosystem": _RES_IDS, "tier": "ecosystem.resolution_tiers"}},
        {"key": "aspect_ratio", "kind": "segmented", "label": "Aspect ratio", "options_from": "ecosystem.aspect_options",
         "show_if": {"ecosystem": _ASPECT_IDS, "operation": "ecosystem.aspect_ops"}},
        {"key": "duration", "kind": "slider", "label": "Length", "unit": "seconds", "min": 1, "max": 10, "step": 1,
         "range_from": "ecosystem.duration_range", "show_if": {"version": "ecosystem.duration_versions"}},
        {"key": "fps", "kind": "select", "label": "Frame rate", "options_from": "ecosystem.fps_options",
         "show_if": {"ecosystem": _LOCAL_IDS}},
        {"key": "generate_audio", "kind": "checkbox", "label": "Generate a soundtrack",
         "show_if": {"ecosystem": _AUDIO_IDS, "operation": "ecosystem.audio_ops"}},
        {"key": "resources", "kind": "loras", "label": "LoRAs", "max": 4, "show_if": {"ecosystem": _LORA_IDS}},
        {"key": "enhance_prompt", "kind": "checkbox", "label": "Rewrite my prompt first (LLM)", "advanced": True,
         "show_if": {"ecosystem": _ENHANCE_IDS},
         "hint": "The official template's optional step: a Gemma model rewrites the prompt into a detailed scene.",
         "hint_on": "Costs time and memory: the Gemma model runs before the video, and LTX-2.3 also downloads a 0.6 GB "
                    "LoRA (LTX-2.5: a 5 GB Gemma 4 E2B). Runs here only."},
        {"key": "super_resolution", "kind": "checkbox", "label": "1080p pass", "advanced": True,
         "show_if": {"ecosystem": _SR_IDS},
         "hint": "The template's optional second pass: upscales to 1080p with HunyuanVideo 1.5's super-resolution model.",
         "hint_on": "Costs a lot more: downloads the 1080p super-resolution model (about 16.7 GB) and its latent "
                    "upsampler, and adds 8 more steps at 1080p. You get both the 720p and the 1080p video."},
        {"key": "steps", "kind": "slider", "label": "Steps", "min": 1, "max": 60, "step": 1, "advanced": True,
         "show_if": {"ecosystem": _STEPS_IDS}},
        {"key": "cfg_scale", "kind": "slider", "label": "CFG scale", "min": 1, "max": 15, "step": 0.5, "advanced": True,
         "show_if": {"ecosystem": _CFG_IDS}},
        {"key": "seed", "kind": "seed", "label": "Seed", "advanced": True,
         "show_if": {"ecosystem": _SEED_IDS, "version": "ecosystem.seed_versions"}},
    ],
}

# What each recipe mirrors in the official templates (checked by tests/test_create_video.py).
TEMPLATE_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "wan21_1_3b/t2v": {"template": "text_to_video_wan.json", "unet": ["wan2.1_t2v_1.3B_fp16.safetensors"],
                       "clip": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "vae": "wan_2.1_vae.safetensors", "shift": 8.0,
                       "steps": 30, "cfg": 6.0, "sampler": "uni_pc", "scheduler": "simple", "size": (832, 480, 33),
                       "fps": 16},
    "wan21_14b/i2v": {"template": "image_to_video_wan.json", "unet": ["wan2.1_i2v_480p_14B_fp16.safetensors"],
                      "clip": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "vae": "wan_2.1_vae.safetensors", "shift": 8.0,
                      "steps": 20, "cfg": 6.0, "sampler": "uni_pc", "scheduler": "simple", "size": (512, 512, 33),
                      "fps": 16, "clip_vision": "clip_vision_h.safetensors"},
    "wan22_5b/t2v": {"template": "video_wan2_2_5B_ti2v.json", "unet": ["wan2.2_ti2v_5B_fp16.safetensors"],
                     "clip": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "vae": "wan2.2_vae.safetensors", "shift": 8.0,
                     "steps": 20, "cfg": 5.0, "sampler": "uni_pc", "scheduler": "simple", "size": (1280, 704, 121),
                     "fps": 24},
    "wan22_a14b/t2v": {"template": "video_wan2_2_14B_t2v.json",
                       "unet": ["wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors",
                                "wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors"],
                       "clip": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "vae": "wan_2.1_vae.safetensors", "shift": 5.0,
                       "steps": 20, "cfg": 3.5, "sampler": "euler", "scheduler": "simple", "fps": 16},
    "wan22_a14b/i2v": {"template": "video_wan2_2_14B_i2v.json",
                       "unet": ["wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors",
                                "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors"],
                       "clip": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "vae": "wan_2.1_vae.safetensors", "shift": 5.0,
                       "steps": 20, "cfg": 3.5, "sampler": "euler", "scheduler": "simple", "fps": 16},
    "ltxv/t2v": {"template": "ltxv_text_to_video.json", "ckpt": "ltx-video-2b-v0.9.safetensors",
                 "clip": "t5xxl_fp16.safetensors", "steps": 30, "cfg": 3.0, "size": (768, 512, 97), "fps": 24},
    "ltxv/i2v": {"template": "ltxv_image_to_video.json", "ckpt": "ltx-video-2b-v0.9.5.safetensors",
                 "clip": "t5xxl_fp16.safetensors", "steps": 30, "cfg": 3.0, "size": (768, 512, 97), "fps": 24},
    "ltx2/t2v": {"template": "video_ltx2_t2v.json", "ckpt": "ltx-2-19b-dev-fp8.safetensors",
                 "clip": "gemma_3_12B_it_fp4_mixed.safetensors", "upscaler": "ltx-2-spatial-upscaler-x2-1.0.safetensors",
                 "lora": "ltx-2-19b-distilled-lora-384.safetensors", "sigmas": [LTX2_SIGMAS_STAGE2]},
    "ltx2_distilled/t2v": {"template": "video_ltx2_t2v_distilled.json", "ckpt": "ltx-2-19b-distilled.safetensors",
                           "clip": "gemma_3_12B_it_fp4_mixed.safetensors",
                           "upscaler": "ltx-2-spatial-upscaler-x2-1.0.safetensors",
                           "sigmas": [LTX_SIGMAS_FULL.replace("1.0,", "1.,"), LTX2_SIGMAS_STAGE2]},
    "ltx23/t2v": {"template": "video_ltx2_3_t2v.json", "ckpt": "ltx-2.3-22b-dev-fp8.safetensors",
                  "clip": "gemma_3_12B_it_fp4_mixed.safetensors",
                  "upscaler": "ltx-2.3-spatial-upscaler-x2-1.1.safetensors",
                  "lora": "ltx_2.3_22b_distilled_1.1_lora_dynamic_fro09_avg_rank_111_bf16.safetensors",
                  "sigmas": [LTX_SIGMAS_FULL, LTX23_SIGMAS_STAGE2]},
    "ltx25/t2v": {"template": "video_ltx2_5_t2v.json",
                  "unet": ["ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors"],
                  "clip": "gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors",
                  "vae": "ltx-2.5-video-vae-bf16.safetensors",
                  "upscaler": "ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors",
                  "sigmas": [LTX_SIGMAS_FULL, LTX23_SIGMAS_STAGE2]},
    "hunyuan_video/t2v": {"template": "hunyuan_video_text_to_video.json",
                          "unet": ["hunyuan_video_t2v_720p_bf16.safetensors"], "clip": "llava_llama3_fp8_scaled.safetensors",
                          "vae": "hunyuan_video_vae_bf16.safetensors", "shift": 7.0, "steps": 20, "guidance": 6.0,
                          "size": (848, 480, 73), "fps": 24},
    "hunyuan_video15/t2v": {"template": "video_hunyuan_video_1.5_720p_t2v.json",
                            "unet": ["hunyuanvideo1.5_720p_t2v_fp16.safetensors"],
                            "clip": "qwen_2.5_vl_7b_fp8_scaled.safetensors", "vae": "hunyuanvideo15_vae_fp16.safetensors",
                            "shift": 7.0, "steps": 20, "cfg": 6.0, "size": (1280, 720, 121), "fps": 24},
    "minimax_h3_local/t2v": {"template": "video_minimax_h3_t2v.json",
                             "unet": ["minimax_h3_fl2va_pruned_int8_convrot.safetensors"],
                             "clip": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
                             "vae": "minimax_h3_video_vae_int8_convrot.safetensors", "fps": 24},
    "hunyuan_video15/i2v": {"template": "video_hunyuan_video_1.5_720p_i2v.json",
                            "unet": ["hunyuanvideo1.5_720p_i2v_fp16.safetensors"],
                            "clip": "qwen_2.5_vl_7b_fp8_scaled.safetensors", "vae": "hunyuanvideo15_vae_fp16.safetensors",
                            "shift": 7.0, "steps": 20, "cfg": 6.0, "size": (1280, 720, 121), "fps": 24,
                            "clip_vision": "sigclip_vision_patch14_384.safetensors"},
}


# ------------------------------------------------------------------------------------------------
# form
# ------------------------------------------------------------------------------------------------
def ecosystem(eco_id: Optional[str]) -> dict:
    return _BY_ID.get(str(eco_id or "")) or ECOSYSTEMS[0]


def frames_for(eco: dict, seconds: float, fps: int) -> int:
    """Frame count for a length: seconds × fps + 1, snapped to 4k+1 for Wan / Hunyuan and 8k+1 for LTX-Video 0.9
    (LTX-2.x takes seconds × fps + 1, like its templates)."""
    grid = eco.get("frames_grid")
    if grid:  # MiniMax H3: max(5, seconds × fps) snapped up to the 17k+5 grid, like its template
        step, off = grid
        n = max(off, int(round(float(seconds) * int(fps))))
        return n + (off - n % step) % step
    n = int(round(float(seconds) * int(fps))) + 1
    rule = int(eco.get("frames_rule") or 0)
    if rule:
        n = max(rule + 1, ((n - 1 + rule // 2) // rule) * rule + 1)
    return n


def default_form(ecosystem_id=None) -> dict:
    e = ecosystem(ecosystem_id)
    if e.get("hosted"):
        return {"type": "video", "ecosystem": e["id"], "prompt": "", "negative_prompt": "", "image": None,
                "images": [], "steps": None, "cfg_scale": None, "seed": None, "resources": [],
                "enhance_prompt": False, "super_resolution": False, "quantity": 1, "priority": "low",
                "save_to_output": True, **H.defaults(e)}
    s = e["size_options"][0]
    return {"version": None, "tier": None, "resolution": None, "aspect_ratio": None, "end_image": None,
            "reference_images": [], "type": "video", "ecosystem": e["id"], "operation": T2V, "prompt": "",
            "negative_prompt": e.get("default_negative", "") if e["negative"] else "",
            "image": None, "images": [], "size": s["value"], "width": s["width"], "height": s["height"],
            "duration": e["default_seconds"], "fps": e["default_fps"],
            "frames": frames_for(e, e["default_seconds"], e["default_fps"]),
            "steps": e.get("steps"), "cfg_scale": e.get("cfg"), "seed": None, "resources": [],
            "generate_audio": bool(e["audio"]), "enhance_prompt": False, "super_resolution": False,
            "quantity": 1, "priority": "low", "save_to_output": True}


def normalize(raw: dict, target: str = "local") -> Tuple[dict, List[dict]]:
    e = ecosystem(raw.get("ecosystem"))
    form = default_form(e["id"])
    if e.get("hosted"):
        problems = H.normalize(e, form, raw, target)
        pr = raw.get("priority")
        form["priority"] = pr if pr in ("low", "normal", "high") else "low"
        return form, problems
    problems: List[dict] = []
    op = raw.get("operation") if raw.get("operation") in (T2V, I2V, FLF) else T2V
    if op not in e["operations"]:
        problems.append(C.problem("operation", f"{e['label']} does only text to video."))
        op = T2V
    form["operation"] = op
    form["prompt"] = str(raw.get("prompt") or "")[:10000]
    if not form["prompt"].strip():
        problems.append(C.problem("prompt", "Describe the video."))
    if e["negative"]:
        neg = raw.get("negative_prompt")
        form["negative_prompt"] = str(neg if neg is not None else form["negative_prompt"])[:10000]
    else:
        form["negative_prompt"] = ""
    if op in (I2V, FLF):
        img = C.image(raw.get("image")) or C.image((raw.get("images") or [None])[0])
        if not img:
            problems.append(C.problem("image", "Add a start image: from the canvas, the output folder or an upload."))
        form["image"], form["images"] = img, ([img] if img else [])
    if op == FLF:
        form["end_image"] = C.image(raw.get("end_image"))
        if not form["end_image"]:
            problems.append(C.problem("end_image", "Add the last frame."))
    size = next((s for s in e["size_options"] if s["value"] == raw.get("size")), None)
    if size is None and raw.get("width") and raw.get("height"):
        size = next((s for s in e["size_options"] if s["width"] == raw.get("width") and s["height"] == raw.get("height")),
                    None)
    size = size or e["size_options"][0]
    form.update(size=size["value"], width=size["width"], height=size["height"])
    fps_vals = [f["value"] for f in e["fps_options"]]
    form["fps"] = raw.get("fps") if raw.get("fps") in fps_vals else e["default_fps"]
    form["duration"] = int(C.clamp(raw.get("duration", e["default_seconds"]), 1, e["max_seconds"], e["default_seconds"]))
    if target == "civitai" and (e.get("civitai") or {}).get("engine") in ("ltx2", "ltx2.3"):
        # Civitai's documented ranges: 24 or 30 fps; LTX-2.3 3–20 s, LTX-2 3 or 5 s.
        if form["fps"] not in (24, 30):
            form["fps"] = 24
        if e["civitai"]["engine"] == "ltx2.3":
            form["duration"] = max(3, min(20, form["duration"]))
        else:
            form["duration"] = 3 if form["duration"] <= 4 else 5
    form["frames"] = frames_for(e, form["duration"], form["fps"])
    if e.get("steps"):
        default_steps = e.get("steps_i2v") if op == I2V and e.get("steps_i2v") else e["steps"]
        lo = 8 if target == "civitai" and (e.get("civitai") or {}).get("engine") in ("ltx2", "ltx2.3") else 1
        form["steps"] = int(C.clamp(raw.get("steps", default_steps), lo, 60 if lo == 1 else 50, default_steps))
    else:
        form["steps"] = None
    if e.get("cfg"):
        form["cfg_scale"] = round(C.clamp(raw.get("cfg_scale", e["cfg"]), 1, 15, e["cfg"]), 2)
    else:
        form["cfg_scale"] = None
    form["seed"] = C.seed_value(raw.get("seed"))
    if e["loras"]:
        res = [r for r in (C.resource(x, ["lora"]) for x in (raw.get("resources") or [])) if r][:4]
        form["resources"] = res
    form["generate_audio"] = bool(raw.get("generate_audio", e["audio"])) if e["audio"] else False
    form["enhance_prompt"] = bool(raw.get("enhance_prompt")) if e.get("enhancer") and target != "civitai" else False
    form["super_resolution"] = bool(raw.get("super_resolution")) if e.get("super_resolution") else False
    pr = raw.get("priority")
    form["priority"] = pr if pr in ("low", "normal", "high") else "low"
    return form, problems


def target_support(form: dict) -> dict:
    e = ecosystem(form.get("ecosystem"))
    if e.get("hosted"):
        return H.target_support(e, form)
    local = (True, None)
    if not e["civitai"]:
        civ = (False, e.get("civitai_why"))
    elif form.get("operation") == I2V and e["civitai"].get("engine") == "hunyuan":
        civ = (False, "Civitai's HunyuanVideo does text to video only. Run it here.")
    elif any(r.get("source") == "local" for r in form.get("resources") or []):
        civ = (False, "A LoRA from this machine isn't on Civitai. Run it here.")
    else:
        civ = (True, None)
    return {"local": local, "civitai": civ}


def output_kinds(form: dict) -> List[str]:
    return ["video"]


# ------------------------------------------------------------------------------------------------
# files
# ------------------------------------------------------------------------------------------------
async def resolve_files(form: dict, env) -> Dict[str, Any]:
    e = ecosystem(form.get("ecosystem"))
    if e.get("hosted"):
        return {"files": [], "plan": {}, "blockers": [{"code": "mode", "message": e["local_why"]}]}
    op = form.get("operation") or T2V
    files: List[dict] = []
    plan: Dict[str, Any] = {"recipe": e["recipe"]}

    def add(entry: dict) -> dict:
        if not any(f.get("filename") == entry.get("filename") and f.get("folder") == entry.get("folder") for f in files):
            files.append(entry)
        return entry

    mains = e["main"].get(op) or e["main"][T2V]
    mains = mains if isinstance(mains, list) else [mains]
    loaded = [add(C.catalog_file(env, vid, role="checkpoint" if e["recipe"] in ("ltxv",) or vid.startswith(("main:ltx2:", "main:ltx23:")) else "diffusion_model")) for vid in mains]
    names = [x.get("load_name") for x in loaded]
    if e["recipe"] in ("ltxv",) or e["family"] in ("ltx2", "ltx23"):
        plan["ckpt"] = names[0]
    else:
        plan["unet"] = names if len(names) > 1 else names[0]
    if e.get("clip"):
        plan["clip"] = [add(C.component_file(env, e["clip"], role="text_encoder")).get("load_name")]
    if e.get("clips"):
        plan["clip"] = [add(C.component_file(env, k, role="text_encoder")).get("load_name") for k in e["clips"]]
    if e.get("text_encoder"):
        plan["text_encoder"] = add(C.component_file(env, e["text_encoder"], role="text_encoder")).get("load_name")
    if e.get("vae"):
        plan["vae"] = add(C.component_file(env, e["vae"], role="vae")).get("load_name")
    if e.get("video_vae"):
        plan["vae"] = add(C.component_file(env, e["video_vae"], role="vae")).get("load_name")
    if e.get("audio_vae"):
        plan["audio_vae"] = add(C.component_file(env, e["audio_vae"], role="vae")).get("load_name")
    cv = (e.get("clip_vision") or {}).get(op)
    if cv:
        plan["clip_vision"] = add(C.component_file(env, cv, role="clip_vision")).get("load_name")
    if e.get("upscaler"):
        plan["upscaler"] = add(C.component_file(env, e["upscaler"], role="latent_upscaler")).get("load_name")
    if e.get("distilled_lora"):
        key, strength = e["distilled_lora"]
        plan["distilled_lora"] = {"name": add(C.component_file(env, key, role="lora")).get("load_name"),
                                  "strength": strength}
    enh = e.get("enhancer")
    if enh and form.get("enhance_prompt"):
        if enh.get("lora"):
            plan["enhancer_lora"] = add(C.component_file(env, enh["lora"], role="lora")).get("load_name")
        if enh.get("clip"):
            plan["enhancer_clip"] = add(C.component_file(env, enh["clip"], role="text_encoder")).get("load_name")
    sr = e.get("super_resolution")
    if sr and form.get("super_resolution"):
        plan["sr_unet"] = add(C.component_file(env, sr["unet"], role="diffusion_model")).get("load_name")
        plan["sr_upsampler"] = add(C.component_file(env, sr["upsampler"], role="latent_upscaler")).get("load_name")
    if e["loras"] and form.get("resources"):
        entries, loras = await C.civitai_resources(env, form["resources"])
        for x in entries:
            add(x)
        plan["loras"] = loras
    else:
        plan["loras"] = []
    return {"files": files, "plan": plan, "blockers": []}


# ------------------------------------------------------------------------------------------------
# graphs
# ------------------------------------------------------------------------------------------------
def _sampler(form, e) -> Tuple[str, str]:
    return to_comfy(e.get("sampler"), e.get("scheduler"), default=(e.get("sampler") or "euler", e.get("scheduler") or "simple"))


def _save(g: Graph, images, fps, audio=None) -> str:
    extra = {"audio": audio} if audio else {}
    vid = g.add("CreateVideo", images=images, fps=float(fps), **extra)
    return g.add("SaveVideo", title="Save video", video=Graph.o(vid), filename_prefix=SAVE_PREFIX, format="auto",
                 **{"format.codec": "auto"})


def _start_image(g: Graph, form) -> list:
    ref = image_ref(form.get("image"))
    if not ref:
        raise ValueError("Image to video needs a start image.")
    return Graph.o(g.add("LoadImage", title="Start image", image=ref))


def _wan(form: dict, plan: dict, e: dict) -> Graph:
    """Wan 2.1 (text_to_video_wan / image_to_video_wan) and Wan 2.2 TI2V 5B (video_wan2_2_5B_ti2v)."""
    g = Graph()
    i2v = form.get("operation") == I2V
    model = Graph.o(g.add("UNETLoader", unet_name=plan["unet"], weight_dtype="default"))
    clip = Graph.o(g.add("CLIPLoader", clip_name=plan["clip"][0], type="wan", device="default"))
    vae = Graph.o(g.add("VAELoader", vae_name=plan["vae"]))
    model = model_loras(g, model, plan.get("loras"))
    model = Graph.o(g.add("ModelSamplingSD3", model=model, shift=e["shift"]))
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
    neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt", text=form.get("negative_prompt") or WAN_NEG, clip=clip))
    w, h, n = int(form["width"]), int(form["height"]), int(form["frames"])
    if e.get("latent") == "wan22":   # 5B: one latent node, the start image is optional
        extra = {"start_image": _start_image(g, form)} if i2v else {}
        latent = Graph.o(g.add("Wan22ImageToVideoLatent", vae=vae, width=w, height=h, length=n, batch_size=1, **extra))
    elif i2v:                         # Wan 2.1 14B i2v: CLIP vision + WanImageToVideo
        img = _start_image(g, form)
        cv = g.add("CLIPVisionLoader", clip_name=plan["clip_vision"])
        enc = g.add("CLIPVisionEncode", clip_vision=Graph.o(cv), image=img, crop="none")
        i2v_node = g.add("WanImageToVideo", positive=pos, negative=neg, vae=vae, width=w, height=h, length=n,
                         batch_size=1, clip_vision_output=Graph.o(enc), start_image=img)
        pos, neg, latent = Graph.o(i2v_node, 0), Graph.o(i2v_node, 1), Graph.o(i2v_node, 2)
    else:
        latent = Graph.o(g.add("EmptyHunyuanLatentVideo", width=w, height=h, length=n, batch_size=1))
    sampler, scheduler = _sampler(form, e)
    ks = g.add("KSampler", model=model, seed=int(form.get("seed") or 0), steps=int(form["steps"]),
               cfg=float(form["cfg_scale"]), sampler_name=sampler, scheduler=scheduler, positive=pos, negative=neg,
               latent_image=latent, denoise=1.0)
    dec = g.add("VAEDecode", samples=Graph.o(ks), vae=vae)
    _save(g, Graph.o(dec), form["fps"])
    return g


def _wan_a14b(form: dict, plan: dict, e: dict) -> Graph:
    """Wan 2.2 A14B (video_wan2_2_14B_t2v / _i2v, non-Lightning): high- then low-noise expert, split at half."""
    g = Graph()
    i2v = form.get("operation") == I2V
    high_n, low_n = plan["unet"]
    high = Graph.o(g.add("UNETLoader", unet_name=high_n, weight_dtype="default"))
    low = Graph.o(g.add("UNETLoader", unet_name=low_n, weight_dtype="default"))
    clip = Graph.o(g.add("CLIPLoader", clip_name=plan["clip"][0], type="wan", device="default"))
    vae = Graph.o(g.add("VAELoader", vae_name=plan["vae"]))
    high = Graph.o(g.add("ModelSamplingSD3", model=model_loras(g, high, plan.get("loras")), shift=e["shift"]))
    low = Graph.o(g.add("ModelSamplingSD3", model=model_loras(g, low, plan.get("loras")), shift=e["shift"]))
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
    neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt", text=form.get("negative_prompt") or WAN_NEG, clip=clip))
    w, h, n = int(form["width"]), int(form["height"]), int(form["frames"])
    if i2v:
        node = g.add("WanImageToVideo", positive=pos, negative=neg, vae=vae, width=w, height=h, length=n, batch_size=1,
                     start_image=_start_image(g, form))
        pos, neg, latent = Graph.o(node, 0), Graph.o(node, 1), Graph.o(node, 2)
    else:
        latent = Graph.o(g.add("EmptyHunyuanLatentVideo", width=w, height=h, length=n, batch_size=1))
    steps = int(form["steps"])
    split = max(1, steps // 2)
    cfg = float(form["cfg_scale"])
    sampler, scheduler = _sampler(form, e)
    k1 = g.add("KSamplerAdvanced", model=high, add_noise="enable", noise_seed=int(form.get("seed") or 0), steps=steps,
               cfg=cfg, sampler_name=sampler, scheduler=scheduler, positive=pos, negative=neg, latent_image=latent,
               start_at_step=0, end_at_step=split, return_with_leftover_noise="enable")
    k2 = g.add("KSamplerAdvanced", model=low, add_noise="disable", noise_seed=0, steps=steps, cfg=cfg,
               sampler_name=sampler, scheduler=scheduler, positive=pos, negative=neg, latent_image=Graph.o(k1),
               start_at_step=split, end_at_step=steps, return_with_leftover_noise="disable")
    dec = g.add("VAEDecode", samples=Graph.o(k2), vae=vae)
    _save(g, Graph.o(dec), form["fps"])
    return g


def _ltxv(form: dict, plan: dict, e: dict) -> Graph:
    """LTX-Video 0.9 (ltxv_text_to_video / ltxv_image_to_video): SamplerCustom with LTXVScheduler."""
    g = Graph()
    ck = g.add("CheckpointLoaderSimple", ckpt_name=plan["ckpt"])
    model, vae = Graph.o(ck, 0), Graph.o(ck, 2)
    clip = Graph.o(g.add("CLIPLoader", clip_name=plan["text_encoder"], type="ltxv", device="default"))
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
    neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt", text=form.get("negative_prompt") or LTXV_NEG, clip=clip))
    w, h, n = int(form["width"]), int(form["height"]), int(form["frames"])
    if form.get("operation") == I2V:
        node = g.add("LTXVImgToVideo", positive=pos, negative=neg, vae=vae, image=_start_image(g, form), width=w,
                     height=h, length=n, batch_size=1, strength=0.15)
        pos, neg, latent = Graph.o(node, 0), Graph.o(node, 1), Graph.o(node, 2)
    else:
        latent = Graph.o(g.add("EmptyLTXVLatentVideo", width=w, height=h, length=n, batch_size=1))
    cond = g.add("LTXVConditioning", positive=pos, negative=neg, frame_rate=float(form["fps"]))
    sched = g.add("LTXVScheduler", steps=int(form["steps"]), max_shift=2.05, base_shift=0.95, stretch=True,
                  terminal=0.1, latent=latent)
    sel = g.add("KSamplerSelect", sampler_name="euler")
    s = g.add("SamplerCustom", model=model, add_noise=True, noise_seed=int(form.get("seed") or 0),
              cfg=float(form["cfg_scale"]), positive=Graph.o(cond, 0), negative=Graph.o(cond, 1), sampler=Graph.o(sel),
              sigmas=Graph.o(sched), latent_image=latent)
    dec = g.add("VAEDecode", samples=Graph.o(s), vae=vae)
    _save(g, Graph.o(dec), form["fps"])
    return g


def _ltx2(form: dict, plan: dict, e: dict) -> Graph:
    """LTX-2 / 2.3 / 2.5 two-stage graphs (video_ltx2_*, video_ltx2_3_*, video_ltx2_5_*): stage 1 at half size with
    the audio latent, then (crop guides,) a 2× latent upscale and a short stage 2; tiled VAE decode + audio decode."""
    L = e["ltx"]
    g = Graph()
    i2v = form.get("operation") == I2V
    w, h, n, fps = int(form["width"]), int(form["height"]), int(form["frames"]), int(form["fps"])
    seed = int(form.get("seed") or 0)
    if L["version"] == "2.5":
        model = Graph.o(g.add("UNETLoader", unet_name=plan["unet"], weight_dtype="default"))
        vae = Graph.o(g.add("VAELoader", title="Video VAE", vae_name=plan["vae"]))
        audio_vae = Graph.o(g.add("VAELoader", title="Audio VAE", vae_name=plan["audio_vae"]))
        clip = Graph.o(g.add("CLIPLoader", clip_name=plan["text_encoder"], type="ltxv", device="default"))
    else:
        ck = g.add("CheckpointLoaderSimple", ckpt_name=plan["ckpt"])
        model, vae = Graph.o(ck, 0), Graph.o(ck, 2)
        clip = Graph.o(g.add("LTXAVTextEncoderLoader", text_encoder=plan["text_encoder"], ckpt_name=plan["ckpt"],
                             device="default"))
        audio_vae = Graph.o(g.add("LTXVAudioVAELoader", ckpt_name=plan["ckpt"]))
    base = model_loras(g, model, plan.get("loras"))
    dl = plan.get("distilled_lora")
    distilled = Graph.o(g.add("LoraLoaderModelOnly", model=base, lora_name=dl["name"], strength_model=float(dl["strength"]))) if dl else base
    image = None
    longer = None
    if i2v:
        img = _start_image(g, form)
        fit = g.add("ResizeImageMaskNode", input=img, resize_type="scale dimensions", scale_method="lanczos",
                    **{"resize_type.width": w, "resize_type.height": h, "resize_type.crop": "center"})
        longer = Graph.o(g.add("ResizeImageMaskNode", input=Graph.o(fit), resize_type="scale longer dimension",
                               scale_method="area", **{"resize_type.longer_size": 1536}))
        image = Graph.o(g.add("LTXVPreprocess", image=longer, img_compression=int(L.get("preprocess") or 33)))
    text = form.get("prompt", "")
    enh = e.get("enhancer")
    if enh and form.get("enhance_prompt"):
        # The templates' optional rewrite: TextGenerateLTX2Prompt on Gemma (2.3: Gemma 3 + the abliterated LoRA on the
        # video text encoder; 2.5: its own small Gemma 4 encoder), sampling settings as in the templates.
        if plan.get("enhancer_clip"):
            gen_clip = Graph.o(g.add("CLIPLoader", title="Prompt rewriter", clip_name=plan["enhancer_clip"], type="ltxv",
                                     device="default"))
        else:
            gen_clip = Graph.o(g.add("LoraLoader", model=model, clip=clip, lora_name=plan["enhancer_lora"],
                                     strength_model=1.0, strength_clip=1.0), 1)
        extra = {"image": (longer if L["version"] == "2.3" else image)} if i2v else {}
        gen = g.add("TextGenerateLTX2Prompt", title="Rewrite prompt", clip=gen_clip, prompt=text,
                    max_length=int(enh["max_length"]), sampling_mode="on",
                    **{"sampling_mode.temperature": 0.7, "sampling_mode.top_k": 64, "sampling_mode.top_p": 0.95,
                       "sampling_mode.min_p": 0.05, "sampling_mode.repetition_penalty": float(enh["repetition_penalty"]),
                       "sampling_mode.seed": 0, "sampling_mode.presence_penalty": 0.0},
                    thinking=False, use_default_template=True, **extra)
        text = Graph.o(gen, 0)
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=text, clip=clip))
    if e["negative"]:
        neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt", text=form.get("negative_prompt") or "", clip=clip))
    else:
        neg = pos  # the distilled template conditions both sides on the prompt
    cond = g.add("LTXVConditioning", positive=pos, negative=neg, frame_rate=float(fps))
    cpos, cneg = Graph.o(cond, 0), Graph.o(cond, 1)

    # stage 1 at half size
    if L.get("half_method"):
        empty = g.add("EmptyImage", width=w, height=h, batch_size=1, color=0)
        half = g.add("ImageScaleBy", image=Graph.o(empty), upscale_method=L["half_method"], scale_by=0.5)
        size = g.add("GetImageSize", image=Graph.o(half))
        hw, hh = Graph.o(size, 0), Graph.o(size, 1)
    else:
        hw, hh = w // 2, h // 2
    vlat = Graph.o(g.add("EmptyLTXVLatentVideo", width=hw, height=hh, length=n, batch_size=1))
    if i2v:
        vlat = Graph.o(g.add("LTXVImgToVideoInplace", vae=vae, image=image, latent=vlat,
                             strength=float(L.get("inplace1", 1.0)), bypass=False))
    alat = g.add("LTXVEmptyLatentAudio", frames_number=n, frame_rate=fps, batch_size=1, audio_vae=audio_vae)
    av = Graph.o(g.add("LTXVConcatAVLatent", video_latent=vlat, audio_latent=Graph.o(alat)))
    if L.get("stage1_sigmas"):
        sig1 = Graph.o(g.add("ManualSigmas", sigmas=L["stage1_sigmas"]))
    else:
        sig1 = Graph.o(g.add("LTXVScheduler", steps=int(form.get("steps") or 20), max_shift=2.05, base_shift=0.95,
                             stretch=True, terminal=0.1, latent=av))
    if L.get("dual_cfg"):
        guide1 = g.add("LTXVDualCFGGuider", model=distilled, positive=cpos, negative=cneg, video_cfg=1.0, audio_cfg=1.0)
    else:
        cfg1 = float(form.get("cfg_scale") or L.get("cfg1") or 1.0)
        guide1 = g.add("CFGGuider", model=base if dl and L["version"] == "2" else distilled, positive=cpos,
                       negative=cneg, cfg=cfg1)
    s1_name = L.get("sampler1_i2v") if i2v and L.get("sampler1_i2v") else L["sampler1"]
    s1 = g.add("SamplerCustomAdvanced", noise=Graph.o(g.add("RandomNoise", noise_seed=seed)), guider=Graph.o(guide1),
               sampler=Graph.o(g.add("KSamplerSelect", sampler_name=s1_name)), sigmas=sig1, latent_image=av)
    sep1 = g.add("LTXVSeparateAVLatent", av_latent=Graph.o(s1, 1 if L["version"] == "2-distilled" else 0))

    # stage 2: 2× latent upscale and a short refine
    vid1 = Graph.o(sep1, 0)
    pos2, neg2 = cpos, cneg
    if L.get("crop"):
        crop = g.add("LTXVCropGuides", positive=cpos, negative=cneg, latent=vid1)
        pos2, neg2, vid1 = Graph.o(crop, 0), Graph.o(crop, 1), Graph.o(crop, 2)
    upm = g.add("LatentUpscaleModelLoader", model_name=plan["upscaler"])
    up = Graph.o(g.add("LTXVLatentUpsampler", samples=vid1, upscale_model=Graph.o(upm), vae=vae))
    if i2v:
        up = Graph.o(g.add("LTXVImgToVideoInplace", vae=vae, image=image, latent=up,
                           strength=float(L.get("inplace2", 1.0)), bypass=False))
    av2 = Graph.o(g.add("LTXVConcatAVLatent", video_latent=up, audio_latent=Graph.o(sep1, 1)))
    if L.get("dual_cfg"):
        guide2 = g.add("LTXVDualCFGGuider", model=distilled, positive=pos2, negative=neg2, video_cfg=1.0, audio_cfg=1.0)
    else:
        guide2 = g.add("CFGGuider", model=distilled, positive=pos2, negative=neg2, cfg=float(L.get("cfg2", 1.0)))
    s2_name = L.get("sampler2_i2v") if i2v and L.get("sampler2_i2v") else L["sampler2"]
    s2 = g.add("SamplerCustomAdvanced", noise=Graph.o(g.add("RandomNoise", noise_seed=int(L.get("stage2_seed", 0)))),
               guider=Graph.o(guide2), sampler=Graph.o(g.add("KSamplerSelect", sampler_name=s2_name)),
               sigmas=Graph.o(g.add("ManualSigmas", sigmas=L["stage2_sigmas"])), latent_image=av2)
    sep2 = g.add("LTXVSeparateAVLatent", av_latent=Graph.o(s2, 0 if L["version"] in ("2.3", "2.5") else 1))
    t = L["decode"]
    frames = g.add("VAEDecodeTiled", samples=Graph.o(sep2, 0), vae=vae, tile_size=t[0], overlap=t[1],
                   temporal_size=t[2], temporal_overlap=t[3])
    audio = None
    if form.get("generate_audio", True):
        audio = Graph.o(g.add("LTXVAudioVAEDecode", samples=Graph.o(sep2, 1), audio_vae=audio_vae))
    _save(g, Graph.o(frames), fps, audio)
    return g


def _hunyuan(form: dict, plan: dict, e: dict) -> Graph:
    """HunyuanVideo 1.0 (hunyuan_video_text_to_video): FluxGuidance + BasicGuider, tiled decode."""
    g = Graph()
    model = Graph.o(g.add("UNETLoader", unet_name=plan["unet"], weight_dtype="default"))
    clip = Graph.o(g.add("DualCLIPLoader", clip_name1=plan["clip"][0], clip_name2=plan["clip"][1], type="hunyuan_video",
                         device="default"))
    vae = Graph.o(g.add("VAELoader", vae_name=plan["vae"]))
    model = model_loras(g, model, plan.get("loras"))
    sampled = Graph.o(g.add("ModelSamplingSD3", model=model, shift=e["shift"]))
    pos = g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip)
    guided = g.add("FluxGuidance", conditioning=Graph.o(pos), guidance=float(form["cfg_scale"]))
    latent = g.add("EmptyHunyuanLatentVideo", width=int(form["width"]), height=int(form["height"]),
                   length=int(form["frames"]), batch_size=1)
    guider = g.add("BasicGuider", model=sampled, conditioning=Graph.o(guided))
    sched = g.add("BasicScheduler", model=model, scheduler="simple", steps=int(form["steps"]), denoise=1.0)
    s = g.add("SamplerCustomAdvanced", noise=Graph.o(g.add("RandomNoise", noise_seed=int(form.get("seed") or 0))),
              guider=Graph.o(guider), sampler=Graph.o(g.add("KSamplerSelect", sampler_name="euler")),
              sigmas=Graph.o(sched), latent_image=Graph.o(latent))
    dec = g.add("VAEDecodeTiled", samples=Graph.o(s), vae=vae, tile_size=256, overlap=64, temporal_size=64,
                temporal_overlap=8)
    _save(g, Graph.o(dec), form["fps"])
    return g


def _hunyuan15(form: dict, plan: dict, e: dict) -> Graph:
    """HunyuanVideo 1.5 720p (video_hunyuan_video_1.5_720p_t2v / _i2v), without the optional 1080p pass."""
    g = Graph()
    i2v = form.get("operation") == I2V
    model = Graph.o(g.add("UNETLoader", unet_name=plan["unet"], weight_dtype="default"))
    clip = Graph.o(g.add("DualCLIPLoader", clip_name1=plan["clip"][0], clip_name2=plan["clip"][1],
                         type="hunyuan_video_15", device="default"))
    vae = Graph.o(g.add("VAELoader", vae_name=plan["vae"]))
    model = model_loras(g, model, plan.get("loras"))
    pos = Graph.o(g.add("CLIPTextEncode", title="Prompt", text=form.get("prompt", ""), clip=clip))
    neg = Graph.o(g.add("CLIPTextEncode", title="Negative prompt", text=form.get("negative_prompt") or "", clip=clip))
    text_pos, text_neg = pos, neg
    img = enc = None
    w, h, n = int(form["width"]), int(form["height"]), int(form["frames"])
    if i2v:
        img = _start_image(g, form)
        cv = g.add("CLIPVisionLoader", clip_name=plan["clip_vision"])
        enc = g.add("CLIPVisionEncode", clip_vision=Graph.o(cv), image=img, crop="center")
        node = g.add("HunyuanVideo15ImageToVideo", positive=pos, negative=neg, vae=vae, width=w, height=h, length=n,
                     batch_size=1, start_image=img, clip_vision_output=Graph.o(enc))
        pos, neg, latent = Graph.o(node, 0), Graph.o(node, 1), Graph.o(node, 2)
    else:
        latent = Graph.o(g.add("EmptyHunyuanVideo15Latent", width=w, height=h, length=n, batch_size=1))
    sched = g.add("BasicScheduler", model=model, scheduler="simple", steps=int(form["steps"]), denoise=1.0)
    sampled = g.add("ModelSamplingSD3", model=model, shift=e["shift"])
    guider = g.add("CFGGuider", model=Graph.o(sampled), positive=pos, negative=neg, cfg=float(form["cfg_scale"]))
    s = g.add("SamplerCustomAdvanced", noise=Graph.o(g.add("RandomNoise", noise_seed=int(form.get("seed") or 0))),
              guider=Graph.o(guider), sampler=Graph.o(g.add("KSamplerSelect", sampler_name="euler")),
              sigmas=Graph.o(sched), latent_image=latent)
    dec = g.add("VAEDecode", samples=Graph.o(s), vae=vae)
    _save(g, Graph.o(dec), form["fps"])
    sr = e.get("super_resolution")
    if sr and form.get("super_resolution"):
        # The template's optional 1080p pass (muted there by default): latent upscale with the 1080p upsampler,
        # HunyuanVideo15SuperResolution conditioning, then 8 steps on the SR model split at step 4.
        tw, th = (int(round(w * sr["scale"] / 16)) * 16, int(round(h * sr["scale"] / 16)) * 16)
        upm = g.add("LatentUpscaleModelLoader", model_name=plan["sr_upsampler"])
        ups = g.add("HunyuanVideo15LatentUpscaleWithModel", model=Graph.o(upm), samples=Graph.o(s, 0),
                    upscale_method="bilinear", width=tw, height=th, crop="disabled")
        extra = {"vae": vae, "start_image": img, "clip_vision_output": Graph.o(enc)} if i2v else {}
        src = g.add("HunyuanVideo15SuperResolution", positive=text_pos, negative=text_neg, latent=Graph.o(ups),
                    noise_augmentation=float(sr["noise_augmentation"]), **extra)
        sr_model = Graph.o(g.add("UNETLoader", title="1080p model", unet_name=plan["sr_unet"], weight_dtype="default"))
        sr_sampled = g.add("ModelSamplingSD3", model=sr_model, shift=float(sr["shift"]))
        sr_sched = g.add("BasicScheduler", model=sr_model, scheduler="simple", steps=int(sr["steps"]), denoise=1.0)
        split = g.add("SplitSigmas", sigmas=Graph.o(sr_sched), step=int(sr["split"]))
        sel = g.add("KSamplerSelect", sampler_name="euler")
        g1 = g.add("CFGGuider", model=Graph.o(sr_sampled), positive=Graph.o(src, 0), negative=Graph.o(src, 1), cfg=1.0)
        a = g.add("SamplerCustomAdvanced", noise=Graph.o(g.add("RandomNoise", noise_seed=int(form.get("seed") or 0))),
                  guider=Graph.o(g1), sampler=Graph.o(sel), sigmas=Graph.o(split, 0), latent_image=Graph.o(src, 2))
        g2 = g.add("CFGGuider", model=sr_model, positive=text_pos, negative=text_neg, cfg=1.0)
        b = g.add("SamplerCustomAdvanced", noise=Graph.o(g.add("DisableNoise")), guider=Graph.o(g2), sampler=Graph.o(sel),
                  sigmas=Graph.o(split, 1), latent_image=Graph.o(a, 0))
        sr_dec = g.add("VAEDecode", samples=Graph.o(b, 0), vae=vae)
        vid = g.add("CreateVideo", images=Graph.o(sr_dec), fps=float(form["fps"]))
        g.add("SaveVideo", title="Save 1080p video", video=Graph.o(vid), filename_prefix=f"{SAVE_PREFIX}_1080p",
              format="auto", **{"format.codec": "auto"})
    return g


def _minimax_h3(form: dict, plan: dict, e: dict) -> Graph:
    """MiniMax H3 (video_minimax_h3_t2v / _i2v): UNet (+ LoRAs) + CLIPLoader(minimax) + video and audio VAEs;
    MiniMaxH3ImageToVideo (optional first / last frame) -> BasicGuider, res_multistep, BasicScheduler simple ->
    VAEDecode + VAEDecodeAudio -> CreateVideo at 24 fps."""
    g = Graph()
    model = model_loras(g, Graph.o(g.add("UNETLoader", unet_name=plan["unet"], weight_dtype="default")),
                        plan.get("loras"))
    clip = Graph.o(g.add("CLIPLoader", clip_name=plan["text_encoder"], type="minimax", device="default"))
    vae = Graph.o(g.add("VAELoader", vae_name=plan["vae"]))
    audio_vae = Graph.o(g.add("VAELoader", title="Audio VAE", vae_name=plan["audio_vae"]))
    frames = {}
    op = form.get("operation") or T2V
    if op in (I2V, FLF):
        frames["first_frame"] = _start_image(g, form)
    if op == FLF:
        ref = image_ref(form.get("end_image"))
        if not ref:
            raise ValueError("First and last frame needs a last frame.")
        frames["last_frame"] = Graph.o(g.add("LoadImage", title="Last frame", image=ref))
    cond = g.add("MiniMaxH3ImageToVideo", clip=clip, vae=vae, prompt=form.get("prompt", ""),
                 width=int(form["width"]), height=int(form["height"]), length=int(form["frames"]), **frames)
    guider = g.add("BasicGuider", model=model, conditioning=Graph.o(cond, 0))
    sched = g.add("BasicScheduler", model=model, scheduler="simple", steps=int(form.get("steps") or e["steps"]),
                  denoise=1.0)
    s = g.add("SamplerCustomAdvanced", noise=Graph.o(g.add("RandomNoise", noise_seed=int(form.get("seed") or 0))),
              guider=Graph.o(guider), sampler=Graph.o(g.add("KSamplerSelect", sampler_name="res_multistep")),
              sigmas=Graph.o(sched), latent_image=Graph.o(cond, 1))
    video = g.add("VAEDecode", samples=Graph.o(s), vae=vae)
    audio = g.add("VAEDecodeAudio", samples=Graph.o(s), vae=audio_vae) if form.get("generate_audio", True) else None
    _save(g, Graph.o(video), form["fps"], Graph.o(audio) if audio else None)
    return g


_RECIPES = {"minimax_h3": _minimax_h3, "wan": _wan, "wan_a14b": _wan_a14b, "ltxv": _ltxv, "ltx2": _ltx2, "hunyuan": _hunyuan,
            "hunyuan15": _hunyuan15}


def build_graph(form: dict, plan: dict) -> Dict[str, Any]:
    e = ecosystem(form.get("ecosystem"))
    if e.get("hosted"):
        raise ValueError(e["local_why"])
    g = _RECIPES[e["recipe"]](form, plan or {}, e)
    outs = [nid for nid, n in g.nodes.items() if n["class_type"] == "SaveVideo"]
    return {"prompt": g.nodes, "output_nodes": outs, "output_node": outs[-1]}


# ------------------------------------------------------------------------------------------------
# Civitai (videoGen), run by session D
# ------------------------------------------------------------------------------------------------
def _resolution(w: int, h: int) -> str:
    short = min(int(w), int(h))
    return "480p" if short <= 512 else ("720p" if short <= 768 else "1080p")


def _aspect(w: int, h: int) -> str:
    r = int(w) / int(h)
    return min(("16:9", "9:16", "1:1"), key=lambda a: abs(r - (16 / 9 if a == "16:9" else 9 / 16 if a == "9:16" else 1)))


def to_orchestration(form: dict) -> Dict[str, Any]:
    """A videoGen step for Civitai (wan / ltx2 / hunyuan engines, from the orchestration recipe docs).
    Not checked with whatif (videoGen isn't on the allow-list): session D checks it on the first live run."""
    e = ecosystem(form.get("ecosystem"))
    if e.get("hosted"):
        return H.to_orchestration(e, form)
    civ = dict(e.get("civitai") or {})
    if not civ:
        raise ValueError(e.get("civitai_why") or f"{e['label']} can't run on Civitai.")
    i2v = form.get("operation") == I2V
    w, h = int(form["width"]), int(form["height"])
    inp: Dict[str, Any] = {}
    images: List[dict] = []
    unsupported: List[str] = []
    loras, missing = C.lora_air_map(form.get("resources") or [])
    unsupported += missing
    engine = civ["engine"]
    if engine == "wan":
        # Field sets per provider, as Civitai's own site client builds them (form-graph/wan.handler.ts):
        # fal (2.2-5b) takes operation / resolution / aspectRatio; comfy (2.2) and civitai (2.1) take width / height
        # and no operation. comfy is priced per pixel per step, so it gets explicit fps + steps.
        prov = civ["provider"]
        inp.update({"engine": "wan", "version": civ["version"], "provider": prov, "prompt": form.get("prompt", ""),
                    "duration": int(form["duration"])})
        if prov == "fal":
            inp.update({"operation": "image-to-video" if i2v else "text-to-video", "resolution": _resolution(w, h),
                        "aspectRatio": _aspect(w, h), "enhancePrompt": False})
            if form.get("steps"):
                inp["numInferenceSteps"] = int(form["steps"])
        else:
            inp.update({"width": w, "height": h})
            if form.get("cfg_scale"):
                inp["cfgScale"] = float(form["cfg_scale"])
            if prov == "comfy":
                inp.update({"fps": int(form["fps"]), "steps": int(form.get("steps") or e.get("steps") or 20)})
                if e.get("shift"):
                    inp["shift"] = float(e["shift"])
        if form.get("negative_prompt") and prov in ("fal", "comfy"):
            inp["negativePrompt"] = form["negative_prompt"]
        if loras:
            if prov in ("comfy", "civitai"):
                inp["loras"] = [{"air": a, "strength": s} for a, s in loras.items()]
            else:
                unsupported.append(f"Civitai's {e['label']} ({prov}) takes no LoRAs.")
    elif engine in ("ltx2", "ltx2.3"):
        inp.update({"engine": engine, "operation": "createVideo", "model": civ["model"], "prompt": form.get("prompt", ""),
                    "width": w, "height": h, "duration": int(form["duration"]), "fps": int(form["fps"]),
                    "numInferenceSteps": int(form.get("steps") or (8 if "distilled" in civ["model"] else 20)),
                    "generateAudio": bool(form.get("generate_audio"))})
        if form.get("negative_prompt"):
            inp["negativePrompt"] = form["negative_prompt"]
        if loras:
            inp["loras"] = loras
    elif engine == "hunyuan":
        inp.update({"engine": "hunyuan", "prompt": form.get("prompt", ""), "width": w, "height": h,
                    "duration": int(form["duration"]), "fps": int(form["fps"]), "steps": int(form.get("steps") or 20),
                    "cfgScale": float(form.get("cfg_scale") or 6)})
        if loras:
            inp["loras"] = [{"air": a, "strength": s} for a, s in loras.items()]
    if form.get("seed") is not None:
        inp["seed"] = int(form["seed"]) % (2 ** 31)
    if i2v:
        img = form.get("image")
        if img:
            inp["images"] = [None]
            images.append({"path": ["input", "images", 0], "image": img})
        else:
            unsupported.append("Add a start image.")
    return {"step": {"$type": "videoGen", "name": "video", "priority": form.get("priority") or "low", "input": inp},
            "workflow": {"tags": ["civicomfy", "civicomfy-video"]}, "images": images, "unsupported": unsupported}
