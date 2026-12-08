# ================================================
# File: __init__.py
# ================================================
# Civicomfy: search Civitai and download models from inside ComfyUI.
# No custom nodes; this registers HTTP routes and serves the ./web frontend.
import logging

logger = logging.getLogger("civicomfy")

NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}
WEB_DIRECTORY = "./web"

try:
    # CIVICOMFY_MODELS_DIR (and folders saved by earlier versions) become ComfyUI model folders, so its loaders list
    # what Civicomfy downloads there.
    from .utils.helpers import register_roots_with_comfyui
    from .utils.model_paths import restore_chosen_default
    register_roots_with_comfyui()
    restore_chosen_default()  # the folder picked with "Choose folder…" stays first after a restart
except Exception:
    logger.exception("[Civicomfy] Couldn't add the download folders to ComfyUI's model folders.")

try:
    from .downloader import manager as download_manager  # noqa: F401  (creates the download manager)
    from .server import routes  # noqa: F401  (registers the /civitai/* routes)
    logger.info("[Civicomfy] Loaded: routes registered, frontend served from %s", WEB_DIRECTORY)
except Exception:
    logger.exception("[Civicomfy] Failed to load; the extension is inactive.")
    WEB_DIRECTORY = None

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
