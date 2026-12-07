# ================================================
# File: utils/data_dir.py
# ================================================
"""Where Civicomfy keeps its own data, and what a cloud machine's storage looks like.

Everything Civicomfy writes for itself (spending limits, Library hash cache, download history, the Create queue,
download-folder settings, keys) lives in one folder:

1. ``CIVICOMFY_DATA_DIR`` when set: point it at a persistent volume on a cloud pod;
2. else ComfyUI's System User folder ``user/__civicomfy`` (follows ``--user-directory`` / ``--base-directory``,
   and ComfyUI never serves System User folders over HTTP);
3. else, without ComfyUI, the plugin folder.

Files earlier versions kept in the plugin folder (where reinstalling or updating Civicomfy could wipe them) move
there the first time it's resolved.

Cloud: ``cloud_provider()`` recognises RunPod, Vast.ai and Modal (or ``CIVICOMFY_CLOUD=1``), and ``on_volume()``
tells a mounted volume from the container's own disk (it's another filesystem than ``/``), so model downloads can
default to the volume (utils/helpers.py) and Settings can warn when data would be lost with the container.
"""
import logging
import os
import shutil
import threading
from typing import Dict, List, Optional

log = logging.getLogger("civicomfy")

ENV_DATA_DIR = "CIVICOMFY_DATA_DIR"
ENV_MODELS_DIR = "CIVICOMFY_MODELS_DIR"
ENV_CLOUD = "CIVICOMFY_CLOUD"

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))

# Files kept in the data folder. Earlier versions wrote them into the plugin folder.
STATE_FILES = ("spending.json", "library_cache.json", "download_history.json", "create_jobs.json",
               "root_settings.json", "custom_roots.json")

_lock = threading.Lock()
_resolved: Optional[Dict[str, str]] = None


def _comfy_system_dir() -> Optional[str]:
    try:
        import folder_paths
    except Exception:
        return None
    try:
        return folder_paths.get_system_user_directory("civicomfy")
    except Exception:  # older ComfyUI without System Users: the same name, which it doesn't serve either
        try:
            return os.path.join(folder_paths.get_user_directory(), "__civicomfy")
        except Exception:
            return None


def _resolve() -> Dict[str, str]:
    env = os.environ.get(ENV_DATA_DIR, "").strip()
    if env:
        return {"path": os.path.abspath(os.path.expanduser(env)), "source": "env"}
    comfy = _comfy_system_dir()
    if comfy:
        return {"path": os.path.abspath(comfy), "source": "comfyui"}
    return {"path": PLUGIN_ROOT, "source": "plugin"}


def _move_in(src_dir: str, dest_dir: str, names) -> None:
    for name in names:
        src, dest = os.path.join(src_dir, name), os.path.join(dest_dir, name)
        if os.path.abspath(src) == os.path.abspath(dest) or not os.path.isfile(src) or os.path.exists(dest):
            continue
        try:
            shutil.move(src, dest)
            log.info("[Civicomfy] Moved %s into %s.", name, dest_dir)
        except OSError as e:
            log.warning("[Civicomfy] Couldn't move %s into %s (%s); it stays where it was.", name, dest_dir, e)


def data_dir() -> str:
    """Civicomfy's data folder (created, owner-only), moving earlier files into it the first time."""
    global _resolved
    with _lock:
        if _resolved is None:
            r = _resolve()
            try:
                os.makedirs(r["path"], mode=0o700, exist_ok=True)
                if r["path"] != PLUGIN_ROOT:  # prompts, history, keys: owner-only, even if the folder already existed
                    try:
                        os.chmod(r["path"], 0o700)
                    except OSError:
                        pass
            except OSError as e:
                log.warning("[Civicomfy] Can't create the data folder %s (%s); using the plugin folder.", r["path"], e)
                r = {"path": PLUGIN_ROOT, "source": "plugin"}
            if r["path"] != PLUGIN_ROOT:
                _move_in(PLUGIN_ROOT, r["path"], STATE_FILES)
                if r["source"] == "env":  # moving to a volume: bring what ComfyUI's user folder already had
                    default = _comfy_system_dir()
                    if default and os.path.isdir(default) and os.path.abspath(default) != r["path"]:
                        _move_in(default, r["path"], STATE_FILES)
            _resolved = r
        return _resolved["path"]


def data_source() -> str:
    data_dir()
    return (_resolved or {}).get("source", "plugin")


def data_path(name: str) -> str:
    return os.path.join(data_dir(), name)


def reset_for_tests() -> None:
    global _resolved
    with _lock:
        _resolved = None


# ---------------------------------------------------------------------------------------------------------------
# cloud machines
# ---------------------------------------------------------------------------------------------------------------
_PROVIDERS = (("RUNPOD_POD_ID", "RunPod"), ("VAST_CONTAINERLABEL", "Vast.ai"), ("MODAL_TASK_ID", "Modal"),
              ("MODAL_ENVIRONMENT", "Modal"))


def cloud_provider() -> Optional[str]:
    """"RunPod" | "Vast.ai" | "Modal" | "Cloud" (CIVICOMFY_CLOUD=1) | None."""
    for var, name in _PROVIDERS:
        if os.environ.get(var):
            return name
    if os.environ.get(ENV_CLOUD, "").strip().lower() in ("1", "true", "yes", "on"):
        return "Cloud"
    return None


def _device(path: str) -> Optional[int]:
    p = os.path.abspath(path)
    while p and not os.path.exists(p):  # a folder not created yet: the filesystem it would be on
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    try:
        return os.stat(p).st_dev
    except OSError:
        return None


def on_volume(path: str) -> Optional[bool]:
    """On a cloud machine: whether `path` is on a mounted volume (another filesystem than the container's `/`).
    None off the cloud, or when it can't tell."""
    if not cloud_provider() or not path:
        return None
    root, here = _device("/"), _device(path)
    if root is None or here is None:
        return None
    return here != root


def volume_mounts() -> List[str]:
    """Mount points other than the container's own disk (Linux /proc/mounts), for Settings' hints."""
    out: List[str] = []
    try:
        with open("/proc/mounts", "r", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                mnt, fstype = parts[1], parts[2]
                if mnt in ("/",) or mnt.startswith(("/proc", "/sys", "/dev", "/run", "/etc", "/usr", "/boot", "/var/lib")):
                    continue
                if fstype in ("tmpfs", "overlay", "proc", "sysfs", "cgroup", "cgroup2", "mqueue", "devpts", "nsfs"):
                    continue
                out.append(mnt.replace("\\040", " "))
    except OSError:
        pass
    return sorted(set(out))
