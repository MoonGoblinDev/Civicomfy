# ================================================
# File: server/routes/Library.py   (Civicomfy 2.0, session B)
# ================================================
"""Library, bookmarks and Vault.

POST /civicomfy/library/scan    {folders?, identify?, force_identify?, civitai_host?} -> {"started": bool}
POST /civicomfy/library/refresh {force?}  -> prune gone files now; background catch-up scan (throttled)
GET  /civicomfy/library/status                       -> scan state + counts + per-folder summary
GET  /civicomfy/library/files?folder=&q=&cursor=&show=updates|missing|unidentified
POST /civicomfy/library/lookup  {sha256s?, version_ids?, files?: [{folder, filename}]}
GET  /civicomfy/library/bookmarks?cursor=&limit=&host=
GET  /civicomfy/vault/items?cursor=&q=
POST /civicomfy/vault/download  {item_id, folder?}
POST /civicomfy/vault/check     {version_ids}
POST /civicomfy/vault/toggle    {version_id}
"""
import asyncio
import logging
import os

from aiohttp import web

import server  # ComfyUI server instance
from ..utils import json_error, resolve_civitai_host
from ...api import civitai_account as A
from ...api import civitai_key as K
from ...library import index as LI
from ...library.scan import get_scanner

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance


async def _json(request) -> dict:
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _account_error(e: A.AccountError) -> web.Response:
    extra = {}
    if e.code:
        extra["code"] = e.code
    if e.fix:
        extra["fix"] = e.fix
    return json_error(e.status, e.message, **extra)


def _host(request, data=None) -> str:
    host = (data or {}).get("civitai_host") or request.query.get("host") or request.query.get("civitai_host")
    return resolve_civitai_host({"civitai_host": host} if host else None)


# ----------------------------------------------------------------------------------------------------------------
# library
# ----------------------------------------------------------------------------------------------------------------
def _status() -> dict:
    sc = get_scanner()
    st = dict(sc.state)
    summ = LI.summary()
    cache = sc.cache
    with cache.lock:
        last_scan = cache.data.get("last_scan_at")
        last_ident = cache.data.get("last_identify_at")
        ident_err = cache.data.get("identify_error")
    return {
        "state": "scanning" if sc.is_running() else "idle",
        "phase": st.get("phase") if sc.is_running() else None,
        "done": st.get("done", 0), "total": st.get("total", 0),
        "bytes_done": st.get("bytes_done", 0), "bytes_total": st.get("bytes_total", 0),
        "current": st.get("current") if sc.is_running() else None,
        "last_scan_at": last_scan, "last_identify_at": last_ident,
        "error": st.get("error") or ident_err,
        **summ,
    }


@prompt_server.routes.post("/civicomfy/library/scan")
async def route_library_scan(request):
    data = await _json(request)
    folders = data.get("folders")
    if folders is not None and (not isinstance(folders, list) or not all(isinstance(f, str) for f in folders)):
        return json_error(400, "folders must be a list of folder names.", code="invalid_value")
    started = get_scanner().start(folders=folders or None, identify=data.get("identify", True) is not False,
                                  key=K.get_civitai_key(request), host=_host(request, data),
                                  force_identify=bool(data.get("force_identify")))
    return web.json_response({"started": started, "queued": not started})


@prompt_server.routes.post("/civicomfy/library/refresh")
async def route_library_refresh(request):
    """Called when the Library opens: drops files that are gone, then (throttled) a background scan that only hashes
    new or changed files. Cheap to call often."""
    data = await _json(request)
    started = await asyncio.to_thread(LI.refresh, K.get_civitai_key(request), _host(request, data),
                                      bool(data.get("force")))
    return web.json_response({"started": started})


@prompt_server.routes.get("/civicomfy/library/status")
async def route_library_status(request):
    return web.json_response(await asyncio.to_thread(_status))


@prompt_server.routes.get("/civicomfy/library/files")
async def route_library_files(request):
    q = request.query
    try:
        limit = max(1, min(int(q.get("limit") or 200), 500))
    except ValueError:
        limit = 200
    show = q.get("show") if q.get("show") in ("updates", "missing", "unidentified") else None
    result = await asyncio.to_thread(LI.list_files, q.get("folder") or None, q.get("q") or None,
                                     q.get("cursor") or None, limit, show)
    return web.json_response(result)


@prompt_server.routes.post("/civicomfy/library/lookup")
async def route_library_lookup(request):
    data = await _json(request)
    sha256s = data.get("sha256s") if isinstance(data.get("sha256s"), list) else []
    version_ids = data.get("version_ids") if isinstance(data.get("version_ids"), list) else []
    files = data.get("files") if isinstance(data.get("files"), list) else []
    if len(sha256s) + len(version_ids) + len(files) > 5000:
        return json_error(400, "Ask about at most 5,000 items at once.", code="too_many")

    def work():
        by_hash = LI.lookup_hashes(sha256s)
        by_version = LI.lookup_versions(version_ids)
        out_hash = {}
        for h in sha256s:
            key = str(h).strip().lower()
            hit = by_hash.get(key)
            out_hash[str(h)] = {"installed": True, "path": hit["path"]} if hit else {"installed": False}
        out_version = {}
        for v in version_ids:
            try:
                hit = by_version.get(int(v))
            except (TypeError, ValueError):
                hit = None
            out_version[str(v)] = {"installed": True, "path": hit["path"]} if hit else {"installed": False}
        out_file = {}
        for f in files:
            if not isinstance(f, dict):
                continue
            folder, name = str(f.get("folder") or ""), str(f.get("filename") or "")
            hit = LI.find_by_filename(folder, name) if folder and name else None
            out_file[f"{folder}/{name}"] = {"installed": True, "path": hit["path"]} if hit else {"installed": False}
        return {"by_hash": out_hash, "by_version": out_version, "by_file": out_file, "scanned": LI.has_scanned()}

    return web.json_response(await asyncio.to_thread(work))


# ----------------------------------------------------------------------------------------------------------------
# bookmarks
# ----------------------------------------------------------------------------------------------------------------
def _discover_mapper():
    """Session A's REST -> Discover item mapper, so Bookmarks and Discover share one card shape."""
    try:
        from .Discover import rest_to_item
        return rest_to_item
    except Exception:
        return None


def _mark_installed(items):
    """Installed when any of the model's versions (``version_ids``) or the primary file's hash is in the library."""
    vids = [v for i in items for v in (i.get("version_ids") or [(i.get("version") or {}).get("id")]) if v]
    hashes = [i["file"]["sha256"] for i in items if (i.get("file") or {}).get("sha256")]
    by_v = LI.lookup_versions(vids)
    by_h = LI.lookup_hashes(hashes)
    for i in items:
        own = [v for v in (i.get("version_ids") or [(i.get("version") or {}).get("id")]) if v]
        sha = (i.get("file") or {}).get("sha256")
        hit = next((by_v[int(v)] for v in own if int(v) in by_v), None)
        hit = hit or (by_h.get(sha) if sha else None)
        i["installed"] = bool(hit)
        i["installed_path"] = hit["path"] if hit else None
    return items


@prompt_server.routes.get("/civicomfy/library/bookmarks")
async def route_bookmarks(request):
    key = K.get_civitai_key(request)
    if not key:
        return json_error(401, "Bookmarks need your Civitai API key.", code="no_key",
                          fix="Add your key in Civicomfy → Accounts.")
    try:
        limit = int(request.query.get("limit") or 24)
    except ValueError:
        limit = 24

    def work():
        res = A.list_bookmarks(key, request.query.get("cursor") or None, limit, _host(request), request,
                               mapper=_discover_mapper())
        _mark_installed(res["items"])
        return res

    try:
        return web.json_response(await asyncio.to_thread(work))
    except A.AccountError as e:
        return _account_error(e)


# ----------------------------------------------------------------------------------------------------------------
# vault
# ----------------------------------------------------------------------------------------------------------------
@prompt_server.routes.get("/civicomfy/vault/items")
async def route_vault_items(request):
    key = K.get_civitai_key(request)
    if not key:
        return json_error(401, "Vault needs your Civitai API key.", code="no_key",
                          fix="Add your key in Civicomfy → Accounts.")
    try:
        page = int(request.query.get("cursor") or 1)
    except ValueError:
        page = 1

    def work():
        info = A.vault_get(key, request)
        if not info.get("member"):
            return {"member": False, "items": [], "next_cursor": None, "total": 0, "used_kb": None, "total_kb": None}
        res = A.vault_items(key, page, 60, request.query.get("q") or None, _host(request), request)
        by_v = LI.lookup_versions([i["version_id"] for i in res["items"] if i.get("version_id")])
        for i in res["items"]:
            hit = by_v.get(int(i["version_id"])) if i.get("version_id") else None
            i["installed"] = bool(hit)
            i["installed_path"] = hit["path"] if hit else None
        return {"member": True, **res, "used_kb": info.get("used_kb"), "total_kb": info.get("total_kb")}

    try:
        return web.json_response(await asyncio.to_thread(work))
    except A.AccountError as e:
        return _account_error(e)


@prompt_server.routes.post("/civicomfy/vault/check")
async def route_vault_check(request):
    key = K.get_civitai_key(request)
    data = await _json(request)
    ids = data.get("version_ids") if isinstance(data.get("version_ids"), list) else []
    if not key:
        return web.json_response({"in_vault": {}})
    try:
        res = await asyncio.to_thread(A.vault_check, key, ids, request)
    except A.AccountError as e:
        return _account_error(e)
    return web.json_response({"in_vault": {str(k): v for k, v in res.items()}})


@prompt_server.routes.post("/civicomfy/vault/toggle")
async def route_vault_toggle(request):
    key = K.get_civitai_key(request)
    if not key:
        return json_error(401, "Vault needs your Civitai API key.", code="no_key",
                          fix="Add your key in Civicomfy → Accounts.")
    try:
        K.require_writes_allowed(request)
    except K.SpendRefused as e:
        return web.json_response(e.to_dict(), status=403)
    data = await _json(request)
    try:
        vid = int(data.get("version_id"))
    except (TypeError, ValueError):
        return json_error(400, "version_id is required.", code="invalid_value")
    try:
        return web.json_response(await asyncio.to_thread(A.vault_toggle, key, vid, request))
    except A.AccountError as e:
        return _account_error(e)


def _queue_vault_download(request, key: str, item_id: int, folder_override, host: str) -> dict:
    """SYNC. Queue a vault item through the regular downloader: the normal Civitai file when the version is still
    on Civitai, else Civitai's vault copy."""
    from ...api.civitai import CivitaiAPI
    from ...downloader.manager import manager as download_manager
    from ...utils.helpers import PathValidationError, resolve_download_target, resolve_model_type_folder, \
        sanitize_filename
    from ..utils import CivitaiLookupError, resolve_civitai_model
    from ._download_common import ItemError, build_civitai_download, prepare_output_dir, queue_download_info

    item = A.vault_item(key, item_id, request)
    if not item:
        raise A.AccountError(404, "That item isn't in your Vault any more.", "not_found")
    if item.get("status") != "Stored":
        raise A.AccountError(409, "Civitai is still copying this item into your Vault. Try again in a few minutes.",
                             "vault_pending")
    vid = item.get("modelVersionId")
    have = LI.lookup_versions([vid]) if vid else {}
    if vid and have.get(int(vid)):
        return {"ok": False, "status": 409, "code": "installed", "error": "Already in your library.",
                "path": have[int(vid)]["path"]}
    folder = folder_override or resolve_model_type_folder(item.get("type")) or "checkpoints"
    files = [f for f in item.get("files") or [] if isinstance(f, dict)]
    file0 = files[0] if files else {}

    try:
        api = CivitaiAPI(key, host)
        resolved = resolve_civitai_model(api, None, vid, file0.get("id"))
        built = build_civitai_download(resolved, folder=folder, api_key=key, civitai_host=host,
                                       req_version_id=vid)
        source = "civitai"
    except (CivitaiLookupError, ItemError) as e:
        status = getattr(e, "status", 500)
        if status not in (404, 410):
            raise A.AccountError(status if 400 <= status < 600 else 502, getattr(e, "message", str(e)), "download")
        name = sanitize_filename(file0.get("displayName") or f"vault_{item_id}.safetensors")
        try:
            target = resolve_download_target(folder, name)
        except PathValidationError as pe:
            raise A.AccountError(400, f"Can't save it there: {pe}", "invalid_location")
        built = {"info": {
            "url": A.vault_download_url(item_id, file0.get("id")), "output_path": target["output_path"],
            "num_connections": 1, "known_size": int((file0.get("sizeKB") or 0) * 1024) or None,
            "api_key": key, "civitai_host": host, "filename": name, "model_name": item.get("modelName"),
            "version_name": item.get("versionName"), "thumbnail": item.get("coverImageUrl"),
            "model_type": target["folder"], "civitai_model_id": item.get("modelId"), "civitai_version_id": vid,
            "civitai_file_id": file0.get("id"),
        }, "target": target}
        source = "vault"
    try:
        prepare_output_dir(built["target"])
    except ItemError as e:
        raise A.AccountError(e.status, e.message, "invalid_location")
    res = queue_download_info(download_manager, built["info"])
    if not res.get("ok"):
        return {"ok": False, "status": res.get("status", 409), "code": "queue", "error": res.get("error"),
                "existing_download_id": res.get("existing_download_id")}
    return {"ok": True, "download_id": res["download_id"], "source": source, "folder": built["target"]["folder"],
            "filename": os.path.basename(built["target"]["output_path"])}


@prompt_server.routes.post("/civicomfy/vault/download")
async def route_vault_download(request):
    key = K.get_civitai_key(request)
    if not key:
        return json_error(401, "Vault downloads need your Civitai API key.", code="no_key",
                          fix="Add your key in Civicomfy → Accounts.")
    data = await _json(request)
    try:
        item_id = int(data.get("item_id"))
    except (TypeError, ValueError):
        return json_error(400, "item_id is required.", code="invalid_value")
    folder = data.get("folder") if isinstance(data.get("folder"), str) and data.get("folder").strip() else None
    try:
        res = await asyncio.to_thread(_queue_vault_download, request, key, item_id, folder, _host(request, data))
    except A.AccountError as e:
        return _account_error(e)
    except Exception:
        logger.exception("[Civicomfy] Vault download failed")
        return json_error(500, "Couldn't queue the Vault download.")
    if not res.get("ok"):
        status = res.pop("status", 409)
        return web.json_response(res, status=status)
    return web.json_response(res)
