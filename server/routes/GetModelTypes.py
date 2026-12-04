# ================================================
# File: server/routes/GetModelTypes.py
# ================================================
import logging

from aiohttp import web

import server  # ComfyUI server instance
from ...config import DEFAULT_MODEL_FOLDER
from ...utils.helpers import get_model_folders, get_civitai_type_to_folder

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance


@prompt_server.routes.get("/civitai/model_types")
async def route_get_model_types(request):
    """Model folders downloads may target, and the Civitai ModelType -> folder mapping.

    Response: {"folders": [...], "civitai_type_to_folder": {...}, "default_folder": "checkpoints"}
    Civitai types without a sensible folder (AestheticGradient, Workflows, ComfyWorkflows, Other) are not in
    the mapping; the UI falls back to `default_folder` / the user's choice for those.
    """
    try:
        folders = get_model_folders()
        default_folder = DEFAULT_MODEL_FOLDER if DEFAULT_MODEL_FOLDER in folders else (folders[0] if folders else DEFAULT_MODEL_FOLDER)
        return web.json_response({
            "folders": folders,
            "civitai_type_to_folder": get_civitai_type_to_folder(),
            "default_folder": default_folder,
        })
    except Exception as e:
        logger.exception("[Civicomfy] Error listing model types")
        return web.json_response({"error": "Internal Server Error", "details": str(e), "status_code": 500}, status=500)
