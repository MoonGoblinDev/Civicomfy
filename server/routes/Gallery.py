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
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests
from aiohttp import web

import server  # ComfyUI server instance
from ..utils import json_error, resolve_civitai_host
from ...api.civitai import get_session, resize_cdn_url
from ...api.civitai_key import auth_headers, get_civitai_key
from ...api.civitai_mcp import CivitaiMCP, MCPError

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
_versions = _LRU(800, 3600)   # version id -> REST model-version (or {"_error"})
_hashes = _LRU(800, 3600)     # short/long hash -> version id or 0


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
          method: str = "GET", json_body: Any = None) -> Any:
    url = f"https://{host}/api/v1/{path.lstrip('/')}"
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
    cached = _versions.get(vid)
    if cached is not None:
        return None if cached.get("_error") else cached
    try:
        v = _rest(host, f"model-versions/{vid}")
    except GalleryError as e:
        if e.code == "not_found":
            _versions.put(vid, {"_error": True})
        return None
    _versions.put(vid, v)
    return v


def version_for_hash(host: str, h: str) -> Optional[int]:
    cached = _hashes.get(h)
    if cached is not None:
        return cached or None
    try:
        v = _rest(host, f"model-versions/by-hash/{h}")
    except GalleryError as e:
        if e.code == "not_found":
            _hashes.put(h, 0)
        return None
    vid = v.get("id") if isinstance(v, dict) else None
    _hashes.put(h, vid or 0)
    if vid:
        _versions.put(vid, v)
    return vid


# ---------------------------------------------------------------------------
# Resolving resources against the library
# ---------------------------------------------------------------------------
def _primary_file(v: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    files = [f for f in v.get("files") or [] if isinstance(f, dict)]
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


def resolve_resource(host: str, ref: Dict[str, Any], key: Optional[str] = None) -> Dict[str, Any]:
    vid = ref["version_id"]
    v = fetch_version(host, vid)
    if not v:
        return {"version_id": vid, "model_id": None, "name": ref.get("name") or f"Version {vid}",
                "type": ref.get("type"), "weight": ref.get("weight"), "installed": False, "download": None,
                "state": "unavailable", "why": "No longer on Civitai."}
    model = v.get("model") or {}
    f = _primary_file(v) or {}
    sha = ((f.get("hashes") or {}).get("SHA256") or "") or None
    folder = _folder_for(v, f) if f else None
    path = _installed(vid, sha, folder, f.get("name"))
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


def image_detail(host: str, image_id: int, key: Optional[str]) -> Dict[str, Any]:
    item = fetch_image(host, image_id, key)
    if not item:
        raise GalleryError(404, "Civitai couldn't find this image (it may be hidden by your filters or deleted).",
                           "not_found")
    meta = unwrap_meta(item.get("meta"))
    refs, hashes = resource_refs(meta, item)
    known = {r["version_id"] for r in refs}
    for h in hashes[:12]:
        vid = version_for_hash(host, h)
        if vid and vid not in known:
            known.add(vid)
            refs.append({"version_id": vid, "weight": None, "type": None, "name": None})
    refs = refs[:20]
    resources = list(_pool.map(lambda r: resolve_resource(host, r, key), refs))
    order = {"Checkpoint": 0, "LORA": 1, "LoCon": 1, "DoRA": 1, "TextualInversion": 2, "VAE": 3}
    resources.sort(key=lambda r: order.get(r.get("type") or "", 5))
    have = {(r.get("filename") or "").lower() for r in resources}
    have_stems = {os.path.splitext(n)[0] for n in have}
    for nf in named_files(meta):
        fn = nf["filename"]
        if fn.lower() in have or os.path.splitext(fn.lower())[0] in have_stems:
            continue
        local = _installed_by_name(nf["type"], fn)
        resources.append({"version_id": None, "model_id": None, "name": fn, "type": nf["type"],
                          "weight": nf["weight"], "installed": bool(local), "download": None,
                          "state": "installed" if local else "unmatched",
                          "filename": fn, "search": os.path.splitext(fn)[0],
                          "why": "Civitai didn't match this file to a model. Search for it in Discover."})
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
        out = await asyncio.to_thread(image_detail, host, image_id, get_civitai_key(request))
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
