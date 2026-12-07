# ================================================
# File: server/routes/Gallery.py
# ================================================
"""Gallery (2.0, session D): Civitai's images, and everything that made them.

GET /civicomfy/gallery/status                 -> {"search": bool, "has_key": bool, "username": str|null}
GET /civicomfy/gallery/images?view=feed|mine|model&model_version_id=&model_id=&q=&sort=&period=&base_model=
                             &type=&browsing_level=&cursor=&limit=&civitai_host=
GET /civicomfy/gallery/image/{id}             -> item + meta + resources (installed / downloadable) + workflow flags
GET /civicomfy/gallery/image/{id}/workflow    -> {"workflow": <UI graph>} or {"prompt": <API graph>}

- Feeds come from ``GET /api/v1/images`` (cursor paging, ``withMeta``). ``browsing_level`` is the bitmask the
  frontend derives from the user's Hide mature / blur settings (1 PG, 2 PG-13, 4 R, 8 X, 16 XXX).
- Text search exists only as the MCP tool ``search_images`` (IDs only); each hit is filled in through REST
  ``/images?imageId=``. Search cursors are prefixed ``mcp:``.
- ``meta.comfy`` is a JSON string ``{prompt, workflow}`` (M0 spike S3): UI graph when present, else the API prompt.
"""
import asyncio
import concurrent.futures
import hashlib
import json
import logging
import os
import re
import unicodedata
import urllib.parse
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests
from aiohttp import web

import server  # ComfyUI server instance
from ..utils import json_error, resolve_civitai_host, resolve_hf_token
from ...api.civitai import get_session, resize_cdn_url
from ...api.civitai_key import auth_headers, get_civitai_key
from ...api.civitai_mcp import CivitaiMCP, MCPError
from ...utils import comfy_hub
from ...utils import workflows as W

log = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance

PAGE_LIMIT = 40
NSFW_LEVELS = {"none": 1, "pg": 1, "soft": 2, "pg13": 2, "mature": 4, "r": 4, "x": 8, "xxx": 16, "blocked": 32}
SORTS = {"Most Reactions", "Most Comments", "Most Collected", "Newest", "Oldest"}
PERIODS = {"AllTime", "Year", "Month", "Week", "Day"}
TIMEOUT = (10, 30)

_pool = concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix="civicomfy-gallery")


class _LRU:
    def __init__(self, size: int, ttl: float):
        self.size, self.ttl = size, ttl
        self.d: "OrderedDict[Any, Tuple[float, Any]]" = OrderedDict()
        self.lock = threading.Lock()

    def get(self, k):
        with self.lock:
            v = self.d.get(k)
            if not v or time.time() - v[0] > self.ttl:
                self.d.pop(k, None)
                return None
            self.d.move_to_end(k)
            return v[1]

    def put(self, k, v):
        with self.lock:
            self.d[k] = (time.time(), v)
            self.d.move_to_end(k)
            while len(self.d) > self.size:
                self.d.popitem(last=False)


_images = _LRU(600, 1800)     # image id -> raw REST item (with meta)
_versions = _LRU(800, 3600)   # (site, version id) -> model version
_hashes = _LRU(800, 3600)     # (site, short/long hash) -> version id or 0
_generation = _LRU(600, 600)  # access-scoped generation resource references


class GalleryError(Exception):
    def __init__(self, status: int, message: str, code: str, fix: Optional[str] = None, retry_after=None):
        super().__init__(message)
        self.status, self.message, self.code, self.fix, self.retry_after = status, message, code, fix, retry_after

    def response(self) -> web.Response:
        extra = {"code": self.code}
        if self.fix:
            extra["fix"] = self.fix
        if self.retry_after is not None:
            extra["retry_after"] = self.retry_after
        return json_error(self.status, self.message, None, **extra)


# ---------------------------------------------------------------------------
# Pure mapping helpers (tested)
# ---------------------------------------------------------------------------
def nsfw_level_num(item: Dict[str, Any]) -> int:
    bl = item.get("browsingLevel")
    if isinstance(bl, int) and bl > 0:
        return bl
    lvl = item.get("nsfwLevel")
    if isinstance(lvl, int):
        return lvl
    if isinstance(lvl, str):
        return NSFW_LEVELS.get(lvl.strip().lower(), 1)
    return 1


def clamp_browsing_level(value: Any) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return 1
    return min(31, max(1, v))


def unwrap_meta(meta: Any) -> Dict[str, Any]:
    """REST gives meta either directly or as {"id", "meta": {...}} (imageId queries)."""
    if not isinstance(meta, dict):
        return {}
    inner = meta.get("meta")
    if isinstance(inner, dict) and "prompt" not in meta:
        return inner
    return meta


def parse_comfy(meta: Dict[str, Any]) -> Dict[str, Any]:
    """{"workflow": UI graph or None, "prompt": API graph or None} from meta.comfy."""
    raw = meta.get("comfy")
    if raw is None:
        return {"workflow": None, "prompt": None}
    obj = raw
    if isinstance(raw, str):
        try:
            obj = json.loads(raw)
        except ValueError:
            return {"workflow": None, "prompt": None}
    if not isinstance(obj, dict):
        return {"workflow": None, "prompt": None}
    wf, pr = obj.get("workflow"), obj.get("prompt")
    if isinstance(wf, str):
        try:
            wf = json.loads(wf)
        except ValueError:
            wf = None
    if isinstance(pr, str):
        try:
            pr = json.loads(pr)
        except ValueError:
            pr = None
    ui = wf if isinstance(wf, dict) and isinstance(wf.get("nodes"), list) else None
    api = pr if isinstance(pr, dict) and any(isinstance(n, dict) and "class_type" in n for n in pr.values()) else None
    return {"workflow": ui, "prompt": api}


def settings_from_meta(meta: Dict[str, Any], item: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    size = meta.get("Size") or meta.get("size")
    w = h = None
    if isinstance(size, str) and "x" in size:
        try:
            w, h = (int(p) for p in size.lower().split("x", 1))
        except ValueError:
            w = h = None
    if w is None and item:
        w, h = item.get("width"), item.get("height")
    def num(*keys):
        for k in keys:
            v = meta.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return v
            if isinstance(v, str):
                try:
                    return float(v) if "." in v else int(v)
                except ValueError:
                    continue
        return None
    sampler = meta.get("sampler") or meta.get("Sampler")
    return {
        "prompt": meta.get("prompt") if isinstance(meta.get("prompt"), str) else None,
        "negative": meta.get("negativePrompt") if isinstance(meta.get("negativePrompt"), str) else None,
        "sampler": sampler if isinstance(sampler, str) else None,
        "scheduler": meta.get("scheduler") if isinstance(meta.get("scheduler"), str) else None,
        "steps": num("steps", "Steps"),
        "cfg": num("cfgScale", "CFG scale", "cfg"),
        "seed": num("seed", "Seed"),
        "clip_skip": num("clipSkip", "Clip skip"),
        "denoise": num("denoise", "Denoising strength"),
        "size": {"width": w, "height": h} if w and h else None,
        "model": meta.get("Model") if isinstance(meta.get("Model"), str) else None,
    }


def resource_refs(meta: Dict[str, Any], item: Optional[Dict[str, Any]] = None) -> Tuple[List[Dict[str, Any]], List[str]]:
    """([{version_id, weight?, type?, name?}], [hashes]) the image says it used."""
    by_vid: "OrderedDict[int, Dict[str, Any]]" = OrderedDict()
    for r in meta.get("civitaiResources") or []:
        if not isinstance(r, dict):
            continue
        vid = r.get("modelVersionId")
        if isinstance(vid, int) and vid not in by_vid:
            by_vid[vid] = {"version_id": vid, "weight": r.get("weight") if isinstance(r.get("weight"), (int, float)) else None,
                           "type": r.get("type"), "name": r.get("modelVersionName")}
    for vid in (item or {}).get("modelVersionIds") or []:
        if isinstance(vid, int) and vid not in by_vid:
            by_vid[vid] = {"version_id": vid, "weight": None, "type": None, "name": None}
    hashes: List[str] = []
    for r in meta.get("resources") or []:
        if isinstance(r, dict) and isinstance(r.get("hash"), str) and r["hash"]:
            hashes.append(r["hash"].lower())
    h = meta.get("hashes")
    if isinstance(h, dict):
        for v in h.values():
            if isinstance(v, str) and v:
                hashes.append(v.lower())
    if isinstance(meta.get("Model hash"), str):
        hashes.append(meta["Model hash"].lower())
    seen = set()
    hashes = [x for x in hashes if not (x in seen or seen.add(x))]
    return list(by_vid.values()), hashes


def named_files(meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Files ComfyUI images name without a Civitai id: meta.models / additionalResources / vaes / upscalers."""
    out: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()

    def add(name, kind, weight=None):
        if isinstance(name, str) and "%" in name:
            name = urllib.parse.unquote(name)  # "Vibrant%20VAE%20SDXL.safetensors"
        if isinstance(name, str) and name.strip():
            out.setdefault(name.strip().lower(), {"filename": name.strip(), "type": kind, "weight": weight})

    for n in meta.get("models") or []:
        add(n, "Checkpoint")
    for r in meta.get("additionalResources") or []:
        if isinstance(r, dict):
            kind = {"lora": "LORA", "embed": "TextualInversion", "embedding": "TextualInversion"}.get(
                str(r.get("type") or "").lower(), r.get("type"))
            add(r.get("name"), kind, r.get("strength") if isinstance(r.get("strength"), (int, float)) else None)
    for n in meta.get("vaes") or []:
        add(n, "VAE")
    for n in meta.get("upscalers") or []:
        add(n, "Upscaler")
    return list(out.values())


# Model folders a workflow's core loaders read from, and the type label Gallery shows for each.
_WORKFLOW_FOLDERS = {"checkpoints": "Checkpoint", "diffusion_models": "Checkpoint", "loras": "LORA", "vae": "VAE",
                     "text_encoders": "Text encoder", "upscale_models": "Upscaler", "latent_upscale_models": "Upscaler",
                     "clip_vision": "CLIP vision", "controlnet": "Controlnet", "embeddings": "TextualInversion",
                     "audio_encoders": "Audio encoder"}


def workflow_files(meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Model files the embedded ComfyUI graph loads. Civitai's metadata often leaves some out (a MiniMax H3 video
    names its VAEs but not its text encoder). Files from custom nodes' own folders (preview VAEs, frame
    interpolation) are skipped: they aren't models Civicomfy can find or download."""
    parsed = parse_comfy(meta) if meta.get("comfy") else {"workflow": None, "prompt": None}
    doc, fmt = (parsed["prompt"], "api") if isinstance(parsed["prompt"], dict) else (parsed["workflow"], "ui")
    if not isinstance(doc, dict):
        return []
    try:
        refs = W.walk_workflow(doc, fmt, W.default_resolver()).refs
    except Exception as e:
        logger.debug("gallery: couldn't walk the embedded workflow: %s", e)
        return []
    out: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
    for ref in refs:
        if ref.kind != "loader" or ref.disabled or ref.folder not in _WORKFLOW_FOLDERS:
            continue
        name = W.model_basename(urllib.parse.unquote(ref.name) if "%" in ref.name else ref.name)
        out.setdefault(name.lower(), {"filename": name, "type": _WORKFLOW_FOLDERS[ref.folder], "weight": None,
                                      "folder": ref.folder})
    return list(out.values())[:20]


def _map_common(item: Dict[str, Any], host: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    stats = item.get("stats") or {}
    reactions = sum(v for k, v in stats.items() if k.endswith("Count") and k not in ("commentCount", "dislikeCount")
                    and isinstance(v, int))
    parsed = parse_comfy(meta) if meta.get("comfy") else {"workflow": None, "prompt": None}
    return {"id": item.get("id"), "width": item.get("width"), "height": item.get("height"),
            "nsfw_level": nsfw_level_num(item), "username": item.get("username"),
            "stats": {"reactions": reactions, "comments": stats.get("commentCount", 0), **stats},
            "has_workflow": bool(parsed["workflow"] or parsed["prompt"]), "has_meta": bool(meta.get("prompt")),
            "base_model": item.get("baseModel"), "created_at": item.get("createdAt"), "post_id": item.get("postId"),
            "hash": item.get("hash"), "page_url": f"https://{host}/images/{item.get('id')}"}


def map_item(item: Dict[str, Any], host: str = "civitai.com") -> Dict[str, Any]:
    """REST /images item -> gallery card."""
    meta = unwrap_meta(item.get("meta"))
    comfy = meta.get("comfy")
    has_wf = False
    if comfy:
        parsed = parse_comfy(meta)
        has_wf = bool(parsed["workflow"] or parsed["prompt"])
    url = item.get("url")
    is_video = item.get("type") == "video"
    if item.get("type") == "audio":
        return {**_map_common(item, host, meta), "url": url, "original": url, "thumb": None, "type": "audio"}
    stats = item.get("stats") or {}
    reactions = sum(v for k, v in stats.items() if k.endswith("Count") and k not in ("commentCount", "dislikeCount")
                    and isinstance(v, int))
    return {
        "id": item.get("id"),
        "url": resize_cdn_url(url, 1080, poster=False) if url else None,
        "original": url,
        "thumb": resize_cdn_url(url, 450) if url else None,  # videos: a small mp4 (the tile shows frame one)
        "poster": resize_cdn_url(url, 450, poster=True) if url and is_video else None,
        "width": item.get("width"), "height": item.get("height"),
        "type": item.get("type") or "image",
        "nsfw_level": nsfw_level_num(item),
        "username": item.get("username"),
        "stats": {"reactions": reactions, "comments": stats.get("commentCount", 0), **stats},
        "has_workflow": has_wf,
        "has_meta": bool(meta.get("prompt")),
        # Prompt and settings with the card: the detail panel shows them at once, before "Made with" is resolved.
        "meta": settings_from_meta(meta, item) if meta else None,
        "base_model": item.get("baseModel"),
        "created_at": item.get("createdAt"),
        "post_id": item.get("postId"),
        "hash": item.get("hash"),
        "page_url": f"https://{host}/images/{item.get('id')}",
    }


# ---------------------------------------------------------------------------
# REST
# ---------------------------------------------------------------------------
def _rest(host: str, path: str, params: Optional[Dict[str, Any]] = None, key: Optional[str] = None,
          method: str = "GET", json_body: Any = None, *, api_prefix: str = "/api/v1") -> Any:
    url = f"https://{host}{api_prefix}/{path.lstrip('/')}"
    try:
        r = get_session().request(method, url, params=params, json=json_body, headers=auth_headers(key),
                                  timeout=TIMEOUT)
    except requests.exceptions.RequestException:
        raise GalleryError(502, "Couldn't reach Civitai.", "unreachable", "Check the internet connection.")
    if r.status_code == 429:
        ra = r.headers.get("Retry-After")
        raise GalleryError(429, "Civitai is limiting requests right now.", "rate_limited",
                           "Try again in a minute.", int(float(ra)) if ra and ra.replace(".", "").isdigit() else None)
    if r.status_code == 401:
        raise GalleryError(401, "Civitai didn't accept the API key.", "unauthorized",
                           "Check the key on the Accounts screen.")
    if r.status_code == 403:
        raise GalleryError(403, "This API key can't read that.", "forbidden_scope",
                           "Create a key with the Media (read) permission, then save it in Accounts.")
    if r.status_code == 404:
        raise GalleryError(404, "Civitai couldn't find that.", "not_found")
    if r.status_code >= 400:
        raise GalleryError(502, f"Civitai returned HTTP {r.status_code}.", "civitai_error", "Try again in a minute.")
    try:
        return r.json()
    except ValueError:
        raise GalleryError(502, "Civitai sent an unreadable reply.", "civitai_error")


def fetch_image(host: str, image_id: int, key: Optional[str] = None) -> Optional[Dict[str, Any]]:
    cached = _images.get(image_id)
    if cached is not None:
        return cached
    data = _rest(host, "images", {"imageId": image_id, "withMeta": "true", "browsingLevel": 31}, key)
    items = (data or {}).get("items") or []
    item = next((i for i in items if i.get("id") == image_id), items[0] if items else None)
    if item:
        _images.put(image_id, item)
    return item


def list_images(host: str, params: Dict[str, Any], key: Optional[str]) -> Dict[str, Any]:
    data = _rest(host, "images", params, key) or {}
    items = data.get("items") or []
    for it in items:
        if isinstance(it.get("id"), int):
            _images.put(it["id"], it)
    return {"items": items, "next_cursor": (data.get("metadata") or {}).get("nextCursor")}


def fetch_version(host: str, vid: int) -> Optional[Dict[str, Any]]:
    cache_key = (host, vid)
    cached = _versions.get(cache_key)
    if cached is not None:
        return None if cached.get("_error") else cached
    try:
        v = _rest(host, f"model-versions/{vid}")
    except GalleryError as e:
        if e.code == "not_found":
            _versions.put(cache_key, {"_error": True})
        return None
    _versions.put(cache_key, v)
    return v


def version_for_hash(host: str, h: str) -> Optional[int]:
    cache_key = (host, h)
    cached = _hashes.get(cache_key)
    if cached is not None:
        return cached or None
    try:
        v = _rest(host, f"model-versions/by-hash/{h}")
    except GalleryError as e:
        if e.code == "not_found":
            _hashes.put(cache_key, 0)
        return None
    vid = v.get("id") if isinstance(v, dict) else None
    _hashes.put(cache_key, vid or 0)
    if vid:
        _versions.put((host, vid), v)
    return vid


def generation_refs(host: str, image_id: int, media_type: str, key: Optional[str]) -> List[Dict[str, Any]]:
    """The resource versions shown on the Civitai image page, often omitted from the REST feed."""
    scope = hashlib.sha256(key.encode()).digest() if key else None
    cache_key = (host, image_id, media_type, scope)
    cached = _generation.get(cache_key)
    if cached is not None:
        return cached
    params = {"type": media_type, "id": image_id}
    for credential in (key, None) if key else (None,):
        try:
            data = _rest(host, "generation/data", params, credential, api_prefix="/api")
            break
        except GalleryError as e:
            # Some Gallery keys have Media Read but lack the generation endpoint's Models Read permission.
            if not credential or e.status not in (401, 403):
                return []
    resources = data.get("resources") if isinstance(data, dict) else None
    refs = []
    for r in resources[:20] if isinstance(resources, list) else []:
        if not isinstance(r, dict) or not isinstance(r.get("id"), int):
            continue
        model = r.get("model") if isinstance(r.get("model"), dict) else {}
        strength = r.get("strength")
        refs.append({"version_id": r["id"], "weight": strength if isinstance(strength, (int, float)) else None,
                     "type": model.get("type"), "name": model.get("name") or r.get("name")})
    _generation.put(cache_key, refs)
    return refs


# ---------------------------------------------------------------------------
# Resolving resources against the library
# ---------------------------------------------------------------------------
def _file_key(filename: str) -> Tuple[str, str]:
    # Example: the workflow spells anima-turbo-v1.1.safetensors as anima_turboV11.safetensors.
    stem, ext = os.path.splitext(W.model_basename(filename).casefold())
    return re.sub(r"[\W_]+", "", stem), ext


# Civitai file types that come next to a model in an upload but aren't the model ("Model", "Pruned Model" and
# "Diffusion Model" are).
_SIDE_FILES = {"VAE", "Text Encoder", "Training Data", "Config", "Archive", "Negative", "Image"}


def _primary_file(v: Dict[str, Any], named: Optional[Dict[Tuple[str, str], str]] = None) -> Optional[Dict[str, Any]]:
    files = [f for f in v.get("files") or [] if isinstance(f, dict)]
    # Only the upload's model files: a bundled VAE / text encoder the workflow also names isn't the model.
    models = [f for f in files if f.get("type") not in _SIDE_FILES] or files
    matches = [f for f in models if _file_key(f.get("name") or "") in (named or {})]
    if matches:
        files = matches
    return next((f for f in files if f.get("primary")), None) or (files[0] if files else None)


def _existing(hit: Optional[Dict[str, Any]]) -> Optional[str]:
    """A library hit's path, only if the file is still there (the index can lag behind a deletion)."""
    if not hit:
        return None
    path = hit.get("path")
    return path if path and os.path.isfile(path) else None


def _installed(vid: int, sha: Optional[str], folder: Optional[str], filename: Optional[str]) -> Optional[str]:
    try:
        from ...library import index as lib
        path = _existing((lib.lookup_versions([vid]) or {}).get(vid))
        if path:
            return path
        if sha:
            path = _existing((lib.lookup_hashes([sha]) or {}).get(sha.lower()))
            if path:
                return path
        if folder and filename:
            path = _existing(lib.find_by_filename(folder, filename))
            if path:
                return path
    except Exception:
        log.debug("Library lookup failed", exc_info=True)
    if folder and filename:
        try:
            from ...utils.helpers import find_installed
            path = find_installed(folder, filename)
            return path if path and os.path.isfile(path) else None
        except Exception:
            return None
    return None


def _installed_by_name(model_type: Optional[str], filename: str) -> Optional[str]:
    try:
        from ...utils.helpers import resolve_model_type_folder
        folder = resolve_model_type_folder(model_type or "")
    except Exception:
        folder = None
    if not folder:
        return None
    try:
        from ...library import index as lib
        path = _existing(lib.find_by_filename(folder, os.path.basename(filename)))
        if path:
            return path
    except Exception:
        pass
    try:
        from ...utils.helpers import find_installed
        return find_installed(folder, filename)
    except Exception:
        return None


def _folder_for(v: Dict[str, Any], f: Dict[str, Any]) -> Optional[str]:
    """The model type decides (a LoRA goes to loras); only checkpoints use the file-name guess, which tells
    diffusion_models / unet from checkpoints."""
    try:
        from ...utils.helpers import resolve_model_type_folder, suggest_folder_for_path
        mtype = ((v.get("model") or {}).get("type")) or ""
        if mtype and mtype != "Checkpoint":
            folder = resolve_model_type_folder(mtype)
            if folder:
                return folder
        return (suggest_folder_for_path(str(f.get("name") or ""), f.get("type"), v.get("baseModel"))
                or resolve_model_type_folder(mtype or "Checkpoint"))
    except Exception:
        return None


def _gated(v: Dict[str, Any]) -> bool:
    return bool(v.get("paidAccess") or v.get("earlyAccessEndsAt") or v.get("earlyAccessConfig")
                or (v.get("availability") not in (None, "Public")))


def _precheck(host: str, key: Optional[str], vid: int, fid: Optional[int], usage: Optional[str]) -> Dict[str, Any]:
    """Session A's Discover precheck (model-versions/mini + access probe); ok when it isn't available."""
    try:
        from ...api.civitai import CivitaiAPI
        from .Discover import precheck
        return precheck(CivitaiAPI(key, host), vid, fid, usage, bool(key), host)
    except Exception:
        log.debug("Discover precheck unavailable", exc_info=True)
        return {"ok": True, "checked": False}


def resolve_resource(host: str, ref: Dict[str, Any], key: Optional[str] = None,
                     named: Optional[Dict[Tuple[str, str], str]] = None) -> Dict[str, Any]:
    vid = ref["version_id"]
    v = fetch_version(host, vid)
    if not v:
        return {"version_id": vid, "model_id": None, "name": ref.get("name") or f"Version {vid}",
                "type": ref.get("type"), "weight": ref.get("weight"), "installed": False, "download": None,
                "state": "unavailable", "why": "No longer on Civitai."}
    model = v.get("model") or {}
    f = _primary_file(v, named) or {}
    sha = ((f.get("hashes") or {}).get("SHA256") or "") or None
    folder = _folder_for(v, f) if f else None
    filename = f.get("name")
    alias = (named or {}).get(_file_key(filename or ""))
    path = _installed(vid, sha, folder, alias or filename)
    if not path and alias and alias != filename:
        path = _installed(vid, sha, folder, filename)
    usage = v.get("usageControl") or "Download"
    download = None
    why = None
    if not path:
        if not f:
            why = "This version has no files to download."
        elif usage not in ("Download",):
            why = "The creator allows generation only: run it on Civitai."
        else:
            download = {"source": "civitai", "model_version_id": vid, "file_id": f.get("id"),
                        "folder": folder, "filename": f.get("name"),
                        "size_bytes": int(float(f.get("sizeKB") or 0) * 1024) or None,
                        "name": f"{model.get('name') or ''} · {v.get('name') or ''}".strip(" ·"),
                        "model_name": model.get("name"), "version_name": v.get("name"),
                         "early_access": bool(v.get("earlyAccessEndsAt") or v.get("availability") == "EarlyAccess")}
            if alias and alias != filename:
                download["save_as"] = alias
    gate = None
    if download and _gated(v):
        pc = _precheck(host, key, vid, f.get("id"), usage)
        if pc.get("ok") is False:
            gate = {"code": pc.get("code"), "message": pc.get("message"), "fix": pc.get("fix"),
                    "action": pc.get("action")}
            download = None
            why = pc.get("message") or "Civitai won't let this key download it yet."
        elif pc.get("bought"):
            download["bought"] = True
        elif v.get("paidAccess"):
            # Paid or early-access versions refuse the download unless bought, even when mini doesn't say so.
            early = not (v.get("paidAccess") or {}).get("permanent")
            ends = (v.get("paidAccess") or {}).get("endsAt")
            page = f"https://{host}/models/{v.get('modelId')}?modelVersionId={vid}"
            gate = {"code": "early_access" if early else "paid",
                    "message": ("Early access on Civitai" + (f" until {ends[:10]}" if ends else "") + ".") if early
                    else "Paid on Civitai: buy it to download.",
                    "fix": "Buy access on Civitai, or run it on Civitai instead.",
                    "action": {"kind": "open_civitai", "label": "Open on Civitai", "url": page}}
            download = None
            why = gate["message"]
    return {
        "gate": gate,
        "version_id": vid, "model_id": v.get("modelId"), "name": model.get("name") or v.get("name"),
        "version_name": v.get("name"), "type": model.get("type") or ref.get("type"), "base_model": v.get("baseModel"),
        "weight": ref.get("weight"), "air": v.get("air"), "installed": bool(path), "folder": folder,
        "filename": f.get("name"), "size_bytes": int(float(f.get("sizeKB") or 0) * 1024) or None,
        "download": download, "state": "installed" if path else ("missing" if download else ("gated" if gate else "unavailable")),
        "why": why, "trained_words": v.get("trainedWords") or [],
    }


_UPSCALE_FOLDERS = ("upscale_models", "latent_upscale_models")


def _catalog_source(filename: str, sha256: Optional[str] = None,
                    folders: Optional[Tuple[str, ...]] = None) -> Optional[Dict[str, Any]]:
    """An exact, verified catalog file (VAE, text encoder, upscaler...): by file name, or by the SHA256 Civitai
    publishes. Workflows name these files, but Civitai rarely lists them as resources."""
    if sha256:
        sha256 = sha256.lower()
        variants = [v for vs in W.catalog_variants_by_filename().values() for v in vs
                    if str(v.get("sha256") or "").lower() == sha256]
    else:
        variants = W.catalog_variants_by_filename().get(W.model_basename(filename).lower(), [])
    for v in variants:
        source = v.get("source") or {}
        if ((folders is None or v.get("folder") in folders) and v.get("folder") and v.get("sha256")
                and source.get("type") == "hf"):
            return {"source": "catalog", "variant_id": v["id"], "folder": v["folder"], "size_bytes": v.get("size"),
                    "repo": source["repo"], "revision": source.get("revision") or "main", "path": source["path"]}
    return None


_civitai_upscalers = _LRU(300, 3600)  # (site, filename) -> version ref or {}
_TYPE_GROUP = {"Checkpoint": "model", "UNet": "model", "LORA": "lora", "LoCon": "lora", "DoRA": "lora",
               "TextualInversion": "embedding", "VAE": "vae", "Upscaler": "upscaler"}


def _civitai_upscaler(host: str, filename: str) -> Optional[Dict[str, Any]]:
    """A Civitai upscaler whose download name is the workflow's file name.

    Civitai saves downloads as <model name>_<version>, e.g. realesrganX4plusAnime_v1.pt. Only a single
    candidate with the same extension, version and name prefix counts; otherwise the user searches."""
    base = W.model_basename(filename)
    cache_key = (host, base.lower())
    cached = _civitai_upscalers.get(cache_key)
    if cached is not None:
        return cached or None
    stem, ext = os.path.splitext(base)
    m = re.match(r"^(.+?)[_-](v[\w.]+)$", stem, re.IGNORECASE)
    if not m or not ext:
        _civitai_upscalers.put(cache_key, {})
        return None
    name_key, version_key = _file_key(m.group(1))[0], _file_key(m.group(2))[0]
    try:
        words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", W.search_hint(m.group(1)))  # realesrganX4plusAnime
        data = _rest(host, "models", {"query": words, "types": "Upscaler", "limit": 10})
    except GalleryError:
        return None
    hits = []
    for model in (data or {}).get("items") or []:
        model_key = _file_key(str(model.get("name") or ""))[0]
        for v in model.get("modelVersions") or []:
            if _file_key(str(v.get("name") or ""))[0] != version_key:
                continue
            files = [f for f in v.get("files") or [] if os.path.splitext(str(f.get("name") or ""))[1].lower() == ext.lower()]
            if len(files) == 1 and name_key and (model_key.startswith(name_key) or _file_key(files[0]["name"])[0].startswith(name_key)):
                hits.append({"version_id": v.get("id"), "type": "Upscaler", "name": model.get("name"),
                             "weight": None, "_file": files[0]["name"]})
    ref = hits[0] if len(hits) == 1 and isinstance(hits[0]["version_id"], int) else {}
    _civitai_upscalers.put(cache_key, ref)
    return ref or None


def _apply_alias(r: Dict[str, Any], filename: str) -> None:
    """Save (or find) the Civitai file under the name the workflow loads."""
    alias = W.model_basename(filename)
    real_ext = os.path.splitext(r.get("filename") or "")[1]
    if not os.path.splitext(alias)[1] and real_ext:
        alias += real_ext
    if alias == r.get("filename") or os.path.splitext(alias)[1].lower() != real_ext.lower():
        return
    if not r.get("installed") and r.get("folder"):
        local = _installed(r["version_id"], None, r["folder"], alias)
        if local:
            r.update(installed=True, download=None, state="installed")
            return
    if r.get("download"):
        r["download"]["save_as"] = alias


def _use_workflow_weight(r: Dict[str, Any], nf: Dict[str, Any]) -> None:
    """The strength the workflow actually used. Civitai's resource list often shows a different one
    (a LoRA at 0.3 in the graph listed as 0.9)."""
    if isinstance(nf.get("weight"), (int, float)):
        r["weight"] = nf["weight"]


# Civitai file types that ship next to a model in the same upload, and the Gallery row type / folder for each.
_BUNDLED = {"Text encoder": ("Text Encoder", "text_encoders"), "VAE": ("VAE", "vae")}


def _bundled_file(host: str, resources: List[Dict[str, Any]], nf: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A text encoder / VAE the workflow names that comes inside one of the image's Civitai uploads.

    Civitai renames downloads after the model and version, so Anima base-v1.0's qwen_3_06b_base.safetensors
    arrives as anima_baseV10_txt.safetensors. Only a single file of that type across the image's uploads counts."""
    want = _BUNDLED.get(nf["type"])
    if not want:
        return None
    ftype, folder = want
    name_key = _file_key(nf["filename"])[0]
    hits = []
    for r in resources:
        if not r.get("version_id") or r.get("bundled"):
            continue
        # Civitai's rename: the extra file is named after the upload's main file as the workflow loads it
        # (anima_baseV10.safetensors -> anima_baseV10_txt.safetensors).
        main_key = _file_key((r.get("download") or {}).get("save_as") or r.get("filename") or "")[0]
        if len(main_key) < 4 or not name_key.startswith(main_key) or name_key == main_key:
            continue
        for f in (fetch_version(host, r["version_id"]) or {}).get("files") or []:
            if isinstance(f, dict) and f.get("type") == ftype and not f.get("primary"):
                hits.append((r, f))
    if len(hits) != 1:
        return None
    return _side_file_row(*hits[0], nf)


def _side_file_row(r: Dict[str, Any], f: Dict[str, Any], nf: Dict[str, Any]) -> Dict[str, Any]:
    """Row for an extra file (text encoder, VAE) of the Civitai upload `r`, saved under the workflow's name."""
    folder = _BUNDLED[nf["type"]][1] if nf["type"] in _BUNDLED else (r.get("folder") or "vae")
    alias = W.model_basename(nf["filename"])
    sha = (f.get("hashes") or {}).get("SHA256")
    # Not the version id: that finds the upload's main file, not this one.
    path = _installed(0, sha, folder, alias) or _installed(0, None, folder, f.get("name"))
    size = int(float(f.get("sizeKB") or 0) * 1024) or None
    downloadable = r.get("state") in ("installed", "missing")  # the upload itself can be downloaded
    download = None if path or not downloadable else {
        "source": "civitai", "model_version_id": r["version_id"], "file_id": f.get("id"), "folder": folder,
        "size_bytes": size, "early_access": False, **({"save_as": alias} if alias != f.get("name") else {})}
    return {"bundled": True, "version_id": r["version_id"], "model_id": r.get("model_id"), "name": f.get("name") or alias,
            "version_name": r.get("version_name"), "type": nf["type"], "weight": None, "installed": bool(path),
            "folder": folder, "filename": alias, "size_bytes": size, "download": download,
            "state": "installed" if path else ("missing" if download else (r.get("state") if r.get("state") not in
                                                                           ("installed", "missing") else "unavailable")),
            "why": f"Comes with {r.get('name')} {r.get('version_name') or ''}".strip() + " on Civitai."}


_AIR_RE = re.compile(r"^urn:air:[^:]+:[^:]+:civitai:(\d+)@(\d+)", re.IGNORECASE)


def _air_version(name: str) -> Optional[int]:
    """Workflows made with Civitai's generator load models by AIR: urn:air:<eco>:<type>:civitai:<model>@<version>."""
    m = _AIR_RE.match(str(name or "").strip())
    return int(m.group(2)) if m else None


def _file_row(host: str, key: Optional[str], nf: Dict[str, Any], resources: List[Dict[str, Any]]) -> Dict[str, Any]:
    """A row for a workflow file no Civitai resource of the image covers: an exact catalog file, a file bundled
    with one of the image's Civitai uploads, a Civitai upload with that exact file name, or "Find"."""
    fn = nf["filename"]
    is_upscaler = nf["type"] == "Upscaler"
    source = nf.get("_catalog") or _catalog_source(fn)
    if not source:
        extra = _bundled_file(host, resources, nf)
        if extra:
            return extra
        source = _hub_source(fn, nf)
    if not source and not _installed_by_name(nf.get("folder") or nf["type"], fn):
        ref = _civitai_by_filename(host, fn, nf["type"]) or (_civitai_upscaler(host, fn) if is_upscaler else None)
        if ref and ref.get("_side"):
            upload = resolve_resource(host, ref, key)
            f = next((x for x in (fetch_version(host, ref["version_id"]) or {}).get("files") or []
                      if x.get("name") == ref["_file"]), None)
            if f and upload.get("state") in ("installed", "missing"):
                return _side_file_row(upload, f, nf)
            ref = None
        if not ref:
            source = _hf_by_filename(fn, nf)
        if ref:
            r = resolve_resource(host, ref, key, {_file_key(ref["_file"]): W.model_basename(fn)})
            if r.get("state") in ("installed", "missing"):
                _use_workflow_weight(r, nf)
                return r
            if is_upscaler:
                # Civitai may allow generation only; the same file (same SHA256) can still come from the catalog.
                f = next((x for x in (fetch_version(host, ref["version_id"]) or {}).get("files") or []
                          if x.get("name") == ref["_file"]), {})
                source = _catalog_source(fn, (f.get("hashes") or {}).get("SHA256"), _UPSCALE_FOLDERS)
                if source:
                    source["save_as"] = W.model_basename(fn)
    local = _installed_by_name(source["folder"] if source else nf.get("folder") or nf["type"], fn)
    return {"version_id": None, "model_id": None, "name": W.model_basename(fn), "type": nf["type"],
            "weight": nf["weight"], "installed": bool(local), "download": source if not local else None,
            "state": "installed" if local else ("missing" if source else "unmatched"),
            "filename": fn, "search": W.search_hint(fn),
            "why": ("Official file from Comfy's model list." if source.get("hub") else
                    f"Same file name on Hugging Face: {source['repo']}" if source.get("source") == "hf" else
                    "Exact file available on Hugging Face.") if source else
                   ("Search OpenModelDB for this upscaler." if is_upscaler else
                    "Civitai didn't match this file to a model. Search for it in Discover.")}


def _workflow_subdir(name: str) -> Optional[str]:
    """"Flux\\Chroma1-HD.safetensors" -> "Flux". Absolute paths, '..' and AIR names give nothing."""
    if not name or _air_version(name) or "%" in name:
        return None
    parts = [p for p in W.clean_model_name(name).split("/") if p]
    sub = "/".join(parts[:-1])
    return sub if sub and len(sub) <= 120 and all(re.fullmatch(r"[\w .\-()\[\]]+", p) for p in parts[:-1]) else None


def _match_files(host: str, key: Optional[str], files: List[Dict[str, Any]], resources: List[Dict[str, Any]]) -> None:
    """Pair the files the image's workflow loads with the Civitai resources Civitai lists for it, in place.

    1. Exact: the AIR version, the file name, or the name without its extension.
    2. Unambiguous: per kind (model / LoRA / VAE...), one file left and one resource left. A file the catalog
       knows by name keeps its exact catalog download and the resource (Civitai's attribution, or a placeholder
       with no files) is folded into it; otherwise the resource is saved under the workflow's file name.
    3. Everything else gets its own row (_file_row)."""
    by_key = {_file_key(r["filename"]): r for r in resources if r.get("filename")}
    by_stem = {_file_key(r["filename"])[0]: r for r in resources if r.get("filename")}
    by_version = {r["version_id"]: r for r in resources if r.get("version_id")}
    claimed: set = set()
    pending = []
    for nf in files:
        k = _file_key(nf["filename"])
        r = by_version.get(nf.get("air_version")) or by_key.get(k) or (None if k[1] else by_stem.get(k[0]))
        if r is not None:
            claimed.add(id(r))
            r.setdefault("_wf", nf["filename"])
            _use_workflow_weight(r, nf)
        else:
            pending.append(nf)
    for nf in pending:
        nf["_catalog"] = _catalog_source(nf["filename"])
    rest = []
    for group in dict.fromkeys(_TYPE_GROUP.get(nf["type"]) for nf in pending):
        mine = [nf for nf in pending if _TYPE_GROUP.get(nf["type"]) == group]
        free = [r for r in resources if group and r.get("version_id") and id(r) not in claimed
                and _TYPE_GROUP.get(r.get("type")) == group]
        if group and len(mine) == 1 and len(free) == 1:
            nf, r = mine[0], free[0]
            claimed.add(id(r))
            if nf["_catalog"] or not r.get("filename"):
                r["_drop"] = True  # the workflow's exact file replaces Civitai's entry for it
                rest.append(nf)
            else:
                r["_wf"] = nf["filename"]
                _apply_alias(r, nf["filename"])
                _use_workflow_weight(r, nf)
            continue
        rest += _pair_by_name(mine, free, claimed)
    # A Civitai placeholder with nothing to download, next to the real file the workflow loads.
    for r in resources:
        if (r.get("version_id") and id(r) not in claimed and not r.get("filename") and r.get("state") == "unavailable"
                and any(_TYPE_GROUP.get(nf["type"]) == _TYPE_GROUP.get(r.get("type")) and nf["_catalog"] for nf in rest)):
            r["_drop"] = True
    rows = list(_pool.map(lambda nf: _file_row(host, key, nf, resources), rest))
    for nf, row in zip(rest, rows):
        row.setdefault("_wf", nf["filename"])
    resources.extend(rows)
    # Save into the subfolder the workflow loads from (krea2\model.safetensors -> loras/krea2/).
    for r in resources:
        sub = _workflow_subdir(r.get("_wf") or "")
        if sub and r.get("download"):
            r["download"]["subdir"] = sub


def _name_key(text: str) -> str:
    """Letters and digits only, accents stripped: "KreaBenício" -> "kreabenicio"."""
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", text.casefold())


_VERSION_TAIL = re.compile(r"[_\-. ]+v?\d[\w.\-]*$", re.IGNORECASE)


def _names_agree(nf: Dict[str, Any], r: Dict[str, Any]) -> bool:
    """A workflow file and a Civitai resource whose names say they are the same model: one file name extends the
    other (flux-2-klein-9b -> flux-2-klein-9b-int8-ConvRot), or the model's name is inside the file name
    (JuggernautXL_Ragnarok <- "Juggernaut XL"), or the file name minus its version is inside the model's name
    (animaxAnimaFinetune_v05 -> "Animax - Anima Finetune Model")."""
    stem = os.path.splitext(W.model_basename(nf["filename"]))[0]
    fk, fbase = _name_key(stem), _name_key(_VERSION_TAIL.sub("", stem))
    rf = _name_key(os.path.splitext(r.get("filename") or "")[0])
    rm = _name_key(r.get("name") or "")
    return bool((len(rf) >= 6 and (fk.startswith(rf) or rf.startswith(fk)))
                or (len(rm) >= 6 and rm in fk) or (len(fbase) >= 6 and fbase in rm))


def _pair_by_name(mine: List[Dict[str, Any]], free: List[Dict[str, Any]], claimed: set) -> List[Dict[str, Any]]:
    """Pair files and resources whose names agree, when each has exactly one partner. Returns the leftovers."""
    free = [r for r in free if id(r) not in claimed]
    cand = {id(nf): [r for r in free if _names_agree(nf, r)] for nf in mine}
    left = []
    for nf in mine:
        rs = cand[id(nf)]
        if len(rs) == 1 and sum(1 for other in mine if rs[0] in cand[id(other)]) == 1:
            r = rs[0]
            claimed.add(id(r))
            if nf.get("_catalog"):
                r["_drop"] = True  # the exact catalog file the workflow loads stands in for Civitai's entry
                left.append(nf)
                continue
            r["_wf"] = nf["filename"]
            _apply_alias(r, nf["filename"])
            _use_workflow_weight(r, nf)
        else:
            left.append(nf)
    return left


_hf_files = _LRU(500, 3600)  # filename -> HF hit or {}
_HF_QUANT = re.compile(r"^(int8|int4|fp8|fp16|bf16|fp32|nvfp4|mxfp4|e4m3fn|e5m2|scaled|convrot|int8convrot|awq|gguf|"
                       r"q\d\w*|hf|te|only|comfyui?|pruned|ema|v\d+(\.\d+)*|\d{3,})$", re.IGNORECASE)
_HF_FORMAT = re.compile(r"^(int8|fp8|nvfp4|gguf|convrot|int8convrot)$", re.IGNORECASE)
_KIND_FOLDER = {"Checkpoint": "checkpoints", "LORA": "loras", "VAE": "vae", "Text encoder": "text_encoders",
                "Upscaler": "upscale_models", "TextualInversion": "embeddings", "CLIP vision": "clip_vision",
                "Controlnet": "controlnet", "Audio encoder": "audio_encoders"}


_hf_gate = _LRU(300, 3600)  # repo -> gated ("auto" / "manual") or ""


def _hf_gated(repo: str) -> bool:
    cached = _hf_gate.get(repo)
    if cached is None:
        try:
            r = get_session().get(f"https://huggingface.co/api/models/{repo}", params={"expand[]": "gated"}, timeout=15)
            cached = str((r.json() or {}).get("gated") or "") if r.ok else ""
        except Exception:
            return False  # unknown: let the download report it
        _hf_gate.put(repo, cached)
    return bool(cached) and cached != "False"


def _mark_hf_gated(resources: List[Dict[str, Any]], has_token: bool) -> None:
    """Hugging Face repos behind a license click-through (black-forest-labs/FLUX.2-klein-9B). Without a token the
    row can't download, so it leaves "Download missing" and links to the repo; with one, it says to accept first."""
    hf = [r for r in resources if (r.get("download") or {}).get("source") == "hf"]
    gated = dict(zip([r["download"]["repo"] for r in hf], _pool.map(_hf_gated, [r["download"]["repo"] for r in hf])))
    for r in hf:
        repo = r["download"]["repo"]
        if not gated.get(repo):
            continue
        url = f"https://huggingface.co/{repo}"
        if has_token:
            r["why"] = f"{r.get('why') or ''} Accept its license on Hugging Face first ({repo}).".strip()
            r["download"]["gated"] = True
        else:
            r.update(state="gated", download=None,
                     gate={"code": "hf_gated", "message": f"{repo} asks you to accept its license on Hugging Face.",
                           "fix": "Accept it there, then add your Hugging Face token in Settings.",
                           "action": {"url": url, "label": "Accept license"}})


def _hub_source(filename: str, nf: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The official download for a file on Comfy's model list (comfy.org/hub/models/local)."""
    try:
        hit = comfy_hub.lookup(filename)
    except Exception:
        hit = None
    if not hit:
        return None
    base = W.model_basename(filename)
    return {"source": "hf", "repo": hit["repo"], "revision": hit["revision"], "path": hit["path"],
            "folder": hit["folder"], "size_bytes": hit.get("size"), "hub": hit["page"],
            **({"filename": base} if hit["path"].rsplit("/", 1)[-1] != base else {})}


def _hf_queries(stem: str) -> List[str]:
    """Hugging Face searches repo names, so turn a file name into likely repo-name prefixes:
    qwen3vl-4b-heretic_int8 -> "qwen3-vl-4b-heretic", "qwen3-vl-4b-heretic-int8", "qwen3-vl-4b"..."""
    out = []
    for split_camel in (False, True):
        t = re.sub(r"(?<=[a-z])(?=[A-Z][a-z])", "-", stem) if split_camel else stem
        t = re.sub(r"(?i)(qwen\d(?:\.\d)?)(vl)", r"\1-\2", t)
        parts: List[str] = []
        for x in (x for x in re.split(r"[_\-\s]+", t) if x):
            if parts and re.fullmatch(r"\d+(\.\d+)?", x) and not re.search(r"\d$", parts[-1]):
                parts[-1] += x  # qwen_3_8b -> qwen3, 8b
            else:
                parts.append(x)
        core = [x for x in parts if not _HF_QUANT.match(x)]
        fmt = [x for x in parts if _HF_FORMAT.match(x)]
        for n in range(min(len(core), 4), 0, -1):
            if n == 1 and len(core[0]) < 6:
                break
            out.append("-".join(core[:n]))
            if fmt and n >= 2:
                out.append("-".join(core[:n] + fmt[:1]))
    return list(dict.fromkeys(q for q in out if len(q) >= 4))[:6]


def _hf_by_filename(filename: str, nf: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A Hugging Face file with exactly this name (heretic text encoders, int8 / GGUF builds, community LoRAs),
    from the most-downloaded repo that has one. Returns a download item for /civicomfy/download_files."""
    base = W.model_basename(filename)
    stem, ext = os.path.splitext(base)
    if not ext or len(stem) < 4:
        return None
    want = base.lower()
    hit = _hf_files.get(want)
    if hit is None:
        hit = {}
        for q in _hf_queries(stem):
            try:
                r = get_session().get("https://huggingface.co/api/models", timeout=20,
                                      params={"search": q, "limit": 100, "full": "true", "sort": "downloads"})
                models = r.json() if r.ok else []
            except Exception:
                models = []
            found = [(m.get("downloads") or 0, m["id"], sib["rfilename"]) for m in models if isinstance(m, dict)
                     for sib in m.get("siblings") or [] if str(sib.get("rfilename", "")).rsplit("/", 1)[-1].lower() == want]
            if found:
                _dl, repo, path = max(found)
                hit = {"repo": repo, "path": path}
                try:  # size for the download total
                    info = get_session().post(f"https://huggingface.co/api/models/{repo}/paths-info/main",
                                              json={"paths": [path]}, timeout=15).json()
                    hit["size"] = (info[0] or {}).get("size") if isinstance(info, list) and info else None
                except Exception:
                    pass
                break
        _hf_files.put(want, hit)
    if not hit:
        return None
    folder = nf.get("folder") or _KIND_FOLDER.get(nf["type"])
    if not folder:
        return None
    return {"source": "hf", "repo": hit["repo"], "revision": "main", "path": hit["path"], "folder": folder,
            "size_bytes": hit.get("size"), **({"filename": base} if hit["path"].rsplit("/", 1)[-1] != base else {})}


_by_filename = _LRU(500, 3600)  # (site, filename, kind) -> version ref or {}
_KIND_TYPES = {"LORA": "LORA,LoCon,DoRA", "Checkpoint": "Checkpoint", "VAE": "VAE", "TextualInversion": "TextualInversion",
               "Upscaler": "Upscaler", "Text encoder": "Checkpoint"}
# Civitai names a model upload's extra files <model>_<version>_<suffix>: anima_baseV10_txt.safetensors is the text
# encoder inside Anima base-v1.0. Suffix -> the Civitai file type it stands for.
_SIDE_SUFFIX = {"txt": "Text Encoder", "vae": "VAE"}


def _civitai_by_filename(host: str, filename: str, kind: str) -> Optional[Dict[str, Any]]:
    """The Civitai upload whose file has exactly this name (more_details.safetensors), found by searching the
    name's words. Only one matching version counts."""
    types = _KIND_TYPES.get(kind)
    base = W.model_basename(filename)
    stem, ext = os.path.splitext(base)
    if not types or len(stem) < 3:
        return None
    cache_key = (host, base.lower(), kind)
    cached = _by_filename.get(cache_key)
    if cached is not None:
        return cached or None
    side = None
    if kind in ("Text encoder", "VAE"):
        m = re.match(r"^(.+)_(txt|vae)$", stem, re.IGNORECASE)
        if not m:
            if kind == "Text encoder":
                return None  # text encoders are only found as a model upload's extra file
        else:
            stem, side = m.group(1), _SIDE_SUFFIX[m.group(2).lower()]
            types = "Checkpoint"
    split = lambda t: re.sub(r"(?<=[a-z])(?=[A-Z])", " ", W.search_hint(t))  # noqa: E731
    queries = list(dict.fromkeys([split(stem), split(re.split(r"[_]", stem)[0])]))
    want, want_key = stem.casefold(), _name_key(stem)
    hits = {}
    for query in queries:
        if len(query) < 3:
            continue
        try:
            data = _rest(host, "models", {"query": query, "types": types.split(","), "limit": 20})
        except GalleryError:
            return None
        for model in (data or {}).get("items") or []:
            for v in model.get("modelVersions") or []:
                files = [f for f in v.get("files") or [] if isinstance(f, dict)]
                # Civitai saves downloads as <model name>_<version name>: 4x-Ultrasharp "4x-UltraSharp v1.0" ->
                # 4xUltrasharp_4xUltrasharpV10.pt
                renamed = want_key == _name_key(model.get("name")) + _name_key(v.get("name"))
                if side:
                    extra = [f for f in files if f.get("type") == side]
                    if renamed and len(extra) == 1 and isinstance(v.get("id"), int):
                        hits[v["id"]] = {"version_id": v["id"], "type": model.get("type"), "name": model.get("name"),
                                         "weight": None, "_file": extra[0]["name"], "_side": side}
                    continue
                for f in files:
                    fstem, fext = os.path.splitext(str(f.get("name") or ""))
                    same_ext = not ext or fext.lower() == ext.lower()
                    if (same_ext and (fstem.casefold() == want or (renamed and (f.get("primary") or len(files) == 1)))
                            and isinstance(v.get("id"), int)):
                        hits[v["id"]] = {"version_id": v["id"], "type": model.get("type"), "name": model.get("name"),
                                         "weight": None, "_file": f["name"]}
        if hits:
            break
    ref = next(iter(hits.values())) if len(hits) == 1 else {}
    _by_filename.put(cache_key, ref)
    return ref or None


def image_detail(host: str, image_id: int, key: Optional[str], has_hf_token: bool = False) -> Dict[str, Any]:
    # Civitai's "Resources used" (generation data) lists what the post tagged (often a LoRA the image's own
    # metadata leaves out): asked for every image, alongside the image itself.
    gen_image = _pool.submit(generation_refs, host, image_id, "image", key)
    item = fetch_image(host, image_id, key)
    if not item:
        raise GalleryError(404, "Civitai couldn't find this image (it may be hidden by your filters or deleted).",
                           "not_found")
    meta = unwrap_meta(item.get("meta"))
    refs, hashes = resource_refs(meta, item)
    known = {r["version_id"] for r in refs}
    files = named_files(meta)
    seen = {_file_key(f["filename"]): f for f in files}
    for f in workflow_files(meta):
        if _file_key(f["filename"]) in seen:
            seen[_file_key(f["filename"])].setdefault("folder", f["folder"])
        else:
            files.append(f)
    # The hash lookups run alongside the generation data (Civitai takes up to seconds on either), not after it.
    hash_jobs = [(h, _pool.submit(version_for_hash, host, h)) for h in hashes[:12]]
    media_type = item.get("type") if item.get("type") in ("video", "audio") else "image"
    try:
        gen = gen_image.result() if media_type == "image" else generation_refs(host, image_id, media_type, key)
    except Exception:
        gen = []
    for ref in gen:
        if ref["version_id"] not in known:
            refs.append(ref)
            known.add(ref["version_id"])
        else:  # the generation data knows the weight and type the metadata may not
            for r in refs:
                if r["version_id"] == ref["version_id"]:
                    r["weight"] = r.get("weight") if r.get("weight") is not None else ref.get("weight")
                    r["type"] = r.get("type") or ref.get("type")
    for h, job in hash_jobs:
        try:
            vid = job.result()
        except Exception:
            vid = None
        if vid and vid not in known:
            known.add(vid)
            refs.append({"version_id": vid, "weight": None, "type": None, "name": None})
    for nf in files:
        vid = _air_version(nf["filename"])
        if vid:
            nf["air_version"] = vid
            if vid not in known:
                known.add(vid)
                refs.append({"version_id": vid, "weight": nf.get("weight"), "type": None, "name": None})
    refs = refs[:20]
    names = {_file_key(f["filename"]): W.model_basename(f["filename"]) for f in files}
    resources = list(_pool.map(lambda r: resolve_resource(host, r, key, names), refs))
    order = {"Checkpoint": 0, "LORA": 1, "LoCon": 1, "DoRA": 1, "TextualInversion": 2, "VAE": 3}
    resources.sort(key=lambda r: order.get(r.get("type") or "", 5))
    _match_files(host, key, files, resources)
    resources = [{k: v for k, v in r.items() if not k.startswith("_")} for r in resources if not r.get("_drop")]
    _mark_hf_gated(resources, has_hf_token)
    comfy = parse_comfy(meta)
    missing = [r for r in resources if r["download"]]
    out = map_item(item, host)
    out.update({
        "meta": settings_from_meta(meta, item),
        "resources": resources,
        "missing": {"count": len(missing), "bytes": sum(r["download"].get("size_bytes") or 0 for r in missing)},
        "workflow": {"has_ui": comfy["workflow"] is not None, "has_prompt": comfy["prompt"] is not None},
    })
    return out


def image_workflow(host: str, image_id: int, key: Optional[str]) -> Dict[str, Any]:
    item = fetch_image(host, image_id, key)
    if not item:
        raise GalleryError(404, "Civitai couldn't find this image.", "not_found")
    comfy = parse_comfy(unwrap_meta(item.get("meta")))
    if comfy["workflow"] is not None:
        return {"workflow": comfy["workflow"]}
    if comfy["prompt"] is not None:
        return {"prompt": comfy["prompt"]}
    raise GalleryError(404, "This image has no ComfyUI workflow.", "no_workflow",
                       "Use Remix in Create to rebuild it from its settings instead.")


# ---------------------------------------------------------------------------
# Search through MCP
# ---------------------------------------------------------------------------
_search_ok: Dict[str, Any] = {"value": None, "at": 0.0}


def search_available(key: Optional[str]) -> bool:
    if _search_ok["value"] is not None and time.time() - _search_ok["at"] < 600:
        return _search_ok["value"]
    try:
        ok = CivitaiMCP(key).has_tool("search_images")
    except Exception:
        ok = False
    _search_ok.update(value=ok, at=time.time())
    return ok


def search_images(host: str, key: Optional[str], q: str, params: Dict[str, Any], level: int,
                  cursor: Optional[str], limit: int) -> Dict[str, Any]:
    args: Dict[str, Any] = {"query": q, "limit": limit}
    if cursor:
        args["cursor"] = cursor
    for src, dst in (("modelVersionId", "modelVersionId"), ("modelId", "modelId"), ("username", "username"),
                     ("sort", "sort"), ("period", "period"), ("type", "type")):
        if params.get(src) is not None:
            args[dst] = params[src]
    if params.get("baseModels"):
        args["baseModel"] = params["baseModels"]
    try:
        res = CivitaiMCP(key).call("search_images", args)
    except MCPError as e:
        if e.code == "unreachable":
            _search_ok.update(value=False, at=time.time())
        raise GalleryError(503 if e.code in ("unreachable", "mcp_error") else 502,
                           "Image search isn't available right now." if e.code in ("unreachable", "mcp_error")
                           else e.message, "search_unavailable" if e.code in ("unreachable", "mcp_error") else e.code,
                           e.fix)
    hits = res.get("images") or res.get("items") or []
    ids = [h.get("id") for h in hits if isinstance(h, dict) and isinstance(h.get("id"), int)]

    def hydrate(i):
        try:
            return fetch_image(host, i, key)
        except GalleryError:
            return None

    items = [it for it in _pool.map(hydrate, ids) if it]
    items = [it for it in items if nsfw_level_num(it) & level]
    return {"items": items, "next_cursor": res.get("nextCursor")}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
def _username(request) -> Optional[str]:
    try:
        from ...api.civitai_key import get_status
        st = get_status(request)
        return ((st or {}).get("user") or {}).get("username")
    except Exception:
        return None


def build_params(query: Dict[str, str], username: Optional[str]) -> Tuple[Dict[str, Any], int]:
    view = (query.get("view") or "feed").lower()
    level = clamp_browsing_level(query.get("browsing_level") or 1)
    try:
        limit = min(100, max(1, int(query.get("limit") or PAGE_LIMIT)))
    except ValueError:
        limit = PAGE_LIMIT
    params: Dict[str, Any] = {"limit": limit, "withMeta": "true", "browsingLevel": level}
    sort = query.get("sort") or "Most Reactions"
    params["sort"] = sort if sort in SORTS else "Most Reactions"
    period = query.get("period") or ("AllTime" if view != "feed" else "Week")
    params["period"] = period if period in PERIODS else "Week"
    if query.get("base_model"):
        params["baseModels"] = query["base_model"]
    if query.get("type") in ("image", "video"):
        params["type"] = query["type"]
    if view == "mine":
        if not username:
            raise GalleryError(401, "Add your Civitai API key to see your images.", "no_key",
                               "Open Accounts and paste a key.")
        params["username"] = username
        params["period"] = "AllTime"
        if "sort" not in query:
            params["sort"] = "Newest"
    elif view == "model":
        vid, mid = query.get("model_version_id"), query.get("model_id")
        if vid and vid.isdigit():
            params["modelVersionId"] = int(vid)
        elif mid and mid.isdigit():
            params["modelId"] = int(mid)
        else:
            raise GalleryError(400, "Pick a model to see its images.", "no_model",
                               "Open a model in Discover, then choose This model.")
        params["period"] = query.get("period") if query.get("period") in PERIODS else "AllTime"
    elif view != "feed":
        raise GalleryError(400, f"Unknown gallery view {view!r}.", "invalid_view")
    if query.get("cursor"):
        params["cursor"] = query["cursor"]
    return params, level


@prompt_server.routes.get("/civicomfy/gallery/status")
async def route_gallery_status(request):
    key = get_civitai_key(request)
    ok = await asyncio.to_thread(search_available, key)
    username = await asyncio.to_thread(_username, request) if key else None
    return web.json_response({"search": ok, "has_key": bool(key), "username": username})


@prompt_server.routes.get("/civicomfy/gallery/images")
async def route_gallery_images(request):
    q = dict(request.query)
    host = resolve_civitai_host({"civitai_host": q.get("civitai_host")})
    key = get_civitai_key(request)
    try:
        view = (q.get("view") or "feed").lower()
        username = await asyncio.to_thread(_username, request) if (view == "mine" and key) else None
        params, level = build_params(q, username)
        text = (q.get("q") or "").strip()
        send_key = key if view == "mine" else None
        if text:
            cursor = params.pop("cursor", None)
            cursor = cursor[4:] if cursor and cursor.startswith("mcp:") else None
            res = await asyncio.to_thread(search_images, host, key, text[:200], params, level, cursor,
                                          min(params["limit"], 30))
            nxt = res["next_cursor"]
            return web.json_response({"items": [map_item(i, host) for i in res["items"]],
                                      "next_cursor": f"mcp:{nxt}" if nxt else None, "search": True})
        res = await asyncio.to_thread(list_images, host, params, send_key)
        return web.json_response({"items": [map_item(i, host) for i in res["items"]],
                                  "next_cursor": res["next_cursor"]})
    except GalleryError as e:
        return e.response()
    except Exception as e:
        log.exception("Civicomfy: gallery/images failed")
        return json_error(500, "Couldn't load images.", str(e))


@prompt_server.routes.get("/civicomfy/gallery/image/{id}")
async def route_gallery_image(request):
    try:
        image_id = int(request.match_info["id"])
    except ValueError:
        return json_error(400, "Invalid image id.", code="invalid_id")
    host = resolve_civitai_host({"civitai_host": request.query.get("civitai_host")})
    try:
        has_hf = bool(resolve_hf_token(None, request))
        out = await asyncio.to_thread(image_detail, host, image_id, get_civitai_key(request), has_hf)
    except GalleryError as e:
        return e.response()
    except Exception as e:
        log.exception("Civicomfy: gallery/image failed")
        return json_error(500, "Couldn't load this image.", str(e))
    return web.json_response(out)


@prompt_server.routes.get("/civicomfy/gallery/image/{id}/workflow")
async def route_gallery_workflow(request):
    try:
        image_id = int(request.match_info["id"])
    except ValueError:
        return json_error(400, "Invalid image id.", code="invalid_id")
    host = resolve_civitai_host({"civitai_host": request.query.get("civitai_host")})
    try:
        out = await asyncio.to_thread(image_workflow, host, image_id, None)
    except GalleryError as e:
        return e.response()
    return web.json_response(out)
