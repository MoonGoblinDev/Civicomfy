# ================================================
# File: server/routes/DownloadModel.py
# ================================================
import asyncio
import logging
import os

from aiohttp import web

import server  # ComfyUI server instance
from ..utils import (
    bind_request,
    get_request_json,
    resolve_civitai_api_key,
    resolve_civitai_host,
    resolve_civitai_model,
    CivitaiLookupError,
)
from ...downloader.manager import manager as download_manager
from ...api.civitai import CivitaiAPI
from ...utils.helpers import (
    PathValidationError,
    require_model_type_folder,
)
from ...config import (
    DEFAULT_CONNECTIONS,
    DEFAULT_MODEL_FOLDER,
)
from ._download_common import (
    ItemError,
    as_bool as _as_bool,
    build_civitai_download,
    build_civitai_filename,
    clamp_connections as _clamp_connections,
    guess_precision_name as _guess_precision_name,
    optional_int,
    pick_thumbnail as _pick_thumbnail,
    prepare_output_dir,
    queue_download_info,
)

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance

# Back-compat aliases (the builders now live in _download_common, shared with /civicomfy/download_files).
_BadRequest = ItemError
_optional_int = optional_int
_build_filename = build_civitai_filename


def _error(status: int, error: str, details=None):
    return web.json_response({"error": error, "details": details if details is not None else error,
                              "status_code": status}, status=status)


@prompt_server.routes.post("/civitai/download")
async def route_download_model(request):
    bind_request(request)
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
            req_version_id = optional_int(data.get("model_version_id"), "model_version_id")
            req_file_id = optional_int(data.get("file_id"), "file_id")
        except PathValidationError as e:
            return _error(400, "Invalid request", str(e))
        except ItemError as e:
            return _error(400, "Invalid request", e.message)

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

        # --- download_info, filename and validated output path ---
        try:
            built = build_civitai_download(
                resolved, folder=folder, model_url_or_id=model_url_or_id, req_version_id=req_version_id,
                custom_filename=custom_filename, subdir=subdir, save_root=save_root,
                num_connections=num_connections, force_redownload=force_redownload,
                api_key=api_key, civitai_host=civitai_host)
        except ItemError as e:
            return _error(e.status, e.message, e.details)
        download_info = built["info"]
        target = built["target"]
        output_path = target["output_path"]
        final_filename = built["filename"]
        api_size_kb = built["size_kb"]
        api_size_bytes = built["size_bytes"]

        # --- Existing file ---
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
            prepare_output_dir(target)
        except ItemError as e:
            return _error(e.status, e.message, e.details)

        # queue_download returns {"success", "download_id"} or {"success": False, "error", "status_code"};
        # it refuses a second queued/active download to the same file (409).
        queued = queue_download_info(download_manager, download_info)
        if not queued["ok"]:
            return _error(queued["status"], queued["error"], queued.get("details"))
        download_id = queued["download_id"]

        return web.json_response({
            "status": "queued",
            "message": f"Download added to queue: '{final_filename}'",
            "download_id": download_id,
            "details": built["display"],
        })

    except Exception as e:
        logger.exception("[Civicomfy] Unhandled error in /civitai/download")
        return _error(500, "Internal Server Error", f"An unexpected error occurred: {e}")
