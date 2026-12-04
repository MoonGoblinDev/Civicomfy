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


# ---------------------------------------------------------------------------
# Pause / resume (2.0). Paused downloads keep their partial data and continue from it.
# ---------------------------------------------------------------------------
async def _body(request) -> dict:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _id_or_error(data: dict):
    download_id = data.get("download_id") or data.get("id")
    if not isinstance(download_id, str) or not download_id.strip():
        return None, web.json_response({"error": "Missing 'download_id'", "status_code": 400}, status=400)
    return download_id.strip(), None


def _result(result: dict):
    if result.get("success"):
        return web.json_response(result)
    status = result.get("status_code") if isinstance(result.get("status_code"), int) else 409
    return web.json_response({"error": result.get("error") or "Not possible", "status_code": status}, status=status)


@prompt_server.routes.post("/civicomfy/downloads/pause")
async def route_pause_download(request):
    """Body: {download_id}. Queued: moves to Paused. Active: stops and keeps the partial data."""
    download_id, err = _id_or_error(await _body(request))
    if err:
        return err
    return _result(download_manager.pause_download(download_id))


@prompt_server.routes.post("/civicomfy/downloads/resume")
async def route_resume_download(request):
    """Body: {download_id}. Back in the queue; continues from the partial data when the server allows it."""
    from ..utils import bind_request, resolve_civitai_api_key, resolve_hf_token
    bind_request(request)
    download_id, err = _id_or_error(await _body(request))
    if err:
        return err
    return _result(download_manager.resume_download(download_id, resolve_civitai_api_key(None, request),
                                                    resolve_hf_token(None, request)))


@prompt_server.routes.post("/civicomfy/downloads/pause_all")
async def route_pause_all(request):
    return web.json_response({"paused": download_manager.pause_all()})


@prompt_server.routes.post("/civicomfy/downloads/resume_all")
async def route_resume_all(request):
    from ..utils import bind_request, resolve_civitai_api_key, resolve_hf_token
    bind_request(request)
    return web.json_response({"resumed": download_manager.resume_all(resolve_civitai_api_key(None, request),
                                                                     resolve_hf_token(None, request))})


@prompt_server.routes.get("/civicomfy/downloads/group/{group}")
async def route_group_status(request):
    """Status of a download group (C's Create runs): {total, done, failed, cancelled, paused, finished, items}."""
    return web.json_response(download_manager.group_status(request.match_info.get("group", "")))
