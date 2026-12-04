# ================================================
# File: api/civitai.py
# ================================================
"""Civitai client: REST v1 (models, versions, enums) and the Meilisearch proxy used for search.

Everything in here is synchronous (``requests``). Async routes must call it through
``asyncio.to_thread`` so the ComfyUI event loop never blocks on the network.
"""
import json
import logging
import math
import os
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlparse

import requests

log = logging.getLogger("civicomfy")

# ---------------------------------------------------------------------------
# Hosts
# ---------------------------------------------------------------------------
# Hosts we accept in URLs and may send the API key to.
CIVITAI_HOSTS = ("civitai.red", "civitai.com", "civitai.green")
DEFAULT_CIVITAI_HOST = "civitai.red"
# Hosts a user may pick for API calls / links (civitai.green just redirects to civitai.com).
SELECTABLE_CIVITAI_HOSTS = ("civitai.red", "civitai.com")
_HOST_ALIASES = {"civitai.green": "civitai.com"}
# Only these subdomains count as "Civitai" for key sending. Anything else under the
# domains (image.civitai.com, blobs-b2.civitai.com, ...) is a CDN and must not get the key.
_CIVITAI_SUBDOMAINS = ("", "www.")


def _extract_host(url_or_host: str) -> str:
    value = (url_or_host or "").strip().lower()
    if not value:
        return ""
    if "://" in value:
        host = urlparse(value).hostname or ""
    else:
        host = value.split("/", 1)[0].split("?", 1)[0]
        if "@" in host:
            host = host.rsplit("@", 1)[1]
        host = host.split(":", 1)[0]
    return host.rstrip(".")


def is_civitai_host(url_or_host: str) -> bool:
    """True for civitai.red / civitai.com / civitai.green (and their www. form).

    False for CDN / storage hosts (image.civitai.com, *.r2.cloudflarestorage.com, ...),
    so the API key is never sent there.
    """
    try:
        host = _extract_host(url_or_host)
    except Exception:
        return False
    if not host:
        return False
    return any(host == f"{sub}{base}" for base in CIVITAI_HOSTS for sub in _CIVITAI_SUBDOMAINS)


def normalize_civitai_host(value: Optional[str]) -> Optional[str]:
    """Return a selectable host ("civitai.red" / "civitai.com") for a host or URL, or None."""
    if not value or not isinstance(value, str):
        return None
    host = _extract_host(value)
    if host.startswith("www."):
        host = host[4:]
    host = _HOST_ALIASES.get(host, host)
    return host if host in SELECTABLE_CIVITAI_HOSTS else None


# ---------------------------------------------------------------------------
# HTTP session
# ---------------------------------------------------------------------------
def _read_plugin_version() -> str:
    try:
        root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
        with open(os.path.join(root, "pyproject.toml"), "r", encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r'^\s*version\s*=\s*"([^"]+)"', line)
                if m:
                    return m.group(1)
    except Exception:
        pass
    return ""


PLUGIN_VERSION = _read_plugin_version()
USER_AGENT = f"Civicomfy/{PLUGIN_VERSION}" if PLUGIN_VERSION else "Civicomfy"
REQUEST_TIMEOUT = (10, 30)  # (connect, read) seconds
SEARCH_TIMEOUT = (10, 25)

_session = requests.Session()
_session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})


def get_session() -> requests.Session:
    """Shared requests.Session (connection pooling, User-Agent set)."""
    return _session


def _parse_retry_after(value: Optional[str]) -> Optional[int]:
    if not value:
        return None
    try:
        return max(0, int(math.ceil(float(value))))
    except (TypeError, ValueError):
        pass
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(value)
        return max(0, int(dt.timestamp() - time.time()))
    except Exception:
        return None


def _error_details(response: requests.Response) -> Any:
    """Best-effort human readable error text from a Civitai / Meili error response."""
    try:
        body = response.json()
    except ValueError:
        text = (response.text or "").strip()
        return text[:300] if text else None
    if isinstance(body, dict):
        for key in ("message", "error", "detail"):
            val = body.get(key)
            if isinstance(val, str) and val.strip():
                # Civitai often sends {"error": "Unauthorized", "message": "<the useful part>"}
                return val.strip()
    return body


def _error_dict(status: Optional[int], error: str, details: Any = None,
                retry_after: Optional[int] = None) -> Dict[str, Any]:
    result: Dict[str, Any] = {"error": error, "details": details, "status_code": status}
    if retry_after is not None:
        result["retry_after"] = retry_after
    return result


# ---------------------------------------------------------------------------
# Model types / base models
# ---------------------------------------------------------------------------
# ModelType from GET /api/v1/enums (2026-12-04).
FALLBACK_MODEL_TYPES = [
    "Checkpoint", "TextualInversion", "Hypernetwork", "AestheticGradient", "LORA", "LoCon", "DoRA",
    "Controlnet", "Upscaler", "MotionModule", "VAE", "TextEncoder", "UNet", "CLIPVision", "Poses",
    "Wildcards", "Workflows", "ComfyWorkflows", "Detection", "VisionLanguage", "CLIP", "LLM", "Other",
]

# ActiveBaseModel from GET /api/v1/enums (2026-12-04). Shown in the base model filter.
FALLBACK_ACTIVE_BASE_MODELS = [
    "Anima", "AuraFlow", "Chroma", "CogVideoX", "Ernie", "Flux.1 S", "Flux.1 D", "Flux.1 Krea",
    "Flux.1 Kontext", "Flux.2 D", "Flux.2 Klein 9B", "Flux.2 Klein 9B-base", "Flux.2 Klein 4B",
    "Flux.2 Klein 4B-base", "Flux.3", "Flux.3 Klein", "Flux.3 Klein-base", "MOSS Image", "Fibo 2.0",
    "Flux 3 Video", "Grok", "HappyHorse", "HiDream", "HiDream-O1", "Hunyuan 1", "Hunyuan Video",
    "Ideogram 4.0", "Boogu", "Illustrious", "Kolors", "Krea 2", "Krea 2 Turbo", "LTXV", "LTXV2",
    "LTXV 2.3", "LTXV 2.5", "Lens", "Lumina", "MageFlow", "MAI", "Mochi", "NoobAI", "Upscaler", "Other",
    "PixArt a", "PixArt E", "Pony", "Pony V7", "Qwen", "Qwen 2", "Qwen 2.1", "Qwen 3", "SD 1.4",
    "SD 1.5", "SD 1.5 LCM", "SD 1.5 Hyper", "SD 2.0", "SD 2.1", "SDXL 1.0", "SDXL Lightning",
    "SDXL Hyper", "Reve", "Muse Image", "Wan Video 1.3B t2v", "Wan Video 14B t2v",
    "Wan Video 14B i2v 480p", "Wan Video 14B i2v 720p", "Wan Video 2.2 TI2V-5B",
    "Wan Video 2.2 I2V-A14B", "Wan Video 2.2 T2V-A14B", "Wan Video 2.5 T2V", "Wan Video 2.5 I2V",
    "Wan Image 2.7", "Wan Video 2.7", "Wan Video 3.0", "ZImageTurbo", "ZImageBase",
    "Ming Image Design 0.1", "Ming Image Design Layer 0.1", "MiniMax H3", "MiniMax H3 Image",
    "ACE Audio", "MiniMax Music 3", "YuE2", "Sonilo",
]

# Full BaseModel list (incl. hidden/legacy ones such as SD 3.5, SVD). Used only to validate filters.
FALLBACK_ALL_BASE_MODELS = FALLBACK_ACTIVE_BASE_MODELS + [
    "Fibo 2.0 Turbo", "Ideogram 4.5", "Ideogram 4.6", "Imagen4", "Krea 3", "Nano Banana", "ODOR",
    "OpenAI", "Playground v2", "Stable Cascade", "SD 2.0 768", "SD 2.1 768", "SD 2.1 Unclip", "SD 3",
    "SD 3.5", "SD 3.5 Large", "SD 3.5 Large Turbo", "SD 3.5 Medium", "SDXL 0.9", "SDXL 1.0 LCM",
    "SDXL Turbo", "SDXL Distilled", "Seedream", "SVD", "SVD XT", "Sora 2", "Veo 3", "Gemini Omni",
    "Wan Video", "Vidu Q1", "Kling", "Seedance", "Seed Audio", "PolyGen", "Tripo", "Hunyuan3D",
    "Pixal3D", "Trellis.2",
]

# Types not offered in the search filter (no ComfyUI model folder / not models). Workflows and ComfyWorkflows
# are searchable: their files are ComfyUI workflows (see server/routes/Workflows.py).
SEARCH_HIDDEN_MODEL_TYPES = {"AestheticGradient"}

# Legacy internal keys (old frontend / old config.CIVITAI_API_TYPE_MAP) -> Civitai ModelType.
LEGACY_MODEL_TYPE_KEYS = {
    "checkpoint": "Checkpoint",
    "checkpoints": "Checkpoint",
    "lora": "LORA",
    "loras": "LORA",
    "locon": "LoCon",
    "lycoris": "LORA",
    "dora": "DoRA",
    "embedding": "TextualInversion",
    "embeddings": "TextualInversion",
    "textualinversion": "TextualInversion",
    "hypernetwork": "Hypernetwork",
    "hypernetworks": "Hypernetwork",
    "controlnet": "Controlnet",
    "upscaler": "Upscaler",
    "upscale_models": "Upscaler",
    "motionmodule": "MotionModule",
    "motion_models": "MotionModule",
    "vae": "VAE",
    "unet": "UNet",
    "diffusion_models": "UNet",
    "diffusionmodels": "Checkpoint",  # historical mapping kept for old clients
    "text_encoders": "TextEncoder",
    "textencoder": "TextEncoder",
    "clip_vision": "CLIPVision",
    "clipvision": "CLIPVision",
    "poses": "Poses",
    "wildcards": "Wildcards",
    "workflow": "Workflows",
    "workflows": "Workflows",
    "comfyworkflow": "ComfyWorkflows",
    "comfyworkflows": "ComfyWorkflows",
}

ENUMS_TTL_SECONDS = 24 * 3600
ENUMS_FAILURE_RETRY_SECONDS = 10 * 60

_enums_lock = threading.Lock()
_enums_cache: Dict[str, Any] = {"data": None, "fetched_at": 0.0, "failed_at": 0.0}


def _clean_str_list(values: Any) -> List[str]:
    if not isinstance(values, list):
        return []
    out: List[str] = []
    for v in values:
        if isinstance(v, str) and v.strip() and v not in out:
            out.append(v)
    return out


def get_enums(host: Optional[str] = None, force_refresh: bool = False) -> Dict[str, Any]:
    """SYNC. Civitai enums, cached in memory for 24h, with a hardcoded fallback.

    Returns {"model_types": [...all ModelType], "active_base_models": [...], "all_base_models": [...],
             "source": "live" | "cache" | "fallback"}.
    """
    now = time.time()
    with _enums_lock:
        data = _enums_cache["data"]
        fresh = data is not None and (now - _enums_cache["fetched_at"]) < ENUMS_TTL_SECONDS
        recently_failed = (now - _enums_cache["failed_at"]) < ENUMS_FAILURE_RETRY_SECONDS
        if not force_refresh and (fresh or recently_failed):
            # Fresh cache, or a fetch failed a moment ago: don't hit the network again yet.
            return dict(data, source="cache") if data is not None else _fallback_enums()

    target_host = normalize_civitai_host(host) or DEFAULT_CIVITAI_HOST
    url = f"https://{target_host}/api/v1/enums"
    try:
        resp = _session.get(url, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        body = resp.json()
        model_types = _clean_str_list(body.get("ModelType"))
        active = _clean_str_list(body.get("ActiveBaseModel"))
        all_base = _clean_str_list(body.get("BaseModel"))
        if not model_types or not active:
            raise ValueError("enums response is missing ModelType/ActiveBaseModel")
        for bm in active:
            if bm not in all_base:
                all_base.append(bm)
        fetched = {"model_types": model_types, "active_base_models": active, "all_base_models": all_base}
        with _enums_lock:
            _enums_cache["data"] = fetched
            _enums_cache["fetched_at"] = time.time()
            _enums_cache["failed_at"] = 0.0
        log.debug("Civitai enums fetched from %s (%d types, %d active base models)",
                  target_host, len(model_types), len(active))
        return dict(fetched, source="live")
    except Exception as exc:
        log.warning("Could not fetch Civitai enums from %s (%s); using %s list",
                    target_host, exc, "cached" if _enums_cache["data"] else "built-in")
        with _enums_lock:
            _enums_cache["failed_at"] = time.time()
            if _enums_cache["data"] is not None:
                return dict(_enums_cache["data"], source="cache")
        return _fallback_enums()


def _fallback_enums() -> Dict[str, Any]:
    return {
        "model_types": list(FALLBACK_MODEL_TYPES),
        "active_base_models": list(FALLBACK_ACTIVE_BASE_MODELS),
        "all_base_models": list(FALLBACK_ALL_BASE_MODELS),
        "source": "fallback",
    }


def _cached_enums_no_network() -> Dict[str, Any]:
    with _enums_lock:
        data = _enums_cache["data"]
    return dict(data) if data else _fallback_enums()


def known_model_types() -> List[str]:
    types = list(FALLBACK_MODEL_TYPES)
    for t in _cached_enums_no_network()["model_types"]:
        if t not in types:
            types.append(t)
    return types


def known_base_models() -> List[str]:
    bms = list(FALLBACK_ALL_BASE_MODELS)
    for b in _cached_enums_no_network()["all_base_models"]:
        if b not in bms:
            bms.append(b)
    return bms


def search_model_types(model_types: Iterable[str]) -> List[str]:
    """ModelType list for the search filter dropdown."""
    return [t for t in model_types if t not in SEARCH_HIDDEN_MODEL_TYPES]


def normalize_model_type(value: Any) -> Optional[str]:
    """Map a Civitai type name (any case) or a legacy internal key to the exact Civitai ModelType.

    Returns None when the value is unknown.
    """
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    types = known_model_types()
    if raw in types:
        return raw
    lowered = raw.lower()
    for t in types:
        if t.lower() == lowered:
            return t
    compact = re.sub(r"[^a-z0-9_]", "", lowered)
    return LEGACY_MODEL_TYPE_KEYS.get(lowered) or LEGACY_MODEL_TYPE_KEYS.get(compact)


# Base model values that are not in the enums are still allowed if they only contain these chars.
_SAFE_FILTER_VALUE = re.compile(r"^[A-Za-z0-9 ._+\-()/]{1,64}$")


def normalize_base_model(value: Any) -> Optional[str]:
    """Return the canonical base model name, or None if it is unknown AND not a safe literal."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    known = known_base_models()
    if raw in known:
        return raw
    lowered = raw.lower()
    for b in known:
        if b.lower() == lowered:
            return b
    return raw if _SAFE_FILTER_VALUE.match(raw) else None


def meili_quote(value: str) -> str:
    """Quote a string for a Meilisearch filter expression."""
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


# ---------------------------------------------------------------------------
# Search (Meilisearch proxy)
# ---------------------------------------------------------------------------
SEARCH_INDEX = "models_v9"
# Meilisearch maxTotalHits on Civitai: offset + limit can never go past this.
SEARCH_MAX_HITS = 1000
SEARCH_MAX_LIMIT = 100
# nsfw false/None -> hide models with any X / XXX / blocked content (levels 8, 16, 32).
# hit.nsfwLevel is the set of ratings across the model's whole gallery (including user posts), so
# excluding R (4) too would hide most popular general models; R thumbnails are blurred client-side.
SFW_NSFW_LEVEL_FILTER = "NOT nsfwLevel IN [8, 16, 32]"

DEFAULT_SORT = "Most Downloaded"
# Frontend label -> Meili sort (None = relevancy, i.e. no sort). All verified live on 2026-12-04.
SORT_MAP: Dict[str, Optional[str]] = {
    "Relevancy": None,
    "Most Downloaded": "metrics.downloadCount:desc",
    "Highest Rated": "metrics.thumbsUpCount:desc",
    "Most Liked": "metrics.favoriteCount:desc",
    "Most Discussed": "metrics.commentCount:desc",
    "Most Collected": "metrics.collectedCount:desc",
    "Most Buzz": "metrics.tippedAmountCount:desc",
    "Newest": "createdAt:desc",
}

IMAGE_CDN_BASE = "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7QA"
THUMBNAIL_WIDTH = 450


def image_cdn_url(url_or_id: Optional[str], media_type: str = "image",
                  width: int = THUMBNAIL_WIDTH, poster: bool = False) -> Optional[str]:
    """Build a CDN URL for a search-hit image/video id.

    Images: .../<id>/width=450 (JPEG/WebP).
    Videos: .../<id>/transcode=true,width=450 (small MP4); poster=True gives a JPEG first frame
    (anim=false,transcode=true,width=450).
    """
    if not url_or_id or not isinstance(url_or_id, str):
        return None
    if url_or_id.startswith(("http://", "https://")):
        return url_or_id
    if media_type == "video":
        params = f"anim=false,transcode=true,width={width}" if poster else f"transcode=true,width={width}"
    else:
        params = f"width={width}"
    return f"{IMAGE_CDN_BASE}/{url_or_id}/{params}"


def resize_cdn_url(url: Optional[str], width: int = THUMBNAIL_WIDTH, poster: bool = False) -> Optional[str]:
    """Rewrite a full image.civitai.com URL (e.g. ".../<uuid>/original=true/<name>.jpeg") to a resized one.

    REST API image URLs point at the multi-MB original; this asks the CDN for a small JPEG instead.
    poster=True gives a still first frame (for video media). Other URLs are returned unchanged.
    """
    if not isinstance(url, str) or "image.civitai.com/" not in url:
        return url
    head, _, path = url.split("?", 1)[0].partition("image.civitai.com/")
    parts = [p for p in path.split("/") if p]  # [account, uuid, (options), (name)]
    opts = f"anim=false,transcode=true,width={width}" if poster else f"width={width}"
    if len(parts) >= 3 and "=" in parts[2]:
        parts[2] = opts
    elif len(parts) >= 2:
        parts.insert(2, opts)
    return head + "image.civitai.com/" + "/".join(parts)


def build_search_filters(types: Optional[List[str]], base_models: Optional[List[str]],
                         nsfw: Optional[bool]) -> List[Any]:
    """Meili filter array: inner lists are OR'd, top-level entries AND'd.

    `types` / `base_models` must already be normalized (normalize_model_type / normalize_base_model).
    """
    filters: List[Any] = ["availability = Public"]
    if types:
        filters.append([f'"type"={meili_quote(t)}' for t in types])
    if base_models:
        filters.append([f'"version.baseModel"={meili_quote(b)}' for b in base_models])
    if nsfw is not True:
        filters.append(SFW_NSFW_LEVEL_FILTER)
    return filters


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------
class CivitaiAPI:
    """Small Civitai client. REST base URL is https://{host}/api/v1."""

    def __init__(self, api_key: Optional[str] = None, host: Optional[str] = None):
        self.api_key = (api_key or "").strip() or None
        self.host = normalize_civitai_host(host) or DEFAULT_CIVITAI_HOST
        self.base_url = f"https://{self.host}/api/v1"
        self.session = _session

    # Kept for older callers that read the class attribute.
    BASE_URL = f"https://{DEFAULT_CIVITAI_HOST}/api/v1"

    def _auth_headers(self, url: str) -> Dict[str, str]:
        if self.api_key and is_civitai_host(url):
            return {"Authorization": f"Bearer {self.api_key}"}
        return {}

    def model_page_url(self, model_id: Any, version_id: Any = None) -> str:
        url = f"https://{self.host}/models/{model_id}"
        if version_id:
            url += f"?modelVersionId={version_id}"
        return url

    def _request(self, method: str, endpoint: str, params: Optional[Dict] = None,
                 json_data: Optional[Dict] = None, timeout=REQUEST_TIMEOUT) -> Optional[Dict[str, Any]]:
        """REST call. Returns parsed JSON, None for empty bodies, or an error dict
        {"error", "details", "status_code", ["retry_after"]} (status_code None = network error)."""
        url = f"{self.base_url}/{endpoint.lstrip('/')}"
        headers = self._auth_headers(url)
        try:
            response = self.session.request(method, url, headers=headers, params=params,
                                            json=json_data, timeout=timeout)
        except requests.exceptions.RequestException as exc:
            log.warning("Civitai request failed (%s %s): %s", method, url, exc)
            return _error_dict(None, "Could not reach Civitai", str(exc))

        if not response.ok:
            status = response.status_code
            details = _error_details(response)
            retry_after = _parse_retry_after(response.headers.get("Retry-After")) if status == 429 else None
            log.info("Civitai API %s %s -> HTTP %s: %s", method, url, status, details)
            return _error_dict(status, f"HTTP Error: {status}", details, retry_after)

        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            return _error_dict(response.status_code, "Invalid JSON response from Civitai",
                               (response.text or "")[:200])

    def get_model_info(self, model_id: int) -> Optional[Dict[str, Any]]:
        """GET /models/{id} (model with all versions, newest first). Error dict on failure."""
        return self._request("GET", f"/models/{int(model_id)}")

    def get_model_version_info(self, version_id: int) -> Optional[Dict[str, Any]]:
        """GET /model-versions/{id}. Error dict on failure."""
        return self._request("GET", f"/model-versions/{int(version_id)}")

    def search_models_meili(self, query: Optional[str], types: Optional[List[str]] = None,
                            base_models: Optional[List[str]] = None, sort: str = DEFAULT_SORT,
                            limit: int = 20, page: int = 1,
                            nsfw: Optional[bool] = None) -> Dict[str, Any]:
        """Search via POST https://{host}/api/search/multi-search (index models_v9).

        `types` and `base_models` must already be normalized. Returns the Meili result dict
        (hits, estimatedTotalHits, offset, limit, ...) or an error dict (see _request). Offsets past
        Meili's 1000-hit cap are clamped (no hits are returned for them).
        """
        limit = max(1, min(SEARCH_MAX_LIMIT, int(limit)))
        page = max(1, int(page))
        offset = (page - 1) * limit
        effective_limit = max(0, min(limit, SEARCH_MAX_HITS - offset))
        offset = min(offset, SEARCH_MAX_HITS)

        q: Dict[str, Any] = {
            "q": query or "",
            "indexUid": SEARCH_INDEX,
            "limit": effective_limit,
            "offset": offset,
            "filter": build_search_filters(types, base_models, nsfw),
        }
        meili_sort = SORT_MAP.get(sort, SORT_MAP[DEFAULT_SORT])
        if meili_sort:
            q["sort"] = [meili_sort]
        payload = {"queries": [q]}

        url = f"https://{self.host}/api/search/multi-search"
        headers = {"Content-Type": "application/json"}
        auth = self._auth_headers(url)
        response = None
        for attempt_with_key in ([True, False] if auth else [False]):
            req_headers = dict(headers, **(auth if attempt_with_key else {}))
            try:
                response = self.session.post(url, headers=req_headers, json=payload, timeout=SEARCH_TIMEOUT)
            except requests.exceptions.RequestException as exc:
                log.warning("Civitai search request failed: %s", exc)
                return _error_dict(None, "Could not reach Civitai search", str(exc))
            if attempt_with_key and response.status_code in (401, 403):
                log.info("Civitai search rejected the API key (HTTP %s); retrying anonymously",
                         response.status_code)
                continue
            break

        if not response.ok:
            status = response.status_code
            details = _error_details(response)
            retry_after = _parse_retry_after(response.headers.get("Retry-After")) if status == 429 else None
            log.info("Civitai search -> HTTP %s: %s", status, details)
            return _error_dict(status, f"Search HTTP Error: {status}", details, retry_after)

        try:
            data = response.json()
        except ValueError:
            return _error_dict(502, "Invalid JSON response from Civitai search", (response.text or "")[:200])

        results = data.get("results") if isinstance(data, dict) else None
        first = results[0] if isinstance(results, list) and results else None
        if not isinstance(first, dict) or not isinstance(first.get("hits"), list):
            log.warning("Unexpected Civitai search response shape: %s", str(data)[:300])
            return _error_dict(502, "Unexpected response from Civitai search", str(data)[:300])
        first.setdefault("estimatedTotalHits", len(first["hits"]))
        first["requestedLimit"] = limit
        first["requestedOffset"] = (page - 1) * limit
        return first


    def search_v9(self, query: str, filters: List[Any], sort: Optional[str], limit: int,
                  offset: int, attributes: Optional[List[str]] = None) -> Dict[str, Any]:
        """Raw models_v9 query through the search proxy (2.0 Discover). `filters` is a Meili filter array built by
        the caller from validated values. Returns the Meili result (hits, estimatedTotalHits, offset) or an
        error dict. Offsets past Meili's 1000-hit cap return no hits."""
        limit = max(0, min(SEARCH_MAX_LIMIT, int(limit), SEARCH_MAX_HITS - int(offset)))
        offset = max(0, min(int(offset), SEARCH_MAX_HITS))
        q: Dict[str, Any] = {"q": query or "", "indexUid": SEARCH_INDEX, "limit": limit, "offset": offset,
                             "filter": filters}
        if sort:
            q["sort"] = [sort]
        if attributes:
            q["attributesToRetrieve"] = list(attributes)  # top-level only; cuts the payload to about a third
        url = f"https://{self.host}/api/search/multi-search"
        auth = self._auth_headers(url)
        response = None
        for attempt_with_key in ([True, False] if auth else [False]):
            headers = {"Content-Type": "application/json", **(auth if attempt_with_key else {})}
            try:
                response = self.session.post(url, headers=headers, json={"queries": [q]}, timeout=SEARCH_TIMEOUT)
            except requests.exceptions.RequestException as exc:
                log.warning("Civitai search request failed: %s", exc)
                return _error_dict(None, "Could not reach Civitai search", str(exc))
            if attempt_with_key and response.status_code in (401, 403):
                continue
            break
        if not response.ok:
            status = response.status_code
            retry_after = _parse_retry_after(response.headers.get("Retry-After")) if status == 429 else None
            return _error_dict(status, f"Search HTTP Error: {status}", _error_details(response), retry_after)
        try:
            data = response.json()
        except ValueError:
            return _error_dict(502, "Invalid JSON response from Civitai search", (response.text or "")[:200])
        results = data.get("results") if isinstance(data, dict) else None
        first = results[0] if isinstance(results, list) and results else None
        if not isinstance(first, dict) or not isinstance(first.get("hits"), list):
            return _error_dict(502, "Unexpected response from Civitai search", str(data)[:300])
        first.setdefault("estimatedTotalHits", len(first["hits"]))
        return first

    def search_rest(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """GET /models (the documented search; Discover's fallback when the search proxy fails). Cursor paging."""
        return self._request("GET", "/models", params=params, timeout=SEARCH_TIMEOUT) or {}

    def get_version_mini(self, version_id: int) -> Optional[Dict[str, Any]]:
        """GET /model-versions/mini/{id}: requireAuth, checkPermission, earlyAccessEndsAt, air, defaultFileId…"""
        return self._request("GET", f"/model-versions/mini/{int(version_id)}")

    def probe_download(self, version_id: int, file_id: Optional[int] = None) -> Dict[str, Any]:
        """Ask the download route whether this key may download a file, without downloading it: the redirect to
        the signed file URL is not followed. -> {"ok": bool, "status", "body", "retry_after"}."""
        url = f"https://{self.host}/api/download/models/{int(version_id)}"
        params = {"fileId": int(file_id)} if file_id else None
        try:
            resp = self.session.get(url, headers=self._auth_headers(url), params=params, allow_redirects=False,
                                    stream=True, timeout=REQUEST_TIMEOUT)
        except requests.exceptions.RequestException as exc:
            return {"ok": None, "status": None, "body": str(exc)[:200], "retry_after": None}
        try:
            if resp.status_code in (301, 302, 303, 307, 308) or resp.status_code == 200:
                return {"ok": True, "status": resp.status_code, "body": "", "retry_after": None}
            body = ""
            try:
                raw = resp.raw.read(4096, decode_content=True) if resp.raw is not None else b""
                body = raw.decode("utf-8", errors="replace")
                try:
                    j = json.loads(body)
                    if isinstance(j, dict):
                        parts = [str(j[k]) for k in ("error", "message") if j.get(k)]
                        if j.get("deadline"):
                            parts.append(f"deadline: {j['deadline']}")
                        body = " - ".join(parts) or body
                except ValueError:
                    pass
            except Exception:
                pass
            return {"ok": False, "status": resp.status_code, "body": body[:400],
                    "retry_after": _parse_retry_after(resp.headers.get("Retry-After"))}
        finally:
            resp.close()


# Bulky fields the UI never reads (they were ~half of a 1.1 MB page of 20 hits).
_HIT_DROP_KEYS = ("hashes",)
_VERSION_DROP_KEYS = ("hashes", "hashData")
_IMAGE_DROP_KEYS = ("tags", "metadata")


def _slim_hit(hit: Dict[str, Any]) -> None:
    for key in _HIT_DROP_KEYS:
        hit.pop(key, None)
    if isinstance(hit.get("version"), dict):
        for key in _VERSION_DROP_KEYS:
            hit["version"].pop(key, None)
    for v in hit.get("versions") or []:
        if isinstance(v, dict):
            for key in _VERSION_DROP_KEYS:
                v.pop(key, None)
    for im in hit.get("images") or []:
        if isinstance(im, dict):
            for key in _IMAGE_DROP_KEYS:
                im.pop(key, None)


def process_search_hit(hit: Dict[str, Any], host: str) -> Dict[str, Any]:
    """Add thumbnailUrl / thumbnailType / thumbnailPosterUrl / thumbnailNsfwLevel / maxNsfwLevel /
    civitaiUrl to a raw Meili hit (in place), drop bulky unused fields, and return it."""
    host = normalize_civitai_host(host) or DEFAULT_CIVITAI_HOST
    _slim_hit(hit)
    thumb_url = None
    thumb_type = "image"
    poster = None
    thumb_level = None
    images = hit.get("images")
    if isinstance(images, list):
        first = next((im for im in images if isinstance(im, dict) and im.get("url")), None)
        if first:
            thumb_type = "video" if first.get("type") == "video" else "image"
            thumb_url = image_cdn_url(first["url"], thumb_type)
            if thumb_type == "video":
                poster = image_cdn_url(first["url"], "video", poster=True)
            try:
                thumb_level = int(first.get("nsfwLevel")) if first.get("nsfwLevel") is not None else None
            except (TypeError, ValueError):
                thumb_level = None

    levels = hit.get("nsfwLevel")
    max_level = 0
    if isinstance(levels, list):
        nums = [int(x) for x in levels if isinstance(x, (int, float))]
        max_level = max(nums) if nums else 0
    elif isinstance(levels, (int, float)):
        max_level = int(levels)

    version = hit.get("version") if isinstance(hit.get("version"), dict) else {}
    civitai_url = None
    if hit.get("id") is not None:
        civitai_url = f"https://{host}/models/{hit['id']}"
        if version.get("id"):
            civitai_url += f"?modelVersionId={version['id']}"

    hit["thumbnailUrl"] = thumb_url
    hit["thumbnailType"] = thumb_type
    hit["thumbnailPosterUrl"] = poster
    hit["thumbnailNsfwLevel"] = thumb_level if thumb_level is not None else max_level
    hit["maxNsfwLevel"] = max_level
    hit["civitaiUrl"] = civitai_url
    return hit
