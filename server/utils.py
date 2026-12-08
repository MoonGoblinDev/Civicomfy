# ================================================
# File: server/utils.py
# ================================================
import contextvars
import logging
import os
from typing import Any, Dict, List, Optional

from aiohttp import web

from ..api.civitai import (
    CivitaiAPI,
    DEFAULT_CIVITAI_HOST,
    normalize_civitai_host,
)
from ..utils.helpers import parse_civitai_input, select_primary_file

log = logging.getLogger("civicomfy")


async def get_request_json(request):
    """Safely get JSON data from request."""
    try:
        return await request.json()
    except Exception as e:
        log.info("Invalid JSON in request to %s: %s", request.path, e)
        raise web.HTTPBadRequest(reason=f"Invalid JSON format: {e}")


def json_error(status: int, error: str, details: Any = None, **extra: Any) -> web.Response:
    """Uniform error response: {"error": str, "details": any, "status_code": int, ...extra}."""
    body: Dict[str, Any] = {"error": error, "details": details, "status_code": status}
    body.update(extra)
    headers = None
    if status == 429 and extra.get("retry_after") is not None:
        headers = {"Retry-After": str(extra["retry_after"])}
    return web.json_response(body, status=status, headers=headers)


def http_error_response(http_err: web.HTTPException) -> web.Response:
    """Turn an aiohttp HTTPException raised inside a route into the uniform JSON error shape."""
    details = None
    try:
        # aiohttp 3: `.text` is a str property (not a coroutine); `.body` may be bytes.
        text = http_err.text if isinstance(getattr(http_err, "text", None), str) else None
        if text is None and isinstance(http_err.body, (bytes, bytearray)):
            text = http_err.body.decode("utf-8", errors="ignore")
        if text and text.strip() != f"{http_err.status}: {http_err.reason}":
            details = text
    except Exception:
        details = None
    return json_error(http_err.status, http_err.reason or "Error", details)


_REQUEST: "contextvars.ContextVar" = contextvars.ContextVar("civicomfy_request", default=None)


_PROXY_HEADERS = ("X-Forwarded-For", "X-Real-IP", "Forwarded", "X-Forwarded-Host", "CF-Connecting-IP",
                  "True-Client-IP")


def is_same_machine(request) -> bool:
    """Did this request come from the computer running ComfyUI itself? Only then may Civicomfy act on its desktop
    (open a folder in Finder / Explorer). A loopback peer is not enough: a proxy on the same machine (a cloud Pod's
    password proxy, a tunnel) forwards other people's requests from 127.0.0.1, so any forwarding header, or a cloud
    machine, means no."""
    import ipaddress
    try:
        peer = (request.remote or "").split("%", 1)[0]
        if not peer or not ipaddress.ip_address(peer).is_loopback:
            return False
    except (ValueError, AttributeError):
        return False
    if any(h in request.headers for h in _PROXY_HEADERS):
        return False
    from ..utils.data_dir import cloud_provider
    return cloud_provider() is None


def bind_request(request) -> None:
    """Remember the current aiohttp request for this task (and threads started with asyncio.to_thread), so
    deep helpers resolve the right user's Civitai key / HF token without passing the request around."""
    _REQUEST.set(request)


def current_request():
    return _REQUEST.get()


def _key_module():
    try:
        from ..api import civitai_key as K
        return K
    except Exception:  # pragma: no cover - B's module missing or broken
        return None


def resolve_civitai_api_key(payload: Optional[Dict[str, Any]] = None, request=None) -> Optional[str]:
    """
    The Civitai key for a request (never logged, never returned to the browser):
    1) the key stored on the server for the request's ComfyUI user (api.civitai_key, set under Accounts)
    2) `CIVITAI_API_KEY` (also through api.civitai_key)
    3) transition only: an `api_key` sent in the body by the 1.x UI
    """
    request = request if request is not None else _REQUEST.get()
    K = _key_module()
    if K is not None:
        try:
            key = K.get_civitai_key(request)
        except Exception as e:  # never fail a request over the key store
            log.debug("Key store unavailable: %s", type(e).__name__)
            key = None
        if key:
            return key
    request_key = ""
    if isinstance(payload, dict):
        raw_key = payload.get("api_key", "")
        if isinstance(raw_key, str):
            request_key = raw_key.strip()
    if request_key:
        return request_key
    env_key = os.getenv("CIVITAI_API_KEY", "").strip()
    return env_key or None


def civitai_key_from_request(request) -> Optional[str]:
    """Shorthand for routes that have no JSON body."""
    return resolve_civitai_api_key(None, request)


_HF_TOKEN_MAX_BYTES = 4096


def _clean_hf_token(value: Any) -> Optional[str]:
    """A usable token string, or None. Rejects anything that can't go into an HTTP header."""
    if not isinstance(value, str):
        return None
    token = value.strip()
    if not token or len(token) > 1024 or any(ord(c) < 33 or ord(c) > 126 for c in token):
        return None
    return token


def _hf_token_file_candidates() -> List[str]:
    """Where `huggingface-cli login` / `hf auth login` store the token (huggingface_hub rules)."""
    paths: List[str] = []
    explicit = os.getenv("HF_TOKEN_PATH", "").strip()
    if explicit:
        paths.append(os.path.expanduser(explicit))
    hf_home = os.getenv("HF_HOME", "").strip()
    if hf_home:
        paths.append(os.path.join(os.path.expanduser(hf_home), "token"))
    else:
        xdg = os.getenv("XDG_CACHE_HOME", "").strip()
        if xdg:
            paths.append(os.path.join(os.path.expanduser(xdg), "huggingface", "token"))
        paths.append(os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "token"))
    return paths


def _read_hf_token_file() -> Optional[str]:
    for path in _hf_token_file_candidates():
        try:
            if not os.path.isfile(path):
                continue
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                token = _clean_hf_token(fh.read(_HF_TOKEN_MAX_BYTES))
            if token:
                return token
        except OSError as e:  # unreadable: try the next place, never fail the request
            log.debug("Could not read the Hugging Face token file (%s).", type(e).__name__)
    return None


# --- Hugging Face token stored on the server (per ComfyUI user, next to the Civitai credentials) ---
HF_TOKEN_FILE = "hf_token.json"


def _hf_token_path(request=None) -> Optional[str]:
    K = _key_module()
    if K is None:
        return None
    try:
        d = K.credentials_dir(request)
    except Exception:
        return None
    return os.path.join(d, HF_TOKEN_FILE) if d else None


def stored_hf_token(request=None) -> Optional[str]:
    path = _hf_token_path(request)
    if not path or not os.path.isfile(path):
        return None
    try:
        import json
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return _clean_hf_token(data.get("token") if isinstance(data, dict) else None)
    except Exception as e:
        log.debug("Could not read the stored Hugging Face token (%s).", type(e).__name__)
        return None


def save_hf_token(request, token: Any) -> None:
    """Store (or with token=None, remove) the Hugging Face token. Raises ValueError for a bad token."""
    path = _hf_token_path(request)
    if not path:
        raise ValueError("Civicomfy can't find ComfyUI's user folder to store the token.")
    if token is None:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    clean = _clean_hf_token(token)
    if not clean:
        raise ValueError("That doesn't look like a Hugging Face token.")
    K = _key_module()
    K.atomic_write_json(path, {"token": clean}, mode=0o600)


def hf_token_status(request=None) -> Dict[str, Any]:
    """{"has_token", "source": "stored" | "env" | "file" | None, "hint": "••••abcd" | None}. Never the token."""
    token, source = stored_hf_token(request), "stored"
    if not token:
        for env_name in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
            token = _clean_hf_token(os.getenv(env_name, ""))
            if token:
                source = "env"
                break
    if not token:
        token, source = _read_hf_token_file(), "file"
    return {"has_token": bool(token), "source": source if token else None,
            "hint": ("••••" + token[-4:]) if token else None}


def resolve_hf_token(payload: Optional[Dict[str, Any]] = None, request=None) -> Optional[str]:
    """
    Resolve the Hugging Face token (never logged):
    1) the token stored on the server for the request's user (Settings › Hugging Face)
    2) transition only: payload `hf_token` from the 1.x UI
    3) `HF_TOKEN` / `HUGGING_FACE_HUB_TOKEN`
    4) the token file written by `huggingface-cli login`
    """
    request = request if request is not None else _REQUEST.get()
    token = stored_hf_token(request)
    if token:
        return token
    if isinstance(payload, dict):
        token = _clean_hf_token(payload.get("hf_token"))
        if token:
            return token
    for env_name in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        token = _clean_hf_token(os.getenv(env_name, ""))
        if token:
            return token
    return _read_hf_token_file()


def resolve_civitai_host(payload: Optional[Dict[str, Any]] = None) -> str:
    """
    Resolve the Civitai host to use:
    1) payload `civitai_host` (only "civitai.red" / "civitai.com"; "civitai.green" maps to .com)
    2) `CIVITAI_HOST` environment variable (same rule)
    3) DEFAULT_CIVITAI_HOST ("civitai.red")
    """
    if isinstance(payload, dict):
        host = normalize_civitai_host(payload.get("civitai_host"))
        if host:
            return host
    host = normalize_civitai_host(os.getenv("CIVITAI_HOST", ""))
    if host:
        return host
    return DEFAULT_CIVITAI_HOST


# ---------------------------------------------------------------------------
# Shared model lookup (used by the details and download routes)
# ---------------------------------------------------------------------------
class CivitaiLookupError(Exception):
    """A lookup failure with the HTTP status to return and a human readable message.

    `message` is short and friendly; `details` is a string that repeats it with whatever Civitai
    said (the current frontend shows `details` first). `retry_after` is set for 429.
    """

    def __init__(self, status: int, message: str, details: Any = None, retry_after: Optional[int] = None):
        super().__init__(message)
        self.status = int(status)
        self.message = message
        self.details = details if details is not None else message
        self.retry_after = retry_after

    def to_response(self, **extra: Any) -> web.Response:
        if self.retry_after is not None:
            extra.setdefault("retry_after", self.retry_after)
        return json_error(self.status, self.message, self.details, **extra)


def _to_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        s = str(value).strip()
        return int(s) if s.isdigit() and int(s) > 0 else None
    except (TypeError, ValueError):
        return None


def _is_api_error(result: Any) -> bool:
    return isinstance(result, dict) and "error" in result and "status_code" in result


def _fail(status: int, message: str, api_text: str = "", retry_after: Optional[int] = None):
    details = f"{message} Civitai said: {api_text}" if api_text else message
    raise CivitaiLookupError(status, message, details, retry_after=retry_after)


def _raise_for_api_error(result: Any, what: str) -> None:
    """Raise CivitaiLookupError for an error dict from CivitaiAPI (or an empty result)."""
    if result is None:
        _fail(502, f"Civitai returned an empty response for {what}.")
    if not _is_api_error(result):
        if not isinstance(result, dict):
            _fail(502, f"Unexpected response from Civitai for {what}.")
        return

    status = result.get("status_code")
    api_msg = result.get("details")
    api_text = api_msg if isinstance(api_msg, str) else (str(api_msg) if api_msg else "")
    api_text = api_text[:300]
    lowered = api_text.lower()

    if status is None:
        _fail(502, "Could not reach Civitai. Check your internet connection and try again.", api_text)
    if status == 404:
        _fail(404, f"{what} was not found on Civitai (deleted, private, or wrong ID).", api_text)
    if status == 400:
        _fail(400, f"Civitai rejected the request for {what}.", api_text)
    if status == 401:
        _fail(401, f"{what} requires a Civitai API key. Add your key in the Civicomfy settings.", api_text)
    if status == 403:
        if "scope" in lowered:
            _fail(403, "Your Civitai API key lacks the required scope (ModelsRead). "
                       "Create a key with read access in your Civitai account settings.", api_text)
        _fail(403, f"Civitai denied access to {what}.", api_text)
    if status == 410:
        _fail(410, f"{what} has been archived on Civitai; its files are no longer available.", api_text)
    if status == 429:
        retry_after = result.get("retry_after")
        wait = f" Try again in {retry_after} s." if retry_after else " Try again in a moment."
        _fail(429, "Rate limited by Civitai." + wait, retry_after=retry_after)
    if status >= 500:
        _fail(502, f"Civitai had a server error ({status}) while loading {what}. Try again later.", api_text)
    _fail(status, f"Civitai error {status} while loading {what}.", api_text)


def is_model_archived(model_info: Dict[str, Any]) -> bool:
    return str(model_info.get("mode") or "").lower() in ("archived", "takendown")


def resolve_civitai_model(api: CivitaiAPI, model_url_or_id: Any, version_id: Any = None,
                          file_id: Any = None, file_name_contains: Optional[str] = None) -> Dict[str, Any]:
    """SYNC (call through asyncio.to_thread). Resolve a Civitai URL/ID to model, version and file.

    Returns {"model_info", "version_info", "primary_file", "target_model_id", "target_version_id"}.
    - version_id (explicit) wins over a modelVersionId in the URL; without either, the first
      Published version (model.modelVersions is newest-first) is used.
    - primary_file honours file_id, then file_name_contains, else helpers.select_primary_file.
    Raises CivitaiLookupError (status, message, details) on every failure.
    """
    model_id: Optional[int] = None
    parsed_version_id: Optional[int] = None
    if model_url_or_id is not None and str(model_url_or_id).strip():
        try:
            model_id, parsed_version_id = parse_civitai_input(str(model_url_or_id).strip())
        except Exception as exc:  # helpers owns parsing; never let it 500 us
            log.info("Could not parse Civitai input %r: %s", model_url_or_id, exc)
            model_id, parsed_version_id = None, None

    explicit_version = _to_int(version_id)
    target_version_id = explicit_version or parsed_version_id
    target_file_id = _to_int(file_id)

    if not model_id and not target_version_id:
        raise CivitaiLookupError(400, "Could not find a Civitai model ID in the input. Paste a model URL "
                                      "(e.g. https://civitai.red/models/12345) or a numeric model ID.")

    # --- Version first when we have one (gives us the model ID for /model-versions/ URLs) ---
    version_info: Optional[Dict[str, Any]] = None
    if target_version_id:
        result = api.get_model_version_info(target_version_id)
        _raise_for_api_error(result, f"Version {target_version_id}")
        version_info = result
        version_model_id = _to_int(version_info.get("modelId"))
        if version_model_id and model_id and version_model_id != model_id:
            log.info("Version %s belongs to model %s, not %s; using %s",
                     target_version_id, version_model_id, model_id, version_model_id)
        model_id = version_model_id or model_id
        if not model_id:
            raise CivitaiLookupError(404, f"Version {target_version_id} has no parent model on Civitai.")

    # --- Model ---
    model_info = api.get_model_info(model_id)
    _raise_for_api_error(model_info, f"Model {model_id}")

    versions = model_info.get("modelVersions") if isinstance(model_info.get("modelVersions"), list) else []
    if version_info is None:
        if not versions:
            if is_model_archived(model_info):
                raise CivitaiLookupError(410, f"Model {model_id} has been archived on Civitai; "
                                              "its files are no longer available.")
            raise CivitaiLookupError(404, f"Model {model_id} has no published versions.")
        summary = next((v for v in versions if isinstance(v, dict) and v.get("status") == "Published"), None)
        summary = summary or next((v for v in versions if isinstance(v, dict)), None)
        target_version_id = _to_int(summary.get("id")) if summary else None
        if not target_version_id:
            raise CivitaiLookupError(404, f"Model {model_id} has no usable version.")

        result = api.get_model_version_info(target_version_id)
        transient = _is_api_error(result) and (result.get("status_code") is None
                                               or result.get("status_code") >= 500)
        if transient:
            # The summary inside model_info has files/images/downloadUrl too; good enough.
            log.warning("Could not load full details for version %s (%s); using the model summary",
                        target_version_id, result.get("details") or result.get("error"))
            version_info = dict(summary)
        else:
            _raise_for_api_error(result, f"Version {target_version_id}")
            version_info = result

    # Make sure the keys downstream code relies on are always present.
    version_info.setdefault("id", target_version_id)
    version_info.setdefault("modelId", model_id)
    if not isinstance(version_info.get("model"), dict):
        version_info["model"] = {
            "name": model_info.get("name"),
            "type": model_info.get("type"),
            "nsfw": model_info.get("nsfw"),
            "poi": model_info.get("poi"),
        }
    if not isinstance(version_info.get("files"), list):
        version_info["files"] = []
    if not isinstance(version_info.get("images"), list):
        version_info["images"] = []
    version_info.setdefault("description", None)
    version_info.setdefault("baseModel", None)

    # Early-access deadline only appears in the model's version summary.
    summary_for_version = next((v for v in versions if isinstance(v, dict)
                                and _to_int(v.get("id")) == target_version_id), None)
    if summary_for_version:
        for key in ("earlyAccessDeadline", "availability", "status"):
            if summary_for_version.get(key) is not None and version_info.get(key) is None:
                version_info[key] = summary_for_version[key]

    # --- Files ---
    files: List[Dict[str, Any]] = [f for f in version_info["files"] if isinstance(f, dict)]
    if not files and version_info.get("downloadUrl"):
        files = [{
            "id": None,
            "name": version_info.get("name") or f"version_{target_version_id}_file",
            "primary": True, "type": "Model", "sizeKB": version_info.get("fileSizeKB"),
            "downloadUrl": version_info["downloadUrl"], "hashes": {}, "metadata": {},
        }]
        version_info["files"] = files

    version_label = f"Version {target_version_id} ({version_info.get('name') or 'unnamed'})"
    if not files:
        if is_model_archived(model_info):
            raise CivitaiLookupError(410, f"Model {model_id} has been archived on Civitai; "
                                          "its files are no longer available.")
        raise CivitaiLookupError(410, f"{version_label} has no downloadable files on Civitai.")

    primary_file: Optional[Dict[str, Any]] = None
    if target_file_id:
        primary_file = next((f for f in files if _to_int(f.get("id")) == target_file_id), None)
        if primary_file is None:
            available = ", ".join(str(f.get("id")) for f in files)
            _fail(404, f"File {target_file_id} is not part of {version_label}. Available file IDs: {available}.")
    elif file_name_contains and isinstance(file_name_contains, str) and file_name_contains.strip():
        needle = file_name_contains.strip().lower()
        primary_file = next((f for f in files if needle in str(f.get("name") or "").lower()
                             and f.get("downloadUrl")), None)
        if primary_file is None:
            log.info("No file in %s matches %r; using the primary file", version_label, file_name_contains)

    if primary_file is None:
        primary_file = select_primary_file(files)
    if not primary_file:
        raise CivitaiLookupError(410, f"{version_label} has no file with a download URL.")
    if not primary_file.get("downloadUrl"):
        raise CivitaiLookupError(410, f"File '{primary_file.get('name')}' in {version_label} "
                                      "has no download URL on Civitai.")

    return {
        "model_info": model_info,
        "version_info": version_info,
        "primary_file": primary_file,
        "target_model_id": int(model_id),
        "target_version_id": int(target_version_id),
    }
