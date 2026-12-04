"""Create job store shared by local and Civitai runs (2.0). OWNER: session C.

One store for both targets (docs/2.0-contracts.md). Jobs persist to `<plugin>/create_jobs.json` (gitignored),
keeping the newest 200. Every `update_job` emits the websocket event `civicomfy.create` with the job dict.

Thread-safe: the local runner updates jobs from ComfyUI's executor thread and the download threads.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, fields as dc_fields
from typing import Callable, Dict, List, Optional

log = logging.getLogger("civicomfy")

TARGETS = ("local", "civitai")
STATES = ("queued", "downloading", "generating", "done", "failed", "cancelled")
TERMINAL = ("done", "failed", "cancelled")
KEEP = 200

_PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE_PATH = os.path.join(_PLUGIN_DIR, "create_jobs.json")

EVENT = "civicomfy.create"
_PROGRESS_FLUSH_SECONDS = 2.0


@dataclass
class Job:
    id: str
    target: str                     # "local" | "civitai"
    state: str                      # queued|downloading|generating|done|failed|cancelled
    form: dict
    created_at: float
    updated_at: float
    progress: dict = field(default_factory=dict)   # {"phase","done","total","label"}
    outputs: list = field(default_factory=list)    # [{"kind":"image","filename","subfolder","type","width","height","url"?}]
    cost: Optional[dict] = None     # civitai: {"buzz": n, "account": "blue"}; local: None
    error: Optional[dict] = None    # {"code","message","fix"?}
    remote_id: Optional[str] = None  # orchestration workflow id or ComfyUI prompt_id

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL


_FIELDS = {f.name for f in dc_fields(Job)}

_lock = threading.RLock()
_jobs: Dict[str, Job] = {}
_loaded = False
_dirty = False
_last_flush = 0.0
_store_path = STORE_PATH
_emitter: Optional[Callable[[str, dict], None]] = None
_listeners: List[Callable[[Job], None]] = []


# ------------------------------------------------------------------------------------------------
# persistence
# ------------------------------------------------------------------------------------------------
def _job_from_dict(d: dict) -> Optional[Job]:
    try:
        data = {k: d[k] for k in _FIELDS if k in d}
        if not data.get("id") or data.get("target") not in TARGETS:
            return None
        if data.get("state") not in STATES:
            data["state"] = "failed"
        data.setdefault("form", {})
        data.setdefault("created_at", time.time())
        data.setdefault("updated_at", data["created_at"])
        return Job(**data)
    except Exception:
        return None


def _load_locked() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        with open(_store_path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        return
    except Exception as e:
        log.warning("[Civicomfy] Create: could not read %s (%s); starting with an empty queue.",
                    os.path.basename(_store_path), e)
        return
    items = raw.get("jobs") if isinstance(raw, dict) else raw
    changed = False
    for d in items or []:
        job = _job_from_dict(d) if isinstance(d, dict) else None
        if not job:
            continue
        # A local run can't outlive the ComfyUI process that ran it.
        if job.target == "local" and not job.terminal:
            job.state = "failed"
            job.error = {"code": "restarted", "message": "ComfyUI restarted while this was running.",
                         "fix": "Generate again; anything already downloaded is kept."}
            job.updated_at = time.time()
            changed = True
        _jobs[job.id] = job
    if changed:
        _flush_locked(force=True)


def _flush_locked(force: bool = False) -> None:
    global _dirty, _last_flush
    _dirty = True
    now = time.time()
    if not force and now - _last_flush < _PROGRESS_FLUSH_SECONDS:
        return
    jobs = sorted(_jobs.values(), key=lambda j: j.created_at, reverse=True)[:KEEP]
    keep_ids = {j.id for j in jobs}
    for jid in [k for k in _jobs if k not in keep_ids]:
        _jobs.pop(jid, None)
    tmp = f"{_store_path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "jobs": [j.to_dict() for j in jobs]}, fh)
        os.replace(tmp, _store_path)
        _dirty = False
        _last_flush = now
    except Exception as e:
        log.warning("[Civicomfy] Create: could not save the queue: %s", e)
        try:
            os.remove(tmp)
        except OSError:
            pass


def flush() -> None:
    """Write pending changes now (shutdown, tests)."""
    with _lock:
        _load_locked()
        if _dirty:
            _flush_locked(force=True)


# ------------------------------------------------------------------------------------------------
# events
# ------------------------------------------------------------------------------------------------
def _default_emit(event: str, data: dict) -> None:
    try:
        import server  # ComfyUI's server module
        ps = getattr(server.PromptServer, "instance", None)
        if ps is not None:
            ps.send_sync(event, data)
    except Exception:
        pass


def set_emitter(fn: Optional[Callable[[str, dict], None]]) -> None:
    """Replace the websocket emitter (tests)."""
    global _emitter
    _emitter = fn


def add_listener(fn: Callable[[Job], None]) -> None:
    """In-process listeners (called after each update, outside the lock)."""
    if fn not in _listeners:
        _listeners.append(fn)


def _emit(job: Job) -> None:
    data = job.to_dict()
    try:
        (_emitter or _default_emit)(EVENT, data)
    except Exception:
        log.debug("[Civicomfy] Create: emit failed", exc_info=True)
    for fn in list(_listeners):
        try:
            fn(copy.deepcopy(job))
        except Exception:
            log.debug("[Civicomfy] Create: listener failed", exc_info=True)


# ------------------------------------------------------------------------------------------------
# public API (contract)
# ------------------------------------------------------------------------------------------------
def create_job(target: str, form: dict) -> Job:
    if target not in TARGETS:
        raise ValueError(f"Unknown target {target!r}")
    now = time.time()
    job = Job(id=uuid.uuid4().hex[:12], target=target, state="queued", form=copy.deepcopy(form or {}),
              created_at=now, updated_at=now, progress={"phase": "queued", "done": 0, "total": 0, "label": "Queued"})
    with _lock:
        _load_locked()
        _jobs[job.id] = job
        _flush_locked(force=True)
        snapshot = copy.deepcopy(job)
    _emit(snapshot)
    return snapshot


def update_job(job_id: str, **changes) -> Job:
    """Change fields and emit `civicomfy.create`. Unknown fields raise. A terminal job only accepts
    outputs/cost/error changes (late results), never a state change back to running."""
    bad = [k for k in changes if k not in _FIELDS or k in ("id", "created_at")]
    if bad:
        raise ValueError(f"Unknown job fields: {', '.join(bad)}")
    with _lock:
        _load_locked()
        job = _jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        if job.terminal and "state" in changes and changes["state"] not in TERMINAL:
            changes = {k: v for k, v in changes.items() if k != "state"}
        if "state" in changes and changes["state"] not in STATES:
            raise ValueError(f"Unknown state {changes['state']!r}")
        for k, v in changes.items():
            setattr(job, k, copy.deepcopy(v))
        job.updated_at = time.time()
        only_progress = set(changes) <= {"progress"}
        _flush_locked(force=not only_progress)
        snapshot = copy.deepcopy(job)
    _emit(snapshot)
    return snapshot


def get_job(job_id: str) -> Optional[Job]:
    with _lock:
        _load_locked()
        job = _jobs.get(job_id)
        return copy.deepcopy(job) if job else None


def list_jobs(limit: int = 50, target: Optional[str] = None) -> List[Job]:
    with _lock:
        _load_locked()
        jobs = [j for j in _jobs.values() if target is None or j.target == target]
        jobs.sort(key=lambda j: j.created_at, reverse=True)
        return [copy.deepcopy(j) for j in jobs[:max(0, int(limit))]]


def delete_job(job_id: str) -> bool:
    with _lock:
        _load_locked()
        gone = _jobs.pop(job_id, None) is not None
        if gone:
            _flush_locked(force=True)
        return gone


def find_by_remote_id(remote_id: str) -> Optional[Job]:
    with _lock:
        _load_locked()
        for j in _jobs.values():
            if j.remote_id and j.remote_id == remote_id:
                return copy.deepcopy(j)
    return None


def _reset_for_tests(path: Optional[str] = None) -> None:
    """Point the store at another file and forget everything in memory (tests only)."""
    global _jobs, _loaded, _dirty, _last_flush, _store_path
    with _lock:
        _jobs = {}
        _loaded = False
        _dirty = False
        _last_flush = 0.0
        _store_path = path or STORE_PATH
