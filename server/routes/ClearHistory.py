# ================================================
# File: server/routes/ClearHistory.py
# ================================================
import asyncio
import logging

from aiohttp import web

import server  # ComfyUI server instance
from ...downloader.manager import manager as download_manager

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance


@prompt_server.routes.post("/civitai/clear_history")
async def route_clear_history(request):
    """Clears finished downloads from the history (memory and file)."""
    if not download_manager:
        return web.json_response({"error": "Download Manager not initialized"}, status=500)
    try:
        result = await asyncio.to_thread(download_manager.clear_history)
        return web.json_response(result, status=200 if result.get("success") else 500)
    except Exception as e:
        logger.exception("Error clearing download history")
        return web.json_response({"error": "Internal Server Error", "details": f"An unexpected error occurred: {e}"},
                                 status=500)
