"""Civitai account reads for Civicomfy 2.0 (session B): Buzz balance, bookmarks, Vault.

All functions are SYNC (network); routes call them through ``asyncio.to_thread``. The key is passed in by the
caller (from ``civitai_key.get_civitai_key(request)``) and only ever sent to Civitai.

Errors come back as ``AccountError(status, message, code, fix)`` so routes can answer in the contract's shape.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.parse
from typing import Any, Dict, List, Optional

import requests

from . import civitai_key as K
from .civitai import (
    DEFAULT_CIVITAI_HOST,
    REQUEST_TIMEOUT,
    USER_AGENT,
    get_session,
    image_cdn_url,
    normalize_civitai_host,
    resize_cdn_url,
)

log = logging.getLogger("civicomfy")

BUZZ_TTL = 30.0
_buzz_cache: Dict[str, Any] = {}
_buzz_lock = threading.Lock()


class AccountError(Exception):
    def __init__(self, status: int, message: str, code: Optional[str] = None, fix: Optional[str] = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.fix = fix

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"error": self.message}
        if self.code:
            out["code"] = self.code
        if self.fix:
            out["fix"] = self.fix
        return out


def _host(host: Optional[str]) -> str:
    return normalize_civitai_host(host) or DEFAULT_CIVITAI_HOST


def _headers(key: Optional[str]) -> Dict[str, str]:
    return {"User-Agent": USER_AGENT, **K.auth_headers(key)}


def _request(method: str, url: str, key: Optional[str], capability: Optional[str] = None, request=None,
             **kw) -> Any:
    """JSON from Civitai, or raise AccountError with a message that names the fix."""
    try:
        r = get_session().request(method, url, headers=_headers(key), timeout=kw.pop("timeout", REQUEST_TIMEOUT),
                                  **kw)
    except requests.RequestException as e:
        log.info("[Civicomfy] Civitai request failed (%s %s): %s", method, url.split("?")[0], type(e).__name__)
        raise AccountError(502, "Couldn't reach Civitai. Check your connection and try again.", "network")
    text = ""
    if not r.ok:
        try:
            text = r.text[:400]
        except Exception:
            text = ""
    if capability:
        K.note_response(request, capability, r.status_code, text)
    if r.status_code == 401:
        raise AccountError(401, "Civitai didn't accept your API key. Replace it in Civicomfy → Accounts.",
                           "invalid_key", "Open Accounts and use Replace key.")
    if r.status_code == 403:
        if "scope" in text.lower() and capability:
            raise AccountError(403, "Your API key isn't allowed to do this.", "scope", K.scope_fix(capability))
        raise AccountError(403, "Civitai refused this request.", "forbidden")
    if r.status_code == 404:
        raise AccountError(404, "Not found on Civitai.", "not_found")
    if r.status_code == 429:
        raise AccountError(429, "Civitai is rate limiting requests. Try again in a minute.", "rate_limited")
    if not r.ok:
        raise AccountError(502, f"Civitai had a problem (HTTP {r.status_code}). Try again later.", "upstream")
    if not r.content:
        return None
    try:
        return r.json()
    except ValueError:
        raise AccountError(502, "Civitai sent an unexpected answer. Try again later.", "upstream")


# ----------------------------------------------------------------------------------------------------------------
# Buzz (tRPC, unstable: hide on failure)
# ----------------------------------------------------------------------------------------------------------------
def get_buzz(key: Optional[str], force: bool = False) -> Dict[str, Any]:
    """``{"available": True, "blue", "green", "yellow", "total"}`` or ``{"available": False}``. Never raises."""
    if not key:
        return {"available": False}
    fp = K._fingerprint(key)
    now = time.time()
    with _buzz_lock:
        hit = _buzz_cache.get(fp)
        if hit and not force and now - hit[0] < BUZZ_TTL:
            return dict(hit[1])
    out: Dict[str, Any] = {"available": False}
    try:
        inp = urllib.parse.quote(json.dumps({"json": None, "meta": {"values": ["undefined"]}}))
        r = get_session().get(f"https://{K.ACCOUNT_HOST}/api/trpc/buzz.getBuzzAccount?input={inp}",
                              headers=_headers(key), timeout=REQUEST_TIMEOUT)
        if r.ok:
            data = ((r.json() or {}).get("result") or {}).get("data") or {}
            data = data.get("json") if isinstance(data, dict) else None
            if isinstance(data, dict):
                vals = {c: data.get(c) for c in ("blue", "green", "yellow")}
                if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals.values()):
                    out = {"available": True, **vals, "total": sum(vals.values())}
        else:
            log.info("[Civicomfy] Buzz balance unavailable (HTTP %s).", r.status_code)
    except Exception as e:  # tRPC is unversioned; never let it break the page
        log.info("[Civicomfy] Buzz balance unavailable (%s).", type(e).__name__)
    with _buzz_lock:
        _buzz_cache[fp] = (now, out)
    return dict(out)


# ----------------------------------------------------------------------------------------------------------------
# Cards (REST model -> Discover-style card)
# ----------------------------------------------------------------------------------------------------------------
def _first_image(version: Dict[str, Any]) -> Dict[str, Any]:
    for im in version.get("images") or []:
        if isinstance(im, dict) and im.get("url"):
            kind = "video" if im.get("type") == "video" else "image"
            url = im["url"]
            thumb = resize_cdn_url(url) if kind == "image" else image_cdn_url(url, "video")
            poster = image_cdn_url(url, "video", poster=True) if kind == "video" else None
            level = im.get("nsfwLevel")
            return {"url": thumb or url, "type": kind, "poster": poster,
                    "nsfw_level": level if isinstance(level, int) else None,
                    "width": im.get("width"), "height": im.get("height")}
    return {"url": None, "type": "image", "poster": None, "nsfw_level": None}


def _primary_file(version: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    files = [f for f in version.get("files") or [] if isinstance(f, dict)]
    if not files:
        return None
    return next((f for f in files if f.get("primary")), None) or next(
        (f for f in files if f.get("type") == "Model"), files[0])


def _paid_flags(version: Dict[str, Any]) -> Dict[str, Any]:
    """Paid vs early access from REST ``version.paidAccess`` ({permanent: true} = paid, {permanent: false, endsAt} =
    early access). Session A's helper when present; ``availability`` stays "Public" for both."""
    try:
        from ..utils.refusals import paid_flags
        return paid_flags(version.get("paidAccess"))
    except Exception:
        pa = version.get("paidAccess")
        if not isinstance(pa, dict):
            return {"paid": False, "early_access": None}
        if pa.get("permanent"):
            return {"paid": True, "early_access": None}
        return {"paid": False, "early_access": {"ends_at": pa["endsAt"]} if pa.get("endsAt") else None}


def model_to_card(model: Dict[str, Any], host: Optional[str] = None) -> Dict[str, Any]:
    """A REST ``/models`` item in the Discover item shape (session A's ModelCard):

    ``{id, source, name, type, base_model, creator, image, stats, size_bytes, version, flags, installed, url}``
    plus ``file`` ({id, name, sha256}) for the installed check. ``installed`` is filled in by the caller."""
    host = _host(host)
    versions = [v for v in model.get("modelVersions") or [] if isinstance(v, dict)]
    version = versions[0] if versions else {}
    pf = _primary_file(version) or {}
    stats = model.get("stats") or {}
    creator = model.get("creator") or {}
    hashes = pf.get("hashes") or {}
    mid = model.get("id")
    vid = version.get("id")
    img = _first_image(version)
    gating = _paid_flags(version)
    usage = str(version.get("usageControl") or "Download")
    size_kb = pf.get("sizeKB")
    return {
        "id": mid,
        "source": "civitai",
        "name": model.get("name"),
        "type": model.get("type"),
        "base_model": version.get("baseModel"),
        "creator": {"username": creator.get("username"), "image": creator.get("image")},
        "image": {"url": img.get("url"), "type": img.get("type"), "nsfw_level": img.get("nsfw_level")},
        "stats": {"downloads": stats.get("downloadCount"), "likes": stats.get("thumbsUpCount"),
                  "rating": stats.get("rating"), "rating_count": stats.get("ratingCount")},
        "size_bytes": int(size_kb * 1024) if isinstance(size_kb, (int, float)) else None,
        "version": {"id": vid, "name": version.get("name")},
        "flags": {
            "early_access": gating["early_access"],
            "paid": gating["paid"],
            "generation_only": usage not in ("Download", ""),
            "archived": str(model.get("mode") or "").lower() in ("archived", "takendown"),
        },
        "installed": False,
        "url": f"https://{host}/models/{mid}" + (f"?modelVersionId={vid}" if vid else "") if mid else None,
        "file": {"id": pf.get("id"), "name": pf.get("name"),
                 "sha256": (hashes.get("SHA256") or "").lower() or None} if pf else None,
    }


# ----------------------------------------------------------------------------------------------------------------
# Bookmarks
# ----------------------------------------------------------------------------------------------------------------
def list_bookmarks(key: Optional[str], cursor: Optional[str] = None, limit: int = 24, host: Optional[str] = None,
                   request=None, nsfw: Optional[bool] = None, mapper=None) -> Dict[str, Any]:
    """Bookmarked models as Discover cards. ``mapper(model, host)`` overrides ``model_to_card`` (the route passes
    session A's Discover mapper so both views share one card shape)."""
    if not key:
        raise AccountError(401, "Bookmarks need your Civitai API key.", "no_key", "Add it in Civicomfy → Accounts.")
    host = _host(host)
    params: Dict[str, Any] = {"favorites": "true", "limit": max(1, min(int(limit or 24), 100))}
    if cursor:
        params["cursor"] = str(cursor)[:200]
    if nsfw is not None:
        params["nsfw"] = "true" if nsfw else "false"
    data = _request("GET", f"https://{host}/api/v1/models", key, "bookmarks", request, params=params) or {}
    items = []
    for m in data.get("items") or []:
        if not isinstance(m, dict):
            continue
        card = None
        if mapper is not None:
            try:
                card = mapper(m, host)
                card.setdefault("file", model_to_card(m, host)["file"])
            except Exception:
                log.warning("[Civicomfy] Discover card mapper failed; using the built-in one.", exc_info=True)
                card = None
        items.append(card or model_to_card(m, host))
    meta = data.get("metadata") or {}
    return {"items": items, "next_cursor": meta.get("nextCursor") or None}


# ----------------------------------------------------------------------------------------------------------------
# Vault (members; free accounts get {"vault": null})
# ----------------------------------------------------------------------------------------------------------------
def _vault_url(path: str) -> str:
    return f"https://{K.ACCOUNT_HOST}/api/v1/vault/{path}"


def vault_get(key: Optional[str], request=None) -> Dict[str, Any]:
    """``{"member": bool, "used_kb", "total_kb"}``."""
    if not key:
        raise AccountError(401, "Vault needs your Civitai API key.", "no_key", "Add it in Civicomfy → Accounts.")
    data = _request("GET", _vault_url("get"), key, "vault", request) or {}
    vault = data.get("vault") if isinstance(data, dict) else None
    if not isinstance(vault, dict):
        return {"member": False, "used_kb": None, "total_kb": None}
    return {"member": True, "used_kb": vault.get("usedStorageKb"), "total_kb": vault.get("storageKb")}


def _vault_item(item: Dict[str, Any], host: str) -> Dict[str, Any]:
    files = [f for f in item.get("files") or [] if isinstance(f, dict)]
    mid, vid = item.get("modelId"), item.get("modelVersionId")
    return {
        "id": item.get("id"),
        "status": item.get("status"),
        "model_id": mid, "version_id": vid,
        "name": item.get("modelName"), "version_name": item.get("versionName"),
        "creator": item.get("creatorName"),
        "type": item.get("type"), "base_model": item.get("baseModel"), "category": item.get("category"),
        "size_kb": item.get("modelSizeKb"),
        "added_at": item.get("addedAt"),
        "thumbnail": {"url": item.get("coverImageUrl"), "type": "image", "nsfw_level": None},
        "files": [{"id": f.get("id"), "name": f.get("displayName"), "size_kb": f.get("sizeKB")} for f in files],
        "civitai_url": f"https://{host}/models/{mid}?modelVersionId={vid}" if mid and vid else None,
        "installed": False,
    }


def vault_items(key: Optional[str], page: int = 1, limit: int = 60, query: Optional[str] = None,
                host: Optional[str] = None, request=None) -> Dict[str, Any]:
    if not key:
        raise AccountError(401, "Vault needs your Civitai API key.", "no_key", "Add it in Civicomfy → Accounts.")
    host = _host(host)
    params: Dict[str, Any] = {"limit": max(1, min(int(limit or 60), 200)), "page": max(1, int(page or 1))}
    if query:
        params["query"] = str(query)[:100]
    data = _request("GET", _vault_url("all"), key, "vault", request, params=params) or {}
    items = [_vault_item(i, host) for i in data.get("items") or [] if isinstance(i, dict)]
    cur, total_pages = data.get("currentPage") or params["page"], data.get("totalPages") or 1
    return {"items": items, "total": data.get("totalItems"),
            "next_cursor": str(cur + 1) if cur < total_pages else None}


def vault_item(key: Optional[str], item_id: int, request=None) -> Optional[Dict[str, Any]]:
    """The raw vault item by id (pages through the vault; vaults are small)."""
    for page in range(1, 51):
        data = _request("GET", _vault_url("all"), key, "vault", request, params={"limit": 200, "page": page}) or {}
        for item in data.get("items") or []:
            if isinstance(item, dict) and item.get("id") == item_id:
                return item
        if page >= (data.get("totalPages") or 1):
            break
    return None


def vault_check(key: Optional[str], version_ids: List[int], request=None) -> Dict[int, bool]:
    ids = [int(v) for v in version_ids if str(v).isdigit()][:200]
    if not ids or not key:
        return {}
    data = _request("GET", _vault_url("check-vault"), key, "vault", request,
                    params={"modelVersionIds": ",".join(str(i) for i in ids)}) or []
    out: Dict[int, bool] = {}
    for row in data if isinstance(data, list) else []:
        if isinstance(row, dict) and row.get("modelVersionId") is not None:
            out[int(row["modelVersionId"])] = row.get("vaultItem") is not None
    return out


def vault_toggle(key: Optional[str], version_id: int, request=None) -> Dict[str, Any]:
    data = _request("POST", _vault_url("toggle-version"), key, None, request,
                    params={"modelVersionId": int(version_id)}) or {}
    return {"ok": bool(data.get("success", True)), "in_vault": bool(data.get("vaultId"))}


def vault_download_url(item_id: int, file_id: Optional[int] = None) -> str:
    """Civitai's vault download route (members; the key is sent as Bearer by the downloader)."""
    url = f"https://{K.ACCOUNT_HOST}/api/download/vault/{int(item_id)}"
    if file_id:
        url += f"?type=model&fileId={int(file_id)}"
    return url
