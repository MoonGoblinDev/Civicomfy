"""Add a download folder with the computer's own folder picker ("Choose folder…" in Settings -> Folders).

No path ever comes from an HTTP request: ComfyUI's routes have no login, so a route that took a path could point
downloads anywhere. Instead, the route (only for a request from ComfyUI's own computer, see
server.utils.is_same_machine) asks this module to show the operating system's folder dialog on that computer, and
only what a person picks there is used:

- macOS: AppleScript `choose folder`; Windows: the Forms folder browser (PowerShell); Linux: zenity or kdialog.
- The folder becomes a section of ComfyUI's own extra_model_paths.yaml (appended, so the rest of the file is kept as
  written) and is registered with ComfyUI at once (folder_paths.add_model_folder_path), so its loaders and
  Civicomfy's downloads use it without a restart.
"""
from __future__ import annotations

import json
import logging
import os
import platform
import shutil
import subprocess
import threading
from typing import Any, Dict, List, Optional

import folder_paths

from .helpers import (
    PathValidationError,
    _norm,
    _registered_folder_keys,
    clear_installed_cache,
    extra_model_paths_files,
    is_forbidden_write_root,
    validate_user_root,
)

log = logging.getLogger("civicomfy")

# The subfolders a chosen folder holds, as in the extra_model_paths.yaml lines Settings shows.
MODEL_PATH_FOLDERS = ("checkpoints", "loras", "vae", "text_encoders", "diffusion_models", "clip_vision", "controlnet",
                      "upscale_models", "embeddings")
PROMPT = "Choose a folder for your models"
PICK_TIMEOUT = 15 * 60

_picking = threading.Lock()


class PickerUnavailable(Exception):
    pass


def _picker_command() -> Optional[List[str]]:
    system = platform.system()
    if system == "Darwin" and shutil.which("osascript"):
        # "activate" brings the dialog to the front of whatever app is in front.
        return ["osascript", "-e", "activate", "-e", f'POSIX path of (choose folder with prompt "{PROMPT}")']
    if system == "Windows":
        ps = shutil.which("powershell") or shutil.which("pwsh")
        if not ps:
            return None
        script = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                  "Add-Type -AssemblyName System.Windows.Forms; "
                  "$owner = New-Object System.Windows.Forms.Form -Property @{TopMost = $true}; "
                  "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                  f"$d.Description = '{PROMPT}'; $d.ShowNewFolderButton = $true; "
                  "if ($d.ShowDialog($owner) -eq 'OK') { [Console]::Out.Write($d.SelectedPath) }")
        return [ps, "-NoProfile", "-STA", "-Command", script]
    if system == "Linux" and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        if shutil.which("zenity"):
            return ["zenity", "--file-selection", "--directory", f"--title={PROMPT}"]
        if shutil.which("kdialog"):
            return ["kdialog", "--getexistingdirectory", os.path.expanduser("~"), "--title", PROMPT]
    return None


def picker_available() -> bool:
    """Can this computer show a folder dialog? (A server without a screen can't.)"""
    return _picker_command() is not None


def pick_folder() -> Optional[str]:
    """Show the folder dialog and wait for the person at this computer. The chosen folder, or None if they cancelled.
    Raises PickerUnavailable when there's no dialog to show, RuntimeError when one is already open."""
    cmd = _picker_command()
    if not cmd:
        raise PickerUnavailable("This computer can't show a folder picker.")
    if not _picking.acquire(blocking=False):
        raise RuntimeError("A folder picker is already open on this computer.")
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=PICK_TIMEOUT)
    except subprocess.TimeoutExpired:
        return None
    finally:
        _picking.release()
    out = res.stdout.decode("utf-8", errors="replace").strip()
    if res.returncode != 0 or not out:
        return None  # cancelled (osascript -128, zenity 1, empty PowerShell output)
    path = os.path.abspath(out)
    return path.rstrip("/\\") or path


def _yaml_file() -> str:
    default = extra_model_paths_files().get("default")
    if not default:
        raise PathValidationError("Couldn't find ComfyUI's folder to write extra_model_paths.yaml.")
    return default


def add_folder(path: str) -> Dict[str, Any]:
    """Add ``path`` (chosen in the dialog) as a models folder: a new section of ComfyUI's extra_model_paths.yaml, and
    registered with ComfyUI now. -> {"path", "file", "added": False if it was already there}."""
    import yaml

    path = validate_user_root(path)
    if is_forbidden_write_root(path):
        raise PathValidationError("That folder is inside ComfyUI's own folders. Choose another one.")
    file = _yaml_file()
    text = ""
    if os.path.isfile(file):
        with open(file, "r", encoding="utf-8") as fh:
            text = fh.read()
    try:
        data = yaml.safe_load(text) if text.strip() else {}
    except yaml.YAMLError as e:
        raise PathValidationError(f"{os.path.basename(file)} can't be read ({e.__class__.__name__}). Fix it, or add the "
                                  "folder by hand.") from e
    data = data if isinstance(data, dict) else {}
    already = any(isinstance(conf, dict) and isinstance(conf.get("base_path"), str)
                  and _norm(os.path.expanduser(conf["base_path"])) == _norm(path) for conf in data.values())
    if not already:
        name, n = "civicomfy", 2
        while name in data:
            name, n = f"civicomfy_{n}", n + 1
        section = "\n".join([f"{name}:", f"  base_path: {json.dumps(path, ensure_ascii=False)}", "  is_default: true",
                             *[f"  {f}: {f}" for f in MODEL_PATH_FOLDERS]]) + "\n"
        sep = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
        new_text = text + sep + "# Added by Civicomfy (Settings -> Folders)\n" + section
        yaml.safe_load(new_text)  # still valid before it's written
        tmp = file + ".civicomfy.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(new_text)
        os.replace(tmp, file)
        log.info("[Civicomfy] Added %s to %s.", path, file)
    known = set(_registered_folder_keys())
    for folder in MODEL_PATH_FOLDERS:
        if folder in known:
            folder_paths.add_model_folder_path(folder, os.path.join(path, folder), is_default=True)
    clear_installed_cache()
    return {"path": path, "file": file, "added": not already}


def chosen_folder() -> Optional[str]:
    """The folder last added with "Choose folder…": the last civicomfy* section of ComfyUI's extra_model_paths.yaml."""
    import yaml
    try:
        file = _yaml_file()
        with open(file, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    except (OSError, PathValidationError, yaml.YAMLError):
        return None
    if not isinstance(data, dict):
        return None
    found = None
    for name, conf in data.items():
        if str(name).startswith("civicomfy") and isinstance(conf, dict) and isinstance(conf.get("base_path"), str):
            found = os.path.abspath(os.path.expanduser(conf["base_path"]))
    return found


def restore_chosen_default() -> Optional[str]:
    """Put the chosen folder first again at startup. ComfyUI reads its own extra_model_paths.yaml before the files an
    app passes with --extra-model-paths-config (Comfy Desktop's), and the last is_default wins, so without this new
    downloads would go back to the app's folder after a restart. Returns the folder, or None."""
    path = chosen_folder()
    if not path or is_forbidden_write_root(path):
        return None
    known = set(_registered_folder_keys())
    for folder in MODEL_PATH_FOLDERS:
        if folder in known:
            folder_paths.add_model_folder_path(folder, os.path.join(path, folder), is_default=True)
    return path
