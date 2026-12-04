# ================================================
# File: server/routes/GetBaseModels.py
# ================================================
import asyncio
import logging

from aiohttp import web

import server  # ComfyUI server instance
from ..utils import json_error, resolve_civitai_host
from ...api.civitai import get_enums, search_model_types

log = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance


@prompt_server.routes.get("/civitai/base_models")
async def route_get_base_models(request):
    """Base models (ActiveBaseModel) and model types (ModelType) for the search filters.

    Loaded from GET https://{host}/api/v1/enums, cached in memory for 24h, with a built-in fallback.
    `?refresh=1` forces a refetch, `?civitai_host=civitai.com` picks the host.
    """
    try:
        host = resolve_civitai_host({"civitai_host": request.query.get("civitai_host")})
        force = request.query.get("refresh", "").lower() in ("1", "true", "yes")
        enums = await asyncio.to_thread(get_enums, host, force)
        return web.json_response({
            "base_models": enums["active_base_models"],
            "model_types": search_model_types(enums["model_types"]),
            "source": enums.get("source", "fallback"),
        })
    except Exception as e:
        log.exception("Error getting Civitai base models / model types")
        return json_error(500, "Internal Server Error", str(e))
