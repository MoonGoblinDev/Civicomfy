"""The library's persistent cache (session B): ``<plugin>/library_cache.json``.

Holds everything the scan learns, so a re-scan only hashes new or changed files and only asks Civitai about
hashes and versions it hasn't seen:

    files:    {path: {"folder", "filename", "size", "mtime_ns", "sha256", "hashed_at"}}
    hash_ids: {sha256: {"version_id": int|None, "checked_at": ts, "source": "civitai"|"sidecar"}}
    versions: {"<version id>": {model_id, version_id, name, version_name, base_model, type, thumbnail,
                                published_at, air, fetched_at}}
    models:   {"<model id>": {"name", "type", "versions": [{id, name, base_model, published_at}], "fetched_at"}}
    last_scan_at, last_identify_at, identify_error

One process-wide instance (``get_cache()``); every access goes through its lock. ``generation`` changes on each
write, so readers can memoise derived maps cheaply.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any, Dict, Optional

from ..api.civitai_key import atomic_write_json

log = logging.getLogger("civicomfy")

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
from ..utils.data_dir import data_path  # noqa: E402

CACHE_FILE = data_path("library_cache.json")
SCHEMA = 1


def _empty() -> Dict[str, Any]:
    return {"schema": SCHEMA, "files": {}, "hash_ids": {}, "versions": {}, "models": {},
            "last_scan_at": None, "last_identify_at": None, "identify_error": None}


class LibraryCache:
    def __init__(self, path: str = CACHE_FILE):
        self.path = path
        self.lock = threading.RLock()
        self.generation = 0
        self._dirty = False
        self._last_save = 0.0
        self.data = self._load()

    def _load(self) -> Dict[str, Any]:
        if not os.path.isfile(self.path):
            return _empty()
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError) as e:
            log.warning("[Civicomfy] Library cache unreadable (%s); starting a fresh one.", type(e).__name__)
            return _empty()
        if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
            return _empty()
        data = _empty()
        for k, default in list(data.items()):
            if k not in raw:
                continue
            if isinstance(default, dict):
                if isinstance(raw[k], dict):
                    data[k] = raw[k]
            elif k != "schema":
                data[k] = raw[k]
        return data

    def touch(self) -> None:
        with self.lock:
            self.generation += 1
            self._dirty = True

    def save(self, force: bool = False, min_interval: float = 0.0) -> bool:
        with self.lock:
            if not self._dirty and not force:
                return False
            if min_interval and time.monotonic() - self._last_save < min_interval:
                return False
            snapshot = json.loads(json.dumps(self.data))
            self._dirty = False
            self._last_save = time.monotonic()
        try:
            atomic_write_json(self.path, snapshot, mode=0o644)
            return True
        except OSError as e:
            log.warning("[Civicomfy] Could not save the library cache (%s).", type(e).__name__)
            with self.lock:
                self._dirty = True
            return False

    def reset(self) -> None:
        with self.lock:
            self.data = _empty()
            self.touch()


_cache: Optional[LibraryCache] = None
_cache_lock = threading.Lock()


def get_cache() -> LibraryCache:
    global _cache
    with _cache_lock:
        if _cache is None:
            _cache = LibraryCache(CACHE_FILE)
        return _cache


def set_cache(cache: LibraryCache) -> None:
    """Tests: swap in a cache at another path."""
    global _cache
    with _cache_lock:
        _cache = cache
