"""Helpers for Create modes (session C). Modes import these instead of reimplementing resolve / form details.

    from . import common as C
    files, plan = [], {}
    main = C.catalog_file(env, "main:wan22_5b:wan2.2_ti2v_5B_fp16.safetensors", role="diffusion_model")
    files.append(main); plan["unet"] = main["load_name"]
    C.add_companions(env, files, plan, "wan22_5b", file_name=main["filename"])   # plan["clip"], plan["vae"]
    loras = await C.civitai_resources(env, form["resources"])                    # entries + plan["loras"]
"""
from __future__ import annotations

import asyncio
import copy
import random
from typing import Any, Dict, List, Optional, Tuple

from .. import form as F
from .. import resolve as R
from ..templates import Graph, image_ref, save_node, model_loras, model_clip_loras  # noqa: F401  (re-exported)

GB = 1024 ** 3


# ------------------------------------------------------------------------------------------------
# form values
# ------------------------------------------------------------------------------------------------
def clamp(v, lo, hi, default):
    return F._clamp(v, lo, hi, default)


def round_to(v: int, step: int) -> int:
    return F._round_to(int(v), int(step))


def image(v) -> Optional[dict]:
    """A form image {"filename","subfolder","type"} (validated: no path tricks), or None."""
    return F._image(v)


def resource(v, allowed: List[str]) -> Optional[dict]:
    """A form resource (LoRA / embedding...) with strength clamped, or None."""
    return F._resource(v, allowed)


def fill_seed(form: dict) -> dict:
    if form.get("seed") in (None, "", -1):
        form["seed"] = random.randint(1, 2 ** 50)
    return form


def seed_value(raw) -> Optional[int]:
    try:
        v = int(raw) if raw not in (None, "", -1) else None
    except (TypeError, ValueError):
        return None
    return v if v is None or 0 <= v < 2 ** 63 else None


def problem(field: str, message: str) -> dict:
    return {"field": field, "message": message}


# ------------------------------------------------------------------------------------------------
# files (entries have the shape create/resolve.py returns)
# ------------------------------------------------------------------------------------------------
def _catalog():
    return R._catalog()


def catalog_file(env, variant_id: str, role: str = "diffusion_model", name: Optional[str] = None) -> dict:
    """A catalog variant as a file entry: installed, or to download (with its download item).
    Gated Hugging Face files without a token come back "unavailable" with the fix."""
    cat = _catalog()
    v = cat.get_variant(variant_id) if cat else None
    if not v:
        return {"name": name or variant_id, "role": role, "folder": "", "filename": "", "size": 0,
                "state": "unavailable", "source": "catalog", "why": "Not in the companion catalog.", "load_name": None}
    e = R._catalog_entry(env, v, role=role, name=name or v.get("label"))
    if v.get("gated") and e["state"] == "download" and not env.hf_token_available():
        e["state"], e["why"] = "unavailable", ("Gated on Hugging Face: accept its licence there and add a Hugging Face "
                                               "token in Settings.")
    return e


def component_file(env, comp_key: str, role: Optional[str] = None, name: Optional[str] = None) -> dict:
    """One catalog component (text encoder, VAE, CLIP vision, latent upscaler, LoRA...) as a file entry: an installed
    variant if there is one, else the catalog's default."""
    cat = _catalog()
    raw = (cat._state()["components"].get(comp_key) if cat else None) or {}
    variants = raw.get("variants") or []
    if not variants:
        return {"name": name or comp_key, "role": role or "companion", "folder": "", "filename": "", "size": 0,
                "state": "unavailable", "source": "catalog", "why": "Not in the companion catalog.", "load_name": None}
    chosen = next((v for v in variants if env.installed(raw.get("folder") or "", v.get("filename") or "",
                                                         sha256=v.get("sha256"))), None)
    chosen = chosen or next((v for v in variants if v.get("default")), variants[0])
    chosen = dict(chosen, folder=chosen.get("folder") or raw.get("folder"))
    e = R._catalog_entry(env, chosen, role=role or raw.get("role") or "companion", name=name or raw.get("label"))
    if chosen.get("gated") and e["state"] == "download" and not env.hf_token_available():
        e["state"], e["why"] = "unavailable", ("Gated on Hugging Face: accept its licence there and add a Hugging Face "
                                               "token in Settings.")
    return e


def add_companions(env, files: List[dict], plan: dict, family_id: str, version_name: str = "",
                   file_name: str = "") -> None:
    """The family's required companions (text encoders, VAE...) from companions/catalog.json, added to `files`;
    sets plan["clip"] (list of text-encoder load names) and plan["vae"]."""
    cat = _catalog()
    if not cat:
        return
    comps = cat.get_companions_for_family(family_id, version_name, file_name)
    R._add_companions(env, files, plan, comps)


async def civitai_resources(env, resources: List[dict], folder: str = "loras", role: str = "lora"
                            ) -> Tuple[List[dict], List[dict]]:
    """Civitai (or local) LoRAs -> (file entries, plan loras [{"name","strength"}])."""
    entries, loras = [], []
    civ = [r for r in resources or [] if r.get("source") == "civitai" and r.get("version_id")]
    infos = {}
    if civ:
        got = await asyncio.gather(*(env.version_info(int(r["version_id"])) for r in civ), return_exceptions=True)
        for r, info in zip(civ, got):
            infos[int(r["version_id"])] = info if isinstance(info, dict) and not info.get("error") else None
    for r in resources or []:
        if r.get("source") == "local":
            hit = env.installed(r.get("folder") or folder, r.get("filename") or "")
            e = {"name": r.get("name") or r.get("filename"), "role": role, "folder": r.get("folder") or folder,
                 "filename": r.get("filename"), "size": 0, "source": "local",
                 "state": "installed" if hit else "unavailable", "load_name": (hit or {}).get("name") or r.get("filename")}
            if not hit:
                e["why"] = "Not found on this machine any more."
        else:
            info = infos.get(int(r["version_id"]))
            if not info:
                e = {"name": r.get("name") or f"Version {r['version_id']}", "role": role, "folder": folder,
                     "filename": r.get("filename"), "size": 0, "source": "civitai", "state": "unavailable",
                     "version_id": int(r["version_id"]), "why": "Couldn't look it up on Civitai.",
                     "load_name": r.get("filename")}
            else:
                f = R._primary_file(info, r.get("file_id"))
                label = r.get("name") or (info.get("model") or {}).get("name") or "LoRA"
                vname = r.get("version_name") or info.get("name")
                e = R._file_entry(env, name=f"{label} {vname}".strip() if vname else label, role=role, folder=folder,
                                  filename=(f or {}).get("name") or r.get("filename") or "", size=R._size(f),
                                  sha256=R._sha(f), version_id=int(r["version_id"]),
                                  download={"source": "civitai", "model_version_id": int(r["version_id"]),
                                            "file_id": (f or {}).get("id"), "folder": folder})
                e["thumbnail"] = R._thumb(info) or R._thumb_of(r.get("thumbnail"))
                bad = R._civitai_unavailable(info, True)
                if bad and e["state"] != "installed":
                    e["state"], e["why"] = "unavailable", bad[1]
        entries.append(e)
        loras.append({"name": e.get("load_name"), "strength": r.get("strength", 1.0)})
    return entries, loras


def lora_air_map(resources: List[dict]) -> Tuple[Dict[str, float], List[str]]:
    """Resources -> ({air: strength}, [names without an AIR]) for orchestration bodies."""
    loras, missing = {}, []
    for r in resources or []:
        if r.get("air"):
            loras[r["air"]] = float(r.get("strength", 1.0))
        else:
            missing.append(f"{r.get('name') or 'A LoRA'} has no Civitai reference.")
    return loras, missing
