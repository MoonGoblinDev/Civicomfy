"""Identify local files on Civitai (session B). SYNC, network; runs on the scanner's thread.

1. ``POST /api/v1/model-versions/by-hash/ids``: up to 10,000 SHA256s per call -> ``{modelVersionId, hash}``.
2. Version details for versions not cached yet: ``POST /api/v1/model-versions/by-hash`` (100 hashes per call,
   full version objects), falling back to ``GET /model-versions/{id}`` for any it skipped.
3. Model version lists for "update available": ``GET /api/v1/models?ids=…`` (100 per call), refreshed daily.

Everything lands in the library cache, so each hash, version and model is asked about once (unmatched hashes are
re-asked after a week, since new uploads appear).
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, Iterable, List, Optional

import requests

from ..api import civitai_key as K
from ..api.civitai import USER_AGENT, get_session, image_cdn_url, resize_cdn_url

log = logging.getLogger("civicomfy")

BY_HASH_IDS_BATCH = 10_000
BY_HASH_BATCH = 100
MODELS_BATCH = 100
RECHECK_UNMATCHED_SECONDS = 7 * 86400
VERSION_TTL_SECONDS = 30 * 86400
MODEL_TTL_SECONDS = 24 * 3600
TIMEOUT = (10, 60)


class IdentifyError(Exception):
    pass


def _chunks(items: List[Any], n: int) -> Iterable[List[Any]]:
    for i in range(0, len(items), n):
        yield items[i:i + n]


def _headers(key: Optional[str]) -> Dict[str, str]:
    return {"User-Agent": USER_AGENT, "Content-Type": "application/json", **K.auth_headers(key)}


def _call(session, method: str, url: str, key: Optional[str], **kw) -> Any:
    try:
        r = session.request(method, url, headers=_headers(key), timeout=TIMEOUT, **kw)
    except requests.RequestException as e:
        raise IdentifyError(f"Couldn't reach Civitai ({type(e).__name__}).") from None
    if r.status_code == 404:
        return None
    if r.status_code == 401 and key:
        # A bad stored key must not stop identification: these endpoints are public.
        return _call(session, method, url, None, **kw)
    if not r.ok:
        raise IdentifyError(f"Civitai answered HTTP {r.status_code}.")
    try:
        return r.json()
    except ValueError:
        raise IdentifyError("Civitai sent an unexpected answer.") from None


# ----------------------------------------------------------------------------------------------------------------
# endpoint wrappers
# ----------------------------------------------------------------------------------------------------------------
def hash_ids(session, host: str, key: Optional[str], hashes: List[str]) -> Dict[str, int]:
    """sha256 (lowercase) -> version id, for the hashes Civitai knows. Batches of 10,000."""
    out: Dict[str, int] = {}
    for batch in _chunks([h.upper() for h in hashes], BY_HASH_IDS_BATCH):
        data = _call(session, "POST", f"https://{host}/api/v1/model-versions/by-hash/ids", key, json=batch)
        for row in data or []:
            if isinstance(row, dict) and row.get("hash") and row.get("modelVersionId") is not None:
                try:
                    out[str(row["hash"]).lower()] = int(row["modelVersionId"])
                except (TypeError, ValueError):
                    continue
    return out


def versions_by_hash(session, host: str, key: Optional[str], hashes: List[str]) -> Dict[int, Dict[str, Any]]:
    """version id -> full version object. Batches of 100."""
    out: Dict[int, Dict[str, Any]] = {}
    for batch in _chunks([h.upper() for h in hashes], BY_HASH_BATCH):
        data = _call(session, "POST", f"https://{host}/api/v1/model-versions/by-hash", key, json=batch)
        for v in data or []:
            if isinstance(v, dict) and v.get("id") is not None:
                out[int(v["id"])] = v
    return out


def get_version(session, host: str, key: Optional[str], version_id: int) -> Optional[Dict[str, Any]]:
    data = _call(session, "GET", f"https://{host}/api/v1/model-versions/{int(version_id)}", key)
    return data if isinstance(data, dict) else None


def models_by_ids(session, host: str, key: Optional[str], model_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    out: Dict[int, Dict[str, Any]] = {}
    for batch in _chunks(sorted(set(int(m) for m in model_ids)), MODELS_BATCH):
        params = {"ids": ",".join(str(m) for m in batch), "limit": len(batch), "nsfw": "true"}
        data = _call(session, "GET", f"https://{host}/api/v1/models", key, params=params) or {}
        for m in data.get("items") or []:
            if isinstance(m, dict) and m.get("id") is not None:
                out[int(m["id"])] = m
    return out


# ----------------------------------------------------------------------------------------------------------------
# summaries stored in the cache
# ----------------------------------------------------------------------------------------------------------------
def _thumb(images: Any) -> Optional[Dict[str, Any]]:
    for im in images or []:
        if isinstance(im, dict) and im.get("url"):
            kind = "video" if im.get("type") == "video" else "image"
            url = resize_cdn_url(im["url"], 320) if kind == "image" else image_cdn_url(im["url"], "video", poster=True)
            level = im.get("nsfwLevel")
            return {"url": url or im["url"], "type": "image", "nsfw_level": level if isinstance(level, int) else None}
    return None


def summarize_version(v: Dict[str, Any]) -> Dict[str, Any]:
    model = v.get("model") if isinstance(v.get("model"), dict) else {}
    return {
        "version_id": v.get("id"),
        "model_id": v.get("modelId"),
        "name": model.get("name"),
        "version_name": v.get("name"),
        "base_model": v.get("baseModel"),
        "type": model.get("type"),
        "nsfw": model.get("nsfw"),
        "thumbnail": _thumb(v.get("images")),
        "published_at": v.get("publishedAt"),
        "air": v.get("air"),
        "trained_words": [w for w in v.get("trainedWords") or [] if isinstance(w, str)][:20],
        "fetched_at": time.time(),
    }


def summarize_model(m: Dict[str, Any]) -> Dict[str, Any]:
    versions = []
    for v in m.get("modelVersions") or []:
        if isinstance(v, dict) and v.get("id") is not None:
            versions.append({"id": v.get("id"), "name": v.get("name"), "base_model": v.get("baseModel"),
                             "published_at": v.get("publishedAt"), "status": v.get("status")})
    return {"name": m.get("name"), "type": m.get("type"), "mode": m.get("mode"), "versions": versions,
            "fetched_at": time.time()}


def pick_version(cands: List[tuple], local_names: List[str]) -> Dict[str, Any]:
    """Best version for a local file among [(version, matching file)]: the file's own name first, then a primary
    model file, then the original upload (lowest id)."""
    def score(c):
        v, f = c
        name = (f.get("name") or "").lower()
        return (name in local_names, bool(f.get("primary")), f.get("type") == "Model", -int(v.get("id") or 0))
    return max(cands, key=score)[0]


# ----------------------------------------------------------------------------------------------------------------
# pipeline
# ----------------------------------------------------------------------------------------------------------------
def identify(cache, host: str, key: Optional[str] = None, progress: Optional[Callable[[str, int, int], None]] = None,
             session=None, force: bool = False) -> Dict[str, int]:
    """Bring the cache's hash -> version -> model knowledge up to date. Raises IdentifyError on network failure
    (whatever was learned before the failure is kept)."""
    session = session or get_session()
    now = time.time()
    with cache.lock:
        hashes = sorted({f["sha256"] for f in cache.data["files"].values() if f.get("sha256")})
        known = cache.data["hash_ids"]
        ask = [h for h in hashes if force or h not in known or (
            known[h].get("version_id") is None and now - (known[h].get("checked_at") or 0) > RECHECK_UNMATCHED_SECONDS)]
    stats = {"asked": len(ask), "matched": 0, "versions": 0, "models": 0}

    if ask:
        if progress:
            progress("identifying", 0, len(ask))
        found = hash_ids(session, host, key, ask)
        with cache.lock:
            for h in ask:
                prev = cache.data["hash_ids"].get(h) or {}
                if h in found:
                    cache.data["hash_ids"][h] = {"version_id": found[h], "checked_at": now, "source": "civitai"}
                elif prev.get("source") == "sidecar" and prev.get("version_id"):
                    continue  # Civitai's index may lag; keep what the download's sidecar said
                else:
                    cache.data["hash_ids"][h] = {"version_id": None, "checked_at": now, "source": "civitai"}
            cache.touch()
        stats["matched"] = len(found)

    # Version details. One file can sit in several versions (re-uploads, bundles), and by-hash/ids picks one of
    # them arbitrarily, so ask by-hash for every version carrying each new hash and choose the best match.
    with cache.lock:
        names: Dict[str, List[str]] = {}
        for rec in cache.data["files"].values():
            if rec.get("sha256"):
                names.setdefault(rec["sha256"], []).append((rec.get("filename") or "").lower())
        need: List[str] = []
        refresh: Dict[int, str] = {}
        for h in hashes:
            row = cache.data["hash_ids"].get(h) or {}
            vid = row.get("version_id")
            if not vid:
                continue
            rec = cache.data["versions"].get(str(vid))
            if force or not rec or (row.get("source") == "civitai" and not row.get("resolved")):
                need.append(h)
            elif now - (rec.get("fetched_at") or 0) > VERSION_TTL_SECONDS:
                refresh.setdefault(int(vid), h)
    if need or refresh:
        if progress:
            progress("details", 0, len(need) + len(refresh))
        got = versions_by_hash(session, host, key, need + list(refresh.values()))
        chosen: Dict[str, Dict[str, Any]] = {}
        for h in need:
            cands = []
            for v in got.values():
                for f in v.get("files") or []:
                    if isinstance(f, dict) and str((f.get("hashes") or {}).get("SHA256") or "").lower() == h:
                        cands.append((v, f))
            with cache.lock:
                row = dict(cache.data["hash_ids"].get(h) or {})
            if row.get("source") == "sidecar":
                best_id = int(row["version_id"])  # we downloaded it: the sidecar knows exactly which version
            elif cands:
                best_id = int(pick_version(cands, names.get(h) or [])["id"])
            else:
                best_id = int(row["version_id"])
            also = sorted({int(v["id"]) for v, f in cands if int(v["id"]) != best_id and f.get("primary")})
            chosen[h] = {"version_id": best_id, "also": also[:50], "checked_at": now,
                         "source": row.get("source") or "civitai", "resolved": True}
        missing = {c["version_id"] for c in chosen.values() if c["version_id"] not in got}
        missing |= {vid for vid in refresh if vid not in got}
        for vid in sorted(missing)[:200]:
            v = get_version(session, host, key, vid)
            if v:
                got[vid] = v
        with cache.lock:
            keep = {c["version_id"] for c in chosen.values()} | {a for c in chosen.values() for a in c["also"]}
            keep |= set(refresh)
            for vid, v in got.items():
                if vid in keep:
                    cache.data["versions"][str(vid)] = summarize_version(v)
            for h, c in chosen.items():
                cache.data["hash_ids"][h] = c
            cache.touch()
        stats["versions"] = len(got)

    # Model version lists, for "update available".
    with cache.lock:
        local_vids = {str(cache.data["hash_ids"][h].get("version_id")) for h in hashes
                      if (cache.data["hash_ids"].get(h) or {}).get("version_id")}
        model_ids = {(cache.data["versions"].get(v) or {}).get("model_id") for v in local_vids}
        stale = [int(m) for m in model_ids if m and (force or now - (
            (cache.data["models"].get(str(m)) or {}).get("fetched_at") or 0) > MODEL_TTL_SECONDS)]
    if stale:
        if progress:
            progress("updates", 0, len(stale))
        got_models = models_by_ids(session, host, key, stale)
        with cache.lock:
            for mid in stale:
                if mid in got_models:
                    cache.data["models"][str(mid)] = summarize_model(got_models[mid])
                else:  # deleted, archived or hidden: remember we looked
                    cache.data["models"].setdefault(str(mid), {"versions": []})["fetched_at"] = now
            cache.touch()
        stats["models"] = len(got_models)
    with cache.lock:
        cache.data["last_identify_at"] = time.time()
        cache.data["identify_error"] = None
        cache.touch()
    return stats
