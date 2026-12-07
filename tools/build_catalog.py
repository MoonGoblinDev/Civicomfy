#!/usr/bin/env python3
"""Build companions/catalog.json: what each Civitai base model / ComfyUI model family needs to run.

Inputs
  * the hand-maintained tables in this file (COMPONENTS, FAMILIES, BASE_MODELS, TAGS, ...)
  * the installed ComfyUI workflow templates (comfyui_workflow_templates_json): every
    node.properties.models entry gives a file's directory and Hugging Face URL, and index.json
    gives each template's family tags.  --templates-dir points at that folder; --models-json can
    point at a pre-extracted dump instead.
  * live checks: HEAD on every Hugging Face resolve URL (follows 307 repo renames, records the
    current repo/path, x-linked-size and x-linked-etag = sha256), the HF tree API to find other
    precisions of each companion in the same folder, and GET /api/v1/model-versions/{id} on
    Civitai for the official mirror versions (file id, size, sha256).
  * the live Civitai enums (GET /api/v1/enums) for the coverage check.

Run
  python tools/build_catalog.py --templates-dir <site-packages>/comfyui_workflow_templates_json/templates
  python tools/build_catalog.py --offline          # reuse the HTTP cache only (no network)

Exit status is non-zero when a Civitai BaseModel is unclassified, a template family tag is unmapped,
or a template model file is referenced by no family (and is not on IGNORED_TEMPLATE_FILES).
Output is deterministic for the same inputs: sorted keys, no wall-clock timestamp unless
--generated-at is given (defaults to today's UTC date).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as _dt
import glob
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
OUT_PATH = os.path.join(REPO_ROOT, "companions", "catalog.json")
CATALOG_SCHEMA = 1
UA = "civicomfy-catalog-builder/1.0"
HF = "https://huggingface.co"
CIVITAI_API = "https://civitai.com/api/v1"
ENUMS_URL = "https://civitai.red/api/v1/enums"

# ----------------------------------------------------------------------------------------------
# Context regexes used by component rules.  The context string is
#   lower("<base-model context> <base model> <version name> <file name>")
# ----------------------------------------------------------------------------------------------
HIGH = r"(?<![a-z])high(?:[\s_.-]*noise)?(?![a-z])"
LOW = r"(?<![a-z])low(?:[\s_.-]*noise)?(?![a-z])"
ONLY_LOW = rf"^(?!.*{HIGH}).*{LOW}"      # says low and not high
ONLY_HIGH = rf"^(?!.*{LOW}).*{HIGH}"
I2V = r"i2v|flf2v|fl2v|(?<![a-z])fun(?![a-z])|camera|first.?last|img2vid|image.?to.?video"
EDIT = r"edit|kontext|i2i"
AIO = r"(?<![a-z])(?:aio|all[\s_-]?in[\s_-]?one)(?![a-z])"

# ----------------------------------------------------------------------------------------------
# Files that are not in the templates (or whose template URL we do not want): filename -> (dir, repo, path)
# ----------------------------------------------------------------------------------------------
MANUAL_FILES = {
    # Lumina 2 / Neta Lumina
    "gemma_2_2b_fp16.safetensors": ("text_encoders", "Comfy-Org/Lumina_Image_2.0_Repackaged", "split_files/text_encoders/gemma_2_2b_fp16.safetensors"),
    "lumina_2_model_bf16.safetensors": ("diffusion_models", "Comfy-Org/Lumina_Image_2.0_Repackaged", "split_files/diffusion_models/lumina_2_model_bf16.safetensors"),
    "lumina_2.safetensors": ("checkpoints", "Comfy-Org/Lumina_Image_2.0_Repackaged", "all_in_one/lumina_2.safetensors"),
    # Mochi
    "mochi_vae.safetensors": ("vae", "Comfy-Org/mochi_preview_repackaged", "split_files/vae/mochi_vae.safetensors"),
    "mochi_preview_fp8_scaled.safetensors": ("diffusion_models", "Comfy-Org/mochi_preview_repackaged", "split_files/diffusion_models/mochi_preview_fp8_scaled.safetensors"),
    "mochi_preview_bf16.safetensors": ("diffusion_models", "Comfy-Org/mochi_preview_repackaged", "split_files/diffusion_models/mochi_preview_bf16.safetensors"),
    # HunyuanImage 2.1 (no template)
    "hunyuan_image_2.1_vae_fp16.safetensors": ("vae", "Comfy-Org/HunyuanImage_2.1_ComfyUI", "split_files/vae/hunyuan_image_2.1_vae_fp16.safetensors"),
    "hunyuan_image_refiner_vae_fp16.safetensors": ("vae", "Comfy-Org/HunyuanImage_2.1_ComfyUI", "split_files/vae/hunyuan_image_refiner_vae_fp16.safetensors"),
    "hunyuanimage2.1_fp8_e4m3fn.safetensors": ("diffusion_models", "Comfy-Org/HunyuanImage_2.1_ComfyUI", "split_files/diffusion_models/hunyuanimage2.1_fp8_e4m3fn.safetensors"),
    "hunyuanimage2.1_distilled_fp8_e4m3fn.safetensors": ("diffusion_models", "Comfy-Org/HunyuanImage_2.1_ComfyUI", "split_files/diffusion_models/hunyuanimage2.1_distilled_fp8_e4m3fn.safetensors"),
    "hunyuanimage2.1_refiner_fp8_e4m3fn.safetensors": ("diffusion_models", "Comfy-Org/HunyuanImage_2.1_ComfyUI", "split_files/diffusion_models/hunyuanimage2.1_refiner_fp8_e4m3fn.safetensors"),
    # SD / SDXL VAEs (PixArt)
    "sdxl_vae.safetensors": ("vae", "stabilityai/sdxl-vae", "sdxl_vae.safetensors"),
    # Pony V7 (AuraFlow architecture) - the repo names its files generically, so we save them under clearer names
    "pony-v7-base.safetensors": ("checkpoints", "purplesmartai/pony-v7-base", "safetensor/pony-v7-base.safetensors"),
    "pony-v7-text-encoder.fp16.safetensors": ("text_encoders", "purplesmartai/pony-v7-base", "text_encoder/model.fp16.safetensors"),
    "pony-v7-vae.fp16.safetensors": ("vae", "purplesmartai/pony-v7-base", "vae/diffusion_pytorch_model.fp16.safetensors"),
    # Ming Image 0.1 / Layer text encoders
    "ming_image_0.1_ling_mini_2.0_int8_convrot.safetensors": ("text_encoders", "Comfy-Org/Ming-Image", "text_encoders/ming_image_0.1_ling_mini_2.0_int8_convrot.safetensors"),
    "ming_image_0.2_ling_mini_2.0_layer_int8_convrot.safetensors": ("text_encoders", "Comfy-Org/Ming-Image", "text_encoders/ming_image_0.2_ling_mini_2.0_layer_int8_convrot.safetensors"),
    "ming_image_0.1_ling_mini_2.0_layer_int8_convrot.safetensors": ("text_encoders", "Comfy-Org/Ming-Image", "text_encoders/ming_image_0.1_ling_mini_2.0_layer_int8_convrot.safetensors"),
    "ming_image_0.2_design_layer_int8_convrot.safetensors": ("diffusion_models", "Comfy-Org/Ming-Image", "diffusion_models/ming_image_0.2_design_layer_int8_convrot.safetensors"),
    # SD 3.5 separate text encoders (diffusion-only SD3 files)
    "clip_g.safetensors": ("text_encoders", "Comfy-Org/stable-diffusion-3.5-fp8", "text_encoders/clip_g.safetensors"),
    # Original author uploads; verified against OpenModelDB's SHA256 values.
    # Hunyuan3D 2.0 mini: Tencent's combined checkpoint (model + VAE + conditioner), saved under a clearer name.
    "hunyuan3d-dit-v2-mini_fp16.safetensors": ("checkpoints", "tencent/Hunyuan3D-2mini", "hunyuan3d-dit-v2-mini/model.fp16.safetensors"),
    "2x-AnimeSharpV4_Fast_RCAN_PU.safetensors": ("upscale_models", "Kim2091/2x-AnimeSharpV4", "2x-AnimeSharpV4_Fast_RCAN_PU.safetensors"),
    "2x-AnimeSharpV4_RCAN.safetensors": ("upscale_models", "Kim2091/2x-AnimeSharpV4", "2x-AnimeSharpV4_RCAN.safetensors"),
    # Remacri's original .pth (Civitai only offers a generation-only .safetensors conversion).
    "4x_foolhardy_Remacri.pth": ("upscale_models", "FacehugmanIII/4x_foolhardy_Remacri", "4x_foolhardy_Remacri.pth"),
    # Same SHA256 as Civitai's generation-only "RealESRGAN_x4Plus Anime 6B" upload.
    "RealESRGAN_x4plus_anime_6B.pth": ("upscale_models", "amd/realesrgan-x4plus-anime-6b", "RealESRGAN_x4plus_anime_6B.pth"),
}

# Precision label overrides for files whose name carries no precision token.
PRECISION_OVERRIDES = {
    "qwen_3_4b.safetensors": "bf16",
    "qwen_2.5_vl_7b.safetensors": "bf16",
    "gemma_3_12B_it.safetensors": "bf16",
    "clip_l.safetensors": "fp16",
    "ae.safetensors": "fp32",
    "wan_2.1_vae.safetensors": "fp32",
    "wan2.2_vae.safetensors": "fp32",
    "qwen_image_vae.safetensors": "fp32",
    "flux2-vae.safetensors": "full",
    "full_encoder_small_decoder.safetensors": "small_decoder",
    "ministral-3-3b.safetensors": "bf16",
}

# ----------------------------------------------------------------------------------------------
# Shared components.  key -> (role, label, [files, default first], note)
# Folder comes from the template directory of the first file (or MANUAL_FILES).
# Other precisions in the same HF folder are discovered automatically (same stem, other precision).
# ----------------------------------------------------------------------------------------------
TE, VAE, CV, UP, LORA, AUD, OTHER = "text_encoder", "vae", "clip_vision", "upscaler", "lora", "audio_encoder", "other"


def C(role, label, files, note="", folder=None, auto_alternatives=True):
    return {"role": role, "label": label, "files": list(files), "note": note, "folder": folder,
            "auto_alternatives": auto_alternatives}


COMPONENTS = {
    # ---- text encoders
    "umt5_xxl": C(TE, "UMT5-XXL text encoder", ["umt5_xxl_fp8_e4m3fn_scaled.safetensors", "umt5_xxl_fp16.safetensors"]),
    "clip_l": C(TE, "CLIP-L text encoder", ["clip_l.safetensors"]),
    "clip_g": C(TE, "CLIP-G text encoder", ["clip_g.safetensors"]),
    "t5xxl": C(TE, "T5-XXL text encoder", ["t5xxl_fp16.safetensors", "t5xxl_fp8_e4m3fn_scaled.safetensors"]),
    "clip_l_hidream": C(TE, "CLIP-L (HiDream)", ["clip_l_hidream.safetensors"]),
    "clip_g_hidream": C(TE, "CLIP-G (HiDream)", ["clip_g_hidream.safetensors"]),
    "llama31_8b": C(TE, "Llama 3.1 8B Instruct text encoder", ["llama_3.1_8b_instruct_fp8_scaled.safetensors"]),
    "llava_llama3": C(TE, "LLaVA-Llama-3 text encoder", ["llava_llama3_fp8_scaled.safetensors"]),
    "qwen25_vl_7b": C(TE, "Qwen2.5-VL 7B text encoder", ["qwen_2.5_vl_7b_fp8_scaled.safetensors", "qwen_2.5_vl_7b.safetensors"]),
    "qwen25_vl_3b": C(TE, "Qwen2.5-VL 3B text encoder (OmniGen2)", ["qwen_2.5_vl_fp16.safetensors"]),
    "byt5_glyph": C(TE, "ByT5-small Glyph text encoder", ["byt5_small_glyphxl_fp16.safetensors"]),
    "qwen3_06b": C(TE, "Qwen3 0.6B text encoder", ["qwen_3_06b_base.safetensors"]),
    "qwen3_4b": C(TE, "Qwen3 4B text encoder", ["qwen_3_4b.safetensors", "qwen_3_4b_fp8_mixed.safetensors"]),
    "qwen3_8b": C(TE, "Qwen3 8B text encoder", ["qwen_3_8b_fp8mixed.safetensors"]),
    "mistral3_flux2": C(TE, "Mistral 3 Small text encoder (FLUX.2)", ["mistral_3_small_flux2_fp8.safetensors", "mistral_3_small_flux2_bf16.safetensors"]),
    "qwen3vl_4b": C(TE, "Qwen3-VL 4B text encoder", ["qwen3vl_4b_int8_convrot.safetensors", "qwen3vl_4b_fp8_scaled.safetensors", "qwen3vl_4b_bf16.safetensors"]),
    "qwen3vl_8b": C(TE, "Qwen3-VL 8B text encoder", ["qwen3vl_8b_int8_convrot.safetensors", "qwen3vl_8b_fp8_scaled.safetensors"]),
    "qwen3vl_8b_joyimage": C(TE, "Qwen3-VL 8B (JoyAI Image Edit) text encoder", ["qwen3vl_8b_joyimage_edit_int8_convrot.safetensors"]),
    "qwen3vl_32b_h3": C(TE, "Qwen3-VL 32B (MiniMax H3) text encoder", ["qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"]),
    "qwen35_9b": C(TE, "Qwen3.5 9B text encoder", ["qwen3.5_9b_w4a8_gptq.safetensors", "qwen3.5_9b_int8_convrot.safetensors"]),
    "qwen35_2b": C(TE, "Qwen3.5 2B text encoder", ["qwen3.5_2b_bf16.safetensors"]),
    "flux3_prompt_upsampler": C(TE, "FLUX.3 prompt upsampler (Qwen3.5 9B)", ["qwen3.5_9b_flux3_prompt_upsampler_w4a8.safetensors"],
                                "Optional: rewrites short prompts before encoding."),
    "qi21_pe_t2i": C(TE, "Qwen Image 2.1 prompt enhancer (text to image)", ["qwen3.5_9b_qwen_image_2.1_pe_t2i.int8_convrot.safetensors"],
                     "Optional prompt enhancer used by the text-to-image templates."),
    "qi21_pe_i2i": C(TE, "Qwen Image 2.1 prompt enhancer (image edit)", ["qwen3.5_9b_qwen_image_2.1_pe_i2i.int8_convrot.safetensors"],
                     "Optional prompt enhancer used by the image-edit templates."),
    "qwen38_27b": C(TE, "Qwen3.8 27B prompt enhancer (Ming)", ["qwen3.8_27b_w4a8.safetensors"]),
    "gemma3_12b": C(TE, "Gemma 3 12B text encoder", ["gemma_3_12B_it_fp4_mixed.safetensors", "gemma_3_12B_it.safetensors"]),
    "gemma4_12b_ltx25": C(TE, "Gemma 4 12B text encoder (LTX-2.5)", ["gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors"]),
    "gemma4_e2b": C(TE, "Gemma 4 E2B text encoder", ["gemma4_e2b_it_int8_convrot.safetensors"]),
    "gemma4_e4b": C(TE, "Gemma 4 E4B text encoder", ["gemma4_e4b_it_fp8_scaled.safetensors", "gemma4_e4b_it_int8_convrot.safetensors"]),
    "gemma2_2b": C(TE, "Gemma 2 2B text encoder (Lumina 2)", ["gemma_2_2b_fp16.safetensors"]),
    "gemma2_2b_elm": C(TE, "Gemma 2 2B ELM text encoder (PixelDiT)", ["gemma_2_2b_it_elm_bf16.safetensors", "gemma_2_2b_it_elm_fp8_scaled.safetensors"]),
    "gemma3_4b": C(TE, "Gemma 3 4B text encoder", ["gemma_3_4b_it_bf16.safetensors"]),
    "jina_clip_v2": C(TE, "Jina CLIP v2 text encoder", ["jina_clip_v2_bf16.safetensors"]),
    "ministral3_3b": C(TE, "Ministral 3 3B text encoder (ERNIE-Image)", ["ministral-3-3b.safetensors"]),
    "ernie_prompt_enhancer": C(TE, "ERNIE-Image prompt enhancer", ["ernie-image-prompt-enhancer.safetensors"]),
    "gpt_oss_20b": C(TE, "GPT-OSS 20B text encoder (Lens)", ["gpt_oss_20b_nvfp4.safetensors"]),
    "ovis25": C(TE, "Ovis 2.5 text encoder", ["ovis_2.5.safetensors"]),
    "ming_te": C(TE, "Ling-mini 2.0 text encoder (Ming Image Design)",
                 ["ming_image_0.2_ling_mini_2.0_int8_convrot.safetensors", "ming_image_0.1_ling_mini_2.0_int8_convrot.safetensors"]),
    "ming_layer_te": C(TE, "Ling-mini 2.0 text encoder (Ming Image Design Layer)",
                       ["ming_image_0.2_ling_mini_2.0_layer_int8_convrot.safetensors", "ming_image_0.1_ling_mini_2.0_layer_int8_convrot.safetensors"]),
    "minimax_music3_te": C(TE, "MiniMax Music 3 text encoder", ["minimax_music3_text_encoder_pruned_int8_convrot.safetensors"]),
    "p_image_te": C(TE, "P-Image text encoder", ["p-image-oss_text_encoder_int8_convrot.safetensors"]),
    "p_image_pe": C(TE, "P-Image prompt upsampler", ["p-image-oss_prompt_upsampler_w4a8.safetensors"]),
    "t5_base": C(TE, "T5-base text encoder", ["t5-base.safetensors"]),
    "t5gemma": C(TE, "T5Gemma text encoder", ["t5gemma_b_b_ul2.safetensors"]),
    "ace15_qwen06b": C(TE, "Qwen 0.6B text encoder (ACE-Step 1.5)", ["qwen_0.6b_ace15.safetensors"]),
    "ace15_lm": C(TE, "ACE-Step 1.5 lyrics/audio LM", ["qwen_1.7b_ace15.safetensors", "qwen_4b_ace15.safetensors"]),
    "pony_v7_te": C(TE, "Pony V7 text encoder", ["pony-v7-text-encoder.fp16.safetensors"], auto_alternatives=False),
    # ---- VAEs
    "wan21_vae": C(VAE, "Wan 2.1 VAE", ["wan_2.1_vae.safetensors", "Wan2_1_VAE_bf16.safetensors"]),
    "wan22_vae": C(VAE, "Wan 2.2 VAE (5B only)", ["wan2.2_vae.safetensors"]),
    "flux_ae": C(VAE, "FLUX.1 VAE (ae)", ["ae.safetensors"]),
    "flux2_vae": C(VAE, "FLUX.2 VAE", ["flux2-vae.safetensors", "full_encoder_small_decoder.safetensors"],
                   "The small-decoder variant decodes faster with slightly lower quality."),
    "flux2_vae_small": C(VAE, "FLUX.2 small VAE (MOSS Image)", ["flux2-vae_small.safetensors"]),
    "qwen_image_vae": C(VAE, "Qwen Image VAE", ["qwen_image_vae.safetensors"]),
    "qwen_image_layered_vae": C(VAE, "Qwen Image Layered VAE", ["qwen_image_layered_vae.safetensors"]),
    "qwen_image21_vae": C(VAE, "Qwen Image 2.1 VAE", ["qwen_image_2.1_vae_bf16.safetensors"]),
    "hunyuan_video_vae": C(VAE, "HunyuanVideo VAE", ["hunyuan_video_vae_bf16.safetensors"]),
    "hunyuan_video15_vae": C(VAE, "HunyuanVideo 1.5 VAE", ["hunyuanvideo15_vae_fp16.safetensors"]),
    "hunyuan_image21_vae": C(VAE, "HunyuanImage 2.1 VAE", ["hunyuan_image_2.1_vae_fp16.safetensors"]),
    "hunyuan_image21_refiner_vae": C(VAE, "HunyuanImage 2.1 refiner VAE", ["hunyuan_image_refiner_vae_fp16.safetensors"]),
    "ltx25_video_vae": C(VAE, "LTX-2.5 video VAE", ["ltx-2.5-video-vae-bf16.safetensors"]),
    "ltx25_audio_vae": C(VAE, "LTX-2.5 audio VAE", ["ltx-2.5-audio-vae-bf16.safetensors"]),
    "mage_flow_vae": C(VAE, "Mage-Flow VAE", ["mage_flow_vae_bf16.safetensors"]),
    "ming_vae": C(VAE, "Ming Image VAE", ["ming_image_vae_bf16.safetensors"]),
    "minimax_h3_video_vae": C(VAE, "MiniMax H3 video VAE", ["minimax_h3_video_vae_int8_convrot.safetensors", "minimax_h3_video_vae_fp16.safetensors"]),
    "minimax_h3_audio_vae": C(VAE, "MiniMax H3 audio VAE", ["minimax_h3_audio_vae_fp32.safetensors"]),
    "minimax_h3_image_vae": C(VAE, "MiniMax H3 Image VAE", ["minimax_h3_image_vae_fp16.safetensors"]),
    "minimax_music3_vae": C(VAE, "MiniMax Music 3 audio VAE", ["minimax_music3_dav.safetensors"]),
    "p_image_vae": C(VAE, "P-Image VAE", ["p-image-oss_vae_int8_convrot.safetensors"]),
    "ace15_vae": C(VAE, "ACE-Step 1.5 audio VAE", ["ace_1.5_vae.safetensors"]),
    "cogvideox_vae": C(VAE, "CogVideoX VAE", ["cogvideox_vae.safetensors"]),
    "mochi_vae": C(VAE, "Mochi VAE", ["mochi_vae.safetensors"]),
    "sd_vae_ft_mse": C(VAE, "SD 1.x VAE (ft-MSE)", ["vae-ft-mse-840000-ema-pruned.safetensors"]),
    "sdxl_vae": C(VAE, "SDXL VAE", ["sdxl_vae.safetensors"]),
    "seedvr2_vae": C(VAE, "SeedVR2 VAE", ["seedvr2_ema_vae_fp16.safetensors"]),
    "relayvsr_vae": C(VAE, "RelayVSR flash VAE", ["relayvsr_flash_vae_x2_fp32.safetensors", "relayvsr_flash_vae_x4_fp32.safetensors"],
                      "x2 and x4 models need their matching VAE."),
    "trellis2_shape_vae": C(VAE, "TRELLIS.2 shape VAE", ["trellis_2_shape_vae_bf16.safetensors"]),
    "trellis2_texture_vae": C(VAE, "TRELLIS.2 texture VAE", ["trellis_2_texture_vae_bf16.safetensors"]),
    "triposplat_vae": C(VAE, "TripoSplat VAE decoder", ["triposplat_vae_decoder_fp16.safetensors"]),
    "idol_vae": C(VAE, "Idol decoder", ["idol_decoder_fp16.safetensors"]),
    "ultratex_vae": C(VAE, "UltraTex FLUX.2 VAE", ["ultratex_flux2_vae_fp32.safetensors"]),
    "marigold_vae": C(VAE, "Marigold v2 task VAE", ["marigold_v2_depth_log_stage2_vae.safetensors", "marigold_v2_normals_vae.safetensors",
                                                    "marigold_v2_albedo_vae.safetensors"], "Each Marigold task (depth, normals, albedo) uses its own VAE."),
    "wan_alpha_vae": C(VAE, "Wan-Alpha VAE decoders (alpha + RGB)", ["wan_alpha_2.1_vae_alpha_channel.safetensors", "wan_alpha_2.1_vae_rgb_channel.safetensors"],
                       "Wan-Alpha uses both decoders: the alpha channel and the RGB channel.", auto_alternatives=False),
    "pony_v7_vae": C(VAE, "Pony V7 VAE", ["pony-v7-vae.fp16.safetensors"], auto_alternatives=False),
    # ---- vision encoders
    "clip_vision_h": C(CV, "CLIP Vision H", ["clip_vision_h.safetensors"]),
    "clip_vision_g": C(CV, "CLIP Vision G", ["clip_vision_g.safetensors"]),
    "sigclip_384": C(CV, "SigCLIP Vision 384", ["sigclip_vision_patch14_384.safetensors"]),
    "dino_v3_l_naf": C(CV, "DINOv3 L (NAF) image encoder", ["dino_v3_L_naf_fp32.safetensors"]),
    "dino_v3_vit_h": C(CV, "DINOv3 ViT-H image encoder", ["dino_v3_vit_h.safetensors", "dino_v3_vit_h_bf16.safetensors"]),
    # ---- audio encoders
    "wav2vec2_large_en": C(AUD, "wav2vec2 large (English)", ["wav2vec2_large_english_fp16.safetensors"]),
    "wav2vec2_chinese": C(AUD, "wav2vec2 base (Chinese)", ["wav2vec2-chinese-base_fp16.safetensors"]),
    "whisper_large_v3": C(AUD, "Whisper large v3 audio encoder", ["whisper_large_v3_fp16.safetensors"]),
    "sheetsage2": C(AUD, "SheetSage 2 audio encoder", ["sheetsage2_bf16.safetensors"], "Needed for the music-cover workflow."),
    # ---- upscalers
    "ltx2_spatial_upscaler": C(UP, "LTX-2 spatial latent upscaler x2", ["ltx-2-spatial-upscaler-x2-1.0.safetensors"]),
    "ltx23_spatial_upscaler": C(UP, "LTX-2.3 spatial latent upscaler x2", ["ltx-2.3-spatial-upscaler-x2-1.1.safetensors"]),
    "ltx25_spatial_upscaler": C(UP, "LTX-2.5 spatial latent upscaler x2", ["ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors"]),
    "hyv15_latent_upsampler": C(UP, "HunyuanVideo 1.5 latent upsampler (1080p)", ["hunyuanvideo15_latent_upsampler_1080p.safetensors"]),
    "real_esrgan_x4": C(UP, "Real-ESRGAN x4plus", ["RealESRGAN_x4plus.safetensors"]),
    # ---- speed / helper LoRAs
    "wan21_lightx2v_t2v": C(LORA, "LightX2V T2V 14B step-distill LoRA", ["lightx2v_T2V_14B_cfg_step_distill_v2_lora_rank64_bf16.safetensors"], "Optional: 4-8 step sampling."),
    "wan21_lightx2v_i2v": C(LORA, "LightX2V I2V 14B 480p step-distill LoRA", ["lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors"], "Optional: 4-8 step sampling."),
    "wan21_causvid_14b": C(LORA, "CausVid 14B LoRA", ["Wan21_CausVid_14B_T2V_lora_rank32.safetensors"], "Optional speed LoRA (VACE templates)."),
    "wan21_causvid_1_3b": C(LORA, "CausVid 1.3B LoRA", ["Wan21_CausVid_bidirect2_T2V_1_3B_lora_rank32.safetensors"], "Optional speed LoRA (VACE 1.3B)."),
    "wan22_lightx2v_i2v_high": C(LORA, "Wan 2.2 I2V 4-step LoRA (high noise)", ["wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors"], "Optional: 4-step sampling."),
    "wan22_lightx2v_i2v_low": C(LORA, "Wan 2.2 I2V 4-step LoRA (low noise)", ["wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors"], "Optional: 4-step sampling."),
    "wan22_lightx2v_t2v_high": C(LORA, "Wan 2.2 T2V 4-step LoRA (high noise)", ["wan2.2_t2v_lightx2v_4steps_lora_v1.1_high_noise.safetensors"], "Optional: 4-step sampling."),
    "wan22_lightx2v_t2v_low": C(LORA, "Wan 2.2 T2V 4-step LoRA (low noise)", ["wan2.2_t2v_lightx2v_4steps_lora_v1.1_low_noise.safetensors"], "Optional: 4-step sampling."),
    "ltx2_distilled_lora": C(LORA, "LTX-2 distilled LoRA", ["ltx-2-19b-distilled-lora-384.safetensors"], "Optional: few-step sampling with the dev model."),
    "ltx23_distilled_lora": C(LORA, "LTX-2.3 distilled LoRA", ["ltx_2.3_22b_distilled_1.1_lora_dynamic_fro09_avg_rank_111_bf16.safetensors",
                                                               "ltx-2.3-22b-distilled-lora-384.safetensors"], "Optional: few-step sampling with the dev model."),
    "gemma3_abliterated_lora": C(LORA, "Gemma 3 12B abliterated LoRA (text encoder)", ["gemma-3-12b-it-abliterated_lora_rank64_bf16.safetensors"],
                                 "Optional: loosens the text encoder's prompt filtering."),
    "flux2_turbo_lora": C(LORA, "FLUX.2 Turbo LoRA", ["Flux_2-Turbo-LoRA_comfyui.safetensors", "Flux2TurboComfyv2.safetensors"], "Optional: few-step sampling."),
    "qwen_lightning": C(LORA, "Qwen-Image Lightning LoRA", ["Qwen-Image-Lightning-4steps-V1.0.safetensors", "Qwen-Image-Lightning-8steps-V1.0.safetensors"], "Optional: 4/8-step sampling."),
    "qwen_lightning_2512": C(LORA, "Qwen-Image 2512 Lightning LoRA", ["Qwen-Image-2512-Lightning-4steps-V1.0-fp32.safetensors"], "Optional: 4-step sampling."),
    "qwen_edit_lightning": C(LORA, "Qwen-Image-Edit Lightning LoRA", ["Qwen-Image-Edit-Lightning-4steps-V1.0-bf16.safetensors"], "Optional: 4-step sampling."),
    "qwen_edit_2509_lightning": C(LORA, "Qwen-Image-Edit 2509 Lightning LoRA", ["Qwen-Image-Edit-2509-Lightning-4steps-V1.0-bf16.safetensors",
                                                                             "Qwen-Image-Edit-2509-Lightning-8steps-V1.0-bf16.safetensors"], "Optional: 4/8-step sampling."),
    "qwen_edit_2511_lightning": C(LORA, "Qwen-Image-Edit 2511 Lightning LoRA", ["Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"], "Optional: 4-step sampling."),
    "firered_lightning": C(LORA, "FireRed Image Edit Lightning LoRA", ["FireRed-Image-Edit-1.0-Lightning-8steps-v1.0.safetensors"], "Optional: 8-step sampling."),
    "anima_turbo_lora": C(LORA, "Anima Turbo LoRA", ["anima-turbo-lora-v0.2.safetensors"], "Optional: few-step sampling."),
    "minimax_h3_fl2v_turbo": C(LORA, "MiniMax H3 FL2V turbo LoRA (8 steps)", ["minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors"], "Optional: 8-step sampling."),
    "minimax_h3_ref2v_turbo": C(LORA, "MiniMax H3 Ref2V turbo LoRA (4 steps)", ["minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors"], "Optional: 4-step sampling."),
    "sensenova_8step_lora": C(LORA, "SenseNova U1.6 8-step LoRA", ["sensenova_u1.6_8b_mot_8step_lora_bf16.safetensors"], "Optional: 8-step sampling."),
    "chronoedit_distill_lora": C(LORA, "ChronoEdit distill LoRA", ["chronoedit_distill_lora.safetensors"], "Optional: few-step sampling."),
    "moss_edit_lora": C(LORA, "MOSS Image edit LoRA", ["moss_image_edit_lora_rank_64_bf16.safetensors"], "Adds image editing to the SFT model."),
    "flux2_klein9b_distill_lora": C(LORA, "FLUX.2 Klein 9B distill LoRA", ["flux-2-klein-9b_distill_lora_avg_rank_345_bf16.safetensors"]),
    "scail2_dpo_lora": C(LORA, "SCAIL-2 DPO LoRA", ["wan2.1_SCAIL_2_DPO_lora_bf16.safetensors"]),
    "wan_alpha_rgba_lora": C(LORA, "Wan-Alpha RGBA LoRA", ["wan_alpha_2.1_rgba_lora.safetensors"]),
    "p_image_lora": C(LORA, "P-Image LoRA (on MiniMax H3)", ["p-image-oss_lora_bf16.safetensors"]),
    # ---- other helper models
    "hyv15_sr": C(OTHER, "HunyuanVideo 1.5 1080p super-resolution model", ["hunyuanvideo1.5_1080p_sr_distilled_fp16.safetensors"],
                  "Optional second stage that upscales 720p output to 1080p."),
    "hunyuan_image21_refiner": C(OTHER, "HunyuanImage 2.1 refiner", ["hunyuanimage2.1_refiner_fp8_e4m3fn.safetensors"], "Optional refiner stage."),
    "ideogram4_uncond": C(OTHER, "Ideogram 4 unconditional model", ["ideogram4_unconditional_fp8_scaled.safetensors", "ideogram4_unconditional_int8_convrot.safetensors"],
                          "Ideogram 4 samples with a second, unconditional diffusion model."),
    "infinitetalk_patch": C(OTHER, "InfiniteTalk model patch", ["wan2.1_infiniteTalk_multi_fp16.safetensors"]),
    "void_pass2": C(OTHER, "VOID second-pass model", ["void_pass2.safetensors"]),
    "raft_flow": C(OTHER, "RAFT optical flow", ["raft_large_C_T_SKHT_V2-ff5fadd5.safetensors"]),
    "sam31": C(OTHER, "SAM 3.1 segmentation", ["sam3.1_multiplex_fp16.safetensors"]),
    "birefnet": C(OTHER, "BiRefNet background removal", ["birefnet.safetensors"]),
    "moge2": C(OTHER, "MoGe-2 geometry estimation", ["moge_2_vitl_normal_fp16.safetensors"]),
    "moge3": C(OTHER, "MoGe-3 geometry estimation", ["moge_3_vitg_fp16.safetensors"]),
    "rt_detr": C(OTHER, "RT-DETR v4 person detector", ["rt_detr_v4-x-hgnet_fp16.safetensors", "rt_detr_v4-x-hgnet_fp32.safetensors"]),
    "sdpose": C(OTHER, "SDPose whole-body pose model", ["sdpose_wholebody_fp16.safetensors"]),
    "depth_anything3": C(OTHER, "Depth Anything 3", ["depth_anything_3_mono_large.safetensors"]),
    "lotus_depth": C(OTHER, "Lotus depth estimator", ["lotus-depth-d-v1-1.safetensors"]),
    "trellis2_model": C(OTHER, "TRELLIS.2 model", ["trellis_2_int8_convrot.safetensors"]),
    "flux2_klein_base_9b_int8": C(OTHER, "FLUX.2 Klein base 9B (int8)", ["flux-2-klein-base-9b_int8_convrot.safetensors"]),
    "flux2_klein9b_empty_prompt": C(OTHER, "FLUX.2 Klein 9B empty-prompt embedding", ["flux-2-klein-9b_empty_prompt.safetensors"]),
    "marigold_base": C(OTHER, "Qwen-Image-Edit 2509 int8 (Marigold base)", ["qwen_image_edit_2509_int8_convrot.safetensors"]),
    "marigold_conditioning": C(OTHER, "Marigold v2 task conditioning embedding",
                               ["marigold_v2_depth_conditioning.safetensors", "marigold_v2_normals_conditioning.safetensors", "marigold_v2_albedo_conditioning.safetensors"]),
    "minimax_h3_fl2va": C(OTHER, "MiniMax H3 FL2VA base model", ["minimax_h3_fl2va_pruned_int8_convrot.safetensors"]),
    "minimax_h3_ref2va": C(OTHER, "MiniMax H3 Ref2VA base model", ["minimax_h3_ref2va_pruned_int8_convrot.safetensors"]),
    "z_image_turbo_model": C(OTHER, "Z-Image-Turbo base model", ["z_image_turbo_bf16.safetensors"]),
}

# ----------------------------------------------------------------------------------------------
# Families
# ----------------------------------------------------------------------------------------------
LOADERS = {"diffusion_models": "UNETLoader", "checkpoints": "CheckpointLoaderSimple", "loras": "LoraLoaderModelOnly",
           "upscale_models": "UpscaleModelLoader", "text_encoders": "CLIPLoader", "latent_upscale_models": "LatentUpscaleModelLoader"}


def R(key, required=True, when=None, unless=None, note="", default=None, prefer=None):
    """A family's use of a component.  when: regexes that must ALL match the context; unless: ANY excludes.
    default: filename that is the default for this family; prefer: [[regex, filename], ...] first match wins."""
    return {"key": key, "required": required, "when": list(when or []), "unless": list(unless or []),
            "note": note, "default": default, "prefer": [list(p) for p in (prefer or [])]}


def F(fid, label, kind, *, main_folder="diffusion_models", loader=None, cls="family", self_contained=False, notes="",
      aliases=(), main=(), comps=(), extras=(), patterns=(), repos=(), pair=False, aio=True):
    return {"id": fid, "label": label, "kind": kind, "classification": cls, "main_folder": main_folder,
            "loader": loader if loader is not None else LOADERS.get(main_folder), "self_contained": self_contained,
            "notes": notes, "aliases": list(aliases), "main": list(main), "components": list(comps),
            "extras": list(extras), "patterns": list(patterns), "repos": list(repos), "pair": pair, "aio": aio}


def SELF(fid, label, kind="image", *, notes="", aliases=(), main=(), extras=(), patterns=(), repos=(), main_folder="checkpoints"):
    return F(fid, label, kind, main_folder=main_folder, cls="self_contained", self_contained=True, notes=notes,
             aliases=aliases, main=main, extras=extras, patterns=patterns, repos=repos)


def API(fid, label, notes, aliases=()):
    return F(fid, label, "api", main_folder=None, loader=None, cls="api_only", notes=notes, aliases=aliases)


def UNSUPPORTED(fid, label, notes, aliases=()):
    return F(fid, label, "unknown", main_folder=None, loader=None, cls="unsupported_in_comfyui", notes=notes, aliases=aliases)


WAN_UMT5 = R("umt5_xxl")
WAN21_VAE = R("wan21_vae")
WAN21_VAE_BF16 = R("wan21_vae", default="Wan2_1_VAE_bf16.safetensors")

FAMILIES = [
    # ================================ Stable Diffusion & SDXL lineage (self-contained) =============
    SELF("sd1", "Stable Diffusion 1.x", notes="Full checkpoints include the text encoder and VAE.", aliases=["SD1", "sd15"]),
    SELF("sd2", "Stable Diffusion 2.x", notes="Full checkpoints include the text encoder and VAE.", aliases=["SD2"]),
    SELF("sdxl", "SDXL", notes="Full checkpoints include both text encoders and the VAE. Revision workflows also use CLIP Vision G.",
         aliases=["SDXL Turbo", "SDXL Refiner"], main=["sd_xl_base_1.0.safetensors", "sd_xl_refiner_1.0.safetensors", "sd_xl_turbo_1.0_fp16.safetensors"],
         extras=["clip_vision_g.safetensors"], repos=["stabilityai/stable-diffusion-xl-base-1.0", "stabilityai/sdxl-turbo"]),
    SELF("pony", "Pony Diffusion (SDXL)", notes="SDXL-based full checkpoints."),
    SELF("illustrious", "Illustrious (SDXL)", notes="SDXL-based full checkpoints."),
    SELF("noobai", "NoobAI (SDXL)", notes="SDXL-based full checkpoints."),
    SELF("playground_v2", "Playground v2 / v2.5", notes="SDXL-architecture full checkpoints."),
    SELF("stable_cascade", "Stable Cascade", notes="Use the ComfyUI stage B + stage C checkpoints (each includes its text encoder/VAE)."),
    SELF("sd3", "Stable Diffusion 3 / 3.5", notes="Official SD3/3.5 checkpoints include CLIP-G, CLIP-L and T5 (sd3.5_*_fp8_scaled). "
         "A diffusion-only SD3 file needs clip_g, clip_l and t5xxl from the SD3.5 repo.",
         aliases=["SD3.5", "sd35"], main=["sd3.5_large_fp8_scaled.safetensors"],
         extras=["sd3.5_large_controlnet_blur.safetensors", "sd3.5_large_controlnet_canny.safetensors", "sd3.5_large_controlnet_depth.safetensors",
                 "clip_g.safetensors"],
         repos=["Comfy-Org/stable-diffusion-3.5-fp8"]),
    SELF("svd", "Stable Video Diffusion", "video", notes="SVD checkpoints are self-contained (image-to-video).", main=["svd_xt.safetensors"],
         repos=["stabilityai/stable-video-diffusion-img2vid-xt"]),
    SELF("hunyuan_dit", "Hunyuan-DiT 1.x", notes="ComfyUI loads Hunyuan-DiT all-in-one checkpoints (hunyuan_dit_1.x).",
         aliases=["HunyuanDiT"]),
    SELF("auraflow", "AuraFlow", notes="ComfyUI loads AuraFlow all-in-one checkpoints (aura_flow_0.x includes text encoder and VAE)."),
    SELF("hunyuan3d", "Hunyuan3D 2.x", "3d", notes="Image-to-3D checkpoints (ImageOnlyCheckpointLoader); self-contained.",
         main=["hunyuan_3d_v2.1.safetensors", "hunyuan3d-dit-v2_fp16.safetensors", "hunyuan3d-dit-v2-mv_fp16.safetensors",
               "hunyuan3d-dit-v2-mv-turbo_fp16.safetensors", "hunyuan3d-dit-v2-mini_fp16.safetensors"], patterns=[r"^hunyuan[-_]?3d"]),
    SELF("upscaler", "Image upscaler (ESRGAN-style)", "utility", main_folder="upscale_models",
         notes="Pixel-space upscale models (UpscaleModelLoader); nothing else is needed.", aliases=["Real-ESRGAN", "ESRGAN"],
         main=["RealESRGAN_x4plus.safetensors", "2x-AnimeSharpV4_Fast_RCAN_PU.safetensors", "2x-AnimeSharpV4_RCAN.safetensors",
               "RealESRGAN_x4plus_anime_6B.pth", "4x_foolhardy_Remacri.pth"],
         patterns=[r"esrgan|(?<![a-z])[248]x[-_]|ultrasharp|remacri|nmkd"]),
    F("other", "Other / unknown base model", "unknown", main_folder=None, loader=None, cls="generic",
      notes="Civitai's catch-all base model: nothing is known about what it needs.", aliases=["None"]),

    # ================================ FLUX ========================================================
    F("flux1", "FLUX.1", "image",
      notes="Diffusion-only files need CLIP-L + T5-XXL + the FLUX VAE. flux1-dev-fp8 / flux1-schnell-fp8 style all-in-one checkpoints need nothing.",
      aliases=["FLUX", "FLUX.1 Kontext", "FLUX.1 Krea", "flux1", "Flux Kontext", "Flux Krea"],
      main=["flux1-dev.safetensors", "flux1-schnell.safetensors", "flux1-dev-fp8.safetensors", "flux1-schnell-fp8.safetensors",
            "flux1-dev-kontext_fp8_scaled.safetensors", "flux1-krea-dev_fp8_scaled.safetensors", "flux1-fill-dev.safetensors",
            "flux1-canny-dev.safetensors", "flux.1-fill-dev-OneReward-transformer_fp8.safetensors"],
      comps=[R("clip_l"), R("t5xxl", prefer=[[r"kontext", "t5xxl_fp8_e4m3fn_scaled.safetensors"]]), R("flux_ae")],
      extras=["flux1-redux-dev.safetensors", "sigclip_vision_patch14_384.safetensors", "flux1-depth-dev-lora.safetensors",
              "uso-flux1-dit-lora-v1.safetensors", "uso-flux1-projector-v1.safetensors", "removal_timestep_alpha-2-1740.safetensors",
              "lotus-depth-d-v1-1.safetensors"],
      patterns=[r"^flux1[-_.]|^flux\.1[-_]|flux1[-_]?(dev|schnell|kontext|krea|fill|canny|depth)"],
      repos=["Comfy-Org/flux1-dev", "Comfy-Org/flux1-schnell", "Comfy-Org/flux1-kontext-dev_ComfyUI", "Comfy-Org/FLUX.1-Krea-dev_ComfyUI",
             "black-forest-labs/FLUX.1-dev", "black-forest-labs/FLUX.1-schnell", "black-forest-labs/FLUX.1-Kontext-dev", "black-forest-labs/FLUX.1-Krea-dev"]),
    F("flux2_dev", "FLUX.2 Dev", "image", aliases=["FLUX.2 Dev"],
      main=["flux2_dev_fp8mixed.safetensors"],
      comps=[R("mistral3_flux2"), R("flux2_vae"), R("flux2_turbo_lora", required=False)],
      patterns=[r"^flux2[-_]dev|^flux[-_.]?2[-_]dev"], repos=["Comfy-Org/flux2-dev", "black-forest-labs/FLUX.2-dev"]),
    F("flux2_klein_4b", "FLUX.2 Klein 4B", "image", aliases=["FLUX.2 Klein", "Flux.2 Klein 4B base", "flux2 klein"],
      main=["flux-2-klein-4b.safetensors", "flux-2-klein-base-4b.safetensors", "flux-2-klein-4b-fp8.safetensors", "flux-2-klein-base-4b-fp8.safetensors"],
      comps=[R("qwen3_4b"), R("flux2_vae")],
      patterns=[r"flux[-_.]?2[-_]klein[-_](base[-_])?4b"],
      repos=["Comfy-Org/flux2-klein", "black-forest-labs/FLUX.2-klein-4b-fp8", "black-forest-labs/FLUX.2-klein-base-4b-fp8",
             "black-forest-labs/FLUX.2-klein-4B", "black-forest-labs/FLUX.2-klein-base-4B"]),
    F("flux2_klein_9b", "FLUX.2 Klein 9B", "image", aliases=["Flux.2 Klein 9B base"],
      main=["flux-2-klein-9b-fp8.safetensors", "flux-2-klein-base-9b-fp8.safetensors", "flux-2-klein-9b-kv-fp8.safetensors"],
      comps=[R("qwen3_8b"), R("flux2_vae")],
      patterns=[r"flux[-_.]?2[-_]klein[-_](base[-_])?9b"],
      repos=["Comfy-Org/flux2-klein-9B", "black-forest-labs/FLUX.2-klein-9b-fp8", "black-forest-labs/FLUX.2-klein-base-9b-fp8",
             "black-forest-labs/FLUX.2-klein-9b-kv-fp8", "black-forest-labs/FLUX.2-klein-9B"]),
    F("flux3_klein", "FLUX.3 Klein", "image", aliases=["FLUX 3 Image", "Flux.3 Klein base", "flux3 klein", "Flux.3", "Flux 3"],
      main=["flux3-image-klein-int8-convrot.safetensors", "flux3-image-klein-base-int8-convrot.safetensors"],
      comps=[R("qwen3vl_4b"), R("flux2_vae"), R("flux3_prompt_upsampler", required=False)],
      patterns=[r"flux[-_.]?3[-_](image[-_])?klein"], repos=["black-forest-labs/flux-3-image-klein-comfy"]),
    F("ultratex", "UltraTex (FLUX.2 Klein 9B texturing)", "3d", main_folder="loras",
      notes="Texture-generation LoRAs on FLUX.2 Klein base 9B.",
      main=["ultratex_flux2_klein_9b_albedo_lora_bf16.safetensors", "ultratex_flux2_klein_9b_metallic_roughness_lora_bf16.safetensors"],
      comps=[R("flux2_klein_base_9b_int8"), R("flux2_klein9b_distill_lora"), R("flux2_klein9b_empty_prompt"), R("ultratex_vae"), R("birefnet")],
      patterns=[r"^ultratex"], repos=["Comfy-Org/UltraTex"]),

    # ================================ Wan =========================================================
    F("wan21", "Wan 2.1", "video",
      notes="I2V / FLF2V / Fun / camera models also need CLIP Vision H. VACE uses the same text encoder and VAE.",
      aliases=["Wan2.1", "Wan", "Wan Video", "wan 2.1", "Wan VACE", "Wan Fun", "Wan-Alpha"],
      main=["wan2.1_t2v_1.3B_fp16.safetensors", "wan2.1_t2v_14B_fp8_scaled.safetensors", "wan2.1_i2v_480p_14B_fp16.safetensors",
            "wan2.1_flf2v_720p_14B_fp16.safetensors", "wan2.1_vace_1.3B_fp16.safetensors", "wan2.1_vace_14B_fp16.safetensors",
            "wan2.1_fun_camera_v1.1_1.3B_bf16.safetensors", "wan2.1_fun_camera_v1.1_14B_bf16.safetensors",
            "wan2.1_fun_control_1.3B_bf16.safetensors", "wan2.1_fun_inp_1.3B_bf16.safetensors",
            "Wan2_1-I2V-ATI-14B_fp8_e4m3fn.safetensors", "Wan21-WanMove_fp8_scaled_e4m3fn_KJ.safetensors"],
      comps=[WAN_UMT5, WAN21_VAE,
             R("clip_vision_h", when=[I2V + r"|(?<![a-z])ati(?![a-z])|wanmove|wan[-_]?move"]),
             R("wan21_lightx2v_t2v", required=False, when=[r"14b"], unless=[I2V + r"|vace|1\.3b"]),
             R("wan21_lightx2v_i2v", required=False, when=[I2V + r"|wanmove"]),
             R("wan21_causvid_14b", required=False, when=[r"vace"], unless=[r"1\.3b"]),
             R("wan21_causvid_1_3b", required=False, when=[r"vace", r"1\.3b"])],
      extras=["wan_alpha_2.1_rgba_lora.safetensors", "wan_alpha_2.1_vae_alpha_channel.safetensors", "wan_alpha_2.1_vae_rgb_channel.safetensors"],
      patterns=[r"^wan[-_ ]?2[._]?1[-_]", r"^wan21[-_]", r"wan2_1-", r"^wan_alpha"],
      repos=["Comfy-Org/Wan_2.1_ComfyUI_repackaged", "Wan-AI/Wan2.1-T2V-14B", "Wan-AI/Wan2.1-I2V-14B-480P", "Wan-AI/Wan2.1-I2V-14B-720P",
             "Wan-AI/Wan2.1-T2V-1.3B", "Kijai/WanVideo_comfy"]),
    F("wan22_5b", "Wan 2.2 TI2V 5B", "video", notes="The 5B model uses the Wan 2.2 VAE (not the 2.1 VAE).",
      aliases=["wan2.2 5b", "wan 2.2 ti2v"],
      main=["wan2.2_ti2v_5B_fp16.safetensors", "wan2.2_fun_control_5B_bf16.safetensors", "wan2.2_fun_inpaint_5B_bf16.safetensors"],
      comps=[WAN_UMT5, R("wan22_vae")],
      patterns=[r"wan2[._]?2[-_].*5b", r"ti2v[-_]?5b"], repos=["Wan-AI/Wan2.2-TI2V-5B"]),
    F("wan22_a14b", "Wan 2.2 14B", "video",
      notes="Wan 2.2 A14B ships as a high-noise and a low-noise model; both are needed. It uses the Wan 2.1 VAE. "
            "The ComfyUI templates use no CLIP Vision for Wan 2.2 I2V.",
      aliases=["Wan2.2", "wan 2.2 14b", "wan2.2 a14b", "Wan 2.2 Fun", "Wan 2.2 S2V"],
      main=["wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors", "wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors",
            "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors", "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors",
            "wan2.2_fun_camera_high_noise_14B_fp8_scaled.safetensors", "wan2.2_fun_camera_low_noise_14B_fp8_scaled.safetensors",
            "wan2.2_fun_control_high_noise_14B_fp8_scaled.safetensors", "wan2.2_fun_control_low_noise_14B_fp8_scaled.safetensors",
            "wan2.2_fun_inpaint_high_noise_14B_fp8_scaled.safetensors", "wan2.2_fun_inpaint_low_noise_14B_fp8_scaled.safetensors",
            "wan2.2_s2v_14B_fp8_scaled.safetensors"],
      comps=[WAN_UMT5, WAN21_VAE,
             R("wav2vec2_large_en", when=[r"s2v|sound|speech"]),
             R("wan22_lightx2v_i2v_high", required=False, when=[I2V], unless=[ONLY_LOW]),
             R("wan22_lightx2v_i2v_low", required=False, when=[I2V], unless=[ONLY_HIGH, r"s2v"]),
             R("wan22_lightx2v_t2v_high", required=False, unless=[I2V, ONLY_LOW]),
             R("wan22_lightx2v_t2v_low", required=False, unless=[I2V, ONLY_HIGH, r"s2v"])],
      patterns=[r"wan2[._]?2[-_](t2v|i2v|fun|s2v).*14b", r"wan2[._]?2.*(high|low)[-_]?noise", r"a14b"],
      repos=["Comfy-Org/Wan_2.2_ComfyUI_Repackaged", "Wan-AI/Wan2.2-T2V-A14B", "Wan-AI/Wan2.2-I2V-A14B", "Wan-AI/Wan2.2-S2V-14B"],
      pair=True),
    F("wan_bernini_r", "Bernini-R (Wan 2.2 editing)", "video", aliases=["Bernini-R", "bernini"],
      notes="High-noise + low-noise pair on Wan 2.2 14B.",
      main=["wan2.2_bernini_r_high_noise_fp8_scaled.safetensors", "wan2.2_bernini_r_low_noise_fp8_scaled.safetensors"],
      comps=[WAN_UMT5, WAN21_VAE_BF16, R("wan21_lightx2v_t2v", required=False)],
      patterns=[r"bernini"], repos=["Comfy-Org/Bernini-R"], pair=True),
    F("wan_dancer", "Wan Dancer", "video", aliases=["Wan-Dancer", "wan dancer"],
      notes="Uses a global and a local 14B model together.",
      main=["wan2.2_dancer_14b_global_fp8_scaled.safetensors", "wan2.2_dancer_14b_local_fp8_scaled.safetensors"],
      comps=[R("umt5_xxl", default="umt5_xxl_fp16.safetensors"), WAN21_VAE_BF16, R("clip_vision_h"), R("wan21_lightx2v_i2v", required=False)],
      patterns=[r"dancer"], repos=["Comfy-Org/Wan-Dancer"]),
    F("wan_animate2", "Wan Animate 2", "video", aliases=["Wan Animate", "Wan Animate 2", "wan-animate"],
      main=["wan_animate_2_int8_convrot.safetensors", "wan_animate_2_distill_int8_convrot.safetensors"],
      comps=[WAN_UMT5, WAN21_VAE_BF16, R("clip_vision_h"), R("wan21_lightx2v_i2v", required=False, unless=[r"distill"])],
      patterns=[r"wan[-_]?animate"], repos=["Comfy-Org/Wan-Animate-2"]),
    F("scail2", "SCAIL-2 (Wan 2.1 character replacement)", "video", aliases=["SCAIL-2", "scail"],
      main=["wan2.1_14B_SCAIL_2_fp16.safetensors", "wan2.1_14B_SCAIL_2_int8_convrot.safetensors"],
      comps=[WAN_UMT5, WAN21_VAE_BF16, R("clip_vision_h"), R("scail2_dpo_lora", required=False, note="Optional quality LoRA used by the template."),
             R("wan21_lightx2v_i2v", required=False), R("sam31", required=False, note="Used by the template to mask the character.")],
      patterns=[r"scail"], repos=["Comfy-Org/SCAIL-2"]),
    F("infinitetalk", "Wan 2.1 InfiniteTalk", "video", aliases=["Wan2.1 InfiniteTalk", "InfiniteTalk"],
      main=["Wan2_1-I2V-14B-480p_fp8_e4m3fn_scaled_KJ.safetensors"],
      comps=[R("infinitetalk_patch"), R("wav2vec2_chinese"), WAN_UMT5, WAN21_VAE_BF16, R("wan21_lightx2v_i2v", required=False)],
      patterns=[r"infinite[-_]?talk"], repos=["Kijai/WanVideo_comfy_fp8_scaled"]),
    F("humo", "HuMo (Wan-based talking video)", "video", aliases=["HuMo"],
      main=["humo_17B_fp8_e4m3fn.safetensors"],
      comps=[WAN_UMT5, WAN21_VAE, R("whisper_large_v3"), R("wan21_lightx2v_i2v", required=False)],
      patterns=[r"^humo"], repos=["Comfy-Org/HuMo_ComfyUI"]),
    F("chronoedit", "ChronoEdit 14B", "image", aliases=["ChronoEdit", "Nvidia"],
      main=["chrono_edit_14B_fp16.safetensors"],
      comps=[WAN_UMT5, WAN21_VAE, R("clip_vision_h"), R("chronoedit_distill_lora", required=False)],
      patterns=[r"chrono[-_]?edit"]),
    F("causal_forcing", "Causal Forcing (Wan 2.1 I2V)", "video", aliases=["causal-forcing", "causal forcing"],
      main=["causal_forcing-framewise.safetensors"], comps=[WAN_UMT5, WAN21_VAE],
      patterns=[r"causal[-_]?forcing"], repos=["TalmajM/causal_forcing_framewise_ComfyUI_repackaged"]),
    F("joyai_image_edit", "JoyAI Image Edit", "image", aliases=["JoyAI Image Edit", "JoyAI", "joyimage"],
      main=["joyai_image_edit_int8_convrot.safetensors"], comps=[R("qwen3vl_8b_joyimage"), WAN21_VAE],
      patterns=[r"joyai|joyimage"], repos=["Comfy-Org/JoyAI-Image-Edit"]),

    # ================================ LTX ==========================================================
    F("ltxv", "LTX-Video 0.9.x", "video", main_folder="checkpoints",
      notes="LTX-Video 0.9.x checkpoints include the VAE; the T5-XXL text encoder is separate.",
      aliases=["LTX-0.9.5", "LTX Video", "ltx-video"],
      main=["ltx-video-2b-v0.9.safetensors", "ltx-video-2b-v0.9.5.safetensors"], comps=[R("t5xxl")],
      patterns=[r"ltx[-_]?video|ltxv[-_]?0\.9|ltx[-_]?v?0\.9"], repos=["Lightricks/LTX-Video"]),
    F("ltx2", "LTX-2 19B", "video", main_folder="checkpoints",
      notes="LTX-2 checkpoints include the video/audio VAEs; the Gemma 3 text encoder is separate.",
      aliases=["LTX-2", "Lightricks", "ltx 2"],
      main=["ltx-2-19b-dev-fp8.safetensors", "ltx-2-19b-dev.safetensors", "ltx-2-19b-distilled.safetensors"],
      comps=[R("gemma3_12b"), R("ltx2_spatial_upscaler", required=False, note="Optional second stage (2x latent upscale)."),
             R("ltx2_distilled_lora", required=False, unless=[r"distilled"])],
      extras=["ltx-2-19b-lora-camera-control-dolly-left.safetensors", "ltx-2-19b-ic-lora-canny-control.safetensors",
              "ltx-2-19b-ic-lora-depth-control.safetensors", "ltx2-squish.safetensors", "lotus-depth-d-v1-1.safetensors",
              "vae-ft-mse-840000-ema-pruned.safetensors", "gemma-3-12b-it-abliterated_lora_rank64_bf16.safetensors"],
      patterns=[r"^ltx[-_]?2[-_]19b|^ltx-2-"], repos=["Lightricks/LTX-2", "Comfy-Org/ltx-2"]),
    F("ltx23", "LTX-2.3 22B", "video", main_folder="checkpoints",
      notes="LTX-2.3 checkpoints include the VAEs; the Gemma 3 text encoder is separate.",
      aliases=["LTX-2.3", "ElevenLabs", "ltx 2.3"],
      main=["ltx-2.3-22b-dev-fp8.safetensors", "ltx-2.3-22b-distilled-fp8.safetensors"],
      comps=[R("gemma3_12b"), R("ltx23_spatial_upscaler", required=False, note="Optional second stage (2x latent upscale)."),
             R("ltx23_distilled_lora", required=False, unless=[r"distilled"]),
             R("gemma3_abliterated_lora", required=False)],
      extras=["ltx-2.3-id-lora-talkvid-3k.safetensors", "ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors",
              "ltx-2.3-22b-ic-lora-ingredients-0.9.safetensors", "ltx2.3-transition.safetensors", "moge_2_vitl_normal_fp16.safetensors"],
      patterns=[r"ltx[-_]?2\.3|ltx_2\.3"], repos=["Lightricks/LTX-2.3", "Lightricks/LTX-2.3-fp8", "Comfy-Org/ltx-2.3"]),
    F("ltx25", "LTX-2.5 22B", "video",
      notes="LTX-2.5 ships the transformer, video VAE, audio VAE and two Gemma 4 text encoders as separate files.",
      aliases=["LTX-2.5", "ltx 2.5"],
      main=["ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors"],
      comps=[R("gemma4_12b_ltx25"), R("gemma4_e2b"), R("ltx25_video_vae"), R("ltx25_audio_vae"),
             R("ltx25_spatial_upscaler", required=False, note="Optional second stage (2x latent upscale).")],
      patterns=[r"ltx[-_]?2\.5"], repos=["Lightricks/LTX-2.5"]),

    # ================================ Hunyuan / Kandinsky ========================================
    F("hunyuan_video", "HunyuanVideo 1.0", "video", aliases=["Tencent", "hunyuanvideo"],
      main=["hunyuan_video_t2v_720p_bf16.safetensors"],
      comps=[R("clip_l"), R("llava_llama3"), R("hunyuan_video_vae")],
      patterns=[r"hunyuan[-_]?video(?![-_]?1\.5)(?!15)"], repos=["Comfy-Org/HunyuanVideo_repackaged", "tencent/HunyuanVideo"]),
    F("hunyuan_video15", "HunyuanVideo 1.5", "video", aliases=["Hunyuan Video 1.5", "hunyuanvideo1.5", "hyv15"],
      main=["hunyuanvideo1.5_720p_t2v_fp16.safetensors", "hunyuanvideo1.5_720p_i2v_fp16.safetensors"],
      comps=[R("qwen25_vl_7b"), R("byt5_glyph"), R("hunyuan_video15_vae"), R("sigclip_384", when=[I2V]),
             R("hyv15_sr", required=False), R("hyv15_latent_upsampler", required=False, note="Used with the 1080p super-resolution stage.")],
      patterns=[r"hunyuan[-_]?video[-_]?1\.5|hunyuanvideo15"], repos=["Comfy-Org/HunyuanVideo_1.5_repackaged", "tencent/HunyuanVideo-1.5"]),
    F("capybara", "Capybara (HunyuanVideo 1.5 edit)", "video", aliases=["Capybara"],
      main=["capybara_v0.1.safetensors"],
      comps=[R("qwen25_vl_7b", default="qwen_2.5_vl_7b.safetensors"), R("byt5_glyph"), R("hunyuan_video15_vae"),
             R("sigclip_384", unless=[r"t2i|text.?to.?image"])],
      patterns=[r"capybara"]),
    F("hunyuan_image21", "HunyuanImage 2.1", "image", aliases=["HunyuanImage 2.1", "Hunyuan Image 2.1"],
      main=["hunyuanimage2.1_fp8_e4m3fn.safetensors", "hunyuanimage2.1_distilled_fp8_e4m3fn.safetensors"],
      comps=[R("qwen25_vl_7b"), R("byt5_glyph"), R("hunyuan_image21_vae"),
             R("hunyuan_image21_refiner", required=False), R("hunyuan_image21_refiner_vae", required=False, note="Needed only with the refiner.")],
      patterns=[r"hunyuan[-_]?image[-_]?2\.1|hunyuanimage2\.1"], repos=["Comfy-Org/HunyuanImage_2.1_ComfyUI", "tencent/HunyuanImage-2.1"]),
    F("kandinsky5", "Kandinsky 5 Lite", "video", aliases=["Kandinsky", "Kandinsky 5"],
      notes="Video models use the HunyuanVideo VAE; the image model uses the FLUX VAE.",
      main=["kandinsky5lite_t2v_sft_5s.safetensors", "kandinsky5lite_i2v_5s.safetensors", "kandinsky5lite_t2i.safetensors"],
      comps=[R("qwen25_vl_7b"), R("clip_l"), R("hunyuan_video_vae", unless=[r"t2i"]), R("flux_ae", when=[r"t2i"])],
      patterns=[r"kandinsky"], repos=["kandinskylab/Kandinsky-5.0-T2V-Lite-sft-5s"]),

    # ================================ Qwen image line =============================================
    F("qwen_image", "Qwen-Image / Qwen-Image-Edit", "image",
      aliases=["Qwen-Image", "Qwen-Image-Edit", "Qwen-Image 2512", "Qwen Image Edit 2511", "qwen image"],
      main=["qwen_image_fp8_e4m3fn.safetensors", "qwen_image_2512_fp8_e4m3fn.safetensors", "qwen_image_edit_fp8_e4m3fn.safetensors",
            "qwen_image_edit_2509_fp8_e4m3fn.safetensors", "qwen_image_edit_2511_fp8mixed.safetensors", "qwen_image_edit_2511_bf16.safetensors",
            "qwen_image_edit_2511_int8_convrot.safetensors"],
      comps=[R("qwen25_vl_7b"), R("qwen_image_vae"),
             R("qwen_lightning", required=False, unless=[EDIT, r"2512"]),
             R("qwen_lightning_2512", required=False, when=[r"2512"], unless=[EDIT]),
             R("qwen_edit_lightning", required=False, when=[EDIT], unless=[r"2509|2511"]),
             R("qwen_edit_2509_lightning", required=False, when=[r"2509"]),
             R("qwen_edit_2511_lightning", required=False, when=[r"2511"])],
      extras=["Qwen-Image-InstantX-ControlNet-Union.safetensors", "Qwen-Image-InstantX-ControlNet-Inpainting.safetensors",
              "Qwen-Image-2512-Fun-Controlnet-Union-2602.safetensors", "qwen_image_canny_diffsynth_controlnet.safetensors",
              "qwen_image_union_diffsynth_lora.safetensors", "Qwen-Edit-2509-Multiple-angles.safetensors",
              "Qwen-Image-Edit-2509-Anything2RealAlpha.safetensors", "Qwen-Image-Edit-2509-Light-Migration.safetensors",
              "Qwen-Image-Edit-2509-Relight.safetensors", "qwen-image-edit-2511-multiple-angles-lora.safetensors", "QWEN_EDIT_ACTION_V1.safetensors",
              "Qwen_Image_Edit_2511-SYSTMS_INFL8.safetensors", "Wuli-Qwen-Image-2512-Turbo-LoRA-2steps-V1.0-bf16.safetensors",
              "qwen-360-diffusion-2512-int8-bf16-v2.safetensors", "illustration-1.0-qwen-image.safetensors", "gummycandy_qwen.safetensors",
              "lotus-depth-d-v1-1.safetensors", "vae-ft-mse-840000-ema-pruned.safetensors"],
      patterns=[r"^qwen[-_]image(?![-_]?2\.1)(?![-_]layered)", r"qwen[-_]?image[-_]?(edit|2512|2509|2511)"],
      repos=["Comfy-Org/Qwen-Image_ComfyUI", "Comfy-Org/Qwen-Image-Edit_ComfyUI", "Qwen/Qwen-Image", "Qwen/Qwen-Image-Edit"]),
    F("qwen_image_layered", "Qwen-Image-Layered", "image", aliases=["Qwen-Image-Layered"],
      main=["qwen_image_layered_bf16.safetensors", "qwen_image_layered_control_bf16.safetensors"],
      comps=[R("qwen25_vl_7b"), R("qwen_image_layered_vae")],
      patterns=[r"qwen[-_]image[-_]layered"], repos=["Comfy-Org/Qwen-Image-Layered_ComfyUI", "DiffSynth-Studio/Qwen-Image-Layered-Control"]),
    F("qwen_image21", "Qwen Image 2.1", "image", aliases=["Qwen Image 2.1", "qwen image 2.1", "qwen2.1"],
      main=["qwen_image_2.1_int8_convrot.safetensors", "qwen_image_2.1_turbo_int8_convrot.safetensors"],
      comps=[R("qwen3vl_8b"), R("qwen_image21_vae"),
             R("qi21_pe_t2i", required=False, unless=[EDIT]), R("qi21_pe_i2i", required=False, when=[EDIT])],
      patterns=[r"qwen[-_]?image[-_]?2\.1"], repos=["Comfy-Org/Qwen-Image-2.1"]),
    F("firered_edit", "FireRed Image Edit 1.1", "image", aliases=["FireRed Image Edit 1.1", "FireRed"],
      main=["FireRed-Image-Edit-1.1-transformer.safetensors"],
      comps=[R("qwen25_vl_7b"), R("qwen_image_vae"), R("firered_lightning", required=False)],
      patterns=[r"firered"], repos=["FireRedTeam/FireRed-Image-Edit-1.1-ComfyUI"]),
    F("marigold_v2", "Marigold v2 (depth / normals / albedo)", "utility", main_folder="loras", aliases=["Marigold v2", "marigold"],
      notes="Task LoRAs on Qwen-Image-Edit 2509; each task has its own conditioning embedding and VAE.",
      main=["marigold_v2_depth_log_stage2.safetensors", "marigold_v2_normals.safetensors", "marigold_v2_albedo.safetensors"],
      comps=[R("marigold_base"),
             R("marigold_conditioning", prefer=[[r"normal", "marigold_v2_normals_conditioning.safetensors"], [r"albedo", "marigold_v2_albedo_conditioning.safetensors"]]),
             R("marigold_vae", prefer=[[r"normal", "marigold_v2_normals_vae.safetensors"], [r"albedo", "marigold_v2_albedo_vae.safetensors"]])],
      patterns=[r"marigold"], repos=["Comfy-Org/marigold-v2-0"]),

    # ================================ Z-Image / Lumina / others ===================================
    F("z_image", "Z-Image (Turbo / Base)", "image", aliases=["Z-Image", "Z-Image-Turbo", "Kling 2.6", "zimage"],
      main=["z_image_turbo_bf16.safetensors", "z_image_turbo_int8_convrot.safetensors", "z_image_bf16.safetensors", "z_image_int8_convrot.safetensors"],
      comps=[R("qwen3_4b"), R("flux_ae")],
      extras=["Z-Image-Turbo-Fun-Controlnet-Union.safetensors", "pixel_art_style_z_image_turbo.safetensors", "RealESRGAN_x4plus.safetensors"],
      patterns=[r"z[-_]?image"], repos=["Comfy-Org/z_image_turbo", "Comfy-Org/z_image", "Tongyi-MAI/Z-Image-Turbo"]),
    F("pid_upscale", "PiD latent upscale DiT", "utility", aliases=["PiD"],
      notes="Upscales Z-Image / FLUX latents 1024 -> 4096 in 4 steps.",
      main=["pid_flux1_1024_to_4096_4step_bf16.safetensors"],
      comps=[R("gemma2_2b_elm", default="gemma_2_2b_it_elm_fp8_scaled.safetensors"), R("flux_ae"),
             R("z_image_turbo_model", required=False, note="Base generator used by the template."), R("qwen3_4b", required=False)],
      patterns=[r"^pid[-_]"], repos=["Comfy-Org/PixelDiT"]),
    F("pixeldit", "PixelDiT", "image", aliases=["PixelDiT"],
      main=["pixeldit_1300m_1024px_bf16.safetensors"], comps=[R("gemma2_2b_elm")],
      patterns=[r"pixeldit"]),
    F("lumina2", "Lumina Image 2.0 / Neta Lumina", "image",
      notes="All-in-one checkpoints (NetaYume *_all_in_one, lumina_2) need nothing; diffusion-only files need Gemma 2 2B + the FLUX VAE.",
      aliases=["Lumina 2", "Neta Lumina", "NetaYume", "OmniGen"],
      main=["lumina_2_model_bf16.safetensors", "lumina_2.safetensors", "NetaYumev35_pretrained_all_in_one.safetensors"],
      comps=[R("gemma2_2b"), R("flux_ae")],
      patterns=[r"lumina|neta[-_]?yume|neta[-_]?lumina"], repos=["Comfy-Org/Lumina_Image_2.0_Repackaged", "duongve/NetaYume-Lumina-Image-2.0"]),
    F("chroma", "Chroma", "image", notes="Chroma1-Radiance works in pixel space and needs no VAE.",
      aliases=["chroma radiance"],
      main=["Chroma1-HD-fp8mixed.safetensors", "chroma-radiance-x0.safetensors"],
      comps=[R("t5xxl", default="t5xxl_fp8_e4m3fn_scaled.safetensors"), R("flux_ae", unless=[r"radiance"])],
      patterns=[r"chroma"], repos=["Comfy-Org/Chroma1-HD_repackaged", "Comfy-Org/Chroma1-Radiance_Repackaged", "lodestones/Chroma1-HD"]),
    F("hidream", "HiDream I1 / E1", "image", aliases=["hidream i1", "hidream e1"],
      main=["hidream_i1_dev_fp8.safetensors", "hidream_i1_fast_fp8.safetensors", "hidream_i1_full_fp8.safetensors",
            "hidream_e1_full_bf16.safetensors", "hidream_e1_1_bf16.safetensors"],
      comps=[R("clip_l_hidream"), R("clip_g_hidream"), R("t5xxl", default="t5xxl_fp8_e4m3fn_scaled.safetensors"), R("llama31_8b"), R("flux_ae")],
      patterns=[r"hidream[-_]?(i1|e1)"], repos=["Comfy-Org/HiDream-I1_ComfyUI"]),
    F("hidream_o1", "HiDream-O1", "image", main_folder="checkpoints", aliases=["hidream o1"],
      main=["hidream_o1_image_bf16.safetensors", "hidream_o1_image_dev_fp8_scaled.safetensors"],
      # The checkpoint holds its own text encoder; Gemma only drives the templates' optional prompt rewrite.
      comps=[R("gemma4_e4b", required=False, note="Optional prompt rewrite")], patterns=[r"hidream[-_]?o1"],
      repos=["Comfy-Org/HiDream-O1-Image"]),
    F("anima", "Anima", "image",
      main=["anima-base-v1.0.safetensors", "anima-preview3-base.safetensors"],
      comps=[R("qwen3_06b"), R("qwen_image_vae"), R("anima_turbo_lora", required=False)],
      extras=["anima-lllite-any-test-like-v2.safetensors", "anima-lllite-depth-1.safetensors", "anima-lllite-inpainting-v2.safetensors",
              "depth_anything_3_mono_large.safetensors"],
      patterns=[r"^anima"], repos=["circlestone-labs/Anima", "Comfy-Org/Anima-LLLite"]),
    F("krea2", "Krea 2", "image", aliases=["krea2"],
      main=["krea2_turbo_fp8_scaled.safetensors", "krea2_turbo_int8_convrot.safetensors"],
      comps=[R("qwen3vl_4b", default="qwen3vl_4b_fp8_scaled.safetensors"), R("qwen_image_vae")],
      extras=["krea2_darkbrush.safetensors", "krea2_style_reference.safetensors"],
      patterns=[r"krea[-_]?2"], repos=["Comfy-Org/Krea-2"]),
    F("ernie_image", "ERNIE-Image", "image", aliases=["ERNIE-Image", "ernie image"],
      main=["ernie-image.safetensors", "ernie-image-turbo.safetensors"],
      comps=[R("ministral3_3b"), R("flux2_vae"), R("ernie_prompt_enhancer", required=False, note="Optional prompt enhancer.")],
      patterns=[r"ernie"], repos=["Comfy-Org/ERNIE-Image"]),
    F("lens", "Microsoft Lens", "image",
      main=["lens_bf16.safetensors", "lens_turbo_bf16.safetensors"], comps=[R("gpt_oss_20b"), R("flux2_vae")],
      patterns=[r"^lens[-_]"], repos=["Comfy-Org/Lens"]),
    F("fibo2", "FIBO 2.0", "image", aliases=["Fibo 2.0", "fibo"],
      notes="The ComfyUI templates load two Qwen3-VL encoders (4B + 8B); both are listed as required.",
      main=["fibo2_dev_int8_convrot.safetensors", "fibo2_edit_turbo_int8_convrot.safetensors"],
      comps=[R("qwen3vl_4b", default="qwen3vl_4b_bf16.safetensors"),
             R("qwen3vl_8b", required=False, note="Only for the optional prompt enhancer (the *_pe templates load it as 'Load CLIP (PE)'); FIBO 2 itself encodes with Qwen3-VL 4B."),
             R("flux2_vae")],
      patterns=[r"fibo"], repos=["Comfy-Org/Fibo-2.0"]),
    F("moss_image", "MOSS Image", "image", aliases=["MOSS-Image", "moss"],
      main=["moss_image_base_int8_convrot.safetensors", "moss_image_sft_int8_convrot.safetensors"],
      comps=[R("qwen35_9b"), R("flux2_vae_small"), R("moss_edit_lora", required=False, when=[EDIT])],
      extras=["moss_image_color_depth_control.safetensors", "moge_3_vitg_fp16.safetensors"],
      patterns=[r"moss[-_]?image"], repos=["Comfy-Org/MOSS-Image"]),
    F("mage_flow", "Mage-Flow", "image", aliases=["Mage-Flow", "Mage Flow"],
      main=["mage_flow_int8_convrot.safetensors", "mage_flow_turbo_int8_convrot.safetensors", "mage_flow_edit_int8_convrot.safetensors",
            "mage_flow_edit_turbo_int8_convrot.safetensors"],
      comps=[R("qwen3vl_4b", default="qwen3vl_4b_bf16.safetensors"), R("mage_flow_vae")],
      patterns=[r"mage[-_]?flow"], repos=["Comfy-Org/Mage-Flow"]),
    F("boogu", "Boogu Image", "image",
      main=["boogu_image_turbo_fp8_scaled.safetensors", "boogu_image_edit_fp8_scaled.safetensors", "boogu_image_edit_int8_convrot.safetensors"],
      comps=[R("qwen3vl_8b", default="qwen3vl_8b_fp8_scaled.safetensors"), R("flux_ae")],
      patterns=[r"boogu"], repos=["Comfy-Org/Boogu-Image"]),
    F("ideogram4", "Ideogram 4 (open weights)", "image", aliases=["Ideogram", "Ideogram 4"],
      main=["ideogram4_fp8_scaled.safetensors", "ideogram4_int8_convrot.safetensors"],
      comps=[R("ideogram4_uncond", prefer=[[r"int8", "ideogram4_unconditional_int8_convrot.safetensors"]]),
             R("qwen3vl_8b", default="qwen3vl_8b_fp8_scaled.safetensors"), R("flux2_vae")],
      patterns=[r"ideogram[-_]?4"], repos=["Comfy-Org/Ideogram-4"]),
    F("ming_image", "Ming Image Design", "image", aliases=["Ming Image", "ming"],
      main=["ming_image_0.2_design_int8_convrot.safetensors"],
      comps=[R("ming_te", prefer=[[r"0[._]1", "ming_image_0.1_ling_mini_2.0_int8_convrot.safetensors"]]), R("ming_vae"),
             R("qwen38_27b", required=False, note="Optional prompt enhancer (text-to-image template).", unless=[EDIT])],
      patterns=[r"ming[-_]image(?!.*layer)"], repos=["Comfy-Org/Ming-Image"]),
    F("ming_image_layer", "Ming Image Design Layer", "image", aliases=["Ming Image Layer"],
      main=["ming_image_0.2_design_layer_int8_convrot.safetensors"],
      comps=[R("ming_layer_te", prefer=[[r"0[._]1", "ming_image_0.1_ling_mini_2.0_layer_int8_convrot.safetensors"]]), R("ming_vae")],
      patterns=[r"ming[-_]image.*layer"]),
    F("newbie", "NewBie Image", "image", aliases=["NewBie"],
      main=["NewBie-Image-Exp0.1-bf16.safetensors"], comps=[R("gemma3_4b"), R("jina_clip_v2"), R("flux_ae")],
      patterns=[r"newbie"], repos=["Comfy-Org/NewBie-image-Exp0.1_repackaged"]),
    F("omnigen2", "OmniGen2", "image", aliases=["OmniGen2"],
      main=["omnigen2_fp16.safetensors"], comps=[R("qwen25_vl_3b"), R("flux_ae")],
      patterns=[r"omnigen"], repos=["Comfy-Org/Omnigen2_ComfyUI_repackaged"]),
    F("ovis_image", "Ovis-Image", "image", aliases=["Ovis-Image", "ovis"],
      main=["ovis_image_bf16.safetensors"], comps=[R("ovis25"), R("flux_ae")],
      patterns=[r"ovis"], repos=["Comfy-Org/Ovis-Image"]),
    F("longcat_image", "LongCat Image / Image Edit", "image", aliases=["LongCat", "LongCat Image Edit"],
      main=["longcat_image_bf16.safetensors", "longcat_image_edit_bf16.safetensors"], comps=[R("qwen25_vl_7b"), R("flux_ae")],
      patterns=[r"longcat"], repos=["Comfy-Org/LongCat-Image", "TalmajM/LongCat-Image-Edit_ComfyUI_repackaged"]),
    F("sensenova_u16", "SenseNova U1.6", "image", main_folder="checkpoints", aliases=["SenseNova U1.6", "sensenova"],
      main=["sensenova_u1.6_8b_mot_int8_convrot.safetensors"],
      comps=[R("sensenova_8step_lora", required=False), R("qi21_pe_t2i", required=False, unless=[EDIT]),
             R("qi21_pe_i2i", required=False, when=[EDIT])],
      patterns=[r"sensenova"], repos=["Comfy-Org/SenseNova-U1"]),
    F("pony_v7", "Pony V7 (AuraFlow)", "image", main_folder="checkpoints",
      notes="Pony V7's checkpoint is the AuraFlow transformer only; its text encoder and VAE come from the purplesmartai/pony-v7-base repo "
            "(saved here under clearer names).",
      aliases=["ponyv7"], main=["pony-v7-base.safetensors"], comps=[R("pony_v7_te"), R("pony_v7_vae")],
      patterns=[r"pony[-_]?v7"], repos=["purplesmartai/pony-v7-base"]),
    F("pixart", "PixArt Alpha / Sigma", "image", notes="Diffusion-only transformers; Sigma uses the SDXL VAE, Alpha the SD 1.x VAE.",
      aliases=["PixArt", "PixArt Sigma", "PixArt Alpha"],
      comps=[R("t5xxl"), R("sdxl_vae", unless=[r"alpha|pixart a(?![a-z])"]), R("sd_vae_ft_mse", when=[r"alpha|pixart a(?![a-z])"])],
      patterns=[r"pixart"]),
    F("lotus_depth", "Lotus depth", "utility", aliases=["Lotus"],
      main=["lotus-depth-d-v1-1.safetensors"], comps=[R("sd_vae_ft_mse")],
      patterns=[r"^lotus"], repos=["Comfy-Org/lotus"]),

    # ================================ video (other) ===============================================
    F("mochi", "Mochi 1", "video", notes="All-in-one Mochi checkpoints need nothing; diffusion-only files need T5-XXL + the Mochi VAE.",
      main=["mochi_preview_fp8_scaled.safetensors", "mochi_preview_bf16.safetensors"],
      comps=[R("t5xxl"), R("mochi_vae")], patterns=[r"mochi"], repos=["Comfy-Org/mochi_preview_repackaged", "genmo/mochi-1-preview"]),
    F("cogvideox", "CogVideoX", "video",
      notes="ComfyUI core loads CogVideoX-based models with T5-XXL + the CogVideoX VAE. Many Civitai CogVideoX files target the "
            "ComfyUI-CogVideoXWrapper custom nodes instead.",
      comps=[R("t5xxl"), R("cogvideox_vae")], patterns=[r"cogvideo"]),
    F("void_inpaint", "VOID video inpainting", "video", aliases=["VOID"],
      main=["void_pass1.safetensors"],
      comps=[R("void_pass2"), R("t5xxl"), R("cogvideox_vae"), R("raft_flow"), R("sam31", required=False, note="Used by the template to build masks.")],
      patterns=[r"^void[-_]pass"], repos=["Comfy-Org/void-model"]),
    F("minimax_h3", "MiniMax H3 (video)", "video", aliases=["MiniMax H3", "minimax h3 video", "h3"],
      main=["minimax_h3_fl2va_pruned_int8_convrot.safetensors", "minimax_h3_ref2va_pruned_int8_convrot.safetensors"],
      comps=[R("qwen3vl_32b_h3"), R("minimax_h3_video_vae", prefer=[[r"t2i|image", "minimax_h3_video_vae_fp16.safetensors"]]),
             R("minimax_h3_audio_vae", unless=[r"t2i"]),
             R("minimax_h3_fl2v_turbo", required=False, unless=[r"ref2v|r2v|reference"]),
             R("minimax_h3_ref2v_turbo", required=False, when=[r"ref2v|r2v|reference"])],
      extras=["minimax_h3_fun_controlnet_union_pruned_int8_convrot.safetensors", "sdpose_wholebody_fp16.safetensors",
              "rt_detr_v4-x-hgnet_fp16.safetensors"],
      patterns=[r"minimax[-_]h3[-_](fl2va|ref2va|fun|video|audio)", r"^minimax[-_]h3(?![-_]image)"], repos=["Comfy-Org/MiniMax-H3"]),
    F("fasth3", "FastH3 (distilled MiniMax H3)", "video", aliases=["FastH3", "FastVideo FastH3", "FastH3 OmniRef"],
      main=["fastvideo_fasth3_8step_v2_pruned_int8_convrot.safetensors", "fasth3_omniref_8step_pruned_int8_convrot.safetensors"],
      comps=[R("qwen3vl_32b_h3"), R("minimax_h3_video_vae"), R("minimax_h3_audio_vae")],
      patterns=[r"fasth3"], repos=["FastVideo/FastVideo-FastH3-Comfy", "FastVideo/FastH3-OmniRef-Comfy"]),
    F("pika_h3", "Pika H3 Flex (LoRA on MiniMax H3)", "video", main_folder="loras", aliases=["Pika H3 Flex", "pika h3"],
      main=["pika_h3_flex_fl2va_v1_bf16.safetensors", "pika_h3_flex_ref2va_v1_bf16.safetensors"],
      comps=[R("minimax_h3_fl2va", unless=[r"ref2v"]), R("minimax_h3_ref2va", when=[r"ref2v"]), R("qwen3vl_32b_h3"),
             R("minimax_h3_video_vae"), R("minimax_h3_audio_vae")],
      patterns=[r"pika[-_]h3"]),
    F("p_h3_image", "P-Image (Pruna, MiniMax H3)", "image", main_folder="loras", aliases=["P-H3-Image", "P-Image"],
      main=["p-image-oss_lora_bf16.safetensors"],
      comps=[R("minimax_h3_fl2va"), R("p_image_te"), R("p_image_vae"), R("p_image_pe", required=False, note="Optional prompt upsampler.")],
      patterns=[r"p[-_]image[-_]oss"], repos=["PrunaAI/P-Image-OSS-Comfy"]),
    F("minimax_h3_image", "MiniMax H3 Image", "image", aliases=["MiniMax H3 Image", "h3 image"],
      main=["minimax_h3_image_pruned_int8_convrot.safetensors"],
      comps=[R("qwen3vl_32b_h3", default="qwen3vl_32b_minimax_h3_int8_convrot.safetensors"), R("minimax_h3_image_vae"),
             R("qwen35_9b", required=False, note="Optional prompt enhancer used by the templates.")],
      extras=["h3_image_character_swap_v1.safetensors"],
      patterns=[r"minimax[-_]h3[-_]image"], repos=["Comfy-Org/MiniMax-H3-Image"]),

    # ================================ audio ========================================================
    F("ace_step15", "ACE-Step 1.5", "audio",
      notes="ACE-Step 1.5 AIO checkpoints need nothing; split diffusion models need the two Qwen encoders and the 1.5 VAE.",
      aliases=["ACE-Step", "ACE-Step 1.5", "acestep", "ace step"],
      main=["acestep_v1.5_turbo.safetensors", "acestep_v1.5_xl_base_bf16.safetensors", "acestep_v1.5_xl_sft_bf16.safetensors",
            "acestep_v1.5_xl_turbo_bf16.safetensors", "ace_step_1.5_turbo_aio.safetensors"],
      comps=[R("ace15_qwen06b"), R("ace15_lm", prefer=[[r"xl|4b", "qwen_4b_ace15.safetensors"]]), R("ace15_vae")],
      patterns=[r"ace[-_]?step[-_]?(v)?1[._]5|acestep[-_]v1\.5"], repos=["Comfy-Org/ace_step_1.5_ComfyUI_files"]),
    SELF("ace_step1", "ACE-Step 1.0", "audio", notes="ACE-Step 1.0 3.5B checkpoints are all-in-one.",
         aliases=["ACE-Step 1"], main=["ace_step_v1_3.5b.safetensors"], patterns=[r"ace[-_]?step[-_]?v1[-_]3\.5b"],
         repos=["Comfy-Org/ACE-Step_ComfyUI_repackaged"]),
    F("stable_audio_open", "Stable Audio Open 1.0", "audio", main_folder="checkpoints", aliases=["Stable Audio Open"],
      main=["stable-audio-open-1.0.safetensors"], comps=[R("t5_base")],
      patterns=[r"stable[-_]audio[-_]open"], repos=["Comfy-Org/stable-audio-open-1.0_repackaged"]),
    F("stable_audio3", "Stable Audio 3", "audio", main_folder="checkpoints", aliases=["Stable Audio", "Stable Audio 3"],
      main=["stable_audio_3_medium.safetensors", "stable_audio_3_medium_base.safetensors"], comps=[R("qwen35_2b"), R("t5gemma")],
      patterns=[r"stable[-_]audio[-_]3"], repos=["Comfy-Org/stable-audio-3"]),
    F("yue2", "YuE2", "audio", main_folder="checkpoints",
      main=["yue2_3b_int8_convrot.safetensors"], comps=[R("sheetsage2", required=False, when=[r"cover"], note="Needed for music covers.")],
      patterns=[r"yue2"], repos=["Comfy-Org/YuE2"]),
    F("minimax_music3", "MiniMax Music 3", "audio", aliases=["MiniMax Music"],
      main=["minimax_music3_dit_fp16.safetensors"], comps=[R("minimax_music3_te"), R("minimax_music3_vae")],
      patterns=[r"minimax[-_]music"], repos=["Comfy-Org/MiniMax-Music-3"]),

    # ================================ 3D ============================================================
    F("pixal3d", "Pixal3D", "3d", aliases=["Pixal3D"],
      main=["pixal3d_int8_convrot.safetensors", "pixal3d_multiview_int8_convrot.safetensors"],
      comps=[R("dino_v3_l_naf"), R("trellis2_shape_vae"), R("trellis2_texture_vae"), R("birefnet"),
             R("trellis2_model", unless=[r"multi.?view"]), R("moge2", required=False, unless=[r"multi.?view"])],
      patterns=[r"pixal3d"], repos=["Comfy-Org/Pixal3D"]),
    F("trellis2", "TRELLIS.2", "3d", aliases=["TRELLIS.2", "trellis"],
      main=["trellis_2_int8_convrot.safetensors"],
      comps=[R("dino_v3_l_naf"), R("trellis2_shape_vae"), R("trellis2_texture_vae"), R("birefnet")],
      patterns=[r"trellis"], repos=["Comfy-Org/TRELLIS.2"]),
    F("triposplat", "TripoSplat", "3d", aliases=["TripoSplat"],
      main=["triposplat_fp16.safetensors"],
      comps=[R("dino_v3_vit_h"), R("flux2_vae"), R("triposplat_vae"), R("birefnet")],
      patterns=[r"triposplat"], repos=["VAST-AI/TripoSplat"]),
    F("idol", "Idol (image to Gaussian splat)", "3d", aliases=["Idol"],
      main=["idol_fp16.safetensors"],
      comps=[R("dino_v3_vit_h", default="dino_v3_vit_h_bf16.safetensors"), R("flux2_vae"), R("idol_vae"), R("birefnet")],
      patterns=[r"^idol[-_]"], repos=["Comfy-Org/Idol"]),

    # ================================ utilities ====================================================
    F("birefnet", "BiRefNet background removal", "utility", main_folder="background_removal", loader="", aliases=["BiRefNet"],
      main=["birefnet.safetensors"], patterns=[r"birefnet"], repos=["Comfy-Org/BiRefNet"]),
    F("rmbg3", "RMBG 3.0 background removal", "utility", aliases=["RMBG 3.0", "rmbg"],
      main=["rmbg3_int8_convrot.safetensors"], comps=[R("qwen3vl_4b"), R("flux2_vae")],
      patterns=[r"rmbg"], repos=["briaai/RMBG-3.0-Comfy"]),
    F("sam3", "SAM 3 segmentation", "utility", main_folder="checkpoints", aliases=["SAM3", "SAM 3"],
      main=["sam3.1_multiplex_fp16.safetensors"], patterns=[r"^sam3"], repos=["Comfy-Org/sam3.1"]),
    F("sam3d_body", "SAM 3D Body", "3d", main_folder="detection", loader="", aliases=["SAM 3D Body"],
      main=["sam_3d_body_dinov3_bf16.safetensors"],
      comps=[R("rt_detr", default="rt_detr_v4-x-hgnet_fp32.safetensors"), R("sam31"), R("moge2")],
      patterns=[r"sam[-_]3d[-_]body"], repos=["Comfy-Org/sam-3d-body"]),
    F("sdpose", "SDPose-OOD pose estimation", "utility", main_folder="checkpoints", aliases=["SDPose-OOD", "SDPose"],
      main=["sdpose_wholebody_fp16.safetensors"],
      comps=[R("rt_detr", required=False, note="Person detector for multi-person images/video.")],
      patterns=[r"sdpose"], repos=["Comfy-Org/SDPose"]),
    F("depth_anything3", "Depth Anything 3", "utility", main_folder="geometry_estimation", loader="", aliases=["Depth Anything v3"],
      main=["depth_anything_3_mono_large.safetensors"], patterns=[r"depth[-_]anything"], repos=["Comfy-Org/Depth-Anything-3"]),
    F("moge", "MoGe geometry estimation", "utility", main_folder="geometry_estimation", loader="", aliases=["MoGe"],
      main=["moge_2_vitl_normal_fp16.safetensors", "moge_3_vitg_fp16.safetensors"], patterns=[r"^moge"], repos=["Comfy-Org/MoGe"]),
    F("film", "FILM frame interpolation", "utility", main_folder="frame_interpolation", loader="", aliases=["FILM", "RIFE"],
      main=["film_net_fp16.safetensors"], patterns=[r"film[-_]net"], repos=["Comfy-Org/frame_interpolation"]),
    F("seedvr2", "SeedVR2 upscaler", "utility", aliases=["SeedVR2"],
      main=["seedvr2_3b_int8_convrot.safetensors", "seedvr2_7b_int8_convrot.safetensors"], comps=[R("seedvr2_vae")],
      patterns=[r"seedvr"], repos=["Comfy-Org/SeedVR2"]),
    F("relayvsr", "RelayVSR video upscaler", "utility", aliases=["RelayVSR"],
      main=["relayvsr_x2_lightx2v_int8_convrot.safetensors", "relayvsr_x4_int8_convrot.safetensors"],
      comps=[R("relayvsr_vae", prefer=[[r"x4", "relayvsr_flash_vae_x4_fp32.safetensors"]])],
      patterns=[r"relayvsr"], repos=["Comfy-Org/RelayVSR"]),
    F("wevisone", "WeVisOne-VL segmentation", "utility", main_folder="text_encoders", aliases=["WeVisOne-VL"],
      main=["wevisone_vl_2b_int8_convrot.safetensors"], patterns=[r"wevisone"], repos=["Comfy-Org/WeVisOne-VL"]),
    F("gemma4_llm", "Gemma 4 (text generation)", "llm", main_folder="text_encoders", aliases=["Gemma 4"],
      main=["gemma4_e4b_it_int8_convrot.safetensors"], repos=["Comfy-Org/gemma-4"]),
    F("qwen35_llm", "Qwen3.5 (text generation)", "llm", main_folder="text_encoders", aliases=["Qwen3.5"],
      main=["qwen3.5_9b_w4a8_gptq.safetensors"], repos=["Comfy-Org/Qwen3.5"]),
    F("qwen3_llm", "Qwen 3 / Qwen3-VL (text generation)", "llm", main_folder="text_encoders", aliases=["Qwen 3.0"],
      main=["qwen_3_4b.safetensors", "qwen3vl_8b_int8_convrot.safetensors"], repos=["Comfy-Org/Qwen3-VL"]),

    # ================================ API-only / unsupported ======================================
    API("wan_api", "Wan 2.5 / 2.6 / 2.7 / 3.0 (API)", "Wan 2.5 and later run only through ComfyUI's API nodes; there are no local weights.",
        aliases=["Wan2.5", "Wan2.6", "Wan2.7", "Wan3.0"]),
    API("flux_api", "FLUX.3 / FLUX 3 Video / FLUX.2 Pro (API)",
        "FLUX.3 [pro/max], FLUX 3 Video and FLUX.2 Pro/Flex are API-only in ComfyUI. The open FLUX.3 weights are 'Flux.3 Klein'.",
        aliases=["FLUX 3 Video", "FLUX 3.1 Image", "FLUX.2"]),
    API("grok_api", "Grok Imagine (API)", "xAI Grok Imagine is API-only.", aliases=["Grok Imagine Image 2.0", "Grok Imagine Video"]),
    API("reve_api", "Reve (API)", "Reve is API-only."),
    API("mai_api", "Microsoft MAI Image (API)", "MAI Image is API-only in ComfyUI.", aliases=["Mai Image 2.6"]),
    API("happyhorse_api", "HappyHorse (API)", "HappyHorse video is API-only.", aliases=["HappyHorse 1.0", "HappyHorse 1.1"]),
    API("muse_api", "Meta Muse Image (API)", "Muse Image is API-only."),
    API("sonilo_api", "Sonilo (API)", "Sonilo audio is API-only."),
    API("qwen_api", "Qwen Image 3.0 (API)",
        "Qwen Image 3.0 Pro is API-only in ComfyUI. Civitai uploads under 'Qwen 3' are mostly prompt workflows.",
        aliases=["Qwen Image 3.0 Pro"]),
    API("ideogram_api", "Ideogram 4.5 / 4.6 (API)", "Only Ideogram 4.0 has open weights; later versions are API-only."),
    API("krea_api", "Krea 3 (API)", "Krea 3 is API-only."),
    API("kling_api", "Kling (API)", "Kling is API-only.", aliases=["Kling 3.0", "Kling 4.0", "Kling O1", "Kling O3"]),
    API("seedance_api", "Seedance (API)", "Seedance is API-only.", aliases=["Seedance 2.0", "Seedance 2.5", "Seedance1.0 Pro"]),
    API("seedream_api", "Seedream (API)", "Seedream is API-only.",
        aliases=["Seedream 4.0", "Seedream 4.5", "Seedream 5.0", "Seedream 5.0 Pro", "Seedream 5.5", "Seed 2.0"]),
    API("seed_audio_api", "Seed Audio (API)", "Seed Audio is API-only.", aliases=["Seed Audio 1.0", "Seed Audio 1.5"]),
    API("openai_api", "OpenAI image / Sora (API)", "OpenAI GPT Image and Sora are API-only.",
        aliases=["GPT Image 2", "GPT Image 2.5", "GPT Image 2.6", "ChatGPT", "Sora"]),
    API("google_api", "Google Gemini / Imagen / Veo / Nano Banana (API)", "Google image and video models are API-only.",
        aliases=["Google", "Google Gemini Image", "Gemini Omni 1.1 Flash", "Gemini Omni 1.2 Flash", "Gemini-2.5-Flash", "Gemini-3.1-Pro",
                 "Gemini-3.1-flash-lite", "Gemini3 Pro Image Preview", "Gemini Decision 1", "Nano Banana 2", "Veo"]),
    API("vidu_api", "Vidu (API)", "Vidu is API-only.", aliases=["Vidu", "Vidu Q2", "Vidu Q3", "Vidu Q4"]),
    API("tripo_api", "Tripo 3D (API)", "Tripo 3D generation is API-only.", aliases=["Tripo P1", "Tripo P2"]),
    API("api_other", "Other API-only services", "ComfyUI API nodes for hosted services; there are no local weights.",
        aliases=["BRIA", "Breeze Blue", "ByteDance", "Claude", "Creatify Aurora 2.0", "Crystal Upscaler", "Fish Audio", "FlashVSR",
                 "Genjutsu 1.0", "HY Image 3.5", "HeyGen", "HeyGen Avatar 6", "HeyGen Decision 1", "HeyGen Voice 1.0", "HitPaw", "Hy4",
                 "Kimi K3", "Luma", "Luma UNI-1", "MAGI-2", "Magnific", "Meshy", "MiniMax", "Mirelo", "OmniHuman 2.0", "OpenRouter",
                 "P-Video-2", "Patina", "Pika", "PixVerse", "Pruna P-Video", "Quiver", "Recraft", "Reimagine", "Rodin", "Runway",
                 "SwitchX", "Sync 3", "Topaz", "TypeSafe Jev", "VEED", "WaveSpeed", "Haiper"]),
    UNSUPPORTED("kolors", "Kolors", "Kolors needs the ChatGLM3 text encoder, which ComfyUI core does not support; use the "
                "ComfyUI-KwaiKolorsWrapper / MZ-Kolors custom nodes."),
    UNSUPPORTED("odor", "ODOR", "A novelty 'olfactory' base model distributed as archives; not a ComfyUI model."),
    UNSUPPORTED("polygen", "PolyGen", "No ComfyUI support and no published weights known."),
]

# Civitai BaseModel -> (family id, context added to rule matching, [[regex, family id], ...] routes on version/file name)
BASE_MODELS = {
    "Anima": ("anima", "", []), "AuraFlow": ("auraflow", "", []), "Chroma": ("chroma", "", []), "CogVideoX": ("cogvideox", "", []),
    "Ernie": ("ernie_image", "", []),
    "Flux.1 S": ("flux1", "schnell", []), "Flux.1 D": ("flux1", "dev", []), "Flux.1 Krea": ("flux1", "krea", []),
    "Flux.1 Kontext": ("flux1", "kontext", []), "Flux.2 D": ("flux2_dev", "", []),
    "Flux.2 Klein 9B": ("flux2_klein_9b", "", []), "Flux.2 Klein 9B-base": ("flux2_klein_9b", "base", []),
    "Flux.2 Klein 4B": ("flux2_klein_4b", "", []), "Flux.2 Klein 4B-base": ("flux2_klein_4b", "base", []),
    # Community uploads under "Flux.3" (LoRAs, workflows) run on the open Flux.3 Klein weights.
    "Flux.3": ("flux3_klein", "", []), "Flux.3 Klein": ("flux3_klein", "", []),
    "Flux.3 Klein-base": ("flux3_klein", "base", []),
    "MOSS Image": ("moss_image", "", []), "Fibo 2.0": ("fibo2", "", []), "Fibo 2.0 Turbo": ("fibo2", "turbo", []),
    "Flux 3 Video": ("flux_api", "", []), "Grok": ("grok_api", "", []), "HappyHorse": ("happyhorse_api", "", []),
    "HiDream": ("hidream", "", []), "HiDream-O1": ("hidream_o1", "", []), "Hunyuan 1": ("hunyuan_dit", "", []),
    "Hunyuan Video": ("hunyuan_video", "", [[r"1[._]5|hunyuanvideo15|hyv15", "hunyuan_video15"]]),
    "Ideogram 4.0": ("ideogram4", "", []), "Ideogram 4.5": ("ideogram_api", "", []), "Ideogram 4.6": ("ideogram_api", "", []),
    "Boogu": ("boogu", "", []), "Illustrious": ("illustrious", "", []), "Imagen4": ("google_api", "", []),
    "Kolors": ("kolors", "", []), "Krea 2": ("krea2", "", []), "Krea 2 Turbo": ("krea2", "turbo", []), "Krea 3": ("krea_api", "", []),
    "LTXV": ("ltxv", "", []), "LTXV2": ("ltx2", "", []), "LTXV 2.3": ("ltx23", "", []), "LTXV 2.5": ("ltx25", "", []),
    "Lens": ("lens", "", []), "Lumina": ("lumina2", "", []), "MageFlow": ("mage_flow", "", []), "MAI": ("mai_api", "", []),
    "Mochi": ("mochi", "", []), "Nano Banana": ("google_api", "", []), "NoobAI": ("noobai", "", []), "ODOR": ("odor", "", []),
    "OpenAI": ("openai_api", "", []), "Upscaler": ("upscaler", "", []), "Other": ("other", "", []),
    "PixArt a": ("pixart", "alpha", []), "PixArt E": ("pixart", "sigma", []), "Playground v2": ("playground_v2", "", []),
    "Pony": ("pony", "", []), "Pony V7": ("pony_v7", "", []),
    "Qwen": ("qwen_image", "", [[r"layered", "qwen_image_layered"], [r"2\.1|qwen21", "qwen_image21"]]),
    "Qwen 2": ("qwen_image21", "", []), "Qwen 2.1": ("qwen_image21", "", []), "Qwen 3": ("qwen_api", "", []),
    "Stable Cascade": ("stable_cascade", "", []),
    "SD 1.4": ("sd1", "", []), "SD 1.5": ("sd1", "", []), "SD 1.5 LCM": ("sd1", "", []), "SD 1.5 Hyper": ("sd1", "", []),
    "SD 2.0": ("sd2", "", []), "SD 2.0 768": ("sd2", "", []), "SD 2.1": ("sd2", "", []), "SD 2.1 768": ("sd2", "", []),
    "SD 2.1 Unclip": ("sd2", "", []),
    "SD 3": ("sd3", "", []), "SD 3.5": ("sd3", "", []), "SD 3.5 Large": ("sd3", "", []), "SD 3.5 Large Turbo": ("sd3", "", []),
    "SD 3.5 Medium": ("sd3", "", []),
    "SDXL 0.9": ("sdxl", "", []), "SDXL 1.0": ("sdxl", "", []), "SDXL 1.0 LCM": ("sdxl", "", []), "SDXL Lightning": ("sdxl", "", []),
    "SDXL Hyper": ("sdxl", "", []), "SDXL Turbo": ("sdxl", "", []), "SDXL Distilled": ("sdxl", "", []),
    "Reve": ("reve_api", "", []), "Muse Image": ("muse_api", "", []), "Seedream": ("seedream_api", "", []),
    "SVD": ("svd", "", []), "SVD XT": ("svd", "", []), "Sora 2": ("openai_api", "", []), "Veo 3": ("google_api", "", []),
    "Gemini Omni": ("google_api", "", []),
    "Wan Video": ("wan21", "", [[r"2[._]2.*5b|ti2v", "wan22_5b"], [r"2[._]2", "wan22_a14b"]]),
    "Wan Video 1.3B t2v": ("wan21", "", []), "Wan Video 14B t2v": ("wan21", "", []),
    "Wan Video 14B i2v 480p": ("wan21", "", []), "Wan Video 14B i2v 720p": ("wan21", "", []),
    "Wan Video 2.2 TI2V-5B": ("wan22_5b", "", []), "Wan Video 2.2 I2V-A14B": ("wan22_a14b", "", []),
    "Wan Video 2.2 T2V-A14B": ("wan22_a14b", "", []),
    "Wan Video 2.5 T2V": ("wan_api", "", []), "Wan Video 2.5 I2V": ("wan_api", "", []), "Wan Image 2.7": ("wan_api", "", []),
    "Wan Video 2.7": ("wan_api", "", []), "Wan Video 3.0": ("wan_api", "", []),
    "ZImageTurbo": ("z_image", "turbo", []), "ZImageBase": ("z_image", "base", []),
    "Ming Image Design 0.1": ("ming_image", "0.1", []), "Ming Image Design Layer 0.1": ("ming_image_layer", "0.1", []),
    "Vidu Q1": ("vidu_api", "", []), "MiniMax H3": ("minimax_h3", "", [[r"fasth3", "fasth3"], [r"pika", "pika_h3"]]),
    "MiniMax H3 Image": ("minimax_h3_image", "", []), "Kling": ("kling_api", "", []), "Seedance": ("seedance_api", "", []),
    "ACE Audio": ("ace_step15", "", [[r"3\.5b|v1[-_]3|ace[-_ ]?step[-_ ]?v?1(?:\.0)?(?![._]?5)(?![0-9])", "ace_step1"]]),
    "MiniMax Music 3": ("minimax_music3", "", []), "YuE2": ("yue2", "", []), "Sonilo": ("sonilo_api", "", []),
    "Seed Audio": ("seed_audio_api", "", []), "PolyGen": ("polygen", "", []), "Tripo": ("tripo_api", "", []),
    "Hunyuan3D": ("hunyuan3d", "", []), "Pixal3D": ("pixal3d", "", []), "Trellis.2": ("trellis2", "", []),
}

# Template family tags whose files span several families (vendor tags, mixed API templates): tag -> family id.
# Every other tag must resolve through a family's aliases.
TAG_OVERRIDES = {
    "FLUX": "flux1", "FLUX.1": "flux1", "FLUX.2": "flux_api", "Google Gemini": "wan22_a14b", "Nano Banana Pro": "flux2_dev", "GPT-Image-2.6": "flux2_dev",
    "Seedream": "seedream_api", "Grok": "grok_api", "Nano Banana": "google_api", "Kling": "kling_api", "Gemini Omni": "google_api",
    "OmniGen": "omnigen2", "Stability": "sd3", "SD1.5": "sd1", "Tencent": "hunyuan_video", "Hunyuan Video": "hunyuan_video",
    "Muse Image": "muse_api", "Sonilo": "sonilo_api", "Wan": "wan21", "MiniMax H3": "minimax_h3",
    "Qwen": "qwen_image", "Hunyuan3D": "hunyuan3d", "SDXL": "sdxl", "SVD": "svd", "Chroma": "chroma", "HiDream": "hidream",
    "Anima": "anima", "Boogu": "boogu", "Lens": "lens", "Krea 2": "krea2", "YuE2": "yue2", "MiniMax Music 3": "minimax_music3",
    "MiniMax H3 Image": "minimax_h3_image", "Tripo": "tripo_api", "Krea 3": "krea_api", "OpenAI": "openai_api",
}

# Template files that are not model companions of any family (none at the moment).  filename -> reason
IGNORED_TEMPLATE_FILES = {
}

# Official Civitai mirrors (CivitaiOfficial / Comfy-Org uploads).  Each version is fetched live; every file whose sha256
# matches a catalog variant (or whose stem matches a component) becomes a Civitai alternative of that component.
CIVITAI_MIRROR_VERSIONS = [
    1500885, 1501088, 1500927,          # Wan 2.1 official: wan_2.1_vae, clip_vision_h, umt5 fp8 scaled
    2056931,                            # Wan 2.2: wan2.2_vae
    2110009, 2110105,                   # Qwen-Image: qwen_image_vae, qwen_2.5_vl_7b fp8
    1314172, 1588452, 1314144, 1314474,  # Hunyuan Video: llava_llama3, clip_l, hunyuan_video_vae
    3085020,                            # Qwen3 4B text encoder (bf16 / fp8_mixed / fp4_mixed)
    3082569,                            # T5-XXL
    3082524,                            # CLIP-L
    3082494,                            # FLUX.1 AE
    3082557, 3082279,                   # Qwen3-VL 8B / 4B
    2982375, 2982336,                   # Lens: FLUX.2 VAE, GPT-OSS TE
    3366607, 3354438,                   # Qwen Image 2.1 VAE / TE
    3358077, 3358078, 3358107,          # Ming Image TE (layer, design), VAE
    2442439, 2635223,                   # Z-Image Turbo / Base (ae)
    3409867, 3409868,                   # MOSS Image (qwen3.5 9b)
    3216500, 3463368,                   # MiniMax H3 / H3 Image
    3352534,                            # Qwen Image 2.1
    3220143, 3220250,                   # LTX 2.5
    3407486, 3407485,                   # Flux.3 Klein
    3337846, 3225593,                   # YuE2, MiniMax Music 3
    3050010, 3049541, 3049824,          # Boogu
    3355635, 3355753,                   # Ming Image Design / Layer
    3246186,                            # Ideogram 4
    3172044, 3172043,                   # Mage-Flow
]

# ----------------------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------------------
PREC_PATTERNS = [
    (r"int8[_-]convrot", "int8_convrot"), (r"nvfp4[_-]awq", "nvfp4_awq"), (r"nvfp4", "nvfp4"), (r"mxfp8", "mxfp8"),
    (r"fp4[_-]mixed", "fp4_mixed"), (r"w4a8[_-]gptq", "w4a8_gptq"), (r"w4a8", "w4a8"),
    (r"fp8[_-]e4m3fn[_-]scaled|fp8[_-]scaled(?:[_-]e4m3fn)?", "fp8_scaled"), (r"fp8[_-]?mixed", "fp8_mixed"),
    (r"fp8[_-]e4m3fn", "fp8_e4m3fn"), (r"fp8", "fp8"), (r"bf16", "bf16"), (r"fp16", "fp16"), (r"fp32", "fp32"), (r"int8", "int8"),
]
_PREC_TOKEN = (r"(?:int8[_-]convrot|nvfp4(?:[_-]awq)?|mxfp8|fp4[_-]mixed|w4a8(?:[_-]gptq)?|fp8[_-]e4m3fn[_-]scaled|"
               r"fp8[_-]scaled(?:[_-]e4m3fn)?|fp8[_-]?mixed|fp8[_-]e4m3fn|fp8|bf16|fp16|fp32|int8|kj)")


def precision_of(filename):
    if filename in PRECISION_OVERRIDES:
        return PRECISION_OVERRIDES[filename]
    s = filename.lower()
    for pat, label in PREC_PATTERNS:
        if re.search(rf"(?:^|[_.\-]){pat}(?=$|[_.\-])", s):
            return label
    return "default"


def norm_stem(filename):
    s = os.path.basename(filename).lower()
    s = re.sub(r"\.(safetensors|sft|ckpt|pt|pth|bin|gguf)$", "", s)
    prev = None
    while prev != s:
        prev = s
        s = re.sub(rf"[_.\-]{_PREC_TOKEN}(?=$|[_.\-])", "", s)
    return s.strip("_.-")


def norm_key(text):
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def parse_hf_url(url):
    p = urllib.parse.urlparse(url)
    if p.netloc not in ("huggingface.co", "www.huggingface.co", "hf.co"):
        return None
    parts = [urllib.parse.unquote(x) for x in p.path.strip("/").split("/")]
    if len(parts) < 5 or parts[2] not in ("resolve", "blob"):
        return None
    return {"repo": f"{parts[0]}/{parts[1]}", "revision": parts[3], "path": "/".join(parts[4:])}


def resolve_url(repo, revision, path):
    return f"{HF}/{repo}/resolve/{revision}/{urllib.parse.quote(path)}"


def log(msg):
    print(msg, file=sys.stderr)


# ----------------------------------------------------------------------------------------------
# HTTP with an on-disk cache
# ----------------------------------------------------------------------------------------------
HF_TOKEN = (os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or "").strip() or None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


class Net:
    def __init__(self, cache_path, offline=False, refresh=False):
        self.cache_path = cache_path
        self.offline = offline
        self.cache = {}
        if cache_path and os.path.exists(cache_path) and not refresh:
            try:
                with open(cache_path, encoding="utf-8") as fh:
                    self.cache = json.load(fh)
            except Exception:
                self.cache = {}

    def save(self):
        if self.cache_path:
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.cache, fh, sort_keys=True)
            os.replace(tmp, self.cache_path)

    def _req(self, method, url, timeout=40):
        headers = {"User-Agent": UA, "Accept": "application/json"}
        # HF_TOKEN (or HUGGING_FACE_HUB_TOKEN) lets the build read hashes of gated repos whose license the token's
        # account has accepted. Sent to huggingface.co only; redirects are never followed (_NoRedirect).
        if HF_TOKEN and urllib.parse.urlsplit(url).hostname in ("huggingface.co", "www.huggingface.co", "hf.co"):
            headers["Authorization"] = f"Bearer {HF_TOKEN}"
        req = urllib.request.Request(url, method=method, headers=headers)
        try:
            resp = _OPENER.open(req, timeout=timeout)
            status, headers, body = resp.status, dict(resp.headers), (resp.read() if method == "GET" else b"")
        except urllib.error.HTTPError as e:
            status, headers = e.code, dict(e.headers or {})
            try:
                body = e.read() if method == "GET" else b""
            except Exception:
                body = b""
        return status, {k.lower(): v for k, v in headers.items()}, body

    def head_hf(self, repo, revision, path):
        """HEAD a resolve URL, following repo-rename 307s. Returns a result dict (cached)."""
        ck = f"HEAD {repo}@{revision}:{path}"
        cached = self.cache.get(ck)
        was_gated = bool(cached and (cached.get("status") == "gated" or cached.get("gated_repo")))
        # With a token, re-check entries that were gated without one (their hash was masked).
        if cached and not (HF_TOKEN and cached.get("status") == "gated" and not self.offline):
            return cached
        if self.offline:
            return {"status": "uncached"}
        cur_repo, cur_path, hops = repo, path, 0
        out = {"status": "error"}
        while hops < 5:
            hops += 1
            try:
                status, h, _ = self._req("HEAD", resolve_url(cur_repo, revision, cur_path))
            except Exception as e:  # network error: do not cache
                return {"status": "error", "error": str(e)}
            if status in (301, 307, 308) and h.get("location", "").startswith("/"):
                loc = urllib.parse.unquote(h["location"].split("?")[0])
                m = re.match(r"^/([^/]+/[^/]+)/resolve/([^/]+)/(.+)$", loc)
                if m:
                    cur_repo, cur_path = m.group(1), m.group(3)
                    continue
            if status in (200, 302, 303, 307) and (h.get("x-linked-size") or h.get("content-length")):
                size = h.get("x-linked-size") or h.get("content-length")
                etag = (h.get("x-linked-etag") or h.get("etag") or "").strip('"').lower()
                sha = etag if re.fullmatch(r"[0-9a-f]{64}", etag) else None
                out = {"status": "ok", "repo": cur_repo, "path": cur_path, "size": int(size), "sha256": sha}
                if was_gated:
                    out["gated_repo"] = True  # still needs a token + accepted license to download
            elif status in (401, 403):
                out = {"status": "gated", "repo": cur_repo, "path": cur_path, "code": status}
            elif status == 404:
                out = {"status": "missing", "repo": cur_repo, "path": cur_path}
            else:
                out = {"status": "error", "code": status}
            break
        if out["status"] in ("ok", "missing", "gated"):
            self.cache[ck] = out
        return out

    def get_json(self, url):
        ck = f"GET {url}"
        if ck in self.cache:
            return self.cache[ck]
        if self.offline:
            return None
        hops, cur = 0, url
        while hops < 5:
            hops += 1
            try:
                status, h, body = self._req("GET", cur)
            except Exception as e:
                log(f"  ! GET {cur}: {e}")
                return None
            if status in (301, 302, 307, 308) and h.get("location"):
                cur = urllib.parse.urljoin(cur, h["location"])
                continue
            break
        if status != 200:
            log(f"  ! GET {url}: HTTP {status}")
            if status == 404:
                self.cache[ck] = None
            return None
        try:
            data = json.loads(body.decode("utf-8"))
        except Exception:
            return None
        self.cache[ck] = data
        return data


# ----------------------------------------------------------------------------------------------
# template parsing
# ----------------------------------------------------------------------------------------------
def default_templates_dir():
    pats = [os.path.expanduser("~/ComfyUI-Installs/ComfyUI/ComfyUI/.venv/lib/python3*/site-packages/comfyui_workflow_templates_json/templates")]
    try:
        import importlib.util
        spec = importlib.util.find_spec("comfyui_workflow_templates_json")
        if spec and spec.submodule_search_locations:
            pats.insert(0, os.path.join(list(spec.submodule_search_locations)[0], "templates"))
    except Exception:
        pass
    for p in pats:
        hits = sorted(glob.glob(p))
        if hits:
            return hits[-1]
    return None


def extract_template_models(templates_dir):
    out = []

    def walk(obj, tname):
        if isinstance(obj, dict):
            if "type" in obj and isinstance(obj.get("properties"), dict):
                for m in obj["properties"].get("models") or []:
                    if isinstance(m, dict) and m.get("name") and m.get("url"):
                        out.append({"template": tname, "node": obj.get("type"), "name": m["name"], "url": m["url"],
                                    "directory": m.get("directory"), "hash": m.get("hash"), "hash_type": m.get("hash_type")})
            for v in obj.values():
                walk(v, tname)
        elif isinstance(obj, list):
            for v in obj:
                walk(v, tname)

    for f in sorted(os.listdir(templates_dir)):
        if not f.endswith(".json") or f.startswith("index"):
            continue
        try:
            with open(os.path.join(templates_dir, f), encoding="utf-8") as fh:
                walk(json.load(fh), f[:-5])
        except Exception as e:
            log(f"  ! template {f}: {e}")
    return out


def templates_version(templates_dir):
    """Version of the comfyui_workflow_templates_json package the templates came from (None if unknown)."""
    if not templates_dir:
        return None
    site = os.path.dirname(os.path.dirname(os.path.abspath(templates_dir)))
    hits = sorted(glob.glob(os.path.join(site, "comfyui_workflow_templates_json-*.dist-info")))
    if hits:
        return os.path.basename(hits[-1])[len("comfyui_workflow_templates_json-"):-len(".dist-info")]
    return None


def load_index(templates_dir):
    p = os.path.join(templates_dir, "index.json")
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


# ----------------------------------------------------------------------------------------------
# build
# ----------------------------------------------------------------------------------------------
def _previous_hf_hashes(path):
    """{(repo, path): {"size", "sha256"}} for Hugging Face variants of an existing catalog.json (or {})."""
    try:
        with open(path, encoding="utf-8") as fh:
            old = json.load(fh)
    except (OSError, ValueError):
        return {}
    comps = old.get("components") or {}
    out = {}
    for comp in (comps.values() if isinstance(comps, dict) else comps):
        for v in comp.get("variants") or []:
            src = v.get("source") or {}
            if src.get("type") == "hf" and v.get("sha256"):
                out[(src.get("repo"), src.get("path"))] = {"size": v.get("size"), "sha256": v["sha256"],
                                                           "sha256_from": v.get("sha256_from")}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--templates-dir", default=None, help="comfyui_workflow_templates_json/templates folder")
    ap.add_argument("--models-json", default=None, help="pre-extracted template models dump (instead of --templates-dir)")
    ap.add_argument("--inventory", default=None, help="optional {tag: [[dir, file], ...]} inventory to check coverage against")
    ap.add_argument("--enums", default=None, help="Civitai enums JSON file (default: fetch live)")
    ap.add_argument("--civitai-source", default=None, help="Civitai basemodel.constants.ts to cross-check base model names")
    ap.add_argument("--cache", default=os.path.join(tempfile.gettempdir(), "civicomfy_catalog_cache.json"))
    ap.add_argument("--offline", action="store_true", help="use only cached network results")
    ap.add_argument("--refresh", action="store_true", help="ignore the cache")
    ap.add_argument("--out", default=OUT_PATH)
    ap.add_argument("--generated-at", default=None, help="ISO date stored in the catalog (default: today, UTC)")
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    errors, warnings = [], []
    net = Net(args.cache, offline=args.offline, refresh=args.refresh)

    # ---------------- templates
    tdir = args.templates_dir or (None if args.models_json else default_templates_dir())
    if args.models_json:
        with open(args.models_json, encoding="utf-8") as fh:
            tmodels = json.load(fh)
        for e in tmodels:
            e["template"] = e["template"][:-5] if e["template"].endswith(".json") else e["template"]
        index = load_index(tdir) if tdir else []
    elif tdir:
        tmodels = extract_template_models(tdir)
        index = load_index(tdir)
    else:
        log("ERROR: no templates found; pass --templates-dir or --models-json")
        return 2
    log(f"templates: {len(tmodels)} model entries from {tdir or args.models_json}")

    template_files = {}     # filename -> {"directory", "urls": Counter((repo, path)), "hashes": set, "templates": set}
    for e in tmodels:
        hf = parse_hf_url(e["url"])
        rec = template_files.setdefault(e["name"], {"directory": e.get("directory"), "urls": Counter(), "hashes": set(), "templates": set()})
        rec["templates"].add(e["template"])
        if hf:
            rec["urls"][(hf["repo"], hf["path"])] += 1
        else:
            warnings.append(f"non-HF template URL for {e['name']}: {e['url']}")
        if e.get("hash") and (e.get("hash_type") or "sha256").lower() == "sha256":
            rec["hashes"].add(e["hash"].lower())

    tag_files = defaultdict(set)   # tag -> filenames (templates with local weights)
    tag_all = set()
    files_by_template = defaultdict(set)
    for e in tmodels:
        files_by_template[e["template"]].add(e["name"])
    for cat in index:
        for t in cat.get("templates", []):
            for tag in t.get("models") or ["None"]:
                tag_all.add(tag)
                tag_files[tag] |= files_by_template.get(t["name"], set())
    if args.inventory:
        with open(args.inventory, encoding="utf-8") as fh:
            inv = json.load(fh)
        for tag, pairs in inv.items():
            tag_all.add(tag)
            tag_files[tag] |= {p[1] for p in pairs}
    local_tags = sorted(t for t, fs in tag_files.items() if fs)

    def source_for(filename):
        if filename in MANUAL_FILES:
            d, repo, path = MANUAL_FILES[filename]
            return d, repo, path
        rec = template_files.get(filename)
        if not rec or not rec["urls"]:
            return None
        best = sorted(rec["urls"].items(), key=lambda kv: (-kv[1], not kv[0][0].startswith("Comfy-Org/"), kv[0]))[0][0]
        return rec["directory"], best[0], best[1]

    # ---------------- collect every HF file we need
    fam_by_id = {}
    for f in FAMILIES:
        if f["id"] in fam_by_id:
            errors.append(f"duplicate family id {f['id']}")
        fam_by_id[f["id"]] = f
    for f in FAMILIES:
        for ref in f["components"]:
            if ref["key"] not in COMPONENTS:
                errors.append(f"family {f['id']}: unknown component {ref['key']}")
            else:
                files = COMPONENTS[ref["key"]]["files"]
                for fn in [ref["default"]] + [p[1] for p in ref["prefer"]]:
                    if fn and fn not in files:
                        errors.append(f"family {f['id']}: {ref['key']} default/prefer {fn} is not one of its files")
    if errors:
        for e in errors:
            log("ERROR: " + e)
        return 1

    extra_files = set()
    for f in FAMILIES:
        extra_files.update(f["extras"])
    wanted = {}  # filename -> (dir, repo, path)
    for comp in COMPONENTS.values():
        for fn in comp["files"]:
            wanted[fn] = source_for(fn)
    for f in FAMILIES:
        for fn in f["main"] + f["extras"]:
            wanted[fn] = source_for(fn)
    for fn, src in sorted(wanted.items()):
        if src is None:
            errors.append(f"no source (template or MANUAL_FILES) for {fn}")

    tree_cache = {}

    def list_dir(repo, directory):
        key = (repo, directory)
        if key not in tree_cache:
            url = f"{HF}/api/models/{repo}/tree/main" + (f"/{urllib.parse.quote(directory)}" if directory else "")
            data = net.get_json(url)
            tree_cache[key] = [x for x in (data or []) if isinstance(x, dict) and x.get("type") == "file"]
        return tree_cache[key]

    # ---------------- HEAD every resolve URL
    def head(item):
        fn, (d, repo, path) = item
        return fn, net.head_hf(repo, "main", path)

    heads = {}
    items = [(fn, src) for fn, src in sorted(wanted.items()) if src]
    log(f"HEAD {len(items)} Hugging Face files ...")
    with cf.ThreadPoolExecutor(max_workers=args.workers) as ex:
        for fn, res in ex.map(head, items):
            heads[fn] = res
    # a gated copy is a poor default when the templates also point at an open copy of the same file
    for fn, res in sorted(heads.items()):
        if res.get("status") != "gated" or fn in MANUAL_FILES:
            continue
        for (repo, path), _n in sorted((template_files.get(fn) or {}).get("urls", {}).items()):
            alt = net.head_hf(repo, "main", path)
            if alt.get("status") == "ok":
                heads[fn] = alt
                wanted[fn] = (wanted[fn][0], repo, path)
                break
    net.save()

    # ---------------- discover other precisions in the same HF folder (components only)
    alt_candidates = {}  # component key -> [(filename, dir, repo, path)]
    for key, comp in COMPONENTS.items():
        if not comp["auto_alternatives"] or comp["role"] == LORA:   # LoRA siblings are usually other LoRAs, not precisions
            continue
        seen = set(comp["files"])
        stems = {norm_stem(fn) for fn in comp["files"]}
        for fn in comp["files"]:
            h = heads.get(fn) or {}
            if h.get("status") != "ok":
                continue
            directory = os.path.dirname(h["path"])
            for x in list_dir(h["repo"], directory):
                name = os.path.basename(x["path"])
                if name in seen or not name.endswith(".safetensors"):
                    continue
                if norm_stem(name) in stems:
                    seen.add(name)
                    d = wanted[fn][0]
                    alt_candidates.setdefault(key, []).append((name, d, h["repo"], x["path"]))
    alt_items = [(name, (d, repo, path)) for lst in alt_candidates.values() for (name, d, repo, path) in lst]
    log(f"HEAD {len(alt_items)} discovered alternatives ...")
    with cf.ThreadPoolExecutor(max_workers=args.workers) as ex:
        for fn, res in ex.map(head, alt_items):
            heads[fn] = res
    net.save()

    # ---------------- variants
    def hf_variant(fn, d, default):
        h = heads.get(fn) or {}
        st = h.get("status")
        if st not in ("ok", "gated"):
            return None, st
        v = {"filename": fn, "precision": precision_of(fn), "size": h.get("size"), "sha256": h.get("sha256"), "default": default,
             "source": {"type": "hf", "repo": h["repo"], "revision": "main", "path": h["path"]}}
        if h.get("gated_repo"):
            v["gated"] = True
        if st == "gated":
            # gated repo: HEAD needs a token; the tree API still gives the size (the LFS oid is masked)
            v["gated"] = True
            for x in list_dir(h["repo"], os.path.dirname(h["path"])):
                if x.get("path") == h["path"]:
                    v["size"] = x.get("size")
        rec = template_files.get(fn)
        if rec and rec["hashes"] and v["sha256"] and v["sha256"] not in rec["hashes"]:
            warnings.append(f"{fn}: the template hash differs from the chosen HF copy ({h['repo']}); same-named copies differ")
        return v, st

    components_out = {}
    sha_index = defaultdict(list)    # sha256 -> [(component key, variant)]
    stem_index = defaultdict(set)    # norm stem -> component keys
    for key, comp in COMPONENTS.items():
        variants = []
        first_folder = None
        for i, fn in enumerate(comp["files"]):
            src = wanted.get(fn)
            if not src:
                continue
            first_folder = first_folder or src[0]
            v, st = hf_variant(fn, src[0], i == 0)
            if v is None:
                (errors if i == 0 else warnings).append(f"component {key}: {fn} HEAD -> {st}")
                continue
            variants.append(v)
        for (name, d, repo, path) in alt_candidates.get(key, []):
            v, st = hf_variant(name, d, False)
            if v:
                variants.append(v)
        if variants and not any(v["default"] for v in variants):
            variants[0]["default"] = True
        components_out[key] = {"key": key, "role": comp["role"], "label": comp["label"],
                               "folder": comp["folder"] or first_folder, "note": comp["note"], "variants": variants}
        for v in variants:
            if v.get("sha256"):
                sha_index[v["sha256"]].append((key, v))
            stem_index[norm_stem(v["filename"])].add(key)

    # ---------------- Civitai mirrors
    civ_added = 0
    civ_checked = 0
    for vid in CIVITAI_MIRROR_VERSIONS:
        data = net.get_json(f"{CIVITAI_API}/model-versions/{vid}")
        if not data:
            warnings.append(f"civitai version {vid}: not available")
            continue
        civ_checked += 1
        for f in data.get("files") or []:
            sha = ((f.get("hashes") or {}).get("SHA256") or "").lower() or None
            name = f.get("name") or ""
            targets = []
            if sha and sha in sha_index:
                targets = [(k, v) for k, v in sha_index[sha]]
            else:
                for k in sorted(stem_index.get(norm_stem(name), ())):
                    targets.append((k, None))
            for k, hfv in targets:
                comp = components_out[k]
                # one Civitai copy per file: the first mirror listed wins (dedicated companion uploads come first)
                if any(x["source"]["type"] == "civitai" and (x["source"]["file_id"] == f.get("id") or (sha and x.get("sha256") == sha)
                       or (not sha and x.get("civitai_name") == name and x.get("size") == f.get("sizeKB")))
                       for x in comp["variants"]):
                    continue
                size = hfv["size"] if hfv else (int(round(float(f.get("sizeKB") or 0) * 1024)) or None)
                comp["variants"].append({
                    "filename": hfv["filename"] if hfv else name, "precision": hfv["precision"] if hfv else precision_of(name),
                    "size": size, "sha256": sha, "default": False,
                    "source": {"type": "civitai", "model_id": data.get("modelId"), "version_id": vid, "file_id": f.get("id")},
                    "civitai_name": name,
                })
                civ_added += 1
    net.save()

    # gated HF variants: take the sha256 from an official Civitai copy with the same file name and size
    for comp in components_out.values():
        civ = [x for x in comp["variants"] if x["source"]["type"] == "civitai" and x.get("sha256")]
        for v in comp["variants"]:
            if v["source"]["type"] == "hf" and v.get("gated") and not v.get("sha256"):
                for x in civ:
                    if x.get("civitai_name") == v["filename"] and v.get("size") and x.get("size") and abs(x["size"] - v["size"]) <= 1024:
                        v["sha256"] = x["sha256"]
                        v["sha256_from"] = "civitai"
                        break

    # gated HF variants still without a hash (no token, or the license isn't accepted): keep the hash a previous
    # build verified for the same repo, path and size, so a tokenless rebuild (e.g. the scheduled CI job) never
    # drops verified hashes. A changed size means the file changed: then the hash is dropped and a warning shows.
    previous = _previous_hf_hashes(args.out)
    for comp in components_out.values():
        for v in comp["variants"]:
            src = v["source"]
            if src["type"] != "hf" or v.get("sha256"):
                continue
            prev = previous.get((src["repo"], src["path"]))
            if prev and prev.get("sha256") and (not v.get("size") or prev.get("size") == v.get("size")):
                # carried over unchanged (including its provenance) so repeated tokenless runs produce no diff
                v["sha256"] = prev["sha256"]
                v["size"] = v.get("size") or prev.get("size")
                if prev.get("sha256_from"):
                    v["sha256_from"] = prev["sha256_from"]

    # variant ids
    all_ids = set()
    for key in sorted(components_out):
        comp = components_out[key]
        for v in comp["variants"]:
            base = f"{key}@{v['precision']}" + ("@civitai" if v["source"]["type"] == "civitai" else "")
            vid = base
            if vid in all_ids:
                vid = f"{key}@{norm_stem(v['filename'])}-{v['precision']}" + ("@civitai" if v["source"]["type"] == "civitai" else "")
            n = 2
            while vid in all_ids:
                vid = f"{base}-{n}"
                n += 1
            v["id"] = vid
            all_ids.add(vid)
        # stable order: HF default first, then HF, then Civitai
        comp["variants"].sort(key=lambda v: (not v["default"], v["source"]["type"] != "hf", v["id"]))

    # ---------------- families
    families_out = {}
    files_index = defaultdict(list)
    for f in FAMILIES:
        fid = f["id"]
        mains = []
        for fn in f["main"]:
            src = wanted.get(fn)
            if not src:
                continue
            v, st = hf_variant(fn, src[0], False)
            if v is None:
                errors.append(f"family {fid}: main {fn} HEAD -> {st}")
                continue
            v["id"] = f"main:{fid}:{fn}"
            v["folder"] = src[0]
            mains.append(v)
            files_index[fn].append({"family": fid, "role": "main", "component_key": None})
        extras = []
        for fn in f["extras"]:
            src = wanted.get(fn)
            if not src:
                continue
            ekey = None
            for k, c in COMPONENTS.items():
                if fn in c["files"]:
                    ekey = k
                    break
            if ekey is None:
                ekey = "x_" + re.sub(r"[^a-z0-9]+", "_", norm_stem(fn)).strip("_")
                if ekey not in components_out:
                    v, st = hf_variant(fn, src[0], True)
                    if v is None:
                        errors.append(f"family {fid}: extra {fn} HEAD -> {st}")
                        continue
                    v["id"] = f"{ekey}@{v['precision']}"
                    if v["id"] in all_ids:
                        v["id"] = f"{ekey}@{fid}"
                    all_ids.add(v["id"])
                    role = {"loras": LORA, "vae": VAE, "text_encoders": TE, "clip_vision": CV, "upscale_models": UP,
                            "latent_upscale_models": UP, "audio_encoders": AUD}.get(src[0], OTHER)
                    components_out[ekey] = {"key": ekey, "role": role, "label": os.path.splitext(fn)[0], "folder": src[0],
                                            "note": "", "variants": [v]}
            if ekey not in extras:
                extras.append(ekey)
        comps = []
        for ref in f["components"]:
            comps.append({k: ref[k] for k in ("key", "required", "when", "unless", "note", "default", "prefer")})
        out = {k: f[k] for k in ("id", "label", "kind", "classification", "main_folder", "loader", "self_contained", "notes",
                                  "patterns", "pair", "aio")}
        out["repos"] = sorted({r for r in f["repos"]} | {m["source"]["repo"] for m in mains})
        out["components"] = comps
        out["extras"] = extras
        out["main_models"] = mains
        out["aliases"] = sorted(set(f["aliases"]))
        out["base_models"] = sorted(bm for bm, (fid2, _, _) in BASE_MODELS.items() if fid2 == fid)
        families_out[fid] = out
        for ref in f["components"]:
            for v in components_out.get(ref["key"], {}).get("variants", []):
                files_index[v["filename"]].append({"family": fid, "role": "companion", "component_key": ref["key"]})
        for ekey in extras:
            for v in components_out[ekey]["variants"]:
                files_index[v["filename"]].append({"family": fid, "role": "companion", "component_key": ekey})

    # repos that were renamed: index old names too
    for fid, fam in families_out.items():
        olds = set()
        for m in fam["main_models"]:
            for (repo, path), _n in (template_files.get(m["filename"], {}) or {}).get("urls", {}).items():
                olds.add(repo)
        fam["repos"] = sorted(set(fam["repos"]) | olds)

    # ---------------- aliases / base models / tags
    aliases = {}
    priority = {"label": 0, "id": 1, "alias": 2, "tag-override": 3}

    def add_alias(name, fid, kind):
        k = norm_key(name)
        if not k:
            return
        cur = aliases.get(k)
        if cur and cur["family"] != fid:
            if priority[kind] < priority[cur["kind"]]:
                return
            if priority[kind] == priority[cur["kind"]]:
                warnings.append(f"alias {name!r} claimed by {cur['family']} and {fid}; keeping {cur['family']}")
                return
        aliases[k] = {"family": fid, "kind": kind, "name": name}

    for f in FAMILIES:
        add_alias(f["label"], f["id"], "label")
    for f in FAMILIES:
        add_alias(f["id"], f["id"], "id")
        for a in f["aliases"]:
            add_alias(a, f["id"], "alias")
    for tag, fid in TAG_OVERRIDES.items():
        if fid not in fam_by_id:
            errors.append(f"TAG_OVERRIDES {tag}: unknown family {fid}")
        add_alias(tag, fid, "tag-override")

    base_models_out = {}
    for bm, (fid, ctx, routes) in BASE_MODELS.items():
        if fid not in fam_by_id:
            errors.append(f"BASE_MODELS {bm}: unknown family {fid}")
        for _rx, rfid in routes:
            if rfid not in fam_by_id:
                errors.append(f"BASE_MODELS {bm}: route to unknown family {rfid}")
        base_models_out[bm] = {"family": fid, "context": ctx, "routes": [list(r) for r in routes]}

    def resolve(name):
        k = norm_key(name)
        for bm, rec in base_models_out.items():
            if norm_key(bm) == k:
                return rec["family"]
        a = aliases.get(k)
        return a["family"] if a else None

    # ---------------- coverage
    if args.enums:
        with open(args.enums, encoding="utf-8") as fh:
            enums = json.load(fh)
    else:
        enums = net.get_json(ENUMS_URL) or {}
        net.save()
    enum_bms = list(enums.get("BaseModel") or [])
    active = set(enums.get("ActiveBaseModel") or [])
    src_bms = []
    if args.civitai_source and os.path.exists(args.civitai_source):
        txt = open(args.civitai_source, encoding="utf-8").read()
        start = txt.find("export const baseModelRecords")
        src_bms = re.findall(r"name:\s*'([^']+)'", txt[start:txt.find("];", start)]) if start >= 0 else []
    all_bms = list(dict.fromkeys(enum_bms + src_bms + list(BASE_MODELS)))
    if not enum_bms:
        errors.append("Civitai enums unavailable (pass --enums FILE or run online)")

    rows = []
    unclassified = []
    for bm in all_bms:
        fid = resolve(bm)
        if bm not in BASE_MODELS:
            unclassified.append(bm)
        fam = families_out.get(fid) if fid else None
        rows.append((bm, "active" if bm in active else ("enum" if bm in enum_bms else "source"),
                     fam["classification"] if fam else "UNCLASSIFIED", fid or "-",
                     len([c for c in fam["components"] if c["required"]]) if fam else 0))
    for bm in unclassified:
        errors.append(f"Civitai base model not in BASE_MODELS: {bm!r}")

    unmapped_tags = sorted(t for t in tag_all if resolve(t) is None)
    for t in unmapped_tags:
        errors.append(f"template family tag not mapped: {t!r}")

    referenced = set(files_index)
    inventory_files = set()
    for t in local_tags:
        inventory_files |= tag_files[t]
    inventory_files |= set(template_files)
    missing_files = sorted(f for f in inventory_files if f not in referenced and f not in IGNORED_TEMPLATE_FILES)
    for fn in missing_files:
        errors.append(f"template model file not referenced by any family: {fn}")

    # every HF variant must have size + sha256
    for key, comp in components_out.items():
        for v in comp["variants"]:
            if v["source"]["type"] == "hf" and (not v.get("size") or not v.get("sha256")):
                warnings.append(f"{v['id']}: missing " + ("sha256 (gated repo: the LFS hash needs a token)" if v.get("gated") else "size/sha256"))

    net.save()

    # active Civitai base models first (find_family_for_file reports the first one on a tie)
    bm_order = {bm: i for i, bm in enumerate(BASE_MODELS)}
    for fam in families_out.values():
        fam["base_models"].sort(key=lambda bm: (bool(active) and bm not in active, bm_order.get(bm, 1 << 20)))

    # ---------------- report
    if not args.quiet:
        print("\nCivitai base model coverage")
        print(f"{'base model':32} {'status':7} {'classification':24} {'family':20} req")
        for bm, st, cls, fid, nreq in rows:
            print(f"{bm:32} {st:7} {cls:24} {fid:20} {nreq}")
        cnt = Counter(r[2] for r in rows)
        print(f"\n{len(rows)} base models ({len(enum_bms)} in enums, {len(active)} active): " +
              ", ".join(f"{k}={v}" for k, v in sorted(cnt.items())))
        print("\nTemplate family tags (local weights)")
        for t in local_tags:
            print(f"  {t:28} -> {resolve(t) or 'UNMAPPED':20} ({len(tag_files[t])} files)")
        api_tags = sorted(t for t in tag_all if t not in tag_files or not tag_files[t])
        print(f"  + {len(api_tags)} API-only / file-less tags, unmapped: {sum(1 for t in api_tags if resolve(t) is None)}")
        print("\nTemplate model files by family")
        by_fam = defaultdict(list)
        for fn in sorted(inventory_files):
            for e in files_index.get(fn, []):
                by_fam[e["family"]].append(f"{fn} [{e['role']}{':' + e['component_key'] if e['component_key'] else ''}]")
        for fid in sorted(by_fam):
            print(f"  {fid}:")
            for line in sorted(set(by_fam[fid])):
                print(f"      {line}")
        print(f"\nTemplate files: {len(inventory_files)} total, {len(inventory_files) - len(missing_files)} referenced, "
              f"{len(missing_files)} missing, {len(IGNORED_TEMPLATE_FILES)} ignored")
        print(f"Civitai mirror versions checked: {civ_checked}/{len(CIVITAI_MIRROR_VERSIONS)}, variants added: {civ_added}")
        print(f"Components: {len(components_out)}, variants: {sum(len(c['variants']) for c in components_out.values())}, "
              f"families: {len(families_out)}")
    for w in sorted(set(warnings)):
        log("warning: " + w)
    if errors:
        for e in errors:
            log("ERROR: " + e)
        log(f"{len(errors)} error(s); catalog NOT written")
        return 1

    generated_at = args.generated_at or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")
    catalog = {
        "schema": CATALOG_SCHEMA,
        "version": generated_at.replace("-", "."),
        "generated_at": generated_at,
        "context_regexes": {"high": HIGH, "low": LOW, "aio": AIO},
        "family_order": [f["id"] for f in FAMILIES],
        "templates_package": templates_version(tdir),
        "components": components_out,
        "families": families_out,
        "base_models": base_models_out,
        "aliases": {k: {"family": v["family"], "name": v["name"]} for k, v in sorted(aliases.items())},
        "files": {k: v for k, v in sorted(files_index.items())},
        "coverage": {
            "base_models": {bm: {"family": fid, "classification": cls} for bm, _st, cls, fid, _n in rows},
            "template_tags": {t: resolve(t) for t in sorted(tag_all)},
            "template_files": len(inventory_files),
            "ignored_template_files": IGNORED_TEMPLATE_FILES,
        },
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(catalog, fh, indent=1, sort_keys=True, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, args.out)
    log(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
