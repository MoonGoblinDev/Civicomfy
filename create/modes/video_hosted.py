"""Civitai-hosted video families for Create "Video" (session C): models that only run on Civitai's orchestrator
(Kling 3, Veo 3, Seedance 2, Grok Imagine, Vidu Q3 / Q4, Happy-Horse, FLUX-3, MiniMax H3, Gemini Omni).

Field names and values follow Civitai's orchestration recipe docs for `videoGen` (casing differs per engine and is
kept as documented). Every price driver (duration, resolution, tier / mode, version / model, audio, operation, image
count) is written into the body explicitly, so session D can price a body without knowing the engine defaults.
Price-driver values out of range are reported as problems, never changed silently.

Not offered: reference videos / audio (Seedance, MiniMax: need public URLs), video-to-video and edits (need a hosted
source video), FLUX keyframes / extend / draft enhance, Kling's multi-prompt and voices.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from . import common as C

T2V, I2V = "text_to_video", "image_to_video"
FLF, REF = "first_last_frame", "reference_to_video"
OPERATIONS = [{"id": T2V, "label": "Text to video"}, {"id": I2V, "label": "Image to video"},
              {"id": FLF, "label": "First + last frame"}, {"id": REF, "label": "Reference images"}]
GROUP = "Hosted on Civitai"


def _opts(*vals) -> List[dict]:
    """("16:9", ...) or (("value", "label"), ...) -> [{"value", "label"}]."""
    return [{"value": v[0], "label": v[1]} if isinstance(v, tuple) else {"value": v, "label": v} for v in vals]


def _hosted(id_, label, engine, operations, *, durations, default_seconds, resolutions=(), default_resolution=None,
            aspects=(), default_aspect=None, aspect_ops=None, tiers=(), default_tier=None, tier_versions=None,
            versions=(), default_version=None, audio=None, audio_ops=None, seed=False, seed_versions=None,
            negative=False, max_refs=0, min_refs=1, duration_versions=None, resolution_tiers=None,
            prompt_optional_ops=(), prompt_max=10000, notes="", **extra) -> dict:
    lo, hi, step = durations[:3]
    e = {
        "id": id_, "label": label, "recipe": None, "hosted": True, "group": GROUP, "operations": list(operations),
        "targets": {"local": False, "civitai": True},
        "local_why": f"{label} runs only on Civitai. Switch Run on to Civitai.",
        "civitai": dict({"engine": engine}, **extra),
        "negative": negative, "loras": False, "steps": None, "cfg": None, "frames_rule": 0,
        "size_options": [], "fps_options": [], "default_fps": 24,
        "duration_range": {"min": lo, "max": hi, "step": step}, "default_seconds": default_seconds,
        "max_seconds": hi,
        "resolution_options": _opts(*resolutions), "default_resolution": default_resolution,
        "aspect_options": _opts(*aspects), "default_aspect": default_aspect,
        "tier_options": _opts(*tiers), "default_tier": default_tier,
        "version_options": _opts(*versions), "default_version": default_version,
        "audio": audio is not None, "audio_default": bool(audio), "seed": seed,
        "max_reference_images": max_refs, "min_reference_images": min_refs,
        "prompt_optional_ops": list(prompt_optional_ops), "prompt_max": prompt_max,
        "notes": notes,
    }
    # Per-ecosystem visibility lists, read by the generic panel's show_if ("ecosystem.<key>"); absent = always.
    for key, val in (("aspect_ops", aspect_ops), ("audio_ops", audio_ops), ("seed_versions", seed_versions),
                     ("tier_versions", tier_versions), ("duration_versions", duration_versions),
                     ("resolution_tiers", resolution_tiers)):
        if val is not None:
            e[key] = list(val)
    if len(durations) > 3:
        e["duration_range"]["by_version"] = {v: {"min": a, "max": b, "step": s} for v, (a, b, s) in durations[3].items()}
    return e


HOSTED: List[dict] = [
    _hosted("kling_v3", "Kling 3", "kling-v3", [T2V, I2V, FLF, REF], durations=(3, 15, 1), default_seconds=5,
            aspects=("16:9", "9:16", "1:1"), default_aspect="16:9", aspect_ops=[T2V, REF],
            tiers=(("Standard", "Standard"), ("Professional", "Professional")), default_tier="Standard",
            audio=False, max_refs=4,
            notes="Kling's newest video model: 3–15 s, Standard or Professional, with an optional soundtrack. "
                  "Reference images keep a character or object the same."),
    _hosted("veo3", "Veo 3", "veo3", [T2V, I2V, FLF, REF], durations=(4, 8, 2), default_seconds=8,
            versions=(("3.1", "Veo 3.1"), ("3.0", "Veo 3.0")), default_version="3.1",
            tiers=(("standard", "Standard"), ("fast", "Fast"), ("lite", "Lite")), default_tier="standard",
            aspects=("16:9", "9:16", "1:1"), default_aspect="16:9", audio=True, seed=True, negative=True,
            max_refs=3, min_refs=3,
            notes="Google's Veo: 4, 6 or 8 s with sound. Lite (3.1 only) is the cheapest and takes at most a start "
                  "image; reference images need exactly 3."),
    _hosted("seedance", "Seedance 2", "seedance", [T2V, I2V, FLF, REF],
            durations=(4, 15, 1, {"v2.5": (4, 30, 1)}), default_seconds=5,
            versions=(("v2", "Seedance 2"), ("v2-fast", "Seedance 2 Fast"), ("v2-mini", "Seedance 2 Mini"),
                      ("v2.5", "Seedance 2.5")), default_version="v2",
            resolutions=("480p", "720p", "1080p"), default_resolution="720p",
            aspects=(("adaptive", "Auto"), "21:9", "16:9", "4:3", "1:1", "3:4", "9:16"), default_aspect="adaptive",
            audio=True, seed=True, seed_versions=["v2", "v2-fast", "v2-mini"], max_refs=9, min_refs=3,
            notes="ByteDance's Seedance: 480p to 1080p (720p on 2 Fast and 2.5), with mono sound. Mini is the cheapest; "
                  "2.5 goes up to 30 s. Reference images (3–9) are cited in the prompt as @Image 1, @Image 2…"),
    _hosted("grok", "Grok Imagine", "grok", [T2V, I2V], durations=(1, 15, 1), default_seconds=6,
            resolutions=("480p", "720p"), default_resolution="720p",
            aspects=("16:9", "4:3", "3:2", "1:1", "2:3", "3:4", "9:16"), default_aspect="16:9", aspect_ops=[T2V],
            notes="xAI's Grok Imagine: 1–15 s at 480p or 720p. No seed or negative prompt; with a start image the "
                  "shape follows the image."),
    _hosted("vidu_q3", "Vidu Q3", "vidu-q3", [T2V, I2V, FLF], durations=(1, 16, 1), default_seconds=5,
            resolutions=("360p", "540p", "720p", "1080p"), default_resolution="720p",
            tiers=(("normal", "Normal"), ("turbo", "Turbo")), default_tier="normal",
            aspects=("16:9", "9:16", "1:1", "4:3", "3:4"), default_aspect="16:9", aspect_ops=[T2V], audio=True, seed=True,
            notes="Vidu Q3: 1–16 s, 360p to 1080p. Turbo costs about half. Sound doesn't change the price."),
    _hosted("vidu_q4", "Vidu Q4", "vidu-q4", [I2V, REF], durations=(3, 16, 1), default_seconds=5,
            resolutions=("540p", "720p", "1080p", "2K", "4K"), default_resolution="720p",
            aspects=("16:9", "9:16", "4:3", "3:4", "1:1"), default_aspect="16:9", aspect_ops=[REF],
            audio=False, audio_ops=[REF], seed=True, max_refs=12, prompt_optional_ops=[I2V], prompt_max=5000,
            notes="Vidu Q4: from a start image (always with sound, shaped like the image) or from up to 12 reference "
                  "images, cited as [@reference_image_1]. Up to 4K."),
    _hosted("happy_horse", "Happy-Horse", "happyHorse", [T2V, I2V, REF], durations=(3, 15, 1), default_seconds=5,
            versions=(("v1.1", "Happy-Horse 1.1"), ("v1.0", "Happy-Horse 1.0")), default_version="v1.1",
            resolutions=("720p", "1080p"), default_resolution="1080p",
            aspects=("16:9", "9:16", "1:1", "4:3", "3:4"), default_aspect="16:9", aspect_ops=[T2V, REF],
            seed=True, max_refs=9, prompt_optional_ops=[I2V], prompt_max=2500,
            notes="Happy-Horse: 3–15 s at 720p or 1080p. Reference images (up to 9) are cited as character1, "
                  "character2…"),
    _hosted("flux_video", "FLUX-3 Video", "flux", [T2V, I2V, FLF], durations=(5, 20, 1), default_seconds=5,
            versions=(("v3.0", "FLUX-3"), ("v3.0-max", "FLUX-3 Max")), default_version="v3.0",
            tiers=(("full", "Full"), ("draft", "Draft")), default_tier="full", tier_versions=["v3.0"],
            resolutions=("720p", "1080p"), default_resolution="720p", resolution_tiers=["full"],
            aspects=(("auto", "Auto"), "21:9", "2:1", "16:9", "4:3", "1:1", "3:4", "9:16"), default_aspect="auto",
            audio=True, seed=True, seed_versions=["v3.0-max"],
            notes="Black Forest Labs' FLUX-3: 5–20 s at 24 fps. A draft is a quick, cheap preview (no resolution "
                  "choice). Only Max takes a seed; FLUX-3 returns the same video for the same request."),
    _hosted("minimax_h3", "MiniMax H3", "minimax-h3", [T2V, I2V, FLF, REF], durations=(5, 15, 1),
            default_seconds=5, resolutions=(("2K", "2K (2560×1440)"),), default_resolution="2K",
            aspects=("16:9", "21:9", "4:3", "1:1", "3:4", "9:16"), default_aspect="16:9", aspect_ops=[T2V],
            max_refs=9, prompt_max=7000,
            notes="MiniMax H3: 5–15 s at 2K with stereo sound. More than 5 reference images cost extra."),
    _hosted("gemini_omni", "Gemini Omni", "gemini-omni", [T2V, I2V, FLF, REF],
            durations=(3, 15, 1), default_seconds=10, duration_versions=["1.2-flash"],
            versions=(("1.2-flash", "Omni 1.2 Flash"), ("1.1-flash", "Omni 1.1 Flash")), default_version="1.2-flash",
            resolutions=("360p", "720p", "1080p", "4k"), default_resolution="720p",
            aspects=("16:9", "9:16"), default_aspect="16:9", max_refs=6, min_refs=3,
            notes="Google's Gemini Omni video, always with sound. 1.1 picks its own length (Civitai holds 10 s of Buzz "
                  "and refunds the rest); 1.2 lets you set 3–15 s. 1080p and 4k are upscaled."),
]
BY_ID = {e["id"]: e for e in HOSTED}


# ------------------------------------------------------------------------------------------------
# form
# ------------------------------------------------------------------------------------------------
def defaults(e: dict) -> dict:
    return {"operation": e["operations"][0], "version": e["default_version"], "tier": e["default_tier"],
            "resolution": e["default_resolution"], "aspect_ratio": e["default_aspect"],
            "duration": e["default_seconds"], "generate_audio": e["audio_default"], "end_image": None,
            "reference_images": [], "size": None, "width": None, "height": None, "fps": e["default_fps"],
            "frames": None}


def duration_range(e: dict, version: Optional[str]) -> dict:
    r = e["duration_range"]
    return (r.get("by_version") or {}).get(version or "") or r


def _pick(raw, options: List[dict], default):
    vals = [o["value"] for o in options]
    return raw if raw in vals else default


def normalize(e: dict, form: dict, raw: dict, target: str) -> List[dict]:
    """Fills `form` (already the video defaults for `e`) from `raw`; returns problems."""
    problems: List[dict] = []
    P = C.problem
    op = raw.get("operation")
    if op not in e["operations"]:
        if op not in (None, "", e["operations"][0]):
            problems.append(P("operation", f"{e['label']} doesn't do that. It does: "
                                           + ", ".join(o["label"].lower() for o in OPERATIONS if o["id"] in e["operations"]) + "."))
        op = e["operations"][0]
    form["operation"] = op
    form["version"] = _pick(raw.get("version"), e["version_options"], e["default_version"])
    form["tier"] = _pick(raw.get("tier"), e["tier_options"], e["default_tier"])
    if e.get("tier_versions") and form["version"] not in e["tier_versions"]:
        form["tier"] = e["default_tier"]
    form["resolution"] = _pick(raw.get("resolution"), e["resolution_options"], e["default_resolution"])
    form["aspect_ratio"] = _pick(raw.get("aspect_ratio"), e["aspect_options"], e["default_aspect"])

    prompt = str(raw.get("prompt") or "")
    if len(prompt) > e["prompt_max"]:
        problems.append(P("prompt", f"{e['label']} takes up to {e['prompt_max']:,} characters "
                                    f"(this one is {len(prompt):,})."))
    form["prompt"] = prompt[:10000]
    if not prompt.strip() and op not in e["prompt_optional_ops"]:
        problems.append(P("prompt", "Describe the video."))
    if e["negative"]:
        form["negative_prompt"] = str(raw.get("negative_prompt") or "")[:10000]

    rng = duration_range(e, form["version"])
    try:
        d = int(raw.get("duration", e["default_seconds"]))
    except (TypeError, ValueError):
        d = e["default_seconds"]
    if not (rng["min"] <= d <= rng["max"]) or (d - rng["min"]) % rng["step"]:
        vals = list(range(rng["min"], rng["max"] + 1, rng["step"]))
        allowed = ", ".join(map(str, vals)) + " s" if len(vals) <= 4 else f"{rng['min']}–{rng['max']} s"
        problems.append(P("duration", f"{e['label']} makes {allowed}."))
        d = min(vals, key=lambda v: abs(v - d))
    form["duration"] = d

    form["generate_audio"] = bool(raw.get("generate_audio", e["audio_default"])) if e["audio"] else False
    form["seed"] = C.seed_value(raw.get("seed")) if e["seed"] and (
        not e.get("seed_versions") or form["version"] in e["seed_versions"]) else None

    # images
    form["image"] = form["end_image"] = None
    form["reference_images"] = []
    if op in (I2V, FLF):
        img = C.image(raw.get("image")) or C.image((raw.get("images") or [None])[0])
        if not img:
            problems.append(P("image", "Add a start image: from the canvas, the output folder or an upload."
                              if op == I2V else "Add the first frame."))
        form["image"] = img
    if op == FLF:
        end = C.image(raw.get("end_image"))
        if not end:
            problems.append(P("end_image", "Add the last frame."))
        form["end_image"] = end
    if op == REF:
        refs = [r for r in (C.image(x) for x in (raw.get("reference_images") or [])) if r]
        lo, hi = e["min_reference_images"], e["max_reference_images"]
        if len(refs) < lo or len(refs) > hi:
            want = f"exactly {lo}" if lo == hi else f"{lo}–{hi}" if lo > 1 else f"up to {hi}"
            problems.append(P("reference_images", f"{e['label']} takes {want} reference image{'s' if hi > 1 else ''}."))
        form["reference_images"] = refs[:hi]
    form["images"] = [x for x in [form["image"], form["end_image"]] + form["reference_images"] if x]

    problems += _rules(e, form)
    return problems


def _rules(e: dict, f: dict) -> List[dict]:
    """The documented combinations each engine rejects."""
    P, out = C.problem, []
    eid, op = e["id"], f["operation"]
    if eid == "veo3" and f["tier"] == "lite":
        if f["version"] != "3.1":
            out.append(P("tier", "Lite needs Veo 3.1."))
        if op in (FLF, REF):
            out.append(P("operation", "Veo Lite takes at most a start image."))
    if eid == "seedance" and f["resolution"] == "1080p" and f["version"] in ("v2-fast", "v2.5"):
        out.append(P("resolution", "Seedance 2 Fast and 2.5 go up to 720p."))
    if eid == "gemini_omni" and f["version"] == "1.2-flash" and op == FLF and f["duration"] > 10:
        out.append(P("duration", "With a first and a last frame, Gemini Omni makes up to 10 s."))
    return out


def target_support(e: dict, form: dict) -> dict:
    return {"local": (False, e["local_why"]), "civitai": (True, None)}


# ------------------------------------------------------------------------------------------------
# Civitai (videoGen)
# ------------------------------------------------------------------------------------------------
class _Body:
    def __init__(self):
        self.inp: Dict[str, Any] = {}
        self.images: List[dict] = []

    def one(self, key: str, img: Optional[dict]):
        if img:
            self.inp[key] = None
            self.images.append({"path": ["input", key], "image": img})

    def many(self, key: str, imgs: List[dict]):
        imgs = [i for i in imgs if i]
        if imgs:
            self.inp[key] = [None] * len(imgs)
            for i, img in enumerate(imgs):
                self.images.append({"path": ["input", key, i], "image": img})


def to_orchestration(e: dict, form: dict) -> Dict[str, Any]:
    eng = e["civitai"]["engine"]
    op = form.get("operation") or e["operations"][0]
    b = _Body()
    inp = b.inp
    inp["engine"] = eng
    first, last, refs = form.get("image"), form.get("end_image"), list(form.get("reference_images") or [])
    dur, res, aspect = int(form["duration"]), form.get("resolution"), form.get("aspect_ratio")
    audio, tier, version = bool(form.get("generate_audio")), form.get("tier"), form.get("version")
    with_aspect = not e.get("aspect_ops") or op in e["aspect_ops"]

    if eng == "kling-v3":
        inp["operation"] = {T2V: "text-to-video", I2V: "image-to-video", FLF: "image-to-video",
                            REF: "reference-to-video"}[op]
        inp.update(prompt=form.get("prompt", ""), mode=tier, duration=dur, generateAudio=audio)
        if with_aspect:
            inp["aspectRatio"] = aspect
        if op in (I2V, FLF):
            b.one("sourceImage", first)
        if op == FLF:
            b.one("endImage", last)
        if op == REF:
            b.many("images", refs)
    elif eng == "veo3":
        # enablePromptEnhancer is left at its default (on): Civitai's site notes Veo 3.1 requires it.
        inp.update(version=version, mode=tier, prompt=form.get("prompt", ""), duration=dur, aspectRatio=aspect,
                   generateAudio=audio)
        if form.get("negative_prompt"):
            inp["negativePrompt"] = form["negative_prompt"]
        b.many("images", [first] if op == I2V else [first, last] if op == FLF else refs if op == REF else [])
    elif eng == "seedance":
        inp.update(model=version, prompt=form.get("prompt", ""), resolution=res, duration=dur, aspectRatio=aspect,
                   generateAudio=audio)
        b.many("images", [first] if op == I2V else [first, last] if op == FLF else refs if op == REF else [])
    elif eng == "grok":
        inp.update(version="v1.0", operation="image-to-video" if op == I2V else "text-to-video",
                   prompt=form.get("prompt", ""), duration=dur, resolution=res)
        if with_aspect:
            inp["aspectRatio"] = aspect
        if op == I2V:
            b.many("images", [first])
    elif eng == "vidu-q3":
        # The recipe doc says enableAudio; Civitai's own site client sends generateAudio (used here).
        inp.update(prompt=form.get("prompt", ""), duration=dur, resolution=res, turbo=tier == "turbo",
                   generateAudio=audio)
        if with_aspect:
            inp["aspectRatio"] = aspect
        b.many("images", [first] if op == I2V else [first, last] if op == FLF else [])
    elif eng == "vidu-q4":
        inp.update(operation="referenceToVideo" if op == REF else "imageToVideo", prompt=form.get("prompt", ""),
                   duration=dur, resolution=res)
        if op == REF:
            inp.update(aspectRatio=aspect, generateAudio=audio)
            b.many("referenceImages", refs)
        else:
            b.one("image", first)
    elif eng == "happyHorse":
        inp.update(version=version, operation={T2V: "textToVideo", I2V: "imageToVideo", REF: "referenceToVideo"}[op],
                   prompt=form.get("prompt", ""), resolution=res, duration=dur)
        if with_aspect:
            inp["aspectRatio"] = aspect
        if op == I2V:
            b.one("image", first)
        if op == REF:
            b.many("images", refs)
    elif eng == "flux":
        maxv = version == "v3.0-max"
        draft = not maxv and tier == "draft"
        # As Civitai's site client: a draft is 720p; with a start image the shape is "auto".
        inp.update(version=version, operation={T2V: "textToVideo", I2V: "imageToVideo",
                                               FLF: "imageToVideo" if maxv else "firstLastFrameToVideo"}[op],
                   prompt=form.get("prompt", ""), duration=dur, resolution="720p" if draft else res,
                   aspectRatio="auto" if op in (I2V, FLF) else aspect, generateAudio=audio)
        if not maxv:
            inp["draft"] = draft
        if op == I2V or (op == FLF and maxv):
            b.one("image", first)
            if op == FLF:
                b.one("endImage", last)
        elif op == FLF:
            b.one("startImage", first)
            b.one("endImage", last)
    elif eng == "minimax-h3":
        inp.update(prompt=form.get("prompt", ""), resolution=res, duration=dur, watermark=False)
        if with_aspect:
            inp["aspectRatio"] = aspect
        if op in (I2V, FLF):
            b.one("firstFrameImage", first)
        if op == FLF:
            b.one("lastFrameImage", last)
        if op == REF:
            b.many("referenceImages", refs)
    elif eng == "gemini-omni":
        inp.update(model=version, prompt=form.get("prompt", ""), resolution=res, aspectRatio=aspect)
        if not e.get("duration_versions") or version in e["duration_versions"]:
            inp["duration"] = dur
        b.many("images", [first] if op == I2V else [first, last] if op == FLF else refs if op == REF else [])
    else:  # pragma: no cover
        raise ValueError(f"{e['label']} can't run on Civitai yet.")

    if form.get("seed") is not None and e["seed"]:
        inp["seed"] = int(form["seed"]) % 2147483648
    unsupported = []
    if op in (I2V, FLF) and not first:
        unsupported.append("Add a start image.")
    if op == FLF and not last:
        unsupported.append("Add the last frame.")
    if op == REF and len(refs) < e["min_reference_images"]:
        unsupported.append(f"Add at least {e['min_reference_images']} reference image"
                           f"{'s' if e['min_reference_images'] > 1 else ''}.")
    return {"step": {"$type": "videoGen", "name": "video", "priority": form.get("priority") or "low", "input": inp},
            "workflow": {"tags": ["civicomfy", "civicomfy-video", f"civicomfy-{e['id'].replace('_', '-')}"]},
            "images": b.images, "unsupported": unsupported}
