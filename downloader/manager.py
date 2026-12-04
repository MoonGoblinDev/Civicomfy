# ================================================
# File: downloader/manager.py
# ================================================
"""Download queue, active downloads and history.

Locking: ``self.lock`` guards queue / active_downloads / history / in-memory API keys.
No method calls another lock-taking method while holding it (the lock is an RLock only
as a safety net). Network I/O, file I/O (history file, metadata, previews) and calls into
a ChunkDownloader always happen outside the lock.

The Civitai API key and the Hugging Face token live only in memory (``self._api_keys`` /
``self._hf_tokens``); they are never written to download_history.json, never logged and never
returned by ``get_status``.

Sources: ``download_info["source"]`` is "civitai" (default) or "huggingface". Hugging Face
downloads carry ``hf_repo`` / ``hf_revision`` / ``hf_path`` and their ``url`` is the stable
resolve URL (https://huggingface.co/{repo}/resolve/{rev}/{path}); the downloader re-resolves it
to a fresh signed CDN URL on every attempt and retry.
"""
import datetime
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple, TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests

if TYPE_CHECKING:
    from .chunk_downloader import ChunkDownloader

from .. import config as _config
from ..api.civitai import resize_cdn_url

MAX_CONCURRENT_DOWNLOADS = getattr(_config, "MAX_CONCURRENT_DOWNLOADS", 3)
DOWNLOAD_HISTORY_LIMIT = getattr(_config, "DOWNLOAD_HISTORY_LIMIT", 100)
DEFAULT_CONNECTIONS = getattr(_config, "DEFAULT_CONNECTIONS", 4)
METADATA_SUFFIX = getattr(_config, "METADATA_SUFFIX", ".cminfo.json")
PREVIEW_SUFFIX = getattr(_config, "PREVIEW_SUFFIX", ".preview.jpeg")
METADATA_DOWNLOAD_TIMEOUT = getattr(_config, "METADATA_DOWNLOAD_TIMEOUT", 20)
PLUGIN_ROOT = getattr(_config, "PLUGIN_ROOT", os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

logger = logging.getLogger("civicomfy")

try:
    import folder_paths  # type: ignore
    COMFY_PATHS_AVAILABLE = True
except ImportError:
    folder_paths = None
    COMFY_PATHS_AVAILABLE = False

HISTORY_FILE_PATH = os.path.join(PLUGIN_ROOT, "download_history.json")
HISTORY_FILE_FORMAT = 2
MAX_CONNECTIONS = 16
ACTIVE_STATUSES = ("starting", "downloading")
TERMINAL_STATUSES = ("completed", "failed", "cancelled")
PREVIEW_WIDTH = 450
MAX_PREVIEW_BYTES = 20 * 1024 * 1024

# Never sent to the UI by /civitai/status.
_UI_EXCLUDED_KEYS = frozenset({
    "downloader_instance", "api_key", "hf_token", "civitai_model_info", "civitai_version_info", "civitai_primary_file",
    "url", "output_path", "custom_filename", "model_url_or_id", "cancel_requested", "cancel_reason",
})

# Keys copied into a history record (plus slimmed civitai_* dicts, see _make_history_record).
HISTORY_RECORD_KEYS = (
    "id", "status", "progress", "speed", "error",
    "filename", "model_name", "version_name", "thumbnail", "thumbnail_nsfw_level",
    "known_size", "file_size", "added_time", "start_time", "end_time", "connection_type",
    "file_format", "file_precision", "file_model_size",
    # needed by retry / open folder
    "url", "output_path", "num_connections", "model_url_or_id", "model_version_id", "model_type",
    "custom_filename", "force_redownload", "civitai_model_id", "civitai_version_id", "civitai_file_id",
    "civitai_host", "expected_sha256", "sha256",
    "source", "hf_repo", "hf_revision", "hf_path",
)
# Secrets that must never reach the history file, the log or the UI.
_SECRET_KEYS = ("api_key", "hf_token")
SOURCE_CIVITAI = "civitai"
SOURCE_HF = "huggingface"

# Keys of a history record that a retry copies into the new queue entry.
_RETRY_KEYS = (
    "url", "output_path", "num_connections", "known_size", "expected_sha256",
    "filename", "model_name", "version_name", "thumbnail", "thumbnail_nsfw_level",
    "model_type", "model_url_or_id", "model_version_id", "custom_filename",
    "file_format", "file_precision", "file_model_size",
    "civitai_model_id", "civitai_version_id", "civitai_file_id", "civitai_host",
    "civitai_model_info", "civitai_version_info", "civitai_primary_file",
    "source", "hf_repo", "hf_revision", "hf_path",
)

_RETRY_HOSTS = ("civitai.red", "civitai.com")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class DuplicateDownloadError(ValueError):
    """Raised by add_to_queue when the target path is already queued or downloading."""


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _target_key(path: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def _strip_token(url: Optional[str]) -> Optional[str]:
    """Removes a ?token= API key from a URL before it is stored or logged."""
    if not isinstance(url, str) or "token=" not in url.lower():
        return url
    try:
        parts = urlsplit(url)
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k.lower() != "token"]
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
    except Exception:
        return url


def _is_hf_url(url: Any) -> bool:
    try:
        from ..api.huggingface import is_hf_host  # type: ignore
    except Exception:
        return False
    return isinstance(url, str) and is_hf_host(url)


def _normalize_source(value: Any, url: Any = None) -> str:
    """'civitai' | 'huggingface'. Unknown/missing: inferred from the URL (huggingface.co -> HF)."""
    v = value.strip().lower() if isinstance(value, str) else ""
    if v in ("huggingface", "hf", "hugging_face", "hugging face"):
        return SOURCE_HF
    if v == SOURCE_CIVITAI:
        return SOURCE_CIVITAI
    return SOURCE_HF if _is_hf_url(url) else SOURCE_CIVITAI


def _normalize_sha256(value: Any) -> Optional[str]:
    if isinstance(value, str) and _SHA256_RE.match(value.strip()):
        return value.strip().lower()
    return None


def _pick(d: Any, keys) -> Dict[str, Any]:
    if not isinstance(d, dict):
        return {}
    return {k: d[k] for k in keys if k in d}


def _slim_model_info(info: Any) -> Dict[str, Any]:
    slim = _pick(info, ("id", "name", "type", "nsfw", "poi", "allowNoCredit", "allowCommercialUse",
                        "allowDerivatives", "allowDifferentLicense", "tags", "stats"))
    if isinstance(info, dict) and isinstance(info.get("creator"), dict):
        slim["creator"] = _pick(info["creator"], ("username",))
    return slim


def _slim_version_info(info: Any) -> Dict[str, Any]:
    slim = _pick(info, ("id", "modelId", "name", "baseModel", "baseModelType", "earlyAccessDeadline",
                        "publishedAt", "updatedAt", "status", "trainedWords", "stats"))
    if isinstance(info, dict):
        if isinstance(info.get("model"), dict):
            slim["model"] = _pick(info["model"], ("name", "type", "nsfw", "poi"))
        if isinstance(info.get("images"), list):
            slim["images"] = [_pick(img, ("url", "type", "nsfwLevel", "index", "width", "height"))
                              for img in info["images"][:3] if isinstance(img, dict)]
    return slim


def _slim_primary_file(info: Any) -> Dict[str, Any]:
    slim = _pick(info, ("id", "name", "sizeKB", "type", "primary", "metadata", "hashes"))
    if isinstance(info, dict) and info.get("downloadUrl"):
        slim["downloadUrl"] = _strip_token(info.get("downloadUrl"))
    return slim


def _make_history_record(info: Dict[str, Any]) -> Dict[str, Any]:
    """Slim, JSON-safe copy of a download entry for history (no API key, no descriptions)."""
    record = {k: info.get(k) for k in HISTORY_RECORD_KEYS if k in info}  # whitelist: no secrets
    record["url"] = _strip_token(record.get("url"))
    record["source"] = _normalize_source(info.get("source"), info.get("url"))
    if record["source"] != SOURCE_HF:
        for key in ("hf_repo", "hf_revision", "hf_path"):
            record.pop(key, None)
    record["civitai_model_info"] = _slim_model_info(info.get("civitai_model_info"))
    record["civitai_version_info"] = _slim_version_info(info.get("civitai_version_info"))
    record["civitai_primary_file"] = _slim_primary_file(info.get("civitai_primary_file"))
    if not record.get("expected_sha256"):
        hashes = record["civitai_primary_file"].get("hashes") or {}
        sha = _normalize_sha256(hashes.get("SHA256") if isinstance(hashes, dict) else None)
        if sha:
            record["expected_sha256"] = sha
    record["speed"] = 0
    if not record.get("end_time"):
        record["end_time"] = _now_iso()
    status = record.get("status")
    if status not in TERMINAL_STATUSES:
        record["status"] = "failed"
        record["error"] = record.get("error") or "Interrupted: ComfyUI stopped during the download."
    elif status != "completed" and not record.get("error"):
        record["error"] = f"Finished with status '{status}'."
    return record


class DownloadManager:
    """Manages a queue of downloads, running them concurrently and saving metadata."""

    def __init__(self, max_concurrent: int = MAX_CONCURRENT_DOWNLOADS,
                 history_file: Optional[str] = None, start: bool = True):
        self.queue: List[Dict[str, Any]] = []
        self.active_downloads: Dict[str, Dict[str, Any]] = {}
        self.history: List[Dict[str, Any]] = []
        self.lock = threading.RLock()
        self.max_concurrent: int = max(1, int(max_concurrent or 1))
        self.running: bool = True
        self.history_file = history_file or HISTORY_FILE_PATH

        self._api_keys: Dict[str, str] = {}               # download_id -> Civitai key, memory only
        self._hf_tokens: Dict[str, str] = {}              # download_id -> HF token, memory only
        self._in_flight: Dict[str, Dict[str, Any]] = {}   # download_id -> {"record", "temp_paths"}
        self._wake = threading.Event()
        self._history_write_lock = threading.Lock()
        self._history_version = 0
        self._history_written_version = 0

        stale_temp_paths = self._load_history_from_file()
        self._cleanup_stale_temp_paths(stale_temp_paths)
        if self._history_version > self._history_written_version:
            self._flush_history()

        self._process_thread = threading.Thread(target=self._process_queue, daemon=True, name="civicomfy-queue")
        if start:
            logger.info("Civicomfy download manager started (max concurrent: %d).", self.max_concurrent)
            self._process_thread.start()

    # ------------------------------------------------------------------ queueing
    def queue_download(self, download_info: Dict[str, Any]) -> Dict[str, Any]:
        """Queue a download. Always returns a dict:

        Success::

            {"success": True, "download_id": "dl_...", "status": "queued"}

        Same output path already queued or downloading (route should answer HTTP 409)::

            {"success": False, "error": "<message>", "error_code": "duplicate",
             "status_code": 409, "existing_download_id": "dl_..."}

        Invalid input (route should answer HTTP 400)::

            {"success": False, "error": "<message>", "error_code": "invalid", "status_code": 400}

        ``download_info`` keys used: url (Civitai download URL or Hugging Face resolve URL),
        output_path, num_connections (clamped to 1-16), known_size (bytes, a hint only),
        api_key (Civitai, kept in memory only), expected_sha256, civitai_host, plus the display /
        metadata keys DownloadModel sends (filename, model_name, version_name, thumbnail,
        thumbnail_nsfw_level, model_type, file_*, civitai_model_id/version_id/file_id,
        civitai_model_info/version_info/primary_file).
        Hugging Face: source ("civitai" default | "huggingface"; inferred from a huggingface.co
        url when missing), hf_token (kept in memory only), hf_repo, hf_revision, hf_path.
        The caller's dict is not modified.
        """
        if not isinstance(download_info, dict):
            return {"success": False, "error": "Invalid download request.", "error_code": "invalid", "status_code": 400}
        info = dict(download_info)
        api_key = info.pop("api_key", None)
        hf_token = info.pop("hf_token", None)
        url = info.get("url")
        output_path = info.get("output_path")
        if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
            return {"success": False, "error": "Missing or invalid download URL.", "error_code": "invalid", "status_code": 400}
        if not isinstance(output_path, str) or not output_path.strip():
            return {"success": False, "error": "Missing output path.", "error_code": "invalid", "status_code": 400}

        with self.lock:
            conflict = self._find_conflict_locked(output_path)
            if conflict:
                return self._duplicate_result(conflict, output_path)
            download_id = self._enqueue_locked(info, api_key, hf_token)
        self._wake.set()
        logger.info("Queued %s (id %s).", info.get("filename") or os.path.basename(output_path), download_id)
        return {"success": True, "download_id": download_id, "status": "queued"}

    def add_to_queue(self, download_info: Dict[str, Any]) -> str:
        """Backward-compatible wrapper: returns the new id, raises DuplicateDownloadError/ValueError."""
        result = self.queue_download(download_info)
        if result.get("success"):
            return result["download_id"]
        if result.get("error_code") == "duplicate":
            raise DuplicateDownloadError(result.get("error"))
        raise ValueError(result.get("error"))

    @staticmethod
    def _duplicate_result(existing_id: str, output_path: str) -> Dict[str, Any]:
        return {
            "success": False,
            "error": f"'{os.path.basename(output_path)}' is already queued or downloading to the same location.",
            "error_code": "duplicate",
            "status_code": 409,
            "existing_download_id": existing_id,
        }

    def _find_conflict_locked(self, output_path: str) -> Optional[str]:
        key = _target_key(output_path)
        for item in self.queue:
            if item.get("output_path") and _target_key(item["output_path"]) == key:
                return item.get("id")
        for dl_id, item in self.active_downloads.items():
            if item.get("output_path") and _target_key(item["output_path"]) == key:
                return dl_id
        return None

    def _enqueue_locked(self, info: Dict[str, Any], api_key: Optional[str],
                        hf_token: Optional[str] = None) -> str:
        download_id = f"dl_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"
        try:
            num = int(info.get("num_connections") or DEFAULT_CONNECTIONS)
        except (TypeError, ValueError):
            num = DEFAULT_CONNECTIONS
        known = info.get("known_size")
        info.update({
            "id": download_id,
            "status": "queued",
            "added_time": _now_iso(),
            "progress": 0,
            "speed": 0,
            "error": None,
            "start_time": None,
            "end_time": None,
            "connection_type": "N/A",
            "num_connections": max(1, min(MAX_CONNECTIONS, num)),
            "known_size": int(known) if isinstance(known, (int, float)) and known > 0 else None,
            "expected_sha256": _normalize_sha256(info.get("expected_sha256"))
                               or _normalize_sha256(((info.get("civitai_primary_file") or {}).get("hashes") or {}).get("SHA256")
                                                    if isinstance(info.get("civitai_primary_file"), dict) else None),
            "cancel_requested": False,
        })
        info.setdefault("force_redownload", False)
        for key in _SECRET_KEYS:
            info.pop(key, None)
        source = _normalize_source(info.get("source"), info.get("url"))
        info["source"] = source
        if source == SOURCE_HF:
            for key in ("hf_repo", "hf_revision", "hf_path"):
                info.setdefault(key, None)
        else:
            info["hf_repo"] = None
        for key in ("civitai_model_info", "civitai_version_info", "civitai_primary_file"):
            if not isinstance(info.get(key), dict):
                info[key] = {}
        # Each credential is kept only for the source that needs it (the downloader also
        # checks the host of every request before sending either).
        if source == SOURCE_CIVITAI and isinstance(api_key, str) and api_key.strip():
            self._api_keys[download_id] = api_key.strip()
        if source == SOURCE_HF and isinstance(hf_token, str) and hf_token.strip():
            self._hf_tokens[download_id] = hf_token.strip()
        self.queue.append(info)
        return download_id

    # ------------------------------------------------------------------ cancel
    def cancel_download(self, download_id: str, reason: Optional[str] = None) -> bool:
        """Cancels a queued or active download. Returns False if the id isn't queued/active."""
        reason = reason or "Cancelled by user"
        downloader = None
        found = False
        removed_from_queue = False
        with self.lock:
            for i, item in enumerate(self.queue):
                if item.get("id") == download_id:
                    info = self.queue.pop(i)
                    info["status"] = "cancelled"
                    info["error"] = reason
                    info["end_time"] = _now_iso()
                    self._add_to_history_locked(info)
                    found = removed_from_queue = True
                    break
            if not found and download_id in self.active_downloads:
                info = self.active_downloads[download_id]
                info["cancel_requested"] = True
                info["cancel_reason"] = reason
                downloader = info.get("downloader_instance")
                found = True
        if removed_from_queue:
            self._flush_history()
            self._wake.set()
            logger.info("Cancelled queued download %s.", download_id)
        elif downloader is not None:
            # Outside the lock: cancel() only sets events and closes sockets.
            downloader.cancel(reason)
            logger.info("Cancelling active download %s.", download_id)
        elif found:
            logger.info("Cancel requested for %s before its downloader started.", download_id)
        return found

    # ------------------------------------------------------------------ status
    def get_status(self) -> Dict[str, List[Dict[str, Any]]]:
        """Queue, active and history for the UI (cheap: shallow copies under the lock)."""
        with self.lock:
            queue = [{k: v for k, v in item.items() if k not in _UI_EXCLUDED_KEYS} for item in self.queue]
            active = [{k: v for k, v in item.items() if k not in _UI_EXCLUDED_KEYS}
                      for item in self.active_downloads.values()]
            history = [{k: v for k, v in item.items() if k not in _UI_EXCLUDED_KEYS}
                       for item in self.history[:DOWNLOAD_HISTORY_LIMIT]]
        # Records from older versions point at multi-MB originals; the UI re-renders every poll.
        for item in (*queue, *active, *history):
            item.setdefault("source", SOURCE_CIVITAI)
            item.setdefault("hf_repo", None)
            thumb = item.get("thumbnail")
            if isinstance(thumb, str) and "original=true" in thumb:
                item["thumbnail"] = resize_cdn_url(thumb, width=PREVIEW_WIDTH, poster="anim=false" in thumb)
        return {"queue": queue, "active": active, "history": history}

    def _update_download_status(self, download_id: str, status: Optional[str] = None,
                                progress: Optional[float] = None, speed: Optional[float] = None,
                                error: Optional[str] = None, connection_type: Optional[str] = None,
                                total_size: Optional[int] = None):
        """Updates an active download's fields. Called by the downloader; never moves an item
        to a terminal state (only _finish_download does that) and never resurrects one."""
        with self.lock:
            item = self.active_downloads.get(download_id)
            if item is None:
                return
            if status is not None and status not in TERMINAL_STATUSES:
                if not item.get("cancel_requested") and item.get("status") in ACTIVE_STATUSES:
                    item["status"] = status
            if progress is not None:
                item["progress"] = max(0.0, min(100.0, float(progress)))
            if speed is not None:
                item["speed"] = max(0.0, float(speed))
            if error is not None:
                item["error"] = str(error)[:500]
            if connection_type and connection_type != "N/A":
                item["connection_type"] = connection_type
            if total_size:
                item["known_size"] = int(total_size)
                item["file_size"] = int(total_size)

    # ------------------------------------------------------------------ history file
    def _load_history_from_file(self) -> List[str]:
        """Loads history. Returns temp paths of downloads interrupted by a restart."""
        path = self.history_file
        if not os.path.exists(path):
            return []
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            logger.warning("Could not read download history (%s); starting fresh.", e)
            return []

        needs_rewrite = False
        in_flight: List[Dict[str, Any]] = []
        if isinstance(data, list):  # format 1: plain list, may contain API keys
            raw_history = data
            needs_rewrite = True
        elif isinstance(data, dict):
            raw_history = data.get("history") if isinstance(data.get("history"), list) else []
            in_flight = data.get("in_flight") if isinstance(data.get("in_flight"), list) else []
        else:
            logger.warning("Download history file has an unexpected format; starting fresh.")
            return []

        history = []
        for item in raw_history:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            model_info = item.get("civitai_model_info")
            if any(k in item for k in _SECRET_KEYS) or (isinstance(model_info, dict) and "description" in model_info):
                needs_rewrite = True
            history.append(_make_history_record(item))

        stale_paths: List[str] = []
        for entry in in_flight:
            if not isinstance(entry, dict):
                continue
            rec = entry.get("record")
            if isinstance(rec, dict) and rec.get("id"):
                rec = dict(rec)
                rec["status"] = "failed"
                rec["error"] = "Interrupted: ComfyUI stopped during the download. You can retry it."
                rec["end_time"] = rec.get("end_time") or _now_iso()
                history.insert(0, _make_history_record(rec))
            for p in entry.get("temp_paths") or []:
                if isinstance(p, str):
                    stale_paths.append(p)
            needs_rewrite = True

        self.history = history[:DOWNLOAD_HISTORY_LIMIT]
        if needs_rewrite:
            self._history_version += 1  # rewrite without keys / in-flight entries
        logger.info("Loaded %d download history items.", len(self.history))
        return stale_paths

    @staticmethod
    def _cleanup_stale_temp_paths(paths: List[str]):
        """Deletes temp artifacts we recorded for downloads cut off by a restart.
        Only exact '<file>.part' files and '<file>.parts' dirs holding nothing but part_N files."""
        for p in paths:
            try:
                if p.endswith(".part") and os.path.isfile(p):
                    os.remove(p)
                    logger.info("Removed stale partial download %s", p)
                elif p.endswith(".parts") and os.path.isdir(p):
                    entries = os.listdir(p)
                    if all(re.fullmatch(r"part_\d+", e) and os.path.isfile(os.path.join(p, e)) for e in entries):
                        shutil.rmtree(p)
                        logger.info("Removed stale partial download dir %s", p)
            except OSError as e:
                logger.warning("Could not remove stale partial download %s: %s", p, e)

    def _mark_dirty_locked(self):
        self._history_version += 1

    def _add_to_history_locked(self, info: Dict[str, Any]):
        record = _make_history_record(info)
        self.history.insert(0, record)
        if len(self.history) > DOWNLOAD_HISTORY_LIMIT:
            dropped = self.history[DOWNLOAD_HISTORY_LIMIT:]
            self.history = self.history[:DOWNLOAD_HISTORY_LIMIT]
            for old in dropped:
                self._api_keys.pop(old.get("id"), None)
                self._hf_tokens.pop(old.get("id"), None)
        self._mark_dirty_locked()

    def _flush_history(self) -> bool:
        """Writes history to disk. Snapshot under the lock, write outside it (atomic replace)."""
        with self.lock:
            version = self._history_version
            snapshot = {
                "format": HISTORY_FILE_FORMAT,
                "history": list(self.history[:DOWNLOAD_HISTORY_LIMIT]),
                "in_flight": [dict(v) for v in self._in_flight.values()],
            }
        with self._history_write_lock:
            if version <= self._history_written_version:
                return True  # a newer or equal snapshot is already on disk
            tmp = f"{self.history_file}.{os.getpid()}.tmp"
            try:
                os.makedirs(os.path.dirname(self.history_file) or ".", exist_ok=True)
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(snapshot, f, indent=2, ensure_ascii=False, default=str)
                os.replace(tmp, self.history_file)
                self._history_written_version = version
                return True
            except Exception as e:
                logger.error("Failed to save download history: %s", e)
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except OSError:
                    pass
                return False

    def clear_history(self) -> Dict[str, Any]:
        """Clears finished downloads (memory and file). Queued/active downloads are kept."""
        with self.lock:
            count = len(self.history)
            for rec in self.history:
                dl_id = rec.get("id")
                if dl_id not in self.active_downloads and not any(q.get("id") == dl_id for q in self.queue):
                    self._api_keys.pop(dl_id, None)
                    self._hf_tokens.pop(dl_id, None)
            self.history = []
            self._mark_dirty_locked()
        if not self._flush_history():
            return {"success": False, "error": "History cleared in memory, but the history file could not be written."}
        if count:
            return {"success": True, "message": f"Cleared {count} history items."}
        return {"success": True, "message": "History was already empty."}

    # ------------------------------------------------------------------ worker loop
    def _process_queue(self):
        logger.debug("Download queue thread started.")
        while self.running:
            self._wake.clear()
            to_start = []
            with self.lock:
                while len(self.active_downloads) < self.max_concurrent and self.queue:
                    info = self.queue.pop(0)
                    info["status"] = "starting"
                    info["start_time"] = _now_iso()
                    info["downloader_instance"] = None
                    self.active_downloads[info["id"]] = info
                    out = info["output_path"]
                    self._in_flight[info["id"]] = {
                        "record": _make_history_record(info),
                        "temp_paths": [out + ".part", out + ".parts"],
                    }
                    self._mark_dirty_locked()
                    to_start.append(info)
            if to_start:
                self._flush_history()
                for info in to_start:
                    threading.Thread(target=self._download_file_wrapper, args=(info,), daemon=True,
                                     name=f"civicomfy-{info['id']}").start()
            self._wake.wait(1.0)
        logger.debug("Download queue thread stopped.")

    def _download_file_wrapper(self, download_info: Dict[str, Any]):
        from .chunk_downloader import ChunkDownloader

        download_id = download_info["id"]
        downloader: Optional['ChunkDownloader'] = None
        final_status = "failed"
        error_msg: Optional[str] = None
        try:
            with self.lock:
                api_key = self._api_keys.get(download_id)
                hf_token = self._hf_tokens.get(download_id)
            downloader = ChunkDownloader(
                url=download_info["url"],
                output_path=download_info["output_path"],
                num_connections=download_info.get("num_connections", DEFAULT_CONNECTIONS),
                manager=self,
                download_id=download_id,
                api_key=api_key,
                known_size=download_info.get("known_size"),
                expected_sha256=download_info.get("expected_sha256"),
                hf_token=hf_token,
            )
            with self.lock:
                cancelled_early = bool(download_info.get("cancel_requested"))
                if not cancelled_early:
                    download_info["downloader_instance"] = downloader
                    download_info["status"] = "downloading"
            if cancelled_early:
                final_status = "cancelled"
                error_msg = download_info.get("cancel_reason") or "Cancelled by user"
            else:
                ok = downloader.download()
                if ok:
                    final_status = "completed"
                elif downloader.error:
                    final_status, error_msg = "failed", downloader.error
                elif downloader.is_cancelled:
                    final_status, error_msg = "cancelled", downloader.cancel_reason or "Cancelled by user"
                else:
                    final_status, error_msg = "failed", "Download failed (unknown error)."
        except Exception as e:
            logger.exception("Download %s crashed", download_id)
            final_status, error_msg = "failed", f"Unexpected error: {type(e).__name__}: {e}"
        finally:
            self._finish_download(download_id, final_status, error_msg, downloader)

        if final_status == "completed" and download_info.get("source") == SOURCE_HF:
            try:
                self._save_hf_metadata(download_info)
            except Exception as e:
                logger.warning("Could not save metadata for %s: %s", download_id, e)
        elif final_status == "completed":
            try:
                self._save_civitai_metadata(download_info)
            except Exception as e:
                logger.warning("Could not save metadata for %s: %s", download_id, e)
            try:
                self._download_and_save_preview(download_info)
            except Exception as e:
                logger.warning("Could not save preview for %s: %s", download_id, e)

    def _finish_download(self, download_id: str, status: str, error: Optional[str],
                         downloader: Optional['ChunkDownloader']):
        with self.lock:
            info = self.active_downloads.pop(download_id, None)
            self._in_flight.pop(download_id, None)
            if info is None:
                self._mark_dirty_locked()
            else:
                info.pop("downloader_instance", None)
                info["status"] = status
                info["error"] = None if status == "completed" else (str(error)[:500] if error else None)
                info["end_time"] = _now_iso()
                info["speed"] = 0
                if downloader is not None:
                    if downloader.connection_type and downloader.connection_type != "N/A":
                        info["connection_type"] = downloader.connection_type
                    if downloader.total_size:
                        info["known_size"] = downloader.total_size
                        info["file_size"] = downloader.total_size
                    if downloader.sha256 and status == "completed":
                        info["sha256"] = downloader.sha256
                    size = downloader.total_size or downloader.size_hint or 0
                    progress = (downloader.downloaded * 100.0 / size) if size else 0.0
                else:
                    progress = 0.0
                info["progress"] = 100.0 if status == "completed" else max(0.0, min(99.9, progress))
                self._add_to_history_locked(info)
        self._flush_history()
        self._wake.set()
        if status == "completed":
            logger.info("Download %s completed: %s", download_id, os.path.basename(str((info or {}).get("output_path", ""))))
        else:
            logger.info("Download %s %s: %s", download_id, status, error)

    # ------------------------------------------------------------------ retry
    def retry_download(self, download_id: str, api_key: Optional[str] = None,
                       civitai_host: Optional[str] = None, hf_token: Optional[str] = None) -> Dict[str, Any]:
        """Re-queues a failed/cancelled download from history. Always returns a dict:

        {"success": True, "message": str, "new_download_id": str, "download_id": str}
        {"success": False, "error": str, "status_code": 404|409|400}

        The download URL is re-resolved by the new attempt (presigned links expire).
        ``api_key`` falls back to the key the original download used, if still in memory.
        ``civitai_host`` ("civitai.red"/"civitai.com") rewrites the host of a Civitai download URL.
        Hugging Face downloads reuse their stable resolve URL (never rewritten); ``hf_token`` falls
        back to the token the original download used, if still in memory.
        """
        with self.lock:
            original = next((h for h in self.history if h.get("id") == download_id), None)
            if original is None:
                return {"success": False, "error": f"Download ID '{download_id}' not found in history.", "status_code": 404}
            status = original.get("status")
            if status not in ("failed", "cancelled"):
                return {"success": False, "status_code": 409,
                        "error": f"Cannot retry a download with status '{status}'. Only failed or cancelled downloads can be retried."}
            if not original.get("url") or not original.get("output_path"):
                return {"success": False, "status_code": 400, "error": "This history entry has no download URL or path to retry."}

            new_info = {k: original.get(k) for k in _RETRY_KEYS if k in original}
            new_info["force_redownload"] = True
            source = _normalize_source(original.get("source"), original.get("url"))
            new_info["source"] = source
            if source == SOURCE_CIVITAI and civitai_host in _RETRY_HOSTS:
                new_info["url"] = self._rewrite_civitai_host(new_info["url"], civitai_host)
                new_info["civitai_host"] = civitai_host

            conflict = self._find_conflict_locked(new_info["output_path"])
            if conflict:
                return self._duplicate_result(conflict, new_info["output_path"])

            key = api_key if isinstance(api_key, str) and api_key.strip() else self._api_keys.get(download_id)
            token = hf_token if isinstance(hf_token, str) and hf_token.strip() else self._hf_tokens.get(download_id)
            self.history = [h for h in self.history if h.get("id") != download_id]
            self._api_keys.pop(download_id, None)
            self._hf_tokens.pop(download_id, None)
            new_id = self._enqueue_locked(new_info, key, token)
            self._mark_dirty_locked()
        self._flush_history()
        self._wake.set()
        logger.info("Retry of %s queued as %s.", download_id, new_id)
        return {"success": True, "message": "Retry queued.", "new_download_id": new_id, "download_id": new_id}

    @staticmethod
    def _rewrite_civitai_host(url: str, host: str) -> str:
        try:
            parts = urlsplit(url)
            current = (parts.hostname or "").lower()
            if any(current == h or current.endswith("." + h) for h in ("civitai.com", "civitai.red", "civitai.green")):
                return urlunsplit((parts.scheme or "https", host, parts.path, parts.query, parts.fragment))
        except Exception:
            pass
        return url

    # ------------------------------------------------------------------ metadata / preview
    def _save_civitai_metadata(self, download_info: Dict[str, Any]):
        """Writes <model>.cminfo.json next to the model."""
        output_path = download_info.get("output_path")
        if not output_path:
            return
        meta_path = os.path.splitext(output_path)[0] + METADATA_SUFFIX
        model_info = download_info.get("civitai_model_info") or {}
        version_info = download_info.get("civitai_version_info") or {}
        primary_file = download_info.get("civitai_primary_file") or {}
        file_meta = primary_file.get("metadata") or {}
        creator_info = model_info.get("creator") or {}
        model_stats = model_info.get("stats") or {}
        version_stats = version_info.get("stats") or {}
        version_model = version_info.get("model") or {}

        metadata = {
            "ModelId": model_info.get("id", version_info.get("modelId")),
            "ModelName": model_info.get("name", version_model.get("name")),
            "ModelDescription": model_info.get("description"),
            "CreatorUsername": creator_info.get("username"),
            "Nsfw": model_info.get("nsfw", version_model.get("nsfw")),
            "Poi": model_info.get("poi", version_model.get("poi")),
            "AllowNoCredit": model_info.get("allowNoCredit", True),
            "AllowCommercialUse": str(model_info.get("allowCommercialUse", "Unknown")),
            "AllowDerivatives": model_info.get("allowDerivatives", True),
            "AllowDifferentLicense": model_info.get("allowDifferentLicense", True),
            "Tags": model_info.get("tags", []),
            "ModelType": model_info.get("type", version_model.get("type")),
            "VersionId": version_info.get("id"),
            "VersionName": version_info.get("name"),
            "VersionDescription": version_info.get("description"),
            "BaseModel": version_info.get("baseModel"),
            "BaseModelType": version_info.get("baseModelType"),
            "EarlyAccessDeadline": version_info.get("earlyAccessDeadline"),
            "VersionPublishedAt": version_info.get("publishedAt"),
            "VersionUpdatedAt": version_info.get("updatedAt"),
            "VersionStatus": version_info.get("status"),
            "IsPrimaryFile": primary_file.get("primary", False),
            "PrimaryFileId": primary_file.get("id"),
            "PrimaryFileName": primary_file.get("name"),
            "FileMetadata": {
                "fp": file_meta.get("fp"),
                "size": file_meta.get("size"),
                "format": file_meta.get("format", "Unknown"),
            },
            "ImportedAt": _now_iso(),
            "Hashes": primary_file.get("hashes", {}),
            "SHA256Verified": bool(download_info.get("expected_sha256")),
            "TrainedWords": version_info.get("trainedWords", []),
            "Stats": {
                "downloadCount": version_stats.get("downloadCount", model_stats.get("downloadCount", 0)),
                "rating": version_stats.get("rating", model_stats.get("rating", 0)),
                "ratingCount": version_stats.get("ratingCount", model_stats.get("ratingCount", 0)),
                "favoriteCount": version_stats.get("favoriteCount", model_stats.get("favoriteCount", 0)),
                "commentCount": version_stats.get("commentCount", model_stats.get("commentCount", 0)),
                "thumbsUpCount": version_stats.get("thumbsUpCount", 0),
            },
            "DownloadUrlUsed": _strip_token(download_info.get("url")),
        }
        tmp = meta_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(metadata, f, indent=2, ensure_ascii=False, default=str)
            os.replace(tmp, meta_path)
            logger.debug("Saved metadata %s", meta_path)
        except Exception as e:
            logger.warning("Error saving metadata file %s: %s", meta_path, e)
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass

    def _save_hf_metadata(self, download_info: Dict[str, Any]):
        """Writes <model>.cminfo.json for a Hugging Face download (no token, no signed URL)."""
        output_path = download_info.get("output_path")
        if not output_path:
            return
        meta_path = os.path.splitext(output_path)[0] + METADATA_SUFFIX
        repo = download_info.get("hf_repo")
        sha = _normalize_sha256(download_info.get("sha256")) or _normalize_sha256(download_info.get("expected_sha256"))
        metadata = {
            "Source": "huggingface",
            "Repo": repo,
            "Revision": download_info.get("hf_revision"),
            "Path": download_info.get("hf_path"),
            "RepoUrl": f"https://huggingface.co/{repo}" if isinstance(repo, str) and repo else None,
            "ModelName": download_info.get("model_name") or repo,
            "VersionName": download_info.get("version_name"),
            "ModelType": download_info.get("model_type"),
            "FileName": download_info.get("filename") or os.path.basename(output_path),
            "Hashes": {"SHA256": sha.upper()} if sha else {},
            "SHA256Verified": bool(download_info.get("expected_sha256")),
            "ImportedAt": _now_iso(),
            "DownloadUrlUsed": _strip_token(download_info.get("url")),
        }
        tmp = meta_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(metadata, f, indent=2, ensure_ascii=False, default=str)
            os.replace(tmp, meta_path)
        except Exception as e:
            logger.warning("Error saving metadata file %s: %s", meta_path, e)
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass

    @staticmethod
    def _preview_url(download_info: Dict[str, Any]) -> Optional[str]:
        url = download_info.get("thumbnail")
        is_video = False
        if not url:
            images = (download_info.get("civitai_version_info") or {}).get("images") or []
            images = sorted([i for i in images if isinstance(i, dict) and i.get("url")], key=lambda x: x.get("index", 0))
            img = next((i for i in images if i.get("type") == "image"), None) or (images[0] if images else None)
            url = img.get("url") if img else None
            is_video = bool(img and img.get("type") == "video")
        if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
            return None
        # Ask the Civitai CDN for a resized JPEG instead of the (often multi-MB) original;
        # keep it a still frame when the thumbnail is already a video poster.
        poster = is_video or "anim=false" in url
        return resize_cdn_url(url, width=PREVIEW_WIDTH, poster=poster)

    def _download_and_save_preview(self, download_info: Dict[str, Any]):
        """Saves <model>.preview.jpeg (converted when the CDN sends another format). No auth header."""
        output_path = download_info.get("output_path")
        url = self._preview_url(download_info)
        if not output_path or not url:
            return
        base = os.path.splitext(output_path)[0]
        response = None
        try:
            response = requests.get(url, stream=True, timeout=METADATA_DOWNLOAD_TIMEOUT,
                                    headers={"Accept": "image/jpeg,image/png,image/webp,image/*;q=0.8"})
            response.raise_for_status()
            content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if not content_type.startswith("image/"):
                logger.debug("Preview URL returned %s; skipping.", content_type or "no content type")
                return
            data = bytearray()
            for chunk in response.iter_content(64 * 1024):
                data.extend(chunk)
                if len(data) > MAX_PREVIEW_BYTES:
                    logger.debug("Preview too large; skipping.")
                    return
        except requests.RequestException as e:
            logger.debug("Could not download preview: %s", type(e).__name__)
            return
        finally:
            if response is not None:
                response.close()

        if content_type in ("image/jpeg", "image/jpg", "image/pjpeg"):
            payload, path = bytes(data), base + PREVIEW_SUFFIX
        else:
            payload, path = None, None
            try:  # convert to JPEG so the file matches its .jpeg name
                from io import BytesIO
                from PIL import Image  # available in ComfyUI
                with Image.open(BytesIO(bytes(data))) as img:
                    img.seek(0)
                    out = BytesIO()
                    img.convert("RGB").save(out, format="JPEG", quality=90)
                payload, path = out.getvalue(), base + PREVIEW_SUFFIX
            except Exception:
                ext = {"image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}.get(content_type)
                if not ext:
                    return
                payload, path = bytes(data), base + ".preview" + ext
        tmp = path + ".tmp"
        try:
            with open(tmp, "wb") as f:
                f.write(payload)
            os.replace(tmp, path)
        except OSError as e:
            logger.warning("Could not save preview %s: %s", path, e)
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass

    # ------------------------------------------------------------------ open folder
    @staticmethod
    def _allowed_open_roots() -> List[str]:
        """Model roots a completed download's folder must be inside to be opened.
        Uses helpers.get_all_allowed_roots() (folder_paths roots + global root + custom roots,
        forbidden dirs filtered); falls back to a local scan if that isn't available."""
        try:
            from ..utils.helpers import get_all_allowed_roots  # type: ignore
            helper_roots = [os.path.realpath(r) for r in get_all_allowed_roots() if isinstance(r, str) and r]
            if helper_roots:
                return helper_roots
        except Exception as e:
            logger.debug("get_all_allowed_roots unavailable (%s); using fallback roots.", e)
        roots: List[str] = []
        if folder_paths is not None:
            models_dir = getattr(folder_paths, "models_dir", None)
            if models_dir:
                roots.append(models_dir)
            for value in (getattr(folder_paths, "folder_names_and_paths", None) or {}).values():
                try:
                    paths = value[0]
                except (TypeError, IndexError, KeyError):
                    continue
                for p in paths or []:
                    if isinstance(p, str):
                        roots.append(p)
            for t in ("output", "input"):
                try:
                    d = folder_paths.get_directory_by_type(t)
                    if d:
                        roots.append(d)
                except Exception:
                    pass
        # Global root / custom roots configured in Civicomfy.
        global_root = None
        try:
            from ..server.routes.GetModelDirs import get_global_default_root  # type: ignore
            global_root = get_global_default_root()
        except Exception:
            try:
                with open(os.path.join(PLUGIN_ROOT, "root_settings.json"), "r", encoding="utf-8") as f:
                    global_root = (json.load(f) or {}).get("global_default_root")
            except Exception:
                global_root = None
        if isinstance(global_root, str) and global_root.strip():
            roots.append(global_root.strip())
        try:
            with open(os.path.join(PLUGIN_ROOT, "custom_roots.json"), "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for lst in data.values():
                    if isinstance(lst, list):
                        roots.extend(p for p in lst if isinstance(p, str))
        except Exception:
            pass
        # Never treat filesystem roots or the home dir itself as an allowed root.
        home = os.path.realpath(os.path.expanduser("~"))
        out = []
        for r in roots:
            real = os.path.realpath(os.path.abspath(r))
            if real == home or os.path.dirname(real) == real:
                continue
            out.append(real)
        return out

    def open_containing_folder(self, download_id: str) -> Dict[str, Any]:
        """Opens the folder of a completed download in the OS file manager."""
        with self.lock:
            item = next((h for h in self.history if h.get("id") == download_id), None)
            if item is None:
                return {"success": False, "error": "Download ID not found."}
            if item.get("status") != "completed":
                return {"success": False, "error": f"Cannot open path for download with status '{item.get('status')}'. Must be 'completed'."}
            file_path = item.get("output_path")
        if not file_path:
            return {"success": False, "error": "Output path not found for this download."}

        folder = os.path.realpath(os.path.dirname(os.path.abspath(file_path)))
        allowed = False
        for root in self._allowed_open_roots():
            try:
                if os.path.commonpath([root, folder]) == root:
                    allowed = True
                    break
            except ValueError:  # different drives on Windows
                continue
        if not allowed:
            logger.warning("Refused to open folder outside model directories: %s", folder)
            return {"success": False, "error": "Cannot open path: directory is outside the allowed model folders."}
        if not os.path.isdir(folder):
            return {"success": False, "error": "Directory does not exist."}

        system = platform.system()
        try:
            if system == "Windows":
                os.startfile(folder)  # type: ignore[attr-defined]
            elif system == "Darwin":
                subprocess.run(["open", folder], check=True, timeout=15,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif system == "Linux":
                try:
                    subprocess.Popen(["xdg-open", folder], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True)
                except FileNotFoundError:
                    return {"success": False, "error": "'xdg-open' command not found. Cannot open folder."}
            else:
                return {"success": False, "error": f"Unsupported OS ({system}) for opening folder."}
        except Exception as e:
            logger.warning("Failed to open folder %s: %s", folder, e)
            return {"success": False, "error": f"Failed to open directory: {e}"}
        return {"success": True, "message": "Opened the download folder."}

    # ------------------------------------------------------------------ shutdown
    def shutdown(self, wait: float = 3.0):
        self.running = False
        self._wake.set()
        with self.lock:
            ids = [q.get("id") for q in self.queue] + list(self.active_downloads.keys())
        for dl_id in ids:
            try:
                self.cancel_download(dl_id, reason="Cancelled: ComfyUI is shutting down")
            except Exception as e:
                logger.debug("Error cancelling %s during shutdown: %s", dl_id, e)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            with self.lock:
                if not self.active_downloads:
                    break
            time.sleep(0.1)
        if self._process_thread.is_alive():
            self._process_thread.join(timeout=max(0.0, deadline - time.monotonic()) + 0.5)


# --- Global Instance ---
manager = DownloadManager(max_concurrent=MAX_CONCURRENT_DOWNLOADS)


def shutdown_manager():
    if manager:
        try:
            manager.shutdown()
        except Exception as e:
            logger.debug("Download manager shutdown error: %s", e)


import atexit  # noqa: E402
atexit.register(shutdown_manager)
