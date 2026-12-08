# ================================================
# File: server/routes/Storage.py
# ================================================
"""Where Civicomfy keeps things, for Settings -> Storage.

GET /civicomfy/storage -> {
  "data": {"path", "source": "env"|"comfyui"|"plugin", "on_volume": bool|null},
  "keys": {"path"},
  "models": {"path": default download folder for checkpoints, "source": "env"|"setting"|"comfyui", "on_volume"},
  "output": {"path", "on_volume"},
  "cloud": "RunPod"|"Vast.ai"|"Modal"|"Cloud"|null, "volumes": [mount points],
  "warnings": [{"code", "message", "fix"}]
}
on_volume: on a cloud machine, whether the path is on a mounted volume (so it outlives the container); null off it.
"""
import asyncio
import logging
import os

from aiohttp import web

import server  # ComfyUI server instance

from ...utils import data_dir as D
from ...utils.helpers import get_default_root, global_root_source

log = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance


def storage_info() -> dict:
    data = D.data_dir()
    keys = os.path.join(data, "keys")
    models = get_default_root("checkpoints")
    try:
        import folder_paths
        output = folder_paths.get_output_directory()
    except Exception:
        output = None
    cloud = D.cloud_provider()
    out = {
        "data": {"path": data, "source": D.data_source(), "on_volume": D.on_volume(data)},
        "keys": {"path": keys},
        "models": {"path": models, "source": global_root_source() or "comfyui", "on_volume": D.on_volume(models)},
        "output": {"path": output, "on_volume": D.on_volume(output) if output else None},
        "cloud": cloud,
        "volumes": D.volume_mounts() if cloud else [],
        "warnings": [],
    }
    if cloud:
        vols = out["volumes"]
        where = f" ({vols[0]})" if len(vols) == 1 else ""
        if out["data"]["on_volume"] is False:
            out["warnings"].append({
                "code": "data_not_persistent",
                "message": "Keys, limits, history and the Library index are on this container's own disk: they're "
                           "lost when it's replaced.",
                "fix": (f"{D.ENV_DATA_DIR} points to the container's own disk. Point it at a folder on your volume{where}"
                        ", then restart." if out["data"]["source"] == "env" else
                        f"Set {D.ENV_DATA_DIR} to a folder on your volume{where}, e.g. /workspace/civicomfy, and restart.")})
        if out["models"]["on_volume"] is False:
            src = out["models"]["source"]
            out["warnings"].append({
                "code": "models_not_persistent",
                "message": "Downloaded models go to this container's own disk and are lost when it's replaced.",
                "fix": (f"{D.ENV_MODELS_DIR} points to the container's own disk. Point it at a folder on your volume"
                        f"{where}, then restart." if src == "env" else
                        f"The global root saved by an earlier version is on the container's own disk: clear it in "
                        f"Folders, then set {D.ENV_MODELS_DIR} to a folder on your volume{where} and restart."
                        if src == "setting" else
                        f"Set {D.ENV_MODELS_DIR} to a folder on your volume{where}, e.g. /workspace/models, "
                        "and restart.")})
        if out["output"]["on_volume"] is False:
            out["warnings"].append({
                "code": "output_not_persistent",
                "message": "Generated images are saved on this container's own disk.",
                "fix": "Start ComfyUI with --output-directory on your volume to keep them."})
    return out


@prompt_server.routes.get("/civicomfy/storage")
async def route_storage(request):
    try:
        return web.json_response(await asyncio.to_thread(storage_info))
    except Exception as e:
        log.warning("[Civicomfy] storage info failed: %s", e, exc_info=True)
        return web.json_response({"error": "Couldn't read the storage settings."}, status=500)
