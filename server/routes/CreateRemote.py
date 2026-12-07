# ================================================
# File: server/routes/CreateRemote.py
# ================================================
"""Run the canvas workflow on Civitai (2.0, session D).

POST /civicomfy/create/run_canvas/check   {prompt}                       -> what it needs on Civitai
POST /civicomfy/create/run_canvas         {workflow, prompt, min_vram_gb?, max_buzz, confirm?} -> {"job"}
GET  /civicomfy/create/remote/trace/{job_id}?offset=   -> tail of ComfyUI's log on Civitai's worker
GET  /civicomfy/create/remote/generations?cursor=&civicomfy_only=  -> My generations (QueryWorkflows)

How a canvas becomes a ``customComfy`` run:
- Every string input that names a file in one of ComfyUI's model folders is a model. Its SHA256 (library cache, or
  hashed here) goes to ``POST /model-versions/by-hash``; the version's ``air`` replaces the filename in the graph and
  is declared in ``resources``. A model Civitai doesn't know blocks the run, per model.
- Every node class from a custom node pack becomes ``urn:air:comfy:nodepack:comfyregistry:<publisher>/<name>@<ver>``
  from the pack's ``pyproject.toml`` (``[tool.comfy] PublisherId`` and ``[project] name/version``), the Comfy
  registry's own ids. A pack that isn't in the registry blocks the run.
- ``_meta`` keys are stripped (Civitai's node schema is strict).
"""
import asyncio
import hashlib
import logging
import os
import re
import threading
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests
from aiohttp import web

import server  # ComfyUI server instance
from ..utils import get_request_json, json_error
from ...api import orchestration as orch
from ...api.civitai_key import SpendRefused, check_spend, get_civitai_key, record_spend
from ...create import jobs as jobs_mod
from ...create import remote_runner

try:
    import folder_paths
except Exception:  # pragma: no cover - tests stub it
    folder_paths = None

log = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance

CORE_MODULE_PREFIXES = ("nodes", "comfy_extras", "comfy_api_nodes", "comfy.", "comfy_api", "comfy_execution")
SKIP_FOLDERS = {"custom_nodes", "configs", "classifiers"}
MAX_RESOURCES = 24
PER_SECOND = 1.0
BY_HASH_URL = "https://civitai.com/api/v1/model-versions/by-hash"
TRACE_TAIL_BYTES = 64 * 1024
_UA = {"User-Agent": orch.USER_AGENT}

_hash_cache: Dict[Tuple[str, int, int], str] = {}
_hash_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
def _model_folders() -> List[str]:
    if folder_paths is None:
        return []
    return [f for f in getattr(folder_paths, "folder_names_and_paths", {}).keys() if f not in SKIP_FOLDERS]


def _file_index(folders: Iterable[str]) -> Dict[str, str]:
    """filename (as ComfyUI lists it, may include a subfolder) -> folder."""
    idx: Dict[str, str] = {}
    for folder in folders:
        try:
            names = folder_paths.get_filename_list(folder)
        except Exception:
            continue
        for n in names:
            idx.setdefault(n, folder)
    return idx


MODEL_EXTS = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".sft", ".onnx")


def find_model_inputs(prompt: Dict[str, Any], index: Dict[str, str]) -> List[Dict[str, Any]]:
    """[{node, input, name, folder}] for every input naming a model file. folder is None when the file isn't in
    any of this computer's model folders (it can't be hashed, so it can't be matched to Civitai)."""
    found = []
    for node_id, node in (prompt or {}).items():
        if not isinstance(node, dict):
            continue
        for inp, val in (node.get("inputs") or {}).items():
            if not isinstance(val, str):
                continue
            if val in index:
                folder = index[val]
            elif val.lower().endswith(MODEL_EXTS) and not val.lower().startswith("urn:air:"):
                folder = None
            else:
                continue
            found.append({"node": str(node_id), "input": inp, "name": val, "folder": folder,
                          "class_type": node.get("class_type")})
    return found


def sha256_for_path(path: str) -> str:
    """Session B's cached hash when available; otherwise hash here with an in-process cache."""
    try:
        from ...library import index as lib_index
        fn = getattr(lib_index, "sha256_for_path", None)
        if callable(fn):
            try:
                h = fn(path, compute=True)
            except TypeError:
                h = fn(path)
            if h:
                return h.lower()
    except Exception:
        log.debug("Library hash lookup failed; hashing here.", exc_info=True)
    st = os.stat(path)
    key = (os.path.realpath(path), st.st_size, int(st.st_mtime))
    with _hash_lock:
        if key in _hash_cache:
            return _hash_cache[key]
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(8 << 20), b""):
            h.update(chunk)
    digest = h.hexdigest()
    with _hash_lock:
        _hash_cache[key] = digest
    return digest


_air_cache: Dict[str, Optional[Dict[str, Any]]] = {}  # sha256 -> Civitai's version for it (None: not on Civitai)
_air_cache_lock = threading.Lock()


def _hit(v: Dict[str, Any], sha: str) -> Dict[str, Any]:
    return {"air": v.get("air"), "version_id": v.get("id"), "model_id": v.get("modelId"),
            "name": f"{(v.get('model') or {}).get('name') or ''} {v.get('name') or ''}".strip(),
            "usage_control": v.get("usageControl"), "status": v.get("status")}


def _lookup_one(sha: str) -> Optional[Dict[str, Any]]:
    """GET /model-versions/by-hash/<sha>: the one version Civitai files this hash under (~2 KB, well under a second).
    The batch POST returns every upload containing the file in full: tens of MB and minutes for a text encoder or
    VAE that hundreds of checkpoints bundle."""
    with _air_cache_lock:
        if sha in _air_cache:
            return _air_cache[sha]
    r = requests.get(f"{BY_HASH_URL}/{sha}", headers=_UA, timeout=(10, 30))
    if r.status_code == 429:
        raise orch.OrchestrationError("rate_limited", "Civitai is limiting requests right now.",
                                      "Try again in a minute.", 429)
    if r.status_code == 404:
        hit = None
    elif r.status_code >= 400:
        raise orch.OrchestrationError("civitai_error", f"Civitai couldn't look up a model hash (HTTP {r.status_code}).",
                                      "Try again in a minute.", r.status_code)
    else:
        v = r.json() or {}
        hit = _hit(v, sha) if v.get("air") else None
    with _air_cache_lock:
        _air_cache[sha] = hit
    return hit


def _lookup_batch(hashes: List[str], folders: Dict[str, str]) -> Dict[str, Dict[str, Any]]:
    """POST /model-versions/by-hash, ranking the uploads that contain each file: the one whose AIR type fits the
    folder it's loaded from, then where it's the primary file, then the one with the fewest files. Slow for files
    many uploads bundle, so only used when the canonical version's type doesn't fit."""
    out: Dict[str, Dict[str, Any]] = {}
    want = set(hashes)
    for i in range(0, len(hashes), 100):
        r = requests.post(BY_HASH_URL, json=hashes[i:i + 100], headers=_UA, timeout=(10, 120))
        if r.status_code >= 400:
            break
        for v in r.json() or []:
            files = v.get("files") or []
            for f in files:
                sha = ((f.get("hashes") or {}).get("SHA256") or "").lower()
                if sha not in want or not v.get("air"):
                    continue
                rank = (0 if _air_fits(v.get("air"), folders.get(sha)) else 1, 0 if f.get("primary") else 1, len(files))
                if sha in out and out[sha]["_rank"] <= rank:
                    continue
                out[sha] = dict(_hit(v, sha), _rank=rank)
    for hit in out.values():
        hit.pop("_rank", None)
    return out


def lookup_airs(sha256s: List[str], folders: Optional[Dict[str, str]] = None) -> Dict[str, Dict[str, Any]]:
    """sha256 -> {"air", "version_id", "model_id", "name", "usage_control"}: one quick lookup per hash, in parallel
    and cached for the session. With `folders` (sha -> ComfyUI folder), a hash whose version is the wrong kind for
    its folder (a VAE filed under a checkpoint) is looked up again among every upload that contains it."""
    from concurrent.futures import ThreadPoolExecutor
    folders = {k.lower(): v for k, v in (folders or {}).items()}
    want = sorted({s.lower() for s in sha256s if s})
    if not want:
        return {}
    with ThreadPoolExecutor(max_workers=min(6, len(want))) as pool:
        hits = dict(zip(want, pool.map(_lookup_one, want)))
    out = {sha: hit for sha, hit in hits.items() if hit}
    misfit = [sha for sha, hit in out.items() if folders.get(sha) and not _air_fits(hit.get("air"), folders[sha])]
    if misfit:
        try:
            out.update(_lookup_batch(misfit, folders))
        except Exception:
            log.info("Civicomfy: the full hash lookup failed; keeping Civitai's own matches.", exc_info=True)
    return out


# AIR resource types that belong in each ComfyUI folder.
_AIR_TYPES = {"text_encoders": ("text_encoders", "textencoder", "clip"), "clip": ("text_encoders", "textencoder", "clip"),
              "vae": ("vae",), "diffusion_models": ("diffusionmodel", "unet"), "unet": ("diffusionmodel", "unet"),
              "checkpoints": ("checkpoint",), "loras": ("lora", "locon", "dora"), "upscale_models": ("upscaler",),
              "controlnet": ("controlnet",), "embeddings": ("embedding", "textualinversion")}


def _air_fits(air: Optional[str], folder: Optional[str]) -> bool:
    """urn:air:<ecosystem>:<type>:... whose type matches the folder the workflow loads the file from."""
    parts = str(air or "").split(":")
    return len(parts) > 3 and parts[3].lower() in _AIR_TYPES.get(folder or "", ())


# ---------------------------------------------------------------------------
# Node packs
# ---------------------------------------------------------------------------
def _read_pyproject(directory: str) -> Dict[str, Any]:
    path = os.path.join(directory, "pyproject.toml")
    if not os.path.isfile(path):
        return {}
    try:
        try:
            import tomllib  # 3.11+
        except ModuleNotFoundError:  # pragma: no cover
            import tomli as tomllib  # type: ignore
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except Exception:
        # Minimal fallback: name / version / PublisherId lines.
        data: Dict[str, Any] = {"project": {}, "tool": {"comfy": {}}}
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    m = re.match(r'\s*(name|version|PublisherId)\s*=\s*"([^"]+)"', line)
                    if m:
                        k, v = m.groups()
                        if k == "PublisherId":
                            data["tool"]["comfy"][k] = v
                        else:
                            data["project"].setdefault(k, v)
        except OSError:
            return {}
        return data


def nodepack_urn(directory: str) -> Tuple[Optional[str], Dict[str, Any]]:
    """(URN or None, info) for a custom node pack directory."""
    data = _read_pyproject(directory)
    project = data.get("project") or {}
    comfy = (data.get("tool") or {}).get("comfy") or {}
    name = (project.get("name") or "").strip()
    version = str(project.get("version") or "").strip()
    publisher = (comfy.get("PublisherId") or "").strip()
    info = {"registry_id": name or None, "version": version or None, "publisher": publisher or None}
    if not (name and version and publisher):
        return None, info
    return f"urn:air:comfy:nodepack:comfyregistry:{publisher.lower()}/{name.lower()}@{version}", info


def _custom_node_dirs() -> List[str]:
    if folder_paths is None:
        return []
    try:
        return list(folder_paths.get_folder_paths("custom_nodes"))
    except Exception:
        return []


def _module_of(class_type: str) -> Optional[str]:
    try:
        import nodes
        cls = nodes.NODE_CLASS_MAPPINGS.get(class_type)
    except Exception:
        return None
    if cls is None:
        return None
    return getattr(cls, "RELATIVE_PYTHON_MODULE", "nodes") or "nodes"


def find_node_packs(prompt: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """([{name, urn, classes, why?}], missing_classes)."""
    packs: Dict[str, Dict[str, Any]] = {}
    missing: List[str] = []
    for node in (prompt or {}).values():
        if not isinstance(node, dict):
            continue
        ct = node.get("class_type")
        if not ct:
            continue
        mod = _module_of(ct)
        if mod is None:
            if ct not in missing:
                missing.append(ct)
            continue
        if mod == "nodes" or mod.startswith(CORE_MODULE_PREFIXES):
            continue
        if not mod.startswith("custom_nodes."):
            continue
        pack_dir_name = mod.split(".", 1)[1]
        entry = packs.get(pack_dir_name)
        if entry is None:
            directory = None
            for base in _custom_node_dirs():
                cand = os.path.join(base, pack_dir_name)
                if os.path.isdir(cand):
                    directory = cand
                    break
            urn, info = nodepack_urn(directory) if directory else (None, {})
            entry = {"name": pack_dir_name, "urn": urn, "classes": [], **{k: v for k, v in info.items() if v}}
            if not urn:
                entry["why"] = ("Not in the Comfy registry (no publisher id in its pyproject.toml), so Civitai "
                                "can't install it.")
            packs[pack_dir_name] = entry
        if ct not in entry["classes"]:
            entry["classes"].append(ct)
    return list(packs.values()), missing


# ---------------------------------------------------------------------------
# Check + prepare
# ---------------------------------------------------------------------------
def _clean_prompt(prompt: Dict[str, Any]) -> Dict[str, Any]:
    clean = {}
    for nid, node in prompt.items():
        if isinstance(node, dict):
            clean[str(nid)] = {"class_type": node.get("class_type"), "inputs": dict(node.get("inputs") or {})}
    return clean


def _catalog_sha256(name: str) -> Optional[Tuple[str, Optional[str]]]:
    """(sha256, folder) the catalog knows for this exact file name."""
    try:
        from ...utils import workflows as W
        variants = W.catalog_variants_by_filename().get(os.path.basename(name.replace("\\", "/")).lower(), [])
    except Exception:
        return None
    found = {(str(v.get("sha256") or "").lower(), v.get("folder")) for v in variants if v.get("sha256")}
    return found.pop() if len(found) == 1 else None


def analyze(prompt: Dict[str, Any], hasher=sha256_for_path, air_lookup=lookup_airs) -> Dict[str, Any]:
    """The check result, plus private fields (``_inputs``, ``_resources``) used to prepare the run."""
    if not isinstance(prompt, dict) or not prompt:
        raise ValueError("The canvas has no nodes to run.")
    index = _file_index(_model_folders())
    inputs = find_model_inputs(prompt, index)
    models: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for it in inputs:
        models.setdefault((it["folder"], it["name"]), {"name": it["name"], "folder": it["folder"], "air": None,
                                                       "state": "not_on_civitai"})
    hashes: Dict[Tuple[str, str], str] = {}
    catalog_folders: Dict[str, Optional[str]] = {}
    for key, m in models.items():
        try:
            path = folder_paths.get_full_path(m["folder"], m["name"]) if m["folder"] else None
        except Exception:
            path = None
        if not path or not os.path.isfile(path):
            # Not on this computer: a file the catalog knows by name has a verified SHA256 to look up instead
            # (ComfyUI's own repackaged files, e.g. qwen_3_4b.safetensors, are uploaded to Civitai byte for byte).
            known = _catalog_sha256(m["name"])
            if known:
                hashes[key] = m["sha256"] = known[0]
                catalog_folders[known[0]] = known[1]
            else:
                m["why"] = "Not found on this computer, so it can't be matched to Civitai."
            continue
        try:
            hashes[key] = hasher(path)
            m["sha256"] = hashes[key]
        except OSError as e:
            m["why"] = f"Couldn't read the file ({type(e).__name__})."
    sha_folders = {sha: key[0] or catalog_folders.get(sha) for key, sha in hashes.items()}
    try:
        found = air_lookup(list(hashes.values()), sha_folders) if hashes else {}
    except TypeError:  # an older lookup (tests) takes only the hashes
        found = air_lookup(list(hashes.values())) if hashes else {}
    for key, sha in hashes.items():
        m = models[key]
        hit = found.get(sha)
        if hit and hit.get("air"):
            m.update({"air": hit["air"], "state": "on_civitai", "version_id": hit.get("version_id"),
                      "model_id": hit.get("model_id"), "civitai_name": hit.get("name")})
        else:
            m["why"] = "Civitai doesn't have this file (matched by SHA256). Swap it for one that's on Civitai, or run it here."
    packs, missing = find_node_packs(prompt)
    blockers: List[Dict[str, str]] = []
    for m in models.values():
        if m["state"] != "on_civitai":
            blockers.append({"code": "model_not_on_civitai", "message": f"{m['name']}: {m.get('why') or 'not on Civitai'}"})
    for p in packs:
        if not p.get("urn"):
            blockers.append({"code": "nodepack_not_in_registry", "message": f"{p['name']}: {p.get('why')}"})
    for ct in missing:
        blockers.append({"code": "unknown_node", "message": f"{ct}: this node isn't installed here, so its pack is unknown."})
    airs = sorted({m["air"] for m in models.values() if m.get("air")})
    urns = sorted({p["urn"] for p in packs if p.get("urn")})
    resources = airs + urns
    if not resources and not blockers:
        blockers.append({"code": "no_models",
                         "message": "Civitai runs a workflow only when it loads at least one model from Civitai."})
    if len(resources) > MAX_RESOURCES:
        blockers.append({"code": "too_many_resources",
                         "message": f"This workflow needs {len(resources)} models and node packs; Civitai takes at most {MAX_RESOURCES}."})
    if not any((n or {}).get("class_type") in ("SaveImage", "SaveAnimatedWEBP", "SaveAnimatedPNG", "SaveVideo",
                                                 "SaveWEBM", "VHS_VideoCombine", "SaveAudio")
               for n in prompt.values() if isinstance(n, dict)):
        blockers.append({"code": "no_output", "message": "Add a Save Image node: Civitai returns only saved outputs."})
    result = {
        "models": [{k: v for k, v in m.items() if k != "sha256"} for m in models.values()],
        "node_packs": packs,
        "missing_nodes": missing,
        "blockers": blockers,
        "can_run": not blockers,
        "per_second": PER_SECOND,
        "_inputs": inputs,
        "_air_by_file": {(m["folder"], m["name"]): m.get("air") for m in models.values()},
        "_resources": resources,
    }
    return result


def prepare(prompt: Dict[str, Any], analysis: Dict[str, Any]) -> Dict[str, Any]:
    """The graph Civitai runs: filenames replaced by AIRs, _meta stripped."""
    out = _clean_prompt(prompt)
    air_by_file = analysis["_air_by_file"]
    for it in analysis["_inputs"]:
        air = air_by_file.get((it["folder"], it["name"]))
        if air and it["node"] in out:
            out[it["node"]]["inputs"][it["input"]] = air
    return out


def public(analysis: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in analysis.items() if not k.startswith("_")}


def _err(e: Exception, status: int = 400) -> web.Response:
    if isinstance(e, orch.OrchestrationError):
        st = e.status if e.status and e.status >= 400 else status
        if e.code in ("insufficient_buzz", "key_buzz_limit"):
            st = 402
        return json_error(st, e.message, e.details if isinstance(e.details, (str, dict)) else None,
                          code=e.code, fix=e.fix)
    return json_error(status, str(e))


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@prompt_server.routes.post("/civicomfy/create/run_canvas/check")
async def route_run_canvas_check(request):
    data = await get_request_json(request)
    prompt = (data or {}).get("prompt")
    try:
        analysis = await asyncio.to_thread(analyze, prompt)
    except ValueError as e:
        return json_error(400, str(e), code="empty_graph")
    except orch.OrchestrationError as e:
        return _err(e, 502)
    except Exception as e:
        log.exception("Civicomfy: run_canvas/check failed")
        return json_error(500, "Couldn't check this workflow.", str(e))
    return web.json_response(public(analysis))


@prompt_server.routes.post("/civicomfy/create/run_canvas")
async def route_run_canvas(request):
    data = await get_request_json(request) or {}
    prompt = data.get("prompt")
    workflow = data.get("workflow")
    try:
        max_buzz = float(data.get("max_buzz"))
    except (TypeError, ValueError):
        return json_error(400, "Set \"Stop if it costs more than\" to a number of Buzz.", code="max_buzz_required")
    if max_buzz <= 0:
        return json_error(400, "The Buzz ceiling must be more than 0.", code="max_buzz_required")
    min_vram = data.get("min_vram_gb")
    try:
        min_vram = int(min_vram) if min_vram not in (None, "", 0, "0") else None
    except (TypeError, ValueError):
        return json_error(400, "GPU memory must be a whole number of GB.", code="invalid_vram")
    if not get_civitai_key(request):
        return json_error(409, "Create on Civitai needs your Civitai API key. Add it in Civicomfy → Accounts.",
                          code="no_key", needs_confirm=False, message="Add your Civitai API key in Accounts.")
    try:
        analysis = await asyncio.to_thread(analyze, prompt)
    except ValueError as e:
        return json_error(400, str(e), code="empty_graph")
    except orch.OrchestrationError as e:
        return _err(e, 502)
    if not analysis["can_run"]:
        return json_error(400, "This workflow can't run on Civitai yet.", analysis["blockers"],
                          code="canvas_blocked", check=public(analysis))
    graph = prepare(prompt, analysis)
    title = None
    if isinstance(workflow, dict):
        title = ((workflow.get("extra") or {}).get("civicomfy_title") or workflow.get("name"))
    form = {"mode": "canvas", "workflow": workflow if isinstance(workflow, dict) else None, "prompt": graph,
            "resources": analysis["_resources"], "min_vram_gb": min_vram, "max_buzz": max_buzz,
            "per_second": PER_SECOND, "trace": bool(data.get("trace", True)),
            "title": title or "Canvas workflow",
            "models": public(analysis)["models"], "node_packs": analysis["node_packs"]}
    job = jobs_mod.create_job("civitai", form)
    try:
        await remote_runner.submit(form, request, job, confirm=bool(data.get("confirm")))
    except SpendRefused as e:
        jobs_mod.delete_job(job.id)
        body = e.to_dict() if hasattr(e, "to_dict") else {"error": e.message, "code": e.reason,
                                                            "needs_confirm": e.needs_confirm, "message": e.message}
        return web.json_response(body, status=409)
    except orch.OrchestrationError as e:
        return _err(e)
    except remote_runner.RemoteFormError as e:
        return json_error(400, e.message, code=e.code, fix=e.fix)
    return web.json_response({"job": jobs_mod.get_job(job.id).to_dict()})


def _trace_url_for(job) -> Optional[str]:
    return ((job.progress or {}).get("trace_url") if job else None)


@prompt_server.routes.get("/civicomfy/create/remote/trace/{job_id}")
async def route_trace(request):
    job = jobs_mod.get_job(request.match_info["job_id"])
    if not job or job.target != "civitai":
        return json_error(404, "No such Civitai run.", code="not_found")
    url = _trace_url_for(job)
    if not url and job.remote_id and get_civitai_key(request):
        try:
            wf = await asyncio.to_thread(orch.Orchestration(get_civitai_key(request)).get, job.remote_id)
            url = remote_runner._trace_url(wf)
        except orch.OrchestrationError as e:
            return _err(e, 502)
    if not url:
        return web.json_response({"text": "", "offset": 0, "available": False})
    try:
        offset = max(0, int(request.query.get("offset", "0")))
    except ValueError:
        offset = 0

    def fetch():
        headers = dict(_UA)
        if offset:
            headers["Range"] = f"bytes={offset}-"
        r = requests.get(url, headers=headers, timeout=(10, 30))  # signed URL: no key sent
        return r.status_code, r.content

    try:
        status, content = await asyncio.to_thread(fetch)
    except requests.exceptions.RequestException:
        return json_error(502, "Couldn't read ComfyUI's log from Civitai.", code="trace_unavailable")
    if status == 416:
        return web.json_response({"text": "", "offset": offset, "available": True})
    if status >= 400:
        return json_error(502, "Couldn't read ComfyUI's log from Civitai.", code="trace_unavailable")
    if status == 200 and offset:
        content = content[offset:]  # server ignored the Range header
    new_offset = offset + len(content)
    if not offset and len(content) > TRACE_TAIL_BYTES:
        content = content[-TRACE_TAIL_BYTES:]
    return web.json_response({"text": content.decode("utf-8", errors="replace"), "offset": new_offset,
                              "available": True})


@prompt_server.routes.get("/civicomfy/create/remote/generations")
async def route_generations(request):
    if not get_civitai_key(request):
        return json_error(401, "Add your Civitai API key in Accounts to see your generations.", code="no_key")
    try:
        take = min(50, max(1, int(request.query.get("take", "20"))))
    except ValueError:
        take = 20
    only = request.query.get("civicomfy_only", "").lower() in ("1", "true", "yes")
    try:
        res = await remote_runner.query_generations(request, request.query.get("cursor") or None, take, only)
    except orch.OrchestrationError as e:
        return _err(e, 502)
    return web.json_response(res)


# ---------------------------------------------------------------------------
# Prompt enhancement (promptEnhancement recipe; about 1 Buzz, so it goes through the spending guard)
# ---------------------------------------------------------------------------
ENHANCE_BUZZ = 1.0  # promptEnhancement's flat cost (live, 2026-12-04)


def enhance_ecosystem(eco_id: Optional[str]) -> str:
    """Civicomfy ecosystem id -> orchestration ecosystem slug (unknown slugs get a generic rewrite)."""
    try:
        from ...create import form as form_mod
        civ = (form_mod.ecosystem(eco_id) or {}).get("civitai") or {}
        slug = civ.get("ecosystem") or civ.get("engine")
        if slug:
            return str(slug)
    except Exception:
        pass
    return str(eco_id or "sdxl")


def enhance_body(eco_id: Optional[str], prompt: str, negative: Optional[str], instruction: Optional[str]) -> Dict[str, Any]:
    inp: Dict[str, Any] = {"ecosystem": enhance_ecosystem(eco_id), "prompt": prompt[:10000]}
    if negative:
        inp["negativePrompt"] = negative[:10000]
    if instruction:
        inp["instruction"] = instruction[:500]
    return orch.workflow_body([{"$type": "promptEnhancement", "input": inp}], tags=["civicomfy-enhance"])


def enhance_result(wf: Dict[str, Any]) -> Dict[str, Any]:
    out = ((wf.get("steps") or [{}])[0].get("output") or {}) if wf else {}
    issues = [i for i in out.get("issues") or [] if isinstance(i, dict)]
    return {"prompt": out.get("enhancedPrompt"), "negative_prompt": out.get("enhancedNegativePrompt"),
            "issues": [{"message": i.get("description"), "severity": i.get("severity")} for i in issues],
            "recommendations": [r for r in out.get("recommendations") or [] if isinstance(r, str)]}


@prompt_server.routes.post("/civicomfy/create/enhance")
async def route_enhance(request):
    data = await get_request_json(request) or {}
    prompt = (data.get("prompt") or "").strip()
    if not prompt:
        return json_error(400, "Write a prompt first, then enhance it.", code="empty_prompt")
    key = get_civitai_key(request)
    if not key:
        return web.json_response({"error": "Enhance runs on Civitai and needs your API key. Add it in Accounts.",
                                  "code": "no_key", "needs_confirm": False,
                                  "message": "Enhance runs on Civitai and needs your API key. Add it in Accounts."},
                                 status=409)
    body = enhance_body(data.get("ecosystem"), prompt, (data.get("negative_prompt") or "").strip() or None,
                        (data.get("instruction") or "").strip() or None)
    client = orch.Orchestration(key)
    try:
        # No whatif here: Civitai ran and billed a whatif=true promptEnhancement call during testing (2026-12-04),
        # so a "free" preview could charge twice. The recipe costs a flat ENHANCE_BUZZ.
        check_spend(request, ENHANCE_BUZZ, confirm=bool(data.get("confirm")))
        wf = await asyncio.to_thread(client.submit_wait, body, 60)
    except SpendRefused as e:
        return web.json_response(e.to_dict() if hasattr(e, "to_dict") else
                                 {"error": e.message, "code": e.reason, "needs_confirm": e.needs_confirm,
                                  "message": e.message}, status=409)
    except orch.OrchestrationError as e:
        return _err(e, 502)
    cost = orch.summarize_cost(wf)
    try:
        if cost["buzz"]:
            record_spend(request, float(cost["buzz"]))
    except Exception:
        pass
    if wf.get("status") != "succeeded":
        if wf.get("status") in orch.RUNNING:
            return json_error(504, "Civitai is taking too long to enhance the prompt.", code="timeout",
                              fix="Try again in a moment.")
        err = orch.failure_reason(wf)
        return json_error(502, err["message"], code=err["code"], fix=err.get("fix"))
    res = enhance_result(wf)
    if not res["prompt"]:
        return json_error(502, "Civitai didn't return an enhanced prompt.", code="enhance_failed",
                          fix="Try again.")
    res["cost"] = {"buzz": cost["buzz"], "account": cost["account"]}
    return web.json_response(res)
