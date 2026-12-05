# ================================================
# File: server/routes/HuggingFace.py
# ================================================
"""Hugging Face routes: search, browse a repo's files, inspect one file.

All POST JSON. Errors: {"error", "details", "status_code"} (+ "retry_after" on 429).
Every network call runs in a worker thread (asyncio.to_thread).
"""
import asyncio
import logging
import os
import re
from typing import Any, Dict, Optional

from aiohttp import web
from markdown_it import MarkdownIt

import server  # ComfyUI server instance
from ..utils import bind_request, get_request_json, http_error_response, json_error, resolve_hf_token
from ...api.huggingface import (
    DEFAULT_SORT,
    SEARCH_MAX_LIMIT,
    SEARCH_MAX_PAGE,
    SORT_MAP,
    HFError,
    HuggingFaceAPI,
    clean_repo_path,
    is_valid_repo_id,
    is_valid_revision,
    parse_hf_url,
)
from ... import config

log = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance

try:  # agent D provides it; the browser still works without suggestions.
    from ...utils.helpers import suggest_folder_for_path as _suggest_folder  # type: ignore
except Exception:  # pragma: no cover
    _suggest_folder = None

_ALLOWED_EXTENSIONS = frozenset(e.lower() for e in getattr(config, "ALLOWED_MODEL_EXTENSIONS", ()))
_MODEL_CARD = MarkdownIt("commonmark", {"html": False}).enable("table")
_FRONT_MATTER = re.compile(r"\A---[ \t]*\r?\n.*?^---[ \t]*(?:\r?\n|\Z)", re.DOTALL | re.MULTILINE)


def suggest_folder(path: str) -> Optional[str]:
    if _suggest_folder is None:
        return None
    try:
        return _suggest_folder(path)
    except Exception as e:
        log.debug("suggest_folder_for_path failed for %s: %s", path, e)
        return None


def is_allowed_file(path: str) -> bool:
    return os.path.splitext(path or "")[1].lower() in _ALLOWED_EXTENSIONS


def _hf_error_response(e: HFError) -> web.Response:
    extra = {"retry_after": e.retry_after} if e.status == 429 and e.retry_after is not None else {}
    return json_error(e.status, e.message, e.details, **extra)


def _str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _target_from_payload(data: Dict[str, Any]) -> Dict[str, Any]:
    """{repo, revision, path, kind} from `url` or `repo` (+ optional revision/path). Raises HFError 400."""
    url = _str(data.get("url"))
    repo = _str(data.get("repo"))
    parsed = None
    if url:
        parsed = parse_hf_url(url)
        if not parsed:
            raise HFError(400, "Not a Hugging Face model link. Paste a link like "
                               "https://huggingface.co/owner/repo (datasets and spaces are not supported).")
    elif repo:
        parsed = parse_hf_url(repo)  # also accepts "owner/repo/path/file.safetensors"
        if not parsed:
            raise HFError(400, "Invalid Hugging Face repo id (expected 'owner/name').")
    else:
        raise HFError(400, "Missing 'repo' or 'url'.")

    revision = _str(data.get("revision"))
    if revision:
        if not is_valid_revision(revision):
            raise HFError(400, "Invalid revision.")
        parsed["revision"] = revision
    raw_path = data.get("path")
    if isinstance(raw_path, str) and raw_path.strip():
        path = clean_repo_path(raw_path)
        if not path:
            raise HFError(400, "Invalid file path.")
        parsed["path"] = path
        parsed["kind"] = "file"
    if not is_valid_repo_id(parsed["repo"]):
        raise HFError(400, "Invalid Hugging Face repo id (expected 'owner/name').")
    return parsed


@prompt_server.routes.post("/civicomfy/hf/search")
async def route_hf_search(request):
    bind_request(request)
    """{query, sort: downloads|likes|trending|updated, limit, page, pipeline_tag?, library?, hf_token?}
    -> {"items": [...], "metadata": {"currentPage", "pageSize", "hasMore"}}"""
    try:
        data = await get_request_json(request)
        if not isinstance(data, dict):
            return json_error(400, "Request body must be a JSON object")
        query = data.get("query") or ""
        if not isinstance(query, str):
            return json_error(400, "'query' must be a string")
        try:
            limit = max(1, min(SEARCH_MAX_LIMIT, int(data.get("limit", 20))))
            page = max(1, min(SEARCH_MAX_PAGE, int(data.get("page", 1))))
        except (TypeError, ValueError):
            return json_error(400, "'limit' and 'page' must be integers")
        sort = data.get("sort") if data.get("sort") in SORT_MAP else DEFAULT_SORT
        pipeline_tag = data.get("pipeline_tag") if isinstance(data.get("pipeline_tag"), str) else None
        library = data.get("library") if isinstance(data.get("library"), str) else None

        api = HuggingFaceAPI(token=resolve_hf_token(data))
        result = await asyncio.to_thread(api.search_models, query.strip()[:200], sort, limit, page,
                                         pipeline_tag, library)
        return web.json_response(result)
    except HFError as e:
        return _hf_error_response(e)
    except web.HTTPException as e:
        return http_error_response(e)
    except Exception as e:
        log.exception("Hugging Face search failed")
        return json_error(500, "Internal Server Error", str(e))


def _repo_listing(api: HuggingFaceAPI, target: Dict[str, Any], path_prefix: Optional[str]) -> Dict[str, Any]:
    info = api.get_repo(target["repo"], target["revision"])
    repo = info["repo"]  # current name (renamed repos answer with a 307)
    files = api.list_files(repo, target["revision"], path_prefix)
    out_files = []
    for f in files:
        out_files.append({
            "path": f["path"],
            "filename": f["path"].rsplit("/", 1)[-1],
            "size": f["size"],
            "sha256": f["sha256"],
            "suggested_folder": suggest_folder(f["path"]),
            "allowed": is_allowed_file(f["path"]),
        })
    return {
        "repo": repo,
        "requested_repo": target["repo"],
        "revision": target["revision"],
        "url": info["url"],
        "gated": info["gated"],
        "private": info["private"],
        "downloads": info["downloads"],
        "likes": info["likes"],
        "last_modified": info["lastModified"],
        "pipeline_tag": info["pipeline_tag"],
        "library": info["library"],
        "tags": info["tags"],
        "card": info["card"],
        "path_prefix": path_prefix,
        "selected_path": target["path"] if target["kind"] == "file" else None,
        "files": out_files,
    }


@prompt_server.routes.post("/civicomfy/hf/repo")
async def route_hf_repo(request):
    bind_request(request)
    """{repo | url, revision?, path_prefix?, hf_token?} -> repo summary + every file (recursive)."""
    try:
        data = await get_request_json(request)
        if not isinstance(data, dict):
            return json_error(400, "Request body must be a JSON object")
        data = dict(data)
        data.pop("path", None)  # a file path makes no sense here; use path_prefix
        target = _target_from_payload(data)
        path_prefix = None
        raw_prefix = data.get("path_prefix")
        if isinstance(raw_prefix, str) and raw_prefix.strip():
            path_prefix = clean_repo_path(raw_prefix)
            if not path_prefix:
                return json_error(400, "Invalid 'path_prefix'.")
        elif target["kind"] == "folder":
            path_prefix = target["path"]
        api = HuggingFaceAPI(token=resolve_hf_token(data))
        result = await asyncio.to_thread(_repo_listing, api, target, path_prefix)
        return web.json_response(result)
    except HFError as e:
        return _hf_error_response(e)
    except web.HTTPException as e:
        return http_error_response(e)
    except Exception as e:
        log.exception("Hugging Face repo listing failed")
        return json_error(500, "Internal Server Error", str(e))


@prompt_server.routes.post("/civicomfy/hf/readme")
async def route_hf_readme(request):
    bind_request(request)
    try:
        data = await get_request_json(request)
        if not isinstance(data, dict):
            return json_error(400, "Request body must be a JSON object")
        target = _target_from_payload(data)
        api = HuggingFaceAPI(token=resolve_hf_token(data))
        readme, truncated = await asyncio.to_thread(api.get_readme, target["repo"], target["revision"])
        body = _FRONT_MATTER.sub("", readme, count=1).strip()
        return web.json_response({"html": _MODEL_CARD.render(body) if body else "", "truncated": truncated})
    except HFError as e:
        return _hf_error_response(e)
    except web.HTTPException as e:
        return http_error_response(e)
    except Exception:
        log.exception("Hugging Face model card failed")
        return json_error(500, "Couldn't load the Hugging Face model card.")


@prompt_server.routes.post("/civicomfy/hf/file")
async def route_hf_file(request):
    bind_request(request)
    """{url | (repo, revision, path), hf_token?} -> {repo, revision, path, filename, size, sha256, url,
    suggested_folder, allowed}"""
    try:
        data = await get_request_json(request)
        if not isinstance(data, dict):
            return json_error(400, "Request body must be a JSON object")
        target = _target_from_payload(data)
        if target["kind"] != "file" or not target["path"]:
            return json_error(400, "This link points to a repo or folder, not a file.",
                              "Use the file browser for repos and folders.", kind=target["kind"],
                              repo=target["repo"], revision=target["revision"], path=target["path"])
        api = HuggingFaceAPI(token=resolve_hf_token(data))
        info = await asyncio.to_thread(api.file_info, target["repo"], target["revision"], target["path"])
        info["suggested_folder"] = suggest_folder(info["path"])
        info["allowed"] = is_allowed_file(info["path"])
        return web.json_response(info)
    except HFError as e:
        return _hf_error_response(e)
    except web.HTTPException as e:
        return http_error_response(e)
    except Exception as e:
        log.exception("Hugging Face file lookup failed")
        return json_error(500, "Internal Server Error", str(e))


# ---------------------------------------------------------------------------
# The Hugging Face token lives on the server (2.0). The browser only sees whether one is set.
# ---------------------------------------------------------------------------
def _hf_settings_allowed(request) -> Optional[web.Response]:
    try:
        from ...api import civitai_key as K
        K.require_settings_change_allowed(request)
    except ImportError:
        return None
    except Exception as e:  # SpendRefused("remote_client")
        message = getattr(e, "message", None) or "Change this from the computer running ComfyUI."
        return json_error(403, message, code="remote_client")
    return None


@prompt_server.routes.get("/civicomfy/hf/token")
async def route_hf_token_status(request):
    from ..utils import hf_token_status
    return web.json_response(hf_token_status(request))


@prompt_server.routes.post("/civicomfy/hf/token")
async def route_hf_token_save(request):
    """Body: {token}. Saves it for this ComfyUI user (owner-only file). Also used once to migrate the 1.x setting."""
    from ..utils import hf_token_status, save_hf_token
    refused = _hf_settings_allowed(request)
    if refused is not None:
        return refused
    try:
        data = await get_request_json(request)
    except web.HTTPException as http_err:
        return http_error_response(http_err)
    token = data.get("token") if isinstance(data, dict) else None
    try:
        save_hf_token(request, token)
    except ValueError as e:
        return json_error(400, str(e), code="invalid_token", fix="Copy a read token from huggingface.co/settings/tokens.")
    return web.json_response(hf_token_status(request))


@prompt_server.routes.delete("/civicomfy/hf/token")
async def route_hf_token_delete(request):
    from ..utils import hf_token_status, save_hf_token
    refused = _hf_settings_allowed(request)
    if refused is not None:
        return refused
    try:
        save_hf_token(request, None)
    except ValueError as e:
        return json_error(400, str(e))
    return web.json_response(hf_token_status(request))
