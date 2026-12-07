# ================================================
# File: utils/comfy_hub.py
# ================================================
"""Comfy's own model list (comfy.org/hub/models/local): every model file ComfyUI's official templates use, with its
ComfyUI folder and where the weights live.

- Index: https://comfy.org/hub/models/local/llms.txt, one line per file:
  ``- [<filename>](https://comfy.org/hub/models/local/<slug>.md): <label>, <type>, <size>, ComfyUI/models/<folder>/, ...``
- Each ``.md`` page has ``- Weights: <url>``; only Hugging Face ``/resolve/`` URLs are used.

Used where a workflow names a file the companion catalog doesn't have (the catalog already covers most of the hub,
with hashes; the hub fills the gap with official sources for newer files).
"""
import logging
import re
import threading
import time
import urllib.parse
from typing import Any, Dict, Optional

import requests

log = logging.getLogger("civicomfy")

INDEX_URL = "https://comfy.org/hub/models/local/llms.txt"
_INDEX_TTL = 24 * 3600
_FAIL_TTL = 15 * 60
_LINE = re.compile(r"^- \[([^\]]+)\]\((https://comfy\.org/hub/models/local/[a-z0-9\-.]+\.md)\):\s*(.*)$")
_FOLDER = re.compile(r"ComfyUI/models/([\w\-]+)/")
_SIZE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(KB|MB|GB|TB)\b", re.IGNORECASE)
_UNITS = {"KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}
_WEIGHTS = re.compile(r"^- Weights:\s*(\S+)", re.MULTILINE)

_lock = threading.Lock()
_index: Dict[str, Any] = {"at": 0.0, "ok": False, "files": {}}
_pages: Dict[str, Optional[Dict[str, Any]]] = {}


def _session() -> requests.Session:
    try:
        from ..api.civitai import get_session  # shared pool and User-Agent; no credentials are attached
        return get_session()
    except Exception:
        return requests.Session()


def parse_index(text: str) -> Dict[str, Dict[str, str]]:
    """lowercase filename -> {"filename", "page", "folder"}."""
    files: Dict[str, Dict[str, str]] = {}
    for line in text.splitlines():
        m = _LINE.match(line.strip())
        if not m:
            continue
        name, page, rest = m.groups()
        folder = _FOLDER.search(rest)
        size = _SIZE.search(rest)
        if folder:
            files[name.lower()] = {"filename": name, "page": page, "folder": folder.group(1),
                                   "size": int(float(size.group(1)) * _UNITS[size.group(2).upper()]) if size else None}
    return files


def parse_hf_weights(url: str) -> Optional[Dict[str, str]]:
    """https://huggingface.co/<owner>/<repo>/resolve/<revision>/<path> -> {"repo", "revision", "path"}."""
    u = urllib.parse.urlparse(url or "")
    if u.scheme != "https" or u.netloc != "huggingface.co":
        return None
    parts = [urllib.parse.unquote(p) for p in u.path.split("/") if p]
    if len(parts) < 5 or parts[2] != "resolve" or any(p in ("..", ".") for p in parts):
        return None
    return {"repo": f"{parts[0]}/{parts[1]}", "revision": parts[3], "path": "/".join(parts[4:])}


def _load_index() -> Dict[str, Dict[str, str]]:
    now = time.time()
    with _lock:
        fresh = now - _index["at"] < (_INDEX_TTL if _index["ok"] else _FAIL_TTL)
        if _index["at"] and fresh:
            return _index["files"]
    try:
        r = _session().get(INDEX_URL, timeout=15)
        r.raise_for_status()
        files = parse_index(r.text)
        ok = bool(files)
    except Exception as e:
        log.info("[Civicomfy] Comfy model list unavailable: %s", e)
        files, ok = {}, False
    with _lock:
        if ok or not _index["ok"]:  # keep the last good list through an outage
            _index.update(at=now, ok=ok, files=files or _index["files"])
        else:
            _index["at"] = now - _INDEX_TTL + _FAIL_TTL
        return _index["files"]


def lookup(filename: str) -> Optional[Dict[str, Any]]:
    """{"filename", "folder", "size", "repo", "revision", "path", "page"} for a file on Comfy's model list, else None."""
    base = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    entry = _load_index().get(base.lower()) if base else None
    if not entry:
        return None
    page = entry["page"]
    with _lock:
        if page in _pages:
            hit = _pages[page]
            return dict(hit) if hit else None
    hit = None
    try:
        r = _session().get(page, timeout=15)
        r.raise_for_status()
        m = _WEIGHTS.search(r.text)
        src = parse_hf_weights(m.group(1)) if m else None
        if src:
            hit = {"filename": entry["filename"], "folder": entry["folder"], "size": entry.get("size"),
                   "page": page.removesuffix(".md") + "/", **src}
    except Exception as e:
        log.debug("[Civicomfy] Comfy model page %s failed: %s", page, e)
        return None  # not cached: try again next time
    with _lock:
        _pages[page] = hit
    return dict(hit) if hit else None
