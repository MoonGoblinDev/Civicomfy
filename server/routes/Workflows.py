# ================================================
# File: server/routes/Workflows.py
# ================================================
"""ComfyUI workflows from Civitai / Hugging Face (and the canvas):

POST /civicomfy/workflow/inspect  -- fetch + extract + parse + "what does this workflow need" (W2)
POST /civicomfy/workflow/save     -- save workflows into the requesting user's workflows folder (W3)
POST /civicomfy/workflow/content  -- the parsed workflow JSON by id, to open it on the canvas (W4)

Sources (W1): {"source": "civitai", "model_version_id", "file_id"?} | {"source": "hf", "repo", "revision", "path"}
| {"source": "graph", "workflow": {...}, "name"?} (graph: analysed only, never saved).
Raw URLs are never accepted from the client: Civitai files come from the version's own download URLs, HF files
from the validated repo/revision/path.
"""
import asyncio
import concurrent.futures
import json
import logging
import os
import re
import tempfile
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

from aiohttp import web

import server  # ComfyUI server instance
from ..utils import (
    bind_request,
    CivitaiLookupError,
    get_request_json,
    resolve_civitai_api_key,
    resolve_civitai_host,
)
from ...api.civitai import CivitaiAPI, is_civitai_host
from ...config import ALLOWED_MODEL_EXTENSIONS
from ...utils import workflows as W
from ...utils.helpers import (
    find_installed,
    get_model_folders,
    gguf_support_installed,
    resolve_model_type_folder,
    sanitize_filename,
    suggest_folder_for_path,
)
from ._download_common import ItemError, as_bool, optional_int
from .DownloadFiles import resolve_hf_token, validate_hf_ref, hf_resolve_url

try:
    from ..utils import _raise_for_api_error
except Exception:  # pragma: no cover
    def _raise_for_api_error(result, what):
        if not isinstance(result, dict) or ("error" in result and "status_code" in result):
            raise CivitaiLookupError(502, f"Could not load {what} from Civitai.")

try:
    from ...api import huggingface as hf_api
except Exception:  # pragma: no cover
    hf_api = None

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance

_ID_RE = re.compile(r"^wf_[0-9a-f]{24}$")
_MAX_IDS = 64
_NET_LOOKUPS = 24          # HF HEAD / Civitai version lookups per inspect (missing models only)
_NET_DEADLINE = 30.0       # seconds for all of them together
_MAIN_FOLDERS = ("diffusion_models", "checkpoints")


def _err(status: int, error: str, details=None, **extra):
    body = {"error": error, "details": details if details is not None else error, "status_code": status}
    body.update({k: v for k, v in extra.items() if v is not None})
    headers = {"Retry-After": str(extra["retry_after"])} if status == 429 and extra.get("retry_after") else None
    return web.json_response(body, status=status, headers=headers)


# ===========================================================================
# Sources
# ===========================================================================
def parse_source(data: Dict[str, Any], *, allow_graph: bool = True) -> Dict[str, Any]:
    """Validated W1 source with a cache key. Raises ItemError(400)."""
    source = str(data.get("source") or "").strip().lower()
    if source == "civitai":
        vid = optional_int(data.get("model_version_id"), "model_version_id")
        fid = optional_int(data.get("file_id"), "file_id")
        if not vid:
            raise ItemError(400, "Missing 'model_version_id'")
        return {"source": "civitai", "model_version_id": vid, "file_id": fid,
                "key": f"civitai:{vid}:{fid or '*'}"}
    if source in ("hf", "huggingface"):
        ref = validate_hf_ref(data.get("repo"), data.get("revision"), data.get("path"))
        if not ref["path"].lower().endswith((".json", ".zip")):
            raise ItemError(400, "Not a workflow file", "Hugging Face workflows must be .json or .zip files.")
        return {"source": "hf", **ref, "key": f"hf:{ref['repo']}@{ref['revision']}:{ref['path']}"}
    if source == "graph":
        if not allow_graph:
            raise ItemError(400, "The canvas workflow isn't saved here",
                            "Use ComfyUI's own Save for the workflow that is open on the canvas.")
        wf = data.get("workflow")
        if not isinstance(wf, dict):
            raise ItemError(400, "Missing 'workflow'", "Send the workflow JSON object.")
        name = data.get("name")
        name = name.strip()[:200] if isinstance(name, str) and name.strip() else "current workflow"
        return {"source": "graph", "workflow": wf, "name": name, "key": "graph"}
    raise ItemError(400, "Unknown 'source'", "Use 'civitai', 'hf' or 'graph'.")


def _stem(filename: str) -> str:
    base = os.path.basename(str(filename or "").replace("\\", "/"))
    stem, ext = os.path.splitext(base)
    return (stem if ext.lower() in (".json", ".zip") else base).strip() or "workflow"


def _fetch_civitai_files(api: CivitaiAPI, api_key: Optional[str], vid: int, fid: Optional[int]
                         ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """SYNC. [{"filename", "data" | None, "error" | None, "status"?}] for the version's workflow file(s)."""
    info = api.get_model_version_info(vid)
    _raise_for_api_error(info, f"Version {vid}")
    model = info.get("model") if isinstance(info.get("model"), dict) else {}
    model_type = model.get("type") if isinstance(model.get("type"), str) else None
    files = [f for f in info.get("files") or [] if isinstance(f, dict)]
    if fid:
        chosen = [f for f in files if optional_int_safe(f.get("id")) == fid]
        if not chosen:
            raise ItemError(404, "File not found", f"File {fid} is not part of version {vid}.")
        if not str(chosen[0].get("name") or "").lower().endswith((".json", ".zip")):
            raise ItemError(400, "Not a workflow file", "Only .json and .zip files can contain ComfyUI workflows.")
    else:
        chosen = [f for f in files if W.is_workflow_file(f, model_type)]
        if not chosen:
            raise ItemError(404, "No workflow files", f"Version {vid} has no .json or .zip workflow files.")
    meta = {"model_name": model.get("name"), "version_name": info.get("name"), "model_type": model_type,
            "base_model": info.get("baseModel")}
    out = []
    jobs = []
    for f in chosen[:W.MAX_WORKFLOW_FILES_PER_VERSION]:
        name = str(f.get("name") or f"version_{vid}_file_{f.get('id')}.json")
        cap = W.MAX_ZIP_BYTES if name.lower().endswith(".zip") else W.MAX_WORKFLOW_BYTES
        entry = {"filename": name, "data": None, "error": None, "status": None}
        out.append(entry)
        url = f.get("downloadUrl")
        if not isinstance(url, str) or not url.startswith("https://") or not is_civitai_host(url):
            entry["error"], entry["status"] = "No download URL for this file on Civitai", 404
            continue
        size_kb = f.get("sizeKB")
        if isinstance(size_kb, (int, float)) and size_kb * 1024 > cap:
            entry["error"], entry["status"] = f"Too large ({int(size_kb // 1024)} MB)", 413
            continue
        jobs.append((entry, url, cap))

    def download(entry, url, cap):
        try:
            entry["data"], _cd = W.fetch_capped(url, cap, civitai_key=api_key)
        except W.WorkflowError as e:
            entry["error"], entry["status"], entry["retry_after"] = e.details or e.message, e.status, e.retry_after
            entry["message"] = e.message

    if len(jobs) == 1:
        download(*jobs[0])
    elif jobs:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(jobs))) as pool:
            for fut in [pool.submit(download, *job) for job in jobs]:
                fut.result()
    if len(chosen) > W.MAX_WORKFLOW_FILES_PER_VERSION:
        meta["truncated"] = len(chosen)
    return out, meta


def optional_int_safe(value) -> Optional[int]:
    try:
        return optional_int(value, "id")
    except ItemError:
        return None


def _fetch_hf_file(src: Dict[str, Any], hf_token: Optional[str]) -> List[Dict[str, Any]]:
    cap = W.MAX_ZIP_BYTES if src["path"].lower().endswith(".zip") else W.MAX_WORKFLOW_BYTES
    entry = {"filename": src["path"].rsplit("/", 1)[-1], "data": None, "error": None, "status": None}
    try:
        entry["data"], _cd = W.fetch_capped(hf_resolve_url(src["repo"], src["revision"], src["path"]), cap,
                                            hf_token=hf_token)
    except W.WorkflowError as e:
        entry["error"], entry["status"], entry["retry_after"] = e.details or e.message, e.status, e.retry_after
        entry["message"] = e.message
    return [entry]


def _cache_documents(source_key: str, kind: str, fetched: List[Dict[str, Any]]
                     ) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Extract + parse fetched files, cache every valid workflow. Returns (workflow results, warnings)."""
    results: List[Dict[str, Any]] = []
    warnings: List[str] = []
    for f in fetched:
        if f.get("data") is None:
            results.append({"id": None, "name": _stem(f["filename"]), "filename": f["filename"], "size": None,
                            "format": None, "node_count": 0, "error": f.get("error") or "Download failed",
                            "_status": f.get("status"), "_retry_after": f.get("retry_after"),
                            "_message": f.get("message")})
            continue
        try:
            members, warn = W.extract_workflow_files(f["filename"], f["data"])
        except W.WorkflowError as e:
            results.append({"id": None, "name": _stem(f["filename"]), "filename": f["filename"], "size": len(f["data"]),
                            "format": None, "node_count": 0, "error": e.details or e.message, "_status": e.status,
                            "_message": e.message})
            continue
        warnings.extend(warn)
        for m in members:
            member_key = (f["filename"] + "!" + m["member"]) if m["member"] else f["filename"]
            display = m["filename"] if not m["member"] else f"{f['filename']} › {m['member']}"
            name = _stem(m["filename"])
            if m.get("error") or m.get("data") is None:
                results.append({"id": None, "name": name, "filename": display, "size": None, "format": None,
                                "node_count": 0, "error": m.get("error") or "Could not read"})
                continue
            try:
                doc, fmt, wrapped = W.parse_workflow(m["data"])
            except W.WorkflowError as e:
                results.append({"id": None, "name": name, "filename": display, "size": len(m["data"]),
                                "format": None, "node_count": 0, "error": e.message})
                continue
            if wrapped:
                stored = json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8")
            else:
                stored = m["data"][3:] if m["data"][:3] == b"\xef\xbb\xbf" else m["data"]
            wid = W.workflow_id(source_key, member_key, stored)
            W.CACHE.put(wid, {"name": name, "filename": display, "format": fmt, "data": stored, "kind": kind,
                              "source_key": source_key})
            results.append({"id": wid, "name": name, "filename": display, "size": len(stored), "format": fmt,
                            "node_count": W.node_count(doc, fmt), "error": None, "_doc": doc})
    return results, warnings


def load_source(src: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
    """SYNC (network). {"workflows": [result + "_doc"], "warnings": [...], "meta": {...}} for a civitai / hf / graph
    source; every valid workflow is cached (and the source's id list too, so save/content don't refetch)."""
    if src["source"] == "graph":
        try:
            raw = json.dumps(src["workflow"], ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError, RecursionError):
            raise ItemError(400, "Invalid workflow", "The workflow could not be serialized as JSON.")
        if len(raw) > W.MAX_WORKFLOW_BYTES:
            raise ItemError(413, "Workflow too large", "The workflow is larger than 20 MB.")
        try:
            doc, fmt, _wrapped = W.classify_workflow(src["workflow"])
        except W.WorkflowError as e:
            raise ItemError(422, e.message, e.details)
        wid = W.workflow_id("graph", src["name"], raw)
        W.CACHE.put(wid, {"name": src["name"], "filename": None, "format": fmt, "data": raw, "kind": "graph",
                          "source_key": "graph"})
        return {"workflows": [{"id": wid, "name": src["name"], "filename": None, "size": len(raw), "format": fmt,
                               "node_count": W.node_count(doc, fmt), "error": None, "_doc": doc}],
                "warnings": [], "meta": {}}

    cached = W.CACHE.get_source(src["key"])
    if cached is not None:
        out = []
        for r in cached["workflows"]:
            r = dict(r)
            if r.get("id"):
                entry = W.CACHE.get(r["id"])
                if entry is None:
                    cached = None
                    break
                try:
                    r["_doc"] = W.parse_workflow(entry["data"])[0]
                except W.WorkflowError:
                    cached = None
                    break
            out.append(r)
        if cached is not None:
            return {"workflows": out, "warnings": list(cached.get("warnings") or []), "meta": cached.get("meta") or {}}

    if src["source"] == "civitai":
        api_key = resolve_civitai_api_key(data)
        api = CivitaiAPI(api_key, host=resolve_civitai_host(data))
        fetched, meta = _fetch_civitai_files(api, api_key, src["model_version_id"], src["file_id"])
    else:
        fetched, meta = _fetch_hf_file(src, resolve_hf_token(data)), {}
    results, warnings = _cache_documents(src["key"], src["source"], fetched)
    if meta.get("truncated"):
        warnings.append(f"This version has {meta['truncated']} workflow files; only the first "
                        f"{W.MAX_WORKFLOW_FILES_PER_VERSION} were loaded.")
    if any(r["id"] for r in results):
        W.CACHE.put_source(src["key"], {
            "ids": [r["id"] for r in results if r["id"]],
            "workflows": [{k: v for k, v in r.items() if k != "_doc"} for r in results],
            "warnings": warnings, "meta": meta})
    return {"workflows": results, "warnings": warnings, "meta": meta}


# ===========================================================================
# Analysis
# ===========================================================================
def _installed_path(folder: Optional[str], name: str) -> Optional[str]:
    if folder:
        try:
            import folder_paths  # ComfyUI
            p = folder_paths.get_full_path(folder, name)
            if p and os.path.isfile(p):
                return p
        except Exception:
            pass
        try:
            return find_installed(folder, name)
        except Exception:
            return None
    return None


def _source_from_catalog(v: Dict[str, Any]) -> Dict[str, Any]:
    return {"kind": "catalog", "variant_id": v.get("id"), "label": W.catalog_source_label(v.get("source")),
            "size": v.get("size") if isinstance(v.get("size"), int) else None,
            "folder": v.get("folder") if isinstance(v.get("folder"), str) else None,
            "_hf": (v.get("source") or {}).get("repo"), "_path": (v.get("source") or {}).get("path")}


def _link_source(conv: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if conv["kind"] == "hf":
        try:
            ref = validate_hf_ref(conv["repo"], conv["revision"], conv["path"])
        except ItemError:
            return None
        return {"kind": "hf", "repo": ref["repo"], "revision": ref["revision"], "path": ref["path"],
                "label": f"Hugging Face ({ref['repo']})", "size": None}
    if conv["kind"] == "civitai":
        return {"kind": "civitai", "model_version_id": conv.get("model_version_id"), "file_id": conv.get("file_id"),
                "label": "Civitai", "size": None, "_model_id": conv.get("model_id")}
    return {"kind": "link", "url": conv["url"], "label": conv.get("label") or "Link"}


def _refine_sources(models: List[Dict[str, Any]], api_key: Optional[str], civitai_host: str,
                    hf_token: Optional[str], warnings: List[str]) -> None:
    """SYNC (network, bounded). Sizes / file ids for link sources of missing models."""
    jobs = []
    for m in models:
        if m.get("installed"):
            continue
        for s in m["sources"]:
            if s["kind"] in ("hf", "civitai") and len(jobs) < _NET_LOOKUPS:
                jobs.append((m, s))
    if not jobs:
        return
    api = CivitaiAPI(api_key, host=civitai_host)
    version_cache: Dict[int, Any] = {}

    def run(m, s):
        if s["kind"] == "hf":
            if hf_api is None:
                return
            try:
                info = hf_api.HuggingFaceAPI(hf_token).file_info(s["repo"], s["revision"], s["path"]) or {}
            except Exception as exc:
                status = getattr(exc, "status", None)
                if status == 404:
                    s["_drop"] = True
                    warnings.append(f"The download link in the workflow for {W.model_basename(m['name'])} is broken (404).")
                elif status in (401, 403):
                    s["gated"] = True
                    s["label"] += " (gated: needs a token / accepted license)"
                return
            if isinstance(info.get("size"), int):
                s["size"] = info["size"]
            new_repo = info.get("repo")
            if isinstance(new_repo, str) and new_repo != s["repo"]:
                try:
                    validate_hf_ref(new_repo, s["revision"], s["path"])
                    s["repo"] = new_repo
                    s["label"] = f"Hugging Face ({new_repo})"
                except ItemError:
                    pass
            return
        # civitai
        vid = s.get("model_version_id")
        if not vid and s.get("_model_id"):
            mi = api.get_model_info(s["_model_id"])
            if isinstance(mi, dict) and not ("error" in mi and "status_code" in mi):
                versions = [v for v in mi.get("modelVersions") or [] if isinstance(v, dict)]
                pick = next((v for v in versions if v.get("status") == "Published"), versions[0] if versions else None)
                vid = optional_int_safe((pick or {}).get("id"))
                s["model_version_id"] = vid
        if not vid:
            s["_drop"] = True
            return
        info = version_cache.get(vid)
        if info is None:
            info = api.get_model_version_info(vid)
            version_cache[vid] = info
        if not isinstance(info, dict) or ("error" in info and "status_code" in info):
            if isinstance(info, dict) and info.get("status_code") == 404:
                s["_drop"] = True
            return
        files = [f for f in info.get("files") or [] if isinstance(f, dict)]
        base = W.model_basename(m["name"]).lower()
        f = None
        if s.get("file_id"):
            f = next((x for x in files if optional_int_safe(x.get("id")) == s["file_id"]), None)
        f = f or next((x for x in files if str(x.get("name") or "").lower() == base), None)
        if f is None:
            # No file named like the model: only accept the version's single model-like file, never a guess
            # among several (download_files would otherwise fetch the version's primary file).
            model_like = [x for x in files
                          if os.path.splitext(str(x.get("name") or ""))[1].lower() in ALLOWED_MODEL_EXTENSIONS
                          and str(x.get("type") or "Model") not in ("Training Data", "Archive", "Config", "Workflow")]
            if len(model_like) == 1:
                f = model_like[0]
        if info.get("modelId"):
            s["_model_id"] = info.get("modelId")
        if f:
            s["file_id"] = optional_int_safe(f.get("id"))
            if isinstance(f.get("sizeKB"), (int, float)):
                s["size"] = int(f["sizeKB"] * 1024)
        model = info.get("model") if isinstance(info.get("model"), dict) else {}
        label = " / ".join(str(x) for x in (model.get("name"), info.get("name")) if x)
        if label:
            s["label"] = f"Civitai ({label[:120]})"

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)
    try:
        futures = [pool.submit(run, m, s) for m, s in jobs]
        done, _pending = concurrent.futures.wait(futures, timeout=_NET_DEADLINE)
        for fut in done:
            exc = fut.exception()
            if exc is not None:
                logger.info("[Civicomfy] workflow source lookup failed: %s", exc.__class__.__name__)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    # A Civitai source is only downloadable once we know the exact file. Unresolved ones (several candidate files,
    # lookup failed or timed out) become a link to the model page, where the user can pick the file.
    for _m, s in jobs:
        if s["kind"] == "civitai" and not s.get("_drop") and not s.get("file_id"):
            vid, mid = s.get("model_version_id"), s.get("_model_id")
            if mid:
                url = f"https://{civitai_host}/models/{mid}" + (f"?modelVersionId={vid}" if vid else "")
            elif vid:
                url = f"https://{civitai_host}/model-versions/{vid}"
            else:
                s["_drop"] = True
                continue
            s.clear()
            s.update({"kind": "link", "url": url, "label": "Civitai page (pick the file there)"})


def _workflow_companions(models: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Catalog companions for the families of the workflow's main diffusion models, minus what it loads."""
    cat = W._catalog_module()
    if cat is None:
        return []
    try:
        from .Companions import _companion_entries
    except Exception:
        return []
    families: "OrderedDict[str, str]" = OrderedDict()
    for m in models:
        if m.get("folder") != "diffusion_models":
            continue  # checkpoints carry their own VAE / text encoder
        base = W.model_basename(m["name"])
        try:
            hit = cat.find_family_for_file(base)
        except Exception:
            hit = None
        fam = hit.get("family") if isinstance(hit, dict) else None
        if not isinstance(fam, dict) or hit.get("role") != "main" or fam.get("self_contained"):
            continue
        if fam.get("id"):
            families.setdefault(fam["id"], base)
    if not families:
        return []
    comps, seen = [], set()
    for fid, fname in families.items():
        try:
            for c in cat.get_companions_for_family(fid, "", fname) or []:
                if isinstance(c, dict) and c.get("key") not in seen:
                    seen.add(c.get("key"))
                    comps.append(c)
        except Exception:
            logger.debug("[Civicomfy] companions for %s failed", fid, exc_info=True)
    version_files = [{"name": W.model_basename(m["name"]), "folder": m.get("folder"), "required": False,
                      "_main": m.get("folder") in _MAIN_FOLDERS} for m in models]
    exclude = {W.model_basename(m["name"]).lower() for m in models}
    try:
        return _companion_entries(comps, embedded_roles=set(), version_files=version_files, exclude_names=exclude)
    except Exception:
        logger.exception("[Civicomfy] workflow companions failed")
        return []


def analyse(docs: List[Tuple[str, Dict[str, Any], str]], data: Dict[str, Any], *, network: bool = True
            ) -> Dict[str, Any]:
    """SYNC. models / missing_nodes / companions / warnings for parsed workflows [(id, doc, format)]."""
    warnings: List[str] = []
    resolver = W.default_resolver()
    folders = get_model_folders()
    walkers = [(wid, W.walk_workflow(doc, fmt, resolver)) for wid, doc, fmt in docs]
    models = W.merge_refs(walkers, folder_guess=lambda n: suggest_folder_for_path(n, known_folders=folders))
    catalog = W.catalog_variants_by_filename()

    for m in models:
        base = W.model_basename(m["name"])
        folder = m["folder"]
        path = _installed_path(folder, m["name"])
        if path is None and folder is None:
            for f in folders:
                path = _installed_path(f, m["name"])
                if path:
                    m["folder"] = folder = f
                    m["folder_guessed"] = True
                    break
        m["installed"] = bool(path)
        m["installed_path"] = path
        m["filename"] = base
        sub = m["name"].rsplit("/", 1)[0] if "/" in m["name"] else ""
        m["subdir"] = sub
        sources: List[Dict[str, Any]] = [_source_from_catalog(v) for v in catalog.get(base.lower()) or []]
        if m.get("url"):
            conv = W.convert_model_url(m["url"], base)
            link = _link_source(conv) if conv else None
            if link and not (link["kind"] == "hf" and any(
                    s.get("_hf") == link["repo"] and s.get("_path") == link["path"] for s in sources)):
                sources.append(link)
        m["sources"] = sources
        m["search_hint"] = W.search_hint(base)

    if network:
        _refine_sources(models, resolve_civitai_api_key(data), resolve_civitai_host(data),
                        resolve_hf_token(data), warnings)

    unplaced = 0
    folder_set = set(folders)
    civitai_host = resolve_civitai_host(data)
    for m in models:
        # A workflow link may point at the same Hugging Face file as a catalog variant, often under an old repo
        # name that the lookup above has just resolved: keep the catalog entry only.
        catalog_files = {(s.get("_hf"), s.get("_path")) for s in m["sources"] if s["kind"] == "catalog"}
        for s in m["sources"]:
            if s["kind"] == "hf" and (s.get("repo"), s.get("path")) in catalog_files:
                s["_drop"] = True
        for s in m["sources"]:
            # Without an exact file id a Civitai source would download the version's primary file: link instead.
            if s["kind"] == "civitai" and not s.get("file_id") and not s.get("_drop"):
                vid = s.get("model_version_id")
                if not vid:
                    s["_drop"] = True
                    continue
                s.clear()
                s.update({"kind": "link", "url": f"https://{civitai_host}/model-versions/{vid}",
                          "label": "Civitai page (pick the file there)"})
        m["sources"] = [{k: v for k, v in s.items() if not k.startswith("_")} for s in m["sources"]
                        if not s.get("_drop")]
        # Size in bytes of the first downloadable source that knows it (the UI's default pick).
        m["size"] = next((s["size"] for s in m["sources"] if s["kind"] in ("catalog", "hf", "civitai")
                          and isinstance(s.get("size"), int) and s["size"] > 0), None)
        valid_folder = bool(m["folder"]) and (m["folder"] in folder_set or bool(resolve_model_type_folder(m["folder"])))
        if m["installed"]:
            m["status"] = "installed"
        elif valid_folder and any(s["kind"] in ("catalog", "hf", "civitai") for s in m["sources"]):
            m["status"] = "downloadable"
        else:
            m["status"] = "unknown"
            if m["folder"] and not valid_folder:
                warnings.append(f"{m['filename']} goes into models/{m['folder']}, which this ComfyUI doesn't have "
                                "(a custom node that is not installed may add it).")
            if not m["folder"]:
                unplaced += 1
        m.pop("url", None)
    if unplaced:
        warnings.append(f"Couldn't tell which folder {unplaced} model file(s) belong in; they are listed as unknown.")

    if any(m["name"].lower().endswith(".gguf") for m in models) and not gguf_support_installed():
        warnings.append("This workflow uses GGUF models: install the ComfyUI-GGUF custom node to load them.")

    available = resolver.real.node_types() if resolver.real is not None else None
    if available is None:
        warnings.append("Custom nodes could not be checked (ComfyUI's node list isn't available).")
    missing = W.missing_node_types([w for _wid, w in walkers], available)
    companions = _workflow_companions(models)
    return {"models": models, "missing_nodes": missing, "companions": companions, "warnings": warnings}


# ===========================================================================
# Routes
# ===========================================================================
def _strip_private(r: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in r.items() if not k.startswith("_")}


def _all_failed_response(results: List[Dict[str, Any]]):
    """When nothing could be downloaded and every failure has the same HTTP status, answer with it."""
    statuses = {r.get("_status") for r in results}
    if results and all(r["id"] is None for r in results) and len(statuses) == 1:
        status = statuses.pop()
        if isinstance(status, int) and 400 <= status <= 599 and status != 422:
            first = results[0]
            return _err(status, first.get("_message") or first["error"], first["error"],
                        retry_after=first.get("_retry_after"))
    return None


@prompt_server.routes.post("/civicomfy/workflow/inspect")
async def route_workflow_inspect(request):
    bind_request(request)
    try:
        try:
            data = await get_request_json(request)
        except web.HTTPException as http_err:
            return _err(http_err.status, http_err.reason or "Invalid request")
        if not isinstance(data, dict):
            return _err(400, "Invalid request body", "Expected a JSON object")
        if data.get("probe") is True:  # the UI checks at startup that workflow support is installed
            return web.json_response({"workflow_support": True})
        try:
            src = parse_source(data)
            loaded = await asyncio.to_thread(load_source, src, data)
        except ItemError as e:
            return _err(e.status, e.message, e.details, retry_after=e.retry_after)
        except CivitaiLookupError as e:
            return e.to_response() if hasattr(e, "to_response") else _err(e.status, e.message, e.details)

        results = loaded["workflows"]
        failed = _all_failed_response(results)
        if failed is not None:
            return failed
        docs = [(r["id"], r["_doc"], r["format"]) for r in results if r.get("id") and r.get("_doc") is not None]
        analysis = await asyncio.to_thread(analyse, docs, data, network=True) if docs else \
            {"models": [], "missing_nodes": [], "companions": [], "warnings": []}
        warnings = list(loaded.get("warnings") or []) + analysis["warnings"]
        if docs and any(r.get("format") == "api" for r in results if r.get("id")):
            warnings.append("API-format workflow: it can be analysed and opened on the canvas, but it has no layout.")
        meta = loaded.get("meta") or {}
        return web.json_response({
            "workflows": [_strip_private(r) for r in results],
            "models": analysis["models"],
            "missing_nodes": analysis["missing_nodes"],
            "companions": analysis["companions"],
            "warnings": list(dict.fromkeys(warnings)),
            "source": {k: v for k, v in src.items() if k not in ("workflow", "key")},
            "meta": {k: v for k, v in meta.items() if k != "truncated"},
        })
    except Exception as e:
        logger.exception("[Civicomfy] Unhandled error in /civicomfy/workflow/inspect")
        return _err(500, "Internal Server Error", f"An unexpected error occurred: {e}")


# ---------------------------------------------------------------------------
# Save (W3)
# ---------------------------------------------------------------------------
def safe_workflow_name(name: Any) -> str:
    """'<sanitized name>.json' (single path component, no '%', at most ~150 chars)."""
    n = str(name or "").strip()
    if n.lower().endswith(".json"):
        n = n[:-5]
    n = n.replace("%", "_").replace("/", "_").replace("\\", "_")
    n = sanitize_filename(n, "workflow")
    n = n[:150].rstrip(". ") or "workflow"
    return n + ".json"


def safe_subdir(value: Any) -> str:
    """'' or one sanitized folder name. Raises ItemError(400) for paths / traversal."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ItemError(400, "Invalid 'subdir'", "Expected a folder name.")
    s = value.strip()
    if not s:
        return ""
    if "/" in s or "\\" in s or ".." in s or s in (".",) or any(ord(c) < 32 for c in s) or len(s) > 64:
        raise ItemError(400, "Invalid 'subdir'", "Use a single folder name (no '/', '\\' or '..').")
    out = sanitize_filename(s.replace("%", "_"), "")
    if not out or out in (".", ".."):
        raise ItemError(400, "Invalid 'subdir'")
    return out


def _free_name(directory: str, filename: str, taken: set) -> str:
    stem = filename[:-5]
    for i in range(2, 1000):
        cand = f"{stem} ({i}).json"
        if cand.lower() not in taken and not os.path.exists(os.path.join(directory, cand)):
            return cand
    return f"{stem} ({os.getpid()}).json"


def _write_atomic(path: str, data: bytes) -> None:
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".civicomfy_", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_workflows(request, um, entries: List[Tuple[str, Dict[str, Any]]], subdir: str, overwrite: bool,
                   names: Dict[str, str]) -> List[Dict[str, Any]]:
    """SYNC (disk). Save each (id, cache entry) through ComfyUI's user manager."""
    try:
        base = um.get_request_user_filepath(request, "workflows", create_dir=False)
    except KeyError:
        raise ItemError(403, "Unknown user", "ComfyUI doesn't know the user this request was made for.")
    if not base:
        raise ItemError(403, "Saving workflows is not allowed for this user")
    base = os.path.abspath(base)
    rel_dir = "workflows/" + (subdir + "/" if subdir else "")
    target_dir = os.path.join(base, subdir) if subdir else base
    out: List[Dict[str, Any]] = []
    taken: set = set()
    for wid, entry in entries:
        filename = safe_workflow_name(names.get(wid) or entry.get("name"))
        if filename.lower() in taken:
            filename = _free_name(target_dir, filename, taken)
        res = {"id": wid, "name": filename[:-5], "path": rel_dir + filename, "format": entry.get("format")}
        try:
            path = um.get_request_user_filepath(request, rel_dir + filename)
        except KeyError:
            raise ItemError(403, "Unknown user", "ComfyUI doesn't know the user this request was made for.")
        if not path:
            res.update(status="error", error="Path not allowed")
            out.append(res)
            continue
        path = os.path.abspath(path)
        if os.path.commonpath([base, path]) != base or os.path.dirname(path) != os.path.abspath(target_dir) \
                or not path.endswith(".json"):
            res.update(status="error", error="Path not allowed")
            out.append(res)
            continue
        data = entry["data"]
        try:
            if os.path.isdir(path):
                res.update(status="error", error="A folder with this name exists")
            elif os.path.exists(path) and not overwrite:
                try:
                    with open(path, "rb") as fh:
                        same = fh.read(len(data) + 1) == data
                except OSError:
                    same = False
                res["status"] = "exists"
                if same:
                    res["identical"] = True
                else:
                    res["suggested_name"] = _free_name(target_dir, filename, taken)[:-5]
            else:
                os.makedirs(target_dir, exist_ok=True)
                _write_atomic(path, data)
                res["status"] = "saved"
                logger.info("[Civicomfy] Saved workflow %s", rel_dir + filename)
        except OSError as e:
            res.update(status="error", error=f"Could not write the file ({e.__class__.__name__})")
        if entry.get("format") == "api" and res.get("status") == "saved":
            res["warning"] = "API-format workflow: open it with 'Open on canvas'; the Workflows sidebar may not load it."
        taken.add(filename.lower())
        out.append(res)
    return out


@prompt_server.routes.post("/civicomfy/workflow/save")
async def route_workflow_save(request):
    bind_request(request)
    try:
        try:
            data = await get_request_json(request)
        except web.HTTPException as http_err:
            return _err(http_err.status, http_err.reason or "Invalid request")
        if not isinstance(data, dict):
            return _err(400, "Invalid request body", "Expected a JSON object")
        try:
            src = parse_source(data, allow_graph=False)
            subdir = safe_subdir(data.get("subdir"))
            ids = data.get("workflow_ids") or []
            if not isinstance(ids, list) or len(ids) > _MAX_IDS or not all(isinstance(i, str) for i in ids):
                raise ItemError(400, "Invalid 'workflow_ids'", "Send a list of workflow ids from /workflow/inspect.")
            bad = [i for i in ids if not _ID_RE.match(i)]
            if bad:
                raise ItemError(400, "Invalid workflow id", str(bad[0])[:80])
            names_raw = data.get("names") or {}
            if not isinstance(names_raw, dict):
                raise ItemError(400, "Invalid 'names'", "Expected {workflow id: name}.")
            names = {k: v[:200] for k, v in names_raw.items() if isinstance(k, str) and isinstance(v, str) and v.strip()}
            overwrite = as_bool(data.get("overwrite", False))
        except ItemError as e:
            return _err(e.status, e.message, e.details)

        um = getattr(prompt_server, "user_manager", None)
        if um is None or not hasattr(um, "get_request_user_filepath"):
            return _err(503, "ComfyUI's user manager is not available", "Update ComfyUI to save workflows.")

        try:
            loaded = await asyncio.to_thread(load_source, src, data)
        except ItemError as e:
            return _err(e.status, e.message, e.details, retry_after=e.retry_after)
        except CivitaiLookupError as e:
            return e.to_response() if hasattr(e, "to_response") else _err(e.status, e.message, e.details)
        failed = _all_failed_response(loaded["workflows"])
        if failed is not None:
            return failed

        available = [(r["id"], W.CACHE.get(r["id"])) for r in loaded["workflows"] if r.get("id")]
        available = [(wid, e) for wid, e in available if e is not None and e.get("kind") != "graph"
                     and e.get("source_key") == src["key"]]
        by_id = dict(available)
        selected: List[Tuple[str, Dict[str, Any]]] = []
        unknown: List[Dict[str, Any]] = []
        if ids:
            for wid in dict.fromkeys(ids):
                if wid in by_id:
                    selected.append((wid, by_id[wid]))
                else:
                    unknown.append({"id": wid, "name": None, "path": None, "status": "error",
                                    "error": "Unknown workflow id for this source (inspect it again)"})
        else:
            selected = available
        if not selected and not unknown:
            return _err(422, "No valid workflow to save", "None of the files in this source is a ComfyUI workflow.")
        try:
            saved = await asyncio.to_thread(save_workflows, request, um, selected, subdir, overwrite, names)
        except ItemError as e:
            return _err(e.status, e.message, e.details)
        return web.json_response({"saved": saved + unknown})
    except Exception as e:
        logger.exception("[Civicomfy] Unhandled error in /civicomfy/workflow/save")
        return _err(500, "Internal Server Error", f"An unexpected error occurred: {e}")


# ---------------------------------------------------------------------------
# Content (W4)
# ---------------------------------------------------------------------------
@prompt_server.routes.post("/civicomfy/workflow/content")
async def route_workflow_content(request):
    bind_request(request)
    try:
        try:
            data = await get_request_json(request)
        except web.HTTPException as http_err:
            return _err(http_err.status, http_err.reason or "Invalid request")
        wid = data.get("id") if isinstance(data, dict) else None
        if not isinstance(wid, str) or not _ID_RE.match(wid):
            return _err(400, "Invalid workflow id")
        entry = W.CACHE.get(wid)
        if entry is None:
            return _err(404, "Workflow expired", "Inspect the workflow again to open it.")
        try:
            doc = await asyncio.to_thread(lambda: W.parse_workflow(entry["data"])[0])
        except W.WorkflowError as e:
            return _err(422, e.message, e.details)
        return web.json_response({"id": wid, "name": entry.get("name"), "filename": entry.get("filename"),
                                  "format": entry.get("format"), "workflow": doc})
    except Exception as e:
        logger.exception("[Civicomfy] Unhandled error in /civicomfy/workflow/content")
        return _err(500, "Internal Server Error", f"An unexpected error occurred: {e}")
