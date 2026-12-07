"""Library lookups (Civicomfy 2.0, session B). Used by A, C and D to mark things "installed".

    lookup_hashes(sha256s)       -> {sha256: {"path","folder","filename","size"}}
    lookup_versions(version_ids) -> {version_id: {"path","folder","filename","size","sha256"}}
    find_by_filename(folder, filename) -> {"path","folder","filename","size"} | None

All three read the scan cache (no network, no hashing; cheap enough to call per request). Before any scan has
run they fall back to what's on disk: filenames in ComfyUI's folders, and the ``.cminfo.json`` sidecars Civicomfy's
downloader writes (they carry the Civitai version id and SHA256).

Also here: ``list_files`` / ``summary`` for the Library view, with each file's Civitai identity, "update available"
and missing family companions, and ``add_file`` for the downloader to register a finished download at once.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .cache import get_cache

try:
    import folder_paths  # noqa: F401  (kept for callers that monkeypatch it)
except Exception:  # pragma: no cover
    folder_paths = None

_MAIN_FOLDERS = ("checkpoints", "diffusion_models", "unet")
_MAIN_TYPES = ("Checkpoint",)

# ----------------------------------------------------------------------------------------------------------------
# derived maps, rebuilt when the cache changes
# ----------------------------------------------------------------------------------------------------------------
_derived_lock = threading.Lock()
_derived: Dict[str, Any] = {"gen": -1, "cache": None}


def _maps() -> Dict[str, Any]:
    cache = get_cache()
    with _derived_lock:
        if _derived["gen"] == cache.generation and _derived["cache"] is cache:
            return _derived
        with cache.lock:
            files = {p: dict(r) for p, r in cache.data["files"].items() if not r.get("offline")}
            hash_ids = {h: r.get("version_id") for h, r in cache.data["hash_ids"].items()}
            also = {h: list(r.get("also") or []) for h, r in cache.data["hash_ids"].items() if r.get("also")}
            versions = dict(cache.data["versions"])
            models = dict(cache.data["models"])
            scanned = bool(cache.data.get("last_scan_at"))
            gen = cache.generation
        by_hash: Dict[str, List[str]] = {}
        by_version: Dict[int, List[str]] = {}
        by_name: Dict[Tuple[str, str], str] = {}
        by_name_any: Dict[str, List[str]] = {}
        for path, rec in sorted(files.items()):
            sha = rec.get("sha256")
            if sha:
                by_hash.setdefault(sha, []).append(path)
                vid = hash_ids.get(sha)
                if vid:
                    by_version.setdefault(int(vid), []).append(path)
                for other in also.get(sha) or []:  # the same bytes are this version's primary file too
                    by_version.setdefault(int(other), []).append(path)
            low = (rec.get("filename") or "").lower()
            by_name.setdefault((_canon_folder(rec.get("folder")), low), path)
            by_name_any.setdefault(low, []).append(path)
        _derived.update({"gen": gen, "cache": cache, "files": files, "hash_ids": hash_ids, "versions": versions,
                         "models": models, "by_hash": by_hash, "by_version": by_version, "by_name": by_name,
                         "by_name_any": by_name_any, "scanned": scanned})
        return _derived


def _canon_folder(folder: Optional[str]) -> str:
    f = (folder or "").strip()
    return {"unet": "diffusion_models", "clip": "text_encoders"}.get(f, f)


def _info(rec: Dict[str, Any]) -> Dict[str, Any]:
    return {"path": rec["path"], "folder": rec.get("folder"), "filename": rec.get("filename"),
            "size": rec.get("size")}


def has_scanned() -> bool:
    return bool(_maps()["scanned"])


# ----------------------------------------------------------------------------------------------------------------
# contract lookups
# ----------------------------------------------------------------------------------------------------------------
def _norm_sha(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    s = value.strip().lower()
    return s if len(s) == 64 and all(c in "0123456789abcdef" for c in s) else None


def lookup_hashes(sha256s: Iterable[str]) -> Dict[str, dict]:
    """sha256 (as given, lowercased) -> local file info, for the hashes present locally."""
    m = _maps()
    out: Dict[str, dict] = {}
    wanted = [h for h in (_norm_sha(x) for x in sha256s or []) if h]
    for h in wanted:
        path = next((p for p in m["by_hash"].get(h) or [] if os.path.isfile(p)), None)
        if path:
            out[h] = _info(m["files"][path])
    missing = [h for h in wanted if h not in out]
    if missing and not m["scanned"]:
        side = _sidecar_index()
        for h in missing:
            rec = side["by_hash"].get(h)
            if rec:
                out[h] = _info(rec)
    return out


def lookup_versions(version_ids: Iterable[int]) -> Dict[int, dict]:
    """Civitai version id -> local file info (with its sha256), for the versions present locally."""
    m = _maps()
    out: Dict[int, dict] = {}
    ids = []
    for v in version_ids or []:
        try:
            ids.append(int(v))
        except (TypeError, ValueError):
            continue
    for vid in ids:
        path = next((p for p in m["by_version"].get(vid) or [] if os.path.isfile(p)), None)
        if path:
            rec = m["files"][path]
            out[vid] = dict(_info(rec), sha256=rec.get("sha256"))
    missing = [v for v in ids if v not in out]
    if missing:
        side = _sidecar_index()  # also catches a download that finished after the last scan
        for vid in missing:
            rec = side["by_version"].get(vid)
            if rec and os.path.isfile(rec["path"]):
                out[vid] = dict(_info(rec), sha256=rec.get("sha256"))
    return out


def find_by_filename(folder: str, filename: str) -> Optional[dict]:
    """A file by name in a model folder (case-insensitive, any subfolder). The cache first, then the disk."""
    if not isinstance(filename, str) or not filename.strip():
        return None
    name = os.path.basename(filename.replace("\\", "/").strip())
    m = _maps()
    path = m["by_name"].get((_canon_folder(folder), name.lower()))
    if path and os.path.isfile(path):
        return _info(m["files"][path])
    try:
        from ..utils.helpers import find_installed
        found = find_installed(folder, name)
    except Exception:
        found = None
    if not found:
        return None
    try:
        size = os.path.getsize(found)
    except OSError:
        size = None
    return {"path": found, "folder": folder, "filename": os.path.basename(found), "size": size}


# ----------------------------------------------------------------------------------------------------------------
# sidecar fallback (before the first scan)
# ----------------------------------------------------------------------------------------------------------------
_side_lock = threading.Lock()
_side: Dict[str, Any] = {"at": 0.0, "by_hash": {}, "by_version": {}}
SIDECAR_TTL = 30.0


def _sidecar_index() -> Dict[str, Any]:
    from .scan import SIDECAR_SUFFIX, read_sidecar, scan_roots

    with _side_lock:
        if time.monotonic() - _side["at"] < SIDECAR_TTL:
            return _side
    by_hash: Dict[str, dict] = {}
    by_version: Dict[int, dict] = {}
    seen = 0
    for folder, root in scan_roots():
        for current, dirs, names in os.walk(root, followlinks=True):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for n in names:
                if not n.endswith(SIDECAR_SUFFIX):
                    continue
                seen += 1
                stem = n[: -len(SIDECAR_SUFFIX)]
                model = next((os.path.join(current, stem + ext) for ext in
                              (".safetensors", ".gguf", ".ckpt", ".pt", ".pth", ".bin", ".sft", ".onnx", ".pt2")
                              if os.path.isfile(os.path.join(current, stem + ext))), None)
                if not model:
                    continue
                side = read_sidecar(model) or {}
                try:
                    size = os.path.getsize(model)
                except OSError:
                    continue
                rec = {"path": model, "folder": folder, "filename": os.path.basename(model), "size": size,
                       "sha256": side.get("sha256")}
                if side.get("sha256"):
                    by_hash.setdefault(side["sha256"], rec)
                if side.get("version_id"):
                    by_version.setdefault(int(side["version_id"]), rec)
            if seen > 20000:
                break
    with _side_lock:
        _side.update({"at": time.monotonic(), "by_hash": by_hash, "by_version": by_version})
        return _side


# ----------------------------------------------------------------------------------------------------------------
# registering a finished download (called by the downloader; no hashing if the sha256 is known)
# ----------------------------------------------------------------------------------------------------------------
def add_file(path: str, folder: Optional[str] = None, sha256: Optional[str] = None,
             version_id: Optional[int] = None) -> None:
    """Tell the library about a file that just appeared. With a verified ``sha256`` it is indexed at once; without
    one it is hashed by the next scan. ``version_id`` (from Civitai) identifies it without a network call."""
    try:
        st = os.stat(path)
    except OSError:
        return
    cache = get_cache()
    sha = _norm_sha(sha256)
    with cache.lock:
        rec = {"path": os.path.abspath(path), "folder": folder or "", "filename": os.path.basename(path),
               "subdir": "", "size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": sha,
               "hashed_at": time.time() if sha else None}
        cache.data["files"][rec["path"]] = rec
        if sha and version_id:
            known = cache.data["hash_ids"].get(sha) or {}
            if not known.get("version_id"):
                cache.data["hash_ids"][sha] = {"version_id": int(version_id), "checked_at": 0, "source": "sidecar"}
        cache.touch()
    cache.save(min_interval=5.0)
    if sha and version_id:
        ensure_details()


def sha256_for_path(path: str, compute: bool = True) -> Optional[str]:
    """SHA256 of a local model file, from the scan cache when its (path, size, mtime) still match. With ``compute``
    a missing or stale hash is computed now (BLOCKING: call it through asyncio.to_thread) and stored in the cache.
    None when the file doesn't exist or ``compute`` is False and nothing is cached."""
    try:
        full = os.path.abspath(path)
        st = os.stat(full)
    except (OSError, TypeError, ValueError):
        return None
    if not os.path.isfile(full):
        return None
    cache = get_cache()
    with cache.lock:
        rec = cache.data["files"].get(full)
        if rec and rec.get("sha256") and rec.get("size") == st.st_size and rec.get("mtime_ns") == st.st_mtime_ns:
            return rec["sha256"]
    if not compute:
        return None
    from .scan import sha256_file

    digest = sha256_file(full)
    try:
        st2 = os.stat(full)
    except OSError:
        return digest
    if digest and st2.st_size == st.st_size and st2.st_mtime_ns == st.st_mtime_ns:
        with cache.lock:
            old = cache.data["files"].get(full) or {}
            cache.data["files"][full] = {"path": full, "folder": old.get("folder") or "", "subdir": old.get("subdir") or "",
                                         "filename": os.path.basename(full), "size": st.st_size,
                                         "mtime_ns": st.st_mtime_ns, "sha256": digest, "hashed_at": time.time()}
            cache.touch()
        cache.save(min_interval=5.0)
    return digest


# ----------------------------------------------------------------------------------------------------------------
# freshness: files that disappeared, files that appeared, versions we know only by id
# ----------------------------------------------------------------------------------------------------------------
PRUNE_INTERVAL = 5.0
REFRESH_INTERVAL = 20.0
DETAILS_INTERVAL = 30.0
_fresh_lock = threading.Lock()
_fresh = {"prune": 0.0, "refresh": 0.0, "details": 0.0}


def _due(name: str, interval: float, force: bool) -> bool:
    now = time.monotonic()
    with _fresh_lock:
        if not force and _fresh[name] and now - _fresh[name] < interval:
            return False
        _fresh[name] = now
        return True


def prune_missing(force: bool = False) -> int:
    """Drop cached files that no longer exist (a stat per file, at most every few seconds). A file whose folder is
    gone too (an unplugged drive) is hidden but keeps its hash, so plugging it back in doesn't re-hash it.
    Returns how many entries changed."""
    if not _due("prune", PRUNE_INTERVAL, force):
        return 0
    cache = get_cache()
    with cache.lock:
        recs = [(p, bool(r.get("offline"))) for p, r in cache.data["files"].items()]
    changes = {}
    for path, offline in recs:
        if os.path.isfile(path):
            if offline:
                changes[path] = "online"
        elif os.path.isdir(os.path.dirname(path)):
            changes[path] = "gone"
        elif not offline:
            changes[path] = "offline"
    if changes:
        with cache.lock:
            files = cache.data["files"]
            for path, what in changes.items():
                if path not in files:
                    continue
                if what == "gone":
                    files.pop(path, None)
                elif what == "offline":
                    files[path]["offline"] = True
                else:
                    files[path].pop("offline", None)
            cache.touch()
        cache.save(min_interval=2.0)
    return len(changes)


def _missing_details() -> List[int]:
    cache = get_cache()
    with cache.lock:
        local = {r.get("sha256") for r in cache.data["files"].values() if r.get("sha256") and not r.get("offline")}
        return sorted({int(row["version_id"]) for h, row in cache.data["hash_ids"].items()
                       if h in local and row.get("version_id") and str(row["version_id"]) not in cache.data["versions"]})


def ensure_details(force: bool = False) -> bool:
    """Fetch Civitai details (name, base model, type, thumbnail) in the background for local files known only by
    their version id, e.g. a download registered through ``add_file``. Never blocks; throttled. True if started."""
    if not _missing_details() or not _due("details", DETAILS_INTERVAL, force):
        return False
    from .scan import get_scanner
    try:
        from ..api.civitai_key import get_civitai_key
        key = get_civitai_key(None)
    except Exception:
        key = None
    return get_scanner().start(scan=False, identify=True, key=key)


def refresh(key: Optional[str] = None, host: Optional[str] = None, force: bool = False) -> bool:
    """Cheap catch-up when the Library opens: prune gone files now, then a background scan that lists the folders
    and hashes only new or changed files (and identifies them). Throttled. True if a scan started."""
    prune_missing(force=True)
    from .scan import get_scanner
    sc = get_scanner()
    if sc.is_running() or not has_scanned() or not _due("refresh", REFRESH_INTERVAL, force):
        return False
    return sc.start(key=key, host=host)


# ----------------------------------------------------------------------------------------------------------------
# Library view
# ----------------------------------------------------------------------------------------------------------------
def _identity(m: Dict[str, Any], sha: Optional[str]) -> Optional[Dict[str, Any]]:
    vid = m["hash_ids"].get(sha) if sha else None
    if not vid:
        return None
    v = m["versions"].get(str(vid)) or {}
    return {"model_id": v.get("model_id"), "version_id": int(vid), "name": v.get("name"),
            "version_name": v.get("version_name"), "base_model": v.get("base_model"), "type": v.get("type"),
            "thumbnail": v.get("thumbnail"), "air": v.get("air"), "nsfw": v.get("nsfw"),
            "trained_words": v.get("trained_words") or []}


def _update_for(m: Dict[str, Any], ident: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The newest published version of the same model and base model that is newer than ours and not here."""
    mid, vid = ident.get("model_id"), ident.get("version_id")
    if not mid or not vid:
        return None
    model = m["models"].get(str(mid)) or {}
    versions = [v for v in model.get("versions") or [] if v.get("status") in (None, "Published")]
    if not versions:
        return None
    ids = [v.get("id") for v in versions]
    base = ident.get("base_model")
    if vid in ids:
        newer = versions[: ids.index(vid)]  # the API lists newest first
    else:
        mine = ident.get("published_at") or (m["versions"].get(str(vid)) or {}).get("published_at")
        newer = [v for v in versions if mine and (v.get("published_at") or "") > mine]
    newer = [v for v in newer if not base or v.get("base_model") == base]
    for v in newer:
        if v.get("id") and int(v["id"]) not in m["by_version"]:
            return {"version_id": v["id"], "name": v.get("name"), "published_at": v.get("published_at")}
        break  # the newest one is already here: up to date
    return None


def _companion_present(m: Dict[str, Any], comp: Dict[str, Any]) -> bool:
    for v in comp.get("variants") or []:
        sha = _norm_sha(v.get("sha256"))
        if sha and sha in m["by_hash"]:
            return True
        name = (v.get("filename") or "").lower()
        if name and ((_canon_folder(comp.get("folder")), name) in m["by_name"] or name in m["by_name_any"]):
            return True
    return False


def _missing_companions(m: Dict[str, Any], rec: Dict[str, Any], ident: Optional[Dict[str, Any]]) -> List[dict]:
    folder = _canon_folder(rec.get("folder"))
    try:
        from ..companions import catalog
    except Exception:
        return []
    comps: List[dict] = []
    # Only main models need companions. Civitai labels some text encoders / VAEs "Checkpoint" (Anima's
    # qwen_3_06b_base under base model "Qwen"), so the folder and the catalog's own role win over that label.
    if folder and folder not in _MAIN_FOLDERS:
        return []
    known = catalog.find_family_for_file(rec.get("filename") or "")
    if known and known.get("role") and known.get("role") != "main":
        return []
    if ident and ident.get("base_model") and (ident.get("type") in _MAIN_TYPES or folder in _MAIN_FOLDERS):
        comps = catalog.get_companions(ident["base_model"], ident.get("version_name") or "", rec.get("filename") or "")
    elif folder in _MAIN_FOLDERS:
        fam = catalog.find_family_for_file(rec.get("filename") or "")
        if fam and fam.get("role") == "main" and fam.get("family"):
            comps = catalog.get_companions_for_family(fam["family"]["id"], "", rec.get("filename") or "")
    out = []
    for comp in comps or []:
        if not comp.get("required", True) or _companion_present(m, comp):
            continue
        variants = comp.get("variants") or []
        default = next((v for v in variants if v.get("default")), variants[0] if variants else None)
        out.append({"key": comp.get("key"), "label": comp.get("label"), "role": comp.get("role"),
                    "folder": comp.get("folder"), "note": comp.get("note") or "",
                    "variant": {k: default.get(k) for k in ("id", "filename", "size", "precision", "source")}
                    if default else None})
    return out


def _item(m: Dict[str, Any], rec: Dict[str, Any], with_companions: bool = True) -> Dict[str, Any]:
    sha = rec.get("sha256")
    ident = _identity(m, sha)
    return {
        "path": rec["path"], "folder": rec.get("folder"), "subdir": rec.get("subdir") or "",
        "filename": rec.get("filename"), "size": rec.get("size"), "sha256": sha,
        "hashed": bool(sha), "civitai": ident,
        "update_available": _update_for(m, ident) if ident else None,
        "missing_companions": _missing_companions(m, rec, ident) if with_companions else [],
    }


def _matches(rec: Dict[str, Any], ident: Optional[Dict[str, Any]], q: str) -> bool:
    hay = [rec.get("filename"), rec.get("subdir"), rec.get("folder")]
    if ident:
        hay += [ident.get("name"), ident.get("version_name"), ident.get("base_model"), ident.get("type")]
    return all(any(t in (h or "").lower() for h in hay) for t in q.split())


def list_files(folder: Optional[str] = None, q: Optional[str] = None, cursor: Optional[str] = None,
               limit: int = 200, show: Optional[str] = None) -> Dict[str, Any]:
    """Library rows, sorted by folder then path. ``show``: "updates" | "missing" | "unidentified" | None."""
    prune_missing()
    ensure_details()
    m = _maps()
    q = (q or "").strip().lower()
    rows = sorted(m["files"].values(), key=lambda r: ((r.get("folder") or "").lower(), r["path"].lower()))
    if folder:
        rows = [r for r in rows if r.get("folder") == folder]
    items: List[dict] = []
    for r in rows:
        ident = _identity(m, r.get("sha256"))
        if q and not _matches(r, ident, q):
            continue
        items.append(r)
    if show:
        full = [_item(m, r) for r in items]
        if show == "updates":
            full = [i for i in full if i["update_available"]]
        elif show == "missing":
            full = [i for i in full if i["missing_companions"]]
        elif show == "unidentified":
            full = [i for i in full if i["hashed"] and not i["civitai"]]
        start = _cursor(cursor)
        page = full[start:start + limit]
        nxt = start + limit if start + limit < len(full) else None
        return {"items": page, "next_cursor": str(nxt) if nxt is not None else None, "total": len(full)}
    start = _cursor(cursor)
    page = [_item(m, r) for r in items[start:start + limit]]
    nxt = start + limit if start + limit < len(items) else None
    return {"items": page, "next_cursor": str(nxt) if nxt is not None else None, "total": len(items)}


def _cursor(cursor: Optional[str]) -> int:
    try:
        return max(0, int(cursor or 0))
    except (TypeError, ValueError):
        return 0


def summary() -> Dict[str, Any]:
    """Counts for the Library header and the folder list."""
    prune_missing()
    m = _maps()
    cached = m.get("summary")
    if cached and cached[0] == m["gen"]:
        return cached[1]
    folders: Dict[str, Dict[str, int]] = {}
    totals = {"files": 0, "identified": 0, "updates": 0, "missing_companions": 0, "unhashed": 0, "bytes": 0}
    for r in m["files"].values():
        f = folders.setdefault(r.get("folder") or "", {"files": 0, "identified": 0, "updates": 0,
                                                       "missing_companions": 0, "bytes": 0})
        it = _item(m, r)
        f["files"] += 1
        f["bytes"] += r.get("size") or 0
        totals["files"] += 1
        totals["bytes"] += r.get("size") or 0
        if not it["hashed"]:
            totals["unhashed"] += 1
        if it["civitai"]:
            f["identified"] += 1
            totals["identified"] += 1
        if it["update_available"]:
            f["updates"] += 1
            totals["updates"] += 1
        if it["missing_companions"]:
            f["missing_companions"] += 1
            totals["missing_companions"] += 1
    out = {**totals, "folders": [{"folder": k, **v} for k, v in sorted(folders.items(), key=lambda x: x[0].lower())]}
    m["summary"] = (m["gen"], out)
    return out
