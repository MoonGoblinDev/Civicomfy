"""Form -> the files it needs, what's already here, and whether it can run (2.0 Create). OWNER: session C.

`resolve(form, target, env)` (async) answers POST /civicomfy/create/resolve and plans local runs:
- the chosen Civitai version (or built-in catalog model, or a local file), its family's companion files from
  companions/catalog.json, LoRAs / embeddings / VAE, and ControlNet models;
- each checked against the library (session B's library.index: by version id, by hash, then by file name);
- disk free against the download total, GPU memory from ComfyUI (Apple `mps` is unified memory: "of 24 GB
  shared"), node classes the graph needs that aren't installed (ControlNet preprocessors need
  comfyui_controlnet_aux), blockers with a `switch_to` suggestion, and `can_run` per target.

The environment (`Env`) is injectable so tests run against a fake library and fake Civitai.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from typing import Any, Dict, List, Optional, Tuple

from . import form as F
from . import graph_builder as GB

log = logging.getLogger("civicomfy")

GB_ = 1024 ** 3

# Default ControlNet models when the form doesn't pick one (Hugging Face, fp16 safetensors).
_CN_SD15_REPO = "comfyanonymous/ControlNet-v1-1_fp16_safetensors"
_CN_SD15 = {
    "canny": ("control_v11p_sd15_canny_fp16.safetensors", "8932b66e15aae835b3490dbf989f56c253104cee08a88bf21283762f557c9f10"),
    "depth": ("control_v11f1p_sd15_depth_fp16.safetensors", "1c4a79aa52fb63f607cb9ff479ea5aa1923b6ceb21267bd14b69bd05d7b617be"),
    "depth_midas": ("control_v11f1p_sd15_depth_fp16.safetensors", "1c4a79aa52fb63f607cb9ff479ea5aa1923b6ceb21267bd14b69bd05d7b617be"),
    "openpose": ("control_v11p_sd15_openpose_fp16.safetensors", "4003c1da17b0e4ba444e02140e1c0d83bb24b79e4dcfd613c3a554d38f0f89c7"),
    "dwpose": ("control_v11p_sd15_openpose_fp16.safetensors", "4003c1da17b0e4ba444e02140e1c0d83bb24b79e4dcfd613c3a554d38f0f89c7"),
    "lineart": ("control_v11p_sd15_lineart_fp16.safetensors", "10559106d1bb8196298b7a81565ede9279295d2b2df15165b9dbe189994def56"),
    "lineart_anime": ("control_v11p_sd15s2_lineart_anime_fp16.safetensors", "067bf845109afdd1049bd9553d44faed1ad53691bd6b5ac9ee31c87466ef7c27"),
    "scribble": ("control_v11p_sd15_scribble_fp16.safetensors", "99edfd25b54c18c0ab19fba8c5618f741aac1f8c3101e7fa62cce925ad87ae68"),
    "softedge": ("control_v11p_sd15_softedge_fp16.safetensors", "e78fea5b4599fec2ecd7e3f14b171feb290b88200c95d569ec0ff59a19bc3478"),
    "mlsd": ("control_v11p_sd15_mlsd_fp16.safetensors", "0d689682fcc9341581b788524ab813cda789acdbc16bdbecbd1b9d2221e119b7"),
    "normal": ("control_v11p_sd15_normalbae_fp16.safetensors", "79864bfc3a1df58ed35bd92fc8dd1e4d7b85cac424cc427b9049ddc7647cceec"),
    "tile": ("control_v11f1e_sd15_tile_fp16.safetensors", "2f31868eedb243a77932e3c63907a6ba0a2058b6d65b5c27b89ee1b7f618ea33"),
}
_CN_SD15_SIZE = 722601100
# One union ControlNet for every SDXL-family preprocessor (SetUnionControlNetType picks the mode).
_CN_SDXL_UNION = {"repo": "xinsir/controlnet-union-sdxl-1.0", "path": "diffusion_pytorch_model_promax.safetensors",
                  "filename": "xinsir_controlnet_union_sdxl_promax.safetensors", "size": 2513342408,
                  "sha256": "9fae2e50cb431bfcbe05822b59ec2228df545ef27f711dea8949e9f4ed9f7cdc"}

_FOLDER_BY_TYPE = {"checkpoint": "checkpoints", "lora": "loras", "embedding": "embeddings", "vae": "vae",
                   "controlnet": "controlnet"}


class Env:
    """Everything resolve needs from the outside world. The default reads ComfyUI and Civitai."""

    def __init__(self, request=None):
        self.request = request
        self._versions: Dict[int, dict] = {}

    # --- Civitai -------------------------------------------------------------------------------
    async def can_generate(self, version_id: int) -> Optional[bool]:
        return await asyncio.to_thread(_can_generate, int(version_id), self._key())

    async def version_info(self, version_id: int) -> Optional[dict]:
        return await asyncio.to_thread(_cached_version, int(version_id), self._key())

    def _key(self) -> Optional[str]:
        try:
            from ..api.civitai_key import get_civitai_key
            return get_civitai_key(self.request)
        except Exception:
            return os.environ.get("CIVITAI_API_KEY") or None

    # --- library -------------------------------------------------------------------------------
    def installed(self, folder: str, filename: str, version_id: Optional[int] = None,
                  sha256: Optional[str] = None) -> Optional[dict]:
        """-> {"path", "name"} (name = what a loader node takes, relative to the folder root) or None."""
        try:
            from ..library import index as lib
        except Exception:
            lib = None
        hit = None
        if lib is not None:
            try:
                if version_id:
                    hit = (lib.lookup_versions([int(version_id)]) or {}).get(int(version_id))
                if not hit and sha256:
                    hit = (lib.lookup_hashes([sha256.lower()]) or {}).get(sha256.lower())
                if not hit and filename:
                    hit = lib.find_by_filename(folder, filename)
            except Exception:
                log.debug("[Civicomfy] library lookup failed", exc_info=True)
        path = (hit or {}).get("path")
        if not path and filename:
            try:
                from ..utils.helpers import find_installed
                path = find_installed(folder, filename)
            except Exception:
                path = None
        if not path or not os.path.isfile(path):
            return None
        hit_folder = (hit or {}).get("folder") or folder
        return {"path": path, "name": loader_name(hit_folder, path) or loader_name(folder, path)
                or os.path.basename(path)}

    # --- machine -------------------------------------------------------------------------------
    def disk_free(self, folder: str) -> Optional[int]:
        try:
            import folder_paths
            roots = [p for p in folder_paths.get_folder_paths(folder) if p]
            path = next((p for p in roots if os.path.isdir(p)), None) or folder_paths.models_dir
            return int(shutil.disk_usage(path).free)
        except Exception:
            return None

    def gpu(self) -> Optional[dict]:
        try:
            import comfy.model_management as mm
            dev = mm.get_torch_device()
            kind = getattr(dev, "type", str(dev))
            total = int(mm.get_total_memory(dev))
            name = mm.get_torch_device_name(dev) if hasattr(mm, "get_torch_device_name") else kind
            return {"kind": kind, "name": name, "total": total, "shared": kind == "mps" or kind == "cpu"}
        except Exception:
            return None

    def node_classes(self) -> Optional[set]:
        try:
            import nodes
            return set(nodes.NODE_CLASS_MAPPINGS.keys())
        except Exception:
            return None

    def library_files(self, folder: str) -> List[dict]:
        """Library rows for a folder (session B's index): [{filename, subdir, civitai: {...} | None}]."""
        try:
            from ..library import index as lib
            return list((lib.list_files(folder, limit=500) or {}).get("items") or [])
        except Exception:
            return []

    def hf_token_available(self) -> bool:
        try:
            from ..server.utils import resolve_hf_token
            return bool(resolve_hf_token(None))
        except Exception:
            return bool(os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN"))


_VERSION_CACHE: Dict[Tuple[int, bool], Tuple[float, dict]] = {}
_VERSION_TTL = 600.0


def _cached_version(version_id: int, key: Optional[str]) -> Optional[dict]:
    ck = (version_id, bool(key))
    hit = _VERSION_CACHE.get(ck)
    if hit and time.time() - hit[0] < _VERSION_TTL:
        return hit[1]
    from ..api.civitai import CivitaiAPI
    data = CivitaiAPI(key).get_model_version_info(version_id)
    if isinstance(data, dict) and not data.get("error"):
        _VERSION_CACHE[ck] = (time.time(), data)
    return data


_GEN_CACHE: Dict[int, tuple] = {}
_GEN_TTL = 900.0


def _can_generate(version_id: int, key: Optional[str]) -> Optional[bool]:
    """Civitai's own canGenerate for a version (GET /api/generation/data?type=modelVersion): whether its creator lets
    Civitai's generator use it. Cached 15 min. None when Civitai couldn't say (then the run's estimate decides)."""
    hit = _GEN_CACHE.get(version_id)
    if hit and time.time() - hit[0] < _GEN_TTL:
        return hit[1]
    try:
        import requests
        from ..api.civitai import USER_AGENT
        headers = {"User-Agent": USER_AGENT, **({"Authorization": f"Bearer {key}"} if key else {})}
        r = requests.get("https://civitai.com/api/generation/data", params={"type": "modelVersion", "id": version_id},
                         headers=headers, timeout=(5, 15))
        if not r.ok:
            return None
        res = next((x for x in (r.json() or {}).get("resources") or [] if x.get("id") == version_id), None)
        val = None if res is None or res.get("canGenerate") is None else bool(res["canGenerate"])
    except Exception:
        return None
    _GEN_CACHE[version_id] = (time.time(), val)
    return val


async def civitai_refusals(form: dict, env: "Env") -> List[dict]:
    """The Civitai-picked model and resources Civitai's generator won't run: [{version_id, name, kind}]."""
    picks = []
    m = form.get("model") if isinstance(form.get("model"), dict) else {}
    if m.get("source") == "civitai" and m.get("version_id"):
        picks.append({"version_id": int(m["version_id"]), "name": m.get("name") or "The model", "kind": "model"})
    for r in form.get("resources") or []:
        if r.get("version_id"):
            picks.append({"version_id": int(r["version_id"]), "name": r.get("name") or "A resource",
                          "kind": r.get("type") or "lora"})
    if not picks:
        return []
    check = getattr(env, "can_generate", None)
    if check is None:  # test environments: nothing to ask
        return []
    vals = await asyncio.gather(*[check(p["version_id"]) for p in picks])
    return [p for p, ok in zip(picks, vals) if ok is False]


def loader_name(folder: str, path: str) -> Optional[str]:
    """Absolute path -> the name ComfyUI's loader takes ("sub/x.safetensors"), or None if outside the folder."""
    try:
        import folder_paths
        for root in folder_paths.get_folder_paths(folder):
            root = os.path.abspath(root)
            ap = os.path.abspath(path)
            if ap.startswith(root.rstrip(os.sep) + os.sep):
                return os.path.relpath(ap, root).replace(os.sep, "/")
    except Exception:
        return None
    return None


# ------------------------------------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------------------------------------
def _primary_file(info: dict, file_id: Optional[int] = None) -> Optional[dict]:
    files = [f for f in (info.get("files") or []) if isinstance(f, dict)]
    if file_id:
        for f in files:
            if str(f.get("id")) == str(file_id):
                return f
    model_files = [f for f in files if f.get("type") in (None, "Model", "Pruned Model")]
    for f in model_files or files:
        if f.get("primary"):
            return f
    safet = [f for f in (model_files or files) if str(f.get("name", "")).lower().endswith(".safetensors")]
    return (safet or model_files or files or [None])[0]


def _sha(f: Optional[dict]) -> Optional[str]:
    h = ((f or {}).get("hashes") or {}).get("SHA256")
    return h.lower() if isinstance(h, str) and re.fullmatch(r"[0-9a-fA-F]{64}", h) else None


def _size(f: Optional[dict]) -> int:
    try:
        return int(float((f or {}).get("sizeKB") or 0) * 1024)
    except (TypeError, ValueError):
        return 0


def _thumb(info: Optional[dict]) -> Optional[dict]:
    """A version's first image as {"url", "type", "nsfw_level"} (the same picture Library shows)."""
    for im in (info or {}).get("images") or []:
        if isinstance(im, dict) and im.get("url"):
            return {"url": im["url"], "type": im.get("type") or "image", "nsfw_level": int(im.get("nsfwLevel") or 0)}
    return None


def _thumb_of(v) -> Optional[dict]:
    if isinstance(v, dict) and v.get("url"):
        return {"url": v["url"], "type": v.get("type") or "image", "nsfw_level": int(v.get("nsfw_level") or 0)}
    if isinstance(v, str) and v:
        return {"url": v, "type": "image", "nsfw_level": 0}
    return None


def _fmt_gb(n: int) -> str:
    return f"{n / GB_:.1f} GB" if n >= GB_ else f"{max(1, round(n / 1024 ** 2))} MB"


def _catalog():
    try:
        from ..companions import catalog
        return catalog
    except Exception:
        return None


def _civitai_unavailable(info: dict, target_local: bool) -> Optional[Tuple[str, str]]:
    """Reasons a version can't be downloaded: (code, message) or None."""
    uc = info.get("usageControl")
    if uc and uc != "Download":
        return ("generation_only", "Its creator allows generation only, so it can't be downloaded. "
                                   "Run it on Civitai.")
    if info.get("availability") == "EarlyAccess" or info.get("earlyAccessEndsAt"):
        return ("early_access", "Early access: it can't be downloaded until you buy it. Open it on Civitai.")
    if info.get("status") and info.get("status") != "Published":
        return ("unpublished", "This version isn't published. Pick another version.")
    return None


# ------------------------------------------------------------------------------------------------
# resolve
# ------------------------------------------------------------------------------------------------
async def resolve(raw_form: dict, target: str = "local", env: Optional[Env] = None) -> Dict[str, Any]:
    """The contract's create/resolve response, plus "warnings", "form" (normalized) and "plan"
    (the `files` dict graph_builder.build takes; None when the form can't be built here)."""
    env = env or Env()
    target = "civitai" if target == "civitai" else "local"
    from . import modes as M
    mode = M.mode_of(raw_form)
    if mode:
        return await _resolve_mode(mode, raw_form, target, env)
    form, problems = F.normalize(raw_form, target)
    eco = F.ecosystem(form["ecosystem"])
    files: List[dict] = []
    blockers: List[dict] = []
    warnings: List[dict] = []
    plan: Dict[str, Any] = {"loras": [], "embeddings": [], "controlnets": []}
    version_info: Optional[dict] = None
    family_class: Optional[str] = None

    for p in problems:
        blockers.append({"code": "form", "field": p["field"], "message": p["message"]})

    catalog = _catalog()
    model = form.get("model") or {}

    # ---------------- main model ----------------
    if model.get("source") == "civitai" and model.get("version_id"):
        version_info = await env.version_info(int(model["version_id"]))
        if not isinstance(version_info, dict) or version_info.get("error"):
            status = (version_info or {}).get("status_code")
            msg = ("This model version wasn't found on Civitai." if status == 404 else
                   "Couldn't reach Civitai to check this model." if status is None else
                   f"Civitai refused the lookup (HTTP {status}).")
            blockers.append({"code": "model_lookup", "message": msg})
            version_info = None
        else:
            fam = catalog.get_family(version_info.get("baseModel") or model.get("base_model") or "",
                                     version_info.get("name") or "") if catalog else None
            family_class = (fam or {}).get("classification")
            f = _primary_file(version_info, model.get("file_id"))
            filename = (f or {}).get("name") or model.get("filename") or ""
            comps = []
            if eco["local"] == "template" and catalog and fam:
                comps = catalog.get_companions(version_info.get("baseModel") or "", version_info.get("name") or "",
                                               filename)
            aio = eco["local"] == "core" or (fam or {}).get("self_contained") or (eco["local"] == "template" and not comps)
            folder = "checkpoints" if aio else "diffusion_models"
            entry = _file_entry(env, name=f"{model.get('name') or version_info.get('model', {}).get('name', 'Model')} "
                                          f"{model.get('version_name') or version_info.get('name') or ''}".strip(),
                                role="checkpoint" if aio else "diffusion_model", folder=folder, filename=filename,
                                size=_size(f), sha256=_sha(f), version_id=int(model["version_id"]),
                                download={"source": "civitai", "model_version_id": int(model["version_id"]),
                                          "file_id": (f or {}).get("id"), "folder": folder})
            entry["thumbnail"] = _thumb(version_info) or _thumb_of(model.get("thumbnail"))
            bad = _civitai_unavailable(version_info, True)
            if bad and entry["state"] != "installed":
                entry["state"], entry["why"] = "unavailable", bad[1]
            files.append(entry)
            if aio:
                plan["checkpoint"] = entry["load_name"]
            else:
                plan["unet"] = entry["load_name"]
            plan["recipe"] = _recipe_for(eco, form, version_info.get("name") or "", filename)
            if not aio:
                _add_companions(env, files, plan, comps)
    elif model.get("source") == "builtin":
        bm = F.builtin_model(eco, model) or {}
        variant_id = bm.get("variant_id")
        recipe = bm.get("recipe")
        if eco["id"] == "qwen_image" and form["operation"] == "editImage":
            variant_id, recipe = "main:qwen_image:qwen_image_edit_2511_fp8mixed.safetensors", "qwen_image_edit"
        v = catalog.get_variant(variant_id) if (catalog and variant_id) else None
        fam_info = catalog.get_family(eco["family"]) if catalog else None
        family_class = (fam_info or {}).get("classification")
        plan["recipe"] = recipe
        if not v:
            blockers.append({"code": "catalog", "message": f"{bm.get('label') or 'This model'} isn't in the catalog."})
        else:
            unets = []
            for vid in [variant_id] + ([bm["pair_variant_id"]] if bm.get("pair_variant_id") else []):
                vv = catalog.get_variant(vid) if vid != variant_id else v
                if not vv:
                    continue
                e = _catalog_entry(env, vv, role="diffusion_model", name=vv.get("label") if vid != variant_id else
                                   (bm.get("label") or vv.get("label")))
                if vv.get("gated") and e["state"] == "download" and not env.hf_token_available():
                    e["state"], e["why"] = "unavailable", ("Gated on Hugging Face: accept its licence there and add "
                                                           "a Hugging Face token in Settings.")
                files.append(e)
                unets.append(e["load_name"])
            plan["unet"] = unets if len(unets) > 1 else (unets[0] if unets else None)
            if catalog:
                comps = catalog.get_companions_for_family(eco["family"], bm.get("label") or "", v.get("filename") or "")
                _add_companions(env, files, plan, comps)
    elif model.get("source") == "local":
        folder = model.get("folder") or "checkpoints"
        hit = env.installed(folder, model.get("filename") or "")
        e = {"name": model.get("filename"), "role": "checkpoint" if folder == "checkpoints" else "diffusion_model",
             "folder": folder, "filename": model.get("filename"), "size": 0,
             "state": "installed" if hit else "unavailable", "source": "local",
             "load_name": (hit or {}).get("name") or model.get("filename")}
        if not hit:
            e["why"] = "Not found on this machine any more."
        files.append(e)
        if folder == "checkpoints":
            plan["checkpoint"] = e["load_name"]
        else:
            plan["unet"] = e["load_name"]
            if catalog:
                _add_companions(env, files, plan, catalog.get_companions_for_family(eco["family"], "",
                                                                                    model.get("filename") or ""))
        plan["recipe"] = _recipe_for(eco, form, "", model.get("filename") or "")
    elif eco.get("requires_model"):
        pass  # already a "form" blocker

    if eco["local"] == "core" or eco["local"] == "template":
        family_class = family_class or "family"

    # ---------------- resources ----------------
    infos = {}
    civ_res = [r for r in form["resources"] + ([form["vae"]] if form.get("vae") else [])
               + [cn["model"] for cn in form["control_nets"] if cn.get("model")]
               if r.get("source") == "civitai"]
    if civ_res:
        got = await asyncio.gather(*(env.version_info(int(r["version_id"])) for r in civ_res), return_exceptions=True)
        for r, info in zip(civ_res, got):
            infos[int(r["version_id"])] = info if isinstance(info, dict) and not info.get("error") else None

    def res_entry(r: dict, kind: str) -> Optional[dict]:
        folder = _FOLDER_BY_TYPE[kind]
        if r.get("source") == "local":
            hit = env.installed(r.get("folder") or folder, r.get("filename") or "")
            e = {"name": r.get("name") or r.get("filename"), "role": kind, "folder": r.get("folder") or folder,
                 "filename": r.get("filename"), "size": 0, "source": "local",
                 "state": "installed" if hit else "unavailable",
                 "load_name": (hit or {}).get("name") or r.get("filename")}
            if not hit:
                e["why"] = "Not found on this machine any more."
            return e
        info = infos.get(int(r["version_id"]))
        if not info:
            return {"name": r.get("name") or f"Version {r['version_id']}", "role": kind, "folder": folder,
                    "filename": r.get("filename"), "size": 0, "source": "civitai", "state": "unavailable",
                    "version_id": int(r["version_id"]), "why": "Couldn't look it up on Civitai.",
                    "load_name": r.get("filename")}
        f = _primary_file(info, r.get("file_id"))
        label = f"{r.get('name') or (info.get('model') or {}).get('name') or 'Resource'}"
        vname = r.get("version_name") or info.get("name")
        e = _file_entry(env, name=f"{label} {vname}".strip() if vname else label, role=kind, folder=folder,
                        filename=(f or {}).get("name") or r.get("filename") or "", size=_size(f), sha256=_sha(f),
                        version_id=int(r["version_id"]),
                        download={"source": "civitai", "model_version_id": int(r["version_id"]),
                                  "file_id": (f or {}).get("id"), "folder": folder})
        e["thumbnail"] = _thumb(info) or _thumb_of(r.get("thumbnail"))
        bad = _civitai_unavailable(info, True)
        if bad and e["state"] != "installed":
            e["state"], e["why"] = "unavailable", bad[1]
        res_base = str(info.get("baseModel") or "")
        res_eco = F.ecosystem_for_base_model(res_base)
        if res_eco and not _compatible(eco["id"], res_eco):
            warnings.append({"code": "base_model", "message": f"{e['name']} is made for {res_base}, not "
                                                              f"{eco['label']}; it may not work."})
        if kind == "embedding":
            e["triggers"] = list(info.get("trainedWords") or r.get("trigger_words") or [])
        return e

    for r in form["resources"]:
        e = res_entry(r, "embedding" if r["type"] == "embedding" else "lora")
        if not e:
            continue
        files.append(e)
        if r["type"] == "embedding":
            stem = os.path.splitext(e.get("load_name") or e.get("filename") or "")[0]
            plan["embeddings"].append({"name": stem, "triggers": e.get("triggers") or [],
                                       "negative": bool(r.get("negative"))})
        else:
            plan["loras"].append({"name": e.get("load_name"), "strength": r.get("strength", 1.0)})
    if form.get("vae"):
        e = res_entry(form["vae"], "vae")
        if e:
            files.append(e)
            plan["vae_override"] = e.get("load_name")

    # ---------------- ControlNets ----------------
    for i, cn in enumerate(form["control_nets"]):
        if cn.get("model"):
            e = res_entry(cn["model"], "controlnet")
            files.append(e)
            plan["controlnets"].append({"name": e.get("load_name"), "union_type": None})
            continue
        e, union = _default_controlnet(env, eco["id"], cn.get("preprocessor") or "none")
        if not e:
            blockers.append({"code": "controlnet", "message": f"Pick a ControlNet model for {eco['label']}."})
            continue
        if not any(x.get("filename") == e["filename"] for x in files):
            files.append(e)
        plan["controlnets"].append({"name": e.get("load_name"), "union_type": union})

    # ---------------- targets ----------------
    support = F.target_support(form, version_info, family_class)
    local_ok, local_why = support["local"]
    civ_ok, civ_why = support["civitai"]
    refused = await civitai_refusals(form, env) if civ_ok else []
    if refused:
        names = [p["name"] for p in refused]
        listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
        civ_ok = False
        civ_why = (f"Civitai's generator can't use {listed}: "
                   f"{'its creator hasn' if len(names) == 1 else 'their creators haven'}'t enabled on-site generation. "
                   "This can only run locally.")

    # ---------------- machine checks (local) ----------------
    download = [f for f in files if f["state"] == "download"]
    download_bytes = sum(int(f.get("size") or 0) for f in download)
    main_folder = next((f["folder"] for f in files if f["role"] in ("checkpoint", "diffusion_model")), "checkpoints")
    disk_free = env.disk_free(main_folder)
    gpu = env.gpu()
    gpu_out = None
    if gpu:
        need = _vram_need(eco, files)
        fits = _fits(gpu, need)
        gpu_out = {"kind": gpu["kind"], "name": gpu.get("name"), "total": gpu["total"], "shared": bool(gpu["shared"]),
                   "need": need, "fits": fits, "label": _gpu_label(gpu, fits)}

    missing_nodes: List[dict] = []
    graph_ok = False
    built = None
    if local_ok and eco["local"]:
        try:
            built = GB.build(dict(form, seed=form.get("seed") or 0), _plan_for_build(plan))
            graph_ok = True
        except GB.BuildError as e:
            if not any(b["code"] == "form" for b in blockers):
                blockers.append({"code": "graph", "message": str(e)})
        except Exception as e:  # never let a builder bug break resolve
            log.warning("[Civicomfy] Create: graph build failed: %s", e, exc_info=True)
            blockers.append({"code": "graph", "message": "Civicomfy couldn't build this graph."})
        if built:
            known = env.node_classes()
            if known is not None:
                for cls in GB.node_classes(built["prompt"]):
                    if cls not in known:
                        pack = GB.AUX_PACK if cls == GB.AUX_NODE else None
                        missing_nodes.append({"class": cls, "pack": pack})

    local_blockers: List[dict] = []
    if target == "local" or True:
        for f in files:
            if f["state"] == "unavailable":
                local_blockers.append({"code": "unavailable", "message": f"{f['name']}: {f.get('why') or 'not available'}",
                                       "switch_to": "civitai" if civ_ok else None})
        if missing_nodes:
            aux = [m for m in missing_nodes if m["pack"] == GB.AUX_PACK]
            if aux:
                local_blockers.append({"code": "missing_nodes", "pack": GB.AUX_PACK,
                                       "message": "ControlNet preprocessors need comfyui_controlnet_aux. Install it with "
                                                  "ComfyUI-Manager, or use an already processed control image "
                                                  "(preprocessor: None).",
                                       "switch_to": "civitai" if civ_ok else None})
            other = [m["class"] for m in missing_nodes if m["pack"] != GB.AUX_PACK]
            if other:
                local_blockers.append({"code": "missing_nodes",
                                       "message": f"This ComfyUI is missing nodes: {', '.join(other)}. Update ComfyUI.",
                                       "switch_to": "civitai" if civ_ok else None})
        if disk_free is not None and download_bytes > disk_free:
            local_blockers.append({"code": "disk", "message": f"Not enough disk space: needs {_fmt_gb(download_bytes)}, "
                                                              f"{_fmt_gb(disk_free)} free.",
                                   "switch_to": "civitai" if civ_ok else None})
        if gpu_out and gpu_out["fits"] == "no":
            warnings.append({"code": "gpu", "message": f"Probably too big for your GPU ({gpu_out['label']}). "
                                                       "It may be very slow or fail.",
                             "switch_to": "civitai" if civ_ok else None})
        elif gpu_out and gpu_out["fits"] == "maybe":
            warnings.append({"code": "gpu", "message": gpu_out["label"]})

    if not local_ok:
        blockers.append({"code": "not_local", "message": local_why, "switch_to": "civitai" if civ_ok else None})
    local_can = local_ok and graph_ok and not local_blockers and not any(b["code"] == "form" for b in blockers)
    if target == "local":
        blockers.extend(local_blockers)
    else:
        if not civ_ok:
            blockers.append({"code": "not_civitai", "message": civ_why, "switch_to": "local" if local_can else None})
        # A Civitai run of a non-builtin model needs its AIR.
        if civ_ok and model.get("source") == "civitai" and not model.get("air") and version_info and version_info.get("air"):
            form["model"]["air"] = version_info["air"]
    civ_can = civ_ok and not any(b["code"] == "form" for b in blockers)

    why = {}
    if not local_can:
        why["local"] = local_why or (local_blockers[0]["message"] if local_blockers else
                                     next((b["message"] for b in blockers), None))
    if not civ_can:
        why["civitai"] = civ_why or next((b["message"] for b in blockers if b["code"] == "form"), None)

    public_files = [{k: v for k, v in f.items() if k not in ("download", "triggers")} for f in files]
    return {
        "files": public_files,
        "download_bytes": download_bytes,
        "disk_free": disk_free,
        "gpu": gpu_out,
        "missing_nodes": missing_nodes,
        "blockers": blockers,
        "warnings": warnings,
        "can_run": {"local": bool(local_can), "civitai": bool(civ_can), "why": why},
        "civitai_refused": [p["version_id"] for p in refused],
        "form": form,
        "plan": _plan_for_build(plan) if graph_ok else None,
        "downloads": [f["download"] for f in files if f["state"] == "download" and f.get("download")],
        "download_files": [{"name": f["name"], "folder": f["folder"], "filename": f["filename"],
                            "size": f.get("size") or 0, "download": f.get("download")}
                           for f in files if f["state"] == "download" and f.get("download")],
    }


_AIR_TYPES = {"lora": "lora", "embedding": "embedding", "vae": "vae", "controlnet": "controlnet",
              "checkpoint": "checkpoint", "Checkpoint": "checkpoint"}


async def fill_airs(raw_form: dict, env: Optional[Env] = None) -> dict:
    """Copy of the form with every Civitai model / resource / VAE carrying its AIR (Civitai's reference), looked up
    from the version when the UI didn't have it. Civitai runs need AIRs; local runs don't."""
    import copy as _copy
    env = env or Env()
    form = _copy.deepcopy(raw_form or {})
    eco = F.ecosystem(form.get("ecosystem"))
    eco_slug = ((eco.get("civitai") or {}).get("ecosystem") or eco["id"]).lower()
    eco_slug = {"flux2klein": "flux2", "zimage": "zimage"}.get(eco_slug, eco_slug)
    targets = []
    if isinstance(form.get("model"), dict) and form["model"].get("source") == "civitai":
        targets.append((form["model"], "checkpoint"))
    for r in form.get("resources") or []:
        if isinstance(r, dict) and r.get("source", "civitai") == "civitai" and r.get("version_id"):
            targets.append((r, r.get("type") or "lora"))
    if isinstance(form.get("vae"), dict) and form["vae"].get("version_id"):
        targets.append((form["vae"], "vae"))
    todo = [(r, t) for r, t in targets if r.get("version_id") and not r.get("air")]
    if not todo:
        return form
    infos = await asyncio.gather(*(env.version_info(int(r["version_id"])) for r, _ in todo), return_exceptions=True)
    for (r, t), info in zip(todo, infos):
        if isinstance(info, dict) and not info.get("error"):
            air = info.get("air")
            if not air:
                bm_eco = F.ecosystem_for_base_model(info.get("baseModel") or "") or eco["id"]
                slug = ((F.ECOSYSTEMS.get(bm_eco, {}).get("civitai") or {}).get("ecosystem") or eco_slug).lower()
                air = f"urn:air:{slug}:{_AIR_TYPES.get(t, t)}:civitai:{info.get('modelId') or r.get('model_id')}@{info.get('id')}"
            r["air"] = air
            r.setdefault("model_id", info.get("modelId"))
    return form


# ------------------------------------------------------------------------------------------------
# the form Create opens with
# ------------------------------------------------------------------------------------------------
_START_ORDER = ("sdxl", "illustrious", "pony", "noobai", "sd1")


def _model_installed(env: Env, eco: dict, model: Optional[dict]) -> bool:
    if not isinstance(model, dict):
        return False
    if model.get("source") == "builtin":
        bm = F.builtin_model(eco, model) or {}
        cat = _catalog()
        v = cat.get_variant(bm.get("variant_id")) if (cat and bm.get("variant_id")) else None
        return bool(v and env.installed(v.get("folder") or "diffusion_models", v.get("filename") or "",
                                        sha256=v.get("sha256")))
    if model.get("source") == "local":
        return bool(env.installed(model.get("folder") or "checkpoints", model.get("filename") or ""))
    if model.get("source") == "civitai":
        folder = "checkpoints" if eco.get("local") == "core" else "diffusion_models"
        return bool(env.installed(folder, model.get("filename") or "", version_id=model.get("version_id"))
                    or env.installed("checkpoints", model.get("filename") or "", version_id=model.get("version_id")))
    return False


def library_checkpoints(env: Env) -> List[dict]:
    """Installed checkpoints the library identified: [{"ecosystem", "model"}], newest families first."""
    items = env.library_files("checkpoints")
    out = []
    for it in items:
        ident = it.get("civitai") or {}
        eco_id = F.ecosystem_for_base_model(ident.get("base_model") or "")
        if not eco_id or not ident.get("version_id") or F.ECOSYSTEMS[eco_id]["local"] != "core":
            continue
        name = f"{it['subdir']}/{it['filename']}" if it.get("subdir") else it.get("filename")
        out.append({"ecosystem": eco_id, "model": {
            "source": "civitai", "model_id": ident.get("model_id"), "version_id": ident.get("version_id"),
            "name": ident.get("name"), "version_name": ident.get("version_name"), "base_model": ident.get("base_model"),
            "type": "Checkpoint", "filename": name, "thumbnail": ident.get("thumbnail"), "air": None}})
    out.sort(key=lambda x: _START_ORDER.index(x["ecosystem"]) if x["ecosystem"] in _START_ORDER else 99)
    return out


def start_form(env: Optional[Env] = None, jobs: Optional[List[Any]] = None, ecosystem: Optional[str] = None) -> dict:
    """The form Create opens with on a browser that has none saved:
    1. the model of the most recent local run, if it's still installed (its ecosystem's defaults otherwise);
    2. else an installed checkpoint the library knows (SDXL family first, then SD 1.5);
    3. else a built-in model already on disk (e.g. Z-Image Turbo);
    4. else the default ecosystem (its model downloads first).
    With `ecosystem`, only that family's models count, and 4. is that family's defaults."""
    env = env or Env()
    want = ecosystem if ecosystem in F.ECOSYSTEMS else None
    if jobs is None:
        from . import jobs as J
        jobs = J.list_jobs(50, "local")
    for job in jobs or []:
        f = job.form or {}
        if (f.get("mode") in ("upscale", "canvas") or f.get("type") not in (None, "", "image")
                or not f.get("ecosystem") or f.get("ecosystem") not in F.ECOSYSTEMS
                or (want and f.get("ecosystem") != want)):
            continue
        eco = F.ECOSYSTEMS[f["ecosystem"]]
        if eco.get("local") and _model_installed(env, eco, f.get("model")):
            form = F.default_form(eco["id"])
            form["model"] = dict(f["model"])
            return dict(form, start_reason="last_used")
    for hit in library_checkpoints(env):
        if want and hit["ecosystem"] != want:
            continue
        form = F.default_form(hit["ecosystem"])
        form["model"] = hit["model"]
        return dict(form, start_reason="installed")
    for eco in F.ECOSYSTEMS.values():
        if eco.get("local") != "template" or (want and eco["id"] != want):
            continue
        for bm in eco.get("builtin_models") or []:
            if _model_installed(env, eco, {"source": "builtin", "id": bm["id"]}):
                form = F.default_form(eco["id"])
                form["model"] = {"source": "builtin", "id": bm["id"]}
                for k, v in (bm.get("defaults") or {}).items():
                    form[k] = v
                return dict(form, start_reason="installed")
    return dict(F.default_form(want) if want else F.default_form(), start_reason="default")


async def graph_for_form(raw_form: dict, env: Optional[Env] = None) -> Optional[Dict[str, Any]]:
    """The ComfyUI graph equivalent to a form: {"prompt": API graph, "workflow": UI graph}, or None when this form
    has no local graph (API-only families...). Used by session D to put a workflow back into Civitai PNGs. The
    file names are what a local run would use; the form's seed is kept."""
    res = await resolve(raw_form, "local", env)
    if not res.get("plan"):
        return None
    form = dict(res["form"])
    if raw_form.get("seed") is not None:
        form["seed"] = raw_form["seed"]
    built = GB.build(dict(form, seed=form.get("seed") or 0), res["plan"])
    try:
        workflow = GB.to_ui(built["prompt"])
    except Exception:
        workflow = None
    return {"prompt": built["prompt"], "workflow": workflow}


async def _resolve_mode(mode, raw_form: dict, target: str, env: Env) -> Dict[str, Any]:
    """resolve() for a Create mode (video, audio...): same response shape as the Image form."""
    from . import modes as M
    form, problems = M.normalize(mode, raw_form, target)
    blockers: List[dict] = [{"code": "form", "field": p.get("field"), "message": p.get("message")} for p in problems]
    warnings: List[dict] = []
    support = M.target_support(mode, form)
    local_ok, local_why = support["local"]
    civ_ok, civ_why = support["civitai"]
    files: List[dict] = []
    plan: Dict[str, Any] = {}
    if local_ok:
        try:
            got = await M.resolve_files(mode, form, env)
            files, plan = list(got["files"]), dict(got["plan"])
            for b in got["blockers"]:
                blockers.append(dict(b, code=b.get("code") or "mode"))
            warnings.extend(got.get("warnings") or [])
        except Exception as e:
            log.warning("[Civicomfy] Create mode %s: resolve_files failed: %s", mode.MODE["id"], e, exc_info=True)
            blockers.append({"code": "mode", "message": f"{mode.MODE['label']} couldn't work out the files it needs."})

    download = [f for f in files if f.get("state") == "download"]
    download_bytes = sum(int(f.get("size") or 0) for f in download)
    main_folder = next((f["folder"] for f in files if f.get("role") in ("checkpoint", "diffusion_model")), "checkpoints")
    disk_free = env.disk_free(main_folder)
    gpu = env.gpu()
    gpu_out = None
    if gpu:
        eco = M.ecosystem(mode, form.get("ecosystem"))
        need = _vram_need({"id": eco.get("id") or "", "vram_gb": eco.get("vram_gb")}, files)
        fits = _fits(gpu, need)
        gpu_out = {"kind": gpu["kind"], "name": gpu.get("name"), "total": gpu["total"], "shared": bool(gpu["shared"]),
                   "need": need, "fits": fits, "label": _gpu_label(gpu, fits)}

    missing_nodes: List[dict] = []
    graph_ok = False
    form_blocked = any(b["code"] == "form" for b in blockers)
    if local_ok and not any(b["code"] == "mode" for b in blockers):
        try:
            built = mode.build_graph(dict(form, seed=form.get("seed") or 0), plan)
            graph_ok = bool(built and built.get("prompt"))
            known = env.node_classes()
            if graph_ok and known is not None:
                for cls in GB.node_classes(built["prompt"]):
                    if cls not in known:
                        missing_nodes.append({"class": cls, "pack": None})
        except (GB.BuildError, ValueError) as e:
            if not form_blocked:
                blockers.append({"code": "graph", "message": str(e)})
        except Exception as e:
            log.warning("[Civicomfy] Create mode %s: build_graph failed: %s", mode.MODE["id"], e, exc_info=True)
            blockers.append({"code": "graph", "message": "Civicomfy couldn't build this graph."})

    local_blockers: List[dict] = []
    for f in files:
        if f.get("state") == "unavailable":
            local_blockers.append({"code": "unavailable", "message": f"{f['name']}: {f.get('why') or 'not available'}",
                                   "switch_to": "civitai" if civ_ok else None})
    if missing_nodes:
        local_blockers.append({"code": "missing_nodes",
                               "message": f"This ComfyUI is missing nodes: {', '.join(m['class'] for m in missing_nodes)}. "
                                          "Update ComfyUI.", "switch_to": "civitai" if civ_ok else None})
    if disk_free is not None and download_bytes > disk_free:
        local_blockers.append({"code": "disk", "message": f"Not enough disk space: needs {_fmt_gb(download_bytes)}, "
                                                          f"{_fmt_gb(disk_free)} free.",
                               "switch_to": "civitai" if civ_ok else None})
    if gpu_out and gpu_out["fits"] == "no":
        warnings.append({"code": "gpu", "message": f"Probably too big for your GPU ({gpu_out['label']}). It may be very "
                                                   "slow or fail.", "switch_to": "civitai" if civ_ok else None})
    elif gpu_out and gpu_out["fits"] == "maybe":
        warnings.append({"code": "gpu", "message": gpu_out["label"]})
    if not local_ok:
        blockers.append({"code": "not_local", "message": local_why, "switch_to": "civitai" if civ_ok else None})
    other_blockers = [b for b in blockers if b["code"] in ("mode", "graph")]
    local_can = local_ok and graph_ok and not local_blockers and not form_blocked and not other_blockers
    if target == "local":
        blockers.extend(local_blockers)
    elif not civ_ok:
        blockers.append({"code": "not_civitai", "message": civ_why, "switch_to": "local" if local_can else None})
    civ_can = civ_ok and not form_blocked
    why = {}
    if not local_can:
        why["local"] = local_why or (local_blockers[0]["message"] if local_blockers else
                                     next((b["message"] for b in blockers), None))
    if not civ_can:
        why["civitai"] = civ_why or next((b["message"] for b in blockers if b["code"] == "form"), None)
    public_files = [{k: v for k, v in f.items() if k not in ("download", "triggers")} for f in files]
    return {
        "files": public_files, "download_bytes": download_bytes, "disk_free": disk_free, "gpu": gpu_out,
        "missing_nodes": missing_nodes, "blockers": blockers, "warnings": warnings,
        "can_run": {"local": bool(local_can), "civitai": bool(civ_can), "why": why},
        "form": form, "plan": plan if graph_ok else None,
        "output_kinds": M.output_kinds(mode, form),
        "downloads": [f["download"] for f in download if f.get("download")],
        "download_files": [{"name": f["name"], "folder": f["folder"], "filename": f["filename"],
                            "size": f.get("size") or 0, "download": f.get("download")}
                           for f in download if f.get("download")],
    }


def _plan_for_build(plan: dict) -> dict:
    p = {k: v for k, v in plan.items() if v not in (None, [], "")}
    p.setdefault("loras", [])
    p.setdefault("embeddings", [])
    p.setdefault("controlnets", [])
    return p


def _compatible(eco_id: str, res_eco: str) -> bool:
    sdxl = {"sdxl", "pony", "illustrious", "noobai"}
    if eco_id == res_eco:
        return True
    if eco_id in sdxl and res_eco in sdxl:
        return True
    if eco_id in ("flux1", "flux1_kontext") and res_eco in ("flux1", "flux1_kontext"):
        return True
    return False


def _recipe_for(eco: dict, form: dict, version_name: str, filename: str) -> Optional[str]:
    text = f"{version_name} {filename}".lower()
    if eco["id"] == "flux1":
        return "flux1_schnell" if "schnell" in text else "flux1_dev"
    if eco["id"] == "flux1_kontext":
        return "flux1_kontext"
    if eco["id"].startswith("flux2_klein"):
        return "flux2_klein_4b_base" if "base" in text else "flux2_klein_4b"
    if eco["id"] == "z_image":
        return "z_image_base" if ("base" in text and "turbo" not in text) else "z_image_turbo"
    if eco["id"] == "ernie":
        return "ernie_turbo" if "turbo" in text else "ernie"
    if eco["id"] == "qwen_image":
        return "qwen_image_edit" if form.get("operation") == "editImage" else "qwen_image"
    from . import templates_2026 as T26
    if eco["id"] in T26.ECO_RECIPES:
        return T26.recipe_for(eco["id"], text)
    return eco["id"] if eco["local"] == "template" else "sd"


def _file_entry(env: Env, *, name: str, role: str, folder: str, filename: str, size: int,
                sha256: Optional[str], version_id: Optional[int], download: Optional[dict]) -> dict:
    hit = env.installed(folder, filename, version_id=version_id, sha256=sha256)
    e = {"name": name, "role": role, "folder": folder, "filename": filename, "size": int(size or 0),
         "state": "installed" if hit else "download", "source": "civitai",
         "load_name": (hit or {}).get("name") or filename}
    if version_id:
        e["version_id"] = version_id
    if sha256:
        e["sha256"] = sha256
    if hit:
        e["path"] = hit["path"]
    else:
        e["download"] = download
    return e


def _catalog_entry(env: Env, v: dict, role: str, name: Optional[str] = None) -> dict:
    src = v.get("source") or {}
    folder = v.get("folder") or "diffusion_models"
    hit = env.installed(folder, v.get("filename") or "", sha256=v.get("sha256"))
    e = {"name": name or v.get("label") or v.get("filename"), "role": role, "folder": folder,
         "filename": v.get("filename"), "size": int(v.get("size") or 0),
         "state": "installed" if hit else "download", "source": "hf" if src.get("type") == "hf" else "civitai",
         "load_name": (hit or {}).get("name") or v.get("filename"), "variant_id": v.get("id")}
    if v.get("sha256"):
        e["sha256"] = v["sha256"]
    if hit:
        e["path"] = hit["path"]
    else:
        e["download"] = {"source": "catalog", "variant_id": v.get("id")}
    return e


def _add_companions(env: Env, files: List[dict], plan: dict, comps: List[dict]) -> None:
    clips = []
    for comp in comps or []:
        if not comp.get("required", True):
            continue
        variants = comp.get("variants") or []
        if not variants:
            continue
        chosen = None
        for v in variants:  # an installed variant wins
            if env.installed(comp["folder"], v.get("filename") or "", sha256=v.get("sha256")):
                chosen = v
                break
        chosen = chosen or next((v for v in variants if v.get("default")), variants[0])
        chosen = dict(chosen, label=comp.get("label"), folder=chosen.get("folder") or comp["folder"])
        role = "vae" if comp["folder"] == "vae" else ("text_encoder" if comp["folder"] in ("text_encoders", "clip")
                                                      else comp.get("role") or "companion")
        if not any(f.get("filename") == chosen.get("filename") and f.get("folder") == comp["folder"] for f in files):
            files.append(_catalog_entry(env, chosen, role=role, name=comp.get("label")))
        load = next(f["load_name"] for f in files if f.get("filename") == chosen.get("filename")
                    and f.get("folder") == comp["folder"])
        if role == "vae":
            plan["vae"] = load
        elif role == "text_encoder":
            clips.append(load)
    if clips:
        plan["clip"] = clips


def _default_controlnet(env: Env, eco_id: str, preprocessor: str):
    pre = "canny" if preprocessor == "none" else preprocessor
    if eco_id == "sd1":
        fn, sha = _CN_SD15.get(pre, _CN_SD15["canny"])
        hit = env.installed("controlnet", fn, sha256=sha)
        e = {"name": f"ControlNet {GB.PREPROCESSORS.get(pre, {}).get('label', pre)} (SD 1.5)", "role": "controlnet",
             "folder": "controlnet", "filename": fn, "size": _CN_SD15_SIZE, "sha256": sha, "source": "hf",
             "state": "installed" if hit else "download", "load_name": (hit or {}).get("name") or fn}
        if not hit:
            e["download"] = {"source": "hf", "repo": _CN_SD15_REPO, "path": fn, "folder": "controlnet"}
        return e, None
    if eco_id in ("sdxl", "pony", "illustrious", "noobai"):
        u = _CN_SDXL_UNION
        hit = env.installed("controlnet", u["filename"], sha256=u["sha256"])
        e = {"name": "ControlNet Union (SDXL)", "role": "controlnet", "folder": "controlnet",
             "filename": u["filename"], "size": u["size"], "sha256": u["sha256"], "source": "hf",
             "state": "installed" if hit else "download", "load_name": (hit or {}).get("name") or u["filename"]}
        if not hit:
            e["download"] = {"source": "hf", "repo": u["repo"], "path": u["path"], "filename": u["filename"],
                             "folder": "controlnet"}
        return e, "auto"
    return None, None


def _vram_need(eco: dict, files: List[dict]) -> int:
    """Rough GPU memory a run needs: the diffusion model plus headroom (text encoders are offloaded)."""
    main = sum(int(f.get("size") or 0) for f in files if f["role"] in ("checkpoint", "diffusion_model"))
    if eco["id"] == "wan22_a14b":
        main = main // 2  # one of the two experts is loaded at a time
    if not main:
        main = int((eco.get("vram_gb") or 6) * GB_ * 0.7)
    return int(main * 1.15 + 1.5 * GB_)


def _fits(gpu: dict, need: int) -> str:
    total = int(gpu.get("total") or 0)
    if not total:
        return "maybe"
    usable = total * (0.7 if gpu.get("shared") else 0.95)
    if need <= usable:
        return "yes"
    if need <= usable * 1.5:
        return "maybe"
    return "no"


def _gpu_label(gpu: dict, fits: str) -> str:
    total = int(gpu.get("total") or 0)
    gb = round(total / GB_)
    what = f"{gb} GB shared" if gpu.get("shared") else f"{gb} GB"
    verdict = {"yes": "This setup should fit.", "maybe": "This setup may be tight.",
               "no": "This setup probably won't fit."}[fits]
    return f"Your GPU: {what}. {verdict}"
