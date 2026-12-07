"""Create modes: the types beyond Image (Video, Audio, 3D, Upscale, Remove background). OWNER of the framework: C.

A mode is a module `create/modes/<name>.py` that defines:

    MODE = {"id": "video", "label": "Video", "icon": "play", "order": 10,
            "operations": [{"id": "text_to_video", "label": "Text to video"}, ...],
            "ecosystems": [{"id", "label", "targets": {"local": bool, "civitai": bool}, "local_why"?, "civitai_why"?,
                            ...anything the mode's panel needs (sizes, limits, defaults)}],
            "form_fields": [FIELD, ...],          # rendered by the generic panel (see below), or None with a JS panel
            "output_kinds": ["video"]}            # what results look like

    def default_form(ecosystem: str | None = None) -> dict
    def normalize(raw: dict, target: str = "local") -> tuple[dict, list]     # (form, [{"field","message"}])
    def resolve_files(form: dict, env) -> dict   # may be async:
        # {"files": [file entries, the shape create/resolve.py returns], "plan": dict for build_graph,
        #  "blockers": [{"code","message","switch_to"?}]}    (see create/modes/common.py helpers)
    def build_graph(form: dict, plan: dict) -> dict          # {"prompt": API graph, "output_nodes": [ids]}
    def to_orchestration(form: dict) -> dict                 # same shape as create.form.to_orchestration
    def output_kinds(form: dict) -> list                     # "image" | "video" | "audio" | "3d"
    def target_support(form: dict) -> dict                   # optional: {"local": (ok, why), "civitai": (ok, why)}

Every mode form carries `"type": MODE["id"]`. create/form.py, resolve.py, graph_builder.py and the routes dispatch on
it, so a mode works everywhere (run here, run on Civitai through session D, Open as workflow, the queue) without
touching shared files. FIELD (for the generic panel, web/js/app/views/create/modes/generic.js):

    {"key": "prompt", "kind": "prompt" | "text" | "textarea" | "number" | "slider" | "select" | "segmented" |
              "checkbox" | "seed" | "image" | "ecosystem" | "operation" | "loras" | "note",
     "label": str, "options"?: [{"value","label"}], "min"?, "max"?, "step"?, "unit"?, "hint"?,
     "show_if"?: {"key": value | [values]}, "advanced"?: bool}

A JS panel `web/js/app/views/create/modes/<id>.js` (default export {id, Panel}) replaces the generic panel when it
exists. Modes are loaded at import; a broken mode is logged and left out, never breaking Create.
"""
from __future__ import annotations

import importlib
import inspect
import logging
from typing import Any, Dict, List, Optional

log = logging.getLogger("civicomfy")

IMAGE = "image"
# Known modes and the module each lives in (owners: video C; three_d A; audio and background B; upscale C).
KNOWN = {"video": "video", "audio": "audio", "3d": "three_d", "upscale": "upscale", "background": "background"}
TYPE_ORDER = ["image", "video", "audio", "3d", "upscale", "background"]
TYPE_LABELS = {"image": "Image", "video": "Video", "audio": "Audio", "3d": "3D", "upscale": "Upscale",
               "background": "Remove background"}

_registry: Dict[str, Any] = {}
_errors: Dict[str, str] = {}
_loaded = False


def _check(mod) -> Optional[str]:
    m = getattr(mod, "MODE", None)
    if not isinstance(m, dict) or not m.get("id"):
        return "no MODE dict with an id"
    for fn in ("normalize", "resolve_files", "build_graph", "to_orchestration"):
        if not callable(getattr(mod, fn, None)):
            return f"missing {fn}()"
    return None


def load(force: bool = False) -> Dict[str, Any]:
    """Import every known mode module that exists. -> {mode id: module}."""
    global _loaded
    if _loaded and not force:
        return _registry
    _loaded = True
    for mode_id, name in KNOWN.items():
        try:
            mod = importlib.import_module(f".{name}", __name__)
        except ModuleNotFoundError as e:
            if e.name and e.name.endswith(f".{name}"):
                continue  # not built yet
            _errors[mode_id] = f"{type(e).__name__}: {e}"
            log.warning("[Civicomfy] Create mode %s could not load; it's unavailable.", mode_id, exc_info=True)
            continue
        except Exception as e:
            _errors[mode_id] = f"{type(e).__name__}: {e}"
            log.warning("[Civicomfy] Create mode %s could not load; it's unavailable.", mode_id, exc_info=True)
            continue
        problem = _check(mod)
        if problem:
            _errors[mode_id] = problem
            log.warning("[Civicomfy] Create mode %s is incomplete (%s); it's unavailable.", mode_id, problem)
            continue
        _registry[mod.MODE["id"]] = mod
    return _registry


def register(mod) -> None:
    """Register a mode module directly (tests)."""
    problem = _check(mod)
    if problem:
        raise ValueError(problem)
    _registry[mod.MODE["id"]] = mod


def unregister(mode_id: str) -> None:
    _registry.pop(mode_id, None)


def get(mode_id: Optional[str]):
    if not mode_id or mode_id == IMAGE:
        return None
    load()
    return _registry.get(mode_id)


def mode_of(form: Optional[dict]):
    """The mode module for a form, or None for the Image form (and for unknown types)."""
    if not isinstance(form, dict):
        return None
    return get(str(form.get("type") or IMAGE))


def is_mode_form(form: Optional[dict]) -> bool:
    return mode_of(form) is not None


def types() -> List[dict]:
    """The Type picker: every type, available or not, in the design's order."""
    load()
    out = []
    for tid in TYPE_ORDER:
        if tid == IMAGE:
            out.append({"id": IMAGE, "label": TYPE_LABELS[IMAGE], "available": True})
            continue
        mod = _registry.get(tid)
        if mod:
            out.append({"id": tid, "label": mod.MODE.get("label") or TYPE_LABELS.get(tid, tid), "available": True,
                        "icon": mod.MODE.get("icon")})
        else:
            why = "Couldn't load: see the ComfyUI log." if tid in _errors else "Comes in a later version."
            out.append({"id": tid, "label": TYPE_LABELS.get(tid, tid), "available": False, "why": why})
    return out


def schema() -> List[dict]:
    """Every loaded mode's MODE dict (for GET create/schema)."""
    load()
    out = []
    for mod in sorted(_registry.values(), key=lambda m: (m.MODE.get("order", 99), m.MODE["id"])):
        d = dict(mod.MODE)
        d.setdefault("output_kinds", list(getattr(mod, "OUTPUT_KINDS", []) or ["image"]))
        out.append(d)
    return out


# ------------------------------------------------------------------------------------------------
# dispatch helpers used by form.py / resolve.py / graph_builder.py
# ------------------------------------------------------------------------------------------------
def default_form(mode, ecosystem: Optional[str] = None) -> dict:
    fn = getattr(mode, "default_form", None)
    form = fn(ecosystem) if callable(fn) else {}
    form = dict(form or {})
    form["type"] = mode.MODE["id"]
    return form


def normalize(mode, raw: dict, target: str = "local"):
    form, problems = mode.normalize(raw or {}, target)
    form = dict(form)
    form["type"] = mode.MODE["id"]
    form["save_to_output"] = True  # every result is saved to the output folder
    return form, list(problems or [])


def ecosystem(mode, eco_id: Optional[str]) -> dict:
    ecos = mode.MODE.get("ecosystems") or []
    return next((e for e in ecos if e.get("id") == eco_id), ecos[0] if ecos else {"id": None, "label": mode.MODE["label"],
                                                                                   "targets": {"local": True,
                                                                                               "civitai": False}})


def target_support(mode, form: dict) -> dict:
    fn = getattr(mode, "target_support", None)
    if callable(fn):
        return fn(form)
    eco = ecosystem(mode, form.get("ecosystem"))
    t = eco.get("targets") or {}
    local, civ = bool(t.get("local")), bool(t.get("civitai"))
    return {"local": (local, None if local else (eco.get("local_why") or f"{eco.get('label')} can't run on this machine.")),
            "civitai": (civ, None if civ else (eco.get("civitai_why") or f"{eco.get('label')} can't run on Civitai."))}


async def resolve_files(mode, form: dict, env) -> dict:
    res = mode.resolve_files(form, env)
    if inspect.isawaitable(res):
        res = await res
    res = dict(res or {})
    res.setdefault("files", [])
    res.setdefault("plan", {})
    res.setdefault("blockers", [])
    return res


def output_kinds(mode, form: dict) -> List[str]:
    fn = getattr(mode, "output_kinds", None)
    if callable(fn):
        return list(fn(form) or [])
    return list(mode.MODE.get("output_kinds") or ["image"])
