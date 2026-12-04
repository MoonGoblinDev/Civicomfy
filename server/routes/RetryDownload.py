# ================================================
# File: server/routes/RetryDownload.py
# ================================================
import asyncio
import logging

from aiohttp import web

import server  # ComfyUI server instance
from ..utils import bind_request, resolve_civitai_api_key, resolve_hf_token
from ...downloader.manager import manager as download_manager

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance

_ALLOWED_HOSTS = ("civitai.red", "civitai.com")


def _requested_host(data: dict):
    """Host to retry on, only when the request names one (else keep the original URL's host)."""
    raw = data.get("civitai_host")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        from ..utils import resolve_civitai_host  # contract: provided by server/utils.py
        host = resolve_civitai_host(data)
    except Exception:
        host = raw.strip().lower()
    return host if host in _ALLOWED_HOSTS else None


@prompt_server.routes.post("/civitai/retry")
async def route_retry_download(request):
    bind_request(request)
    """Retries a failed/cancelled download. Body: {download_id, api_key?, civitai_host?, hf_token?}.
    The manager keeps each credential only for the source that needs it (Civitai key for Civitai
    downloads, HF token for Hugging Face downloads)."""
    if not download_manager:
        return web.json_response({"error": "Download Manager not initialized"}, status=500)
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON body"}, status=400)
    if not isinstance(data, dict):
        return web.json_response({"error": "Invalid JSON body"}, status=400)

    download_id = data.get("download_id")
    if not isinstance(download_id, str) or not download_id.strip():
        return web.json_response({"error": "Missing 'download_id'",
                                  "details": "The request body must contain the 'download_id' of the item to retry."},
                                 status=400)
    try:
        api_key = resolve_civitai_api_key(data)
        hf_token = resolve_hf_token(data)
        host = _requested_host(data)
        result = await asyncio.to_thread(download_manager.retry_download, download_id.strip(),
                                         api_key=api_key, civitai_host=host, hf_token=hf_token)
    except Exception as e:
        logger.exception("Error retrying download %s", download_id)
        return web.json_response({"error": "Internal Server Error", "details": f"An unexpected error occurred: {e}"},
                                 status=500)
    if not isinstance(result, dict):
        return web.json_response({"success": False, "error": "Retry failed (internal error)."}, status=500)
    status_code = 200 if result.get("success") else int(result.get("status_code") or 400)
    return web.json_response(result, status=status_code)
