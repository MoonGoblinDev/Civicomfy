# ================================================
# File: server/routes/DownloadFiles.py
# ================================================
"""POST /civicomfy/download_files: queue several files at once (a Civitai version's extra files,
Hugging Face files, catalog companions). Every item is resolved server-side; raw URLs are never accepted."""
import asyncio
import logging
import os
import re
import urllib.parse
import uuid
from typing import Any, Dict, List, Optional

from aiohttp import web

import server  # ComfyUI server instance
from ..utils import (
    bind_request,
    CivitaiLookupError,
    get_request_json,
    resolve_civitai_api_key,
    resolve_civitai_host,
    resolve_civitai_model,
)
from ...downloader.manager import manager as download_manager
from ...api.civitai import CivitaiAPI
from ...config import ALLOWED_MODEL_EXTENSIONS, DEFAULT_CONNECTIONS, MAX_FILES_PER_REQUEST
from ...utils.helpers import (
    PathValidationError,
    find_installed,
    get_model_folders,
    resolve_download_target,
    resolve_model_type_folder,
    suggest_folder_for_path,
)
from ._download_common import (
    ItemError,
    as_bool,
    build_civitai_download,
    build_filename,
    clamp_connections,
    optional_int,
    prepare_output_dir,
    queue_download_info,
    valid_sha256,
)

try:  # agent H: Hugging Face client
    from ...api import huggingface as hf_api
except Exception:  # pragma: no cover - module missing or broken
    hf_api = None

try:  # agent H: token resolution (payload -> env -> huggingface-cli token file)
    from ..utils import resolve_hf_token
except Exception:  # pragma: no cover
    def resolve_hf_token(payload=None):
        if isinstance(payload, dict) and isinstance(payload.get("hf_token"), str) and payload["hf_token"].strip():
            return payload["hf_token"].strip()
        for env in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
            v = os.environ.get(env, "").strip()
            if v:
                return v
        return None

try:  # agent K: companion catalog
    from ...companions import catalog as companion_catalog
except Exception:  # pragma: no cover
    companion_catalog = None

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance

_RESOLVE_CONCURRENCY = 4

# Hugging Face model repo ids: "owner/name" (letters, digits, - _ .; no leading/trailing separators, no "..").
_HF_REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,94}[A-Za-z0-9])?/[A-Za-z0-9](?:[A-Za-z0-9._-]{0,94}[A-Za-z0-9])?$")
_HF_REV_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")


def _err(status: int, error: str, details=None):
    return web.json_response({"error": error, "details": details if details is not None else error,
                              "status_code": status}, status=status)


# ---------------------------------------------------------------------------
# Hugging Face validation
# ---------------------------------------------------------------------------
def validate_hf_ref(repo: Any, revision: Any, path: Any) -> Dict[str, str]:
    """Validate an HF (repo, revision, path) triple. Raises ItemError(400). Returns cleaned values."""
    if not isinstance(repo, str) or not _HF_REPO_RE.match(repo.strip()) or ".." in repo:
        raise ItemError(400, "Invalid Hugging Face repo", "Expected 'owner/name'.")
    repo = repo.strip()
    if repo.split("/", 1)[0].lower() in ("datasets", "spaces"):
        raise ItemError(400, "Only Hugging Face model repos are supported")
    revision = (revision.strip() if isinstance(revision, str) else "") or "main"
    if not _HF_REV_RE.match(revision) or ".." in revision or "//" in revision:
        raise ItemError(400, "Invalid Hugging Face revision")
    if not isinstance(path, str) or not path.strip():
        raise ItemError(400, "Missing 'path' (file inside the repo)")
    p = path.strip()
    if "\\" in p or "\x00" in p or p.startswith("/") or "://" in p or "?" in p or "#" in p:
        raise ItemError(400, "Invalid file path in repo")
    parts = p.split("/")
    if any(part in ("", ".", "..") for part in parts) or len(parts) > 32 or len(p) > 1024:
        raise ItemError(400, "Invalid file path in repo")
    if any(ord(c) < 32 for c in p):
        raise ItemError(400, "Invalid file path in repo")
    # Agent H's validators too, when available (both rule sets must pass).
    if hf_api is not None:
        try:
            if hasattr(hf_api, "is_valid_repo_id") and not hf_api.is_valid_repo_id(repo):
                raise ItemError(400, "Invalid Hugging Face repo", "Expected 'owner/name'.")
            if hasattr(hf_api, "is_valid_revision") and not hf_api.is_valid_revision(revision):
                raise ItemError(400, "Invalid Hugging Face revision")
            if hasattr(hf_api, "clean_repo_path") and hf_api.clean_repo_path(p) != p:
                raise ItemError(400, "Invalid file path in repo")
        except ItemError:
            raise
        except Exception:
            pass
    return {"repo": repo, "revision": revision, "path": p}


def hf_resolve_url(repo: str, revision: str, path: str) -> str:
    fn = getattr(hf_api, "hf_resolve_url", None) if hf_api else None
    if callable(fn):
        return fn(repo, revision, path)
    return (f"https://huggingface.co/{repo}/resolve/{urllib.parse.quote(revision, safe='')}/"
            f"{urllib.parse.quote(path, safe='/')}")


def _hf_error(exc: Exception) -> ItemError:
    status = getattr(exc, "status", None)
    status = status if isinstance(status, int) and 400 <= status <= 599 else 502
    message = getattr(exc, "message", None) or str(exc) or "Hugging Face error"
    retry_after = getattr(exc, "retry_after", None)
    return ItemError(status, message, getattr(exc, "details", None) or message,
                     retry_after=retry_after if isinstance(retry_after, int) else None)


def _hf_file_info(hf_token: Optional[str], repo: str, revision: str, path: str) -> Dict[str, Any]:
    """SYNC. HuggingFaceAPI.file_info (HEAD on the resolve URL). Raises ItemError."""
    if hf_api is None or not hasattr(hf_api, "HuggingFaceAPI"):
        raise ItemError(503, "Hugging Face support is not available",
                        "api/huggingface.py could not be loaded; check the ComfyUI log.")
    try:
        return hf_api.HuggingFaceAPI(hf_token).file_info(repo, revision, path) or {}
    except Exception as exc:  # HFError and network errors
        if exc.__class__.__name__ != "HFError":
            logger.info("[Civicomfy] HF file_info failed for %s/%s: %s", repo, path, exc.__class__.__name__)
        raise _hf_error(exc)


# ---------------------------------------------------------------------------
# Per-request context (caches lookups shared by several items)
# ---------------------------------------------------------------------------
class _Ctx:
    def __init__(self, data: Dict[str, Any]):
        group = data.get("group")
        self.group = group.strip()[:120] if isinstance(group, str) and group.strip() else None
        self.api_key = resolve_civitai_api_key(data)
        self.civitai_host = resolve_civitai_host(data)
        self.hf_token = resolve_hf_token(data)
        self.num_connections = clamp_connections(data.get("num_connections", DEFAULT_CONNECTIONS))
        self.force = as_bool(data.get("force_redownload", False))
        self.api = CivitaiAPI(self.api_key, host=self.civitai_host)
        self.sem = asyncio.Semaphore(_RESOLVE_CONCURRENCY)
        self.versions: Dict[int, asyncio.Future] = {}
        self.hf_infos: Dict[tuple, asyncio.Future] = {}
        self.folders = get_model_folders()

    async def civitai_version(self, version_id: int) -> Dict[str, Any]:
        fut = self.versions.get(version_id)
        if fut is None:
            async def _run():
                async with self.sem:
                    return await asyncio.to_thread(resolve_civitai_model, self.api, None, version_id, None, None)
            fut = asyncio.ensure_future(_run())
            self.versions[version_id] = fut
        return await asyncio.shield(fut)

    async def hf_info(self, repo: str, revision: str, path: str) -> Dict[str, Any]:
        key = (repo, revision, path)
        fut = self.hf_infos.get(key)
        if fut is None:
            async def _run():
                async with self.sem:
                    return await asyncio.to_thread(_hf_file_info, self.hf_token, repo, revision, path)
            fut = asyncio.ensure_future(_run())
            self.hf_infos[key] = fut
        return await asyncio.shield(fut)


def _item_folder(item: Dict[str, Any], fallback: Optional[str]) -> str:
    raw = item.get("folder")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if fallback:
            raw = fallback
        else:
            raise ItemError(400, "Missing 'folder'", "Choose the ComfyUI folder for this file.")
    folder = resolve_model_type_folder(raw) if isinstance(raw, str) else None
    if not folder:
        raise ItemError(400, "Invalid download location", f"Unknown or disallowed folder: {str(raw)[:80]!r}")
    return folder


def _custom_filename(item: Dict[str, Any]) -> str:
    v = item.get("filename")
    return v.strip() if isinstance(v, str) else ""


# ---------------------------------------------------------------------------
# Item resolution -> plan {"info", "target", "filename", "size_bytes"}
# ---------------------------------------------------------------------------
async def _plan_civitai(ctx: _Ctx, item: Dict[str, Any], *, version_id: Any, file_id: Any,
                        folder_fallback: Optional[str] = None, filename: str = "",
                        expected_sha256: Optional[str] = None, extra: Optional[Dict[str, Any]] = None):
    vid = optional_int(version_id, "model_version_id")
    fid = optional_int(file_id, "file_id")
    if not vid:
        raise ItemError(400, "Missing 'model_version_id'")
    try:
        resolved = await ctx.civitai_version(vid)
    except CivitaiLookupError as e:
        raise ItemError(e.status, e.message, e.details, retry_after=getattr(e, "retry_after", None))

    files = [f for f in (resolved.get("version_info") or {}).get("files") or [] if isinstance(f, dict)]
    if fid:
        chosen = next((f for f in files if optional_int_safe(f.get("id")) == fid), None)
        if chosen is None:
            raise ItemError(404, "File not found", f"File {fid} is not part of version {vid}.")
    else:
        chosen = resolved.get("primary_file") or {}

    base_model = (resolved.get("version_info") or {}).get("baseModel")
    fallback = folder_fallback or suggest_folder_for_path(str(chosen.get("name") or ""), chosen.get("type"),
                                                          base_model, known_folders=ctx.folders)
    folder = _item_folder(item, fallback)
    built = build_civitai_download(
        resolved, folder=folder, primary_file=chosen,
        model_url_or_id=str(resolved.get("target_model_id") or ""), req_version_id=vid,
        custom_filename=filename or _custom_filename(item), subdir=item.get("subdir"), save_root=None,
        num_connections=ctx.num_connections, force_redownload=ctx.force,
        api_key=ctx.api_key, civitai_host=ctx.civitai_host)
    info = built["info"]
    info["source"] = "civitai"
    if expected_sha256 and not info.get("expected_sha256"):
        info["expected_sha256"] = expected_sha256
    if extra:
        info.update(extra)
    return {"info": info, "target": built["target"], "filename": built["filename"],
            "size_bytes": built["size_bytes"]}


def optional_int_safe(value) -> Optional[int]:
    try:
        return optional_int(value, "id")
    except ItemError:
        return None


async def _plan_hf(ctx: _Ctx, item: Dict[str, Any], *, repo: Any, revision: Any, path: Any,
                   folder_fallback: Optional[str] = None, filename: str = "",
                   known_size: Optional[int] = None, expected_sha256: Optional[str] = None,
                   extra: Optional[Dict[str, Any]] = None):
    ref = validate_hf_ref(repo, revision, path)
    basename = ref["path"].rsplit("/", 1)[-1]
    fallback = folder_fallback or suggest_folder_for_path(ref["path"], known_folders=ctx.folders)
    folder = _item_folder(item, fallback)
    try:
        final_filename = build_filename(basename, filename or _custom_filename(item),
                                        os.path.splitext(basename)[1].lower() or ".safetensors")
        ext = os.path.splitext(final_filename)[1].lower()
        if ext not in ALLOWED_MODEL_EXTENSIONS or os.path.splitext(basename)[1].lower() not in ALLOWED_MODEL_EXTENSIONS:
            raise PathValidationError(f"File extension '{os.path.splitext(basename)[1] or '(none)'}' is not allowed. "
                                      f"Allowed: {', '.join(sorted(ALLOWED_MODEL_EXTENSIONS))}")
        target = resolve_download_target(folder, final_filename, subdir=item.get("subdir"))
    except PathValidationError as e:
        raise ItemError(400, "Invalid download location", str(e))
    except ItemError as e:
        raise ItemError(400, "Invalid download location", e.message)

    size = known_size if isinstance(known_size, int) and known_size > 0 else None
    sha = valid_sha256(expected_sha256)
    url = None
    if size is None or sha is None:
        meta = await ctx.hf_info(ref["repo"], ref["revision"], ref["path"])
        size = size or (meta.get("size") if isinstance(meta.get("size"), int) and meta.get("size") > 0 else None)
        sha = sha or valid_sha256(meta.get("sha256"))
        # Only ever accept a huggingface.co resolve URL from the client library (never a CDN URL).
        mu = meta.get("url")
        if isinstance(mu, str) and mu.startswith("https://huggingface.co/") and "/resolve/" in mu:
            url = mu
        # Comfy-Org repos were renamed; file_info follows the 307 and reports the current name.
        new_repo = meta.get("repo")
        if isinstance(new_repo, str) and new_repo != ref["repo"] and _HF_REPO_RE.match(new_repo):
            ref = dict(ref, repo=new_repo)
    url = url or hf_resolve_url(ref["repo"], ref["revision"], ref["path"])

    info = {
        "url": url,
        "output_path": target["output_path"],
        "num_connections": ctx.num_connections,
        "known_size": size,
        "expected_sha256": sha,
        "force_redownload": ctx.force,
        "source": "huggingface",
        "hf_repo": ref["repo"],
        "hf_revision": ref["revision"],
        "hf_path": ref["path"],
        "hf_token": ctx.hf_token,  # memory only; the manager must not persist or log it
        "filename": final_filename,
        "model_name": ref["repo"],
        "version_name": ref["revision"],
        "thumbnail": None,
        "thumbnail_nsfw_level": None,
        "model_type": target["folder"],
        "file_format": "SafeTensor" if final_filename.lower().endswith((".safetensors", ".sft"))
                       else (os.path.splitext(final_filename)[1].lstrip(".").upper() or None),
        "file_precision": None,
        "file_model_size": None,
        "custom_filename": filename or _custom_filename(item),
    }
    if extra:
        info.update(extra)
    return {"info": info, "target": target, "filename": final_filename, "size_bytes": size or 0}


async def _plan_catalog(ctx: _Ctx, item: Dict[str, Any]):
    variant_id = item.get("variant_id")
    if not isinstance(variant_id, str) or not variant_id.strip() or len(variant_id) > 200:
        raise ItemError(400, "Missing 'variant_id'")
    if companion_catalog is None or not hasattr(companion_catalog, "get_variant"):
        raise ItemError(503, "The companion catalog is not available")
    try:
        variant = companion_catalog.get_variant(variant_id.strip())
    except Exception:
        logger.exception("[Civicomfy] catalog.get_variant failed")
        variant = None
    if not isinstance(variant, dict):
        raise ItemError(404, "Unknown catalog variant", f"No catalog entry {variant_id[:100]!r}.")
    source = variant.get("source") if isinstance(variant.get("source"), dict) else {}
    filename = variant.get("filename") if isinstance(variant.get("filename"), str) else ""
    custom = _custom_filename(item)
    if custom and filename:
        # A workflow may load the same file under another name (realesrganX4plusAnime_v1.pt). Keep the format:
        # .pt / .pth / .ckpt / .bin are all PyTorch pickles; anything else must keep its extension.
        pickles = {".pt", ".pth", ".ckpt", ".bin"}
        old_ext, new_ext = os.path.splitext(filename)[1].lower(), os.path.splitext(custom)[1].lower()
        if new_ext == old_ext or {old_ext, new_ext} <= pickles:
            filename = custom
    folder = variant.get("folder") if isinstance(variant.get("folder"), str) else None
    extra = {"catalog_variant_id": variant_id.strip()}
    if variant.get("key"):
        extra["catalog_component"] = variant.get("key")
    stype = str(source.get("type") or "").lower()
    if stype in ("hf", "huggingface"):
        size = variant.get("size") if isinstance(variant.get("size"), int) else None
        return await _plan_hf(ctx, item, repo=source.get("repo"), revision=source.get("revision") or "main",
                              path=source.get("path"), folder_fallback=folder, filename=filename,
                              known_size=size, expected_sha256=variant.get("sha256"), extra=extra)
    if stype == "civitai":
        return await _plan_civitai(ctx, item, version_id=source.get("version_id"), file_id=source.get("file_id"),
                                   folder_fallback=folder, filename=filename,
                                   expected_sha256=valid_sha256(variant.get("sha256")), extra=extra)
    raise ItemError(500, "Catalog entry has no usable source", f"Variant {variant_id[:100]!r}")


_FORBIDDEN_ITEM_KEYS = ("url", "download_url", "downloadUrl", "output_path", "save_root")


async def _plan_item(ctx: _Ctx, item: Any):
    if not isinstance(item, dict):
        raise ItemError(400, "Invalid item", "Each item must be a JSON object.")
    for key in _FORBIDDEN_ITEM_KEYS:
        if key in item:
            raise ItemError(400, f"'{key}' is not accepted",
                            "Items are resolved on the server; send a Civitai file, a Hugging Face path or a "
                            "catalog variant instead.")
    source = str(item.get("source") or "").strip().lower()
    if source == "civitai":
        return await _plan_civitai(ctx, item, version_id=item.get("model_version_id"), file_id=item.get("file_id"))
    if source in ("hf", "huggingface"):
        return await _plan_hf(ctx, item, repo=item.get("repo"), revision=item.get("revision"), path=item.get("path"))
    if source == "catalog":
        return await _plan_catalog(ctx, item)
    raise ItemError(400, "Unknown 'source'", "Use 'civitai', 'hf' or 'catalog'.")


def _item_label(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    for key in ("filename", "path", "variant_id"):
        v = item.get(key)
        if isinstance(v, str) and v.strip():
            return os.path.basename(v.strip())[:200]
    return ""


def _target_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _finish(ctx: _Ctx, index: int, plan: Dict[str, Any], seen: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Existing-file check, mkdir and queue for one resolved item (sequential, after de-duplication)."""
    target = plan["target"]
    filename = plan["filename"]
    output_path = target["output_path"]
    key = _target_key(output_path)
    if key in seen:
        first = dict(seen[key])
        first["index"] = index
        first["duplicate_of"] = seen[key]["index"]
        return first

    if not ctx.force:
        installed = output_path if os.path.isfile(output_path) else find_installed(target["folder"], filename)
        if installed:
            res = {"index": index, "status": "exists", "filename": filename, "path": installed}
            if installed == output_path and plan.get("size_bytes"):
                local = os.path.getsize(installed)
                if abs(local - plan["size_bytes"]) > 1024:
                    res["size_mismatch"] = True
                    res["local_size"] = local
            seen[key] = res
            return res

    prepare_output_dir(target)
    info = dict(plan["info"])
    if ctx.group:
        info["group"] = ctx.group
    queued = queue_download_info(download_manager, info)
    if queued["ok"]:
        res = {"index": index, "status": "queued", "download_id": queued["download_id"],
               "filename": filename, "path": output_path}
    elif queued.get("existing_download_id"):
        if ctx.group and hasattr(download_manager, "add_to_group"):
            download_manager.add_to_group(ctx.group, queued["existing_download_id"])
        res = {"index": index, "status": "queued", "download_id": queued["existing_download_id"],
               "filename": filename, "path": output_path, "already_queued": True}
    else:
        raise ItemError(queued["status"], queued["error"], queued.get("details"))
    seen[key] = res
    return res


async def queue_download_items(items: List[Any], *, group: Optional[str] = None,
                              num_connections: Optional[int] = None, force_redownload: bool = False,
                              civitai_host: Optional[str] = None, request=None) -> Dict[str, Any]:
    """Resolve and queue download items ({"source": "civitai", "model_version_id", "file_id"?, "folder"?} |
    {"source": "hf", "repo", "revision", "path", "folder"?} | {"source": "catalog", "variant_id"}) under one group.

    For Python callers (session C's Create runner). Returns {"group", "results": [per item: {index, status:
    "queued" | "exists" | "error", download_id?, filename, path?, error?, details?, status_code?}]}.
    Wait on the group with manager.group_status(group) / manager.on_group_done(group, fn). Items that already
    exist on disk are "exists" and are not part of the group."""
    if request is not None:
        bind_request(request)
    group = group or f"grp_{uuid.uuid4().hex[:12]}"
    data: Dict[str, Any] = {"group": group, "force_redownload": force_redownload}
    if num_connections:
        data["num_connections"] = num_connections
    if civitai_host:
        data["civitai_host"] = civitai_host
    ctx = _Ctx(data)
    results = await _queue_all(ctx, list(items or []))
    if hasattr(download_manager, "_check_groups_by_name"):
        download_manager._check_groups_by_name([group])
    return {"group": group, "results": results}


async def _queue_all(ctx: "_Ctx", items: List[Any]) -> List[Dict[str, Any]]:
    plans = await asyncio.gather(*(_plan_item(ctx, it) for it in items), return_exceptions=True)
    results: List[Dict[str, Any]] = []
    seen: Dict[str, Dict[str, Any]] = {}
    for index, (item, plan) in enumerate(zip(items, plans)):
        try:
            if isinstance(plan, BaseException):
                raise plan
            results.append(_finish(ctx, index, plan, seen))
        except ItemError as e:
            res = {"index": index, "status": "error",
                   "filename": plan.get("filename") if isinstance(plan, dict) else _item_label(item),
                   "error": e.message, "details": e.details, "status_code": e.status}
            if getattr(e, "retry_after", None) is not None:
                res["retry_after"] = e.retry_after
            results.append(res)
        except Exception as e:
            logger.error("[Civicomfy] download_files item %d failed: %s", index, e.__class__.__name__,
                         exc_info=not isinstance(e, (ItemError,)))
            results.append({"index": index, "status": "error", "filename": _item_label(item),
                            "error": "Internal error", "details": str(e)[:300], "status_code": 500})
    return results


@prompt_server.routes.post("/civicomfy/download_files")
async def route_download_files(request):
    bind_request(request)
    """Queue several files. Body: {"items": [...], "group"?, "civitai_host"?, "num_connections"?,
    "force_redownload"?}. Returns {"results": [per-item result], "group"} (HTTP 200 even when some items fail;
    each failing item carries error/status_code). Keys come from the server (Accounts), not the body."""
    try:
        try:
            data = await get_request_json(request)
        except web.HTTPException as http_err:
            return _err(http_err.status, http_err.reason or "Invalid request")
        if not isinstance(data, dict):
            return _err(400, "Invalid request body", "Expected a JSON object")
        items = data.get("items")
        if not isinstance(items, list) or not items:
            return _err(400, "Missing 'items'", "Send a non-empty list of files to download.")
        if len(items) > MAX_FILES_PER_REQUEST:
            return _err(400, "Too many files", f"At most {MAX_FILES_PER_REQUEST} files per request.")

        ctx = _Ctx(data)
        logger.info("[Civicomfy] Multi-file download request: %d item(s)", len(items))
        results = await _queue_all(ctx, items)
        counts = {s: sum(1 for r in results if r["status"] == s) for s in ("queued", "exists", "error")}
        logger.info("[Civicomfy] Multi-file download: %(queued)d queued, %(exists)d already present, "
                    "%(error)d failed", counts)
        return web.json_response({"results": results, "group": ctx.group})
    except Exception as e:
        logger.exception("[Civicomfy] Unhandled error in /civicomfy/download_files")
        return _err(500, "Internal Server Error", f"An unexpected error occurred: {e}")
