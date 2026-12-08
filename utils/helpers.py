# ================================================
# File: utils/helpers.py
# ================================================
"""Input parsing, file selection and (security-critical) download path resolution.

Path rules (see the audit, "Arbitrary file write through model_type"):
  * `model_type` is resolved to a folder key with `resolve_model_type_folder`; anything that is not a known
    folder, a Civitai ModelType or a legacy key is refused.
  * Output dirs only come from the allowed roots of that folder: folder_paths roots, <global root>/<folder>,
    <models_dir>/<folder> and custom roots registered for the folder. A root inside (or containing) ComfyUI's
    custom_nodes / user / input / output / temp dirs is never used.
  * Every subdir component is sanitized; the realpath of the final file must stay inside the realpath of the root.
  * Only extensions in `ALLOWED_MODEL_EXTENSIONS` may be written.
"""
import json
import logging
import os
import re
import threading
import time
import urllib.parse
from typing import Any, Dict, Iterable, List, Optional, Tuple

import folder_paths

from ..config import (
    PLUGIN_ROOT,
    MODEL_TYPE_DIRS,
    CIVITAI_TYPE_FOLDERS,
    LEGACY_MODEL_TYPE_ALIASES,
    EXCLUDED_FOLDER_KEYS,
    DEFAULT_MODEL_FOLDER,
    MOTION_FOLDER,
    DETECTION_FOLDER,
    ALLOWED_MODEL_EXTENSIONS,
    FORMAT_DEFAULT_EXTENSIONS,
    CUSTOM_ROOTS_FILE,
    ROOT_SETTINGS_FILE,
    FILE_TYPE_FOLDERS,
    LEGACY_FOLDER_ALIASES,
    FIND_INSTALLED_MAX_DEPTH,
    FIND_INSTALLED_MAX_ENTRIES,
    FIND_INSTALLED_CACHE_SECONDS,
)

logger = logging.getLogger("civicomfy")

GLOBAL_ROOT_KEY = "global_default_root"

# Folder names that only exist as legacy aliases of another folder_paths key.
_LEGACY_DIR_NAMES = {"unet": "diffusion_models", "clip": "text_encoders"}

_SAFE_FOLDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._+-]{0,127}$")


class PathValidationError(ValueError):
    """Raised when a requested path / model type / filename is not allowed. Message is user-facing."""


# =====================================================================
# Generic path helpers
# =====================================================================

def _norm(path: str) -> str:
    """realpath + normcase, for comparisons."""
    return os.path.normcase(os.path.realpath(path))


def is_within(directory: str, target: str) -> bool:
    """True if realpath(target) is directory or inside it (both realpath'd)."""
    try:
        d = _norm(directory)
        t = _norm(target)
        return os.path.commonpath([d, t]) == d
    except (ValueError, OSError, TypeError):
        return False


def _models_dir() -> str:
    models_dir = getattr(folder_paths, "models_dir", None)
    if not models_dir:
        models_dir = os.path.join(getattr(folder_paths, "base_path", os.getcwd()), "models")
    return os.path.abspath(models_dir)


def _safe_call(fn_name: str) -> Optional[str]:
    fn = getattr(folder_paths, fn_name, None)
    if not callable(fn):
        return None
    try:
        value = fn()
        return value if isinstance(value, str) and value else None
    except Exception:
        return None


def get_forbidden_dirs() -> List[str]:
    """ComfyUI dirs we never write into: custom_nodes (all), user, input, output, temp, and this plugin."""
    dirs: List[str] = []
    base = getattr(folder_paths, "base_path", None)
    if base:
        dirs.append(os.path.join(base, "custom_nodes"))
    try:
        dirs.extend(folder_paths.get_folder_paths("custom_nodes"))
    except Exception:
        pass
    for fn in ("get_user_directory", "get_input_directory", "get_output_directory", "get_temp_directory"):
        d = _safe_call(fn)
        if d:
            dirs.append(d)
    dirs.append(PLUGIN_ROOT)
    seen, out = set(), []
    for d in dirs:
        if isinstance(d, str) and d:
            n = _norm(d)
            if n not in seen:
                seen.add(n)
                out.append(n)
    return out


def _custom_nodes_dirs() -> List[str]:
    dirs = []
    base = getattr(folder_paths, "base_path", None)
    if base:
        dirs.append(os.path.join(base, "custom_nodes"))
    try:
        dirs.extend(folder_paths.get_folder_paths("custom_nodes"))
    except Exception:
        pass
    return [_norm(d) for d in dirs if isinstance(d, str) and d]


def is_forbidden_write_root(root: str) -> bool:
    """A directory we must not use as a download root: inside a forbidden dir, or containing one
    (e.g. the ComfyUI base dir, which contains custom_nodes)."""
    if not root or not isinstance(root, str) or "\x00" in root:
        return True
    for f in get_forbidden_dirs():
        if is_within(f, root) or is_within(root, f):
            return True
    return False


# System locations refused as user-supplied roots (create_root / global_root).
_SYSTEM_EXACT = ["/", "/usr", "/usr/local", "/var", "/opt", "/home", "/Users", "/Volumes", "/mnt", "/media",
                 "/private", "/root", "/srv", "/tmp", "/private/tmp", "/Applications", "/Library"]
_SYSTEM_TREES = ["/etc", "/bin", "/sbin", "/usr/bin", "/usr/sbin", "/usr/lib", "/usr/libexec", "/usr/share",
                 "/lib", "/lib32", "/lib64", "/boot", "/dev", "/proc", "/sys", "/System", "/private/etc",
                 "/private/var/db", "/var/lib", "/var/log", "/Library/LaunchAgents", "/Library/LaunchDaemons"]
_HOME_PRIVATE = [".ssh", ".gnupg", ".aws", ".kube", ".docker", ".config", os.path.join("Library", "LaunchAgents")]


def _windows_system_paths() -> Tuple[List[str], List[str]]:
    exact, trees = [], []
    if os.name != "nt":
        return exact, trees
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        exact.append(f"{letter}:\\")
    for env in ("SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
        v = os.environ.get(env)
        if v:
            trees.append(v)
    trees.extend(["C:\\Windows", "C:\\Program Files", "C:\\Program Files (x86)"])
    return exact, trees


def validate_user_root(path: str) -> str:
    """Validate a user-supplied root (custom root / global root). Returns the absolute path or raises
    PathValidationError. Requires an absolute path; refuses system dirs, the home dir itself, sensitive
    home dot-dirs and anything inside ComfyUI's custom_nodes/user/input/output/temp dirs."""
    if not isinstance(path, str):
        raise PathValidationError("Path must be a string")
    raw = os.path.expanduser(path.strip())
    if not raw:
        raise PathValidationError("Missing 'path'")
    if "\x00" in raw:
        raise PathValidationError("Invalid path")
    if not os.path.isabs(raw):
        raise PathValidationError("Path must be absolute")
    abs_path = os.path.abspath(raw)
    real = _norm(abs_path)

    exact_win, trees_win = _windows_system_paths()
    for p in _SYSTEM_EXACT + exact_win:
        if real == _norm(p) or real == os.path.normcase(os.path.abspath(p)):
            raise PathValidationError(f"Refusing system directory: {abs_path}")
    for p in _SYSTEM_TREES + trees_win:
        if is_within(p, real) or is_within(os.path.abspath(p), abs_path):
            raise PathValidationError(f"Refusing system directory: {abs_path}")

    home = os.path.expanduser("~")
    if home and home != "~":
        if real == _norm(home):
            raise PathValidationError("Refusing the home directory itself; choose a folder inside it")
        for sub in _HOME_PRIVATE:
            if is_within(os.path.join(home, sub), real):
                raise PathValidationError(f"Refusing private directory: {abs_path}")

    for cn in _custom_nodes_dirs():
        if is_within(cn, real) or real == cn:
            raise PathValidationError("Refusing a path inside ComfyUI's custom_nodes directory")
    for f in get_forbidden_dirs():
        if is_within(f, real):
            raise PathValidationError("Refusing a path inside ComfyUI's own data directories")
    return abs_path


# =====================================================================
# Plugin root settings (global root / custom roots), stored in the plugin dir
# =====================================================================

def _read_json(path: str) -> Dict[str, Any]:
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception as e:
        logger.warning("[Civicomfy] Failed to read %s: %s", os.path.basename(path), e)
    return {}


def _write_json(path: str, data: Dict[str, Any]) -> bool:
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
        return True
    except Exception as e:
        logger.error("[Civicomfy] Failed to write %s: %s", os.path.basename(path), e)
        return False


def load_custom_roots() -> Dict[str, List[str]]:
    data = _read_json(CUSTOM_ROOTS_FILE)
    return {str(k): [str(p) for p in (v or []) if isinstance(p, str)]
            for k, v in data.items() if isinstance(v, list)}


def global_root_source() -> Optional[str]:
    """"env" (CIVICOMFY_MODELS_DIR), "setting" (saved by an earlier version's Settings -> Folders) or None."""
    from .data_dir import ENV_MODELS_DIR
    if os.environ.get(ENV_MODELS_DIR, "").strip():
        return "env"
    raw = _read_json(ROOT_SETTINGS_FILE).get(GLOBAL_ROOT_KEY)
    return "setting" if isinstance(raw, str) and raw.strip() else None


def get_global_default_root() -> Optional[str]:
    """The configured global root, or None: CIVICOMFY_MODELS_DIR (a cloud pod's volume) first, then one an earlier
    version saved in Settings (it can no longer be set over HTTP). An invalid value (e.g. a system dir) is ignored."""
    from .data_dir import ENV_MODELS_DIR
    env = os.environ.get(ENV_MODELS_DIR, "").strip()
    if env:
        try:
            return validate_user_root(os.path.expanduser(env))
        except PathValidationError as e:
            logger.warning("[Civicomfy] Ignoring %s=%r: %s", ENV_MODELS_DIR, env, e)
    raw = _read_json(ROOT_SETTINGS_FILE).get(GLOBAL_ROOT_KEY)
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return validate_user_root(raw)
    except PathValidationError as e:
        logger.warning("[Civicomfy] Ignoring stored global root %r: %s", raw, e)
        return None


def clear_global_default_root() -> bool:
    """Forget the global root an earlier version saved. There's no setter: download folders come from
    extra_model_paths.yaml and CIVICOMFY_MODELS_DIR, set on the server."""
    settings = _read_json(ROOT_SETTINGS_FILE)
    if GLOBAL_ROOT_KEY not in settings:
        return True
    settings.pop(GLOBAL_ROOT_KEY, None)
    return _write_json(ROOT_SETTINGS_FILE, settings)


def _generated_yaml(path: str) -> bool:
    """A file an app writes for itself (Comfy Desktop: "Generated by Comfy Desktop — do not edit manually")."""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            head = fh.read(400).lower()
    except OSError:
        return True
    return "do not edit" in head


def extra_model_paths_files() -> Dict[str, Any]:
    """Where to add a download folder: the extra_model_paths YAML files ComfyUI loaded that a person may edit
    ({"files": [...]}; generated ones such as Comfy Desktop's are left out), and the file ComfyUI always reads if it
    exists ({"default": extra_model_paths.yaml next to ComfyUI's main.py})."""
    files: List[str] = []
    default = None
    try:
        default = os.path.join(os.path.dirname(os.path.realpath(folder_paths.__file__)), "extra_model_paths.yaml")
    except Exception:
        pass
    if default and os.path.isfile(default):
        files.append(default)
    try:
        from comfy.cli_args import args  # type: ignore
        for item in getattr(args, "extra_model_paths_config", None) or []:
            for f in item if isinstance(item, (list, tuple)) else [item]:
                if isinstance(f, str) and os.path.isfile(f):
                    files.append(os.path.abspath(f))
    except Exception:
        pass
    seen, out = set(), []
    for f in files:
        n = _norm(f)
        if n not in seen and not _generated_yaml(f):
            seen.add(n)
            out.append(f)
    return {"files": out, "default": default}


def register_roots_with_comfyui() -> List[str]:
    """Add CIVICOMFY_MODELS_DIR (and a global root or custom roots an earlier version saved) to ComfyUI's own model
    folders, so its loaders list what Civicomfy downloads there. Only folder names ComfyUI already knows; nothing
    forbidden. Call once at startup. Returns the paths added."""
    add = getattr(folder_paths, "add_model_folder_path", None)
    if not callable(add):
        return []
    known = set(_registered_folder_keys())
    added: List[str] = []

    def register(folder: str, path: str) -> None:
        if folder not in known or is_forbidden_write_root(path):
            return
        if _norm(path) in {_norm(p) for p in _registered_paths(folder)}:
            return
        try:
            add(folder, path)
            added.append(path)
        except Exception as e:
            logger.debug("[Civicomfy] Couldn't register %s for %s: %s", path, folder, e)

    root = get_global_default_root()
    if root:
        for folder in get_model_folders():
            register(folder, os.path.join(root, folder))
    for key, paths in load_custom_roots().items():
        folder = resolve_model_type_folder(key)
        if not folder:
            continue
        for p in paths:
            try:
                register(folder, validate_user_root(p))
            except PathValidationError as e:
                logger.warning("[Civicomfy] Ignoring saved folder %r: %s", p, e)
    if added:
        logger.info("[Civicomfy] Added %d download folder(s) to ComfyUI's model folders.", len(added))
    return added


# =====================================================================
# Model type -> folder resolution
# =====================================================================

def _registered_folder_keys() -> List[str]:
    try:
        return list(getattr(folder_paths, "folder_names_and_paths", {}).keys())
    except Exception:
        return []


def _registered_paths(folder: str) -> List[str]:
    fnp = getattr(folder_paths, "folder_names_and_paths", {}) or {}
    if folder not in fnp:
        return []
    try:
        paths = folder_paths.get_folder_paths(folder)
    except Exception:
        return []
    return [os.path.abspath(p) for p in paths if isinstance(p, str) and p]


def _is_safe_folder_name(name: str) -> bool:
    return (isinstance(name, str) and bool(_SAFE_FOLDER_RE.match(name)) and name not in (".", "..")
            and name.lower() not in EXCLUDED_FOLDER_KEYS)


def _folder_known(name: str) -> bool:
    return name in _registered_folder_keys() or os.path.isdir(os.path.join(_models_dir(), name))


def _resolve_placeholder(folder: str) -> str:
    if folder == MOTION_FOLDER:
        return "animatediff_models" if _folder_known("animatediff_models") else "motion_models"
    if folder == DETECTION_FOLDER:
        return "ultralytics" if _folder_known("ultralytics") else "detection"
    return folder


def get_civitai_type_to_folder() -> Dict[str, str]:
    """Civitai ModelType -> folder key (placeholders resolved against the current ComfyUI setup)."""
    return {k: _resolve_placeholder(v) for k, v in CIVITAI_TYPE_FOLDERS.items()}


def get_model_folders() -> List[str]:
    """Folders downloads may target: model folders ComfyUI knows, first-level dirs under models_dir that
    aren't just another key's registered path (e.g. models/unet), and the Civitai type targets. Sorted."""
    folders = set()
    registered_paths = set()
    for key in _registered_folder_keys():
        if not _is_safe_folder_name(key):
            continue
        roots = [p for p in _registered_paths(key) if not is_forbidden_write_root(p)]
        if not roots and _registered_paths(key):
            continue  # every registered path is forbidden (e.g. a node registering its own dir)
        folders.add(key)
        for p in roots:
            registered_paths.add(_norm(p))

    models_dir = _models_dir()
    try:
        entries = os.listdir(models_dir) if os.path.isdir(models_dir) else []
    except OSError:
        entries = []
    lowered = {f.lower() for f in folders}
    for name in entries:
        p = os.path.join(models_dir, name)
        if not os.path.isdir(p) or not _is_safe_folder_name(name):
            continue
        if name in _LEGACY_DIR_NAMES or name.lower() in lowered:
            continue
        if _norm(p) in registered_paths:
            continue  # e.g. models/t2i_adapter (controlnet), models/yolo (ultralytics)
        if is_forbidden_write_root(p):
            continue
        folders.add(name)

    for target in get_civitai_type_to_folder().values():
        if _is_safe_folder_name(target):
            folders.add(target)
    return sorted(folders, key=lambda s: s.lower())


def _normalize_key(value: str) -> str:
    return value.strip().lower().replace(" ", "_").replace("-", "_")


def resolve_model_type_folder(model_type: Any) -> Optional[str]:
    """THE resolver for client-supplied model types. Accepts, in order:
       a folder from `get_model_folders()` (exact, then case-insensitive), a Civitai ModelType name
       (case-insensitive) or a legacy key ("checkpoint", "lora", "unet", ...).
       Returns the folder key, or None if the value is not allowed."""
    if not isinstance(model_type, str):
        return None
    value = model_type.strip()
    if not value or len(value) > 128 or any(c in value for c in "/\\\x00") or value.startswith("."):
        return None

    folders = get_model_folders()
    if value in folders:
        return value

    civitai_map = get_civitai_type_to_folder()
    if value in civitai_map:
        return civitai_map[value]
    lower = value.lower()
    for k, v in civitai_map.items():
        if k.lower() == lower:
            return v

    for f in folders:
        if f.lower() == lower:
            return f

    norm = _normalize_key(value)
    if norm in LEGACY_MODEL_TYPE_ALIASES:
        return _resolve_placeholder(LEGACY_MODEL_TYPE_ALIASES[norm])
    compact = re.sub(r"[^a-z0-9]", "", norm)
    for k, v in LEGACY_MODEL_TYPE_ALIASES.items():
        if re.sub(r"[^a-z0-9]", "", k) == compact:
            return _resolve_placeholder(v)
    legacy = MODEL_TYPE_DIRS.get(norm)
    if legacy and legacy[1]:
        return _resolve_placeholder(legacy[1])
    return None


def require_model_type_folder(model_type: Any) -> str:
    folder = resolve_model_type_folder(model_type)
    if not folder:
        raise PathValidationError(f"Unknown or disallowed model type: {str(model_type)[:80]!r}")
    return folder


# Back-compat name: returns the folder key, or the default folder for unknown input.
def get_model_type_folder_name(model_type: str) -> str:
    return resolve_model_type_folder(model_type) or DEFAULT_MODEL_FOLDER


# =====================================================================
# Roots for a folder
# =====================================================================

def _dedupe_roots(paths: Iterable[str]) -> List[str]:
    out, seen = [], set()
    for p in paths:
        if not isinstance(p, str) or not p:
            continue
        ap = os.path.abspath(p)
        n = _norm(ap)
        if n in seen or is_forbidden_write_root(ap):
            continue
        seen.add(n)
        out.append(ap)
    return out


def get_custom_roots_for_folder(folder: str) -> List[str]:
    roots: List[str] = []
    for key, paths in load_custom_roots().items():
        if key == folder or resolve_model_type_folder(key) == folder:
            roots.extend(paths)
    return _dedupe_roots(roots)


def _preferred_registered_path(folder: str) -> Optional[str]:
    paths = [p for p in _registered_paths(folder) if not is_forbidden_write_root(p)]
    if not paths:
        return None
    # On a cloud machine, a folder on a mounted volume (extra_model_paths.yaml -> /workspace, a network volume...)
    # beats ComfyUI's own models/ on the container disk, which goes away with the container.
    from .data_dir import on_volume
    on_vol = [p for p in paths if on_volume(p)]
    if on_vol:
        paths = on_vol
    # Skip legacy dirs ComfyUI lists first (models/unet for diffusion_models).
    for p in paths:
        if os.path.basename(os.path.normpath(p)) not in ("unet", "clip", "t2i_adapter"):
            return p
    return paths[0]


def get_default_root(folder: str) -> str:
    """Where downloads for `folder` go by default: <global root>/<folder>, else ComfyUI's preferred path,
    else <models_dir>/<folder>."""
    global_root = get_global_default_root()
    if global_root:
        candidate = os.path.join(global_root, folder)
        if not is_forbidden_write_root(candidate):
            return os.path.abspath(candidate)
    preferred = _preferred_registered_path(folder)
    if preferred:
        return preferred
    return os.path.abspath(os.path.join(_models_dir(), folder))


def get_allowed_roots(folder: str) -> List[str]:
    """All roots a download for `folder` may be written to (default root first)."""
    candidates = [get_default_root(folder)]
    global_root = get_global_default_root()
    if global_root:
        candidates.append(os.path.join(global_root, folder))
    registered = _registered_paths(folder)
    candidates.extend(registered)
    if not registered:
        candidates.append(os.path.join(_models_dir(), folder))
    candidates.extend(get_custom_roots_for_folder(folder))
    return _dedupe_roots(candidates)


def get_all_allowed_roots() -> List[str]:
    """Every allowed root of every folder (e.g. for an 'open folder' check)."""
    roots: List[str] = []
    for folder in get_model_folders():
        roots.extend(get_allowed_roots(folder))
    return _dedupe_roots(roots)


def match_allowed_root(folder: str, root: str) -> Optional[str]:
    """Return the allowed root of `folder` equal to `root` (compared by realpath), else None."""
    if not isinstance(root, str) or not root.strip() or "\x00" in root:
        return None
    try:
        wanted = _norm(os.path.abspath(os.path.expanduser(root.strip())))
    except (ValueError, OSError):
        return None
    for r in get_allowed_roots(folder):
        if _norm(r) == wanted:
            return r
    return None


def sanitize_subdir(subdir: Any) -> List[str]:
    """Split a client subdir into sanitized components. Raises PathValidationError on traversal or
    absolute paths. Empty input -> []."""
    if subdir is None:
        return []
    if not isinstance(subdir, str):
        raise PathValidationError("Invalid subdirectory")
    s = subdir.strip()
    if not s:
        return []
    if "\x00" in s:
        raise PathValidationError("Invalid subdirectory")
    s = s.replace("\\", "/")
    if s.startswith("/") or re.match(r"^[A-Za-z]:", s):
        raise PathValidationError("Subdirectory must be relative")
    parts = []
    for part in s.split("/"):
        part = part.strip()
        if not part or part == ".":
            continue
        if part == ".." or set(part) == {"."}:
            raise PathValidationError("Subdirectory may not contain '..'")
        safe = sanitize_filename(part, default_filename="folder")
        parts.append(safe)
    if len(parts) > 16:
        raise PathValidationError("Subdirectory is nested too deeply")
    return parts


def ensure_contained(root: str, target: str) -> None:
    if not is_within(root, target):
        raise PathValidationError("Resolved path escapes the allowed directory")
    if is_forbidden_write_root(root):
        raise PathValidationError("Target directory is not allowed")


def resolve_download_target(model_type: Any, filename: str, save_root: Optional[str] = None,
                            subdir: Optional[str] = None) -> Dict[str, str]:
    """Resolve and validate where a download is written. Raises PathValidationError.
       Returns {"folder", "root", "output_dir", "output_path", "filename"}. Does not create anything."""
    folder = require_model_type_folder(model_type)

    if save_root and str(save_root).strip():
        root = match_allowed_root(folder, str(save_root))
        if not root:
            raise PathValidationError(f"save_root is not an allowed root for '{folder}'")
    else:
        root = get_default_root(folder)
        if is_forbidden_write_root(root):
            raise PathValidationError(f"No allowed download directory for '{folder}'")

    if not isinstance(filename, str) or not filename or filename != os.path.basename(filename) \
            or "/" in filename or "\\" in filename or filename in (".", ".."):
        raise PathValidationError("Invalid filename")
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_MODEL_EXTENSIONS:
        raise PathValidationError(
            f"File extension '{ext or '(none)'}' is not allowed. Allowed: {', '.join(sorted(ALLOWED_MODEL_EXTENSIONS))}")

    parts = sanitize_subdir(subdir)
    output_dir = os.path.join(root, *parts) if parts else root
    output_path = os.path.join(output_dir, filename)
    ensure_contained(root, output_dir)
    ensure_contained(root, output_path)
    if os.path.isdir(output_path):
        raise PathValidationError("Target path is a directory")
    return {"folder": folder, "root": root, "output_dir": output_dir,
            "output_path": output_path, "filename": filename}


def get_model_dir(model_type: str) -> str:
    """Back-compat: the default download dir for a model type (default folder for unknown types).
    Does not create the directory."""
    return get_default_root(get_model_type_folder_name(model_type))


def get_model_folder_paths(model_type: str) -> List[str]:
    """Back-compat: allowed roots for a model type ([] for unknown types)."""
    folder = resolve_model_type_folder(model_type)
    return get_allowed_roots(folder) if folder else []


def list_subdirs(root_dir: str, max_depth: int = 6, max_entries: int = 2000) -> List[str]:
    """Relative subdirectory paths under root_dir ("" = root). Bounded by depth and entry count, skips hidden
    dirs and symlinks that leave the root."""
    root_dir = os.path.abspath(root_dir)
    if not os.path.isdir(root_dir):
        return [""]
    rel_dirs = {""}
    root_depth = root_dir.rstrip(os.sep).count(os.sep)
    for current, dirs, _files in os.walk(root_dir, followlinks=False):
        depth = current.rstrip(os.sep).count(os.sep) - root_depth
        keep = []
        for d in sorted(dirs):
            if d.startswith("."):
                continue
            full = os.path.join(current, d)
            if os.path.islink(full) and not is_within(root_dir, full):
                continue
            keep.append(d)
            rel_dirs.add(os.path.relpath(full, root_dir))
            if len(rel_dirs) >= max_entries:
                return sorted(rel_dirs)
        dirs[:] = keep if depth + 1 < max_depth else []
    return sorted(rel_dirs)


# =====================================================================
# Civitai input parsing
# =====================================================================

_CIVITAI_DOMAINS = ("civitai.com", "civitai.red", "civitai.green")


def _is_civitai_hostname(host: str) -> bool:
    host = (host or "").lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in _CIVITAI_DOMAINS)


def _to_int(value: Any) -> Optional[int]:
    try:
        s = str(value).strip()
        return int(s) if s.isdigit() and int(s) > 0 else None
    except (ValueError, TypeError):
        return None


def parse_civitai_input(url_or_id: str) -> Tuple[Optional[int], Optional[int]]:
    """Parse a Civitai URL or ID into (model_id, version_id). Either may be None.
    Accepts civitai.com / .red / .green (any subdomain), with or without scheme:
      /models/123[/slug][?modelVersionId=456], /model-versions/456, /api/download/models/456,
      /api/v1/models/123, /api/v1/model-versions/456, bare numeric model IDs. Other hosts -> (None, None)."""
    if url_or_id is None:
        return None, None
    s = "".join(str(url_or_id).split())  # drop all whitespace (copy/paste artefacts)
    if not s:
        return None, None
    if s.isdigit():
        return _to_int(s), None

    if s.startswith("/"):
        s = "https://civitai.com" + s
    elif not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", s):
        s = "https://" + s
    try:
        parsed = urllib.parse.urlparse(s)
        host = parsed.hostname or ""
    except ValueError:
        return None, None
    if parsed.scheme.lower() not in ("http", "https") or not _is_civitai_hostname(host):
        return None, None

    parts = [p for p in parsed.path.split("/") if p]
    query = urllib.parse.parse_qs(parsed.query)
    model_id: Optional[int] = None
    version_id: Optional[int] = None

    lower = [p.lower() for p in parts]
    if lower[:3] == ["api", "download", "models"] and len(parts) > 3:
        version_id = _to_int(parts[3])
    else:
        if "model-versions" in lower:
            i = lower.index("model-versions")
            if i + 1 < len(parts):
                version_id = _to_int(parts[i + 1])
        elif "models" in lower:
            i = lower.index("models")
            if i + 1 < len(parts):
                model_id = _to_int(parts[i + 1])
    if version_id is None:
        for key in ("modelVersionId", "modelversionid", "versionId"):
            if key in query and query[key]:
                version_id = _to_int(query[key][0])
                if version_id:
                    break
    logger.debug("[Civicomfy] Parsed Civitai input: model=%s version=%s", model_id, version_id)
    return model_id, version_id


# =====================================================================
# Filenames and file selection
# =====================================================================

_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | \
    {f"COM{i}" for i in range(10)} | {f"LPT{i}" for i in range(10)} | \
    {"COM\u00b9", "COM\u00b2", "COM\u00b3", "LPT\u00b9", "LPT\u00b2", "LPT\u00b3"}


def sanitize_filename(filename: str, default_filename: str = "downloaded_model") -> str:
    """Make a single, cross-platform-safe path component: replaces < > : " / \\ | ? * and control chars,
    strips leading/trailing dots/spaces/underscores, avoids Windows reserved names (CON, NUL, COM1, ...)
    and limits the length to 200 chars."""
    if not filename:
        return default_filename
    if isinstance(filename, bytes):
        try:
            filename = filename.decode("utf-8")
        except UnicodeDecodeError:
            return default_filename + "_decode_error"
    filename = str(filename)

    sanitized = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "_", filename)
    sanitized = re.sub(r"[_ ]{2,}", "_", sanitized)
    sanitized = sanitized.strip(". _")

    # Windows reserves e.g. "CON", "con.txt" and "CON.tar.gz" (the part before the first dot).
    stem = sanitized.split(".", 1)[0].rstrip(" ")
    if stem.upper() in _WINDOWS_RESERVED:
        sanitized = "_" + sanitized

    if sanitized in ("", ".", ".."):
        sanitized = default_filename

    max_len = 200
    if len(sanitized) > max_len:
        name_part, ext_part = os.path.splitext(sanitized)
        allowed = max_len - len(ext_part)
        sanitized = sanitized[:max_len] if allowed <= 0 else name_part[:allowed] + ext_part
    return sanitized


def _file_format(file_obj: Dict[str, Any]) -> str:
    """Normalized format: safetensor, pickletensor, gguf, diffusers, onnx, other."""
    meta = file_obj.get("metadata") or {}
    fmt = str(meta.get("format") or "").strip().lower()
    if fmt in ("safetensor", "safetensors"):
        return "safetensor"
    if fmt in ("pickletensor", "gguf", "diffusers", "onnx"):
        return fmt
    name = str(file_obj.get("name") or "").lower()
    ext = os.path.splitext(name)[1]
    if ext in (".safetensors", ".sft"):
        return "safetensor"
    if ext in (".ckpt", ".pt", ".pth", ".bin", ".pt2"):
        return "pickletensor"
    if ext == ".gguf":
        return "gguf"
    if ext == ".onnx":
        return "onnx"
    if fmt:
        return fmt
    return "other"


def default_extension_for_file(file_obj: Optional[Dict[str, Any]]) -> str:
    """Extension to use when a name has none: from the file name, else from metadata.format."""
    if isinstance(file_obj, dict):
        ext = os.path.splitext(str(file_obj.get("name") or ""))[1].lower()
        if ext in ALLOWED_MODEL_EXTENSIONS:
            return ext
        fmt = str((file_obj.get("metadata") or {}).get("format") or "").strip().lower()
        if fmt in FORMAT_DEFAULT_EXTENSIONS:
            return FORMAT_DEFAULT_EXTENSIONS[fmt]
    return ".safetensors"


def _scan_is_dangerous(file_obj: Dict[str, Any]) -> bool:
    for key in ("virusScanResult", "pickleScanResult"):
        if str(file_obj.get(key) or "").strip().lower() == "danger":
            return True
    return False


_FORMAT_RANK = {"safetensor": 0, "gguf": 1, "diffusers": 2, "onnx": 3, "pickletensor": 4}
_TYPE_RANK = {"model": 0, "pruned model": 0, "vae": 1, "text encoder": 1}


def select_primary_file(files: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Pick the best file of a version. Ignores files without downloadUrl and files whose virus/pickle scan
    says "Danger". A primary SafeTensor wins; otherwise ranks by file type (model first), format (SafeTensor,
    GGUF, Diffusers, ONNX, PickleTensor, other), primary flag, pruned size, then clean scans."""
    if not files or not isinstance(files, list):
        return None
    candidates = [f for f in files if isinstance(f, dict) and f.get("downloadUrl") and not _scan_is_dangerous(f)]
    if not candidates:
        return None

    for f in candidates:
        if f.get("primary") and _file_format(f) == "safetensor":
            return f

    def sort_key(f: Dict[str, Any]):
        ftype = str(f.get("type") or "Model").strip().lower()
        meta = f.get("metadata") or {}
        scans_ok = all(str(f.get(k) or "Success").strip().lower() == "success"
                       for k in ("virusScanResult", "pickleScanResult"))
        return (
            _TYPE_RANK.get(ftype, 2),
            _FORMAT_RANK.get(_file_format(f), 5),
            0 if f.get("primary") else 1,
            0 if str(meta.get("size") or "").lower() == "pruned" else 1,
            0 if scans_ok else 1,
        )

    return sorted(candidates, key=sort_key)[0]


# =====================================================================
# Folder suggestion for a file (multi-file versions, Hugging Face repos)
# =====================================================================

# Civitai file types that are never model files we place automatically.
_NON_MODEL_FILE_TYPES = {"config", "workflow", "training data", "archive"}
# Civitai file types that are "the model itself": the caller decides (catalog main_folder / model type).
_MAIN_FILE_TYPES = {"model", "pruned model"}

_RE_LORA = re.compile(r"(?<![a-z])(lora|lycoris|locon|dora)(?![a-z])|(?<![a-z])rank[_-]?\d+(?![a-z])")
_RE_VAE = re.compile(r"(?<![a-z])vae(?![a-z])")
_RE_TAESD = re.compile(r"(?<![a-z])tae(sd|sdxl|sd3|f1|f2|w|hv|ltx|qwen)?(?![a-z])|^taesd|^taef1")
_RE_CLIP_VISION = re.compile(r"clip[_-]?vision|sigclip|siglip|(?<![a-z])vision[_-]?encoder")
_RE_TEXT_ENCODER = re.compile(
    r"umt5|(?<![a-z])t5[_-]?(xxl|xl|base|large|v1)|(?<![a-z])t5xxl|clip[_-]?[lg](?![a-z0-9])|"
    r"(?<![a-z])clip[_-]?[lg][_-]|qwen[_-]?\d+(\.\d+)?[_-]?vl|qwen\d*(\.\d+)?vl|qwen[_-]?\d+(\.\d+)?[_-]\d+(\.\d+)?b|"
    r"qwen[_-]?\d+(\.\d+)?[_-]?\d*(\.\d+)?b(?![a-z])|gemma|llava|mistral|byt5|llama|(?<![a-z])phi[_-]?\d|"
    r"text[_-]?encoder|(?<![a-z])mt5|(?<![a-z])glm[_-]?\d|(?<![a-z])ministral"
)
_RE_UPSCALE = re.compile(r"upscal|upsampl|^[1-8]x|esrgan|swinir|ultrasharp|nmkd|siax|remacri|"
                         r"(?<![a-z])(hat|dat)[_-]")
_RE_PROMPT_LLM = re.compile(r"prompt[_-]?(upsampl|enhanc|rewrit|expan)")
_RE_LATENT_UPSCALE = re.compile(r"latent|spatial|temporal|(?<![a-z])ltx|hunyuanvideo|hunyuan_video|wan")
_RE_CONTROLNET = re.compile(r"control[_-]?net|t2i[_-]?adapter")
_RE_MODEL_PATCH = re.compile(r"diffsynth|fun[_-]?control[_-]?net|(?<![a-z])lllite|model[_-]?patch")
_RE_AUDIO_ENCODER = re.compile(r"wav2vec|whisper|(?<![a-z])hubert|audio[_-]?encoder")


def _known_folder(name: Optional[str], folders: Iterable[str]) -> Optional[str]:
    """`name` (or its legacy alias target) if it is a known download folder, else None."""
    if not name:
        return None
    folders = list(folders)
    candidates = [name, _LEGACY_DIR_NAMES.get(name, name)]
    for cand in candidates:
        if cand in folders:
            return cand
        low = cand.lower()
        for f in folders:
            if f.lower() == low:
                return f
    return None


def _catalog_main_folder(base_model: Optional[str]) -> Optional[str]:
    if not base_model:
        return None
    try:
        from ..companions.catalog import get_family  # optional (agent K's package)
    except Exception:
        return None
    try:
        fam = get_family(base_model)
    except Exception:
        return None
    if isinstance(fam, dict) and isinstance(fam.get("main_folder"), str):
        return fam["main_folder"]
    return None


def _upscaler_folder(lower_name: str, folders: Iterable[str]) -> Optional[str]:
    if _RE_LATENT_UPSCALE.search(lower_name):
        return _known_folder("latent_upscale_models", folders) or _known_folder("upscale_models", folders)
    return _known_folder("upscale_models", folders)


def suggest_folder_for_path(path: str, file_type: Optional[str] = None, base_model: Optional[str] = None,
                            known_folders: Optional[Iterable[str]] = None) -> Optional[str]:
    """Best ComfyUI folder for a file, or None when we can't tell (the user picks).

    Order: a folder in the path (ComfyUI repackaged repos: split_files/<folder>/<file>, newer repos
    <folder>/<file>); the Civitai file type; the file name (vae, text encoders, clip vision, LoRA, upscalers,
    controlnet, audio encoders). Only returns folders from get_model_folders() (pass `known_folders` to
    reuse one listing for many files)."""
    if not isinstance(path, str) or not path.strip():
        return None
    folders = list(known_folders) if known_folders is not None else get_model_folders()
    norm_path = path.replace("\\", "/").split("?", 1)[0].strip("/")
    parts = [p for p in norm_path.split("/") if p]
    if not parts:
        return None
    name = parts[-1]
    lower = name.lower()
    stem = os.path.splitext(lower)[0]

    # 1. Folder in the path, nearest to the file first (split_files/<folder>/<file>).
    if "split_files" in parts[:-1]:
        i = parts.index("split_files")
        if i + 1 < len(parts) - 1:
            hit = _known_folder(parts[i + 1], folders)
            if hit:
                return hit
    for comp in reversed(parts[:-1]):
        hit = _known_folder(comp, folders)
        if hit and hit not in ("diffusers",):
            return hit

    # 2. Civitai file type.
    ftype = str(file_type or "").strip()
    ftype_low = ftype.lower()
    if ftype_low in _NON_MODEL_FILE_TYPES:
        return None
    if ftype_low == "upscaler":
        return _upscaler_folder(stem, folders)
    if ftype:
        mapped = next((v for k, v in FILE_TYPE_FOLDERS.items() if k.lower() == ftype_low), "__missing__")
        if mapped not in ("__missing__", None):
            return _known_folder(mapped, folders)
    if ftype_low in _MAIN_FILE_TYPES:
        main = _catalog_main_folder(base_model)
        return _known_folder(main, folders) if main else None

    # 3. File name heuristics.
    if _RE_LORA.search(stem):
        return _known_folder("loras", folders)
    if _RE_TAESD.search(stem):
        return _known_folder("vae_approx", folders) or _known_folder("vae", folders)
    if _RE_VAE.search(stem) or stem == "ae":
        return _known_folder("vae", folders)
    if _RE_CLIP_VISION.search(stem):
        return _known_folder("clip_vision", folders)
    if _RE_AUDIO_ENCODER.search(stem):
        return _known_folder("audio_encoders", folders)
    if _RE_PROMPT_LLM.search(stem):
        return _known_folder("text_encoders", folders)
    if _RE_UPSCALE.search(stem):
        return _upscaler_folder(stem, folders)
    if _RE_TEXT_ENCODER.search(stem):
        return _known_folder("text_encoders", folders)
    if _RE_MODEL_PATCH.search(stem):
        return _known_folder("model_patches", folders) or _known_folder("controlnet", folders)
    if _RE_CONTROLNET.search(stem):
        return _known_folder("controlnet", folders)
    if lower.endswith(".gguf"):
        return _known_folder("diffusion_models", folders)
    return None


# =====================================================================
# Installed-file lookup
# =====================================================================

_index_lock = threading.Lock()
_index_cache: Dict[str, Tuple[float, Dict[str, str], Dict[str, str]]] = {}


def _index_root(root: str) -> Tuple[Dict[str, str], Dict[str, str]]:
    """({basename: path}, {lowercased basename: path}) of the files under root (bounded walk, cached briefly).
    Skips hidden dirs and symlinked dirs that leave the root; first match (shallowest, sorted) wins."""
    key = _norm(root)
    now = time.monotonic()
    with _index_lock:
        hit = _index_cache.get(key)
        if hit and now - hit[0] < FIND_INSTALLED_CACHE_SECONDS:
            return hit[1], hit[2]
    exact: Dict[str, str] = {}
    folded: Dict[str, str] = {}
    visited = 0
    if os.path.isdir(root):
        root_depth = root.rstrip(os.sep).count(os.sep)
        for current, dirs, files in os.walk(root, followlinks=True):
            depth = current.rstrip(os.sep).count(os.sep) - root_depth
            for f in sorted(files):
                if f.startswith(".") or f.endswith((".part", ".tmp")):
                    continue
                full = os.path.join(current, f)
                exact.setdefault(f, full)
                folded.setdefault(f.lower(), full)
            visited += len(files) + len(dirs)
            if visited >= FIND_INSTALLED_MAX_ENTRIES:
                logger.debug("[Civicomfy] find_installed: stopped indexing %s after %d entries", root, visited)
                break
            keep = []
            for d in sorted(dirs):
                if d.startswith("."):
                    continue
                keep.append(d)  # read-only: symlinked dirs (external drives) are followed, depth-bounded
            dirs[:] = keep if depth + 1 < FIND_INSTALLED_MAX_DEPTH else []
    with _index_lock:
        _index_cache[key] = (now, exact, folded)
        if len(_index_cache) > 256:
            for k in sorted(_index_cache, key=lambda k: _index_cache[k][0])[:128]:
                _index_cache.pop(k, None)
    return exact, folded


def clear_installed_cache() -> None:
    """Forget cached directory listings (e.g. after a download finished)."""
    with _index_lock:
        _index_cache.clear()
        _roots_cache.clear()


_roots_cache: Dict[str, Tuple[float, Optional[List[str]]]] = {}


def _cached_search_roots(folder: str) -> Optional[List[str]]:
    """Resolved folder -> search roots, cached briefly (resolving folders/roots is the slow part)."""
    now = time.monotonic()
    with _index_lock:
        hit = _roots_cache.get(folder)
        if hit and now - hit[0] < FIND_INSTALLED_CACHE_SECONDS:
            return hit[1]
    resolved = resolve_model_type_folder(folder)
    if not resolved and folder in LEGACY_FOLDER_ALIASES:
        resolved = folder
    roots = _search_roots(resolved) if resolved else None
    with _index_lock:
        if len(_roots_cache) > 256:
            _roots_cache.clear()
        _roots_cache[folder] = (now, roots)
    return roots


def _search_roots(folder: str) -> List[str]:
    """Allowed roots of `folder` plus the roots of its legacy alias (unet <-> diffusion_models,
    clip <-> text_encoders) and <models_dir>/<alias>."""
    names = [folder]
    alias = LEGACY_FOLDER_ALIASES.get(folder)
    if alias:
        names.append(alias)
    roots: List[str] = []
    for name in names:
        if _is_safe_folder_name(name):
            roots.extend(get_allowed_roots(name))
            roots.append(os.path.join(_models_dir(), name))
    out, seen = [], set()
    for r in roots:
        n = _norm(r)
        if n not in seen and os.path.isdir(r):
            seen.add(n)
            out.append(os.path.abspath(r))
    return out


def find_installed(folder: str, filename: str) -> Optional[str]:
    """Path of `filename` if it already exists under any allowed root of `folder` (or of its legacy alias
    folder), searched recursively (bounded depth / entries; listings cached for a few seconds so checking
    ~20 files per request is cheap). Exact name first, then case-insensitive. None if not found."""
    if not isinstance(filename, str) or not filename.strip():
        return None
    name = os.path.basename(filename.replace("\\", "/").strip())
    if not name or name in (".", ".."):
        return None
    if not isinstance(folder, str) or not folder.strip():
        return None
    roots = _cached_search_roots(folder.strip())
    if roots is None:
        return None
    indexes = [_index_root(r) for r in roots]
    for exact, _folded in indexes:
        if name in exact:
            return exact[name]
    low = name.lower()
    for _exact, folded in indexes:
        if low in folded:
            return folded[low]
    return None


def gguf_support_installed() -> bool:
    """True when ComfyUI-GGUF (or a fork) is loaded: it registers the "unet_gguf" folder."""
    try:
        return "unet_gguf" in (getattr(folder_paths, "folder_names_and_paths", {}) or {})
    except Exception:
        return False
