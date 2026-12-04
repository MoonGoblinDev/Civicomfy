"""Companion catalog: what a Civitai base model / ComfyUI model family needs besides its own main file.

Pure Python, no network.  The bundled catalog.json (built by tools/build_catalog.py) is loaded lazily on first use.
When the installed ComfyUI workflow-templates package is newer than the one the catalog was built from, missing
sha256 values are filled from the templates' own hashes (never overriding a verified value).

Public API (contract C4):
    get_family(base_model, version_name="", file_name="") -> dict | None
    get_companions(base_model, version_name="", file_name="", include_extras=False) -> list[dict]
    get_companions_for_family(family_id, version_name="", file_name="", include_extras=False) -> list[dict]
    get_variant(variant_id) -> dict | None
    find_pair_hint(base_model, version_name) -> dict | None
    find_family_for_file(filename, repo=None) -> dict | None
    catalog_info() -> dict
"""
from __future__ import annotations

import copy
import functools
import json
import logging
import os
import re
import threading

logger = logging.getLogger("civicomfy")

CATALOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "catalog.json")

_LOCK = threading.Lock()
_STATE = None  # dict with the raw catalog + indexes


# ------------------------------------------------------------------------------------------------
# loading
# ------------------------------------------------------------------------------------------------
def _norm(text) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


_PREC_TOKEN = (r"(?:int8[_-]convrot|nvfp4(?:[_-]awq)?|mxfp8|fp4[_-]mixed|w4a8(?:[_-]gptq)?|fp8[_-]e4m3fn[_-]scaled|"
               r"fp8[_-]scaled(?:[_-]e4m3fn)?|fp8[_-]?mixed|fp8[_-]e4m3fn|fp8|bf16|fp16|fp32|int8|kj)")


def _norm_stem(filename) -> str:
    """File stem without extension and precision tokens (same rule as tools/build_catalog.py)."""
    s = os.path.basename(str(filename or "")).lower()
    s = re.sub(r"\.(safetensors|sft|ckpt|pt|pth|bin|gguf)$", "", s)
    prev = None
    while prev != s:
        prev = s
        s = re.sub(rf"[_.\-]{_PREC_TOKEN}(?=$|[_.\-])", "", s)
    return s.strip("_.-")


@functools.lru_cache(maxsize=512)
def _rx(pattern):
    try:
        return re.compile(pattern, re.IGNORECASE | re.DOTALL)
    except re.error:
        logger.warning("companions: bad regex in catalog: %r", pattern)
        return None


def _search(pattern, text) -> bool:
    rx = _rx(pattern)
    return bool(rx and rx.search(text or ""))


def _build_state(raw: dict) -> dict:
    st = {"raw": raw, "source": "bundled"}
    st["bm"] = {_norm(name): (name, rec) for name, rec in (raw.get("base_models") or {}).items()}
    st["aliases"] = {k: v["family"] for k, v in (raw.get("aliases") or {}).items()}
    st["families"] = raw.get("families") or {}
    st["components"] = raw.get("components") or {}
    order = raw.get("family_order") or sorted(st["families"])
    st["order"] = [f for f in order if f in st["families"]]
    variants = {}
    comp_stems = {}
    comp_families = {}
    for key, comp in st["components"].items():
        for v in comp.get("variants") or []:
            variants[v["id"]] = ("component", key, v)
            comp_stems.setdefault(_norm_stem(v.get("filename")), key)
    main_stems = {}
    for fid in st["order"]:
        fam = st["families"][fid]
        for v in fam.get("main_models") or []:
            variants[v["id"]] = ("main", fid, v)
            if fam.get("kind") != "llm":  # LLM "models" are text encoders other families use as companions
                main_stems.setdefault(_norm_stem(v.get("filename")), fid)
        for ref in fam.get("components") or []:
            comp_families.setdefault(ref["key"], fid)
        for key in fam.get("extras") or []:
            comp_families.setdefault(key, fid)
    st["variants"] = variants
    st["comp_stems"] = comp_stems
    st["main_stems"] = main_stems
    st["comp_families"] = comp_families
    st["files"] = raw.get("files") or {}
    return st


def _state() -> dict:
    global _STATE
    if _STATE is not None:
        return _STATE
    with _LOCK:
        if _STATE is not None:
            return _STATE
        raw = {}
        try:
            with open(CATALOG_PATH, encoding="utf-8") as fh:
                raw = json.load(fh)
        except Exception as e:  # missing / corrupt catalog: behave as an empty catalog
            logger.error("companions: cannot load %s: %s", CATALOG_PATH, e)
        st = _build_state(raw)
        try:
            if _refresh_from_templates(st):
                st["source"] = "bundled+templates"
        except Exception as e:  # never let the optional refresh break lookups
            logger.debug("companions: template refresh skipped: %s", e)
        _STATE = st
        return _STATE


def _installed_templates():
    """(version, templates_dir) of the installed comfyui_workflow_templates_json package, or (None, None)."""
    import importlib.util
    try:
        spec = importlib.util.find_spec("comfyui_workflow_templates_json")
    except Exception:
        spec = None
    if not spec or not spec.submodule_search_locations:
        return None, None
    tdir = os.path.join(list(spec.submodule_search_locations)[0], "templates")
    version = None
    try:
        from importlib import metadata
        version = metadata.version("comfyui_workflow_templates_json")
    except Exception:
        pass
    return version, (tdir if os.path.isdir(tdir) else None)


def _refresh_from_templates(st) -> bool:
    """Fill missing sha256 values from a NEWER installed templates package (by filename). Cheap when nothing to do."""
    missing = {}
    for kind, _key, v in st["variants"].values():
        if (v.get("source") or {}).get("type") == "hf" and not v.get("sha256"):
            missing.setdefault(v.get("filename"), []).append(v)
    if not missing:
        return False
    version, tdir = _installed_templates()
    if not tdir or not version or version == st["raw"].get("templates_package"):
        return False
    changed = False

    def walk(obj):
        nonlocal changed
        if isinstance(obj, dict):
            props = obj.get("properties")
            if isinstance(props, dict):
                for m in props.get("models") or []:
                    if not isinstance(m, dict):
                        continue
                    name, h = m.get("name"), str(m.get("hash") or "").lower()
                    if name in missing and re.fullmatch(r"[0-9a-f]{64}", h) and (m.get("hash_type") or "sha256").lower() == "sha256":
                        for v in missing[name]:
                            if not v.get("sha256"):
                                v["sha256"] = h
                                v["sha256_from"] = "templates"
                                changed = True
            for val in obj.values():
                walk(val)
        elif isinstance(obj, list):
            for val in obj:
                walk(val)

    for fn in sorted(os.listdir(tdir)):
        if fn.endswith(".json") and not fn.startswith("index"):
            try:
                with open(os.path.join(tdir, fn), encoding="utf-8") as fh:
                    walk(json.load(fh))
            except Exception:
                continue
    return changed


def reload_catalog() -> None:
    """Drop the cached catalog (tests / after rebuilding catalog.json)."""
    global _STATE
    with _LOCK:
        _STATE = None


# ------------------------------------------------------------------------------------------------
# resolution helpers
# ------------------------------------------------------------------------------------------------
def _resolve(base_model, version_name="", file_name=""):
    """-> (family dict, context string, base model name or None)."""
    st = _state()
    k = _norm(base_model)
    if not k:
        return None, "", None
    text = f"{version_name or ''} {os.path.basename(str(file_name or ''))}".lower()
    hit = st["bm"].get(k)
    if hit:
        name, rec = hit
        fid = rec.get("family")
        for rx, rfid in rec.get("routes") or []:
            if _search(rx, text):
                fid = rfid
                break
        fam = st["families"].get(fid)
        ctx = f"{rec.get('context') or ''} {name} {text}".lower()
        return fam, ctx, name
    fid = st["aliases"].get(k)
    fam = st["families"].get(fid) if fid else None
    return fam, f"{base_model} {text}".lower(), None


def _public_family(fam, base_model=None):
    if not fam:
        return None
    return {
        "id": fam["id"], "label": fam["label"], "main_folder": fam.get("main_folder"), "loader": fam.get("loader"),
        "self_contained": bool(fam.get("self_contained")), "notes": fam.get("notes") or "",
        "kind": fam.get("kind"), "classification": fam.get("classification"),
        "has_pair": bool(fam.get("pair")), "base_models": list(fam.get("base_models") or []),
        "base_model": base_model,
    }


def _companions(fam, ctx, version_name="", file_name="", include_extras=False):
    if not fam or fam.get("classification") not in ("family", "generic", "self_contained"):
        return []
    st = _state()
    out = []
    own = f"{version_name or ''} {os.path.basename(str(file_name or ''))}"
    aio_rx = (st["raw"].get("context_regexes") or {}).get("aio")
    if fam.get("self_contained"):
        refs = []
    elif fam.get("aio") and aio_rx and _search(aio_rx, own):
        refs = []  # all-in-one checkpoint: ships its own text encoder / VAE
    else:
        refs = fam.get("components") or []
    for ref in refs:
        if any(not _search(rx, ctx) for rx in ref.get("when") or []):
            continue
        if any(_search(rx, ctx) for rx in ref.get("unless") or []):
            continue
        comp = st["components"].get(ref["key"])
        if not comp or not comp.get("variants"):
            continue
        out.append(_component_entry(comp, ref, ctx))
    if include_extras:
        for key in fam.get("extras") or []:
            comp = st["components"].get(key)
            if comp and comp.get("variants"):
                entry = _component_entry(comp, {"key": key, "required": False, "note": ""}, ctx)
                entry["extra"] = True
                out.append(entry)
    return out


def _component_entry(comp, ref, ctx):
    variants = [copy.deepcopy(v) for v in comp["variants"]]
    chosen = None
    for rx, fn in ref.get("prefer") or []:
        if _search(rx, ctx):
            chosen = fn
            break
    chosen = chosen or ref.get("default")
    if chosen and any(v["filename"] == chosen and v["source"]["type"] == "hf" for v in variants):
        for v in variants:
            v["default"] = v["filename"] == chosen and v["source"]["type"] == "hf"
    if variants and not any(v.get("default") for v in variants):
        variants[0]["default"] = True
    elif sum(1 for v in variants if v.get("default")) > 1:
        seen = False
        for v in variants:
            if v.get("default"):
                v["default"] = not seen
                seen = True
    variants.sort(key=lambda v: (not v.get("default"), v["source"]["type"] != "hf"))
    return {
        "key": comp["key"], "role": comp["role"], "label": comp["label"], "folder": comp["folder"],
        "required": bool(ref.get("required", True)), "note": ref.get("note") or comp.get("note") or "",
        "variants": variants,
    }


# ------------------------------------------------------------------------------------------------
# public API
# ------------------------------------------------------------------------------------------------
def get_family(base_model: str, version_name: str = "", file_name: str = ""):
    """Family for a Civitai base model name (or a family id / alias / template tag). None if unknown.

    version_name / file_name may route to a sibling family (e.g. 'Hunyuan Video' + '1.5' -> HunyuanVideo 1.5).
    """
    try:
        fam, _ctx, name = _resolve(base_model, version_name, file_name)
        return _public_family(fam, name)
    except Exception as e:
        logger.warning("companions: get_family(%r) failed: %s", base_model, e)
        return None


def get_companions(base_model: str, version_name: str = "", file_name: str = "", include_extras: bool = False):
    """Components a model of this base model needs beyond its own main file (see contract C4)."""
    try:
        fam, ctx, _name = _resolve(base_model, version_name, file_name)
        return _companions(fam, ctx, version_name, file_name, include_extras)
    except Exception as e:
        logger.warning("companions: get_companions(%r) failed: %s", base_model, e)
        return []


def get_companions_for_family(family_id: str, version_name: str = "", file_name: str = "", include_extras: bool = False):
    """Same as get_companions, for a family id (e.g. from find_family_for_file)."""
    try:
        st = _state()
        fam = st["families"].get(family_id)
        if not fam:
            fid = st["aliases"].get(_norm(family_id))
            fam = st["families"].get(fid) if fid else None
        if not fam:
            return []
        # Only the caller's version / file name drive the rules here (no base-model context): a family with
        # several base models (e.g. Wan 2.2 T2V and I2V) is told apart by its file name.
        ctx = f"{version_name or ''} {os.path.basename(str(file_name or ''))}".lower()
        return _companions(fam, ctx, version_name, file_name, include_extras)
    except Exception as e:
        logger.warning("companions: get_companions_for_family(%r) failed: %s", family_id, e)
        return []


def get_variant(variant_id: str):
    """One variant by id, plus its component's key/role/label/folder (or family + role 'main' for main models)."""
    try:
        st = _state()
        hit = st["variants"].get(str(variant_id or ""))
        if not hit:
            return None
        kind, owner, v = hit
        out = copy.deepcopy(v)
        if kind == "component":
            comp = st["components"][owner]
            out.update({"component_key": owner, "key": owner, "role": comp["role"], "label": comp["label"], "folder": comp["folder"]})
        else:
            fam = st["families"][owner]
            out.update({"component_key": None, "key": None, "role": "main", "label": fam["label"], "family": owner,
                        "folder": v.get("folder") or fam.get("main_folder")})
        return out
    except Exception as e:
        logger.warning("companions: get_variant(%r) failed: %s", variant_id, e)
        return None


def find_pair_hint(base_model: str, version_name: str):
    """For high/low-noise pairs (Wan 2.2 A14B, ...): which half this version is and how to find its sibling."""
    try:
        fam, _ctx, _name = _resolve(base_model, version_name, "")
        if not fam or not fam.get("pair"):
            return None
        rx = _state()["raw"].get("context_regexes") or {}
        text = str(version_name or "").lower()
        high, low = _search(rx.get("high", r"high"), text), _search(rx.get("low", r"low"), text)
        if high and not low:
            return {"role": "high_noise", "pair_role": "low_noise", "pattern": rx.get("low")}
        if low and not high:
            return {"role": "low_noise", "pair_role": "high_noise", "pattern": rx.get("high")}
        return None
    except Exception as e:
        logger.warning("companions: find_pair_hint(%r) failed: %s", base_model, e)
        return None


def _base_model_key(fam, filename=""):
    bms = fam.get("base_models") or []
    if not bms:
        return fam["id"]
    name = str(filename or "").lower()
    name_n = _norm(name)
    recs = _state()["raw"].get("base_models") or {}
    best, best_score = bms[0], -1
    for bm in bms:
        text = f"{bm} {(recs.get(bm) or {}).get('context') or ''}".lower()
        toks = [t for t in re.split(r"[^a-z0-9.]+", text) if len(t) >= 2]
        score = sum(1 for t in toks if t in name or (_norm(t) and _norm(t) in name_n))
        if score > best_score:
            best, best_score = bm, score
    return best


def _file_result(fid, role, component_key, filename, families=None):
    st = _state()
    fam = st["families"].get(fid)
    if not fam:
        return None
    return {"family": _public_family(fam, None), "base_model_key": _base_model_key(fam, filename), "role": role,
            "component_key": component_key, "families": families or [fid]}


def find_family_for_file(filename: str, repo: str | None = None):
    """Reverse lookup from a model file name and/or an HF repo id.

    -> {"family": <get_family dict>, "base_model_key": str, "role": "main"|"companion", "component_key": str|None,
        "families": [every family that uses the file]}  or None.
    """
    try:
        st = _state()
        base = os.path.basename(str(filename or "").replace("\\", "/"))
        if base:
            entries = st["files"].get(base)
            if entries:
                fams = list(dict.fromkeys(e["family"] for e in entries))
                main = [e for e in entries if e["role"] == "main"
                        and (st["families"].get(e["family"]) or {}).get("kind") != "llm"]
                comp = [e for e in entries if e["role"] == "companion"]
                e = main[0] if main else (comp[0] if comp else entries[0])
                return _file_result(e["family"], e["role"], e.get("component_key"), base, fams)
            stem = _norm_stem(base)
            if stem in st["main_stems"]:
                return _file_result(st["main_stems"][stem], "main", None, base)
            if stem in st["comp_stems"]:
                key = st["comp_stems"][stem]
                fid = st["comp_families"].get(key)
                if fid:
                    return _file_result(fid, "companion", key, base)
            low = base.lower()
            for fid in st["order"]:
                fam = st["families"][fid]
                if any(_search(p, low) for p in fam.get("patterns") or []):
                    return _file_result(fid, "main", None, base)
        if repo:
            r = str(repo).strip()
            r = re.sub(r"^https?://(www\.)?(huggingface\.co|hf\.co)/", "", r).strip("/")
            r = "/".join(r.split("/")[:2]).lower()
            for fid in st["order"]:
                if r in {x.lower() for x in st["families"][fid].get("repos") or []}:
                    return _file_result(fid, "main", None, base)
        return None
    except Exception as e:
        logger.warning("companions: find_family_for_file(%r) failed: %s", filename, e)
        return None


def catalog_info() -> dict:
    st = _state()
    raw = st["raw"]
    return {"version": raw.get("version"), "families": len(st["families"]), "source": st["source"],
            "generated_at": raw.get("generated_at"), "components": len(st["components"]),
            "base_models": len(raw.get("base_models") or {}), "templates_package": raw.get("templates_package")}
