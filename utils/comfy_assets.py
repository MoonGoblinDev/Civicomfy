# ================================================
# File: utils/comfy_assets.py
# ================================================
"""Put files Civicomfy writes into ComfyUI's output folder on ComfyUI's Assets tab.

ComfyUI registers the outputs of nodes it runs itself; files written another way (Create's Civitai runs, Save in
another format) are only found by its next background scan. ``register_outputs`` registers them right away through
the same asset manager call ComfyUI uses for executed outputs, then sends the ``assets.seed.completed`` event its own
scanner sends (phase "fast"), which makes the Assets tab load new items.

Does nothing when ComfyUI runs without the assets system (``--enable-assets`` off, or an older ComfyUI).
"""
import logging
import os
import uuid
from typing import Iterable, Optional

log = logging.getLogger("civicomfy")


def _asset_manager():
    try:
        import server  # ComfyUI's server module
        manager = getattr(getattr(server.PromptServer, "instance", None), "asset_manager", None)
    except Exception:
        return None
    return manager if manager is not None and getattr(manager, "enabled", False) else None


def register_outputs(paths: Iterable[str], job_id: Optional[str] = None) -> int:
    """Register files under ComfyUI's output folder as output assets. Returns how many were registered."""
    manager = _asset_manager()
    if manager is None or not hasattr(manager, "register_executed_output"):
        return 0
    try:
        import folder_paths
        root = os.path.realpath(folder_paths.get_output_directory())
    except Exception:
        return 0
    # The Assets tab requires job_id to be a UUID (ComfyUI's prompt ids); one that isn't makes the whole list fail
    # to load. Create's own job ids aren't UUIDs, so those files are registered without one.
    job_id = _uuid_or_none(job_id)
    n = 0
    for p in paths:
        if not isinstance(p, str) or not p:
            continue
        real = os.path.realpath(p)
        if not real.startswith(root + os.sep) or not os.path.isfile(real):
            continue  # only the output folder: that is what the Assets tab's "Generated" list holds
        try:
            if manager.register_executed_output(real, job_id) is not None:
                n += 1
        except Exception:
            log.debug("[Civicomfy] couldn't register %s as an asset", real, exc_info=True)
    if n:
        _notify(n)
    return n


def _uuid_or_none(value: Optional[str]) -> Optional[str]:
    try:
        return str(uuid.UUID(str(value))) if value else None
    except (ValueError, TypeError, AttributeError):
        return None


def _notify(created: int) -> None:
    try:
        import server
        inst = server.PromptServer.instance
        inst.send_sync("assets.seed.completed", {"phase": "fast", "total": created, "created": created,
                                                 "enriched": 0, "skipped": 0, "elapsed": 0})
    except Exception:
        log.debug("[Civicomfy] couldn't tell the Assets tab about new files", exc_info=True)


def output_paths(saved: Iterable[dict]) -> list:
    """Absolute paths of [{filename, subfolder, type: "output"}] entries."""
    try:
        import folder_paths
        root = folder_paths.get_output_directory()
    except Exception:
        return []
    return [os.path.join(root, s.get("subfolder") or "", s["filename"]) for s in saved or []
            if isinstance(s, dict) and s.get("filename") and (s.get("type") or "output") == "output"]
