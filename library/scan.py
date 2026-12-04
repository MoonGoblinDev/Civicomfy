"""Background library scan (session B).

Walks every model folder ComfyUI knows (``folder_paths`` through ``utils.helpers``: registered paths, extra model
paths, Civicomfy's custom roots and the global root), hashes model files with SHA256 on one background thread, and
identifies them on Civitai. It never runs on ComfyUI's event loop: routes only start it and read its state.

A file is re-hashed only when its (path, size, mtime) changed. Progress is pushed to the frontend as the websocket
event ``civicomfy.library`` ``{"state", "phase", "done", "total"}``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from . import identify as ident
from .cache import LibraryCache, get_cache

log = logging.getLogger("civicomfy")

MODEL_EXTENSIONS = frozenset({".safetensors", ".sft", ".ckpt", ".pt", ".pt2", ".pth", ".bin", ".gguf", ".onnx"})
SIDECAR_SUFFIX = ".cminfo.json"
MIN_FILE_BYTES = 1024
MAX_FILES = 200_000
MAX_DEPTH = 12
HASH_CHUNK = 4 * 1024 * 1024
EVENT_INTERVAL = 0.25
SAVE_INTERVAL = 10.0


# ----------------------------------------------------------------------------------------------------------------
# listing
# ----------------------------------------------------------------------------------------------------------------
def scan_roots(folders: Optional[Iterable[str]] = None) -> List[Tuple[str, str]]:
    """[(folder, root dir)] to walk: every allowed root of every model folder, plus each folder's legacy alias
    roots (unet / clip). ``folders`` limits it."""
    from ..utils import helpers as H

    wanted = set(folders) if folders else None
    out: List[Tuple[str, str]] = []
    seen = set()
    try:
        all_folders = H.get_model_folders()
    except Exception:
        log.exception("[Civicomfy] Could not list model folders")
        all_folders = []
    for folder in all_folders:
        if wanted is not None and folder not in wanted:
            continue
        try:
            roots = H._search_roots(folder) or H.get_allowed_roots(folder)
        except Exception:
            roots = []
        for root in roots:
            real = os.path.realpath(root)
            if real in seen or not os.path.isdir(real):
                continue
            seen.add(real)
            out.append((folder, root))
    return out


def _is_model_file(name: str) -> bool:
    if name.startswith("."):
        return False
    return os.path.splitext(name)[1].lower() in MODEL_EXTENSIONS


def list_files(roots: List[Tuple[str, str]], stop: Optional[threading.Event] = None) -> List[Dict[str, Any]]:
    """[{path, folder, filename, size, mtime_ns}] under the roots. A file reachable from two roots (nested
    folders, symlinks) is listed once, under the first root that reaches it."""
    files: List[Dict[str, Any]] = []
    seen_real = set()
    visited_dirs = set()
    for folder, root in roots:
        root_depth = root.rstrip(os.sep).count(os.sep)
        for current, dirs, names in os.walk(root, followlinks=True):
            if stop is not None and stop.is_set():
                return files
            real_dir = os.path.realpath(current)
            if real_dir in visited_dirs:
                dirs[:] = []
                continue
            visited_dirs.add(real_dir)
            depth = current.rstrip(os.sep).count(os.sep) - root_depth
            dirs[:] = sorted(d for d in dirs if not d.startswith(".")) if depth + 1 < MAX_DEPTH else []
            for name in sorted(names):
                if not _is_model_file(name):
                    continue
                path = os.path.join(current, name)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                if st.st_size < MIN_FILE_BYTES:
                    continue
                real = os.path.realpath(path)
                if real in seen_real:
                    continue
                seen_real.add(real)
                rel_dir = os.path.relpath(current, root)
                files.append({"path": os.path.abspath(path), "folder": folder, "filename": name,
                              "subdir": "" if rel_dir == "." else rel_dir.replace(os.sep, "/"),
                              "size": st.st_size, "mtime_ns": st.st_mtime_ns})
                if len(files) >= MAX_FILES:
                    log.warning("[Civicomfy] Library scan stopped listing at %d files.", MAX_FILES)
                    return files
    return files


def sha256_file(path: str, stop: Optional[threading.Event] = None,
                on_bytes: Optional[Callable[[int], None]] = None) -> Optional[str]:
    """SHA256 of a file in 4 MB chunks (hashlib releases the GIL for big buffers). None if stopped."""
    h = hashlib.sha256()
    with open(path, "rb", buffering=0) as fh:
        while True:
            if stop is not None and stop.is_set():
                return None
            chunk = fh.read(HASH_CHUNK)
            if not chunk:
                break
            h.update(chunk)
            if on_bytes:
                on_bytes(len(chunk))
    return h.hexdigest()


def read_sidecar(model_path: str) -> Optional[Dict[str, Any]]:
    """``<model>.cminfo.json`` written by Civicomfy's downloader: {"version_id", "model_id", "sha256"} or None."""
    meta = os.path.splitext(model_path)[0] + SIDECAR_SUFFIX
    if not os.path.isfile(meta):
        return None
    try:
        with open(meta, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    sha = ((data.get("Hashes") or {}).get("SHA256") or "").lower() or None
    vid = data.get("VersionId")
    try:
        vid = int(vid) if vid is not None else None
    except (TypeError, ValueError):
        vid = None
    return {"version_id": vid, "model_id": data.get("ModelId"), "sha256": sha}


# ----------------------------------------------------------------------------------------------------------------
# the scanner
# ----------------------------------------------------------------------------------------------------------------
def _emit(data: Dict[str, Any]) -> None:
    try:
        from server import PromptServer
        PromptServer.instance.send_sync("civicomfy.library", data)
    except Exception:
        pass


class Scanner:
    def __init__(self, cache: Optional[LibraryCache] = None, emit: Callable[[Dict[str, Any]], None] = _emit):
        self._cache = cache
        self.emit = emit
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._rescan = False
        self.state: Dict[str, Any] = {"state": "idle", "phase": None, "done": 0, "total": 0, "bytes_done": 0,
                                      "bytes_total": 0, "current": None, "hashed": 0, "error": None}
        self._last_emit = 0.0

    @property
    def cache(self) -> LibraryCache:
        return self._cache or get_cache()

    # -- control --------------------------------------------------------------------------------------------
    def start(self, folders: Optional[List[str]] = None, identify: bool = True, key: Optional[str] = None,
              host: Optional[str] = None, force_identify: bool = False, scan: bool = True) -> bool:
        """Start a scan in the background. False if one is already running (it is told to rescan when done)."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                self._rescan = True
                return False
            self._stop.clear()
            self._rescan = False
            self._thread = threading.Thread(target=self._run, name="civicomfy-library-scan", daemon=True,
                                            args=(folders, identify, key, host, force_identify, scan))
            self.state.update({"state": "scanning", "phase": "listing" if scan else "identifying", "done": 0, "total": 0, "bytes_done": 0,
                               "bytes_total": 0, "current": None, "hashed": 0, "error": None})
            self._thread.start()
            return True

    def stop(self, wait: float = 0.0) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and wait:
            t.join(wait)

    def is_running(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive()

    def join(self, timeout: Optional[float] = None) -> None:
        t = self._thread
        if t is not None:
            t.join(timeout)

    # -- progress -------------------------------------------------------------------------------------------
    def _progress(self, force: bool = False, **fields) -> None:
        self.state.update(fields)
        now = time.monotonic()
        if force or now - self._last_emit >= EVENT_INTERVAL:
            self._last_emit = now
            self.emit({k: self.state.get(k) for k in ("state", "phase", "done", "total", "bytes_done",
                                                         "bytes_total", "current", "error")})

    # -- work -----------------------------------------------------------------------------------------------
    def _run(self, folders, identify, key, host, force_identify, scan=True) -> None:
        while True:
            try:
                if scan:
                    self._scan(folders)
                if identify and not self._stop.is_set():
                    self._identify(key, host, force_identify)
            except Exception as e:  # never let the thread die silently
                log.exception("[Civicomfy] Library scan failed")
                self.state["error"] = f"The scan stopped: {type(e).__name__}."
            finally:
                self.cache.save(force=True)
            with self._lock:
                if self._rescan and not self._stop.is_set():
                    self._rescan = False
                    folders, force_identify, scan = None, False, True  # a request came in meanwhile: cover everything
                    self.state.update({"done": 0, "total": 0, "bytes_done": 0, "bytes_total": 0, "hashed": 0})
                    continue
                self.state.update({"state": "idle", "phase": None, "current": None})
            break
        self._progress(force=True)

    def _scan(self, folders: Optional[List[str]]) -> None:
        cache = self.cache
        self._progress(force=True, phase="listing")
        roots = scan_roots(folders)
        listed = list_files(roots, self._stop)
        if self._stop.is_set():
            return
        listed_paths = {f["path"] for f in listed}
        scanned_folders = {fo for fo, _ in roots}
        with cache.lock:
            files = cache.data["files"]
            # forget files that are gone (only inside what this scan covered); keep the hashes of files on a
            # disconnected drive (their folder is missing too) so reconnecting it doesn't mean re-hashing everything
            for path in [p for p, rec in files.items()
                         if p not in listed_paths and (folders is None or rec.get("folder") in scanned_folders)]:
                if os.path.isdir(os.path.dirname(path)):
                    files.pop(path, None)
                else:
                    files[path]["offline"] = True
            todo = []
            for f in listed:
                rec = files.get(f["path"])
                if rec and rec.get("sha256") and rec.get("size") == f["size"] and rec.get("mtime_ns") == f["mtime_ns"]:
                    rec["folder"], rec["filename"], rec["subdir"] = f["folder"], f["filename"], f["subdir"]
                    rec.pop("offline", None)
                    continue
                todo.append(f)
            cache.touch()
        total = len(listed)
        done = total - len(todo)
        bytes_total = sum(f["size"] for f in todo)
        self._progress(force=True, phase="hashing", done=done, total=total, bytes_done=0, bytes_total=bytes_total)

        bytes_done = [0]

        def on_bytes(n: int) -> None:
            bytes_done[0] += n
            self._progress(bytes_done=bytes_done[0])

        for f in todo:
            if self._stop.is_set():
                return
            self._progress(current=f["filename"])
            try:
                digest = sha256_file(f["path"], self._stop, on_bytes)
                st = os.stat(f["path"])
            except OSError as e:
                log.info("[Civicomfy] Library: skipped %s (%s).", f["filename"], type(e).__name__)
                done += 1
                self._progress(done=done)
                continue
            if digest is None:
                return
            if st.st_size != f["size"] or st.st_mtime_ns != f["mtime_ns"]:
                f["size"], f["mtime_ns"] = st.st_size, st.st_mtime_ns  # changed while hashing: next scan redoes it
                digest_ok = False
            else:
                digest_ok = True
            rec = dict(f, sha256=digest if digest_ok else None, hashed_at=time.time())
            side = read_sidecar(f["path"])
            with cache.lock:
                cache.data["files"][f["path"]] = rec
                if digest_ok and side and side.get("version_id") and side.get("sha256") == digest:
                    known = cache.data["hash_ids"].get(digest) or {}
                    if not known.get("version_id"):
                        cache.data["hash_ids"][digest] = {"version_id": side["version_id"], "checked_at": 0,
                                                          "source": "sidecar"}
                cache.touch()
            self.state["hashed"] = self.state.get("hashed", 0) + 1
            done += 1
            self._progress(done=done)
            cache.save(min_interval=SAVE_INTERVAL)
        with cache.lock:
            cache.data["last_scan_at"] = time.time()
            cache.touch()
        cache.save(force=True)

    def _identify(self, key: Optional[str], host: Optional[str], force: bool) -> None:
        from ..api.civitai import DEFAULT_CIVITAI_HOST, normalize_civitai_host

        host = normalize_civitai_host(host) or DEFAULT_CIVITAI_HOST
        self._progress(force=True, phase="identifying", current=None)

        def progress(phase: str, done: int, total: int) -> None:
            self._progress(force=True, phase=phase)

        try:
            ident.identify(self.cache, host, key, progress=progress, force=force)
        except ident.IdentifyError as e:
            msg = f"Couldn't identify files on Civitai: {e} They'll be identified on the next scan."
            with self.cache.lock:
                self.cache.data["identify_error"] = msg
                self.cache.touch()
            self.state["error"] = msg


_scanner: Optional[Scanner] = None
_scanner_lock = threading.Lock()


def get_scanner() -> Scanner:
    global _scanner
    with _scanner_lock:
        if _scanner is None:
            _scanner = Scanner()
        return _scanner
