# ================================================
# File: downloader/chunk_downloader.py
# ================================================
"""Downloads one file, with several connections when the server allows it.

How a download runs:

1. Resolve: GET the original URL with ``Range: bytes=0-0``, following redirects by hand.
   Credentials are decided per hop: the Civitai API key goes only to Civitai hosts
   (``is_civitai_host``), the Hugging Face token only to huggingface.co (``is_hf_host``).
   Neither is ever sent to the storage host the download endpoint redirects to (a presigned
   Cloudflare R2 URL for Civitai, which rejects HEAD and any extra Authorization header; a
   signed ``*.cdn.hf.co`` / xethub URL for Hugging Face). The same request tells us whether
   ranges work (206 + Content-Range) and the real file size. Signed URLs expire; a 403/400
   from the storage host re-resolves the stable original URL (``_refresh_url``).
2. Download into ``<final>.part`` (one connection) or ``<final>.parts/part_N`` (several),
   checking every segment response is a 206 with the exact Content-Range we asked for.
   A server that answers 200 to a range request makes us fall back to one connection.
3. Verify the exact size and, when known, the SHA256, then ``os.replace`` the temp file
   onto the final path. A failed download never touches an existing final file.

Cancellation (``cancel()``) and internal failures both set ``_stop_event``; only
``cancel()`` marks the download as cancelled by the user, so real errors keep their message.
"""

import email.utils
import hashlib
import json
import logging
import math
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

import requests

if TYPE_CHECKING:
    from .manager import DownloadManager

from .. import config as _config

DEFAULT_CHUNK_SIZE = getattr(_config, "DEFAULT_CHUNK_SIZE", 1024 * 1024)
DOWNLOAD_TIMEOUT = getattr(_config, "DOWNLOAD_TIMEOUT", 60)
HEAD_REQUEST_TIMEOUT = getattr(_config, "HEAD_REQUEST_TIMEOUT", 25)

logger = logging.getLogger("civicomfy")

# --- Civitai host check (contract: api/civitai.py provides is_civitai_host) ---
_FALLBACK_CIVITAI_HOSTS = ("civitai.red", "civitai.com", "civitai.green")


def _fallback_is_civitai_host(url_or_host: str) -> bool:
    value = (url_or_host or "").strip().lower()
    if not value:
        return False
    if "://" in value:
        host = urlsplit(value).hostname or ""
    else:
        host = value.split("/")[0].split(":")[0]
    host = host.rstrip(".")
    return any(host == h or host.endswith("." + h) for h in _FALLBACK_CIVITAI_HOSTS)


try:
    from ..api.civitai import is_civitai_host  # type: ignore
except Exception:  # B1's helper not there (yet): use the same rule locally
    is_civitai_host = _fallback_is_civitai_host

# --- Hugging Face host check + error mapping (api/huggingface.py) ---
# Tests patch the module-level names (cd.is_hf_host = ...) like is_civitai_host.
try:
    from ..api.huggingface import classify_hf_error, is_hf_host, parse_hf_url  # type: ignore
except Exception:  # pragma: no cover - keep Civitai downloads working without the HF module
    classify_hf_error = None
    parse_hf_url = None

    def is_hf_host(url_or_host: str) -> bool:
        value = (url_or_host or "").strip().lower()
        host = (urlsplit(value).hostname or "") if "://" in value else value.split("/")[0].split(":")[0]
        return host.rstrip(".") in ("huggingface.co", "www.huggingface.co", "hf.co")

MAX_CONNECTIONS = 16
_REDIRECT_CODES = (301, 302, 303, 307, 308)
_CONTENT_RANGE_RE = re.compile(r"^\s*bytes\s+(\d+)-(\d+)/(\d+|\*)\s*$", re.IGNORECASE)


def clamp_connections(value) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = 1
    return max(1, min(MAX_CONNECTIONS, n))


def parse_content_range(header: Optional[str]) -> Optional[Tuple[int, int, Optional[int]]]:
    """'bytes 0-99/1234' -> (0, 99, 1234); total is None for '*'."""
    if not header:
        return None
    m = _CONTENT_RANGE_RE.match(header)
    if not m:
        return None
    total = None if m.group(3) == "*" else int(m.group(3))
    return int(m.group(1)), int(m.group(2)), total


def _parse_retry_after(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(value)
        return max(0.0, dt.timestamp() - time.time())
    except Exception:
        return None


def _safe_url_for_log(url: str) -> str:
    """Drops the query string (presigned signatures, tokens) from URLs we log."""
    try:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}{parts.path}"
    except Exception:
        return "<url>"


class DownloadError(Exception):
    """A download step failed. ``retryable`` errors may succeed on a later attempt."""

    def __init__(self, message: str, *, retryable: bool = False, status: Optional[int] = None,
                 retry_after: Optional[float] = None, refresh_url: bool = False):
        super().__init__(message)
        self.message = message
        self.retryable = retryable
        self.status = status
        self.retry_after = retry_after
        self.refresh_url = refresh_url

    def __str__(self):
        return self.message


class _Stopped(Exception):
    """Internal: the stop event fired (user cancel or another thread failed)."""


class _RangeNotHonored(Exception):
    """Internal: a range request did not get the exact 206 we asked for."""


def _response_message(response: requests.Response) -> str:
    """Short human-readable reason from an error response body (JSON, XML or text)."""
    try:
        raw = response.raw.read(4096, decode_content=True) if response.raw is not None else b""
    except Exception:
        try:
            raw = response.content[:4096]
        except Exception:
            raw = b""
    text = raw.decode("utf-8", errors="replace").strip() if isinstance(raw, (bytes, bytearray)) else str(raw)
    if not text:
        return ""
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            parts = []
            for key in ("message", "error", "reason"):
                val = data.get(key)
                if isinstance(val, str) and val.strip() and val.strip() not in parts:
                    parts.append(val.strip())
            deadline = data.get("deadline") or data.get("earlyAccessDeadline")
            if isinstance(deadline, (str, int, float)) and str(deadline).strip():
                parts.append(f"deadline: {str(deadline).strip()[:40]}")
            if parts:
                return " - ".join(parts)[:300]
    except ValueError:
        pass
    m = re.search(r"<Code>(.*?)</Code>", text)
    if m:
        msg = re.search(r"<Message>(.*?)</Message>", text)
        return f"{m.group(1)}: {msg.group(1) if msg else ''}"[:300]
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:300]


def _classify_hf_http_error(status: int, url: str, body_message: str, retry_after: Optional[float],
                            error_code: Optional[str], has_hf_token: bool) -> DownloadError:
    """Errors from huggingface.co itself (resolve endpoint): gated, license, not found, rate limit."""
    repo = revision = path = None
    try:
        parsed = parse_hf_url(url) if parse_hf_url else None
        if parsed:
            repo, revision, path = parsed["repo"], parsed["revision"], parsed["path"]
    except Exception:
        pass
    if classify_hf_error is not None:
        err = classify_hf_error(status, error_code, body_message, repo=repo, revision=revision, path=path,
                                has_token=has_hf_token,
                                retry_after=int(retry_after) if retry_after is not None else None)
        message = err.message
    else:
        message = f"Hugging Face error {status}" + (f" ({body_message})" if body_message else "") + "."
    retryable = status in (408, 429) or status >= 500
    return DownloadError(message, status=status, retryable=retryable,
                         retry_after=retry_after if retryable else None)


def classify_http_error(status: int, url: str, body_message: str = "",
                        retry_after: Optional[float] = None, error_code: Optional[str] = None,
                        has_hf_token: bool = False) -> DownloadError:
    """Maps an HTTP error status to a DownloadError with a message a user can act on."""
    if is_hf_host(url) and status in (400, 401, 403, 404, 410, 429):
        return _classify_hf_http_error(status, url, body_message, retry_after, error_code, has_hf_token)
    civitai = is_civitai_host(url)
    detail = f" ({body_message})" if body_message else ""
    lower = (body_message or "").lower()

    if status == 401:
        return DownloadError(
            "Civitai requires you to be logged in to download this file (or the creator restricted downloads). "
            "Add a valid Civitai API key in Civicomfy settings." + detail, status=status)
    if status == 403:
        if civitai:
            if "scope" in lower:
                msg = ("Your Civitai API key does not have the required scope. Create a key with the "
                       "'ModelsRead' permission in your Civitai account settings.")
            elif "early access" in lower or "early-access" in lower or "earlyaccess" in lower:
                msg = "This model version is in Early Access on Civitai and can't be downloaded yet without buying access."
            elif "scan" in lower:
                msg = "Civitai blocked this file because it did not pass the safety scan."
            elif any(k in lower for k in ("no-access", "no access", "purchase", "paid", "buy", "membership")):
                msg = "This model requires paid access on Civitai (you don't have access with this account)."
            else:
                msg = "Civitai denied access to this file (403)."
            return DownloadError(msg + detail, status=status)
        # Storage host: usually an expired or invalid presigned link -> get a fresh one.
        return DownloadError(f"Storage server refused the request (403){detail}; the download link may have expired.",
                             status=status, retryable=True, refresh_url=True)
    if status == 404:
        return DownloadError("File not found (404)." + (" Civitai says: " + body_message if body_message and civitai else ""),
                             status=status)
    if status == 410:
        return DownloadError("This model version has been archived on Civitai and can no longer be downloaded (410).",
                             status=status)
    if status == 416:
        return DownloadError("The server rejected the requested byte range (416).", status=status)
    if status == 429:
        return DownloadError("Rate limited by " + ("Civitai" if civitai else "the server") + " (429).",
                             status=status, retryable=True, retry_after=retry_after)
    if status == 400 and not civitai:
        return DownloadError(f"Storage server rejected the request (400){detail}.", status=status,
                             retryable=True, refresh_url=True)
    if status == 408 or status >= 500:
        return DownloadError(f"Server error ({status}){detail}.", status=status, retryable=True, retry_after=retry_after)
    return DownloadError(f"HTTP error {status}{detail}.", status=status)


class ChunkDownloader:
    """Downloads one URL to ``output_path`` (multi-connection when possible)."""

    STATUS_UPDATE_INTERVAL = 0.5
    HEAD_REQUEST_TIMEOUT = HEAD_REQUEST_TIMEOUT  # used as the probe timeout
    DOWNLOAD_TIMEOUT = DOWNLOAD_TIMEOUT          # read timeout for data requests
    CONNECT_TIMEOUT = 15
    MIN_SIZE_FOR_MULTI = 32 * 1024 * 1024        # below this a single connection is used
    MIN_SEGMENT_SIZE = 4 * 1024 * 1024
    MAX_ATTEMPTS = 6                             # per segment / per single download
    MAX_URL_REFRESHES = 3
    MAX_REDIRECTS = 10
    BACKOFF_BASE = 1.0
    BACKOFF_CAP = 30.0
    MAX_RETRY_AFTER = 300.0

    def __init__(self, url: str, output_path: str, num_connections: int = 4,
                 chunk_size: int = DEFAULT_CHUNK_SIZE, manager: 'DownloadManager' = None,
                 download_id: str = None, api_key: Optional[str] = None,
                 known_size: Optional[int] = None, expected_sha256: Optional[str] = None,
                 hf_token: Optional[str] = None, resume: bool = False):
        if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
            raise ValueError("Download URL must be an http(s) URL")
        self.initial_url = url
        self.url = url  # resolved (possibly presigned) URL

        self.output_path = Path(output_path)
        self.temp_file = self.output_path.with_name(self.output_path.name + ".part")
        self.parts_dir = self.output_path.with_name(self.output_path.name + ".parts")
        self.resume_file = self.output_path.with_name(self.output_path.name + ".resume.json")
        # Kept for callers that used the old attribute name.
        self.temp_dir = self.parts_dir

        self.num_connections = clamp_connections(num_connections)
        self.chunk_size = max(64 * 1024, int(chunk_size or DEFAULT_CHUNK_SIZE))
        self.manager = manager
        self.download_id = download_id or "N/A"
        self.api_key = api_key or None    # sent only to is_civitai_host() URLs
        self.hf_token = hf_token or None  # sent only to is_hf_host() URLs
        self.size_hint = int(known_size) if isinstance(known_size, (int, float)) and known_size > 0 else None
        self.expected_sha256 = (expected_sha256 or "").strip().lower() or None

        # State
        self.total_size = 0           # exact size from the server, 0 = unknown
        self.supports_ranges = False
        self.downloaded = 0
        self.connection_type = "N/A"
        self.error: Optional[str] = None
        self.sha256: Optional[str] = None
        self.cancel_reason: Optional[str] = None
        # The last DownloadError (status, retry_after, message) for the refusal mapping in the manager.
        self.last_error: Optional[DownloadError] = None
        # Pause = a cancel that keeps the partial data (and a .resume.json) for a later resume=True run.
        self.resume = bool(resume)
        self._paused = threading.Event()
        self._resume_segments: Optional[int] = None
        self._resumed_bytes = 0

        self.lock = threading.Lock()
        self._resolve_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._user_cancelled = threading.Event()
        self._responses: set = set()
        self.threads: List[threading.Thread] = []
        self._seg_done: List[int] = []
        self._range_not_honored = False
        self._url_refreshes = 0

        self._start_time = 0.0
        self._last_update_time = 0.0
        self._last_downloaded_bytes = 0
        self._speed = 0.0

    # ------------------------------------------------------------------ control
    @property
    def is_cancelled(self) -> bool:
        """True only when the user (or shutdown) cancelled the download."""
        return self._user_cancelled.is_set()

    @property
    def is_stopped(self) -> bool:
        return self._stop_event.is_set()

    def cancel(self, reason: Optional[str] = None):
        """Cancels the download. Does not overwrite a real error, does not call the manager."""
        if not self._user_cancelled.is_set():
            self.cancel_reason = reason or "Cancelled by user"
            logger.info("[Downloader %s] Cancellation requested.", self.download_id)
            self._user_cancelled.set()
        self._stop()

    @property
    def is_paused(self) -> bool:
        return self._paused.is_set()

    def pause(self):
        """Stops the download but keeps the partial data so a resume=True run continues it."""
        self._paused.set()
        self.cancel("Paused")

    def _stop(self):
        self._stop_event.set()
        with self.lock:
            responses = list(self._responses)
        for resp in responses:  # unblock threads waiting on a socket read
            try:
                resp.close()
            except Exception:
                pass

    def _fail(self, message: str, err: Optional["DownloadError"] = None):
        """Records the first real error and stops every other thread."""
        with self.lock:
            if self.error is None:
                self.error = message
                if err is not None:
                    self.last_error = err
        logger.warning("[Downloader %s] %s", self.download_id, message)
        self._stop()

    def _check_stop(self):
        if self._stop_event.is_set():
            raise _Stopped()

    def _backoff(self, attempt: int, retry_after: Optional[float] = None) -> bool:
        """Waits before the next attempt. Returns False if stopped while waiting."""
        if retry_after is not None:
            delay = min(self.MAX_RETRY_AFTER, max(1.0, retry_after))
        else:
            delay = min(self.BACKOFF_CAP, self.BACKOFF_BASE * (2 ** max(0, attempt - 1)))
        return not self._stop_event.wait(delay)

    # ------------------------------------------------------------------ HTTP
    def _headers_for(self, url: str, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers = {"Accept-Encoding": "identity"}
        if extra:
            headers.update(extra)
        # Decided per URL (every redirect hop): each credential only to its own service.
        if self.api_key and is_civitai_host(url):
            headers["Authorization"] = f"Bearer {self.api_key}"
        elif self.hf_token and is_hf_host(url):
            headers["Authorization"] = f"Bearer {self.hf_token}"
        return headers

    def _open(self, url: str, extra_headers: Optional[Dict[str, str]] = None,
              read_timeout: Optional[float] = None) -> Tuple[requests.Response, str]:
        """GET following redirects by hand so Authorization only goes to Civitai / HF hosts."""
        current = url
        timeout = (self.CONNECT_TIMEOUT, read_timeout or self.DOWNLOAD_TIMEOUT)
        for _ in range(self.MAX_REDIRECTS + 1):
            self._check_stop()
            resp = requests.get(current, headers=self._headers_for(current, extra_headers),
                                stream=True, allow_redirects=False, timeout=timeout)
            if resp.status_code in _REDIRECT_CODES and resp.headers.get("Location"):
                nxt = urljoin(current, resp.headers["Location"])
                resp.close()
                if not nxt.lower().startswith(("http://", "https://")):
                    raise DownloadError("Download redirected to an unsupported URL scheme.")
                current = nxt
                continue
            return resp, current
        raise DownloadError("Too many redirects while resolving the download URL.")

    def _raise_for_status(self, resp: requests.Response, url: str):
        if resp.status_code < 400:
            return
        message = resp.headers.get("X-Error-Message") if is_hf_host(url) else None
        message = message or _response_message(resp)
        retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
        raise classify_http_error(resp.status_code, url, message, retry_after,
                                  error_code=resp.headers.get("X-Error-Code"), has_hf_token=bool(self.hf_token))

    def _track(self, resp: requests.Response):
        with self.lock:
            self._responses.add(resp)

    def _untrack(self, resp: requests.Response):
        with self.lock:
            self._responses.discard(resp)
        try:
            resp.close()
        except Exception:
            pass

    # ------------------------------------------------------------------ progress
    def _report(self, **fields):
        if self.manager is not None and self.download_id:
            try:
                self.manager._update_download_status(self.download_id, **fields)
            except Exception as e:  # never let UI bookkeeping kill a download
                logger.debug("[Downloader %s] status update failed: %s", self.download_id, e)

    def _add_progress(self, n: int, force: bool = False):
        report = None
        with self.lock:
            self.downloaded += n
            now = time.monotonic()
            dt = now - self._last_update_time
            if force or dt >= self.STATUS_UPDATE_INTERVAL:
                if dt > 0:
                    self._speed = max(0.0, (self.downloaded - self._last_downloaded_bytes) / dt)
                self._last_update_time = now
                self._last_downloaded_bytes = self.downloaded
                size = self.total_size or self.size_hint or 0
                progress = min(99.9, self.downloaded * 100.0 / size) if size > 0 else 0.0
                report = (progress, self._speed)
        if report is not None:
            self._report(progress=report[0], speed=report[1])

    def _reset_progress(self, value: int = 0):
        with self.lock:
            self.downloaded = value
            self._last_downloaded_bytes = value
            self._last_update_time = time.monotonic()

    # ------------------------------------------------------------------ resolve / probe
    def _resolve_and_probe(self):
        """Resolves redirects once and learns range support + exact size."""
        attempt = 0
        while True:
            self._check_stop()
            attempt += 1
            try:
                resp, final = self._open(self.initial_url, {"Range": "bytes=0-0"},
                                         read_timeout=self.HEAD_REQUEST_TIMEOUT)
                try:
                    self._raise_for_status(resp, final)
                    self.url = final
                    if resp.status_code == 206:
                        cr = parse_content_range(resp.headers.get("Content-Range"))
                        if cr and cr[0] == 0 and cr[2]:
                            self.supports_ranges = True
                            self.total_size = cr[2]
                        else:
                            self.supports_ranges = False
                            self.total_size = 0
                    else:
                        self.supports_ranges = False
                        try:
                            self.total_size = max(0, int(resp.headers.get("Content-Length", 0)))
                        except ValueError:
                            self.total_size = 0
                finally:
                    resp.close()
                logger.info("[Downloader %s] Resolved %s -> %s (ranges: %s, size: %s)", self.download_id,
                            _safe_url_for_log(self.initial_url), _safe_url_for_log(self.url),
                            self.supports_ranges, self.total_size or "unknown")
                if self.total_size:
                    self._report(total_size=self.total_size)
                return
            except DownloadError as e:
                if not e.retryable or attempt >= self.MAX_ATTEMPTS:
                    raise
                logger.warning("[Downloader %s] Resolve attempt %d failed: %s", self.download_id, attempt, e)
                if not self._backoff(attempt, e.retry_after):
                    raise _Stopped()
            except requests.RequestException as e:
                if self.is_stopped:
                    raise _Stopped()
                if attempt >= self.MAX_ATTEMPTS:
                    raise DownloadError(f"Could not reach the download server: {type(e).__name__}: {e}")
                logger.warning("[Downloader %s] Resolve attempt %d failed: %s", self.download_id, attempt, type(e).__name__)
                if not self._backoff(attempt):
                    raise _Stopped()

    def _refresh_url(self, stale_url: str):
        """Gets a fresh presigned URL (they expire) unless another thread already did."""
        with self._resolve_lock:
            if self.url != stale_url:
                return
            if self.url == self.initial_url or self._url_refreshes >= self.MAX_URL_REFRESHES:
                return
            self._url_refreshes += 1
            try:
                resp, final = self._open(self.initial_url, {"Range": "bytes=0-0"}, read_timeout=self.HEAD_REQUEST_TIMEOUT)
            except requests.RequestException as e:
                logger.warning("[Downloader %s] Could not refresh the download URL: %s", self.download_id, type(e).__name__)
                return
            try:
                self._raise_for_status(resp, final)
                if resp.status_code == 206:
                    cr = parse_content_range(resp.headers.get("Content-Range"))
                    if self.total_size and cr and cr[2] and cr[2] != self.total_size:
                        raise DownloadError("The remote file changed size during the download.")
                self.url = final
                logger.info("[Downloader %s] Refreshed download URL.", self.download_id)
            finally:
                resp.close()

    # ------------------------------------------------------------------ main
    def download(self) -> bool:
        """Runs the download. Returns True only when the verified file is in place."""
        self._start_time = time.monotonic()
        self._last_update_time = self._start_time
        success = False
        try:
            self.output_path.parent.mkdir(parents=True, exist_ok=True)
            saved = self._read_resume_state() if self.resume else None
            if saved is None:
                self._cleanup_temp()  # stale temp from an earlier, interrupted run of the same target
            self._resolve_and_probe()
            if saved is not None and not self._accept_resume_state(saved):
                self._cleanup_temp()

            use_multi = (self.supports_ranges and self.num_connections > 1
                         and self.total_size >= self.MIN_SIZE_FOR_MULTI)
            if self._resume_segments is not None:
                use_multi = self._resume_segments > 1
            if self.supports_ranges and self.total_size:
                segments = self._resume_segments or (max(1, min(self.num_connections,
                                                               math.ceil(self.total_size / self.MIN_SEGMENT_SIZE)))
                                                     if use_multi else 1)
                self._write_resume_state(segments, log=False)
            if use_multi:
                try:
                    self._download_multi()
                except _RangeNotHonored:
                    if self.is_cancelled:
                        raise _Stopped()
                    logger.warning("[Downloader %s] Server did not honour range requests; "
                                   "falling back to a single connection.", self.download_id)
                    self._cleanup_temp()
                    self._stop_event.clear()
                    if self.is_cancelled:  # cancel() sets this before the stop event
                        raise _Stopped()
                    self.supports_ranges = False
                    self._reset_progress(0)
                    self._download_single()
            else:
                if self.num_connections > 1:
                    why = ("server does not support ranges" if not self.supports_ranges else
                           "file size unknown" if not self.total_size else "small file")
                    logger.info("[Downloader %s] Using one connection (%s).", self.download_id, why)
                self._download_single()

            self._finalize()
            success = True
            return True
        except _Stopped:
            if not self.error and not self.is_cancelled:
                self.error = "Download stopped."
            return False
        except DownloadError as e:
            with self.lock:
                if self.error is None:
                    self.error = str(e)
                if self.last_error is None:
                    self.last_error = e
            logger.warning("[Downloader %s] Failed: %s", self.download_id, self.error)
            return False
        except Exception as e:
            logger.exception("[Downloader %s] Unexpected error", self.download_id)
            with self.lock:
                if self.error is None:
                    self.error = f"Unexpected download error: {type(e).__name__}: {e}"
            return False
        finally:
            if not success:
                self._stop()
            self._join_threads()
            if not success:
                if self.is_paused and self.supports_ranges and self.total_size:
                    self._write_resume_state()
                else:
                    self._cleanup_temp()
            else:
                self._remove_resume_state()
            self._speed = 0.0

    def _join_threads(self):
        for t in self.threads:
            if t.is_alive() and t is not threading.current_thread():
                t.join()

    # ------------------------------------------------------------------ pause / resume state
    def _write_resume_state(self, segments: Optional[int] = None, log: bool = True):
        if segments is None:
            segments = len(self._seg_done) if self.connection_type.startswith("Multi") else 1
        data = {"total_size": self.total_size, "segments": segments, "expected_sha256": self.expected_sha256}
        try:
            tmp = self.resume_file.with_name(self.resume_file.name + ".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, self.resume_file)
            if log:
                logger.info("[Downloader %s] Paused at %d of %d bytes.", self.download_id, self.downloaded, self.total_size)
        except OSError as e:
            logger.warning("[Downloader %s] Could not save the pause state (%s); the download will restart.",
                           self.download_id, e)
            self._cleanup_temp()

    def _read_resume_state(self) -> Optional[Dict[str, Any]]:
        try:
            data = json.loads(self.resume_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def _remove_resume_state(self):
        try:
            if self.resume_file.is_file():
                self.resume_file.unlink()
        except OSError:
            pass

    def _accept_resume_state(self, saved: Dict[str, Any]) -> bool:
        """After the probe: continue from the partial data when the remote file is the same size and ranges work."""
        try:
            total = int(saved.get("total_size") or 0)
            segments = int(saved.get("segments") or 1)
        except (TypeError, ValueError):
            return False
        if not (self.supports_ranges and total and total == self.total_size and 1 <= segments <= 64):
            logger.info("[Downloader %s] Can't resume (the file changed or ranges are off); starting over.",
                        self.download_id)
            return False
        if segments == 1:
            have = self.temp_file.stat().st_size if self.temp_file.is_file() else 0
            if have <= 0 or have > total:
                return False
            self._resumed_bytes = have
        else:
            if not self.parts_dir.is_dir():
                return False
            seg_size = math.ceil(total / segments)
            have = 0
            for i in range(segments):
                part = self.parts_dir / f"part_{i}"
                expected = max(0, min(total, i * seg_size + seg_size) - i * seg_size)
                have += min(expected, part.stat().st_size) if part.is_file() else 0
            self._resumed_bytes = have
        self._resume_segments = segments
        self._reset_progress(self._resumed_bytes)
        logger.info("[Downloader %s] Resuming at %d of %d bytes.", self.download_id, self._resumed_bytes, total)
        return True

    def _cleanup_temp(self):
        """Removes our temp artifacts. Never touches the final output file."""
        self._remove_resume_state()
        try:
            if self.temp_file.is_file():
                self.temp_file.unlink()
        except OSError as e:
            logger.warning("[Downloader %s] Could not remove %s: %s", self.download_id, self.temp_file, e)
        try:
            if self.parts_dir.is_dir():
                shutil.rmtree(self.parts_dir)
        except OSError as e:
            logger.warning("[Downloader %s] Could not remove %s: %s", self.download_id, self.parts_dir, e)

    def _finalize(self):
        """Exact size + SHA256 check, then atomically move the temp file into place."""
        if not self.temp_file.is_file():
            raise DownloadError("Downloaded data is missing (temp file not found).")
        actual = self.temp_file.stat().st_size
        if self.total_size and actual != self.total_size:
            raise DownloadError(f"Size mismatch: expected {self.total_size} bytes, got {actual}.")
        if actual == 0:
            raise DownloadError("The server returned an empty file.")
        if not self.total_size and self.size_hint and abs(actual - self.size_hint) > max(1024 * 1024, self.size_hint * 0.05):
            logger.warning("[Downloader %s] Size %d differs from the expected size %d.", self.download_id, actual, self.size_hint)
        if self.expected_sha256:
            if not self.sha256:
                self.sha256 = self._hash_file(self.temp_file)
            if self.sha256.lower() != self.expected_sha256:
                raise DownloadError(
                    f"SHA256 mismatch: expected {self.expected_sha256[:16]}..., got {self.sha256[:16]}... "
                    "The downloaded file was discarded.")
        self._check_stop()
        os.replace(self.temp_file, self.output_path)
        self._report(progress=100.0, speed=0.0)
        logger.info("[Downloader %s] Saved %s (%d bytes%s).", self.download_id, self.output_path.name, actual,
                    ", SHA256 verified" if self.expected_sha256 else "")

    def _hash_file(self, path: Path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
                self._check_stop()
                h.update(block)
        return h.hexdigest()

    # ------------------------------------------------------------------ single connection
    def _download_single(self):
        self.connection_type = "Single"
        self._report(connection_type=self.connection_type)
        hasher = hashlib.sha256()
        written = 0
        attempt = 0
        hash_later = False
        if self._resume_segments == 1 and self._resumed_bytes > 0 and self.temp_file.is_file():
            written = self._resumed_bytes   # continue the paused .part; _finalize hashes the whole file
            hash_later = True
        else:
            open(self.temp_file, "wb").close()

        while True:
            self._check_stop()
            attempt += 1
            extra = {}
            resume = written > 0 and self.supports_ranges and self.total_size > 0
            if resume:
                extra["Range"] = f"bytes={written}-"
            elif written > 0:  # cannot resume: start over
                written = 0
                hash_later = False
                hasher = hashlib.sha256()
                open(self.temp_file, "wb").close()
                self._reset_progress(0)
            url_used = self.url
            resp = None
            try:
                resp, final = self._open(url_used, extra)
                self._track(resp)
                self._raise_for_status(resp, final)
                if resume:
                    cr = parse_content_range(resp.headers.get("Content-Range")) if resp.status_code == 206 else None
                    if not cr or cr[0] != written:
                        # Server sent the whole file (or something else): restart from zero.
                        written = 0
                        hash_later = False
                        hasher = hashlib.sha256()
                        open(self.temp_file, "wb").close()
                        self._reset_progress(0)
                        if resp.status_code != 200:
                            raise DownloadError("Server sent an unexpected range while resuming.", retryable=True)
                elif not self.total_size and resp.status_code == 200:
                    try:
                        self.total_size = max(0, int(resp.headers.get("Content-Length", 0)))
                    except ValueError:
                        self.total_size = 0
                    if self.total_size:
                        self._report(total_size=self.total_size)

                with open(self.temp_file, "ab") as f:
                    for chunk in resp.iter_content(self.chunk_size):
                        self._check_stop()
                        if not chunk:
                            continue
                        if self.total_size and written + len(chunk) > self.total_size:
                            raise DownloadError(f"Server sent more data than expected ({self.total_size} bytes).")
                        f.write(chunk)
                        hasher.update(chunk)
                        written += len(chunk)
                        self._add_progress(len(chunk))
                if self.total_size and written < self.total_size:
                    raise DownloadError(f"Connection closed early ({written} of {self.total_size} bytes).", retryable=True)
                self.sha256 = None if hash_later else hasher.hexdigest()
                return
            except _Stopped:
                raise
            except DownloadError as e:
                if self.is_stopped:
                    raise _Stopped()
                if not e.retryable or attempt >= self.MAX_ATTEMPTS:
                    raise
                logger.warning("[Downloader %s] Attempt %d failed: %s", self.download_id, attempt, e)
                if e.refresh_url:
                    self._refresh_url(url_used)
                if not self._backoff(attempt, e.retry_after):
                    raise _Stopped()
            except (requests.RequestException, ConnectionError, TimeoutError) as e:
                if self.is_stopped:
                    raise _Stopped()
                if attempt >= self.MAX_ATTEMPTS:
                    raise DownloadError(f"Network error after {attempt} attempts: {type(e).__name__}: {e}")
                logger.warning("[Downloader %s] Attempt %d network error: %s", self.download_id, attempt, type(e).__name__)
                if not self._backoff(attempt):
                    raise _Stopped()
            except Exception:
                if self.is_stopped:
                    raise _Stopped()
                raise
            finally:
                if resp is not None:
                    self._untrack(resp)

    # ------------------------------------------------------------------ multi connection
    def _download_multi(self):
        n = self.num_connections
        n = max(1, min(n, math.ceil(self.total_size / self.MIN_SEGMENT_SIZE)))
        resuming = self._resume_segments is not None and self._resume_segments > 1
        if resuming:
            n = self._resume_segments
        self.connection_type = f"Multi ({n})"
        self._report(connection_type=self.connection_type)
        logger.info("[Downloader %s] Multi-connection download of %s (%.1f MB, %d connections).",
                    self.download_id, self.output_path.name, self.total_size / (1024 * 1024), n)

        self.parts_dir.mkdir(parents=True, exist_ok=True)
        seg_size = math.ceil(self.total_size / n)
        segments = []
        for i in range(n):
            start = i * seg_size
            end = min(self.total_size, start + seg_size) - 1
            if start > end:
                break
            segments.append((i, start, end))
        self._seg_done = [0] * len(segments)
        if resuming:
            for index, start, end in segments:
                part = self.parts_dir / f"part_{index}"
                if part.is_file():
                    self._seg_done[index] = min(end - start + 1, part.stat().st_size)
        self._range_not_honored = False

        self.threads = []
        try:
            for index, start, end in segments:
                t = threading.Thread(target=self._segment_worker, args=(index, start, end),
                                     name=f"civicomfy-{self.download_id}-seg{index}", daemon=True)
                self.threads.append(t)
                t.start()
        finally:
            self._join_threads()  # every thread is finished before we look at the parts

        if self._range_not_honored and not self.error:
            raise _RangeNotHonored()
        if self.error:
            raise DownloadError(self.error)
        self._check_stop()

        for index, start, end in segments:
            if self._seg_done[index] != end - start + 1:
                raise DownloadError(f"Segment {index} is incomplete ({self._seg_done[index]} of {end - start + 1} bytes).")
        self._merge(segments)

    def _segment_worker(self, index: int, start: int, end: int):
        part = self.parts_dir / f"part_{index}"
        expected = end - start + 1
        attempt = 0
        try:
            while True:
                if self.is_stopped:
                    return
                done = self._seg_done[index]
                if done >= expected:
                    return
                # Keep the file in step with the counter (resume point).
                if part.exists() and part.stat().st_size != done:
                    with open(part, "r+b") as f:
                        f.truncate(done)
                attempt += 1
                url_used = self.url
                resp = None
                try:
                    resp, final = self._open(url_used, {"Range": f"bytes={start + done}-{end}"})
                    self._track(resp)
                    self._raise_for_status(resp, final)
                    if resp.status_code != 206:
                        raise _RangeNotHonored()
                    cr = parse_content_range(resp.headers.get("Content-Range"))
                    if not cr or cr[0] != start + done or cr[1] != end:
                        raise _RangeNotHonored()
                    if cr[2] is not None and cr[2] != self.total_size:
                        raise DownloadError("The remote file changed size during the download.")
                    with open(part, "ab") as f:
                        for chunk in resp.iter_content(self.chunk_size):
                            if self.is_stopped:
                                return
                            if not chunk:
                                continue
                            remaining = expected - self._seg_done[index]
                            if len(chunk) > remaining:
                                chunk = chunk[:remaining]
                            f.write(chunk)
                            self._seg_done[index] += len(chunk)
                            self._add_progress(len(chunk))
                            if self._seg_done[index] >= expected:
                                break
                    if self._seg_done[index] < expected:
                        raise DownloadError(
                            f"connection closed early ({self._seg_done[index]} of {expected} bytes)", retryable=True)
                    return
                except _RangeNotHonored:
                    if not self.is_stopped:
                        with self.lock:
                            self._range_not_honored = True
                        self._stop()
                    return
                except DownloadError as e:
                    if self.is_stopped:
                        return
                    if not e.retryable or attempt >= self.MAX_ATTEMPTS:
                        self._fail(f"Segment {index} failed: {e}" if e.retryable else str(e), e)
                        return
                    logger.warning("[Downloader %s] Segment %d attempt %d failed: %s (resuming at %d/%d)",
                                   self.download_id, index, attempt, e, self._seg_done[index], expected)
                    if e.refresh_url:
                        try:
                            self._refresh_url(url_used)
                        except DownloadError as re_err:
                            if not re_err.retryable:
                                self._fail(str(re_err))
                                return
                    if not self._backoff(attempt, e.retry_after):
                        return
                except (requests.RequestException, ConnectionError, TimeoutError) as e:
                    if self.is_stopped:
                        return
                    if attempt >= self.MAX_ATTEMPTS:
                        self._fail(f"Segment {index} failed after {attempt} attempts: {type(e).__name__}: {e}")
                        return
                    logger.warning("[Downloader %s] Segment %d attempt %d network error: %s (resuming at %d/%d)",
                                   self.download_id, index, attempt, type(e).__name__, self._seg_done[index], expected)
                    if not self._backoff(attempt):
                        return
                finally:
                    if resp is not None:
                        self._untrack(resp)
        except _Stopped:
            return
        except Exception as e:
            if not self.is_stopped:
                logger.exception("[Downloader %s] Segment %d crashed", self.download_id, index)
                self._fail(f"Segment {index} error: {type(e).__name__}: {e}")

    def _merge(self, segments):
        """Concatenates the parts into the temp file, hashing the merged stream."""
        hasher = hashlib.sha256()
        with open(self.temp_file, "wb") as out:
            for index, _start, _end in segments:
                with open(self.parts_dir / f"part_{index}", "rb") as part:
                    for block in iter(lambda: part.read(4 * 1024 * 1024), b""):
                        self._check_stop()
                        out.write(block)
                        hasher.update(block)
        self.sha256 = hasher.hexdigest()
        shutil.rmtree(self.parts_dir, ignore_errors=True)
