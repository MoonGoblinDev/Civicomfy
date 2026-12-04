# ================================================
# File: server/routes/DownloadModel.py
# ================================================
import asyncio
import logging
import os
import re

from aiohttp import web

import server  # ComfyUI server instance
from ..utils import (
    get_request_json,
    resolve_civitai_api_key,
    resolve_civitai_host,
    resolve_civitai_model,
    CivitaiLookupError,
)
from ...downloader.manager import manager as download_manager
from ...api.civitai import CivitaiAPI, resize_cdn_url
from ...utils.helpers import (
    PathValidationError,
    default_extension_for_file,
    ensure_contained,
    require_model_type_folder,
    resolve_download_target,
    sanitize_filename,
)
from ...config import (
    ALLOWED_MODEL_EXTENSIONS,
    DEFAULT_CONNECTIONS,
    DEFAULT_MODEL_FOLDER,
    MAX_CONNECTIONS,
    MIN_CONNECTIONS,
)

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance


class _BadRequest(Exception):
    pass


def _error(status: int, error: str, details=None):
    return web.json_response({"error": error, "details": details if details is not None else error,
                              "status_code": status}, status=status)


def _optional_int(value, name: str):
    """None/""/null -> None; positive int or digit string -> int; anything else -> _BadRequest."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise _BadRequest(f"Invalid '{name}' value")
    if isinstance(value, int):
        if value > 0:
            return value
        raise _BadRequest(f"Invalid '{name}' value: {value}")
    s = str(value).strip()
    if s.isdigit() and int(s) > 0:
        return int(s)
    raise _BadRequest(f"Invalid '{name}' value: {s[:40]}")


def _as_bool(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _clamp_connections(value) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = DEFAULT_CONNECTIONS
    return max(MIN_CONNECTIONS, min(MAX_CONNECTIONS, n))


def _build_filename(primary_file: dict, custom_filename: str, model_id, version_id) -> str:
    """Sanitized final filename with an allowed extension. Raises _BadRequest."""
    file_id = primary_file.get("id")
    api_filename = str(primary_file.get("name") or f"model_{model_id}_ver_{version_id}_file_{file_id or 'unknown'}")
    default_ext = default_extension_for_file(primary_file)

    if custom_filename:
        safe = sanitize_filename(custom_filename)
        base, ext = os.path.splitext(safe)
        if not ext:
            ext = default_ext
        elif ext.lower() not in ALLOWED_MODEL_EXTENSIONS:
            raise _BadRequest(f"File extension '{ext}' is not allowed. "
                              f"Allowed: {', '.join(sorted(ALLOWED_MODEL_EXTENSIONS))}")
        return base + ext

    safe = sanitize_filename(api_filename)
    base, ext = os.path.splitext(safe)
    if ext.lower() not in ALLOWED_MODEL_EXTENSIONS:
        # Civitai names without a (model) extension: keep the name, append one that matches the format.
        safe = safe + default_ext
    return safe


def _guess_precision_name(fobj: dict):
    try:
        nm = (fobj.get("name") or "").lower()
        meta = fobj.get("metadata") or {}
        for key in ("precision", "dtype", "fp"):
            val = str(meta.get(key) or "").lower()
            if val:
                return val
        if "fp8" in nm or "int8" in nm or "8bit" in nm or "8-bit" in nm:
            return "fp8"
        if "fp16" in nm or "bf16" in nm or "16bit" in nm or "16-bit" in nm:
            return "fp16"
        if "fp32" in nm or "32bit" in nm or "32-bit" in nm:
            return "fp32"
    except Exception:
        pass
    return None


def _pick_thumbnail(version_info: dict):
    """(thumbnail_url, nsfw_level) from the version's images, or (None, None)."""
    images = version_info.get("images")
    if not isinstance(images, list):
        return None, None
    valid = [img for img in images if isinstance(img, dict) and isinstance(img.get("url"), str) and img.get("url")]
    valid.sort(key=lambda x: x.get("index", 0) if isinstance(x.get("index"), int) else 0)
    img = (next((i for i in valid if i.get("type") == "image" and "/width=" in i["url"]), None)
           or next((i for i in valid if i.get("type") == "image"), None)
           or (valid[0] if valid else None))
    if not img:
        return None, None
    try:
        lvl = img.get("nsfwLevel")
        nsfw_level = int(lvl) if lvl is not None else None
    except (TypeError, ValueError):
        nsfw_level = None
    # REST image URLs point at the full-size original; ask the CDN for a small still instead.
    url = resize_cdn_url(img["url"], width=450, poster=img.get("type") == "video")
    return url, nsfw_level


@prompt_server.routes.post("/civitai/download")
async def route_download_model(request):
    """Resolve a Civitai model/version/file, validate the target path and queue the download."""
    try:
        try:
            data = await get_request_json(request)
        except web.HTTPException as http_err:
            return _error(http_err.status, http_err.reason or "Invalid request")
        if not isinstance(data, dict):
            return _error(400, "Invalid request body", "Expected a JSON object")

        model_url_or_id = str(data.get("model_url_or_id") or "").strip()
        if not model_url_or_id:
            return _error(400, "Missing 'model_url_or_id'")

        model_type_raw = data.get("model_type") or DEFAULT_MODEL_FOLDER
        try:
            folder = require_model_type_folder(model_type_raw)
            req_version_id = _optional_int(data.get("model_version_id"), "model_version_id")
            req_file_id = _optional_int(data.get("file_id"), "file_id")
        except (PathValidationError, _BadRequest) as e:
            return _error(400, "Invalid request", str(e))

        file_name_contains = str(data.get("file_name_contains") or "").strip() or None
        custom_filename = str(data.get("custom_filename") or "").strip()
        subdir = data.get("subdir")
        save_root = str(data.get("save_root") or "").strip() or None
        num_connections = _clamp_connections(data.get("num_connections", DEFAULT_CONNECTIONS))
        force_redownload = _as_bool(data.get("force_redownload", False))
        api_key = resolve_civitai_api_key(data)
        civitai_host = resolve_civitai_host(data)

        logger.info("[Civicomfy] Download request: %s (folder=%s, version=%s, host=%s)",
                    model_url_or_id[:200], folder, req_version_id, civitai_host)

        # --- Resolve model / version / file on Civitai (sync API -> thread) ---
        api = CivitaiAPI(api_key, host=civitai_host)
        try:
            resolved = await asyncio.to_thread(
                resolve_civitai_model, api, model_url_or_id, req_version_id, req_file_id, file_name_contains)
        except CivitaiLookupError as e:
            if hasattr(e, "to_response"):
                return e.to_response()  # keeps retry_after / Retry-After on 429
            return _error(e.status, e.message, e.details)

        model_info = resolved.get("model_info") or {}
        version_info = resolved.get("version_info") or {}
        primary_file = resolved.get("primary_file") or {}
        target_model_id = resolved.get("target_model_id")
        target_version_id = resolved.get("target_version_id")

        download_url = primary_file.get("downloadUrl") if isinstance(primary_file, dict) else None
        if not download_url:
            return _error(404, "No downloadable file", f"Version {target_version_id} has no file with a download URL.")

        # --- Filename and validated output path ---
        try:
            final_filename = _build_filename(primary_file, custom_filename, target_model_id, target_version_id)
            target = resolve_download_target(folder, final_filename, save_root=save_root, subdir=subdir)
        except (PathValidationError, _BadRequest) as e:
            return _error(400, "Invalid download location", str(e))
        output_dir = target["output_dir"]
        output_path = target["output_path"]

        # --- Existing file ---
        api_size_kb = primary_file.get("sizeKB")
        api_size_bytes = int(api_size_kb * 1024) if isinstance(api_size_kb, (int, float)) and api_size_kb > 0 else 0
        if os.path.exists(output_path) and not force_redownload:
            local_size = os.path.getsize(output_path)
            if api_size_bytes > 0 and abs(api_size_bytes - local_size) <= 1024:
                return web.json_response({
                    "status": "exists",
                    "message": "File already exists with matching size.",
                    "path": output_path,
                    "filename": final_filename,
                })
            reason = (f"size differs (local: {local_size} bytes, Civitai: {api_size_bytes} bytes)"
                      if api_size_bytes > 0 else "local file exists but Civitai's size is unknown")
            return web.json_response({
                "status": "exists_size_mismatch",
                "message": f"File already exists but {reason}. Use 'Force Re-download' to overwrite.",
                "path": output_path,
                "filename": final_filename,
                "local_size": local_size,
                "api_size_kb": api_size_kb,
            })
        if os.path.exists(output_path) and force_redownload:
            logger.info("[Civicomfy] Force re-download: will overwrite %s", output_path)

        try:
            os.makedirs(output_dir, exist_ok=True)
            # Re-check containment now that the directories exist (symlinks are resolvable now).
            ensure_contained(target["root"], output_path)
        except PathValidationError as e:
            return _error(400, "Invalid download location", str(e))
        except OSError as e:
            return _error(500, "Could not create the download directory", str(e))

        # --- download_info ---
        model_name = (model_info.get("name")
                      or (version_info.get("model") or {}).get("name")
                      or f"Model {target_model_id}")
        version_name = version_info.get("name") or "Unknown Version"
        thumbnail_url, thumbnail_nsfw_level = _pick_thumbnail(version_info)
        primary_meta = primary_file.get("metadata") or {}
        hashes = primary_file.get("hashes") or {}
        expected_sha256 = hashes.get("SHA256") if isinstance(hashes, dict) else None
        if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9A-Fa-f]{64}", expected_sha256.strip()):
            expected_sha256 = None
        else:
            expected_sha256 = expected_sha256.strip()

        download_info = {
            # Core download params
            "url": download_url,
            "output_path": output_path,
            "num_connections": num_connections,
            "known_size": api_size_bytes or None,
            "api_key": api_key,  # memory only; the manager must not persist or log it
            "expected_sha256": expected_sha256,
            "civitai_host": civitai_host,
            # Retry/context fields
            "model_url_or_id": model_url_or_id,
            "model_version_id": req_version_id,
            "custom_filename": custom_filename,
            "force_redownload": force_redownload,
            # UI display info
            "filename": final_filename,
            "model_name": model_name,
            "version_name": version_name,
            "thumbnail": thumbnail_url,
            "thumbnail_nsfw_level": thumbnail_nsfw_level,
            "model_type": folder,
            "file_precision": _guess_precision_name(primary_file),
            "file_model_size": primary_meta.get("size"),
            "file_format": primary_meta.get("format"),
            # Metadata for .cminfo.json and preview
            "civitai_model_id": target_model_id,
            "civitai_version_id": target_version_id,
            "civitai_file_id": primary_file.get("id"),
            "civitai_model_info": model_info,
            "civitai_version_info": version_info,
            "civitai_primary_file": primary_file,
        }

        # queue_download returns {"success", "download_id"} or {"success": False, "error", "status_code"};
        # it refuses a second queued/active download to the same file (409).
        queue_fn = getattr(download_manager, "queue_download", None) or download_manager.add_to_queue
        try:
            result = queue_fn(download_info)
        except ValueError as e:  # add_to_queue raises DuplicateDownloadError (a ValueError) on duplicates
            return _error(409, str(e) or "Download refused")
        if isinstance(result, dict):
            if not result.get("success", bool(result.get("download_id"))):
                status = result.get("status_code")
                status = status if isinstance(status, int) and 400 <= status <= 599 else 409
                return _error(status, result.get("error") or "Download refused", result.get("details"))
            download_id = result.get("download_id") or result.get("id")
        else:
            download_id = result
        if not download_id:
            return _error(500, "Failed to queue download")

        return web.json_response({
            "status": "queued",
            "message": f"Download added to queue: '{final_filename}'",
            "download_id": download_id,
            "details": {
                "filename": final_filename,
                "model_name": model_name,
                "version_name": version_name,
                "thumbnail": thumbnail_url,
                "thumbnail_nsfw_level": thumbnail_nsfw_level,
                "path": output_path,
                "size_kb": api_size_kb or None,
            },
        })

    except Exception as e:
        logger.exception("[Civicomfy] Unhandled error in /civitai/download")
        return _error(500, "Internal Server Error", f"An unexpected error occurred: {e}")
