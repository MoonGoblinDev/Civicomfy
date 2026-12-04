# ================================================
# File: server/routes/GetModelDirs.py
# ================================================
"""Folder browsing / creation routes. Every path is restricted to the allowed roots of a model folder
(see utils/helpers.py); user-supplied roots (create_root, global_root) are validated."""
import asyncio
import logging
import os

from aiohttp import web

import server  # ComfyUI server instance
from ...utils.helpers import (
    PathValidationError,
    ensure_contained,
    get_allowed_roots,
    get_default_root,
    get_global_default_root,
    is_forbidden_write_root,
    list_subdirs,
    load_custom_roots,
    match_allowed_root,
    resolve_model_type_folder,
    sanitize_filename,
    sanitize_subdir,
    save_custom_roots,
    set_global_default_root,
    validate_user_root,
    _is_safe_folder_name,
    _models_dir,
)

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance


def _error(status: int, error: str, details=None):
    return web.json_response({"error": error, "details": details if details is not None else error,
                              "status_code": status}, status=status)


async def _json_body(request):
    try:
        data = await request.json()
    except Exception:
        return None
    return data if isinstance(data, dict) else None


# Back-compat helpers (other modules imported these from here before)
def _get_effective_base_dir(model_type: str):
    folder = resolve_model_type_folder(model_type)
    return get_default_root(folder) if folder else None


def _get_all_roots_for_type(model_type: str):
    folder = resolve_model_type_folder(model_type)
    return get_allowed_roots(folder) if folder else []


@prompt_server.routes.get("/civitai/model_dirs")
async def route_get_model_dirs(request):
    """List the base directory (or an allowed `root`) and its subdirectories for a model type."""
    model_type = (request.query.get("type") or "checkpoints").strip()
    root = (request.query.get("root") or "").strip()
    folder = resolve_model_type_folder(model_type)
    if not folder:
        return _error(400, "Unknown model type", f"'{model_type[:80]}' is not a known model folder or type")
    try:
        if root:
            base_dir = match_allowed_root(folder, root)
            if not base_dir:
                return _error(400, "Root not allowed", f"'{root}' is not a configured root for '{folder}'")
        else:
            base_dir = get_default_root(folder)
        subdirs = await asyncio.to_thread(list_subdirs, base_dir)
        global_root = get_global_default_root()
        return web.json_response({
            "model_type": folder,
            "base_dir": base_dir,
            "subdirs": subdirs,  # relative paths, "" represents the base root
            "global_root": global_root or "",
            "using_global_root": bool(global_root and not root),
        })
    except Exception as e:
        logger.exception("[Civicomfy] Failed to list directories")
        return _error(500, "Failed to list directories", str(e))


@prompt_server.routes.post("/civitai/create_dir")
async def route_create_model_dir(request):
    """Create a subdirectory under an allowed root of a model type."""
    data = await _json_body(request)
    if data is None:
        return _error(400, "Invalid JSON body")
    model_type = str(data.get("model_type") or "checkpoints").strip()
    new_dir = data.get("new_dir")
    root = str(data.get("root") or "").strip()
    folder = resolve_model_type_folder(model_type)
    if not folder:
        return _error(400, "Unknown model type", f"'{model_type[:80]}' is not a known model folder or type")
    try:
        parts = sanitize_subdir(new_dir if isinstance(new_dir, str) else "")
    except PathValidationError as e:
        return _error(400, "Invalid folder name", str(e))
    if not parts:
        return _error(400, "Invalid folder name", "Missing 'new_dir'")
    if root:
        base_dir = match_allowed_root(folder, root)
        if not base_dir:
            return _error(400, "Root not allowed", f"'{root}' is not a configured root for '{folder}'")
    else:
        base_dir = get_default_root(folder)
    try:
        rel_path = os.path.join(*parts)
        abs_path = os.path.abspath(os.path.join(base_dir, rel_path))
        ensure_contained(base_dir, abs_path)
        os.makedirs(abs_path, exist_ok=True)
        ensure_contained(base_dir, abs_path)
        return web.json_response({"success": True, "created": rel_path, "abs_path": abs_path})
    except PathValidationError as e:
        return _error(400, "Invalid path", str(e))
    except Exception as e:
        logger.exception("[Civicomfy] Failed to create directory")
        return _error(500, "Failed to create directory", str(e))


@prompt_server.routes.post("/civitai/create_model_type")
async def route_create_model_type(request):
    """Create a new first-level folder under the main models directory."""
    data = await _json_body(request)
    if data is None:
        return _error(400, "Invalid JSON body")
    name = str(data.get("name") or "").strip()
    if not name:
        return _error(400, "Missing 'name'")
    if "/" in name or "\\" in name or name in (".", ".."):
        return _error(400, "Invalid folder name", "Use a single folder name")
    safe = sanitize_filename(name, default_filename="")
    if not safe or not _is_safe_folder_name(safe):
        return _error(400, "Invalid folder name", f"'{name[:80]}' is not allowed as a model folder")
    try:
        models_dir = _models_dir()
        abs_path = os.path.abspath(os.path.join(models_dir, safe))
        ensure_contained(models_dir, abs_path)
        if is_forbidden_write_root(abs_path):
            return _error(400, "Invalid folder name", "That folder is not allowed")
        os.makedirs(abs_path, exist_ok=True)
        return web.json_response({"success": True, "name": safe, "path": abs_path})
    except PathValidationError as e:
        return _error(400, "Invalid path", str(e))
    except Exception as e:
        logger.exception("[Civicomfy] Failed to create model type folder")
        return _error(500, "Failed to create model type folder", str(e))


@prompt_server.routes.get("/civitai/model_roots")
async def route_get_model_roots(request):
    """All allowed root directories for a model type (ComfyUI paths, global root, custom roots)."""
    model_type = (request.query.get("type") or "checkpoints").strip()
    folder = resolve_model_type_folder(model_type)
    if not folder:
        return _error(400, "Unknown model type", f"'{model_type[:80]}' is not a known model folder or type")
    global_root = get_global_default_root()
    return web.json_response({
        "model_type": folder,
        "roots": get_allowed_roots(folder),
        "global_root": global_root or "",
        "effective_root": get_default_root(folder),
    })


@prompt_server.routes.post("/civitai/create_root")
async def route_create_model_root(request):
    """Register an extra root directory for a model type (created if missing).
    Note: ComfyUI itself only sees it after it is added to extra_model_paths.yaml; the plugin uses it at once."""
    data = await _json_body(request)
    if data is None:
        return _error(400, "Invalid JSON body")
    model_type = str(data.get("model_type") or "checkpoints").strip()
    folder = resolve_model_type_folder(model_type)
    if not folder:
        return _error(400, "Unknown model type", f"'{model_type[:80]}' is not a known model folder or type")
    try:
        abs_path = validate_user_root(data.get("path") if isinstance(data.get("path"), str) else "")
        if is_forbidden_write_root(abs_path):
            return _error(400, "Path not allowed", "This directory contains or is inside ComfyUI's own directories")
        os.makedirs(abs_path, exist_ok=True)
        abs_path = validate_user_root(abs_path)  # re-check after creation (symlinks now resolvable)
        roots = load_custom_roots()
        current = roots.get(folder, [])
        if abs_path not in current:
            current.append(abs_path)
            roots[folder] = current
            if not save_custom_roots(roots):
                return _error(500, "Failed to persist custom root")
        return web.json_response({"success": True, "path": abs_path})
    except PathValidationError as e:
        return _error(400, "Path not allowed", str(e))
    except Exception as e:
        logger.exception("[Civicomfy] Failed to create root")
        return _error(500, "Failed to create root", str(e))


@prompt_server.routes.get("/civitai/global_root")
async def route_get_global_root(request):
    """Return the persisted global download root (if configured)."""
    global_root = get_global_default_root()
    return web.json_response({"global_root": global_root or "", "enabled": bool(global_root)})


@prompt_server.routes.post("/civitai/global_root")
async def route_set_global_root(request):
    """Persist a global download root used as <global_root>/<model folder>."""
    data = await _json_body(request)
    if data is None:
        return _error(400, "Invalid JSON body")
    try:
        abs_path = validate_user_root(data.get("path") if isinstance(data.get("path"), str) else "")
        os.makedirs(abs_path, exist_ok=True)
        abs_path = validate_user_root(abs_path)
        if not set_global_default_root(abs_path):
            return _error(500, "Failed to persist global root")
        return web.json_response({"success": True, "global_root": abs_path})
    except PathValidationError as e:
        return _error(400, "Path not allowed", str(e))
    except Exception as e:
        logger.exception("[Civicomfy] Failed to set global root")
        return _error(500, "Failed to set global root", str(e))


@prompt_server.routes.post("/civitai/global_root/clear")
async def route_clear_global_root(request):
    """Clear the persisted global download root."""
    try:
        if not set_global_default_root(None):
            return _error(500, "Failed to clear global root")
        return web.json_response({"success": True})
    except Exception as e:
        return _error(500, "Failed to clear global root", str(e))
