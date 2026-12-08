# ================================================
# File: server/routes/OpenPath.py
# ================================================
import asyncio
import logging

from aiohttp import web

import server  # ComfyUI server instance
from ...downloader.manager import manager as download_manager
from ..utils import is_same_machine

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance


@prompt_server.routes.post("/civitai/open_path")
async def route_open_path(request):
    """Shows a completed download in Finder / Explorer / the file manager. Body: {download_id}.
    Only for a request from the computer running ComfyUI (never through a proxy or on a cloud machine), and only for
    a file inside the model folders. The file is revealed, never opened or run."""
    if not is_same_machine(request):
        return web.json_response({"error": "Show in folder only works on the computer running ComfyUI.",
                                  "code": "not_local"}, status=403)
    if not download_manager:
        return web.json_response({"error": "Download Manager not initialized"}, status=500)
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON body"}, status=400)
    download_id = data.get("download_id") if isinstance(data, dict) else None
    if not isinstance(download_id, str) or not download_id.strip():
        return web.json_response({"error": "Missing 'download_id'",
                                  "details": "The request body must contain the 'download_id' of the completed item."},
                                 status=400)
    download_id = download_id.strip()
    try:
        result = await asyncio.to_thread(download_manager.open_containing_folder, download_id)
    except Exception as e:
        logger.exception("Error opening folder for %s", download_id)
        return web.json_response({"error": "Internal Server Error", "details": f"An unexpected error occurred: {e}"},
                                 status=500)

    if result.get("success"):
        return web.json_response(result, status=200)
    error_lower = str(result.get("error", "")).lower()
    if "not found" in error_lower or "does not exist" in error_lower:
        status_code = 404
    elif "must be 'completed'" in error_lower:
        status_code = 409
    elif "outside the allowed" in error_lower:
        status_code = 403
    elif "unsupported os" in error_lower or "xdg-open" in error_lower or "failed to open" in error_lower:
        status_code = 501
    else:
        status_code = 400
    logger.info("open_path for %s refused: %s", download_id, result.get("error"))
    return web.json_response(result, status=status_code)
