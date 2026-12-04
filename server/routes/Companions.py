# ================================================
# File: server/routes/Companions.py
# ================================================
"""POST /civicomfy/companions: every file of a Civitai version (with the right ComfyUI folder), the companion
files its base model needs (text encoders, VAE, ...) from the catalog, a high/low-noise pair hint and warnings.
Also answers for Hugging Face picks ({"source": "hf", "repo", "revision", "paths"})."""
import asyncio
import difflib
import json
import logging
import os
import re
import struct
import threading
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests
from aiohttp import web

import server  # ComfyUI server instance
from ..utils import (
    bind_request,
    CivitaiLookupError,
    get_request_json,
    is_model_archived,
    resolve_civitai_api_key,
    resolve_civitai_host,
)
from ...api.civitai import CivitaiAPI, USER_AGENT, is_civitai_host
from ...config import (
    ALLOWED_MODEL_EXTENSIONS,
    HEADER_INSPECT_MAX_BYTES,
    HEADER_INSPECT_TIMEOUT,
    MAX_FILES_PER_REQUEST,
)
from ...utils.helpers import (
    default_extension_for_file,
    find_installed,
    get_civitai_type_to_folder,
    get_model_folders,
    gguf_support_installed,
    parse_civitai_input,
    select_primary_file,
    suggest_folder_for_path,
)
from ._download_common import ItemError, civitai_file_sha256, optional_int

try:  # workflow files (.json / .zip) of a version go to ComfyUI's workflows, not a model folder
    from ...utils.workflows import WORKFLOW_MODEL_TYPES, is_workflow_file
except Exception:  # pragma: no cover
    WORKFLOW_MODEL_TYPES = frozenset({"Workflows", "ComfyWorkflows"})

    def is_workflow_file(file_obj, model_type):
        name = str((file_obj or {}).get("name") or "").lower()
        return name.endswith((".json", ".zip")) and (
            model_type in WORKFLOW_MODEL_TYPES or str(file_obj.get("type") or "").lower() in ("workflow", "archive"))
from .DownloadFiles import resolve_hf_token, validate_hf_ref

try:
    from ..utils import _raise_for_api_error
except Exception:  # pragma: no cover - fallback if server.utils changes
    def _raise_for_api_error(result, what):
        if result is None or not isinstance(result, dict):
            raise CivitaiLookupError(502, f"Unexpected response from Civitai for {what}.")
        if "error" in result and "status_code" in result:
            status = result.get("status_code") or 502
            raise CivitaiLookupError(status if 400 <= status <= 599 else 502,
                                     f"Civitai error {status} while loading {what}.")

try:  # agent H
    from ...api import huggingface as hf_api
except Exception:  # pragma: no cover
    hf_api = None

try:  # agent K
    from ...companions import catalog as companion_catalog
except Exception:  # pragma: no cover
    companion_catalog = None

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance

# Civitai file types that are "the model" (vs. companions shipped alongside it).
_MAIN_TYPES = {"model", "pruned model"}
_DIFFUSION_TYPES = {"diffusion model", "unet"}
_FOLDER_ROLE = {
    "text_encoders": "text_encoder", "vae": "vae", "clip_vision": "clip_vision",
    "upscale_models": "upscaler", "latent_upscale_models": "upscaler", "loras": "lora",
    "audio_encoders": "audio_encoder",
}


# ===========================================================================
# Catalog access (every call guarded: K's package may be missing or older)
# ===========================================================================
def _cat(fn_name: str, *args, default=None, **kwargs):
    fn = getattr(companion_catalog, fn_name, None) if companion_catalog else None
    if not callable(fn):
        return default
    try:
        result = fn(*args, **kwargs)
        return default if result is None else result
    except Exception:
        logger.exception("[Civicomfy] companions.catalog.%s failed", fn_name)
        return default


def _family_from_file_hit(hit: Any) -> Tuple[Optional[dict], Optional[str]]:
    """(family dict, base_model_key) from find_family_for_file's result."""
    if not isinstance(hit, dict):
        return None, None
    base_key = hit.get("base_model_key") if isinstance(hit.get("base_model_key"), str) else None
    fam = hit.get("family")
    if isinstance(fam, dict):
        return fam, base_key
    if isinstance(fam, str) and fam:
        by_id = _cat("get_family_by_id", fam)
        if isinstance(by_id, dict):
            return by_id, base_key
    if base_key:
        fam2 = _cat("get_family", base_key)
        if isinstance(fam2, dict):
            return fam2, base_key
    return None, base_key


def _family_companions(family: Optional[dict], base_model: Optional[str], via_base_model: bool,
                       version_name: str, file_name: str) -> List[dict]:
    if not family:
        return []
    comps = None
    if via_base_model and base_model:
        comps = _cat("get_companions", base_model, version_name, file_name)
    if comps is None and family.get("id"):
        comps = _cat("get_companions_for_family", family["id"], version_name, file_name)
    if comps is None and base_model and not via_base_model:
        comps = _cat("get_companions", base_model, version_name, file_name)
    return [c for c in (comps or []) if isinstance(c, dict)]


# ===========================================================================
# safetensors header inspection (ranged GET, auth only to the API hosts)
# ===========================================================================
_VAE_PREFIXES = ("first_stage_model.", "vae.")
_TE_PREFIXES = ("cond_stage_model.", "conditioner.", "text_encoders.", "text_encoder.")
_header_cache: Dict[str, Dict[str, Any]] = {}
_header_lock = threading.Lock()


def _is_hf_host(url: str) -> bool:
    fn = getattr(hf_api, "is_hf_host", None) if hf_api else None
    if callable(fn):
        try:
            return bool(fn(url))
        except Exception:
            return False
    host = (urllib.parse.urlparse(url).hostname or "").lower().rstrip(".")
    return host in ("huggingface.co", "www.huggingface.co", "hf.co")


def _auth_headers(url: str, civitai_key: Optional[str], hf_token: Optional[str]) -> Dict[str, str]:
    if civitai_key and is_civitai_host(url):
        return {"Authorization": f"Bearer {civitai_key}"}
    if hf_token and _is_hf_host(url):
        return {"Authorization": f"Bearer {hf_token}"}
    return {}


def _read_header_bytes(url: str, civitai_key: Optional[str], hf_token: Optional[str]) -> Optional[bytes]:
    """8-byte length + JSON header of a safetensors file, in ONE ranged GET (Range covers the cap; we stop
    reading as soon as the header is in). Redirects are followed by hand so auth never reaches a CDN."""
    current = url
    cap = HEADER_INSPECT_MAX_BYTES
    for _hop in range(8):
        if not current.lower().startswith("https://"):
            return None
        headers = {"User-Agent": USER_AGENT, "Range": f"bytes=0-{cap - 1}", "Accept-Encoding": "identity"}
        headers.update(_auth_headers(current, civitai_key, hf_token))
        try:
            resp = requests.get(current, headers=headers, allow_redirects=False, stream=True,
                                timeout=HEADER_INSPECT_TIMEOUT)
        except requests.exceptions.RequestException as exc:
            logger.info("[Civicomfy] Header read failed (%s): %s",
                        urllib.parse.urlparse(current).hostname, exc.__class__.__name__)
            return None
        try:
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("Location")
                if not location:
                    return None
                current = urllib.parse.urljoin(current, location)
                continue
            if resp.status_code not in (200, 206):
                logger.info("[Civicomfy] Header read: HTTP %s from %s", resp.status_code,
                            urllib.parse.urlparse(current).hostname)
                return None
            buf = bytearray()
            need = None
            for chunk in resp.iter_content(chunk_size=64 * 1024):
                if chunk:
                    buf += chunk
                if need is None and len(buf) >= 8:
                    (header_len,) = struct.unpack("<Q", bytes(buf[:8]))
                    if header_len <= 1 or header_len + 8 > cap:
                        logger.info("[Civicomfy] safetensors header too large or invalid (%d bytes); skipping",
                                    header_len)
                        return None
                    need = 8 + header_len
                if need is not None and len(buf) >= need:
                    return bytes(buf[:need])
            return None
        finally:
            resp.close()
    return None


def classify_header_keys(keys: List[str]) -> Dict[str, Any]:
    has_vae = any(k.startswith(_VAE_PREFIXES) for k in keys)
    has_te = any(k.startswith(_TE_PREFIXES) for k in keys)
    if has_vae and has_te:
        kind = "checkpoint"
    elif has_vae:
        kind = "checkpoint"  # e.g. LTX-2 checkpoints: model + VAE, text encoder loaded separately
    else:
        kind = "diffusion_model"
    return {"kind": kind, "has_vae": has_vae, "has_text_encoder": has_te, "tensors": len(keys)}


def inspect_safetensors_header(url: str, *, civitai_key: Optional[str] = None, hf_token: Optional[str] = None,
                               cache_keys: Tuple[str, ...] = ()) -> Optional[Dict[str, Any]]:
    """SYNC, best effort. Reads a safetensors JSON header with ranged GETs (≤ HEADER_INSPECT_MAX_BYTES) and
    classifies it: {"kind": "checkpoint"|"diffusion_model", "has_vae", "has_text_encoder", "tensors"}.
    None when it can't be read. Results are cached in memory by the given keys (file id / sha256)."""
    keys = tuple(k for k in cache_keys if k)
    with _header_lock:
        for k in keys:
            if k in _header_cache:
                return _header_cache[k]
    data = _read_header_bytes(url, civitai_key, hf_token)
    if not data:
        return None
    header_len = len(data) - 8
    try:
        header = json.loads(data[8:8 + header_len].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(header, dict):
        return None
    result = classify_header_keys([k for k in header.keys() if k != "__metadata__"])
    with _header_lock:
        if len(_header_cache) > 1024:
            _header_cache.clear()
        for k in keys:
            _header_cache[k] = result
    return result


# ===========================================================================
# Shared response pieces
# ===========================================================================
def _source_label(source: Any) -> str:
    if not isinstance(source, dict):
        return ""
    stype = str(source.get("type") or "").lower()
    if stype in ("hf", "huggingface"):
        return f"Hugging Face ({source.get('repo') or '?'})"
    if stype == "civitai":
        return "Civitai"
    return stype or ""


def _norm_name(name: Any) -> str:
    return os.path.basename(str(name or "")).strip().lower()


def _component_tokens(key: str) -> List[str]:
    return [t for t in re.split(r"[^a-z0-9.]+", key.lower().split("@", 1)[0]) if t]


def _companion_entries(components: List[dict], *, embedded_roles: set, version_files: List[dict],
                       exclude_names: set, repo_files: Optional[Dict[str, dict]] = None) -> List[dict]:
    """Catalog components minus what the version/selection already covers, with installed status."""
    out = []
    shipped = [f for f in version_files if not f.get("_main")]
    shipped_names = {_norm_name(f.get("name")) for f in version_files}
    role_count: Dict[str, int] = {}
    for c in components:
        role_count[c.get("role") or "other"] = role_count.get(c.get("role") or "other", 0) + 1

    for c in components:
        role = c.get("role") or "other"
        variants = [v for v in (c.get("variants") or []) if isinstance(v, dict)]
        names = {_norm_name(v.get("filename")) for v in variants if v.get("filename")}
        if role in embedded_roles:
            continue
        if names & exclude_names:
            continue
        # The version ships this component itself: drop it from "Needed to run", and make sure the
        # shipped file is pre-selected when the family needs it (Civitai's isRequired is unreliable).
        covering = [f for f in version_files if _norm_name(f.get("name")) in names]
        if not covering:
            same_role = [f for f in shipped if _FOLDER_ROLE.get(f.get("folder") or "") == role]
            if same_role and role_count.get(role, 0) == 1:
                covering = same_role
            elif same_role:
                tokens = _component_tokens(str(c.get("key") or ""))
                covering = [f for f in same_role if tokens and all(t in _norm_name(f.get("name")) for t in tokens)]
        if covering:
            if c.get("required") and not any(f.get("required") for f in covering):
                # Pre-select one file only (versions often ship several precisions of the same component):
                # the catalog's default variant if the version has it, else the first one.
                defaults = {_norm_name(v.get("filename")) for v in variants if v.get("default")}
                pick = next((f for f in covering if _norm_name(f.get("name")) in defaults), covering[0])
                pick["required"] = True
            continue

        folder = c.get("folder") if isinstance(c.get("folder"), str) else None
        installed_path = None
        installed_variant = None
        if folder:
            for v in variants:
                if v.get("filename"):
                    p = find_installed(folder, v["filename"])
                    if p:
                        installed_path, installed_variant = p, v.get("id")
                        break
        entry = {
            "key": c.get("key"),
            "role": role,
            "label": c.get("label") or c.get("key"),
            "folder": folder,
            "required": bool(c.get("required")),
            "note": c.get("note") or "",
            "installed": bool(installed_path),
            "installed_path": installed_path,
            "installed_variant": installed_variant,
            "variants": [{
                "id": v.get("id"),
                "filename": v.get("filename"),
                "precision": v.get("precision"),
                "size": v.get("size") if isinstance(v.get("size"), int) else None,
                "source_label": _source_label(v.get("source")),
                "default": bool(v.get("default")),
            } for v in variants],
        }
        if repo_files is not None:
            # The repo itself ships this component: the UI ticks that file instead of a catalog download.
            for v_out, v in zip(entry["variants"], variants):
                hit = repo_files.get(_norm_name(v.get("filename"))) if v.get("filename") else None
                if hit and hit.get("path"):
                    v_out["same_repo_path"] = hit["path"]
                    entry.setdefault("same_repo_path", hit["path"])
        out.append(entry)
    return out


def _main_kind_from_folder(folder: Optional[str]) -> str:
    if folder == "checkpoints":
        return "checkpoint"
    if folder == "diffusion_models":
        return "diffusion_model"
    return "unknown"


def _future_iso(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt > datetime.now(timezone.utc)
    except ValueError:
        return False


# ===========================================================================
# Civitai
# ===========================================================================
def _load_civitai(api: CivitaiAPI, model_url_or_id: Any, version_id: Optional[int]) -> Dict[str, Any]:
    """SYNC. Model (full file metadata) + version. Unlike resolve_civitai_model, a version without files is
    not an error here (generation-only versions get a warning)."""
    model_id, parsed_vid = (None, None)
    if model_url_or_id is not None and str(model_url_or_id).strip():
        try:
            model_id, parsed_vid = parse_civitai_input(str(model_url_or_id).strip())
        except Exception:
            model_id, parsed_vid = None, None
    vid = version_id or parsed_vid
    version_info: Dict[str, Any] = {}
    if vid:
        result = api.get_model_version_info(vid)
        _raise_for_api_error(result, f"Version {vid}")
        version_info = result
        model_id = optional_int_safe(version_info.get("modelId")) or model_id
    if not model_id:
        raise CivitaiLookupError(400, "Could not find a Civitai model ID in the input. Paste a model URL "
                                      "(e.g. https://civitai.red/models/12345) or a numeric model ID.")
    model_info = api.get_model_info(model_id)
    _raise_for_api_error(model_info, f"Model {model_id}")
    versions = [v for v in (model_info.get("modelVersions") or []) if isinstance(v, dict)]
    summary = None
    if vid:
        summary = next((v for v in versions if optional_int_safe(v.get("id")) == vid), None)
    else:
        summary = next((v for v in versions if v.get("status") == "Published"), None) or \
                  (versions[0] if versions else None)
        vid = optional_int_safe(summary.get("id")) if summary else None
        if vid:
            result = api.get_model_version_info(vid)
            if isinstance(result, dict) and not ("error" in result and "status_code" in result):
                version_info = result
    if not vid:
        raise CivitaiLookupError(404, f"Model {model_id} has no published versions.")

    # Files: the /models/{id} summary keeps metadata.isRequired / quantType; merge hashes from the version call.
    summary_files = [f for f in ((summary or {}).get("files") or []) if isinstance(f, dict)]
    version_files = [f for f in (version_info.get("files") or []) if isinstance(f, dict)]
    by_id = {f.get("id"): f for f in version_files}
    files = []
    for f in summary_files or version_files:
        merged = dict(f)
        other = by_id.get(f.get("id")) or {}
        for k in ("hashes", "downloadUrl", "sizeKB"):
            if not merged.get(k) and other.get(k):
                merged[k] = other[k]
        files.append(merged)

    merged_version = dict(summary or {})
    for k, v in version_info.items():
        if k != "files" and v is not None:
            merged_version.setdefault(k, v)
            if k in ("paidAccess", "usageControl", "earlyAccessEndsAt"):
                merged_version[k] = v
    merged_version["files"] = files
    return {"model_info": model_info, "version": merged_version, "versions": versions,
            "model_id": int(model_id), "version_id": int(vid)}


def optional_int_safe(value) -> Optional[int]:
    try:
        return optional_int(value, "id")
    except ItemError:
        return None


def _closest(name: str, candidates: List[Any], key) -> Any:
    """The candidate whose name is most similar to `name` (high/low siblings differ in one word)."""
    if not candidates:
        return None
    low = str(name or "").lower()
    return max(candidates, key=lambda c: difflib.SequenceMatcher(None, low, key(c).lower()).ratio())


def _find_pair(base_model: Optional[str], version_name: str, version_id: int, versions: List[dict]):
    hint = _cat("find_pair_hint", base_model or "", version_name or "") if base_model else None
    others = [v for v in versions if optional_int_safe(v.get("id")) != version_id and v.get("name")]
    if isinstance(hint, dict) and hint.get("pattern"):
        try:
            rx = re.compile(str(hint["pattern"]), re.IGNORECASE)
        except re.error:
            rx = None
        if rx:
            match = _closest(version_name, [v for v in others if rx.search(str(v.get("name")))],
                             lambda v: str(v.get("name")))
            if match:
                return {"version_id": optional_int_safe(match.get("id")), "name": match.get("name"),
                        "role": hint.get("pair_role")}
        return None
    # Fallback without a catalog hint: "... HIGH ..." <-> "... LOW ..." sibling with the same rest of the name.
    name = str(version_name or "")
    m = re.search(r"(?i)\b(high|low)\b", name)
    if not m:
        return None
    role = "high_noise" if m.group(1).lower() == "high" else "low_noise"
    other_word = "low" if role == "high_noise" else "high"
    wanted = re.sub(r"(?i)\b(high|low)\b", other_word, name, count=1).lower()
    match = next((v for v in others if str(v.get("name")).lower() == wanted), None)
    if match is None and re.search(r"(?i)noise|a14b|wan", name):
        match = next((v for v in others if re.search(rf"(?i)\b{other_word}\b", str(v.get("name")))), None)
    if match:
        return {"version_id": optional_int_safe(match.get("id")), "name": match.get("name"),
                "role": "low_noise" if role == "high_noise" else "high_noise"}
    return None


def _file_ext_allowed(f: dict) -> bool:
    ext = os.path.splitext(str(f.get("name") or ""))[1].lower()
    if ext not in ALLOWED_MODEL_EXTENSIONS:
        ext = default_extension_for_file(f)
    return ext in ALLOWED_MODEL_EXTENSIONS


def _is_gguf(f: dict) -> bool:
    fmt = str((f.get("metadata") or {}).get("format") or "").lower()
    return fmt == "gguf" or str(f.get("name") or "").lower().endswith(".gguf")


def build_civitai_companions(api: CivitaiAPI, model_url_or_id: Any, version_id: Optional[int],
                             file_id: Optional[int], api_key: Optional[str]) -> Dict[str, Any]:
    """SYNC (network). The /civicomfy/companions answer for a Civitai version."""
    loaded = _load_civitai(api, model_url_or_id, version_id)
    model_info, version = loaded["model_info"], loaded["version"]
    files: List[dict] = version["files"]
    base_model = version.get("baseModel") if isinstance(version.get("baseModel"), str) else None
    version_name = str(version.get("name") or "")
    model_type = str(model_info.get("type") or "")
    is_workflow_model = model_type in WORKFLOW_MODEL_TYPES
    warnings: List[str] = []
    folders = get_model_folders()

    primary = None
    if file_id:
        primary = next((f for f in files if optional_int_safe(f.get("id")) == file_id), None)
    if primary is None:
        primary = select_primary_file(files) or (files[0] if files else None)
    primary_name = str((primary or {}).get("name") or "")

    # --- family ---
    family = _cat("get_family", base_model) if base_model else None
    family = family if isinstance(family, dict) else None
    via_base = family is not None
    family_base = base_model
    # Base model "Other" (or anything the catalog only knows as generic) says nothing about what the
    # model needs: try to recognise the family from the file name instead.
    if primary_name and (family is None or family.get("classification") == "generic"):
        hit_family, key = _family_from_file_hit(_cat("find_family_for_file", primary_name))
        if hit_family is not None:
            family, family_base, via_base = hit_family, key or base_model, False

    # --- main kind / folder ---
    type_folder = get_civitai_type_to_folder().get(model_type) if model_type else None
    is_checkpoint_type = model_type in ("Checkpoint", "")
    embedded: set = set()
    main_kind = "unknown"
    main_folder = type_folder
    ptype = str((primary or {}).get("type") or "Model").strip().lower()
    if primary is not None and (is_checkpoint_type or model_type == "UNet"):
        if _is_gguf(primary) or ptype in _DIFFUSION_TYPES or model_type == "UNet":
            main_kind = "diffusion_model"
        elif family and family.get("self_contained"):
            main_kind = "checkpoint"
            embedded = {"vae", "text_encoder"}
        else:
            header = None
            fmt = str((primary.get("metadata") or {}).get("format") or "").lower()
            if primary.get("downloadUrl") and (fmt in ("safetensor", "safetensors")
                                               or primary_name.lower().endswith((".safetensors", ".sft"))):
                header = inspect_safetensors_header(
                    primary["downloadUrl"], civitai_key=api_key,
                    cache_keys=(f"civitai-file:{primary.get('id')}" if primary.get("id") else "",
                                f"sha256:{(civitai_file_sha256(primary) or '').lower()}"
                                if civitai_file_sha256(primary) else ""))
            if header:
                main_kind = header["kind"]
                if header["has_vae"]:
                    embedded.add("vae")
                if header["has_text_encoder"]:
                    embedded.add("text_encoder")
            elif family and family.get("main_folder"):
                main_kind = _main_kind_from_folder(family["main_folder"])
        if main_kind == "checkpoint":
            main_folder = "checkpoints"
        elif main_kind == "diffusion_model":
            main_folder = "diffusion_models"
        else:
            main_folder = type_folder or "checkpoints"

    # --- version files ---
    version_files = []
    for f in files:
        ftype = str(f.get("type") or "Model")
        flow = ftype.strip().lower()
        meta = f.get("metadata") or {}
        is_main = flow in _MAIN_TYPES or flow in _DIFFUSION_TYPES
        is_workflow = is_workflow_file(f, model_type)
        if is_workflow:
            folder = "workflows"  # saved through POST /civicomfy/workflow/save, never download_files
        elif flow in _MAIN_TYPES:
            folder = "diffusion_models" if _is_gguf(f) and is_checkpoint_type else main_folder
        elif flow in _DIFFUSION_TYPES:
            folder = "diffusion_models"
        else:
            folder = suggest_folder_for_path(str(f.get("name") or ""), ftype, base_model, known_folders=folders)
        if folder and folder not in folders and not is_workflow:
            folder = None
        name = str(f.get("name") or "")
        installed_path = find_installed(folder, name) if folder and name and not is_workflow else None
        is_primary = primary is not None and f is primary
        version_files.append({
            "file_id": f.get("id"),
            "name": name,
            "type": ftype,
            "size_kb": f.get("sizeKB"),
            "format": meta.get("format"),
            "fp": meta.get("fp"),
            "quant_type": meta.get("quantType"),
            "sha256": civitai_file_sha256(f),
            "folder": folder,
            "is_primary": is_primary,
            "required": bool(meta.get("isRequired")) or is_primary,
            "installed": bool(installed_path),
            "installed_path": installed_path,
            "allowed": bool(f.get("downloadUrl")) and _file_ext_allowed(f) and not is_workflow,
            "is_workflow": is_workflow,
            "_main": is_main and not is_workflow,
        })

    # --- companions ---
    # A workflow's real needs come from /civicomfy/workflow/inspect, not from its base model.
    components = [] if is_workflow_model else \
        _family_companions(family, family_base, via_base, version_name, primary_name)
    companions = _companion_entries(components, embedded_roles=embedded, version_files=version_files,
                                    exclude_names=set())
    for vf in version_files:
        vf.pop("_main", None)

    # --- warnings ---
    if not files:
        warnings.append("This version has no downloadable files on Civitai (it may be generation-only).")
    if any(_is_gguf(f) for f in files) and not gguf_support_installed():
        warnings.append("This version has GGUF files: install the ComfyUI-GGUF custom node to load them.")
    if is_model_archived(model_info):
        warnings.append("This model is archived on Civitai; its files may no longer be downloadable.")
    paid = version.get("paidAccess") if isinstance(version.get("paidAccess"), dict) else None
    deadline = version.get("earlyAccessDeadline") or version.get("earlyAccessEndsAt")
    if not deadline and paid and not paid.get("permanent"):
        deadline = paid.get("endsAt")
    if _future_iso(deadline) or str(version.get("availability") or "") == "EarlyAccess":
        warnings.append(f"Early access{(' until ' + str(deadline)[:10]) if deadline else ''}: downloading may "
                        "require buying access on Civitai.")
    elif paid:
        warnings.append("This version requires paid access on Civitai.")
    if family is None and is_checkpoint_type and main_kind == "diffusion_model":
        warnings.append(f"Unknown base model '{base_model or '?'}': this file needs separate text encoder / VAE "
                        "files that Civicomfy can't name. Check the model page.")

    return {
        "family": family,
        "base_model": base_model,
        "model_id": loaded["model_id"],
        "version_id": loaded["version_id"],
        "version_name": version_name,
        "model_name": model_info.get("name"),
        "version_files": version_files,
        "companions": companions,
        "pair": None if is_workflow_model else
        _find_pair(family_base, version_name, loaded["version_id"], loaded["versions"]),
        "main_kind": main_kind,
        "warnings": warnings,
    }


# ===========================================================================
# Hugging Face
# ===========================================================================
def build_hf_companions(repo: str, revision: str, paths: List[str], hf_token: Optional[str]) -> Dict[str, Any]:
    """SYNC (network for the repo listing). Companions for main file(s) picked in an HF repo."""
    warnings: List[str] = []
    selected_names = {_norm_name(p) for p in paths}
    family = None
    base_key = None
    main_name = os.path.basename(paths[0]) if paths else ""
    selected_components = set()
    for p in paths:
        hit = _cat("find_family_for_file", os.path.basename(p), repo)
        if not isinstance(hit, dict):
            continue
        if hit.get("component_key"):
            selected_components.add(str(hit["component_key"]))
        if family is None or hit.get("role") == "main":
            fam, key = _family_from_file_hit(hit)
            if fam is not None:
                if family is None or hit.get("role") == "main":
                    family, base_key = fam, key
                    if hit.get("role") == "main":
                        main_name = os.path.basename(p)

    repo_files: Optional[Dict[str, dict]] = None
    if hf_api is not None and hasattr(hf_api, "HuggingFaceAPI"):
        try:
            listing = hf_api.HuggingFaceAPI(hf_token).list_files(repo, revision) or []
            repo_files = {}
            for f in listing:
                if isinstance(f, dict) and f.get("path"):
                    repo_files.setdefault(_norm_name(f["path"]), f)
        except Exception as exc:
            logger.info("[Civicomfy] HF repo listing failed for companions (%s): %s", repo,
                        getattr(exc, "message", exc.__class__.__name__))

    components = _family_companions(family, base_key, False, "", main_name)
    components = [c for c in components if str(c.get("key") or "") not in selected_components]
    companions = _companion_entries(components, embedded_roles=set(), version_files=[],
                                    exclude_names=selected_names, repo_files=repo_files)

    main_kind = "unknown"
    if family:
        main_kind = "checkpoint" if family.get("self_contained") else _main_kind_from_folder(family.get("main_folder"))
    if any(p.lower().endswith(".gguf") for p in paths) and not gguf_support_installed():
        warnings.append("GGUF files need the ComfyUI-GGUF custom node.")
    if family is None:
        warnings.append("Civicomfy doesn't know which model family these files belong to, so it can't list the "
                        "text encoder / VAE they need. Check the repo's model card.")

    pair = None
    hint = _cat("find_pair_hint", base_key or "", main_name) if base_key else None
    if isinstance(hint, dict) and hint.get("pattern") and repo_files:
        try:
            rx = re.compile(str(hint["pattern"]), re.IGNORECASE)
            main_dir = next((p.rsplit("/", 1)[0] for p in paths if os.path.basename(p) == main_name and "/" in p), "")
            cands = [f for n, f in repo_files.items() if n not in selected_names and rx.search(n)
                     and os.path.splitext(n)[1] in ALLOWED_MODEL_EXTENSIONS]
            same_dir = [f for f in cands if str(f.get("path") or "").rsplit("/", 1)[0] == main_dir] if main_dir else []
            match = _closest(main_name, same_dir or cands, lambda f: os.path.basename(str(f.get("path") or "")))
            if match:
                pair = {"version_id": None, "path": match.get("path"),
                        "name": os.path.basename(match.get("path") or ""), "role": hint.get("pair_role")}
        except re.error:
            pass

    return {
        "family": family,
        "base_model": base_key,
        "repo": repo,
        "revision": revision,
        "version_files": [],
        "companions": companions,
        "pair": pair,
        "main_kind": main_kind,
        "warnings": warnings,
    }


# ===========================================================================
# Route
# ===========================================================================
def _err(status: int, error: str, details=None, **extra):
    body = {"error": error, "details": details if details is not None else error, "status_code": status}
    body.update(extra)
    return web.json_response(body, status=status)


@prompt_server.routes.post("/civicomfy/companions")
async def route_companions(request):
    bind_request(request)
    try:
        try:
            data = await get_request_json(request)
        except web.HTTPException as http_err:
            return _err(http_err.status, http_err.reason or "Invalid request")
        if not isinstance(data, dict):
            return _err(400, "Invalid request body", "Expected a JSON object")

        source = str(data.get("source") or "civitai").strip().lower()
        if source in ("hf", "huggingface"):
            paths = data.get("paths")
            if not isinstance(paths, list) or not paths or len(paths) > MAX_FILES_PER_REQUEST:
                return _err(400, "Missing 'paths'", "Send the repo paths of the main files you picked.")
            try:
                refs = [validate_hf_ref(data.get("repo"), data.get("revision"), p) for p in paths]
            except ItemError as e:
                return _err(e.status, e.message, e.details)
            repo, revision = refs[0]["repo"], refs[0]["revision"]
            result = await asyncio.to_thread(build_hf_companions, repo, revision, [r["path"] for r in refs],
                                             resolve_hf_token(data))
            return web.json_response(result)

        model_url_or_id = data.get("model_url_or_id")
        try:
            version_id = optional_int(data.get("model_version_id"), "model_version_id")
            file_id = optional_int(data.get("file_id"), "file_id")
        except ItemError as e:
            return _err(400, "Invalid request", e.message)
        if not version_id and (model_url_or_id is None or not str(model_url_or_id).strip()):
            return _err(400, "Missing 'model_url_or_id'")
        api_key = resolve_civitai_api_key(data)
        api = CivitaiAPI(api_key, host=resolve_civitai_host(data))
        try:
            result = await asyncio.to_thread(build_civitai_companions, api, model_url_or_id, version_id,
                                             file_id, api_key)
        except CivitaiLookupError as e:
            if hasattr(e, "to_response"):
                return e.to_response()
            return _err(e.status, e.message, e.details)
        return web.json_response(result)
    except Exception as e:
        logger.exception("[Civicomfy] Unhandled error in /civicomfy/companions")
        return _err(500, "Internal Server Error", f"An unexpected error occurred: {e}")
