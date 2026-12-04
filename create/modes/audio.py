"""Create → Audio (session B): music and sound from text, plus ACE-Step 1's audio-to-audio edit.

Ecosystems and the official ComfyUI templates each graph mirrors (TEMPLATE_DEFAULTS records the values we take from
them; tests/test_create_audio.py checks those against the installed `comfyui_workflow_templates_json` package):

- ACE-Step 1.5 turbo, all-in-one checkpoint   audio_ace_step_1_5_checkpoint.json   (Civitai: aceStepAudio default)
- ACE-Step 1.5 turbo, split files              audio_ace_step_1_5_split.json / _split_4b.json
- ACE-Step 1.5 XL turbo / XL base / XL SFT     audio_ace_step1_5_xl_turbo.json / _xl_base.json / _xl_sft.json
- ACE-Step 1 (3.5B)                            audio_ace_step_1_t2a_song.json, audio_ace_step_1_m2m_editing.json
- Stable Audio 3 medium / medium base          audio_stable_audio_3_medium.json / _base.json (subgraph flattened)
- Stable Audio Open 1.0                        audio_stable_audio_example.json

Output: SaveAudioAdvanced as MP3 (V0 / 320k / 128k), FLAC or Opus. ComfyUI has no core WAV writer.
Only ACE-Step 1.5 runs on Civitai (the orchestrator's `aceStepAudio` step, MP3 out).
"""
from __future__ import annotations

import functools
import json
import math
import os
from typing import Any, Dict, List, Optional, Tuple

from . import common as C
from ..templates import Graph

SAVE_PREFIX = "Civicomfy/audio"

# --------------------------------------------------------------------------------------------------------------
# what each graph takes from its official template
# --------------------------------------------------------------------------------------------------------------
TEMPLATE_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "ace15_turbo_aio": {"template": "audio_ace_step_1_5_checkpoint.json", "ckpt": "ace_step_1.5_turbo_aio.safetensors",
                        "steps": 8, "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "shift": 3.0,
                        "duration": 120, "lm_cfg": 2.0, "temperature": 0.85, "top_p": 0.9, "format": "flac"},
    "ace15_turbo": {"template": "audio_ace_step_1_5_split.json", "unet": "acestep_v1.5_turbo.safetensors",
                    "clip": ["qwen_0.6b_ace15.safetensors", "qwen_1.7b_ace15.safetensors"], "clip_type": "ace",
                    "vae": "ace_1.5_vae.safetensors", "steps": 8, "cfg": 1.0, "sampler": "euler",
                    "scheduler": "simple", "shift": 3.0, "duration": 120, "lm_cfg": 2.0, "temperature": 0.85,
                    "top_p": 0.9, "format": "mp3"},
    "ace15_turbo_4b": {"template": "audio_ace_step_1_5_split_4b.json", "unet": "acestep_v1.5_turbo.safetensors",
                       "clip": ["qwen_0.6b_ace15.safetensors", "qwen_4b_ace15.safetensors"], "clip_type": "ace",
                       "vae": "ace_1.5_vae.safetensors", "steps": 8, "cfg": 1.0, "sampler": "euler",
                       "scheduler": "simple", "shift": 3.0, "duration": 120, "format": "mp3"},
    "ace15_xl_turbo": {"template": "audio_ace_step1_5_xl_turbo.json", "unet": "acestep_v1.5_xl_turbo_bf16.safetensors",
                       "clip": ["qwen_0.6b_ace15.safetensors", "qwen_4b_ace15.safetensors"], "clip_type": "ace",
                       "vae": "ace_1.5_vae.safetensors", "steps": 8, "cfg": 1.0, "sampler": "euler",
                       "scheduler": "simple", "shift": 3.0, "duration": 120, "lm_cfg": 2.0, "temperature": 0.85,
                       "top_p": 0.9, "format": "mp3"},
    "ace15_xl_base": {"template": "audio_ace_step1_5_xl_base.json", "unet": "acestep_v1.5_xl_base_bf16.safetensors",
                      "clip": ["qwen_0.6b_ace15.safetensors", "qwen_4b_ace15.safetensors"], "clip_type": "ace",
                      "vae": "ace_1.5_vae.safetensors", "steps": 50, "cfg": 6.0, "sampler": "euler",
                      "scheduler": "simple", "shift": 3.0, "duration": 120, "lm_cfg": 2.0, "temperature": 0.85,
                      "top_p": 0.9, "format": "mp3"},
    "ace15_xl_sft": {"template": "audio_ace_step1_5_xl_sft.json", "unet": "acestep_v1.5_xl_sft_bf16.safetensors",
                     "clip": ["qwen_0.6b_ace15.safetensors", "qwen_4b_ace15.safetensors"], "clip_type": "ace",
                     "vae": "ace_1.5_vae.safetensors", "steps": 50, "cfg": 7.0, "sampler": "euler",
                     "scheduler": "simple", "shift": 3.0, "duration": 120, "lm_cfg": 2.0, "temperature": 0.85,
                     "top_p": 1.0, "format": "flac"},
    "ace_step1": {"template": "audio_ace_step_1_t2a_song.json", "ckpt": "ace_step_v1_3.5b.safetensors",
                  "steps": 50, "cfg": 5.0, "sampler": "euler", "scheduler": "simple", "shift": 5.0,
                  "lyrics_strength": 0.99, "tonemap": 1.0, "duration": 120, "format": "flac"},
    "ace_step1_edit": {"template": "audio_ace_step_1_m2m_editing.json", "ckpt": "ace_step_v1_3.5b.safetensors",
                       "steps": 50, "cfg": 5.0, "sampler": "euler", "scheduler": "simple", "shift": 5.0,
                       "lyrics_strength": 0.99, "tonemap": 1.0, "denoise": 0.3, "format": "flac"},
    "stable_audio3": {"template": "audio_stable_audio_3_medium.json", "ckpt": "stable_audio_3_medium.safetensors",
                      "clip": "t5gemma_b_b_ul2.safetensors", "clip_type": "stable_audio",
                      "reprompt_clip": "qwen3.5_2b_bf16.safetensors", "reprompt_clip_type": "stable_diffusion",
                      "steps": 8, "cfg": 1.0, "sampler": "lcm", "scheduler": "simple", "duration": 150,
                      "format": "mp3"},
    "stable_audio3_base": {"template": "audio_stable_audio_3_medium_base.json",
                           "ckpt": "stable_audio_3_medium_base.safetensors", "clip": "t5gemma_b_b_ul2.safetensors",
                           "clip_type": "stable_audio", "reprompt_clip": "qwen3.5_2b_bf16.safetensors",
                           "reprompt_clip_type": "stable_diffusion", "steps": 50, "cfg": 7.0, "sampler": "lcm",
                           "scheduler": "simple", "duration": 150, "format": "mp3"},
    "stable_audio_open": {"template": "audio_stable_audio_example.json", "ckpt": "stable-audio-open-1.0.safetensors",
                          "clip": "t5-base.safetensors", "clip_type": "stable_audio", "steps": 50, "cfg": 4.98,
                          "sampler": "dpmpp_3m_sde_gpu", "scheduler": "exponential", "duration": 47.6,
                          "format": "flac"},
}
# TextGenerateV2 settings of the Stable Audio 3 "reprompt" step (from the template's subgraph).
REPROMPT_DEFAULTS = {"max_length": 256, "sampling_mode": "on", "temperature": 0.7, "top_k": 64, "top_p": 0.95,
                     "min_p": 0.05, "repetition_penalty": 1.05, "presence_penalty": 0.0, "seed": 0,
                     "thinking": False, "use_default_template": True, "mtp": "auto"}
REPROMPT_TEMPLATE = "SYSTEM_PROMPTS\n\nInput: USER_INPUT\nTarget audio length: AUDIO_LENGTH seconds.\nOutput:"

# Civitai's aceStepAudio step: the diffusion checkpoint override for each ecosystem (None = the default 2B turbo AIO).
CIVITAI_ACE = {
    "ace15_turbo_aio": None,
    "ace15_turbo": "urn:air:ace:checkpoint:civitai:2549270@2864880",
    "ace15_turbo_4b": "urn:air:ace:checkpoint:civitai:2549270@2864880",
    "ace15_xl_turbo": "urn:air:ace:checkpoint:civitai:2549270@2864949",
    "ace15_xl_base": "urn:air:ace:checkpoint:civitai:2549270@2864892",
    "ace15_xl_sft": "urn:air:ace:checkpoint:civitai:2549270@2864917",
}

KEYS = [f"{root} {q}" for q in ("major", "minor") for root in
        ["C", "C#", "Db", "D", "D#", "Eb", "E", "F", "F#", "Gb", "G", "G#", "Ab", "A", "A#", "Bb", "B"]]
LANGUAGES = [("en", "English"), ("zh", "Chinese"), ("ja", "Japanese"), ("ko", "Korean"), ("es", "Spanish"),
             ("fr", "French"), ("de", "German"), ("it", "Italian"), ("pt", "Portuguese"), ("ru", "Russian"),
             ("hi", "Hindi"), ("id", "Indonesian"), ("ar", "Arabic"), ("tr", "Turkish"), ("vi", "Vietnamese"),
             ("th", "Thai"), ("nl", "Dutch"), ("pl", "Polish"), ("sv", "Swedish"), ("yue", "Cantonese"),
             ("unknown", "Other")]
FORMATS = [{"value": "mp3", "label": "MP3"}, {"value": "flac", "label": "FLAC"}, {"value": "opus", "label": "Opus"}]
MP3_QUALITY = ["V0", "320k", "128k"]
OPUS_QUALITY = ["64k", "96k", "128k", "192k", "320k"]
CATEGORIES = ["Music", "Instrument", "SFX", "One-shot"]

ACE15 = ("ace15_turbo_aio", "ace15_turbo", "ace15_turbo_4b", "ace15_xl_turbo", "ace15_xl_base", "ace15_xl_sft")
SA3 = ("stable_audio3", "stable_audio3_base")


def _eco(eid, label, group, *, family, civitai, max_dur, hint, lyrics=True, bpm=False, edit=False, note=""):
    d = TEMPLATE_DEFAULTS[eid]
    return {"id": eid, "label": label, "group": group, "family": family,
            "targets": {"local": True, "civitai": civitai},
            "civitai_why": None if civitai else f"{label} only runs on this machine. On Civitai, pick ACE-Step 1.5.",
            "lyrics": lyrics, "bpm": bpm, "edit": edit, "hint": hint, "note": note,
            "duration": {"min": 1, "max": max_dur, "default": min(d.get("duration", 60), max_dur)},
            "steps": d["steps"], "cfg": d["cfg"], "format": d.get("format", "mp3")}


ECOSYSTEMS = [
    _eco("ace15_turbo_aio", "ACE-Step 1.5 turbo", "ACE-Step 1.5", family="ace_step15", civitai=True, max_dur=600,
         bpm=True, hint="Songs with lyrics in about a minute."),
    _eco("ace15_turbo", "ACE-Step 1.5 turbo (split files)", "ACE-Step 1.5", family="ace_step15", civitai=True,
         max_dur=600, bpm=True, hint="Same model as turbo, as separate files you may already have."),
    _eco("ace15_xl_turbo", "ACE-Step 1.5 XL turbo", "ACE-Step 1.5", family="ace_step15", civitai=True, max_dur=600,
         bpm=True, hint="The 4B model at turbo speed: more detail, more memory."),
    _eco("ace15_xl_base", "ACE-Step 1.5 XL base", "ACE-Step 1.5", family="ace_step15", civitai=True, max_dur=600,
         bpm=True, hint="50 steps with guidance: slowest, most faithful."),
    _eco("ace15_xl_sft", "ACE-Step 1.5 XL SFT", "ACE-Step 1.5", family="ace_step15", civitai=True, max_dur=600,
         bpm=True, hint="Fine-tuned sibling of XL base."),
    _eco("ace_step1", "ACE-Step 1", "ACE-Step 1", family="ace_step1", civitai=False, max_dur=240, edit=True,
         hint="The original 3.5B model. Can also rework an existing track."),
    _eco("stable_audio3", "Stable Audio 3 medium", "Stable Audio", family="stable_audio3", civitai=False,
         max_dur=300, lyrics=False, hint="Instrumental music and sound effects, 8 steps."),
    _eco("stable_audio3_base", "Stable Audio 3 medium base", "Stable Audio", family="stable_audio3", civitai=False,
         max_dur=300, lyrics=False, hint="The undistilled model: 50 steps."),
    _eco("stable_audio_open", "Stable Audio Open 1.0", "Stable Audio", family="stable_audio_open", civitai=False,
         max_dur=47, lyrics=False, hint="Short sounds and loops, up to 47 seconds."),
]
_ECO = {e["id"]: e for e in ECOSYSTEMS}
DEFAULT_ECO = "ace15_turbo_aio"

OPERATIONS = [{"id": "text_to_audio", "label": "Text to music"},
              {"id": "edit_audio", "label": "Rework a track", "ecosystems": ["ace_step1"]}]

FORM_FIELDS = [
    {"key": "ecosystem", "kind": "ecosystem", "label": "Model"},
    {"key": "operation", "kind": "operation", "label": "Operation"},
    {"key": "source_audio", "kind": "audio", "label": "Track to rework", "show_if": {"operation": "edit_audio"}},
    {"key": "prompt", "kind": "prompt", "label": "Style"},
    {"key": "lyrics", "kind": "textarea", "label": "Lyrics"},
    {"key": "instrumental", "kind": "checkbox", "label": "Instrumental (no vocals)"},
    {"key": "duration", "kind": "slider", "label": "Length", "unit": "s"},
    {"key": "bpm", "kind": "number", "label": "BPM", "min": 40, "max": 300},
    {"key": "keyscale", "kind": "select", "label": "Key", "options": [{"value": k, "label": k} for k in KEYS]},
    {"key": "timesignature", "kind": "segmented", "label": "Beats per bar",
     "options": [{"value": v, "label": v} for v in ("2", "3", "4", "6")]},
    {"key": "language", "kind": "select", "label": "Language", "options": [{"value": v, "label": l} for v, l in LANGUAGES]},
    {"key": "seed", "kind": "seed", "label": "Seed"},
    {"key": "format", "kind": "segmented", "label": "File", "options": FORMATS},
    {"key": "steps", "kind": "number", "label": "Steps", "min": 1, "max": 200, "advanced": True},
    {"key": "cfg", "kind": "number", "label": "Guidance", "min": 0, "max": 30, "step": 0.1, "advanced": True},
]

MODE = {
    "id": "audio", "label": "Audio", "icon": "audio", "order": 20,
    "operations": OPERATIONS,
    "ecosystems": ECOSYSTEMS,
    "form_fields": FORM_FIELDS,
    "output_kinds": ["audio"],
    "keys": KEYS, "languages": [{"value": v, "label": l} for v, l in LANGUAGES],
    "formats": FORMATS, "mp3_quality": MP3_QUALITY, "opus_quality": OPUS_QUALITY, "categories": CATEGORIES,
    "lyric_sections": ["[Intro]", "[Verse]", "[Pre-Chorus]", "[Chorus]", "[Bridge]", "[Outro]", "[Instrumental]"],
}
OUTPUT_KINDS = ["audio"]


# --------------------------------------------------------------------------------------------------------------
# form
# --------------------------------------------------------------------------------------------------------------
def default_form(ecosystem: Optional[str] = None) -> dict:
    eid = ecosystem if ecosystem in _ECO else DEFAULT_ECO
    e = _ECO[eid]
    return {"type": "audio", "ecosystem": eid, "operation": "text_to_audio", "prompt": "", "negative": "",
            "lyrics": "", "instrumental": not e["lyrics"], "duration": e["duration"]["default"], "bpm": 120,
            "keyscale": "C major", "timesignature": "4", "language": "en", "seed": None,
            "steps": e["steps"], "cfg": e["cfg"], "format": e["format"], "quality": "V0",
            "generate_codes": True, "reprompt": False, "category": "Music", "denoise": 0.3,
            "source_audio": None}


def _text(v, limit: int) -> str:
    return str(v or "")[:limit] if isinstance(v, (str, int, float)) else ""


def normalize(raw: dict, target: str = "local") -> Tuple[dict, list]:
    raw = raw if isinstance(raw, dict) else {}
    eid = raw.get("ecosystem") if raw.get("ecosystem") in _ECO else DEFAULT_ECO
    e = _ECO[eid]
    form = default_form(eid)
    problems: List[dict] = []
    op = raw.get("operation") if raw.get("operation") in ("text_to_audio", "edit_audio") else "text_to_audio"
    if op == "edit_audio" and not e["edit"]:
        problems.append(C.problem("operation", f"{e['label']} can't rework a track. Pick ACE-Step 1 for that."))
        op = "text_to_audio"
    form["operation"] = op
    form["prompt"] = _text(raw.get("prompt"), 4000).strip()
    form["negative"] = _text(raw.get("negative"), 2000).strip()
    form["lyrics"] = _text(raw.get("lyrics"), 8000)
    form["instrumental"] = bool(raw.get("instrumental")) if e["lyrics"] else True
    d = e["duration"]
    form["duration"] = C.clamp(raw.get("duration", d["default"]), d["min"], d["max"], d["default"])
    if target == "civitai":
        form["duration"] = min(form["duration"], 190)
    form["bpm"] = int(C.clamp(raw.get("bpm", 120), 40 if target == "civitai" else 10, 200 if target == "civitai" else 300, 120))
    form["keyscale"] = raw.get("keyscale") if raw.get("keyscale") in KEYS else "C major"
    form["timesignature"] = str(raw.get("timesignature")) if str(raw.get("timesignature")) in ("2", "3", "4", "6") else "4"
    langs = {v for v, _ in LANGUAGES} | {"ar", "az", "bg", "bn", "ca", "cs", "da", "el", "fa", "fi", "he", "hr", "ht",
                                         "hu", "is", "la", "lt", "ms", "ne", "no", "pa", "ro", "sa", "sk", "sr", "sw",
                                         "ta", "te", "tl", "uk", "ur"}
    form["language"] = raw.get("language") if raw.get("language") in langs else "en"
    form["seed"] = C.seed_value(raw.get("seed"))
    form["steps"] = int(C.clamp(raw.get("steps", e["steps"]), 1, 200, e["steps"]))
    form["cfg"] = float(C.clamp(raw.get("cfg", e["cfg"]), 0, 30, e["cfg"]))
    fmt = raw.get("format") if raw.get("format") in ("mp3", "flac", "opus") else e["format"]
    form["format"] = "mp3" if target == "civitai" else fmt
    q = raw.get("quality")
    form["quality"] = (q if q in MP3_QUALITY else "V0") if form["format"] == "mp3" else (
        q if q in OPUS_QUALITY else "128k") if form["format"] == "opus" else None
    form["generate_codes"] = raw.get("generate_codes", True) is not False
    form["reprompt"] = bool(raw.get("reprompt")) and eid in SA3
    form["category"] = raw.get("category") if raw.get("category") in CATEGORIES else "Music"
    form["denoise"] = float(C.clamp(raw.get("denoise", 0.3), 0.05, 1.0, 0.3))
    form["source_audio"] = C.image(raw.get("source_audio")) if op == "edit_audio" else None

    if not form["prompt"]:
        problems.append(C.problem("prompt", "Describe the style: genre, instruments, mood."))
    if op == "edit_audio" and not form["source_audio"]:
        problems.append(C.problem("source_audio", "Pick the track to rework."))
    if e["lyrics"] and not form["instrumental"] and not form["lyrics"].strip():
        problems.append(C.problem("lyrics", "Add lyrics, or tick Instrumental."))
    if target == "civitai" and not e["targets"]["civitai"]:
        problems.append(C.problem("ecosystem", e["civitai_why"]))
    return form, problems


def target_support(form: dict) -> dict:
    e = _ECO.get(form.get("ecosystem")) or _ECO[DEFAULT_ECO]
    civ_ok = e["targets"]["civitai"] and form.get("operation") != "edit_audio"
    return {"local": (True, None), "civitai": (civ_ok, None if civ_ok else e["civitai_why"])}


def output_kinds(form: dict) -> List[str]:
    return ["audio"]


# --------------------------------------------------------------------------------------------------------------
# files
# --------------------------------------------------------------------------------------------------------------
def variant_ids(eid: str, edit: bool = False, reprompt: bool = False) -> List[Tuple[str, str]]:
    """[(catalog variant id, role)] an ecosystem needs: the single source for resolve_files and the sizes shown."""
    d = TEMPLATE_DEFAULTS[eid if not edit else "ace_step1_edit"]
    fam = _ECO[eid]["family"]
    out = [(f"main:{fam}:{d['ckpt']}", "checkpoint") if "ckpt" in d else (f"main:{fam}:{d['unet']}", "diffusion_model")]
    if eid in ACE15 and "clip" in d:
        lm = "ace15_lm@qwen_4b_ace15-default" if "qwen_4b" in d["clip"][1] else "ace15_lm@default"
        out += [("ace15_qwen06b@default", "text_encoder"), (lm, "text_encoder"), ("ace15_vae@default", "vae")]
    elif eid in SA3:
        out.append(("t5gemma@default", "text_encoder"))
        if reprompt:
            out.append(("qwen35_2b@bf16", "text_encoder"))
    elif eid == "stable_audio_open":
        out.append(("t5_base@default", "text_encoder"))
    return out


def _download_size(ids: List[Tuple[str, str]]) -> Tuple[int, int]:
    """(files, bytes) from the companion catalog, the same sizes the "Before it runs here" list shows."""
    try:
        cat = C._catalog()
        sizes = [int((cat.get_variant(v) or {}).get("size") or 0) for v, _ in ids] if cat else []
    except Exception:
        sizes = []
    return len(ids), sum(sizes)


def _add_sizes() -> None:
    for e in ECOSYSTEMS:
        e["download_files"], e["download_bytes"] = _download_size(variant_ids(e["id"]))
    for e in ECOSYSTEMS:
        if e["id"] in SA3:
            _, b = _download_size(variant_ids(e["id"], reprompt=True))
            e["reprompt_bytes"] = b - e["download_bytes"]


_add_sizes()


def resolve_files(form: dict, env) -> dict:
    eid = form.get("ecosystem") if form.get("ecosystem") in _ECO else DEFAULT_ECO
    edit = form.get("operation") == "edit_audio"
    reprompt = bool(form.get("reprompt")) and eid in SA3
    d = TEMPLATE_DEFAULTS[eid if not edit else "ace_step1_edit"]
    names = {"checkpoint": _ECO[eid]["label"], "diffusion_model": _ECO[eid]["label"]}
    labels = {"ace15_qwen06b@default": "ACE-Step 1.5 text encoder", "ace15_lm@default": "ACE-Step 1.5 song planner",
              "ace15_lm@qwen_4b_ace15-default": "ACE-Step 1.5 song planner", "ace15_vae@default": "ACE-Step 1.5 VAE",
              "t5gemma@default": "T5Gemma text encoder", "qwen35_2b@bf16": "Qwen 3.5 2B (prompt rewriter)",
              "t5_base@default": "T5 base text encoder"}
    files: List[dict] = []
    plan: Dict[str, Any] = {}
    clips: List[str] = []
    for vid, role in variant_ids(eid, edit, reprompt):
        f = C.catalog_file(env, vid, role=role, name=labels.get(vid) or names.get(role))
        files.append(f)
        if role == "checkpoint":
            plan["ckpt"] = f["load_name"] or d["ckpt"]
        elif role == "diffusion_model":
            plan["unet"] = f["load_name"] or d["unet"]
        elif role == "vae":
            plan["vae"] = f["load_name"] or d["vae"]
        elif vid == "qwen35_2b@bf16":
            plan["reprompt_clip"] = f["load_name"] or d["reprompt_clip"]
        else:
            clips.append(f["load_name"] or f.get("filename"))
    if clips:
        plan["clip"] = clips
    blockers = []
    if reprompt and not _reprompt_system_prompts():
        blockers.append({"code": "reprompt_unavailable",
                         "message": "Prompt rewriting needs ComfyUI's workflow templates package; turn it off."})
    return {"files": files, "plan": plan, "blockers": blockers}


# --------------------------------------------------------------------------------------------------------------
# graphs
# --------------------------------------------------------------------------------------------------------------
def _save(g: Graph, audio: list, form: dict) -> str:
    fmt = form.get("format") or "mp3"
    inputs: Dict[str, Any] = {"audio": audio, "filename_prefix": SAVE_PREFIX, "format": fmt}
    if fmt == "mp3":
        inputs["format.quality"] = form.get("quality") or "V0"
    elif fmt == "opus":
        inputs["format.quality"] = form.get("quality") or "128k"
    return g.add("SaveAudioAdvanced", **inputs)


def _seed(form: dict) -> int:
    s = form.get("seed")
    return int(s) if isinstance(s, int) else 0


def _lyrics(form: dict, eid: str) -> str:
    if form.get("instrumental"):
        return "[Instrumental]" if eid in ACE15 else "[instrumental]"
    return form.get("lyrics") or ""


def _ace15(g: Graph, form: dict, plan: dict, eid: str) -> list:
    d = TEMPLATE_DEFAULTS[eid]
    if "ckpt" in d:
        ck = g.add("CheckpointLoaderSimple", ckpt_name=plan.get("ckpt") or d["ckpt"])
        model, clip, vae = g.o(ck, 0), g.o(ck, 1), g.o(ck, 2)
    else:
        model = g.o(g.add("UNETLoader", unet_name=plan.get("unet") or d["unet"], weight_dtype="default"))
        clips = plan.get("clip") or d["clip"]
        clip = g.o(g.add("DualCLIPLoader", clip_name1=clips[0], clip_name2=clips[1], type="ace", device="default"))
        vae = g.o(g.add("VAELoader", vae_name=plan.get("vae") or d["vae"]))
    seed = _seed(form)
    dur = float(form.get("duration") or d["duration"])
    pos = g.add("TextEncodeAceStepAudio1.5", clip=clip, tags=form.get("prompt") or "", lyrics=_lyrics(form, eid),
                seed=seed, bpm=int(form.get("bpm") or 120), duration=dur,
                timesignature=str(form.get("timesignature") or "4"), language=form.get("language") or "en",
                keyscale=form.get("keyscale") or "C major", generate_audio_codes=bool(form.get("generate_codes", True)),
                cfg_scale=d.get("lm_cfg", 2.0), temperature=d.get("temperature", 0.85), top_p=d.get("top_p", 0.9),
                top_k=0, min_p=0.0)
    neg = g.add("ConditioningZeroOut", conditioning=g.o(pos))
    sampling = g.add("ModelSamplingAuraFlow", model=model, shift=d["shift"], sampling="flow")
    latent = g.add("EmptyAceStep1.5LatentAudio", seconds=dur, batch_size=1)
    ks = g.add("KSampler", model=g.o(sampling), seed=seed, steps=int(form.get("steps") or d["steps"]),
               cfg=float(form.get("cfg") if form.get("cfg") is not None else d["cfg"]), sampler_name=d["sampler"],
               scheduler=d["scheduler"], positive=g.o(pos), negative=g.o(neg), latent_image=g.o(latent), denoise=1.0)
    return g.o(g.add("VAEDecodeAudio", samples=g.o(ks), vae=vae))


def _ace1(g: Graph, form: dict, plan: dict) -> list:
    edit = form.get("operation") == "edit_audio"
    d = TEMPLATE_DEFAULTS["ace_step1_edit" if edit else "ace_step1"]
    ck = g.add("CheckpointLoaderSimple", ckpt_name=plan.get("ckpt") or d["ckpt"])
    pos = g.add("TextEncodeAceStepAudio", clip=g.o(ck, 1), tags=form.get("prompt") or "",
                lyrics=_lyrics(form, "ace_step1"), lyrics_strength=d["lyrics_strength"])
    neg = g.add("ConditioningZeroOut", conditioning=g.o(pos))
    ms = g.add("ModelSamplingSD3", model=g.o(ck, 0), shift=d["shift"])
    tone = g.add("LatentOperationTonemapReinhard", multiplier=d["tonemap"])
    model = g.add("LatentApplyOperationCFG", model=g.o(ms), operation=g.o(tone), start_percent=0.0,
                  end_percent=1.0)
    if edit:
        src = g.add("LoadAudio", audio=C.image_ref(form.get("source_audio")))
        latent = g.add("VAEEncodeAudio", audio=g.o(src), vae=g.o(ck, 2))
        denoise = float(form.get("denoise") or d["denoise"])
    else:
        latent = g.add("EmptyAceStepLatentAudio", seconds=float(form.get("duration") or d["duration"]), batch_size=1)
        denoise = 1.0
    ks = g.add("KSampler", model=g.o(model), seed=_seed(form), steps=int(form.get("steps") or d["steps"]),
               cfg=float(form.get("cfg") if form.get("cfg") is not None else d["cfg"]), sampler_name=d["sampler"],
               scheduler=d["scheduler"], positive=g.o(pos), negative=g.o(neg), latent_image=g.o(latent),
               denoise=denoise)
    return g.o(g.add("VAEDecodeAudio", samples=g.o(ks), vae=g.o(ck, 2)))


@functools.lru_cache(maxsize=1)
def _reprompt_system_prompts() -> Dict[str, str]:
    """Stable Audio 3's per-category system prompts, read from the installed official template."""
    try:
        import comfyui_workflow_templates_json as pkg  # ships with ComfyUI
        path = os.path.join(os.path.dirname(pkg.__file__), "templates", TEMPLATE_DEFAULTS["stable_audio3"]["template"])
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        for sg in (data.get("definitions") or {}).get("subgraphs") or []:
            for n in sg.get("nodes") or []:
                if n.get("type") == "JsonExtractString":
                    prompts = json.loads((n.get("widgets_values") or [""])[0])
                    return {k: v for k, v in prompts.items() if isinstance(v, str)}
    except Exception:
        return {}
    return {}


def reprompt_text(form: dict) -> str:
    """The text the reprompt model gets: the template's StringReplace chain, done here."""
    sys_prompt = _reprompt_system_prompts().get(form.get("category") or "Music", "")
    return (REPROMPT_TEMPLATE.replace("SYSTEM_PROMPTS", sys_prompt)
            .replace("USER_INPUT", form.get("prompt") or "")
            .replace("AUDIO_LENGTH", str(int(float(form.get("duration") or 150)))))


def _stable_audio(g: Graph, form: dict, plan: dict, eid: str) -> list:
    d = TEMPLATE_DEFAULTS[eid]
    ck = g.add("CheckpointLoaderSimple", ckpt_name=plan.get("ckpt") or d["ckpt"])
    clip = g.add("CLIPLoader", clip_name=(plan.get("clip") or [d["clip"]])[0], type=d["clip_type"], device="default")
    text: Any = form.get("prompt") or ""
    if eid in SA3 and form.get("reprompt"):
        lm = g.add("CLIPLoader", clip_name=plan.get("reprompt_clip") or d["reprompt_clip"],
                   type=d["reprompt_clip_type"], device="default")
        r = REPROMPT_DEFAULTS
        gen = g.add("TextGenerateV2", clip=g.o(lm), prompt=reprompt_text(form), max_length=r["max_length"],
                    sampling_mode=r["sampling_mode"], **{
                        "sampling_mode.temperature": r["temperature"], "sampling_mode.top_k": r["top_k"],
                        "sampling_mode.top_p": r["top_p"], "sampling_mode.min_p": r["min_p"],
                        "sampling_mode.repetition_penalty": r["repetition_penalty"],
                        "sampling_mode.presence_penalty": r["presence_penalty"], "sampling_mode.seed": r["seed"]},
                    thinking=r["thinking"], use_default_template=r["use_default_template"], mtp=r["mtp"])
        text = g.o(gen)
    pos = g.add("CLIPTextEncode", clip=g.o(clip), text=text)
    neg = g.add("CLIPTextEncode", clip=g.o(clip), text=form.get("negative") or "")
    latent = g.add("EmptyLatentAudio", seconds=float(form.get("duration") or d["duration"]), batch_size=1)
    ks = g.add("KSampler", model=g.o(ck, 0), seed=_seed(form), steps=int(form.get("steps") or d["steps"]),
               cfg=float(form.get("cfg") if form.get("cfg") is not None else d["cfg"]), sampler_name=d["sampler"],
               scheduler=d["scheduler"], positive=g.o(pos), negative=g.o(neg), latent_image=g.o(latent), denoise=1.0)
    return g.o(g.add("VAEDecodeAudio", samples=g.o(ks), vae=g.o(ck, 2)))


def build_graph(form: dict, plan: dict) -> dict:
    eid = form.get("ecosystem") if form.get("ecosystem") in _ECO else DEFAULT_ECO
    g = Graph()
    if eid in ACE15:
        audio = _ace15(g, form, plan or {}, eid)
    elif eid == "ace_step1":
        audio = _ace1(g, form, plan or {})
    else:
        audio = _stable_audio(g, form, plan or {}, eid)
    save = _save(g, audio, form)
    return {"prompt": g.nodes, "output_nodes": [save]}


# --------------------------------------------------------------------------------------------------------------
# Civitai (session D sends this; ACE-Step 1.5 only)
# --------------------------------------------------------------------------------------------------------------
def to_orchestration(form: dict) -> dict:
    """-> {"step": {"$type": "aceStepAudio", ...}, "workflow", "images": [], "unsupported": [...]}"""
    eid = form.get("ecosystem")
    if eid not in CIVITAI_ACE or form.get("operation") == "edit_audio":
        raise ValueError((_ECO.get(eid) or {}).get("civitai_why") or "This audio model can't run on Civitai.")
    instrumental = bool(form.get("instrumental"))
    inp: Dict[str, Any] = {
        "musicDescription": form.get("prompt") or "",
        "lyrics": "" if instrumental else (form.get("lyrics") or ""),
        "seed": _seed(form) % (2 ** 31),
        "duration": int(min(max(float(form.get("duration") or 30), 1), 190)),
        "bpm": int(min(max(int(form.get("bpm") or 120), 40), 200)),
        "timeSignature": str(form.get("timesignature") or "4"),
        "language": form.get("language") or "en",
        "key": form.get("keyscale") or "C major",
    }
    if instrumental:
        inp["vocalWeight"], inp["instrumentalWeight"] = 0.0, 1.0
    if CIVITAI_ACE[eid]:
        inp["diffusionModel"] = CIVITAI_ACE[eid]
    unsupported = []
    if form.get("format") and form["format"] != "mp3":
        unsupported.append("Civitai returns MP3.")
    d = TEMPLATE_DEFAULTS[eid]
    if int(form.get("steps") or d["steps"]) != d["steps"] or float(form.get("cfg") or d["cfg"]) != d["cfg"]:
        unsupported.append("Civitai uses its own steps and guidance for ACE-Step.")
    return {"step": {"$type": "aceStepAudio", "name": "civicomfy", "priority": form.get("priority") or "low",
                     "input": inp},
            "workflow": {"tags": ["civicomfy", "civicomfy-audio"], "upgradeMode": "manual",
                         "allowMatureContent": False},
            "images": [], "unsupported": unsupported, "buzz": estimate_buzz(inp["duration"])}


def estimate_buzz(duration: float) -> int:
    """Civitai's price for aceStepAudio (from session D): 1 + 0.1 Buzz per second, so 10 s = 2."""
    return int(math.ceil(1 + 0.1 * float(duration) - 1e-9))
