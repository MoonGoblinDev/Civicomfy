# ================================================
# File: server/routes/Discover.py
# ================================================
"""Civicomfy 2.0 Discover: search (Civitai and Hugging Face), model detail with variants and gating, and the
download precheck.

    GET  /civicomfy/discover/filters
    GET  /civicomfy/discover/search?q=&source=&types=&base=&sort=&period=&rating=&gguf=&hide_paid=&hide_generation_only=&early_access=
                                    &checkpoint_type=&hide_installed=&cursor=&limit=
    GET  /civicomfy/discover/model/{id}?version=
    POST /civicomfy/discover/precheck {version_id, file_id?, usage_control?}

Search results use the Discover item shape (docs: A-foundation-api.md):
    {id, source, name, type, base_model, creator: {username, image}, image: {url, type, nsfw_level},
     stats: {downloads, likes, rating, rating_count}, size_bytes, version: {id, name},
     flags: {early_access: {ends_at} | None, paid, generation_only, archived}, installed, url}
A pasted link answers {"link": {"kind": "civitai", "model_id", "version_id"} | {"kind": "hf", "repo", "revision",
"path"}} instead of items, so the UI opens it directly.
"""
import asyncio
import datetime
import logging
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from aiohttp import web

import server  # ComfyUI server instance
from ..utils import (
    CivitaiLookupError,
    _raise_for_api_error,
    bind_request,
    json_error,
    resolve_civitai_api_key,
    resolve_civitai_host,
    resolve_hf_token,
)
from ...api.civitai import (
    CivitaiAPI,
    SEARCH_MAX_HITS,
    SORT_MAP,
    get_enums,
    image_cdn_url,
    meili_quote,
    normalize_base_model,
    normalize_model_type,
    resize_cdn_url,
)
from ...utils import refusals
from ...utils.helpers import get_model_folders, parse_civitai_input, suggest_folder_for_path

try:
    from ...utils.helpers import get_civitai_type_to_folder
except Exception:  # pragma: no cover
    def get_civitai_type_to_folder():
        return {}

try:
    from ...api.huggingface import HuggingFaceAPI, HFError, parse_hf_url
except Exception:  # pragma: no cover
    HuggingFaceAPI = None
    HFError = Exception

    def parse_hf_url(text):
        return None

log = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance

# ---------------------------------------------------------------------------
# Filter vocabulary (values the UI sends; labels it shows)
# ---------------------------------------------------------------------------
TYPE_LABELS = {
    "Checkpoint": "Checkpoint", "LORA": "LoRA", "LoCon": "LyCORIS", "DoRA": "DoRA",
    "TextualInversion": "Embedding", "Hypernetwork": "Hypernetwork", "AestheticGradient": "Aesthetic gradient",
    "Controlnet": "ControlNet", "Upscaler": "Upscaler", "MotionModule": "Motion module", "VAE": "VAE",
    "Poses": "Poses", "Wildcards": "Wildcards", "Workflows": "Workflow", "Detection": "Detection",
    "TextEncoder": "Text encoder", "UNet": "UNet", "CLIPVision": "CLIP vision", "CLIP": "CLIP", "LLM": "LLM",
    "VisionLanguage": "Vision-language", "Other": "Other",
}
HIDDEN_TYPES = {"AestheticGradient", "ComfyWorkflows"}

SORTS = ["Most Downloaded", "Highest Rated", "Most Liked", "Most Discussed", "Most Collected", "Newest",
         "Best quality", "Relevancy"]
_SORT_V9 = dict(SORT_MAP, **{"Best quality": "insight.qualityScore:desc"})
_SORT_REST = {"Most Downloaded": "Most Downloaded", "Highest Rated": "Highest Rated", "Most Liked": "Most Liked",
              "Most Discussed": "Most Discussed", "Most Collected": "Most Collected", "Newest": "Newest",
              "Best quality": "Highest Rated", "Relevancy": "Most Downloaded"}
PERIODS = {"day": ("Day", 1), "week": ("Week", 7), "month": ("Month", 30), "year": ("Year", 365), "all": ("AllTime", None)}
# Rating = the highest content level shown. Hits carry the levels of their whole gallery (nsfwLevel list).
RATINGS = {"pg": ("PG", [2, 4, 8, 16, 32]), "pg13": ("PG-13", [4, 8, 16, 32]), "r": ("R", [8, 16, 32]),
           "x": ("X", [16, 32]), "all": ("Everything", [])}
CHECKPOINT_TYPES = ["Trained", "Merge"]
HF_SORTS = {"downloads": "Most downloaded", "likes": "Most liked", "trending": "Trending", "updated": "Recently updated"}
MAX_LIMIT = 60
# What Discover cards read from a models_v9 hit (`versions` alone is two thirds of a page's bytes).
HIT_ATTRIBUTES = ["id", "name", "type", "user", "images", "version", "metrics", "nsfwLevel", "earlyAccessDeadline",
                  "hasActivePaidAccess", "mode", "fileFormats", "checkpointType", "canGenerate"]
# Post-filters (early access, hide installed) can empty a page; fetch a few more pages to fill it.
MAX_FILL_ROUNDS = 4

_AIR_RE = re.compile(r"^(?:urn:)?air:[^:\s]+:[^:\s]+:civitai:(\d+)(?:@(\d+))?$", re.I)
_CIVITAI_SHORT_RE = re.compile(r"^civitai:(\d+)(?:@(\d+))?$", re.I)


def _err(status: int, error: str, details=None, **extra):
    return json_error(status, error, details, **extra)


def _bool(value: Any) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _int(value: Any) -> Optional[int]:
    try:
        n = int(str(value).strip())
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def _now_ms() -> int:
    return int(time.time() * 1000)


def _future(value: Any) -> bool:
    return refusals.is_future(value)


def _query_list(request, name: str) -> List[str]:
    out: List[str] = []
    for raw in request.query.getall(name, []):
        for part in str(raw).split(","):
            part = part.strip()
            if part and part.lower() not in ("any", "all") and part not in out:
                out.append(part)
    return out[:30]


# ---------------------------------------------------------------------------
# Links (Civitai URL / AIR / Hugging Face)
# ---------------------------------------------------------------------------
_HF_SHORT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*(/\S*)?$")


def detect_link(q: str, source: str = "civitai") -> Optional[Dict[str, Any]]:
    """A pasted link or AIR -> {"kind": "civitai", "model_id", "version_id"} | {"kind": "hf", repo, revision, path}.
    With the Hugging Face source, a bare "owner/repo[/path]" counts as a link too. Plain search text -> None."""
    text = (q or "").strip()
    if not text or len(text) > 2048 or " " in text:
        return None
    m = _AIR_RE.match(text) or _CIVITAI_SHORT_RE.match(text)
    if m:
        return {"kind": "civitai", "model_id": int(m.group(1)), "version_id": _int(m.group(2))}
    low = text.lower()
    if "civitai." in low:
        model_id, version_id = parse_civitai_input(text)
        if model_id or version_id:
            return {"kind": "civitai", "model_id": model_id, "version_id": version_id}
        return None
    if low.startswith("hf:"):
        text = text[3:]
        low = text.lower()
        hf = parse_hf_url(text)
    elif "huggingface.co" in low or low.startswith(("hf.co/", "https://hf.co/", "http://hf.co/")):
        hf = parse_hf_url(text)
    elif source == "hf" and _HF_SHORT_RE.match(text):
        hf = parse_hf_url(text)
    else:
        hf = None
    if hf:
        return {"kind": "hf", "repo": hf.get("repo"), "revision": hf.get("revision") or "main",
                "path": hf.get("path") or None, "target": hf.get("kind") or "repo"}
    return None


# ---------------------------------------------------------------------------
# Search hits -> Discover items
# ---------------------------------------------------------------------------
def _levels(value: Any) -> int:
    if isinstance(value, list):
        nums = [int(x) for x in value if isinstance(x, (int, float))]
        return max(nums) if nums else 0
    return int(value) if isinstance(value, (int, float)) else 0


def hit_to_item(hit: Dict[str, Any], host: str) -> Dict[str, Any]:
    version = hit.get("version") if isinstance(hit.get("version"), dict) else {}
    images = [im for im in hit.get("images") or [] if isinstance(im, dict) and im.get("url")]
    img = images[0] if images else None
    img_type = "video" if img and img.get("type") == "video" else "image"
    image = None
    if img:
        image = {"url": image_cdn_url(img["url"], img_type, poster=img_type == "video"), "type": "image",
                 "nsfw_level": _levels(img.get("nsfwLevel")), "width": img.get("width"), "height": img.get("height")}
    ea = hit.get("earlyAccessDeadline")
    ea_live = bool(ea and _future(ea))
    metrics = hit.get("metrics") or {}
    user = hit.get("user") or {}
    mid = hit.get("id")
    vid = version.get("id")
    usage = str(version.get("usageControl") or "Download")
    return {
        "id": mid,
        "source": "civitai",
        "name": hit.get("name"),
        "type": TYPE_LABELS.get(hit.get("type"), hit.get("type")),
        "civitai_type": hit.get("type"),
        "base_model": version.get("baseModel"),
        "creator": {"username": user.get("username"), "image": user.get("image")},
        "image": image,
        "nsfw_level": _levels(hit.get("nsfwLevel")),
        "stats": {"downloads": metrics.get("downloadCount"), "likes": metrics.get("thumbsUpCount"),
                  "rating": None, "rating_count": None},
        "size_bytes": None,
        "version": {"id": vid, "name": version.get("name")},
        "version_ids": [v.get("id") for v in hit.get("versions") or [] if isinstance(v, dict) and v.get("id")] or
                       ([vid] if vid else []),
        "flags": {
            "early_access": {"ends_at": ea} if ea_live else None,
            "paid": bool(hit.get("hasActivePaidAccess")) and not ea_live,
            "generation_only": usage not in ("Download", ""),
            "archived": str(hit.get("mode") or "").lower() in ("archived", "takendown"),
        },
        "formats": hit.get("fileFormats") or [],
        "checkpoint_type": hit.get("checkpointType"),
        "can_generate": bool(hit.get("canGenerate")),
        "installed": False,
        "url": f"https://{host}/models/{mid}" + (f"?modelVersionId={vid}" if vid else "") if mid else None,
    }


def rest_to_item(model: Dict[str, Any], host: str) -> Dict[str, Any]:
    versions = [v for v in model.get("modelVersions") or [] if isinstance(v, dict)]
    version = versions[0] if versions else {}
    files = [f for f in version.get("files") or [] if isinstance(f, dict)]
    primary = next((f for f in files if f.get("primary")), files[0] if files else {})
    imgs = [i for i in version.get("images") or [] if isinstance(i, dict) and i.get("url")]
    img = imgs[0] if imgs else None
    stats = model.get("stats") or {}
    creator = model.get("creator") or {}
    flags = refusals.paid_flags(version.get("paidAccess"))
    ea = version.get("earlyAccessDeadline")
    if ea and _future(ea) and not flags["early_access"]:
        flags["early_access"] = {"ends_at": ea}
    mid, vid = model.get("id"), version.get("id")
    size_kb = primary.get("sizeKB")
    return {
        "id": mid, "source": "civitai", "name": model.get("name"),
        "type": TYPE_LABELS.get(model.get("type"), model.get("type")), "civitai_type": model.get("type"),
        "base_model": version.get("baseModel"),
        "creator": {"username": creator.get("username"), "image": creator.get("image")},
        "image": {"url": resize_cdn_url(img["url"], poster=img.get("type") == "video"), "type": "image",
                  "nsfw_level": _levels(img.get("nsfwLevel"))} if img else None,
        "nsfw_level": _levels(model.get("nsfwLevel")),
        "stats": {"downloads": stats.get("downloadCount"), "likes": stats.get("thumbsUpCount"),
                  "rating": stats.get("rating"), "rating_count": stats.get("ratingCount")},
        "size_bytes": int(size_kb * 1024) if isinstance(size_kb, (int, float)) else None,
        "version": {"id": vid, "name": version.get("name")},
        "version_ids": [v.get("id") for v in versions if v.get("id")],
        "flags": {"early_access": flags["early_access"], "paid": flags["paid"],
                  "generation_only": str(version.get("usageControl") or "Download") not in ("Download", ""),
                  "archived": str(model.get("mode") or "").lower() in ("archived", "takendown")},
        "formats": sorted({str((f.get("metadata") or {}).get("format")) for f in files
                           if (f.get("metadata") or {}).get("format")}),
        "installed": False,
        "url": f"https://{host}/models/{mid}" + (f"?modelVersionId={vid}" if vid else "") if mid else None,
    }


def hf_to_item(m: Dict[str, Any]) -> Dict[str, Any]:
    repo = m.get("repo") or ""
    return {
        "id": repo, "source": "hf", "name": repo.split("/", 1)[-1] if repo else repo,
        "type": m.get("pipeline_tag") or m.get("library") or "Model", "base_model": m.get("library"),
        "creator": {"username": m.get("author"), "image": None}, "image": None, "nsfw_level": 0,
        "stats": {"downloads": m.get("downloads"), "likes": m.get("likes"), "rating": None, "rating_count": None},
        "size_bytes": None, "version": {"id": None, "name": None}, "version_ids": [],
        "flags": {"early_access": None, "paid": False, "generation_only": False, "archived": False,
                  "gated": bool(m.get("gated")), "private": bool(m.get("private"))},
        "updated": m.get("last_modified"), "tags": (m.get("tags") or [])[:12],
        "installed": None, "url": f"https://huggingface.co/{repo}" if repo else None,
    }


def _installed_versions(version_ids: Iterable[int]) -> Dict[int, dict]:
    ids = [int(v) for v in version_ids if isinstance(v, int) or (isinstance(v, str) and v.isdigit())]
    if not ids:
        return {}
    try:
        from ...library import index as LI
        return LI.lookup_versions(ids) or {}
    except Exception as e:
        log.debug("library lookup unavailable: %s", e)
        return {}


def mark_installed(items: List[Dict[str, Any]]) -> None:
    found = _installed_versions(v for it in items for v in it.get("version_ids") or [])
    for it in items:
        hit = next((found.get(int(v)) for v in it.get("version_ids") or [] if int(v) in found), None)
        it["installed"] = bool(hit)
        if hit:
            it["installed_path"] = hit.get("path")


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------
def build_v9_filters(params: Dict[str, Any]) -> List[Any]:
    """Meili filters for models_v9 from validated params. Inner lists are OR'd."""
    f: List[Any] = ["availability = Public"]
    if params["types"]:
        f.append([f'"type"={meili_quote(t)}' for t in params["types"]])
    if params["base_models"]:
        f.append([f'"version.baseModel"={meili_quote(b)}' for b in params["base_models"]])
    excluded = RATINGS[params["rating"]][1]
    if excluded:
        f.append(f"NOT nsfwLevel IN [{', '.join(str(x) for x in excluded)}]")
    days = PERIODS[params["period"]][1]
    if days:
        f.append(f"lastVersionAtUnix > {_now_ms() - days * 86400 * 1000}")
    if params["gguf"]:
        f.append('fileFormats = "GGUF"')
    if params["hide_paid"]:
        f.append("NOT hasActivePaidAccess = true")
    if params["checkpoint_type"]:
        f.append(f"checkpointType = {meili_quote(params['checkpoint_type'])}")
    return f


# ---------------------------------------------------------------------------
# "Only what my setup can run": the same local-run rules as Create (create/form.py target_support +
# create/resolve.py GPU estimate), checked per card without any network call.
# ---------------------------------------------------------------------------
GB = 1024 ** 3
RUNNABLE_RULE = ("Hides API-only and unsupported model families, models whose creator allows generation only, "
                 "early-access, paid and archived versions, and families that need more GPU memory than this "
                 "machine has.")
_gpu_cache: Dict[str, Any] = {}


def machine_gpu() -> Optional[Dict[str, Any]]:
    """{"kind", "name", "total", "shared"} from ComfyUI's model management (cached), or None."""
    if "gpu" in _gpu_cache:
        return _gpu_cache["gpu"]
    gpu = None
    try:
        import comfy.model_management as mm
        dev = mm.get_torch_device()
        kind = getattr(dev, "type", str(dev))
        gpu = {"kind": kind, "name": mm.get_torch_device_name(dev) if hasattr(mm, "get_torch_device_name") else kind,
               "total": int(mm.get_total_memory(dev)), "shared": kind in ("mps", "cpu")}
    except Exception as e:
        log.debug("GPU info unavailable: %s", e)
    _gpu_cache["gpu"] = gpu
    return gpu


def gpu_label(gpu: Optional[Dict[str, Any]]) -> Optional[str]:
    if not gpu or not gpu.get("total"):
        return None
    gb = round(gpu["total"] / GB)
    return f"{gb} GB shared memory" if gpu.get("shared") else f"{gb} GB of GPU memory"


def _family(base_model: Optional[str]) -> Optional[Dict[str, Any]]:
    if not base_model:
        return None
    try:
        from ...companions import catalog
        return catalog.get_family(base_model)
    except Exception:
        return None


def _ecosystem(base_model: Optional[str]) -> Optional[Dict[str, Any]]:
    if not base_model:
        return None
    try:
        from ...create import form as F
        eco_id = F.ecosystem_for_base_model(base_model)
        return F.ecosystem(eco_id) if eco_id else None
    except Exception:
        return None


def runnable(item: Dict[str, Any], gpu: Optional[Dict[str, Any]]) -> Tuple[bool, Optional[str]]:
    """Can this card's model run on this machine? -> (ok, why not). Unknown families count as runnable."""
    flags = item.get("flags") or {}
    if flags.get("generation_only"):
        return False, "Generation only: it can't be downloaded."
    if flags.get("archived"):
        return False, "Archived: its files can't be downloaded."
    if flags.get("early_access"):
        return False, "Early access: it can't be downloaded until you buy it."
    if flags.get("paid"):
        return False, "Paid on Civitai: it can't be downloaded until you buy it."
    if item.get("source") != "civitai":
        return True, None
    base = item.get("base_model")
    fam = _family(base)
    cls = (fam or {}).get("classification")
    if cls == "api_only":
        return False, f"{fam.get('label') or base} is API-only: it runs only on its maker's servers."
    if cls == "unsupported_in_comfyui":
        return False, f"ComfyUI doesn't support {fam.get('label') or base}."
    eco = _ecosystem(base)
    if eco is not None and not eco.get("local"):
        return False, eco.get("local_why") or f"{eco.get('label') or base} can't run on this machine."
    vram = (eco or {}).get("vram_gb")
    if vram and gpu and gpu.get("total") and item.get("civitai_type") in ("Checkpoint", "LORA", "LoCon", "DoRA", None):
        need = vram * GB * 0.7 * 1.15 + 1.5 * GB
        usable = gpu["total"] * (0.7 if gpu.get("shared") else 0.95)
        if need > usable * 1.5:
            return False, f"{eco.get('label') or base} needs about {round(need / GB)} GB; this machine has {gpu_label(gpu)}."
    return True, None


def _post_filter(items: List[Dict[str, Any]], params: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    gpu = machine_gpu() if params.get("runnable") else None
    for it in items:
        if params.get("runnable"):
            ok, why = runnable(it, gpu)
            if not ok:
                continue
        ea = bool((it.get("flags") or {}).get("early_access"))
        if params["early_access"] == "hide" and ea:
            continue
        if params["early_access"] == "only" and not ea:
            continue
        if params["hide_installed"] and it.get("installed"):
            continue
        if params.get("hide_generation_only") and (it.get("flags") or {}).get("generation_only"):
            continue
        out.append(it)
    return out


def _parse_params(request) -> Tuple[Optional[Dict[str, Any]], Optional[web.Response]]:
    q = (request.query.get("q") or "").strip()[:300]
    source = (request.query.get("source") or "civitai").strip().lower()
    if source in ("huggingface", "hf"):
        source = "hf"
    elif source != "civitai":
        return None, _err(400, "Unknown source", "Use 'civitai' or 'hf'.")
    types: List[str] = []
    for t in _query_list(request, "types"):
        norm = normalize_model_type(t)
        if norm is None:
            return None, _err(400, "Unknown model type", f"Not a Civitai model type: {t[:40]}")
        if norm not in types:
            types.append(norm)
    bases: List[str] = []
    for b in _query_list(request, "base"):
        norm = normalize_base_model(b)
        if norm is None:
            return None, _err(400, "Invalid base model", f"Not a valid base model: {b[:40]}")
        if norm not in bases:
            bases.append(norm)
    sort = request.query.get("sort") or "Most Downloaded"
    period = (request.query.get("period") or "all").lower()
    rating = (request.query.get("rating") or "r").lower()
    ea = (request.query.get("early_access") or "").lower()
    cpt = request.query.get("checkpoint_type") or ""
    try:
        limit = max(1, min(MAX_LIMIT, int(request.query.get("limit") or 24)))
    except ValueError:
        limit = 24
    params = {
        "q": q, "source": source, "types": types, "base_models": bases,
        "sort": sort if sort in _SORT_V9 or sort in HF_SORTS else "Most Downloaded",
        "period": period if period in PERIODS else "all",
        "rating": rating if rating in RATINGS else "r",
        "gguf": _bool(request.query.get("gguf")),
        "hide_paid": _bool(request.query.get("hide_paid")),
        "early_access": ea if ea in ("hide", "only") else "",
        "checkpoint_type": cpt if cpt in CHECKPOINT_TYPES else "",
        "hide_installed": _bool(request.query.get("hide_installed")),
        "hide_generation_only": _bool(request.query.get("hide_generation_only")),
        "runnable": _bool(request.query.get("runnable")),
        "pipeline_tag": (request.query.get("pipeline_tag") or "")[:64],
        "library": (request.query.get("library") or "")[:64],
        "cursor": (request.query.get("cursor") or "").strip()[:300],
        "limit": limit,
    }
    return params, None


def _search_v9(api: CivitaiAPI, params: Dict[str, Any], host: str) -> Dict[str, Any]:
    """SYNC. models_v9 with offset cursors ("o:<offset>"); refills pages emptied by post-filters."""
    cursor = params["cursor"]
    offset = int(cursor[2:]) if cursor.startswith("o:") and cursor[2:].isdigit() else 0
    filters = build_v9_filters(params)
    sort = _SORT_V9.get(params["sort"]) if not (params["q"] and params["sort"] == "Relevancy") else None
    items: List[Dict[str, Any]] = []
    total = 0
    exhausted = False
    for _ in range(MAX_FILL_ROUNDS):
        want = params["limit"] - len(items)
        if want <= 0:
            break
        batch = max(want, params["limit"]) if (params["early_access"] or params["hide_installed"]
                                                or params["runnable"] or params["hide_generation_only"]) else want
        result = api.search_v9(params["q"], filters, sort, batch, offset, HIT_ATTRIBUTES)
        if isinstance(result, dict) and "error" in result and "status_code" in result:
            if items:
                break
            return result
        hits = [h for h in result.get("hits") or [] if isinstance(h, dict)]
        total = int(result.get("estimatedTotalHits") or 0)
        offset += len(hits)
        page = [hit_to_item(h, host) for h in hits]
        mark_installed(page)
        items.extend(_post_filter(page, params))
        if len(hits) < batch or offset >= min(total, SEARCH_MAX_HITS):
            exhausted = True
            break
    if len(items) > params["limit"]:
        # Keep the page exact; the cursor still continues after everything we read (a few may be skipped).
        items = items[:params["limit"]]
    return {"items": items, "next_cursor": None if exhausted else f"o:{offset}", "total": total,
            "total_capped": total >= SEARCH_MAX_HITS, "engine": "search"}


def runnable_info() -> Dict[str, Any]:
    gpu = machine_gpu()
    return {"rule": RUNNABLE_RULE, "gpu": gpu_label(gpu)}


def _search_rest(api: CivitaiAPI, params: Dict[str, Any], host: str) -> Dict[str, Any]:
    """SYNC. The documented /models search (fallback). Cursors "r:<cursor>"."""
    p: Dict[str, Any] = {"limit": min(100, params["limit"]), "sort": _SORT_REST.get(params["sort"], "Most Downloaded"),
                         "period": PERIODS[params["period"]][0]}
    if params["q"]:
        p["query"] = params["q"]
    if params["types"]:
        p["types"] = params["types"]
    if params["base_models"]:
        p["baseModels"] = params["base_models"]
    if params["checkpoint_type"]:
        p["checkpointType"] = params["checkpoint_type"]
    p["nsfw"] = "true" if params["rating"] in ("x", "all") else "false"
    if params["early_access"] == "only":
        p["earlyAccess"] = "true"
    cursor = params["cursor"]
    if cursor.startswith("r:") and cursor[2:]:
        p["cursor"] = cursor[2:]
    result = api.search_rest(p)
    if isinstance(result, dict) and "error" in result and "status_code" in result:
        return result
    items = [rest_to_item(m, host) for m in result.get("items") or [] if isinstance(m, dict)]
    if params["gguf"]:
        items = [i for i in items if "GGUF" in (i.get("formats") or [])]
    if params["hide_paid"]:
        items = [i for i in items if not i["flags"]["paid"] and not i["flags"]["early_access"]]
    mark_installed(items)
    items = _post_filter(items, params)
    nxt = (result.get("metadata") or {}).get("nextCursor")
    return {"items": items, "next_cursor": f"r:{nxt}" if nxt else None, "total": None, "engine": "rest",
            "notice": "Civitai's search is busy, so results use the basic search for now."}


def _search_hf(token: Optional[str], params: Dict[str, Any]) -> Dict[str, Any]:
    if HuggingFaceAPI is None:
        return {"error": "Hugging Face search isn't available", "status_code": 503}
    cursor = params["cursor"]
    page = int(cursor[2:]) if cursor.startswith("h:") and cursor[2:].isdigit() else 1
    sort = params["sort"] if params["sort"] in HF_SORTS else "downloads"
    api = HuggingFaceAPI(token=token)
    try:
        result = api.search_models(params["q"], sort=sort, limit=params["limit"], page=page,
                                   pipeline_tag=params.get("pipeline_tag"), library=params.get("library"))
    except HFError as e:
        return {"error": getattr(e, "message", str(e)), "status_code": getattr(e, "status", 502) or 502,
                "retry_after": getattr(e, "retry_after", None)}
    items = [hf_to_item(m) for m in result.get("items") or [] if isinstance(m, dict)]
    meta = result.get("metadata") or {}
    return {"items": items, "next_cursor": f"h:{page + 1}" if meta.get("hasMore") else None, "total": None,
            "engine": "hf"}


def _search_error(result: Dict[str, Any], what: str = "Civitai search") -> web.Response:
    status = result.get("status_code")
    details = result.get("details") if isinstance(result.get("details"), str) else str(result.get("details") or "")
    if status == 429:
        ra = result.get("retry_after") or 10
        return _err(429, f"{what} is busy: too many searches.", details, code="rate_limited",
                    fix=f"Try again in {ra} s.", retry_after=ra)
    if status == 422:
        return _err(422, "Civitai's SFW site refused this search text.", details, code="refused_query",
                    fix="Switch the Civitai site to civitai.red in Settings, or change the words.")
    if status is None:
        return _err(502, f"Couldn't reach {what}.", details, code="network", fix="Check your connection and retry.")
    return _err(502 if (status or 0) >= 500 else status, f"{what} failed ({status}).", details, code="search_failed",
                fix="Retry in a moment.")


async def _resolve_version_link(api: CivitaiAPI, link: Dict[str, Any]) -> Dict[str, Any]:
    if link.get("model_id") or not link.get("version_id"):
        return link
    info = await asyncio.to_thread(api.get_model_version_info, link["version_id"])
    if isinstance(info, dict) and info.get("modelId"):
        link = dict(link, model_id=int(info["modelId"]))
    return link


@prompt_server.routes.get("/civicomfy/discover/search")
async def route_discover_search(request):
    bind_request(request)
    try:
        params, error = _parse_params(request)
        if error:
            return error
        host = resolve_civitai_host({"civitai_host": request.query.get("host")})
        link = detect_link(params["q"], params["source"]) if params["q"] and not params["cursor"] else None
        if link:
            if link["kind"] == "civitai":
                api = CivitaiAPI(resolve_civitai_api_key(None, request), host)
                link = await _resolve_version_link(api, link)
            return web.json_response({"link": link, "items": [], "next_cursor": None})

        if params["source"] == "hf":
            result = await asyncio.to_thread(_search_hf, resolve_hf_token(None, request), params)
            if "error" in result and "items" not in result:
                return _search_error(result, "Hugging Face search")
            return web.json_response(result)

        api = CivitaiAPI(resolve_civitai_api_key(None, request), host)
        use_rest = params["cursor"].startswith("r:")
        if not use_rest:
            result = await asyncio.to_thread(_search_v9, api, params, host)
            if "error" in result and "items" not in result:
                status = result.get("status_code")
                # The undocumented proxy failed (not a rate limit or a refused query): use the documented search.
                if status in (None, 404, 500, 502, 503, 504) or (status == 400 and not params["cursor"]):
                    log.info("[Civicomfy] Search proxy failed (%s); falling back to /api/v1/models.", status)
                    use_rest = True
                    params["cursor"] = ""
                else:
                    return _search_error(result)
        if use_rest:
            result = await asyncio.to_thread(_search_rest, api, params, host)
            if "error" in result and "items" not in result:
                return _search_error(result)
        return web.json_response(result)
    except Exception as e:
        log.exception("[Civicomfy] /civicomfy/discover/search failed")
        return _err(500, "Search failed unexpectedly.", str(e)[:300])


@prompt_server.routes.get("/civicomfy/discover/filters")
async def route_discover_filters(request):
    """Everything the filter chips need, from Civitai's live enums (cached a day)."""
    host = resolve_civitai_host({"civitai_host": request.query.get("host")})
    enums = await asyncio.to_thread(get_enums, host)
    types = [{"value": t, "label": TYPE_LABELS.get(t, t)} for t in enums.get("model_types") or [] if t not in HIDDEN_TYPES]
    order = list(TYPE_LABELS)
    types.sort(key=lambda t: order.index(t["value"]) if t["value"] in order else len(order))
    return web.json_response({
        "types": types,
        "base_models": [{"value": b, "label": b} for b in enums.get("active_base_models") or []],
        "all_base_models": enums.get("all_base_models") or [],
        "sorts": [{"value": s, "label": s} for s in SORTS],
        "periods": [{"value": k, "label": {"day": "Day", "week": "Week", "month": "Month", "year": "Year",
                                          "all": "All time"}[k]} for k in PERIODS],
        "ratings": [{"value": k, "label": v[0]} for k, v in RATINGS.items()],
        "checkpoint_types": [{"value": c, "label": c} for c in CHECKPOINT_TYPES],
        "hf_sorts": [{"value": k, "label": v} for k, v in HF_SORTS.items()],
        "runnable": runnable_info(),
        "source": enums.get("source"),
    })


# ---------------------------------------------------------------------------
# Model detail
# ---------------------------------------------------------------------------
_MAIN_FILE_TYPES = {"model", "pruned model", "diffusion model", "unet"}


def _scan(file: Dict[str, Any]) -> Dict[str, Any]:
    virus = str(file.get("virusScanResult") or "").lower()
    pickle = str(file.get("pickleScanResult") or "").lower()
    danger = virus == "danger" or pickle == "danger"
    return {"virus": file.get("virusScanResult"), "pickle": file.get("pickleScanResult"), "danger": danger,
            "message": file.get("virusScanMessage") or file.get("pickleScanMessage")}


def _quant(file: Dict[str, Any]) -> Optional[str]:
    meta = file.get("metadata") or {}
    for key in ("quantType", "quant", "quantization"):
        if meta.get(key):
            return str(meta[key])
    m = re.search(r"\b(I?Q\d(?:_[A-Z0-9]+)*|TQ\d_\d|F16|BF16)\b", str(file.get("name") or ""), re.I)
    return m.group(1).upper() if m and str(file.get("name", "")).lower().endswith(".gguf") else None


def file_entry(file: Dict[str, Any], *, version: Dict[str, Any], model_type: Optional[str], folders: List[str],
               installed_by_hash: Dict[str, dict], type_folders: Dict[str, str]) -> Dict[str, Any]:
    meta = file.get("metadata") or {}
    hashes = file.get("hashes") or {}
    sha = str(hashes.get("SHA256") or "").lower() or None
    ftype = str(file.get("type") or "Model")
    is_main = ftype.lower() in _MAIN_FILE_TYPES
    folder = type_folders.get(model_type) if is_main and model_type else None
    if not folder:
        folder = suggest_folder_for_path(str(file.get("name") or ""), ftype, version.get("baseModel"),
                                         known_folders=folders)
    size_kb = file.get("sizeKB")
    local = installed_by_hash.get(sha) if sha else None
    return {
        "id": file.get("id"), "name": file.get("name"), "type": ftype, "kind": "model" if is_main else "extra",
        "primary": bool(file.get("primary")),
        "size_bytes": int(size_kb * 1024) if isinstance(size_kb, (int, float)) else None,
        "format": meta.get("format"), "fp": meta.get("fp"), "size": meta.get("size"), "quant": _quant(file),
        "sha256": sha, "folder": folder, "scan": _scan(file),
        "installed": bool(local), "installed_path": (local or {}).get("path"),
    }


def _licence(model: Dict[str, Any]) -> List[Dict[str, Any]]:
    commercial = model.get("allowCommercialUse")
    if isinstance(commercial, str):
        commercial = [commercial] if commercial and commercial != "None" else []
    commercial = [c for c in commercial or [] if isinstance(c, str)]
    return [
        {"key": "credit", "label": "Use without crediting the creator", "allowed": bool(model.get("allowNoCredit", True))},
        {"key": "sell_images", "label": "Sell images you generate", "allowed": "Image" in commercial},
        {"key": "generation_services", "label": "Run on generation services", "allowed": "Rent" in commercial or "RentCivit" in commercial},
        {"key": "sell_model", "label": "Sell this model or merges", "allowed": "Sell" in commercial or "SellMerge" in commercial},
        {"key": "merges", "label": "Share merges of this model", "allowed": bool(model.get("allowDerivatives", True))},
        {"key": "relicense", "label": "Use different permissions on merges", "allowed": bool(model.get("allowDifferentLicense", True))},
    ]


def _image(img: Dict[str, Any]) -> Dict[str, Any]:
    is_video = img.get("type") == "video"
    url = img.get("url")
    return {"url": resize_cdn_url(url, width=450, poster=is_video), "full": resize_cdn_url(url, width=1200, poster=is_video),
            "type": "image", "video": is_video, "nsfw_level": _levels(img.get("nsfwLevel")),
            "width": img.get("width"), "height": img.get("height"), "has_meta": bool(img.get("hasMeta") or img.get("meta")),
            # Civitai's image id (the file name on its CDN when the API leaves it out): opens the image viewer
            "id": img.get("id") if isinstance(img.get("id"), int) else _image_id(url),
            "original": url if is_video else None}


def _image_id(url: Any) -> Optional[int]:
    m = re.search(r"/(\d{3,})\.[a-z0-9]+$", str(url or ""), re.I)
    return int(m.group(1)) if m else None


def _version_gating(summary: Dict[str, Any], full: Optional[Dict[str, Any]], model: Dict[str, Any]) -> Dict[str, Any]:
    paid = refusals.paid_flags((full or {}).get("paidAccess") or summary.get("paidAccess"))
    ea = summary.get("earlyAccessDeadline") or (full or {}).get("earlyAccessDeadline")
    if not paid["early_access"] and ea and _future(ea):
        paid["early_access"] = {"ends_at": ea}
    usage = str((full or {}).get("usageControl") or summary.get("usageControl") or "Download")
    return {
        "early_access": paid["early_access"], "paid": paid["paid"],
        "generation_only": usage not in ("Download", ""), "usage_control": usage,
        "archived": str(model.get("mode") or "").lower() in ("archived", "takendown"),
        "availability": summary.get("availability"), "status": summary.get("status"),
    }


def build_detail(api: CivitaiAPI, model_id: int, version_id: Optional[int], host: str) -> Dict[str, Any]:
    """SYNC. The detail document (raises CivitaiLookupError)."""
    model = api.get_model_info(model_id)
    _raise_for_api_error(model, f"Model {model_id}")
    summaries = [v for v in model.get("modelVersions") or [] if isinstance(v, dict)]
    if not summaries:
        if str(model.get("mode") or "").lower() in ("archived", "takendown"):
            raise CivitaiLookupError(410, "Archived: the creator archived this model, so its files can't be downloaded.")
        raise CivitaiLookupError(404, "This model has no published versions.")
    selected = next((v for v in summaries if version_id and v.get("id") == version_id), None)
    if selected is None:
        selected = next((v for v in summaries if v.get("status") == "Published"), summaries[0])
    full = api.get_model_version_info(int(selected["id"]))
    if isinstance(full, dict) and "error" in full and "status_code" in full:
        log.info("Version %s details unavailable (%s); using the model summary.", selected.get("id"), full.get("status_code"))
        full = dict(selected)

    folders = get_model_folders()
    type_folders = get_civitai_type_to_folder() or {}
    files_src = [f for f in full.get("files") or selected.get("files") or [] if isinstance(f, dict)]
    shas = [str((f.get("hashes") or {}).get("SHA256") or "").lower() for f in files_src]
    installed_by_hash: Dict[str, dict] = {}
    try:
        from ...library import index as LI
        installed_by_hash = {k.lower(): v for k, v in (LI.lookup_hashes([s for s in shas if s]) or {}).items()}
    except Exception:
        pass
    files = [file_entry(f, version=full, model_type=model.get("type"), folders=folders,
                        installed_by_hash=installed_by_hash, type_folders=type_folders) for f in files_src]
    installed_versions = _installed_versions(v.get("id") for v in summaries)
    creator = model.get("creator") or {}
    stats = model.get("stats") or {}
    images = [_image(i) for i in (full.get("images") or selected.get("images") or []) if isinstance(i, dict) and i.get("url")]
    version_list = []
    for v in summaries:
        g = _version_gating(v, full if v.get("id") == selected.get("id") else None, model)
        version_list.append({
            "id": v.get("id"), "name": v.get("name"), "base_model": v.get("baseModel"),
            "published_at": v.get("publishedAt"), "status": v.get("status"),
            "early_access": g["early_access"], "paid": g["paid"],
            "installed": int(v.get("id") or 0) in installed_versions,
            "downloads": (v.get("stats") or {}).get("downloadCount"),
        })
    vid = int(selected["id"])
    return {
        "model": {
            "id": model.get("id"), "name": model.get("name"),
            "type": TYPE_LABELS.get(model.get("type"), model.get("type")), "civitai_type": model.get("type"),
            "creator": {"username": creator.get("username"), "image": creator.get("image")},
            "description": model.get("description"), "tags": [t for t in model.get("tags") or [] if isinstance(t, str)],
            "nsfw": bool(model.get("nsfw")), "nsfw_level": _levels(model.get("nsfwLevel")), "poi": bool(model.get("poi")),
            "mode": model.get("mode"), "availability": model.get("availability"),
            "stats": {"downloads": stats.get("downloadCount"), "likes": stats.get("thumbsUpCount"),
                      "rating": stats.get("rating"), "rating_count": stats.get("ratingCount"),
                      "comments": stats.get("commentCount")},
            "licence": _licence(model), "supports_generation": bool(model.get("supportsGeneration")),
            "url": f"https://{host}/models/{model.get('id')}",
        },
        "versions": version_list,
        "version": {
            "id": vid, "name": full.get("name") or selected.get("name"), "base_model": full.get("baseModel"),
            "base_model_type": full.get("baseModelType"), "air": full.get("air"),
            "published_at": full.get("publishedAt") or selected.get("publishedAt"), "updated_at": full.get("updatedAt"),
            "description": full.get("description"), "trained_words": [w for w in full.get("trainedWords") or [] if isinstance(w, str)],
            "files": files, "images": images, "gating": _version_gating(selected, full, model),
            "installed": vid in installed_versions,
            "stats": {"downloads": (full.get("stats") or {}).get("downloadCount"),
                      "rating": (full.get("stats") or {}).get("rating")},
            "url": f"https://{host}/models/{model.get('id')}?modelVersionId={vid}",
        },
        "host": host,
    }


@prompt_server.routes.get("/civicomfy/discover/model/{model_id}")
async def route_discover_model(request):
    bind_request(request)
    model_id = _int(request.match_info.get("model_id"))
    if not model_id:
        return _err(400, "Invalid model id")
    version_id = _int(request.query.get("version"))
    host = resolve_civitai_host({"civitai_host": request.query.get("host")})
    key = resolve_civitai_api_key(None, request)
    api = CivitaiAPI(key, host)
    try:
        detail = await asyncio.to_thread(build_detail, api, model_id, version_id, host)
    except CivitaiLookupError as e:
        r = refusals.classify(e.status, str(e.details or e.message), page_url=f"https://{host}/models/{model_id}",
                              retry_after=e.retry_after, has_key=bool(key))
        return _err(e.status, r.message if e.status in (404, 410, 429, 451) else e.message, e.details,
                    code=r.code, fix=r.fix, action=r.action, retry_after=e.retry_after)
    except Exception as e:
        log.exception("[Civicomfy] discover/model failed")
        return _err(500, "Couldn't load this model.", str(e)[:300])
    detail["has_key"] = bool(key)
    return web.json_response(detail)


# ---------------------------------------------------------------------------
# Precheck before queueing
# ---------------------------------------------------------------------------
def _paid_not_ea(r: "refusals.Refusal", mini: Dict[str, Any], page: Optional[str]) -> "refusals.Refusal":
    """Civitai answers permanent Paid access with the same 403 "Early Access" body, minus the deadline."""
    if r.code == refusals.EARLY_ACCESS and not r.deadline and not mini.get("earlyAccessEndsAt"):
        return refusals.classify(403, "You do not have access to download this file", page_url=page, has_key=True)
    return r


def precheck(api: CivitaiAPI, version_id: int, file_id: Optional[int], usage_control: Optional[str],
             has_key: bool, host: str, model_id: Optional[int] = None) -> Dict[str, Any]:
    """SYNC. {"ok": True, ...} or {"ok": False, code, message, fix, action, ...}. Never starts a download."""
    page = (f"https://{host}/models/{model_id}?modelVersionId={version_id}" if model_id
            else f"https://{host}/model-versions/{version_id}")
    mini = api.get_version_mini(version_id)
    if isinstance(mini, dict) and "error" in mini and "status_code" in mini:
        status = mini.get("status_code")
        if status is None or (status or 0) >= 500:
            return {"ok": True, "checked": False, "note": "Couldn't check with Civitai; the download will try anyway."}
        r = refusals.classify(status, str(mini.get("details") or ""), page_url=page,
                              retry_after=mini.get("retry_after"), has_key=has_key)
        return {"ok": False, **r.to_dict()}
    mini = mini or {}
    model_page = page
    # mini doesn't always flag gated versions (checkPermission is missing on some paid ones), so read the
    # version's paidAccess (and usageControl) from REST too.
    full = api.get_model_version_info(version_id) if hasattr(api, "get_model_version_info") else None
    if isinstance(full, dict) and not ("error" in full and "status_code" in full):
        usage_control = usage_control or full.get("usageControl")
        gate = refusals.paid_flags(full.get("paidAccess"))
    else:
        gate = {"paid": False, "early_access": None}
    gated = gate["paid"] or bool(gate["early_access"])
    if gated and not mini.get("earlyAccessEndsAt") and gate["early_access"]:
        mini = dict(mini, earlyAccessEndsAt=gate["early_access"]["ends_at"])
    r = refusals.from_mini(mini, has_key=has_key, page_url=model_page, usage_control=usage_control)
    if r is not None:
        return {"ok": False, **r.to_dict()}
    if gated and not has_key:
        r = (refusals.classify(403, f"Early Access deadline: {gate['early_access']['ends_at']}", page_url=model_page, has_key=False)
             if gate["early_access"] else
             refusals.classify(403, "You do not have access to download this file", page_url=model_page, has_key=False))
        return {"ok": False, **r.to_dict()}
    if (refusals.needs_access_probe(mini) or gated) and has_key:
        probe = api.probe_download(version_id, file_id)
        if probe.get("ok") is False:
            r = refusals.classify(probe.get("status"), probe.get("body") or "", page_url=model_page,
                                  retry_after=probe.get("retry_after"), has_key=has_key)
            r = _paid_not_ea(r, mini, model_page)
            if gate["paid"] and r.code == refusals.EARLY_ACCESS:
                r = refusals.classify(403, "You do not have access to download this file", page_url=model_page, has_key=True)
            if r.code == refusals.SCOPE:
                try:
                    from ...api import civitai_key as K
                    K.note_response(None, "download", 403, probe.get("body") or "")
                except Exception:
                    pass
            return {"ok": False, **r.to_dict()}
    return {"ok": True, "checked": True, "air": mini.get("air"), "file_name": mini.get("fileName"),
            "early_access_ends_at": mini.get("earlyAccessEndsAt"),
            "bought": bool(refusals.needs_access_probe(mini) or gated) and has_key}


@prompt_server.routes.post("/civicomfy/discover/precheck")
async def route_discover_precheck(request):
    bind_request(request)
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    version_id = _int(data.get("version_id"))
    if not version_id:
        return _err(400, "Missing 'version_id'")
    file_id = _int(data.get("file_id"))
    host = resolve_civitai_host(data)
    key = resolve_civitai_api_key(None, request)
    api = CivitaiAPI(key, host)
    result = await asyncio.to_thread(precheck, api, version_id, file_id, data.get("usage_control"), bool(key), host,
                                     _int(data.get("model_id")))
    return web.json_response(result)
