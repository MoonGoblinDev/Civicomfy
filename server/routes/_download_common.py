# ================================================
# File: server/routes/_download_common.py
# ================================================
"""Shared pieces of the download routes (POST /civitai/download and POST /civicomfy/download_files):
building a Civitai download_info, validating the target, checking for existing files and queueing."""
import logging
import os
import re
from typing import Any, Dict, Optional

from ...api.civitai import resize_cdn_url
from ...config import (
    ALLOWED_MODEL_EXTENSIONS,
    DEFAULT_CONNECTIONS,
    MAX_CONNECTIONS,
    MIN_CONNECTIONS,
)
from ...utils.helpers import (
    PathValidationError,
    default_extension_for_file,
    ensure_contained,
    resolve_download_target,
    sanitize_filename,
)

logger = logging.getLogger("civicomfy")

_SHA256_RE = re.compile(r"[0-9A-Fa-f]{64}")


class ItemError(Exception):
    """A request/item failure with the HTTP status to report. `message` is short; `details` explains."""

    def __init__(self, status: int, message: str, details: Any = None, retry_after: Optional[int] = None):
        super().__init__(message)
        self.status = int(status)
        self.message = message
        self.details = details if details is not None else message
        self.retry_after = retry_after


# ---------------------------------------------------------------------------
# Small parsers
# ---------------------------------------------------------------------------
def optional_int(value, name: str) -> Optional[int]:
    """None/""/null -> None; positive int or digit string -> int; anything else -> ItemError(400)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ItemError(400, f"Invalid '{name}' value")
    if isinstance(value, int):
        if value > 0:
            return value
        raise ItemError(400, f"Invalid '{name}' value: {value}")
    s = str(value).strip()
    if s.isdigit() and int(s) > 0:
        return int(s)
    raise ItemError(400, f"Invalid '{name}' value: {s[:40]}")


def as_bool(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def clamp_connections(value) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = DEFAULT_CONNECTIONS
    return max(MIN_CONNECTIONS, min(MAX_CONNECTIONS, n))


def valid_sha256(value: Any) -> Optional[str]:
    """The value if it is a 64-char hex digest (stripped), else None."""
    if isinstance(value, str) and _SHA256_RE.fullmatch(value.strip()):
        return value.strip()
    return None


def civitai_file_sha256(file_obj: Dict[str, Any]) -> Optional[str]:
    hashes = file_obj.get("hashes") if isinstance(file_obj, dict) else None
    return valid_sha256(hashes.get("SHA256")) if isinstance(hashes, dict) else None


def size_kb_to_bytes(size_kb: Any) -> int:
    return int(size_kb * 1024) if isinstance(size_kb, (int, float)) and size_kb > 0 else 0


# ---------------------------------------------------------------------------
# Filenames / display helpers
# ---------------------------------------------------------------------------
def build_filename(api_filename: str, custom_filename: str = "", default_ext: str = ".safetensors") -> str:
    """Sanitized final filename with an allowed extension. A custom name with a disallowed extension is
    refused (ItemError 400); an API name without a model extension gets `default_ext` appended."""
    if custom_filename:
        safe = sanitize_filename(custom_filename)
        base, ext = os.path.splitext(safe)
        if not ext:
            ext = default_ext
        elif ext.lower() not in ALLOWED_MODEL_EXTENSIONS:
            raise ItemError(400, f"File extension '{ext}' is not allowed. "
                                 f"Allowed: {', '.join(sorted(ALLOWED_MODEL_EXTENSIONS))}")
        return base + ext

    safe = sanitize_filename(api_filename)
    _base, ext = os.path.splitext(safe)
    if ext.lower() not in ALLOWED_MODEL_EXTENSIONS:
        safe = safe + default_ext
    return safe


def build_civitai_filename(primary_file: dict, custom_filename: str, model_id, version_id) -> str:
    file_id = primary_file.get("id")
    api_filename = str(primary_file.get("name") or f"model_{model_id}_ver_{version_id}_file_{file_id or 'unknown'}")
    return build_filename(api_filename, custom_filename, default_extension_for_file(primary_file))


def guess_precision_name(fobj: dict) -> Optional[str]:
    try:
        nm = (fobj.get("name") or "").lower()
        meta = fobj.get("metadata") or {}
        for key in ("precision", "dtype", "fp"):
            val = str(meta.get(key) or "").lower()
            if val:
                return val
        if "fp8" in nm or "int8" in nm or "8bit" in nm or "8-bit" in nm:
            return "fp8"
        if "fp16" in nm or "bf16" in nm or "16bit" in nm or "16-bit" in nm:
            return "fp16"
        if "fp32" in nm or "32bit" in nm or "32-bit" in nm:
            return "fp32"
    except Exception:
        pass
    return None


def pick_thumbnail(version_info: dict):
    """(thumbnail_url, nsfw_level) from the version's images, or (None, None)."""
    images = version_info.get("images")
    if not isinstance(images, list):
        return None, None
    valid = [img for img in images if isinstance(img, dict) and isinstance(img.get("url"), str) and img.get("url")]
    valid.sort(key=lambda x: x.get("index", 0) if isinstance(x.get("index"), int) else 0)
    img = (next((i for i in valid if i.get("type") == "image" and "/width=" in i["url"]), None)
           or next((i for i in valid if i.get("type") == "image"), None)
           or (valid[0] if valid else None))
    if not img:
        return None, None
    try:
        lvl = img.get("nsfwLevel")
        nsfw_level = int(lvl) if lvl is not None else None
    except (TypeError, ValueError):
        nsfw_level = None
    # REST image URLs point at the full-size original; ask the CDN for a small still instead.
    url = resize_cdn_url(img["url"], width=450, poster=img.get("type") == "video")
    return url, nsfw_level


# ---------------------------------------------------------------------------
# Civitai download_info
# ---------------------------------------------------------------------------
def build_civitai_download(resolved: Dict[str, Any], *, folder: str, primary_file: Optional[dict] = None,
                           model_url_or_id: Any = None, req_version_id: Optional[int] = None,
                           custom_filename: str = "", subdir: Any = None, save_root: Optional[str] = None,
                           num_connections: int = DEFAULT_CONNECTIONS, force_redownload: bool = False,
                           api_key: Optional[str] = None, civitai_host: Optional[str] = None) -> Dict[str, Any]:
    """Build the download for one Civitai file of a resolved version (see server.utils.resolve_civitai_model).

    Returns {"info": download_info, "target": resolve_download_target(...), "filename", "size_bytes",
    "size_kb", "display": {...}}. Raises ItemError (404 no URL, 400 bad filename / location).
    Nothing is created on disk."""
    model_info = resolved.get("model_info") or {}
    version_info = resolved.get("version_info") or {}
    primary_file = primary_file if isinstance(primary_file, dict) else (resolved.get("primary_file") or {})
    target_model_id = resolved.get("target_model_id")
    target_version_id = resolved.get("target_version_id")

    download_url = primary_file.get("downloadUrl") if isinstance(primary_file, dict) else None
    if not download_url:
        raise ItemError(404, "No downloadable file",
                        f"Version {target_version_id} has no file with a download URL.")

    try:
        final_filename = build_civitai_filename(primary_file, custom_filename, target_model_id, target_version_id)
        target = resolve_download_target(folder, final_filename, save_root=save_root, subdir=subdir)
    except PathValidationError as e:
        raise ItemError(400, "Invalid download location", str(e))
    except ItemError as e:
        raise ItemError(400, "Invalid download location", e.message)

    api_size_kb = primary_file.get("sizeKB")
    api_size_bytes = size_kb_to_bytes(api_size_kb)
    model_name = (model_info.get("name")
                  or (version_info.get("model") or {}).get("name")
                  or f"Model {target_model_id}")
    version_name = version_info.get("name") or "Unknown Version"
    thumbnail_url, thumbnail_nsfw_level = pick_thumbnail(version_info)
    primary_meta = primary_file.get("metadata") or {}

    download_info = {
        # Core download params
        "url": download_url,
        "output_path": target["output_path"],
        "num_connections": num_connections,
        "known_size": api_size_bytes or None,
        "api_key": api_key,  # memory only; the manager must not persist or log it
        "expected_sha256": civitai_file_sha256(primary_file),
        "civitai_host": civitai_host,
        # Retry/context fields
        "model_url_or_id": model_url_or_id,
        "model_version_id": req_version_id,
        "custom_filename": custom_filename,
        "force_redownload": force_redownload,
        # UI display info
        "filename": final_filename,
        "model_name": model_name,
        "version_name": version_name,
        "thumbnail": thumbnail_url,
        "thumbnail_nsfw_level": thumbnail_nsfw_level,
        "model_type": target["folder"],
        "file_precision": guess_precision_name(primary_file),
        "file_model_size": primary_meta.get("size"),
        "file_format": primary_meta.get("format"),
        # Metadata for .cminfo.json and preview
        "civitai_model_id": target_model_id,
        "civitai_version_id": target_version_id,
        "civitai_file_id": primary_file.get("id"),
        "civitai_model_info": model_info,
        "civitai_version_info": version_info,
        "civitai_primary_file": primary_file,
    }
    return {
        "info": download_info,
        "target": target,
        "filename": final_filename,
        "size_bytes": api_size_bytes,
        "size_kb": api_size_kb,
        "display": {
            "filename": final_filename,
            "model_name": model_name,
            "version_name": version_name,
            "thumbnail": thumbnail_url,
            "thumbnail_nsfw_level": thumbnail_nsfw_level,
            "path": target["output_path"],
            "size_kb": api_size_kb or None,
        },
    }


# ---------------------------------------------------------------------------
# Disk + queue
# ---------------------------------------------------------------------------
def prepare_output_dir(target: Dict[str, str]) -> None:
    """Create the output dir and re-check containment (symlinks are resolvable now). Raises ItemError."""
    try:
        os.makedirs(target["output_dir"], exist_ok=True)
        ensure_contained(target["root"], target["output_path"])
    except PathValidationError as e:
        raise ItemError(400, "Invalid download location", str(e))
    except OSError as e:
        raise ItemError(500, "Could not create the download directory", str(e))


def queue_download_info(download_manager, download_info: Dict[str, Any]) -> Dict[str, Any]:
    """Queue through the manager. Returns {"ok": True, "download_id"} or
    {"ok": False, "status", "error", "details", "existing_download_id"}."""
    queue_fn = getattr(download_manager, "queue_download", None) or download_manager.add_to_queue
    try:
        result = queue_fn(download_info)
    except ValueError as e:  # add_to_queue raises DuplicateDownloadError (a ValueError) on duplicates
        return {"ok": False, "status": 409, "error": str(e) or "Download refused", "details": None,
                "existing_download_id": None}
    if isinstance(result, dict):
        if not result.get("success", bool(result.get("download_id"))):
            status = result.get("status_code")
            status = status if isinstance(status, int) and 400 <= status <= 599 else 409
            return {"ok": False, "status": status, "error": result.get("error") or "Download refused",
                    "details": result.get("details"), "existing_download_id": result.get("existing_download_id")}
        download_id = result.get("download_id") or result.get("id")
    else:
        download_id = result
    if not download_id:
        return {"ok": False, "status": 500, "error": "Failed to queue download", "details": None,
                "existing_download_id": None}
    return {"ok": True, "download_id": download_id}
