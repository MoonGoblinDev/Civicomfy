# ================================================
# File: api/huggingface.py
# ================================================
"""Hugging Face client: model search, repo info, file listing and file info (size + sha256).

Everything here is synchronous (``requests``). Async routes call it through ``asyncio.to_thread``.

Facts this module relies on (checked live on 2026-12-04):

- ``GET /api/models`` searches model repos. Sorting: ``sort=downloads|likes|trendingScore|lastModified``
  with ``direction=-1``. ``filter=<tag>`` filters by tag; the ``library=`` parameter is silently
  ignored, so a library filter is sent as ``filter=<library>`` (library names are tags).
  ``expand[]=<field>`` picks the fields returned. Pagination is cursor based (``Link: <...>; rel="next"``);
  the ``skip`` parameter is deprecated (errors past ~2000 results), so page N is reached by following
  the cursors. Cursors are cached per query so paging forward costs one request per page.
- ``GET /api/models/{repo}/tree/{rev}[/{path}]?recursive=true`` lists files (``lfs.oid`` = sha256
  for LFS files). With ``expand=true`` HF returns only 50 entries per page and adds last-commit /
  security info we don't need; without it a page holds ~1000 entries and still has ``lfs``. Both
  paginate with the Link header.
- ``HEAD /{repo}/resolve/{rev}/{path}`` answers 302 (LFS/xet: to ``*.cdn.hf.co`` / ``cas-bridge.xethub.hf.co``)
  or 307 (small files: to ``/api/resolve-cache/...`` on huggingface.co) with ``x-linked-size`` and
  ``x-linked-etag`` (the sha256 for LFS files, the git blob sha1 otherwise) and ``x-repo-commit``.
- Renamed repos (e.g. Comfy-Org/Wan_2.2_ComfyUI_Repackaged -> Comfy-Org/Wan-2.2) answer every URL with
  a 307 to the same URL under the new name (relative ``Location``).
- Errors: ``X-Error-Code`` / ``X-Error-Message`` headers. Gated repo without token: 401 + GatedRepo.
  With a token whose owner did not accept the license: 403 + GatedRepo. Missing / private repo
  without (or with an invalid) token: 401 "Invalid username or password." (no error code). Missing
  file: 404 EntryNotFound. Missing revision: 404 RevisionNotFound. An invalid token is treated as
  anonymous. Rate limits: 429 + Retry-After.

The token is sent ONLY to huggingface.co / www.huggingface.co / hf.co (``is_hf_host``), never to the
CDN hosts the resolve endpoint redirects to, and never logged.
"""
import logging
import math
import re
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urljoin, urlsplit

import requests

try:
    from .civitai import USER_AGENT
except Exception:  # pragma: no cover - civitai.py always exists in the plugin
    USER_AGENT = "Civicomfy"

log = logging.getLogger("civicomfy")

# ---------------------------------------------------------------------------
# Hosts
# ---------------------------------------------------------------------------
HF_HOST = "huggingface.co"
HF_HOSTS = ("huggingface.co", "www.huggingface.co", "hf.co")
# Base URL for API and resolve URLs. Not configurable at runtime (the token may only go to
# huggingface.co); tests replace it together with _TEST_EXTRA_HF_HOSTS.
HF_ENDPOINT = "https://huggingface.co"

# TEST HOOK ONLY: extra host names (no port) that is_hf_host() accepts, so the test suite can
# stand a local server in for huggingface.co. Always empty in production; nothing in the plugin
# writes to it.
_TEST_EXTRA_HF_HOSTS: set = set()

REQUEST_TIMEOUT = (10, 30)  # (connect, read) seconds
MAX_REDIRECTS = 5
SEARCH_MAX_LIMIT = 100
SEARCH_MAX_PAGE = 100
LIST_MAX_PAGES = 50          # tree pages (~1000 entries each) before we stop
LIST_MAX_FILES = 20000
README_MAX_BYTES = 256 * 1024

SORT_MAP = {
    "downloads": "downloads",
    "likes": "likes",
    "trending": "trendingScore",
    "updated": "lastModified",
}
DEFAULT_SORT = "downloads"

SEARCH_EXPAND = ("downloads", "likes", "lastModified", "gated", "private", "pipeline_tag",
                 "library_name", "tags")
REPO_EXPAND = ("author", "downloads", "likes", "lastModified", "gated", "private", "pipeline_tag",
               "library_name", "tags", "cardData", "sha", "disabled")

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,95}$")
_REVISION_RE = re.compile(r"^[A-Za-z0-9._\-/]{1,200}$")
_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9._\-:]{0,63}$")
# First URL path segments that are site pages, not "owner/repo".
_RESERVED_FIRST_SEGMENTS = frozenset({
    "datasets", "spaces", "docs", "blog", "papers", "collections", "organizations", "settings",
    "login", "join", "pricing", "posts", "learn", "tasks", "new", "new-space", "new-dataset",
    "notifications", "search", "chat", "inference-endpoints", "enterprise", "storage", "buckets",
    "hub", "kernels", "changelog", "join-the-community", "terms-of-service", "privacy", "oauth",
    "huggingface-cli", "welcome", "edit", "billing", "jobs", "mcp",
})


def _extract_host(url_or_host: str) -> str:
    value = (url_or_host or "").strip().lower()
    if not value:
        return ""
    if "://" in value:
        host = urlsplit(value).hostname or ""
    else:
        host = value.split("/", 1)[0].split("?", 1)[0]
        if "@" in host:
            host = host.rsplit("@", 1)[1]
        if host.startswith("["):
            host = host.split("]", 1)[0] + "]"
        else:
            host = host.split(":", 1)[0]
    return host.rstrip(".")


def is_hf_host(url_or_host: str) -> bool:
    """True only for huggingface.co, www.huggingface.co and hf.co.

    False for every CDN / storage host (cdn-lfs*.hf.co, *.cdn.hf.co, *.xethub.hf.co,
    cas-bridge.*, ...), so the token never leaves huggingface.co.
    """
    try:
        host = _extract_host(url_or_host)
    except Exception:
        return False
    if not host:
        return False
    return host in HF_HOSTS or (bool(_TEST_EXTRA_HF_HOSTS) and host in _TEST_EXTRA_HF_HOSTS)


# ---------------------------------------------------------------------------
# Input validation / parsing
# ---------------------------------------------------------------------------
def is_valid_repo_id(repo: Any) -> bool:
    """'owner/name' with HF's allowed characters (letters, digits, '-', '_', '.')."""
    if not isinstance(repo, str) or repo.count("/") != 1:
        return False
    owner, name = repo.split("/")
    return all(_NAME_RE.match(p) and ".." not in p and not p.endswith(".") for p in (owner, name))


def is_valid_revision(revision: Any) -> bool:
    if not isinstance(revision, str) or not _REVISION_RE.match(revision):
        return False
    return not any(seg in ("", ".", "..") for seg in revision.split("/"))


def clean_repo_path(path: Any) -> Optional[str]:
    """Normalizes a path inside a repo ('a/b/c.safetensors'). None when empty or unsafe
    ('..' segments, control characters, backslashes, absolute paths)."""
    if not isinstance(path, str):
        return None
    p = path.strip().strip("/")
    if not p or len(p) > 1000 or "\\" in p or any(ord(c) < 32 for c in p):
        return None
    segs = [s for s in p.split("/") if s != ""]
    if not segs or any(s in (".", "..") for s in segs):
        return None
    return "/".join(segs)


def _clean_tag(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    v = value.strip().lower()
    if v in ("", "any", "all", "none"):
        return None
    return v if _TAG_RE.match(v) else None


def _looks_like_file(path: Optional[str]) -> bool:
    if not path:
        return False
    last = path.rsplit("/", 1)[-1]
    return bool(re.search(r"\.[A-Za-z0-9]{1,12}$", last))


def _consume_revision(segs: List[str]) -> Tuple[Optional[str], List[str]]:
    """Revision at the start of segs (handles unencoded 'refs/pr/N' and 'refs/convert/x')."""
    if not segs:
        return None, []
    if segs[0] == "refs" and len(segs) >= 3 and segs[1] in ("pr", "convert"):
        return "/".join(segs[:3]), segs[3:]
    return segs[0], segs[1:]


def parse_hf_url(text: Any) -> Optional[Dict[str, Any]]:
    """Parses a Hugging Face model link or shorthand.

    Accepts https://huggingface.co/{owner}/{repo}[/resolve|blob|raw|tree/{rev}[/{path}]][?download=true]
    (also www.huggingface.co, hf.co short links, scheme-less 'huggingface.co/...', URL-encoded paths,
    '/api/models/{owner}/{repo}'), 'owner/repo' and 'owner/repo/path/in/repo.safetensors' (revision main).
    Old repo names are returned as given; the client calls follow HF's 307 to the new name.

    Returns {"repo", "revision", "path", "kind": "file"|"folder"|"repo"} or None (datasets, spaces,
    site pages, anything else).
    """
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw or len(raw) > 2048 or any(c.isspace() for c in raw):
        return None

    lower = raw.lower()
    is_url = "://" in raw
    if not is_url:
        first = lower.split("/", 1)[0]
        if first in HF_HOSTS:
            raw = "https://" + raw
            is_url = True

    if is_url:
        try:
            parts = urlsplit(raw)
        except ValueError:
            return None
        if parts.scheme.lower() not in ("http", "https") or not is_hf_host(parts.hostname or ""):
            return None
        # Split before unquoting so an encoded '/' inside a revision (refs%2Fpr%2F1) survives.
        segs = [unquote(s) for s in parts.path.split("/") if s]
        if len(segs) >= 2 and segs[0] == "api" and segs[1] == "models":
            segs = segs[2:]
        elif segs and segs[0] == "models":  # tolerate a /models/ prefix
            segs = segs[1:]
    else:
        if raw.startswith("/") or "?" in raw or "#" in raw:
            return None
        segs = [s for s in raw.split("/") if s]
        # 'civitai.com/models/1' and other scheme-less links: HF user names have no dots.
        if segs and "." in segs[0]:
            return None

    if len(segs) < 2 or segs[0].lower() in _RESERVED_FIRST_SEGMENTS:
        return None
    repo = f"{segs[0]}/{segs[1]}"
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not is_valid_repo_id(repo):
        return None
    rest = segs[2:]

    revision = "main"
    path: Optional[str] = None
    kind = "repo"
    if is_url and rest:
        action = rest[0]
        if action in ("resolve", "blob", "raw", "tree"):
            rev, tail = _consume_revision(rest[1:])
            if rev:
                revision = rev
                if not is_valid_revision(revision):
                    return None
            if tail:
                path = clean_repo_path("/".join(tail))
                if path is None:
                    return None
            if path:
                kind = "folder" if action == "tree" else "file"
        elif action == "revision":  # /api/models/{repo}/revision/{rev}
            rev, _tail = _consume_revision(rest[1:])
            if rev and is_valid_revision(rev):
                revision = rev
        # Anything else (commit/, discussions/, README...) -> the repo itself.
    elif rest:
        path = clean_repo_path("/".join(rest))
        if path is None:
            return None
        kind = "file" if _looks_like_file(path) else "folder"
    return {"repo": repo, "revision": revision, "path": path, "kind": kind}


def hf_resolve_url(repo: str, revision: str, path: str) -> str:
    """https://huggingface.co/{repo}/resolve/{rev}/{quoted path} (the stable download URL)."""
    rev = quote(revision or "main", safe="")
    return f"{HF_ENDPOINT}/{repo}/resolve/{rev}/{quote(path, safe='/')}"


def hf_repo_url(repo: str, revision: Optional[str] = None, path: Optional[str] = None) -> str:
    """Web page of a repo (or a folder in it)."""
    if path or (revision and revision != "main"):
        url = f"{HF_ENDPOINT}/{repo}/tree/{quote(revision or 'main', safe='')}"
        return url + (f"/{quote(path, safe='/')}" if path else "")
    return f"{HF_ENDPOINT}/{repo}"


def _repo_from_url(url: str) -> Optional[str]:
    """owner/repo out of a huggingface.co URL path (resolve URLs, /api/models/... URLs)."""
    try:
        parsed = parse_hf_url(url)
    except Exception:
        parsed = None
    return parsed["repo"] if parsed else None


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
class HFError(Exception):
    """A Hugging Face failure: ``status`` is the HTTP status to return, ``message`` is short and
    friendly, ``details`` repeats it with what HF said, ``retry_after`` is set for 429,
    ``code`` is HF's X-Error-Code (GatedRepo, EntryNotFound, ...) when there was one."""

    def __init__(self, status: int, message: str, details: Any = None,
                 retry_after: Optional[int] = None, code: Optional[str] = None):
        super().__init__(message)
        self.status = int(status)
        self.message = message
        self.details = details if details is not None else message
        self.retry_after = retry_after
        self.code = code

    def __str__(self):
        return self.message


def _parse_retry_after(value: Optional[str]) -> Optional[int]:
    if not value:
        return None
    try:
        return max(0, int(math.ceil(float(value))))
    except (TypeError, ValueError):
        pass
    try:
        from email.utils import parsedate_to_datetime
        return max(0, int(parsedate_to_datetime(value).timestamp() - time.time()))
    except Exception:
        return None


def classify_hf_error(status: int, error_code: Optional[str] = None, hf_message: str = "",
                      repo: Optional[str] = None, revision: Optional[str] = None,
                      path: Optional[str] = None, has_token: bool = False,
                      retry_after: Optional[int] = None) -> HFError:
    """Maps a Hugging Face error response to an HFError with a message a user can act on.
    Shared by the API client and the downloader."""
    code = (error_code or "").strip()
    said = (hf_message or "").strip()[:300]
    lower = said.lower()
    what = repo or "this repo"
    page = f"https://huggingface.co/{repo}" if repo else "the repo page on huggingface.co"

    def err(st, msg):
        details = f"{msg} Hugging Face said: {said}" if said and said not in msg else msg
        return HFError(st, msg, details, retry_after=retry_after if st == 429 else None, code=code or None)

    if status == 401:
        if code == "GatedRepo" or "restricted" in lower or "gated" in lower:
            if has_token:
                return err(401, f"{what} is gated and your Hugging Face token was not accepted (invalid or "
                                "expired). Update the token in settings.")
            return err(401, "This repo is gated or private: add a Hugging Face token in settings "
                            f"(and accept the license at {page}).")
        if has_token:
            return err(401, f"{what} was not found on Hugging Face, or your token has no access to it "
                            "(private repo, invalid or expired token).")
        return err(401, f"{what} was not found on Hugging Face, or it is private/gated: "
                        "check the name, or add a Hugging Face token in settings.")
    if status == 403:
        if code == "GatedRepo" or "authorized list" in lower or "ask for access" in lower or "awaiting" in lower:
            if "awaiting" in lower or "pending" in lower:
                return err(403, f"Your access request for {what} is still awaiting review by its authors.")
            return err(403, f"Accept the license at {page} first (with the account that owns your token).")
        if "fine-grained" in lower or "permission" in lower or "scope" in lower:
            return err(403, "Your Hugging Face token lacks the needed permission. Use a 'Read' token, or allow "
                            "'Read access to contents of all public gated repos you can access' on a "
                            "fine-grained token.")
        if code == "DisabledRepo" or "disabled" in lower:
            return err(403, f"{what} has been disabled on Hugging Face.")
        return err(403, f"Hugging Face denied access to {what} (403).")
    if status == 404:
        if code == "EntryNotFound":
            return err(404, f"File '{path}' was not found in {what}." if path else f"File not found in {what}.")
        if code == "RevisionNotFound":
            return err(404, f"Revision '{revision}' was not found in {what}." if revision
                       else f"Revision not found in {what}.")
        if code == "RepoNotFound":
            return err(404, f"{what} was not found on Hugging Face.")
        return err(404, "Not found on Hugging Face (404).")
    if status == 429:
        wait = f" Try again in {retry_after} s." if retry_after else " Try again in a moment."
        return err(429, "Rate limited by Hugging Face." + wait)
    if status >= 500:
        return err(502, f"Hugging Face had a server error ({status}). Try again later.")
    if status == 400:
        return err(400, "Hugging Face rejected the request (400).")
    return err(status, f"Hugging Face error {status}.")


def _hf_response_message(resp: requests.Response) -> str:
    header = resp.headers.get("X-Error-Message")
    if header:
        return header
    try:
        text = resp.text[:2000]
    except Exception:
        return ""
    try:
        data = resp.json()
        if isinstance(data, dict) and isinstance(data.get("error"), str):
            return data["error"]
    except ValueError:
        pass
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()[:300]


# ---------------------------------------------------------------------------
# Search cursor cache (page N = follow N-1 "next" links; cache them)
# ---------------------------------------------------------------------------
_CURSOR_TTL = 600.0
_CURSOR_MAX_KEYS = 64
_cursor_lock = threading.Lock()
_cursor_cache: "OrderedDict[Tuple, Dict[str, Any]]" = OrderedDict()


def _cursor_get(key: Tuple) -> Dict[int, str]:
    with _cursor_lock:
        entry = _cursor_cache.get(key)
        if not entry or time.monotonic() - entry["t"] > _CURSOR_TTL:
            _cursor_cache.pop(key, None)
            return {}
        _cursor_cache.move_to_end(key)
        return dict(entry["pages"])


def _cursor_put(key: Tuple, page: int, url: Optional[str]):
    with _cursor_lock:
        entry = _cursor_cache.get(key)
        if not entry or time.monotonic() - entry["t"] > _CURSOR_TTL:
            entry = {"t": time.monotonic(), "pages": {}}
            _cursor_cache[key] = entry
        entry["pages"][page] = url  # None = no such page
        _cursor_cache.move_to_end(key)
        while len(_cursor_cache) > _CURSOR_MAX_KEYS:
            _cursor_cache.popitem(last=False)


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------
_session = requests.Session()
_session.headers.update({"User-Agent": USER_AGENT})


def get_session() -> requests.Session:
    return _session


def _normalize_sha(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    v = value.strip()
    if v.startswith("W/"):
        v = v[2:]
    v = v.strip('"').strip().lower()
    return v if _SHA256_RE.match(v) else None


class HuggingFaceAPI:
    """Synchronous Hugging Face Hub client. ``token`` is sent only to is_hf_host() URLs."""

    def __init__(self, token: Optional[str] = None, session: Optional[requests.Session] = None,
                 timeout=REQUEST_TIMEOUT):
        self.token = token.strip() if isinstance(token, str) and token.strip() else None
        self.session = session or _session
        self.timeout = timeout

    # ------------------------------------------------------------------ HTTP
    def _headers(self, url: str, accept_json: bool = True) -> Dict[str, str]:
        headers = {"Accept": "application/json"} if accept_json else {}
        if self.token and is_hf_host(url):
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _request(self, method: str, url: str, params=None, accept_json: bool = True,
                 follow_redirects: bool = True, stream: bool = False) -> Tuple[requests.Response, str, List[requests.Response]]:
        """Request following redirects by hand: only to huggingface.co hosts, Authorization
        re-decided per hop. Returns (final response, final url, redirect responses)."""
        current = url
        hops: List[requests.Response] = []
        for _ in range(MAX_REDIRECTS + 1):
            try:
                resp = self.session.request(method, current, params=params, headers=self._headers(current, accept_json),
                                             allow_redirects=False, timeout=self.timeout, stream=stream)
            except requests.RequestException as e:
                raise HFError(502, "Could not reach Hugging Face. Check your internet connection and try again.",
                              f"{type(e).__name__}: {e}")
            params = None  # the Location already carries the query
            location = resp.headers.get("Location")
            if follow_redirects and resp.status_code in (301, 302, 303, 307, 308) and location:
                nxt = urljoin(current, location)
                if is_hf_host(nxt) and nxt.lower().startswith(("http://", "https://")):
                    hops.append(resp)
                    resp.close()
                    current = nxt
                    continue
            return resp, current, hops
        raise HFError(502, "Too many redirects from Hugging Face.")

    def _raise_for(self, resp: requests.Response, repo: Optional[str] = None, revision: Optional[str] = None,
                   path: Optional[str] = None):
        if resp.status_code < 400:
            return
        raise classify_hf_error(resp.status_code, resp.headers.get("X-Error-Code"), _hf_response_message(resp),
                                repo=repo, revision=revision, path=path, has_token=bool(self.token),
                                retry_after=_parse_retry_after(resp.headers.get("Retry-After")))

    def _get_json(self, url: str, params=None, repo=None, revision=None, path=None):
        resp, final, _hops = self._request("GET", url, params=params)
        try:
            self._raise_for(resp, repo, revision, path)
            if resp.status_code >= 300:
                raise HFError(502, "Unexpected redirect from Hugging Face.")
            try:
                data = resp.json()
            except ValueError:
                raise HFError(502, "Hugging Face returned an invalid response.")
            return data, resp
        finally:
            resp.close()

    # ------------------------------------------------------------------ search
    def search_models(self, query: str = "", sort: str = DEFAULT_SORT, limit: int = 20, page: int = 1,
                      pipeline_tag: Optional[str] = None, library: Optional[str] = None) -> Dict[str, Any]:
        """Model search. Returns {"items": [...], "metadata": {"currentPage", "pageSize", "hasMore"}}."""
        query = (query or "").strip()[:200] if isinstance(query, str) else ""
        sort_field = SORT_MAP.get(sort, SORT_MAP[DEFAULT_SORT])
        try:
            limit = max(1, min(SEARCH_MAX_LIMIT, int(limit)))
        except (TypeError, ValueError):
            limit = 20
        try:
            page = max(1, min(SEARCH_MAX_PAGE, int(page)))
        except (TypeError, ValueError):
            page = 1
        pipeline_tag = _clean_tag(pipeline_tag)
        library = _clean_tag(library)

        params: List[Tuple[str, str]] = []
        if query:
            params.append(("search", query))
        params += [("sort", sort_field), ("direction", "-1"), ("limit", str(limit))]
        if pipeline_tag:
            params.append(("pipeline_tag", pipeline_tag))
        if library:
            params.append(("filter", library))  # 'library=' is ignored by the API
        params += [("expand[]", f) for f in SEARCH_EXPAND]

        key = (tuple(params), bool(self.token))
        known = _cursor_get(key)
        # Start from the closest page whose URL we know (page 1 is the plain query).
        start_page, start_url = 1, None
        for p in sorted(known):
            if p <= page and known[p]:
                start_page, start_url = p, known[p]
        if page > 1 and known.get(page, "") is None:
            return self._empty_page(page, limit)

        current_page = start_page
        url = start_url
        while True:
            if url is None:
                data, resp = self._get_json(f"{HF_ENDPOINT}/api/models", params=params)
            else:
                data, resp = self._get_json(url)
            next_link = (resp.links or {}).get("next", {}).get("url")
            if next_link and not is_hf_host(next_link):
                next_link = None
            _cursor_put(key, current_page + 1, next_link)
            if current_page >= page:
                break
            if not next_link:
                return self._empty_page(page, limit)
            current_page += 1
            url = next_link

        items = [self._search_item(m) for m in (data if isinstance(data, list) else []) if isinstance(m, dict)]
        items = [i for i in items if i]
        return {"items": items, "metadata": {"currentPage": page, "pageSize": limit,
                                             "hasMore": bool(next_link) and len(items) > 0}}

    @staticmethod
    def _empty_page(page: int, limit: int) -> Dict[str, Any]:
        return {"items": [], "metadata": {"currentPage": page, "pageSize": limit, "hasMore": False}}

    @staticmethod
    def _search_item(m: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        repo = m.get("id") or m.get("modelId")
        if not isinstance(repo, str) or "/" not in repo:
            return None
        tags = m.get("tags") if isinstance(m.get("tags"), list) else []
        return {
            "repo": repo,
            "author": m.get("author") or repo.split("/", 1)[0],
            "downloads": m.get("downloads") if isinstance(m.get("downloads"), int) else 0,
            "likes": m.get("likes") if isinstance(m.get("likes"), int) else 0,
            "last_modified": m.get("lastModified"),
            "pipeline_tag": m.get("pipeline_tag"),
            "library": m.get("library_name"),
            "tags": [t for t in tags if isinstance(t, str)][:40],
            "gated": m.get("gated") or False,      # False | "auto" | "manual"
            "private": bool(m.get("private")),
            "url": f"https://huggingface.co/{repo}",
        }

    # ------------------------------------------------------------------ repo
    def get_repo(self, repo: str, revision: str = "main") -> Dict[str, Any]:
        """Repo summary. Follows renames: ``repo`` in the result is the CURRENT name."""
        self._check_repo(repo, revision)
        url = f"{HF_ENDPOINT}/api/models/{repo}/revision/{quote(revision, safe='')}"
        data, _resp = self._get_json(url, params=[("expand[]", f) for f in REPO_EXPAND],
                                     repo=repo, revision=revision)
        if not isinstance(data, dict):
            raise HFError(502, "Hugging Face returned an invalid response for the repo.")
        current = data.get("id") if isinstance(data.get("id"), str) and is_valid_repo_id(data.get("id")) else repo
        card = data.get("cardData") if isinstance(data.get("cardData"), dict) else {}
        tags = data.get("tags") if isinstance(data.get("tags"), list) else []
        base_model = card.get("base_model")
        return {
            "id": current,
            "repo": current,
            "requested_repo": repo,
            "revision": revision,
            "sha": data.get("sha"),
            "author": data.get("author") or current.split("/", 1)[0],
            "gated": data.get("gated") or False,
            "private": bool(data.get("private")),
            "disabled": bool(data.get("disabled")),
            "downloads": data.get("downloads") if isinstance(data.get("downloads"), int) else 0,
            "likes": data.get("likes") if isinstance(data.get("likes"), int) else 0,
            "lastModified": data.get("lastModified"),
            "pipeline_tag": data.get("pipeline_tag"),
            "library": data.get("library_name"),
            "tags": [t for t in tags if isinstance(t, str)][:60],
            "card": {
                "license": card.get("license"),
                "license_name": card.get("license_name"),
                "license_link": card.get("license_link"),
                "base_model": base_model if isinstance(base_model, (str, list)) else None,
            },
            "url": f"https://huggingface.co/{current}",
        }

    @staticmethod
    def _check_repo(repo: str, revision: str = "main", path: Optional[str] = None):
        if not is_valid_repo_id(repo):
            raise HFError(400, "Invalid Hugging Face repo id (expected 'owner/name').")
        if not is_valid_revision(revision):
            raise HFError(400, "Invalid revision.")
        if path is not None and clean_repo_path(path) != path:
            raise HFError(400, "Invalid file path.")

    def get_readme(self, repo: str, revision: str = "main") -> Tuple[str, bool]:
        """Read a bounded model card from the same repo and revision as the file browser."""
        self._check_repo(repo, revision)
        url = f"{HF_ENDPOINT}/{repo}/raw/{quote(revision, safe='')}/README.md"
        resp, _final, _hops = self._request("GET", url, accept_json=False, stream=True)
        try:
            if resp.status_code == 404:
                return "", False
            self._raise_for(resp, repo, revision, "README.md")
            if resp.status_code >= 300:
                raise HFError(502, "Unexpected redirect from Hugging Face.")
            content = bytearray()
            for chunk in resp.iter_content(chunk_size=8192):
                content.extend(chunk)
                if len(content) > README_MAX_BYTES:
                    return content[:README_MAX_BYTES].decode("utf-8-sig", errors="replace"), True
            return content.decode("utf-8-sig", errors="replace"), False
        except requests.RequestException as e:
            raise HFError(502, "Could not read the Hugging Face model card.") from e
        finally:
            resp.close()

    def list_files(self, repo: str, revision: str = "main", path_prefix: Optional[str] = None,
                   max_files: int = LIST_MAX_FILES) -> List[Dict[str, Any]]:
        """Every file under path_prefix (recursive): [{"path","size","sha256","is_lfs"}], sorted by path.
        sha256 is the LFS oid (None for non-LFS files)."""
        prefix = clean_repo_path(path_prefix) if path_prefix else None
        if path_prefix and not prefix:
            raise HFError(400, "Invalid folder path.")
        self._check_repo(repo, revision)
        url = f"{HF_ENDPOINT}/api/models/{repo}/tree/{quote(revision, safe='')}"
        if prefix:
            url += "/" + quote(prefix, safe="/")
        params: Optional[List[Tuple[str, str]]] = [("recursive", "true")]
        files: List[Dict[str, Any]] = []
        for _ in range(LIST_MAX_PAGES):
            data, resp = self._get_json(url, params=params, repo=repo, revision=revision, path=prefix)
            params = None
            for entry in data if isinstance(data, list) else []:
                if not isinstance(entry, dict) or entry.get("type") != "file" or not isinstance(entry.get("path"), str):
                    continue
                lfs = entry.get("lfs") if isinstance(entry.get("lfs"), dict) else None
                size = (lfs or {}).get("size", entry.get("size"))
                files.append({
                    "path": entry["path"],
                    "size": int(size) if isinstance(size, (int, float)) and size >= 0 else None,
                    "sha256": _normalize_sha((lfs or {}).get("oid")),
                    "is_lfs": lfs is not None,
                })
                if len(files) >= max_files:
                    break
            next_link = (resp.links or {}).get("next", {}).get("url")
            if len(files) >= max_files or not next_link or not is_hf_host(next_link):
                if next_link and len(files) >= max_files:
                    log.info("Hugging Face listing of %s stopped at %d files.", repo, len(files))
                break
            url = next_link
        files.sort(key=lambda f: f["path"].lower())
        return files

    # ------------------------------------------------------------------ file
    def file_info(self, repo: str, revision: str, path: str) -> Dict[str, Any]:
        """Size and sha256 of one file via HEAD on its resolve URL (no redirect to the CDN is followed).
        Follows repo renames: ``repo`` / ``url`` in the result use the CURRENT name."""
        revision = revision or "main"
        path = clean_repo_path(path) or ""
        self._check_repo(repo, revision, path)
        if not path:
            raise HFError(400, "Missing file path.")
        current_repo = repo
        url = hf_resolve_url(repo, revision, path)
        for _ in range(MAX_REDIRECTS + 1):
            resp, _final, _hops = self._request("HEAD", url, accept_json=False, follow_redirects=False)
            try:
                self._raise_for(resp, current_repo, revision, path)
                h = resp.headers
                linked_size = h.get("X-Linked-Size")
                linked_etag = h.get("X-Linked-ETag")
                if resp.status_code in (301, 302, 303, 307, 308) and not (linked_size or linked_etag):
                    nxt = urljoin(url, h.get("Location") or "")
                    if not h.get("Location") or not is_hf_host(nxt):
                        break  # unexpected; report what we know
                    new_repo = _repo_from_url(nxt)
                    if new_repo and new_repo != current_repo:
                        log.info("Hugging Face repo %s is now %s.", current_repo, new_repo)
                        current_repo = new_repo
                    url = nxt
                    continue
                size = linked_size
                etag = linked_etag
                if resp.status_code < 300:
                    size = size or h.get("Content-Length")
                    etag = etag or h.get("ETag")
                try:
                    size_val = int(size) if size is not None else None
                except (TypeError, ValueError):
                    size_val = None
                return {
                    "repo": current_repo,
                    "revision": revision,
                    "path": path,
                    "filename": path.rsplit("/", 1)[-1],
                    "size": size_val,
                    "sha256": _normalize_sha(etag),
                    "url": hf_resolve_url(current_repo, revision, path),
                    "commit": h.get("X-Repo-Commit"),
                }
            finally:
                resp.close()
        return {"repo": current_repo, "revision": revision, "path": path, "filename": path.rsplit("/", 1)[-1],
                "size": None, "sha256": None, "url": hf_resolve_url(current_repo, revision, path), "commit": None}
