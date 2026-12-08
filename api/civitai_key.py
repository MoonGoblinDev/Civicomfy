"""Civitai API key store, capability checks and the spending guard (Civicomfy 2.0). OWNER: session B.

The key lives on the ComfyUI server only:
- per ComfyUI user, in ``<user dir>/<user>/civicomfy/credentials.json`` (mode 0600, atomic writes), through
  ComfyUI's user manager so ``--multi-user`` setups keep separate keys;
- else ``CIVITAI_API_KEY`` from the environment.

It is never returned by a route, never logged, and never written anywhere else. User-facing text shows it as
``••••`` plus its last 4 characters.

Capabilities: ``GET /api/v1/me`` reports the key's ``tokenScope`` bitmask, which says what it may do. Two cheap
probes confirm the parts that matter most (bookmarks: ``/models?favorites=true&limit=1``; Create on Civitai: a free
orchestration ``whatif``), and any later 403 that says "required scope" marks that capability "denied".

Spending guard (server-wide, ``<plugin>/spending.json``): ask before a run above ``confirm_over`` Buzz, stop at
``daily_cap`` Buzz per local day (counting our own submissions). Every browser that reaches this ComfyUI may set
keys and spend: what a key may do is the owner's choice on Civitai (its permissions), plus these limits. A ComfyUI
reachable by others (a cloud pod's public link) is already open to them in every way, keys or not.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional

import requests

try:  # inside ComfyUI
    import folder_paths
except Exception:  # pragma: no cover - only when imported outside ComfyUI
    folder_paths = None

log = logging.getLogger("civicomfy")

# --------------------------------------------------------------------------------------------------------------
# constants
# --------------------------------------------------------------------------------------------------------------
ACCOUNT_HOST = "civitai.com"  # /me, probes and tRPC; the key works on civitai.red too
ORCHESTRATION = "https://orchestration.civitai.com"
CHECK_TIMEOUT = (10, 20)

CAPABILITIES = ("profile", "download", "bookmarks", "vault", "generate", "post")
# Bits from developer.civitai.com/site/oauth/scopes. "buzz" is extra (shows the balance).
SCOPE_BITS = {
    "profile": 1,            # UserRead (always granted)
    "download": 4,           # ModelsRead
    "bookmarks": 131072,     # CollectionsRead
    "vault": 8388608,        # VaultRead
    "generate": 32768,       # AIServicesWrite
    "post": 64,              # MediaWrite
    "buzz": 65536,           # BuzzRead
}
SCOPE_NAMES = {
    "download": "Models: Read", "bookmarks": "Collections: Read", "vault": "Vault: Read",
    "generate": "AI Services: Write", "post": "Media: Write", "buzz": "Buzz: Read",
}
ALLOWED, DENIED, UNKNOWN = "allowed", "denied", "unknown"

SPENDING_DEFAULTS = {"confirm_over": 50, "daily_cap": 500}

from ..utils.data_dir import data_path as _data_path  # noqa: E402
from ..utils.shared_state import atomic_write_json, file_lock, update_json  # noqa: E402,F401

SPENDING_FILE = _data_path("spending.json")

_lock = threading.RLock()
_env_checks: Dict[str, Dict[str, Any]] = {}  # fingerprint of the env key -> last check (memory only)


# --------------------------------------------------------------------------------------------------------------
# errors
# --------------------------------------------------------------------------------------------------------------
class SpendRefused(Exception):
    """A refused spend or post. ``reason``: over_threshold | daily_cap | no_key."""

    def __init__(self, reason: str, message: str, needs_confirm: bool = False, **details: Any):
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.needs_confirm = needs_confirm
        self.details = details

    def to_dict(self) -> Dict[str, Any]:
        out = {"error": self.message, "code": self.reason, "needs_confirm": self.needs_confirm,
               "message": self.message}
        out.update(self.details)
        return out


class InvalidKey(Exception):
    """The key was refused by Civitai (401) or isn't a key at all."""

    def __init__(self, message: str, code: str = "invalid_key", fix: Optional[str] = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.fix = fix


class KeyCheckUnavailable(Exception):
    """Civitai couldn't be reached to check the key."""


# --------------------------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------------------------
def auth_headers(key: Optional[str]) -> Dict[str, str]:
    return {"Authorization": f"Bearer {key}"} if key else {}


def mask_key(key: Optional[str]) -> Optional[str]:
    if not key:
        return None
    return "••••" + key[-4:]


def _fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def clean_key(value: Any) -> str:
    """The key without whitespace, or raise InvalidKey when it can't be a Civitai key."""
    if not isinstance(value, str):
        raise InvalidKey("Paste your Civitai API key.", "missing_key")
    key = value.strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    if not key:
        raise InvalidKey("Paste your Civitai API key.", "missing_key")
    if len(key) < 16 or len(key) > 512 or any(ord(c) < 33 or ord(c) > 126 for c in key):
        raise InvalidKey("That doesn't look like a Civitai API key. Copy it again from civitai.com/user/account → "
                         "API Keys.")
    return key


def _user_agent() -> str:
    try:
        from .civitai import USER_AGENT
        return USER_AGENT
    except Exception:
        return "Civicomfy"


def _session() -> requests.Session:
    try:
        from .civitai import get_session
        return get_session()
    except Exception:
        return requests.Session()


def _now() -> float:
    return time.time()


def _today() -> str:
    return _dt.date.today().isoformat()


# --------------------------------------------------------------------------------------------------------------
# where the credentials live (ComfyUI user manager)
# --------------------------------------------------------------------------------------------------------------
def _user_id(request) -> Optional[str]:
    """ComfyUI user for the request ("default" for single-user setups and internal calls); None if unknown."""
    if request is None:
        return "default"
    try:
        from server import PromptServer
        manager = getattr(PromptServer.instance, "user_manager", None)
    except Exception:
        manager = None
    if manager is None:
        return "default"
    try:
        return manager.get_request_user_id(request)
    except KeyError:
        return None
    except Exception:
        return "default"


_SECRET_FILES = ("credentials.json", "hf_token.json")


def _keys_root() -> Optional[str]:
    """<data folder>/keys (utils/data_dir.py): user/__civicomfy/keys by default, which ComfyUI never serves over HTTP
    (a public user folder, user/<user>/, is served by /api/userdata), or CIVICOMFY_DATA_DIR/keys on a volume."""
    try:
        from ..utils.data_dir import data_dir
        return os.path.join(data_dir(), "keys")
    except Exception:
        return None


def _legacy_dirs(user: str) -> list:
    """Where earlier versions kept this user's key and token, newest first."""
    out = []
    try:
        from ..utils.data_dir import _comfy_system_dir, data_dir
        for base in {data_dir(), _comfy_system_dir() or ""}:
            if base:
                out += [os.path.join(base, "keys", user), os.path.join(base, user)]
    except Exception:
        pass
    try:
        public = folder_paths.get_public_user_directory(user) if folder_paths is not None else None
    except Exception:
        public = None
    if public:
        out.append(os.path.join(public, "civicomfy"))  # 2.0 betas: served by /api/userdata
    return out


def _move_legacy_secrets(user: str, new_dir: str) -> None:
    """Move this user's key and token from earlier locations (once; a file already in place wins), deleting the old
    copies: one of them (user/<user>/civicomfy) is served to any browser."""
    for old_dir in _legacy_dirs(user):
        if not os.path.isdir(old_dir) or os.path.abspath(old_dir) == os.path.abspath(new_dir):
            continue
        for name in _SECRET_FILES:
            old = os.path.join(old_dir, name)
            if not os.path.isfile(old):
                continue
            new = os.path.join(new_dir, name)
            try:
                if not os.path.isfile(new):
                    atomic_write_json(new, _read_json(old), mode=0o600)
                os.remove(old)
                log.warning("[Civicomfy] Moved %s into %s.", name, new_dir)
            except OSError as e:
                log.warning("[Civicomfy] Couldn't move %s (%s): remove %s by hand.", name, type(e).__name__, old)
        try:
            os.rmdir(old_dir)  # only if now empty
        except OSError:
            pass


_moved: set = set()


def credentials_dir(request=None) -> Optional[str]:
    """Where this ComfyUI user's Civitai key and Hugging Face token are kept: <data folder>/keys/<user>/ (owner-only
    files, never reachable over HTTP)."""
    user = _user_id(request)
    root = _keys_root()
    if not user or not root or user.startswith("__") or "/" in user or "\\" in user or user in (".", "..", "keys"):
        return None
    d = os.path.join(root, user)
    if user not in _moved:
        _moved.add(user)
        try:
            os.makedirs(d, mode=0o700, exist_ok=True)
            for folder in (root, d):
                try:
                    os.chmod(folder, 0o700)
                except OSError:
                    pass
            _move_legacy_secrets(user, d)
        except OSError:
            log.debug("[Civicomfy] couldn't prepare %s", d, exc_info=True)
    return d


def credentials_path(request=None) -> Optional[str]:
    d = credentials_dir(request)
    return os.path.join(d, "credentials.json") if d else None


def _read_json(path: Optional[str]) -> Dict[str, Any]:
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError) as e:
        log.warning("[Civicomfy] Could not read %s (%s); starting fresh.", os.path.basename(path), type(e).__name__)
        return {}


@contextmanager
def _creds_lock(request) -> Iterator[None]:
    """This process's lock, plus the shared lock on the user's credentials file (another Pod on the same volume
    may change it too: a capability it learned, a new key)."""
    with _lock:
        path = credentials_path(request)
        if path:
            with file_lock(path):
                yield
        else:
            yield


def _load_credentials(request) -> Dict[str, Any]:
    return _read_json(credentials_path(request))


def _save_credentials(request, data: Dict[str, Any]) -> None:
    path = credentials_path(request)
    if not path:
        raise InvalidKey("This ComfyUI user can't save a key. Set CIVITAI_API_KEY on the server instead.",
                         "no_user")
    atomic_write_json(path, data)


# --------------------------------------------------------------------------------------------------------------
# public: the key
# --------------------------------------------------------------------------------------------------------------
def _env_key() -> Optional[str]:
    try:
        return clean_key(os.environ.get("CIVITAI_API_KEY", ""))
    except InvalidKey:
        return None


def _stored_key(request) -> Optional[str]:
    key = _load_credentials(request).get("key")
    try:
        return clean_key(key) if key else None
    except InvalidKey:
        return None


def get_civitai_key(request=None) -> Optional[str]:
    """Stored key for the request's ComfyUI user, else env CIVITAI_API_KEY; None if neither."""
    with _lock:
        return _stored_key(request) or _env_key()


def key_source(request=None) -> Optional[str]:
    if _stored_key(request):
        return "stored"
    if _env_key():
        return "env"
    return None


# --------------------------------------------------------------------------------------------------------------
# checking a key
# --------------------------------------------------------------------------------------------------------------
def _caps_from_scope(scope: Optional[int]) -> Dict[str, str]:
    caps = {c: UNKNOWN for c in CAPABILITIES}
    caps["buzz"] = UNKNOWN
    caps["profile"] = ALLOWED
    if isinstance(scope, int) and scope > 0:
        for name, bit in SCOPE_BITS.items():
            caps[name] = ALLOWED if scope & bit else DENIED
    return caps


def _is_scope_refusal(status: Optional[int], text: str) -> bool:
    return status == 403 and "scope" in (text or "").lower()


def _public_user(me: Dict[str, Any], image: Optional[str] = None) -> Dict[str, Any]:
    tier = me.get("tier") or ("member" if me.get("isMember") else "free")
    return {"username": me.get("username"), "tier": str(tier).lower(), "is_member": bool(me.get("isMember")),
            "image": image}


def _get(session, url, key, **kw):
    headers = {"User-Agent": _user_agent(), **auth_headers(key)}
    headers.update(kw.pop("headers", {}) or {})
    return session.get(url, headers=headers, timeout=CHECK_TIMEOUT, **kw)


def _probe_bookmarks(session, key: str) -> str:
    try:
        r = _get(session, f"https://{ACCOUNT_HOST}/api/v1/models", key, params={"favorites": "true", "limit": 1})
    except requests.RequestException:
        return UNKNOWN
    if r.ok:
        return ALLOWED
    if r.status_code in (401, 403):
        return DENIED
    return UNKNOWN


# Free cost preview (whatif=true). Keep it an imageGen step: a whatif promptEnhancement step was seen to run and bill.
# Tagged so anything Civicomfy ever creates on Civitai is identifiable.
_WHATIF_BODY = {"tags": ["civicomfy", "civicomfy-keycheck"], "steps": [{"$type": "imageGen", "input": {
    "engine": "sdcpp", "ecosystem": "sdxl", "operation": "createImage",
    "model": "urn:air:sdxl:checkpoint:civitai:101055@128078",
    "prompt": "a lighthouse at dusk", "width": 1024, "height": 1024, "cfgScale": 7, "steps": 20, "quantity": 1}}]}


def _probe_generate(session, key: str) -> str:
    """A free orchestration whatif (never spends)."""
    try:
        r = session.post(f"{ORCHESTRATION}/v2/consumer/workflows", params={"whatif": "true"}, json=_WHATIF_BODY,
                         headers={"User-Agent": _user_agent(), **auth_headers(key)}, timeout=CHECK_TIMEOUT)
    except requests.RequestException:
        return UNKNOWN
    if r.ok:
        return ALLOWED
    if r.status_code in (401, 403):
        return DENIED
    return UNKNOWN


def _avatar(session, username: Optional[str]) -> Optional[str]:
    """Profile picture from the public creators list (best effort, never fails the check)."""
    if not username:
        return None
    try:
        r = _get(session, f"https://{ACCOUNT_HOST}/api/v1/creators", None, params={"query": username, "limit": 5})
        if not r.ok:
            return None
        for item in (r.json() or {}).get("items") or []:
            if isinstance(item, dict) and str(item.get("username", "")).lower() == username.lower():
                img = item.get("image")
                return img if isinstance(img, str) and img.startswith("https://") else None
    except Exception:
        return None
    return None


def check_key(key: str, probes: bool = True) -> Dict[str, Any]:
    """SYNC (network). Ask Civitai who the key belongs to and what it may do.

    Returns ``{"user", "capabilities", "token_scope", "buzz_limit", "checked_at"}``.
    Raises InvalidKey (401) or KeyCheckUnavailable (network / server error)."""
    session = _session()
    try:
        r = _get(session, f"https://{ACCOUNT_HOST}/api/v1/me", key)
    except requests.RequestException as e:
        raise KeyCheckUnavailable(f"Couldn't reach Civitai to check the key ({type(e).__name__}).") from None
    if r.status_code == 401:
        raise InvalidKey("Civitai didn't accept this key.", "invalid_key",
                         "Check you copied all of it, or add a new key on civitai.com/user/account → API Keys.")
    if r.status_code == 403:
        raise InvalidKey("Civitai refused this key: it may be revoked, or the account restricted.", "key_refused",
                         "Add a new key on civitai.com/user/account → API Keys.")
    if not r.ok:
        raise KeyCheckUnavailable(f"Civitai had a problem checking the key (HTTP {r.status_code}). Try again.")
    try:
        me = r.json()
    except ValueError:
        raise KeyCheckUnavailable("Civitai sent an unexpected answer while checking the key. Try again.") from None
    if not isinstance(me, dict) or not me.get("username"):
        raise KeyCheckUnavailable("Civitai sent an unexpected answer while checking the key. Try again.")

    scope = me.get("tokenScope")
    scope = scope if isinstance(scope, int) and not isinstance(scope, bool) else None
    caps = _caps_from_scope(scope)
    image = None
    if probes:
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="civicomfy-keycheck") as pool:
            f_bm = pool.submit(_probe_bookmarks, session, key)
            f_gen = pool.submit(_probe_generate, session, key)
            f_img = pool.submit(_avatar, session, me.get("username"))
            bm, gen, image = f_bm.result(), f_gen.result(), f_img.result()
        # A probe's answer beats the scope bits; "unknown" (network) keeps them.
        if bm != UNKNOWN:
            caps["bookmarks"] = bm
        if gen != UNKNOWN:
            caps["generate"] = gen
    if scope is None:
        caps["post"] = UNKNOWN  # checked the first time you post
    buzz_limit = me.get("buzzLimit")
    return {
        "user": _public_user(me, image),
        "capabilities": caps,
        "token_scope": scope,
        "buzz_limit": buzz_limit if isinstance(buzz_limit, (int, float, dict)) else None,
        "checked_at": _now(),
    }


# --------------------------------------------------------------------------------------------------------------
# status, save, remove, migrate
# --------------------------------------------------------------------------------------------------------------
def _empty_status() -> Dict[str, Any]:
    return {"has_key": False, "source": None, "key_hint": None, "user": None,
            "capabilities": {c: UNKNOWN for c in CAPABILITIES + ("buzz",)}, "checked_at": None,
            "buzz_limit": None, "check_error": None}


def _status_from(key: str, source: str, check: Optional[Dict[str, Any]], error: Optional[str] = None):
    st = _empty_status()
    st.update({"has_key": True, "source": source, "key_hint": mask_key(key)})
    if check:
        st["user"] = check.get("user")
        caps = dict(st["capabilities"])
        caps.update(check.get("capabilities") or {})
        st["capabilities"] = caps
        st["checked_at"] = check.get("checked_at")
        st["buzz_limit"] = check.get("buzz_limit")
    st["check_error"] = error
    return st


def get_status(request=None, refresh: bool = False) -> Dict[str, Any]:
    """SYNC (may hit the network when nothing is cached yet or ``refresh``). Never contains the key."""
    with _lock:
        creds = _load_credentials(request)
        stored = None
        try:
            stored = clean_key(creds.get("key")) if creds.get("key") else None
        except InvalidKey:
            stored = None
        if stored:
            check = creds.get("check")
            fp = _fingerprint(stored)
            if check and check.get("fingerprint") != fp:
                check = None
            key, source = stored, "stored"
        else:
            key = _env_key()
            if not key:
                return _empty_status()
            source = "env"
            fp = _fingerprint(key)
            check = _env_checks.get(fp)

    if check and not refresh:
        return _status_from(key, source, check)
    try:
        result = check_key(key)
    except InvalidKey as e:
        return _status_from(key, source, check, error=f"{e.message} {e.fix or ''}".strip())
    except KeyCheckUnavailable as e:
        return _status_from(key, source, check, error=str(e))
    result["fingerprint"] = fp
    with _creds_lock(request):
        if source == "stored":
            creds = _load_credentials(request)
            if creds.get("key") and _fingerprint(clean_key(creds["key"])) == fp:
                creds["check"] = result
                _save_credentials(request, creds)
        else:
            _env_checks[fp] = result
    return _status_from(key, source, result)


def save_key(request, value: Any) -> Dict[str, Any]:
    """SYNC (network). Check the key with Civitai and store it only when Civitai accepts it.
    Raises InvalidKey for a bad key and KeyCheckUnavailable when Civitai can't be reached."""
    key = clean_key(value)
    result = check_key(key)
    result["fingerprint"] = _fingerprint(key)
    with _creds_lock(request):
        creds = _load_credentials(request)
        creds.update({"version": 1, "key": key, "saved_at": _now(), "check": result})
        _save_credentials(request, creds)
    log.info("[Civicomfy] Civitai API key saved for ComfyUI user %s (%s).", _user_id(request), mask_key(key))
    return _status_from(key, "stored", result)


def remove_key(request) -> Dict[str, Any]:
    with _creds_lock(request):
        path = credentials_path(request)
        creds = _load_credentials(request)
        if creds.get("key"):
            creds.pop("key", None)
            creds.pop("check", None)
            creds.pop("saved_at", None)
            if path:
                atomic_write_json(path, creds)
            log.info("[Civicomfy] Civitai API key removed for ComfyUI user %s.", _user_id(request))
    return get_status(request)


def migrate_key(request, value: Any) -> Dict[str, Any]:
    """Move the 1.x ``Civicomfy.ApiKey`` setting into the store. Idempotent:
    - a stored key always wins (the 1.x value is dropped);
    - the same key again is a no-op;
    - an empty or invalid value changes nothing.
    A key Civitai can't be reached for is stored unchecked (it worked in 1.x) and checked on next status."""
    try:
        key = clean_key(value)
    except InvalidKey:
        return get_status(request)
    with _lock:
        creds = _load_credentials(request)
        if creds.get("key"):
            return get_status(request)
    try:
        return save_key(request, key)
    except InvalidKey:
        log.info("[Civicomfy] The 1.x API key was refused by Civitai; it was not migrated.")
        return get_status(request)
    except KeyCheckUnavailable:
        with _creds_lock(request):
            creds = _load_credentials(request)
            if not creds.get("key"):
                creds.update({"version": 1, "key": key, "saved_at": _now(), "migrated": True})
                _save_credentials(request, creds)
        return get_status(request)


def capability(request, name: str) -> str:
    """Cached capability state for the request's key ("allowed" | "denied" | "unknown"). No network."""
    with _lock:
        creds = _load_credentials(request)
        stored = creds.get("key")
        if stored:
            check = creds.get("check") or {}
        else:
            key = _env_key()
            check = _env_checks.get(_fingerprint(key)) if key else None
            check = check or {}
    return (check.get("capabilities") or {}).get(name, UNKNOWN)


def set_capability(request, name: str, state: str) -> None:
    """Record what a real call learned (e.g. posting worked, or a 403 said "required scope")."""
    if state not in (ALLOWED, DENIED, UNKNOWN):
        return
    with _creds_lock(request):
        creds = _load_credentials(request)
        if creds.get("key"):
            check = creds.get("check")
            if not isinstance(check, dict):
                check = {"fingerprint": _fingerprint(clean_key(creds["key"])), "capabilities": {}}
            check.setdefault("capabilities", {})[name] = state
            creds["check"] = check
            _save_credentials(request, creds)
            return
        key = _env_key()
        if key:
            fp = _fingerprint(key)
            check = _env_checks.setdefault(fp, {"fingerprint": fp, "capabilities": {}})
            check.setdefault("capabilities", {})[name] = state


def note_response(request, name: str, status: Optional[int], text: str = "") -> bool:
    """Feed any Civitai response for capability ``name`` here. A 403 that says "required scope" marks it denied;
    a success marks it allowed. Returns True when the response was a scope refusal."""
    if _is_scope_refusal(status, text):
        set_capability(request, name, DENIED)
        return True
    if status is not None and 200 <= status < 300 and capability(request, name) != ALLOWED:
        set_capability(request, name, ALLOWED)
    return False


def scope_fix(name: str) -> str:
    scope = SCOPE_NAMES.get(name)
    need = f" with {scope}" if scope else ""
    return (f"Add a new key{need} on civitai.com/user/account → API Keys, then use Replace key in Civicomfy → "
            f"Accounts.")


# --------------------------------------------------------------------------------------------------------------
# spending guard
# --------------------------------------------------------------------------------------------------------------
def _num(value: Any, default: Optional[float]) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return default
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    if n != n or n < 0 or n > 1e9:
        return default
    return int(n) if n == int(n) else n


def _load_spending() -> Dict[str, Any]:
    return _spending_from(_read_json(SPENDING_FILE))


def _spending_from(data: Any) -> Dict[str, Any]:
    data = data if isinstance(data, dict) else {}
    out = dict(SPENDING_DEFAULTS)
    for k in ("confirm_over", "daily_cap"):
        if k in data:
            out[k] = _num(data.get(k), SPENDING_DEFAULTS[k])
    spent = data.get("spent") if isinstance(data.get("spent"), dict) else {}
    out["spent"] = {"date": spent.get("date"), "buzz": _num(spent.get("buzz"), 0) or 0}
    return out


def spent_today() -> float:
    sp = _load_spending()["spent"]
    return sp["buzz"] if sp.get("date") == _today() else 0


def get_spending() -> Dict[str, Any]:
    with _lock:
        s = _load_spending()
    return {"confirm_over": s["confirm_over"], "daily_cap": s["daily_cap"],
            "spent_today": s["spent"]["buzz"] if s["spent"].get("date") == _today() else 0}


def set_spending(values: Dict[str, Any]) -> Dict[str, Any]:
    """Update the limits. ``None``/"" for a number means "no limit". Raises ValueError for a bad number."""
    def change(data: Any) -> Dict[str, Any]:
        cur = _spending_from(data)
        for k in ("confirm_over", "daily_cap"):
            if k in values:
                v = values.get(k)
                if v is None or v == "":
                    cur[k] = None
                else:
                    n = _num(v, -1)
                    if n == -1 or n is None:
                        label = "the ask-first amount" if k == "confirm_over" else "the daily limit"
                        raise ValueError(f"Enter a whole number of Buzz for {label}, or leave it empty for no limit.")
                    cur[k] = n
        cur.pop("allow_remote", None)  # 2.0 betas had a "from other computers" switch
        return cur

    with _lock:  # read and write under the shared lock: another Pod may be adding to today's spend
        update_json(SPENDING_FILE, change, mode=0o600, default={})
    return get_spending()


def check_spend(request, estimated_buzz: Optional[float], confirm: bool = False) -> None:
    """Raise SpendRefused unless a Civitai run of about ``estimated_buzz`` may go ahead now.
    Order: no key → daily cap → ask-first threshold (the UI re-sends with confirm=True)."""
    if not get_civitai_key(request):
        raise SpendRefused("no_key", "Create on Civitai needs your Civitai API key. Add it in Civicomfy → Accounts.")
    est = _num(estimated_buzz, 0) or 0
    with _lock:
        s = _load_spending()
    cap = s["daily_cap"]
    spent = s["spent"]["buzz"] if s["spent"].get("date") == _today() else 0
    if cap is not None and spent + est > cap:
        left = max(cap - spent, 0)
        raise SpendRefused(
            "daily_cap",
            f"This run would pass your daily limit of {cap:g} Buzz ({spent:g} spent today, {left:g} left). Raise the "
            "limit in Civicomfy → Accounts, or run it on this machine for free.",
            daily_cap=cap, spent_today=spent, estimated=est)
    threshold = s["confirm_over"]
    if threshold is not None and est > threshold and not confirm:
        raise SpendRefused(
            "over_threshold",
            f"This run costs about {est:g} Buzz, more than the {threshold:g} Buzz you asked to confirm. Run it anyway?",
            needs_confirm=True, confirm_over=threshold, estimated=est)


def record_spend(request, buzz: float) -> None:
    """Add ``buzz`` to today's total (local day). Call it once a run is submitted, with its expected or final cost."""
    amount = _num(buzz, 0) or 0
    if amount <= 0:
        return
    today = _today()

    def add(data: Any) -> Dict[str, Any]:
        cur = _spending_from(data)
        prev = cur["spent"]["buzz"] if cur["spent"].get("date") == today else 0
        cur["spent"] = {"date": today, "buzz": round(prev + amount, 3)}
        return cur

    # Re-read under the shared lock and add, so runs from several Pods on one volume all count.
    with _lock:
        update_json(SPENDING_FILE, add, mode=0o600, default={})


def require_writes_allowed(request) -> None:
    """Posting and other writes as the user: need a key."""
    if not get_civitai_key(request):
        raise SpendRefused("no_key", "Posting needs your Civitai API key. Add it in Civicomfy → Accounts.")
