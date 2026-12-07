# ================================================
# File: utils/workflows.py
# ================================================
"""ComfyUI workflow files: safe extraction (.json / .zip), parsing (UI, API and wrapped formats, subgraphs,
group nodes), model discovery, folder detection, catalog/link resolution and a small in-memory cache.

Nothing here imports ComfyUI at module level, so the parsing and analysis parts run (and are unit tested)
without it. ComfyUI-only pieces (real node definitions, folder_paths, helpers) are imported lazily and every
use is guarded; the static loader table below is the fallback.

Limits (contract W2): a workflow file is at most 20 MB; a zip at most 50 MB compressed, 200 entries, only
*.json members are read, each at most 20 MB, at most 100 MB uncompressed in total.
"""
import hashlib
import io
import json
import logging
import os
import re
import stat
import threading
import time
import urllib.parse
import zipfile
from collections import OrderedDict
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple

logger = logging.getLogger("civicomfy")

# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------
MAX_WORKFLOW_BYTES = 20 * 1024 * 1024
MAX_ZIP_BYTES = 50 * 1024 * 1024
MAX_ZIP_MEMBERS = 200
MAX_ZIP_TOTAL_BYTES = 100 * 1024 * 1024
MAX_WORKFLOW_FILES_PER_VERSION = 20   # workflow files fetched for one Civitai version
MAX_NODES = 50000                     # nodes walked per workflow (CPU bound for hostile input)
CACHE_TTL_SECONDS = 30 * 60
CACHE_MAX_ENTRIES = 64
CACHE_MAX_BYTES = 256 * 1024 * 1024
NODE_DEFS_TTL_SECONDS = 300

# Extensions of model files a loader widget may name.
MODEL_EXTENSIONS = (".safetensors", ".sft", ".ckpt", ".pt", ".pt2", ".pth", ".bin", ".gguf", ".onnx")

# Folders that are never download targets for "models this workflow needs".
_NON_DOWNLOAD_FOLDERS = {"configs", "custom_nodes", "input", "output", "temp", "user", "diffusers"}

# Legacy / helper folder keys -> the folder a download should go to.
CANONICAL_FOLDERS = {
    "unet": "diffusion_models",
    "clip": "text_encoders",
    "unet_gguf": "diffusion_models",
    "clip_gguf": "text_encoders",
    "t5": "text_encoders",
}

_SAFE_FOLDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._+-]{0,127}$")


def canonical_folder(folder: Any) -> Optional[str]:
    if not isinstance(folder, str):
        return None
    f = folder.strip().strip("/")
    if not f or not _SAFE_FOLDER_RE.match(f) or f in (".", ".."):
        return None
    return CANONICAL_FOLDERS.get(f, f)


# ---------------------------------------------------------------------------
# Static loader table (fallback when ComfyUI's node definitions aren't available)
# ---------------------------------------------------------------------------
# node type -> (widget names in widgets_values order, {widget name: folder_paths folder}).
# Generated from ComfyUI 0.47.2 (core + comfy_extras) by feeding sentinel lists through
# folder_paths.get_filename_list and reading every node's INPUT_TYPES().
_CORE_LOADERS: Dict[str, Tuple[Tuple[str, ...], Dict[str, str]]] = {
    'AudioEncoderLoader': (('audio_encoder_name',), {'audio_encoder_name': 'audio_encoders'}),
    'CLIPLoader': (('clip_name', 'type', 'device'), {'clip_name': 'text_encoders'}),
    'CLIPVisionLoader': (('clip_name',), {'clip_name': 'clip_vision'}),
    'CheckpointLoader': (('config_name', 'ckpt_name'), {'ckpt_name': 'checkpoints', 'config_name': 'configs'}),
    'CheckpointLoaderSimple': (('ckpt_name',), {'ckpt_name': 'checkpoints'}),
    'ConditioningLoader': (('conditioning_name',), {'conditioning_name': 'embeddings'}),
    'ControlNetLoader': (('control_net_name',), {'control_net_name': 'controlnet'}),
    'CreateHookLora': (('lora_name', 'strength_model', 'strength_clip'), {'lora_name': 'loras'}),
    'CreateHookLoraModelOnly': (('lora_name', 'strength_model'), {'lora_name': 'loras'}),
    'CreateHookModelAsLora': (('ckpt_name', 'strength_model', 'strength_clip'), {'ckpt_name': 'checkpoints'}),
    'CreateHookModelAsLoraModelOnly': (('ckpt_name', 'strength_model'), {'ckpt_name': 'checkpoints'}),
    'DiffControlNetLoader': (('control_net_name',), {'control_net_name': 'controlnet'}),
    'DualCLIPLoader': (('clip_name1', 'clip_name2', 'type', 'device'),
                       {'clip_name1': 'text_encoders', 'clip_name2': 'text_encoders'}),
    'FrameInterpolationModelLoader': (('model_name',), {'model_name': 'frame_interpolation'}),
    'GLIGENLoader': (('gligen_name',), {'gligen_name': 'gligen'}),
    'HypernetworkLoader': (('hypernetwork_name', 'strength'), {'hypernetwork_name': 'hypernetworks'}),
    'ImageOnlyCheckpointLoader': (('ckpt_name',), {'ckpt_name': 'checkpoints'}),
    'LTXAVTextEncoderLoader': (('text_encoder', 'ckpt_name', 'device'),
                               {'ckpt_name': 'checkpoints', 'text_encoder': 'text_encoders'}),
    'LTXVAudioVAELoader': (('ckpt_name',), {'ckpt_name': 'checkpoints'}),
    'LatentUpscaleModelLoader': (('model_name',), {'model_name': 'latent_upscale_models'}),
    'LoadBackgroundRemovalModel': (('bg_removal_name',), {'bg_removal_name': 'background_removal'}),
    'LoadDA3Model': (('model_name', 'weight_dtype'), {'model_name': 'geometry_estimation'}),
    'LoadMediaPipeFaceLandmarker': (('model_name',), {'model_name': 'detection'}),
    'LoadMoGeModel': (('model_name',), {'model_name': 'geometry_estimation'}),
    'LoraLoader': (('lora_name', 'strength_model', 'strength_clip'), {'lora_name': 'loras'}),
    'LoraLoaderBypass': (('lora_name', 'strength_model', 'strength_clip'), {'lora_name': 'loras'}),
    'LoraLoaderBypassModelOnly': (('lora_name', 'strength_model'), {'lora_name': 'loras'}),
    'LoraLoaderModelOnly': (('lora_name', 'strength_model'), {'lora_name': 'loras'}),
    'ModelPatchLoader': (('name',), {'name': 'model_patches'}),
    'OpticalFlowLoader': (('model_name',), {'model_name': 'optical_flow'}),
    'PhotoMakerLoader': (('photomaker_model_name',), {'photomaker_model_name': 'photomaker'}),
    'QuadrupleCLIPLoader': (('clip_name1', 'clip_name2', 'clip_name3', 'clip_name4'),
                            {'clip_name1': 'text_encoders', 'clip_name2': 'text_encoders',
                             'clip_name3': 'text_encoders', 'clip_name4': 'text_encoders'}),
    'SAM3DBody_Loader': (('model_file',), {'model_file': 'detection'}),
    'StyleModelLoader': (('style_model_name',), {'style_model_name': 'style_models'}),
    'TripleCLIPLoader': (('clip_name1', 'clip_name2', 'clip_name3'),
                         {'clip_name1': 'text_encoders', 'clip_name2': 'text_encoders',
                          'clip_name3': 'text_encoders'}),
    'UNETLoader': (('unet_name', 'weight_dtype'), {'unet_name': 'diffusion_models'}),
    'UpscaleModelLoader': (('model_name',), {'model_name': 'upscale_models'}),
    'VAELoader': (('vae_name',), {'vae_name': 'vae'}),
    'unCLIPCheckpointLoader': (('ckpt_name',), {'ckpt_name': 'checkpoints'}),
    # ComfyUI-GGUF (city96)
    'UnetLoaderGGUF': (('unet_name',), {'unet_name': 'diffusion_models'}),
    'UnetLoaderGGUFAdvanced': (('unet_name', 'dequant_dtype', 'patch_dtype', 'patch_on_device'),
                               {'unet_name': 'diffusion_models'}),
    'CLIPLoaderGGUF': (('clip_name', 'type'), {'clip_name': 'text_encoders'}),
    'DualCLIPLoaderGGUF': (('clip_name1', 'clip_name2', 'type'),
                           {'clip_name1': 'text_encoders', 'clip_name2': 'text_encoders'}),
    'TripleCLIPLoaderGGUF': (('clip_name1', 'clip_name2', 'clip_name3'),
                             {'clip_name1': 'text_encoders', 'clip_name2': 'text_encoders',
                              'clip_name3': 'text_encoders'}),
    'QuadrupleCLIPLoaderGGUF': (('clip_name1', 'clip_name2', 'clip_name3', 'clip_name4'),
                                {'clip_name1': 'text_encoders', 'clip_name2': 'text_encoders',
                                 'clip_name3': 'text_encoders', 'clip_name4': 'text_encoders'}),
}

# Popular custom-node loaders whose widget order we don't pin down: every model-like widget value of the node
# goes to this folder (used only when ComfyUI's own definition of the node isn't available).
_CUSTOM_LOADER_FOLDERS: Dict[str, str] = {
    "WanVideoModelLoader": "diffusion_models",
    "WanVideoVAELoader": "vae",
    "WanVideoTinyVAELoader": "vae_approx",
    "LoadWanVideoT5TextEncoder": "text_encoders",
    "WanVideoLoraSelect": "loras",
    "WanVideoLoraSelectMulti": "loras",
    "HyVideoModelLoader": "diffusion_models",
    "HyVideoVAELoader": "vae",
    "HyVideoLoraSelect": "loras",
    "DiffusionModelLoaderKJ": "diffusion_models",
    "VAELoaderKJ": "vae",
    "LoraLoader|pysssss": "loras",
    "CheckpointLoader|pysssss": "checkpoints",
    "Power Lora Loader (rgthree)": "loras",
    "Lora Loader Stack (rgthree)": "loras",
    "CR LoRA Stack": "loras",
    "LoraManagerLoader": "loras",
    "UltralyticsDetectorProvider": "ultralytics",
    "SAMLoader": "sams",
    "IPAdapterModelLoader": "ipadapter",
    "IPAdapterUnifiedLoader": "ipadapter",
    "ADE_LoadAnimateDiffModel": "animatediff_models",
    "ADE_AnimateDiffLoaderGen1": "animatediff_models",
    "ADE_AnimateDiffLoaderWithContext": "animatediff_models",
    "UpscaleModelLoader|pysssss": "upscale_models",
}

# Input / dict-key names that say which folder a value belongs to (unknown nodes, API format, dict widgets).
_NAME_HINTS: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"^(ckpt|checkpoint)(_name)?$"), "checkpoints"),
    (re.compile(r"lora"), "loras"),
    (re.compile(r"^vae(_name)?$"), "vae"),
    (re.compile(r"^unet(_name)?$|^diffusion_model"), "diffusion_models"),
    (re.compile(r"^clip_name\d*$|^text_encoder"), "text_encoders"),
    (re.compile(r"^clip_vision"), "clip_vision"),
    (re.compile(r"control_?net"), "controlnet"),
    (re.compile(r"^upscale_model"), "upscale_models"),
)

# Node types that only exist in the frontend (never "missing custom nodes").
FRONTEND_ONLY_TYPES = frozenset({
    "Note", "MarkdownNote", "Reroute", "PrimitiveNode", "Comment", "Label", "Group",
    "SetNode", "GetNode",  # KJNodes virtual nodes
    "Fast Groups Muter (rgthree)", "Fast Groups Bypasser (rgthree)", "Fast Muter (rgthree)",
    "Fast Bypasser (rgthree)", "Fast Actions Button (rgthree)", "Node Combiner (rgthree)",
    "Reroute (rgthree)", "Label (rgthree)", "Bookmark (rgthree)", "Mute / Bypass Repeater (rgthree)",
    "Mute / Bypass Relay (rgthree)", "Random Unmuter (rgthree)", "Note Plus (mtb)", "Note (mtb)",
    "workflow/note", "PrimitiveNode (rgthree)",
})

_SAVE_NODE_RE = re.compile(r"save|export|output", re.IGNORECASE)
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


# ===========================================================================
# Errors
# ===========================================================================
class WorkflowError(Exception):
    """A user-facing failure with an HTTP status. `message` is short; `details` explains."""

    def __init__(self, status: int, message: str, details: Any = None, retry_after: Optional[int] = None):
        super().__init__(message)
        self.status = int(status)
        self.message = message
        self.details = details if details is not None else message
        self.retry_after = retry_after


# ===========================================================================
# Extraction (.json / .zip)
# ===========================================================================
def _safe_member_name(name: str) -> Optional[str]:
    """Normalized member path ("dir/x.json") or None when it's absolute / escapes / has odd characters."""
    if not isinstance(name, str) or not name or "\x00" in name:
        return None
    n = name.replace("\\", "/")
    if n.startswith("/") or re.match(r"^[A-Za-z]:", n):
        return None
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts) or any(ord(c) < 32 for c in n):
        return None
    return "/".join(parts)


def _is_junk_member(path: str) -> bool:
    base = path.rsplit("/", 1)[-1]
    return path.startswith("__MACOSX/") or base.startswith("._") or base == ".DS_Store"


def extract_workflow_files(filename: str, data: bytes) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Split a downloaded file into candidate workflow documents.

    Returns ([{"filename": display name, "member": zip member path or None, "data": bytes | None,
               "error": str | None}], warnings). Raises WorkflowError for a file that can't be used at all
    (too large, not a zip/json, too many entries)."""
    lower = (filename or "").lower()
    is_zip = lower.endswith(".zip") or data[:4] == b"PK\x03\x04"
    if not is_zip:
        if len(data) > MAX_WORKFLOW_BYTES:
            raise WorkflowError(413, "Workflow file too large",
                                f"{filename} is larger than {MAX_WORKFLOW_BYTES // (1024 * 1024)} MB.")
        return [{"filename": os.path.basename(filename or "workflow.json"), "member": None, "data": data,
                 "error": None}], []
    if len(data) > MAX_ZIP_BYTES:
        raise WorkflowError(413, "Archive too large", f"{filename} is larger than {MAX_ZIP_BYTES // (1024 * 1024)} MB.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, OSError, EOFError) as exc:
        raise WorkflowError(422, "Not a valid zip archive", f"{filename}: {exc.__class__.__name__}")
    out: List[Dict[str, Any]] = []
    warnings: List[str] = []
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_MEMBERS:
            raise WorkflowError(413, "Archive has too many files",
                                f"{filename} has {len(infos)} entries (at most {MAX_ZIP_MEMBERS}).")
        total = 0
        skipped_other = 0
        for info in infos:
            raw_name = info.filename
            if info.is_dir() or raw_name.endswith(("/", "\\")):
                continue
            path = _safe_member_name(raw_name)
            if path is None:
                warnings.append(f"Skipped an archive entry with an unsafe name: {raw_name[:120]!r}")
                continue
            if _is_junk_member(path):
                continue
            # Symlinks stored in the zip (unix mode in external_attr) are never followed or extracted.
            mode = (info.external_attr >> 16) & 0xFFFF
            if mode and stat.S_ISLNK(mode):
                warnings.append(f"Skipped a symbolic link in the archive: {path[:120]}")
                continue
            if not path.lower().endswith(".json"):
                skipped_other += 1
                continue
            display = path.rsplit("/", 1)[-1]
            entry = {"filename": display, "member": path, "data": None, "error": None}
            out.append(entry)
            if info.flag_bits & 0x1:
                entry["error"] = "Encrypted archive entry"
                continue
            if info.file_size > MAX_WORKFLOW_BYTES:
                entry["error"] = f"Too large ({info.file_size // (1024 * 1024)} MB; at most {MAX_WORKFLOW_BYTES // (1024 * 1024)} MB)"
                continue
            if total + info.file_size > MAX_ZIP_TOTAL_BYTES:
                entry["error"] = "Archive content too large in total"
                continue
            # Stream with a cap: never trust the declared size.
            budget = min(MAX_WORKFLOW_BYTES, MAX_ZIP_TOTAL_BYTES - total)
            buf = bytearray()
            try:
                with zf.open(info) as fh:
                    while True:
                        chunk = fh.read(64 * 1024)
                        if not chunk:
                            break
                        buf += chunk
                        if len(buf) > budget:
                            break
            except (zipfile.BadZipFile, NotImplementedError, RuntimeError, ValueError, OSError, EOFError) as exc:
                entry["error"] = f"Could not read this entry ({exc.__class__.__name__})"
                continue
            if len(buf) > budget:
                entry["error"] = ("Too large" if budget == MAX_WORKFLOW_BYTES
                                  else "Archive content too large in total")
                total = MAX_ZIP_TOTAL_BYTES if budget < MAX_WORKFLOW_BYTES else total + len(buf)
                continue
            total += len(buf)
            entry["data"] = bytes(buf)
        if skipped_other and not out:
            warnings.append(f"{filename} contains no .json files ({skipped_other} other file(s) ignored).")
    if not out:
        raise WorkflowError(422, "No workflow in this archive", f"{filename} contains no .json workflow files.")
    return out, warnings


# ===========================================================================
# Parsing
# ===========================================================================
def _is_api_prompt(obj: Any) -> bool:
    if not isinstance(obj, dict) or not obj:
        return False
    nodes = [v for v in obj.values() if isinstance(v, dict)]
    return bool(nodes) and len(nodes) == len(obj) and all(isinstance(v.get("class_type"), str) for v in nodes)


def _is_ui_graph(obj: Any) -> bool:
    return isinstance(obj, dict) and isinstance(obj.get("nodes"), list) and (
        "links" in obj or "last_node_id" in obj or "version" in obj or "definitions" in obj
        or all(isinstance(n, dict) and "type" in n for n in obj["nodes"][:50]))


def parse_workflow(data: bytes) -> Tuple[Dict[str, Any], str, bool]:
    """(workflow, "ui" | "api", wrapped). `wrapped` = the workflow was found inside another object
    ({"workflow": ...} / {"prompt": ...}). Raises WorkflowError(422)."""
    if data is None:
        raise WorkflowError(422, "Empty file")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise WorkflowError(422, "Invalid JSON", "The file is not UTF-8 text.")
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise WorkflowError(422, "Invalid JSON", str(exc)[:200])
    return classify_workflow(doc)


def classify_workflow(doc: Any) -> Tuple[Dict[str, Any], str, bool]:
    if _is_ui_graph(doc):
        return doc, "ui", False
    if _is_api_prompt(doc):
        return doc, "api", False
    if isinstance(doc, dict):
        for key in ("workflow", "graph"):
            inner = doc.get(key)
            if _is_ui_graph(inner):
                return inner, "ui", True
        for key in ("prompt", "output"):
            inner = doc.get(key)
            if _is_api_prompt(inner):
                return inner, "api", True
    raise WorkflowError(422, "not a ComfyUI workflow", "The JSON is not a ComfyUI workflow (UI or API format).")


def node_count(doc: Dict[str, Any], fmt: str) -> int:
    if fmt == "api":
        return len(doc)
    total = len([n for n in doc.get("nodes") or [] if isinstance(n, dict)])
    for sg in _subgraph_defs(doc):
        total += len([n for n in sg.get("nodes") or [] if isinstance(n, dict)])
    return total


def _subgraph_defs(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every subgraph definition (root definitions.subgraphs and nested definitions), de-duplicated by id."""
    out: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    stack: List[Tuple[Any, int]] = [(doc, 0)]
    while stack:
        obj, depth = stack.pop()
        if not isinstance(obj, dict) or depth > 8:
            continue
        defs = obj.get("definitions")
        subs = defs.get("subgraphs") if isinstance(defs, dict) else None
        for sg in subs if isinstance(subs, list) else []:
            if isinstance(sg, dict) and isinstance(sg.get("id"), str) and sg["id"] not in seen:
                seen.add(sg["id"])
                out.append(sg)
                stack.append((sg, depth + 1))
    return out


def _group_node_defs(doc: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    extra = doc.get("extra") if isinstance(doc.get("extra"), dict) else {}
    groups = extra.get("groupNodes")
    return {k: v for k, v in groups.items() if isinstance(v, dict)} if isinstance(groups, dict) else {}


def _group_type_name(node_type: str) -> Optional[str]:
    for prefix in ("workflow>", "workflow/"):
        if node_type.startswith(prefix):
            return node_type[len(prefix):]
    return None


# ===========================================================================
# Node definitions: real (inside ComfyUI) with the static table as fallback
# ===========================================================================
class NodeInfo:
    __slots__ = ("widgets", "files", "folder_all")

    def __init__(self, widgets: Optional[Tuple[str, ...]], files: Dict[str, str], folder_all: Optional[str] = None):
        self.widgets = widgets          # widget names in widgets_values order, or None when unknown
        self.files = files              # {input name: folder}
        self.folder_all = folder_all    # every model-like value goes here (custom loaders without order)


def static_node_info(node_type: str) -> Optional[NodeInfo]:
    hit = _CORE_LOADERS.get(node_type)
    if hit:
        return NodeInfo(hit[0], dict(hit[1]))
    folder = _CUSTOM_LOADER_FOLDERS.get(node_type)
    if folder:
        return NodeInfo(None, {}, folder)
    return None


class RealNodeDefs:
    """Folder for each COMBO input of ComfyUI's loaded node classes, derived by comparing the combo's options
    with folder_paths.get_filename_list(folder) for every registered folder. Lazy, cached a few minutes,
    and fully guarded (returns None for anything it can't tell)."""

    def __init__(self, ttl: float = NODE_DEFS_TTL_SECONDS):
        self.ttl = ttl
        self._lock = threading.Lock()
        self._folders: Optional[Dict[str, frozenset]] = None
        self._folders_at = 0.0
        self._types: Dict[str, Tuple[float, Optional[NodeInfo]]] = {}

    @staticmethod
    def _modules():
        try:
            import nodes  # type: ignore  # ComfyUI's nodes module (only inside ComfyUI)
            import folder_paths  # type: ignore
        except Exception:
            return None, None
        if not isinstance(getattr(nodes, "NODE_CLASS_MAPPINGS", None), dict):
            return None, None
        return nodes, folder_paths

    def available(self) -> bool:
        return self._modules()[0] is not None

    def node_types(self) -> Optional[Set[str]]:
        nodes_mod, _ = self._modules()
        if nodes_mod is None:
            return None
        try:
            return set(nodes_mod.NODE_CLASS_MAPPINGS.keys())
        except Exception:
            return None

    def _folder_lists(self, folder_paths) -> Dict[str, frozenset]:
        now = time.monotonic()
        with self._lock:
            if self._folders is not None and now - self._folders_at < self.ttl:
                return self._folders
        lists: Dict[str, frozenset] = {}
        try:
            keys = list((getattr(folder_paths, "folder_names_and_paths", {}) or {}).keys())
        except Exception:
            keys = []
        for key in keys:
            if key in _NON_DOWNLOAD_FOLDERS:
                continue
            try:
                names = folder_paths.get_filename_list(key)
            except Exception:
                continue
            if names:
                lists[key] = frozenset(str(n) for n in names)
        with self._lock:
            self._folders, self._folders_at = lists, now
        return lists

    def _match_folder(self, combo: List[Any], lists: Dict[str, frozenset]) -> Optional[str]:
        options = frozenset(str(o) for o in combo if isinstance(o, str))
        if not options:
            return None
        best: List[Tuple[int, str]] = []
        for key, names in lists.items():
            if names and names <= options:
                best.append((len(names), key))
        if not best:
            return None
        best.sort(reverse=True)
        top = best[0][0]
        winners = {canonical_folder(k) for n, k in best if n == top}
        winners.discard(None)
        return winners.pop() if len(winners) == 1 else None

    def info(self, node_type: str) -> Optional[NodeInfo]:
        now = time.monotonic()
        with self._lock:
            hit = self._types.get(node_type)
            if hit and now - hit[0] < self.ttl:
                return hit[1]
        result = None
        nodes_mod, folder_paths = self._modules()
        if nodes_mod is not None:
            try:
                result = self._compute(nodes_mod, folder_paths, node_type)
            except Exception:
                logger.debug("[Civicomfy] node definition of %r could not be read", node_type, exc_info=True)
                result = None
        with self._lock:
            if len(self._types) > 2048:
                self._types.clear()
            self._types[node_type] = (now, result)
        return result

    def _compute(self, nodes_mod, folder_paths, node_type: str) -> Optional[NodeInfo]:
        cls = nodes_mod.NODE_CLASS_MAPPINGS.get(node_type)
        if cls is None or not hasattr(cls, "INPUT_TYPES"):
            return None
        spec_all = cls.INPUT_TYPES()
        if not isinstance(spec_all, dict):
            return None
        lists = None
        widgets: List[str] = []
        files: Dict[str, str] = {}
        for section in ("required", "optional"):
            sect = spec_all.get(section)
            if not isinstance(sect, dict):
                continue
            for name, spec in sect.items():
                if not isinstance(spec, (list, tuple)) or not spec:
                    continue
                kind = spec[0]
                opts = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
                combo = None
                if isinstance(kind, (list, tuple)):
                    combo = list(kind)
                elif kind == "COMBO":
                    combo = list(opts.get("options") or [])
                is_widget = combo is not None or (kind in ("INT", "FLOAT", "STRING", "BOOLEAN")
                                                  and not opts.get("forceInput"))
                if not is_widget:
                    continue
                widgets.append(str(name))
                if kind == "INT" and (opts.get("control_after_generate") or name in ("seed", "noise_seed")):
                    widgets.append("$control_after_generate")
                if combo:
                    if lists is None:
                        lists = self._folder_lists(folder_paths)
                    folder = self._match_folder(combo, lists)
                    if folder:
                        files[str(name)] = folder
        return NodeInfo(tuple(widgets), files)


class NodeResolver:
    """node type -> NodeInfo: ComfyUI's real definition when it names a folder, else the static table."""

    def __init__(self, real: Optional[RealNodeDefs] = None):
        self.real = real

    def info(self, node_type: str) -> Optional[NodeInfo]:
        static = static_node_info(node_type)
        real = self.real.info(node_type) if self.real is not None else None
        if real is None:
            return static
        if static is None:
            return real if (real.files or real.widgets) else None
        # Merge: the real widget order wins; a folder the real definition couldn't tell (empty model folder,
        # identical lists) comes from the static table.
        files = dict(static.files)
        files.update(real.files)
        widgets = real.widgets if real.widgets else static.widgets
        return NodeInfo(widgets, files, static.folder_all)


_REAL_DEFS = RealNodeDefs()


def default_resolver() -> NodeResolver:
    return NodeResolver(_REAL_DEFS)


# ===========================================================================
# Model discovery
# ===========================================================================
def is_model_filename(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    v = value.strip()
    if not v or len(v) > 512 or "\n" in v or "://" in v:
        return False
    return v.lower().endswith(MODEL_EXTENSIONS)


def clean_model_name(value: str) -> str:
    """Workflow model name with forward slashes; absolute paths / '..' reduced to the basename."""
    v = value.strip().replace("\\", "/")
    if v.startswith("/") or re.match(r"^[A-Za-z]:", v) or any(p in ("..", ".") for p in v.split("/")):
        v = v.rsplit("/", 1)[-1]
    return "/".join(p for p in v.split("/") if p)


def model_basename(name: str) -> str:
    return name.replace("\\", "/").rsplit("/", 1)[-1]


def _hint_folder(name: str) -> Optional[str]:
    low = str(name or "").lower()
    for rx, folder in _NAME_HINTS:
        if rx.search(low):
            return folder
    return None


class _Ref:
    __slots__ = ("name", "folder", "node_type", "kind", "url", "disabled", "hint", "hash")

    def __init__(self, name, folder, node_type, kind, url=None, disabled=False, hint=None, hash_=None):
        self.name = name
        self.folder = folder
        self.node_type = node_type
        self.kind = kind          # "loader" | "properties" | "value"
        self.url = url
        self.disabled = disabled
        self.hint = hint          # folder hinted by an input name / dict key (weak)
        self.hash = hash_


def _scan_values(obj: Any, key_hint: Optional[str], out: List[Tuple[str, Optional[str]]], depth: int = 0):
    """Model-like strings anywhere in a (nested) widget value: [(value, folder hinted by its key)]."""
    if depth > 4 or len(out) > 200:
        return
    if isinstance(obj, str):
        if is_model_filename(obj):
            out.append((obj, _hint_folder(key_hint) if key_hint else None))
    elif isinstance(obj, dict):
        for k, v in list(obj.items())[:200]:
            _scan_values(v, str(k), out, depth + 1)
    elif isinstance(obj, list):
        for v in obj[:200]:
            _scan_values(v, key_hint, out, depth + 1)


def _node_disabled(node: Dict[str, Any]) -> bool:
    return node.get("mode") in (2, 4)


def _assign_widgets(node_type: str, values: Any, info: Optional[NodeInfo]) -> Tuple[
        List[Tuple[str, str]], List[Tuple[str, Optional[str]]]]:
    """([(value, folder)] for loader inputs, [(value, hinted folder)] for other model-like strings)."""
    assigned: List[Tuple[str, str]] = []
    other: List[Tuple[str, Optional[str]]] = []
    if isinstance(values, dict):
        for k, v in list(values.items())[:500]:
            folder = info.files.get(str(k)) if info else None
            if folder and is_model_filename(v):
                assigned.append((v, folder))
            elif info and info.folder_all and is_model_filename(v):
                assigned.append((v, info.folder_all))
            else:
                _scan_values(v, str(k), other)
        return assigned, other
    if not isinstance(values, list):
        return assigned, other
    values = values[:500]
    if info is None:
        for v in values:
            _scan_values(v, None, other)
        return assigned, other
    if info.folder_all and not info.files:
        for v in values:
            if is_model_filename(v):
                assigned.append((v, info.folder_all))
            else:
                _scan_values(v, None, other)
        return assigned, other

    used = set()
    if info.widgets and len(values) == len(info.widgets):
        for i, (name, v) in enumerate(zip(info.widgets, values)):
            folder = info.files.get(name)
            if folder and is_model_filename(v):
                assigned.append((v, folder))
                used.add(i)
    else:
        # Widget count drifted (node version, frontend extras): model-like values go to the file inputs in order.
        file_inputs = [n for n in (info.widgets or tuple(info.files)) if n in info.files
                       and info.files[n] not in _NON_DOWNLOAD_FOLDERS]
        k = 0
        for i, v in enumerate(values):
            if is_model_filename(v) and k < len(file_inputs):
                assigned.append((v, info.files[file_inputs[k]]))
                used.add(i)
                k += 1
    for i, v in enumerate(values):
        if i not in used:
            _scan_values(v, None, other)
    return assigned, other


class _Walker:
    def __init__(self, resolver: NodeResolver):
        self.resolver = resolver
        self.refs: List[_Ref] = []
        self.types: Dict[str, Dict[str, Any]] = {}  # node type -> {"count", "pack"}
        self.visited = 0
        self.inner_types: Dict[str, Dict[str, str]] = {}  # subgraph id -> {inner node id: type}
        self.subgraph_ids: Set[str] = set()

    # --- bookkeeping ---
    def _count_type(self, node_type: str, node: Optional[Dict[str, Any]] = None):
        entry = self.types.setdefault(node_type, {"count": 0, "pack": None})
        entry["count"] += 1
        props = node.get("properties") if isinstance(node, dict) else None
        if isinstance(props, dict) and not entry["pack"]:
            pack = props.get("cnr_id") or props.get("aux_id")
            if isinstance(pack, str) and pack.strip() and pack.strip() != "comfy-core":
                entry["pack"] = pack.strip()[:120]

    def _add_values(self, node_type: str, assigned, other, disabled: bool):
        for value, folder in assigned:
            folder = canonical_folder(folder)
            if folder in _NON_DOWNLOAD_FOLDERS:
                continue
            self.refs.append(_Ref(clean_model_name(value), folder, node_type, "loader", disabled=disabled))
        if _SAVE_NODE_RE.search(node_type or "") or node_type in FRONTEND_ONLY_TYPES:
            return
        for value, hint in other:
            self.refs.append(_Ref(clean_model_name(value), None, node_type, "value", disabled=disabled, hint=hint))

    def _add_properties(self, node: Dict[str, Any], node_type: str, disabled: bool,
                        only: Optional[Set[str]] = None):
        props = node.get("properties")
        models = props.get("models") if isinstance(props, dict) else None
        if not isinstance(models, list):
            return
        for m in models[:100]:
            if not isinstance(m, dict) or not is_model_filename(m.get("name")):
                continue
            if only is not None and model_basename(str(m["name"])).lower() not in only:
                continue
            url = m.get("url") if isinstance(m.get("url"), str) else None
            h = m.get("hash") if isinstance(m.get("hash"), str) else None
            if h and (str(m.get("hash_type") or "sha256").lower() != "sha256" or not re.fullmatch(r"[0-9a-fA-F]{64}", h)):
                h = None
            self.refs.append(_Ref(clean_model_name(m["name"]), canonical_folder(m.get("directory")), node_type,
                                  "properties", url=url, disabled=disabled, hash_=h))

    # --- UI format ---
    def walk_ui(self, doc: Dict[str, Any]):
        subgraphs = {sg["id"]: sg for sg in _subgraph_defs(doc)}
        groups = _group_node_defs(doc)
        promoted = {sid: self._promoted_inputs(sg) for sid, sg in subgraphs.items()}
        covered: Dict[str, Set[Tuple[str, str]]] = {}

        # First pass: instances of subgraphs (anywhere) feed their promoted widget values to the inner nodes.
        all_nodes: List[Tuple[Optional[str], Dict[str, Any]]] = \
            [(None, n) for n in doc.get("nodes") or [] if isinstance(n, dict)]
        for sid, sg in subgraphs.items():
            all_nodes.extend((sid, n) for n in sg.get("nodes") or [] if isinstance(n, dict))
        for _owner, node in all_nodes:
            ntype = node.get("type")
            if isinstance(ntype, str) and ntype in subgraphs:
                self._subgraph_instance(node, ntype, promoted.get(ntype) or [], covered)

        for owner, node in all_nodes:
            self.visited += 1
            if self.visited > MAX_NODES:
                break
            ntype = node.get("type")
            if not isinstance(ntype, str) or not ntype:
                continue
            disabled = _node_disabled(node)
            if ntype in subgraphs:
                self._add_properties(node, ntype, disabled)
                continue  # handled above
            gname = _group_type_name(ntype)
            if gname is not None:
                self._add_properties(node, ntype, disabled)
                self._group_instance(node, groups.get(gname), disabled)
                continue
            self._count_type(ntype, node)
            info = self.resolver.info(ntype)
            values = node.get("widgets_values")
            skip = covered.get(owner, set()) if owner else set()
            if skip and info and info.widgets and isinstance(values, list) and len(values) == len(info.widgets):
                nid = str(node.get("id"))
                values = [None if (nid, name) in skip else v for name, v in zip(info.widgets, values)]
            assigned, other = _assign_widgets(ntype, values, info)
            # properties.models are the download hints of the template the node came from. Once the user picks
            # another file in the dropdown, the template's file is no longer loaded: keep only matching hints.
            loaded = {model_basename(str(v)).lower() for v, _f in assigned}
            loaded |= {model_basename(str(v)).lower() for v, _h in other if is_model_filename(v)}
            self._add_properties(node, ntype, disabled, only=loaded or None)
            self._add_values(ntype, assigned, other, disabled)

    def _promoted_inputs(self, sg: Dict[str, Any]) -> List[Optional[Tuple[str, str]]]:
        """For each subgraph input: (inner node id, widget name) when it feeds a widget, else None."""
        nodes = {str(n.get("id")): n for n in sg.get("nodes") or [] if isinstance(n, dict)}
        links = {}
        for link in sg.get("links") or []:
            if isinstance(link, dict) and "id" in link:
                links[link["id"]] = (link.get("target_id"), link.get("target_slot"))
            elif isinstance(link, list) and len(link) >= 5:
                links[link[0]] = (link[3], link[4])
        out: List[Optional[Tuple[str, str]]] = []
        for inp in sg.get("inputs") or []:
            target = None
            if isinstance(inp, dict):
                for lid in inp.get("linkIds") or []:
                    tid, slot = links.get(lid, (None, None))
                    node = nodes.get(str(tid))
                    if node is None or not isinstance(slot, int):
                        continue
                    ins = node.get("inputs") or []
                    if 0 <= slot < len(ins) and isinstance(ins[slot], dict) and isinstance(ins[slot].get("widget"), dict):
                        wname = ins[slot]["widget"].get("name")
                        if isinstance(wname, str):
                            target = (str(tid), wname)
                            break
            out.append(target)
        return out

    def _subgraph_instance(self, node: Dict[str, Any], sid: str, promoted: List[Optional[Tuple[str, str]]],
                           covered: Dict[str, Set[Tuple[str, str]]]):
        self._count_type(sid, None)  # counted under its id; never reported as a missing node
        values = node.get("widgets_values")
        if not isinstance(values, list) or not values:
            return
        widget_targets = [p for p in promoted if p is not None]
        if len(widget_targets) != len(values):
            other: List[Tuple[str, Optional[str]]] = []
            for v in values:
                _scan_values(v, None, other)
            self._add_values(sid, [], other, _node_disabled(node))
            return
        # Values align with the promoted widget inputs: resolve each through the inner node's definition.
        inner_types = self.inner_types.get(sid, {})
        disabled = _node_disabled(node)
        for (inner_id, wname), v in zip(widget_targets, values):
            covered.setdefault(sid, set()).add((inner_id, wname))
            inner_type = inner_types.get(inner_id)
            info = self.resolver.info(inner_type) if inner_type else None
            folder = (info.files.get(wname) or info.folder_all) if info else None
            if folder and is_model_filename(v):
                self._add_values(inner_type, [(v, folder)], [], disabled)
            else:
                other: List[Tuple[str, Optional[str]]] = []
                _scan_values(v, wname, other)
                self._add_values(inner_type or sid, [], other, disabled)

    def _group_instance(self, node: Dict[str, Any], group: Optional[Dict[str, Any]], disabled: bool):
        inner = [n for n in (group or {}).get("nodes") or [] if isinstance(n, dict)]
        values = node.get("widgets_values")
        inner_counts = [len(n.get("widgets_values") or []) if isinstance(n.get("widgets_values"), list) else 0
                        for n in inner]
        if isinstance(values, list) and inner and sum(inner_counts) == len(values):
            pos = 0
            for n, cnt in zip(inner, inner_counts):
                ntype = n.get("type")
                if isinstance(ntype, str):
                    self._count_type(ntype, n)
                    info = self.resolver.info(ntype)
                    assigned, other = _assign_widgets(ntype, values[pos:pos + cnt], info)
                    self._add_values(ntype, assigned, other, disabled)
                pos += cnt
            return
        for n in inner:
            ntype = n.get("type")
            if isinstance(ntype, str):
                self._count_type(ntype, n)
                assigned, other = _assign_widgets(ntype, n.get("widgets_values"), self.resolver.info(ntype))
                self._add_values(ntype, assigned, other, disabled)
        if isinstance(values, list):
            other = []
            for v in values:
                _scan_values(v, None, other)
            self._add_values(str(node.get("type")), [], other, disabled)

    # --- API format ---
    def walk_api(self, doc: Dict[str, Any]):
        for _nid, node in list(doc.items())[:MAX_NODES]:
            if not isinstance(node, dict):
                continue
            ntype = node.get("class_type")
            if not isinstance(ntype, str) or not ntype:
                continue
            self._count_type(ntype, node)
            inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
            info = self.resolver.info(ntype)
            assigned: List[Tuple[str, str]] = []
            other: List[Tuple[str, Optional[str]]] = []
            for name, v in list(inputs.items())[:500]:
                if isinstance(v, list) and len(v) == 2 and isinstance(v[1], int) and not isinstance(v[0], (list, dict)):
                    continue  # a link [node id, slot]
                folder = (info.files.get(str(name)) or info.folder_all) if info else None
                if folder and is_model_filename(v):
                    assigned.append((v, folder))
                else:
                    _scan_values(v, str(name), other)
            self._add_values(ntype, assigned, other, False)


def walk_workflow(doc: Dict[str, Any], fmt: str, resolver: Optional[NodeResolver] = None) -> _Walker:
    walker = _Walker(resolver or NodeResolver(None))
    if fmt == "api":
        walker.walk_api(doc)
    else:
        # inner node types per subgraph (for promoted widgets)
        walker.inner_types = {sg["id"]: {str(n.get("id")): n.get("type") for n in sg.get("nodes") or []
                                         if isinstance(n, dict) and isinstance(n.get("type"), str)}
                              for sg in _subgraph_defs(doc)}
        walker.subgraph_ids = set(walker.inner_types)
        walker.walk_ui(doc)
    return walker


def missing_node_types(walkers: Iterable[_Walker], available: Optional[Set[str]],
                       subgraph_ids: Optional[Set[str]] = None) -> List[Dict[str, Any]]:
    """Node types used by the workflows that aren't in `available` (NODE_CLASS_MAPPINGS)."""
    if available is None:
        return []
    merged: Dict[str, Dict[str, Any]] = {}
    subgraph_ids = set(subgraph_ids or ())
    for w in walkers:
        subgraph_ids |= set(getattr(w, "subgraph_ids", set()) or ())
        for t, entry in w.types.items():
            m = merged.setdefault(t, {"type": t, "count": 0, "pack": None})
            m["count"] += entry["count"]
            m["pack"] = m["pack"] or entry.get("pack")
    out = []
    for t, m in merged.items():
        if t in available or t in FRONTEND_ONLY_TYPES or _UUID_RE.match(t) or _group_type_name(t) is not None:
            continue
        if subgraph_ids and t in subgraph_ids:
            continue
        entry = {"type": t, "count": m["count"]}
        if m["pack"]:
            entry["pack"] = m["pack"]
        out.append(entry)
    out.sort(key=lambda e: (-e["count"], e["type"].lower()))
    return out


# ===========================================================================
# Catalog index and link conversion
# ===========================================================================
_catalog_index_lock = threading.Lock()
_catalog_index: Optional[Dict[str, List[Dict[str, Any]]]] = None
_catalog_index_state = None


def _catalog_module():
    try:
        from ..companions import catalog  # type: ignore
        return catalog
    except Exception:
        return None


def catalog_variants_by_filename() -> Dict[str, List[Dict[str, Any]]]:
    """lowercased filename -> [get_variant(id) dicts] over every catalog variant (components and main models)."""
    global _catalog_index, _catalog_index_state
    cat = _catalog_module()
    if cat is None:
        return {}
    try:
        state = cat._state()  # the loaded catalog (rebuilt when reload_catalog() runs)
    except Exception:
        return {}
    with _catalog_index_lock:
        if _catalog_index is not None and _catalog_index_state is state:
            return _catalog_index
    index: Dict[str, List[Dict[str, Any]]] = {}
    try:
        for vid in list((state.get("variants") or {}).keys()):
            v = cat.get_variant(vid)
            if isinstance(v, dict) and isinstance(v.get("filename"), str):
                index.setdefault(v["filename"].lower(), []).append(v)
    except Exception:
        logger.debug("[Civicomfy] catalog index failed", exc_info=True)
    with _catalog_index_lock:
        _catalog_index, _catalog_index_state = index, state
    return index


def catalog_source_label(source: Any) -> str:
    if not isinstance(source, dict):
        return "Catalog"
    stype = str(source.get("type") or "").lower()
    if stype in ("hf", "huggingface"):
        return f"Hugging Face ({source.get('repo') or '?'})"
    if stype == "civitai":
        return "Civitai"
    return stype or "Catalog"


_CIVITAI_HOST_RE = re.compile(r"^(www\.)?civitai\.(com|red|green)$")


def convert_model_url(url: Any, name: str = "") -> Optional[Dict[str, Any]]:
    """A properties.models url -> a source dict: {"kind": "hf", repo, revision, path} for huggingface.co file
    links, {"kind": "civitai", model_version_id, file_id: None, model_id} for Civitai links,
    {"kind": "link", url} for any other http(s) link (informational, never downloadable). None if unusable."""
    if not isinstance(url, str):
        return None
    u = url.strip()
    if not u or len(u) > 2048 or any(c.isspace() for c in u):
        return None
    try:
        parts = urllib.parse.urlsplit(u)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname.lower().rstrip(".")
    if host in ("huggingface.co", "www.huggingface.co", "hf.co"):
        try:
            from ..api import huggingface as hf_api  # type: ignore
            parsed = hf_api.parse_hf_url(u)
        except Exception:
            parsed = _parse_hf_file_url(parts)
        if parsed and parsed.get("kind") == "file" and parsed.get("path"):
            return {"kind": "hf", "repo": parsed["repo"], "revision": parsed.get("revision") or "main",
                    "path": parsed["path"], "label": f"Hugging Face ({parsed['repo']})"}
        return {"kind": "link", "url": u, "label": "Hugging Face page"}
    if _CIVITAI_HOST_RE.match(host):
        path = parts.path
        query = urllib.parse.parse_qs(parts.query)
        m = re.match(r"^/api/download/models/(\d+)", path)
        if m:
            fid = query.get("fileId", [None])[0]
            return {"kind": "civitai", "model_version_id": int(m.group(1)),
                    "file_id": int(fid) if fid and str(fid).isdigit() else None, "model_id": None,
                    "label": "Civitai"}
        m = re.match(r"^/models/(\d+)", path)
        if m:
            vid = query.get("modelVersionId", [None])[0]
            return {"kind": "civitai", "model_id": int(m.group(1)),
                    "model_version_id": int(vid) if vid and str(vid).isdigit() else None,
                    "file_id": None, "label": "Civitai"}
        m = re.match(r"^/model-versions/(\d+)", path)
        if m:
            return {"kind": "civitai", "model_version_id": int(m.group(1)), "file_id": None, "model_id": None,
                    "label": "Civitai"}
        return {"kind": "link", "url": u, "label": "Civitai page"}
    return {"kind": "link", "url": u, "label": host[:100]}


def _parse_hf_file_url(parts) -> Optional[Dict[str, Any]]:
    """Minimal fallback for https://huggingface.co/{owner}/{repo}/(resolve|blob)/{rev}/{path} (when
    api/huggingface.py can't be imported)."""
    segs = [urllib.parse.unquote(s) for s in parts.path.split("/") if s]
    if len(segs) < 5 or segs[2] not in ("resolve", "blob"):
        return None
    name_re = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
    if not (name_re.match(segs[0]) and name_re.match(segs[1])) or any(s in (".", "..") for s in segs):
        return None
    return {"repo": f"{segs[0]}/{segs[1]}", "revision": segs[3], "path": "/".join(segs[4:]), "kind": "file"}


_PREC_RE = re.compile(
    r"(?i)[_.\-](fp8(?:[_-]?e4m3fn|[_-]?e5m2)?|fp16|bf16|fp32|fp4|nvfp4|mxfp8|e4m3fn|e5m2|scaled|mixed|int8|int4|"
    r"convrot|awq|gptq|w4a8|gguf|q\d(?:_k)?(?:_[sml0-9])?|kj|pruned|emaonly|ema)(?=$|[_.\-])")


def search_hint(name: str) -> str:
    stem = model_basename(name)
    stem = re.sub(r"(?i)\.(safetensors|sft|ckpt|pt2?|pth|bin|gguf|onnx)$", "", stem)
    prev = None
    while prev != stem:
        prev = stem
        stem = _PREC_RE.sub("", stem)
    s = re.sub(r"[_\-]+", " ", stem)
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:80]


# ===========================================================================
# Merging references into models
# ===========================================================================
def merge_refs(per_workflow: List[Tuple[str, _Walker]],
               folder_guess: Optional[Callable[[str], Optional[str]]] = None) -> List[Dict[str, Any]]:
    """Group model references by (folder, basename) across workflows. Folder resolution for values from
    nodes we don't know: a properties.models entry for the same file -> catalog -> input-name hint ->
    folder_guess (helpers.suggest_folder_for_path) -> None."""
    props_folder: Dict[str, str] = {}
    props_url: Dict[str, str] = {}
    props_hash: Dict[str, str] = {}
    loader_folder: Dict[str, str] = {}
    for _wid, w in per_workflow:
        for r in w.refs:
            b = model_basename(r.name).lower()
            if r.kind == "properties":
                if r.folder:
                    props_folder.setdefault(b, r.folder)
                if r.url:
                    props_url.setdefault(b, r.url)
                if r.hash:
                    props_hash.setdefault(b, r.hash)
            elif r.kind == "loader" and r.folder:
                loader_folder.setdefault(b, r.folder)
    catalog = catalog_variants_by_filename()

    models: "OrderedDict[Tuple[str, str], Dict[str, Any]]" = OrderedDict()
    for wid, w in per_workflow:
        for r in w.refs:
            base = model_basename(r.name)
            b = base.lower()
            folder = r.folder
            guessed = False
            if folder is None:
                folder = loader_folder.get(b) or props_folder.get(b)
                if folder is None:
                    variants = catalog.get(b) or []
                    folder = canonical_folder(variants[0].get("folder")) if variants else None
                if folder is None and r.hint:
                    folder = r.hint
                if folder is None and folder_guess is not None:
                    try:
                        folder = canonical_folder(folder_guess(r.name))
                    except Exception:
                        folder = None
                guessed = True
            key = (folder or "", b)
            m = models.get(key)
            if m is None:
                m = models[key] = {
                    "name": r.name, "folder": folder, "used_by": [], "workflows": [],
                    "url": None, "sha256": None, "_kinds": set(), "_enabled": False, "_guessed": guessed,
                }
            elif "/" in r.name and "/" not in m["name"] and r.kind != "properties":
                m["name"] = r.name  # keep the sub-path the loader actually uses
            if r.kind != "properties" and not guessed:
                m["_guessed"] = False
            if r.node_type and r.node_type not in m["used_by"] and not _UUID_RE.match(r.node_type):
                m["used_by"].append(r.node_type)
            if wid and wid not in m["workflows"]:
                m["workflows"].append(wid)
            m["_kinds"].add(r.kind)
            if not r.disabled:
                m["_enabled"] = True
            m["url"] = m["url"] or r.url or props_url.get(b)
            m["sha256"] = m["sha256"] or r.hash or props_hash.get(b)
    out = []
    for m in models.values():
        m["optional"] = not m.pop("_enabled")
        m["discovered_by"] = sorted(m.pop("_kinds"))
        m["folder_guessed"] = bool(m.pop("_guessed"))
        out.append(m)
    return out


# ===========================================================================
# Cache of parsed workflows (W3 / W4)
# ===========================================================================
def workflow_id(source_key: str, member: str, data: bytes) -> str:
    h = hashlib.sha256()
    h.update(source_key.encode("utf-8", "replace"))
    h.update(b"\x00")
    h.update((member or "").encode("utf-8", "replace"))
    h.update(b"\x00")
    h.update(data)
    return "wf_" + h.hexdigest()[:24]


class WorkflowCache:
    """id -> entry, bounded by count and bytes, entries expire after ttl seconds."""

    def __init__(self, ttl: float = CACHE_TTL_SECONDS, max_entries: int = CACHE_MAX_ENTRIES,
                 max_bytes: int = CACHE_MAX_BYTES):
        self.ttl, self.max_entries, self.max_bytes = ttl, max_entries, max_bytes
        self._lock = threading.Lock()
        self._items: "OrderedDict[str, Tuple[float, Dict[str, Any]]]" = OrderedDict()
        self._sources: "OrderedDict[str, Tuple[float, Dict[str, Any]]]" = OrderedDict()
        self._bytes = 0

    def _expire(self, now: float):
        for store, sized in ((self._items, True), (self._sources, False)):
            for k in [k for k, (ts, _e) in store.items() if now - ts > self.ttl]:
                _ts, e = store.pop(k)
                if sized:
                    self._bytes -= len(e.get("data") or b"")

    def put(self, wid: str, entry: Dict[str, Any]):
        now = time.monotonic()
        with self._lock:
            self._expire(now)
            old = self._items.pop(wid, None)
            if old:
                self._bytes -= len(old[1].get("data") or b"")
            self._items[wid] = (now, entry)
            self._bytes += len(entry.get("data") or b"")
            while self._items and (len(self._items) > self.max_entries or self._bytes > self.max_bytes):
                _k, (_ts, e) = self._items.popitem(last=False)
                self._bytes -= len(e.get("data") or b"")

    def get(self, wid: str) -> Optional[Dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            self._expire(now)
            hit = self._items.get(wid)
            return hit[1] if hit else None

    def put_source(self, key: str, result: Dict[str, Any]):
        now = time.monotonic()
        with self._lock:
            self._sources.pop(key, None)
            self._sources[key] = (now, result)
            while len(self._sources) > self.max_entries:
                self._sources.popitem(last=False)

    def get_source(self, key: str) -> Optional[Dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            self._expire(now)
            hit = self._sources.get(key)
            if not hit:
                return None
            result = hit[1]
            # Every workflow of the source must still be cached.
            for wid in result.get("ids") or []:
                if wid not in self._items:
                    return None
            return result

    def clear(self):
        with self._lock:
            self._items.clear()
            self._sources.clear()
            self._bytes = 0


CACHE = WorkflowCache()


# ===========================================================================
# Network: capped fetch with manual redirects (auth only to the API hosts)
# ===========================================================================
def _is_civitai(url: str) -> bool:
    try:
        from ..api.civitai import is_civitai_host  # type: ignore
        return bool(is_civitai_host(url))
    except Exception:
        host = (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")
        return bool(_CIVITAI_HOST_RE.match(host))


def _is_hf(url: str) -> bool:
    try:
        from ..api.huggingface import is_hf_host  # type: ignore
        return bool(is_hf_host(url))
    except Exception:
        host = (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")
        return host in ("huggingface.co", "www.huggingface.co", "hf.co")


def _user_agent() -> str:
    try:
        from ..api.civitai import USER_AGENT  # type: ignore
        return USER_AGENT
    except Exception:
        return "Civicomfy"


def _retry_after(value: Optional[str]) -> Optional[int]:
    try:
        return max(0, int(str(value).strip())) if value is not None else None
    except ValueError:
        return None


def _fetch_error(status: int, url: str, body: str = "", retry_after: Optional[int] = None) -> WorkflowError:
    civ = _is_civitai(url)
    site = "Civitai" if civ else ("Hugging Face" if _is_hf(url) else "the server")
    if status == 401:
        if civ:
            return WorkflowError(401, "Civitai API key required",
                                 "The creator requires you to be logged in to download this workflow: add your "
                                 "Civitai API key in the Civicomfy settings.")
        return WorkflowError(401, "Hugging Face token required",
                             "This repo is gated or private: add a Hugging Face token in the Civicomfy settings.")
    if status == 403:
        detail = ("Civitai denied the download (early access / paid, or the key lacks permission)." if civ
                  else "Access denied: accept the repo's license on Hugging Face first, or check your token.")
        return WorkflowError(403, "Access denied", detail)
    if status == 404:
        return WorkflowError(404, "Workflow file not found", f"{site} answered 404 for this file.")
    if status == 410:
        return WorkflowError(410, "Workflow file no longer available", f"{site} says the file is gone (410).")
    if status == 429:
        return WorkflowError(429, f"Rate limited by {site}", f"Rate limited by {site}. Try again in a moment.",
                             retry_after=retry_after)
    return WorkflowError(502, f"{site} error {status}", f"{site} answered HTTP {status}. {body[:200]}".strip())


def fetch_capped(url: str, max_bytes: int, *, civitai_key: Optional[str] = None, hf_token: Optional[str] = None,
                 timeout=(10, 30), session=None, max_hops: int = 8) -> Tuple[bytes, Optional[str]]:
    """GET `url` fully (at most max_bytes), following redirects by hand: the Civitai key only goes to Civitai
    hosts and the HF token only to huggingface.co, never to CDN / storage redirect targets. https only.
    Returns (bytes, filename from Content-Disposition or None). Raises WorkflowError."""
    if session is None:
        import requests  # local: the parsing parts of this module don't need it
        session = requests
    sess = session
    current = url
    for _hop in range(max_hops):
        if not isinstance(current, str) or not current.lower().startswith("https://"):
            raise WorkflowError(400, "Refused a non-https download URL")
        headers = {"User-Agent": _user_agent(), "Accept-Encoding": "identity"}
        if civitai_key and _is_civitai(current):
            headers["Authorization"] = f"Bearer {civitai_key}"
        elif hf_token and _is_hf(current):
            headers["Authorization"] = f"Bearer {hf_token}"
        try:
            resp = sess.get(current, headers=headers, allow_redirects=False, stream=True, timeout=timeout)
        except Exception as exc:
            logger.info("[Civicomfy] Workflow download failed (%s): %s",
                        urllib.parse.urlsplit(current).hostname, exc.__class__.__name__)
            raise WorkflowError(502, "Could not download the workflow", f"Network error: {exc.__class__.__name__}")
        try:
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("Location")
                if not location:
                    raise WorkflowError(502, "Bad redirect while downloading the workflow")
                current = urllib.parse.urljoin(current, location)
                continue
            if resp.status_code != 200:
                body = ""
                try:
                    body = resp.raw.read(2048, decode_content=True).decode("utf-8", "replace") if resp.raw else ""
                except Exception:
                    body = ""
                raise _fetch_error(resp.status_code, current, body,
                                   _retry_after(resp.headers.get("Retry-After")))
            declared = resp.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise WorkflowError(413, "Workflow file too large",
                                    f"The file is {int(declared) // (1024 * 1024)} MB (at most {max_bytes // (1024 * 1024)} MB).")
            buf = bytearray()
            try:
                for chunk in resp.iter_content(chunk_size=64 * 1024):
                    if chunk:
                        buf += chunk
                        if len(buf) > max_bytes:
                            raise WorkflowError(413, "Workflow file too large",
                                                f"The file is larger than {max_bytes // (1024 * 1024)} MB.")
            except WorkflowError:
                raise
            except Exception as exc:  # connection dropped mid-download
                raise WorkflowError(502, "Could not download the workflow", f"Network error: {exc.__class__.__name__}")
            return bytes(buf), _content_disposition_name(resp.headers.get("Content-Disposition"))
        finally:
            try:
                resp.close()
            except Exception:
                pass
    raise WorkflowError(502, "Too many redirects while downloading the workflow")


def _content_disposition_name(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    m = re.search(r"filename\*=UTF-8''([^;]+)", value, re.IGNORECASE)
    if m:
        return urllib.parse.unquote(m.group(1)).strip().strip('"')[:255] or None
    m = re.search(r'filename="?([^";]+)"?', value, re.IGNORECASE)
    return m.group(1).strip()[:255] if m else None


# ===========================================================================
# Civitai helpers
# ===========================================================================
WORKFLOW_MODEL_TYPES = frozenset({"Workflows", "ComfyWorkflows"})
WORKFLOW_FILE_TYPES = frozenset({"workflow", "archive"})


def is_workflow_file(file_obj: Dict[str, Any], model_type: Optional[str]) -> bool:
    """A Civitai version file that is (or contains) a ComfyUI workflow: .json/.zip in a Workflows /
    ComfyWorkflows model, or a file typed "Workflow"/"Archive" with a .json/.zip name in any model."""
    if not isinstance(file_obj, dict):
        return False
    name = str(file_obj.get("name") or "").lower()
    if not name.endswith((".json", ".zip")):
        return False
    if model_type in WORKFLOW_MODEL_TYPES:
        return True
    return str(file_obj.get("type") or "").strip().lower() in WORKFLOW_FILE_TYPES
