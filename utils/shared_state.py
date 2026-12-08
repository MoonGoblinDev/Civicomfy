"""Files in Civicomfy's data folder that several ComfyUIs may share (cloud Pods on one network volume).

- ``file_lock(path)``: a lock that works between processes and machines. It's a lock file created with O_EXCL
  next to the data file, which works on network filesystems where flock/fcntl locks may not. A lock left by a
  process that died is taken over after ``STALE_LOCK_SECONDS``.
- ``update_json(path, fn)``: read, change and write a JSON file under that lock, so two writers never lose each
  other's changes.
- ``instance_id()``: this ComfyUI (Pod id or hostname, plus port). Unfinished downloads and Create jobs carry
  their owner, so a ComfyUI starting up only takes over its own (from before a restart) and those of an instance
  that stopped, never another live Pod's.
- Heartbeats: each instance touches ``<data>/instances/<id>`` every minute; ``instance_alive()`` reads them.
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, Optional

from .data_dir import data_path

log = logging.getLogger("civicomfy")

ENV_INSTANCE_ID = "CIVICOMFY_INSTANCE_ID"
STALE_LOCK_SECONDS = 60.0
LOCK_WAIT_SECONDS = STALE_LOCK_SECONDS + 15.0
HEARTBEAT_SECONDS = 60.0
ALIVE_WITHIN_SECONDS = 180.0

_thread_locks: Dict[str, threading.Lock] = {}
_thread_locks_guard = threading.Lock()
_instance: Optional[str] = None
_heartbeat_started = False
_heartbeat_guard = threading.Lock()
_alive_cache: Dict[str, tuple] = {}


# ---------------------------------------------------------------------------------------------------------------
# writing
# ---------------------------------------------------------------------------------------------------------------
def atomic_write_json(path: str, data: Any, mode: int = 0o600) -> None:
    """Write JSON through a temp file in the same folder, then rename over the target. The file has ``mode``
    from the moment it exists, so the key is never readable by others even briefly."""
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=directory)
    try:
        try:
            os.fchmod(fd, mode)
        except (AttributeError, OSError):  # Windows
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        try:
            os.chmod(path, mode)
        except OSError:
            pass
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: str, default: Any = None) -> Any:
    """The file's JSON, or ``default`` when it's missing or unreadable."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        log.warning("[Civicomfy] Could not read %s (%s).", os.path.basename(path), type(e).__name__)
        return default


# ---------------------------------------------------------------------------------------------------------------
# locking
# ---------------------------------------------------------------------------------------------------------------
def _thread_lock(path: str) -> threading.Lock:
    key = os.path.abspath(path)
    with _thread_locks_guard:
        lock = _thread_locks.get(key)
        if lock is None:
            lock = _thread_locks[key] = threading.Lock()
        return lock


def _break_if_stale(lock_path: str) -> bool:
    """Remove a lock file older than STALE_LOCK_SECONDS (its holder died). True when the caller should retry."""
    try:
        age = time.time() - os.stat(lock_path).st_mtime
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if age < STALE_LOCK_SECONDS:
        return False
    # Rename first, so only one of several waiters breaks it.
    aside = f"{lock_path}.stale-{uuid.uuid4().hex[:8]}"
    try:
        os.rename(lock_path, aside)
    except OSError:
        return True
    try:
        os.unlink(aside)
    except OSError:
        pass
    log.warning("[Civicomfy] Took over a lock left by a stopped process: %s", os.path.basename(lock_path))
    return True


@contextmanager
def file_lock(path: str, wait: float = LOCK_WAIT_SECONDS) -> Iterator[bool]:
    """Hold ``<path>.lock`` while the block runs. Yields True when the lock is held. If the folder can't take a
    lock file at all (read-only, odd filesystem), or the wait runs out, the block still runs unlocked (False):
    a lost update is better than a write that never happens. Not re-entrant."""
    lock_path = path + ".lock"
    token = f"{instance_id()} {os.getpid()} {uuid.uuid4().hex}"
    with _thread_lock(path):
        held = False
        deadline = time.monotonic() + wait
        delay = 0.005
        while True:
            try:
                os.makedirs(os.path.dirname(lock_path) or ".", mode=0o700, exist_ok=True)
                fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                try:
                    os.write(fd, token.encode("utf-8"))
                finally:
                    os.close(fd)
                held = True
                break
            except FileExistsError:
                if _break_if_stale(lock_path):
                    continue
                if time.monotonic() > deadline:
                    log.warning("[Civicomfy] Waited %.0f s for %s; writing without it.", wait,
                                os.path.basename(lock_path))
                    break
                time.sleep(delay)
                delay = min(delay * 2, 0.1)
            except OSError as e:
                log.debug("[Civicomfy] No lock file for %s (%s); writing without it.", path, e)
                break
        try:
            yield held
        finally:
            if held:
                try:
                    with open(lock_path, "r", encoding="utf-8") as fh:
                        mine = fh.read() == token
                    if mine:  # never remove a lock someone took over after ours went stale
                        os.unlink(lock_path)
                except OSError:
                    pass


def update_json(path: str, change: Callable[[Any], Any], mode: int = 0o600, default: Any = None) -> Any:
    """Under ``file_lock(path)``: read the file (``default`` when missing), call ``change(data)``, write what it
    returns. Returns that value."""
    with file_lock(path):
        data = read_json(path, default)
        new = change(data)
        atomic_write_json(path, new, mode=mode)
        return new


# ---------------------------------------------------------------------------------------------------------------
# instances
# ---------------------------------------------------------------------------------------------------------------
def _port() -> int:
    try:
        from comfy.cli_args import args  # type: ignore
        return int(getattr(args, "port", 8188) or 8188)
    except Exception:
        return 8188


def instance_id() -> str:
    """This ComfyUI: ``CIVICOMFY_INSTANCE_ID``, else the Pod id (RunPod, Vast.ai, Modal) or hostname, plus the port.
    Stays the same across restarts of the same Pod, so it takes back its own unfinished work."""
    global _instance
    if _instance is None:
        env = os.environ.get(ENV_INSTANCE_ID, "").strip()
        if env:
            _instance = env[:120]
        else:
            base = next((os.environ[v] for v in ("RUNPOD_POD_ID", "VAST_CONTAINERLABEL", "MODAL_TASK_ID")
                         if os.environ.get(v)), None) or socket.gethostname() or "local"
            _instance = f"{base}:{_port()}"[:120]
    return _instance


def _heartbeat_path(owner: str) -> str:
    return os.path.join(data_path("instances"), re.sub(r"[^A-Za-z0-9._-]", "_", owner)[:120])


def _beat() -> None:
    path = _heartbeat_path(instance_id())
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path, "a", encoding="utf-8"):
            pass
        os.utime(path, None)
    except OSError as e:
        log.debug("[Civicomfy] Heartbeat not written: %s", e)


def start_heartbeat() -> None:
    """Touch this instance's heartbeat now, then every minute in a daemon thread. Safe to call repeatedly."""
    global _heartbeat_started
    with _heartbeat_guard:
        if _heartbeat_started:
            return
        _heartbeat_started = True
    _beat()

    def loop() -> None:
        while True:
            time.sleep(HEARTBEAT_SECONDS)
            _beat()

    threading.Thread(target=loop, daemon=True, name="civicomfy-heartbeat").start()


def _fs_now() -> float:
    """"Now" as the data folder's filesystem stamps it (our own fresh heartbeat), so clocks that differ between
    Pods don't matter. Falls back to this machine's clock."""
    _beat()
    try:
        return os.stat(_heartbeat_path(instance_id())).st_mtime
    except OSError:
        return time.time()


def instance_alive(owner: Optional[str]) -> bool:
    """Is another instance using this data folder now? False for no owner and for this instance itself (its
    entries from before a restart are its own to take back)."""
    if not owner or owner == instance_id():
        return False
    cached = _alive_cache.get(owner)
    if cached and time.monotonic() - cached[0] < 10:
        return cached[1]
    try:
        beat = os.stat(_heartbeat_path(owner)).st_mtime
        alive = _fs_now() - beat < ALIVE_WITHIN_SECONDS
    except OSError:
        alive = False
    _alive_cache[owner] = (time.monotonic(), alive)
    return alive


def _reset_for_tests(instance: Optional[str] = None) -> None:
    global _instance
    _instance = instance
    _alive_cache.clear()
