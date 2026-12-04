# ================================================
# File: server/routes/CancelDownload.py
# ================================================
import logging

from aiohttp import web

import server  # ComfyUI server instance
from ...downloader.manager import manager as download_manager

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance


@prompt_server.routes.post("/civitai/cancel")
async def route_cancel_download(request):
    """Cancels a queued or active download. Body: {download_id}."""
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON body", "status_code": 400}, status=400)
    download_id = data.get("download_id") if isinstance(data, dict) else None
    if not isinstance(download_id, str) or not download_id.strip():
        return web.json_response({"error": "Missing 'download_id'", "status_code": 400}, status=400)
    download_id = download_id.strip()

    try:
        # cancel_download only takes the lock briefly and signals threads; no I/O.
        found = download_manager.cancel_download(download_id)
    except Exception as e:
        logger.exception("Error cancelling download %s", download_id)
        return web.json_response({"error": "Internal Server Error", "details": f"Failed to cancel download: {e}",
                                  "status_code": 500}, status=500)
    if not found:
        return web.json_response({"error": "Download not found",
                                  "details": f"Download ID {download_id} is not queued or running.",
                                  "status_code": 404}, status=404)
    return web.json_response({
        "status": "cancelled",
        "message": f"Cancellation requested for download ID: {download_id}.",
        "download_id": download_id,
    })
