# ================================================
# File: server/routes/GetStatus.py
# ================================================
import asyncio
import logging

from aiohttp import web

import server  # ComfyUI server instance
from ...downloader.manager import manager as download_manager
from ..utils import is_same_machine

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance


@prompt_server.routes.get("/civitai/status")
async def route_get_status(request):
    """Returns {"queue": [...], "active": [...], "history": [...], "can_show_files": bool, ...}."""
    try:
        # Off the event loop: the manager lock may be briefly held by download threads.
        status = await asyncio.to_thread(download_manager.get_status)
        status["can_show_files"] = is_same_machine(request)  # "Show in folder" works only on ComfyUI's own computer
        return web.json_response(status)
    except Exception as e:
        logger.exception("Error getting download status")
        return web.json_response({"error": "Internal Server Error", "details": f"Failed to get status: {e}",
                                  "status_code": 500}, status=500)
