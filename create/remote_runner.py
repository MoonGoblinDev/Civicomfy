# ================================================
# File: create/remote_runner.py
# ================================================
"""Create on Civitai (2.0, session D).

Two kinds of run, one job store (``create.jobs``):
- **Form runs**: ``create.form.to_orchestration(form)`` (session C) gives the orchestration body; D forces
  ``outputFormat: png`` and tags it ``civicomfy``.
- **Canvas runs** (``form["mode"] == "canvas"``, built by ``server/routes/CreateRemote.py``): one ``customComfy`` step
  with the canvas's API prompt, AIRs and node-pack URNs, ``minVramGb``, and a Buzz ceiling enforced by cancelling.

``submit`` checks the spending guard (session B), submits with ``wait=0``, then follows the run in a background task
that updates the job (progress, outputs, ``cost`` from ``transactions``, error) until it ends. ``save_outputs``
downloads outputs into ComfyUI's ``output/civicomfy`` and puts the UI workflow back into each PNG.
"""
import asyncio
import io
import json
import logging
import math
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from ..api import orchestration as orch
from ..api.civitai_key import SpendRefused, check_spend, get_civitai_key, record_spend
from . import jobs as jobs_mod

log = logging.getLogger("civicomfy")

BLOB_WAIT_SECONDS = 120.0
TERMINAL_JOB_STATES = ("done", "failed", "cancelled")
# Poll schedule (seconds): fast at first, then every 5 s; the orchestrator docs suggest backing off to 30 s, but a
# person is watching the queue card.
POLL_SCHEDULE = (2, 2, 3, 3, 5)
POLL_STEADY = 5
MAX_POLL_SECONDS = 6 * 3600

_tasks: Dict[str, asyncio.Task] = {}


class RemoteFormError(Exception):
    """The form can't run on Civitai (bad or unsupported settings)."""

    def __init__(self, message: str, code: str = "not_on_civitai", fix: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fix = fix

    def to_dict(self) -> Dict[str, Any]:
        d = {"code": self.code, "message": self.message}
        if self.fix:
            d["fix"] = self.fix
        return d


# ---------------------------------------------------------------------------
# Building the orchestration body
# ---------------------------------------------------------------------------
def _image_data_url(img: Dict[str, Any]) -> str:
    """A ComfyUI {filename, subfolder, type} image as a data URL (Civitai accepts URLs or data URLs)."""
    import base64
    import mimetypes

    import folder_paths
    kind = (img.get("type") or "input").lower()
    if kind not in ("input", "output", "temp"):
        raise RemoteFormError("A source image isn't in ComfyUI's folders.", "invalid_image")
    base = os.path.realpath(folder_paths.get_directory_by_type(kind))
    name = img.get("filename") or ""
    path = os.path.realpath(os.path.join(base, img.get("subfolder") or "", name))
    if not name or os.path.commonpath([base, path]) != base or not os.path.isfile(path):
        raise RemoteFormError(f"The source image {name or ''} isn't there anymore.", "image_missing",
                              "Pick the image again.")
    if os.path.getsize(path) > 20 * 1024 * 1024:
        raise RemoteFormError(f"{name} is over 20 MB; Civitai won't take it as a source image.", "image_too_big",
                              "Use a smaller image.")
    mime = mimetypes.guess_type(path)[0] or "image/png"
    with open(path, "rb") as fh:
        return f"data:{mime};base64,{base64.b64encode(fh.read()).decode('ascii')}"


def _set_path(obj: Any, path: List[Any], value: Any) -> None:
    for p in path[:-1]:
        obj = obj[p]
    obj[path[-1]] = value


def _mode_of(form: Dict[str, Any]):
    """Session C's mode module for a Video / Audio / 3D / background form, or None for the Image form."""
    if form.get("type") in (None, "", "image"):
        return None
    try:
        from . import modes  # session C's registry
    except Exception:
        return None
    try:
        return modes.mode_of(form)
    except Exception:
        return None


# Step types that accept a data URL for their source image; the others need a Civitai-hosted URL (LTX2 and
# Hunyuan3D refuse third-party URLs), so local files are uploaded to Civitai's blob store first.
DATA_URL_STEPS = ("imageGen", "textToImage", "imageBackgroundRemoval", "imageUpscaler")


def _to_orchestration(form: Dict[str, Any]) -> Dict[str, Any]:
    """Session C's form (or a mode form) -> orchestration WorkflowTemplate.

    ``to_orchestration`` returns {"step" | "steps", "workflow": {tags, allowMatureContent, upgradeMode, currencies},
    "images": [{"path", "image"}], "unsupported": [str]}. With "steps", an image path starts with the step index.
    Image-form sources are inlined as data URLs here. Mode-form sources become placeholders ("media:<n>") listed in
    body["_media"]; ``_resolve_media`` swaps them for Civitai URLs right before submitting. Anything in
    ``unsupported`` blocks the run; ValueError -> RemoteFormError.
    """
    if isinstance(form.get("orchestration"), dict):  # already built (tests, or a replay)
        return json.loads(json.dumps(form["orchestration"]))
    mode = _mode_of(form)
    try:
        if mode is not None:
            from . import modes
            form = modes.normalize(mode, form, "civitai")[0]
            res = mode.to_orchestration(form)
        else:
            try:
                from . import form as form_mod  # session C
            except Exception as e:  # pragma: no cover - until C lands
                raise RemoteFormError("The Create form isn't available in this build yet.", "not_ready") from e
            fn = getattr(form_mod, "to_orchestration", None)
            if fn is None:
                raise RemoteFormError("The Create form can't be sent to Civitai in this build yet.", "not_ready")
            norm = getattr(form_mod, "normalize", None)
            if callable(norm):
                form = norm(form, "civitai")[0]
            res = fn(form)
    except ValueError as e:
        raise RemoteFormError(str(e) or "These settings can't run on Civitai.",
                              getattr(e, "code", None) or "not_on_civitai", getattr(e, "fix", None)) from e
    if not isinstance(res, dict):
        raise RemoteFormError("These settings can't run on Civitai.")
    unsupported = [u for u in res.get("unsupported") or [] if u]
    if unsupported:
        raise RemoteFormError("Civitai can't run this exactly as set: " + " ".join(unsupported),
                              "not_on_civitai", "Swap those resources for ones on Civitai, or run it here.")
    if res.get("steps") and not res.get("images") and "workflow" not in res and "step" not in res:
        return res  # already a WorkflowTemplate
    steps = json.loads(json.dumps(res.get("steps") or ([res["step"]] if res.get("step") else [])))
    if not steps:
        raise RemoteFormError("These settings can't run on Civitai.")
    media: List[Dict[str, Any]] = []
    multi = bool(res.get("steps"))
    for item in res.get("images") or []:
        path = list(item["path"])
        if isinstance(item.get("step"), int):  # {"step": i, "path": [...]} (background mode)
            idx = item["step"]
        else:
            idx = path.pop(0) if multi and path and isinstance(path[0], int) else 0
        if mode is None:
            _set_path(steps[idx], path, _image_data_url(item["image"]))
        else:
            token = f"media:{len(media)}"
            _set_path(steps[idx], path, token)
            media.append({"token": token, "step": idx, "image": item["image"]})
    body: Dict[str, Any] = {"steps": steps}
    body.update({k: v for k, v in (res.get("workflow") or {}).items() if v is not None})
    if media:
        body["_media"] = media
    return body


def _local_path(img: Dict[str, Any]) -> str:
    import folder_paths
    kind = (img.get("type") or "input").lower()
    if kind not in ("input", "output", "temp"):
        raise RemoteFormError("A source file isn't in ComfyUI's folders.", "invalid_image")
    base = os.path.realpath(folder_paths.get_directory_by_type(kind))
    name = img.get("filename") or ""
    path = os.path.realpath(os.path.join(base, img.get("subfolder") or "", name))
    if not name or os.path.commonpath([base, path]) != base or not os.path.isfile(path):
        raise RemoteFormError(f"The source file {name or ''} isn't there anymore.", "image_missing",
                              "Pick it again.")
    return path


def media_sizes(media: List[Dict[str, Any]]) -> Dict[str, Tuple[int, int]]:
    """token -> (width, height) for pricing, from local files or known Civitai outputs. No network."""
    sizes: Dict[str, Tuple[int, int]] = {}
    for m in media or []:
        img = m.get("image") or {}
        try:
            if img.get("civitai_job"):
                j = jobs_mod.get_job(str(img["civitai_job"]))
                o = (j.outputs or [])[int(img.get("index") or 0)] if j else {}
                if o.get("width") and o.get("height"):
                    sizes[m["token"]] = (int(o["width"]), int(o["height"]))
            else:
                from PIL import Image
                with Image.open(_local_path(img)) as im:
                    sizes[m["token"]] = im.size
        except Exception:
            continue
    return sizes


async def _resolve_media(body: Dict[str, Any], media: List[Dict[str, Any]], request) -> None:
    """Replace "media:<n>" placeholders with fresh Civitai blob URLs, uploaded local files, or data URLs."""
    if not media:
        return
    client = _client(request)
    fresh: Dict[str, Dict[str, Any]] = {}
    for m in media:
        img = m.get("image") or {}
        step = body["steps"][m["step"]]
        if img.get("civitai_job"):
            j = jobs_mod.get_job(str(img["civitai_job"]))
            if not j or not j.remote_id:
                raise RemoteFormError("That Civitai result isn't in the queue anymore.", "image_missing")
            if j.remote_id not in fresh:
                wf = await asyncio.to_thread(client.get, j.remote_id)
                fresh[j.remote_id] = {b.get("id"): b for b in orch.all_outputs(wf)}
            o = (j.outputs or [])[int(img.get("index") or 0)]
            b = fresh[j.remote_id].get(o.get("blob_id"))
            if not b or not b.get("available") or not b.get("url"):
                raise RemoteFormError("Civitai hasn't released that source file.", "output_withheld")
            url = b["url"]
        elif step.get("$type") in DATA_URL_STEPS:
            url = await asyncio.to_thread(_image_data_url, img)
        else:
            path = _local_path(img)
            with open(path, "rb") as fh:
                data = fh.read()
            up = await asyncio.to_thread(client.upload_blob, data, os.path.basename(path))
            url = up.get("url")
            if not url:
                raise RemoteFormError("Civitai didn't accept the source file.", "upload_failed", "Try again.")
        _replace_token(body["steps"][m["step"]], m["token"], url)


def _replace_token(obj: Any, token: str, value: str) -> Any:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if v == token:
                obj[k] = value
            else:
                _replace_token(v, token, value)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            if v == token:
                obj[i] = value
            else:
                _replace_token(v, token, value)
    return obj


def whatif_safe(body: Dict[str, Any]) -> bool:
    types = [st.get("$type") for st in body.get("steps") or []]
    return bool(types) and all(t in orch.WHATIF_SAFE_STEPS for t in types)


def canvas_body(form: Dict[str, Any]) -> Dict[str, Any]:
    """customComfy body for a canvas run (form built by CreateRemote.run_canvas)."""
    inp: Dict[str, Any] = {
        "workflow": form["prompt"],
        "resources": list(form.get("resources") or []),
        "trace": "logs" if form.get("trace", True) else "none",
    }
    if form.get("min_vram_gb"):
        inp["minVramGb"] = int(form["min_vram_gb"])
    if form.get("max_buzz"):
        # Submit-time affordability gate: reject at once unless the user can afford the ceiling's seconds.
        per_sec = float(form.get("per_second") or 1)
        inp["minimumDurationSeconds"] = max(1, int(float(form["max_buzz"]) / max(per_sec, 0.001)))
    return {"steps": [{"$type": "customComfy", "input": inp}]}


def build_body(form: Dict[str, Any], job_id: Optional[str] = None) -> Dict[str, Any]:
    if form.get("mode") == "canvas":
        body = canvas_body(form)
    else:
        body = _to_orchestration(form)
    tags = list(body.pop("tags", None) or [])
    if job_id:
        tags.append(f"civicomfy-job-{job_id}")
    media = body.pop("_media", None)
    full = orch.workflow_body(body.pop("steps"), tags=tags, **body)
    if media:
        full["_media"] = media  # popped again before anything is sent
    meta = dict(full.get("metadata") or {})
    if job_id:
        meta["civicomfy_job"] = job_id
    if meta:
        full["metadata"] = meta
    return orch.force_png(full)


def _client(request) -> orch.Orchestration:
    return orch.Orchestration(get_civitai_key(request))


# ---------------------------------------------------------------------------
# Contract: estimate / submit
# ---------------------------------------------------------------------------
async def estimate(form: dict, request) -> dict:
    """{"buzz", "accounts", "insufficient", "per_second", "note"} from a free whatif."""
    if form.get("mode") == "canvas":
        return {"buzz": None, "accounts": [], "insufficient": False, "per_second": 1.0,
                "note": "Billed by runtime: 1 Buzz per second of ComfyUI time, charged after the run."}
    if not get_civitai_key(request):
        return {"buzz": None, "accounts": [], "insufficient": False, "per_second": None,
                "note": "Add your Civitai API key in Accounts to see the cost.", "code": "no_key"}
    try:
        body = build_body(form)
        media = body.pop("_media", None) or []
        if not whatif_safe(body):
            price = orch.price_body(body, media_sizes(media))
            if price is None:
                raise RemoteFormError("Civicomfy doesn't know the price of this setup, so it won't run it.",
                                      "price_unknown", "Pick settings with a published price (see the hint).")
            return {"buzz": price, "accounts": [], "insufficient": False, "per_second": None,
                    "note": "From Civitai's published price; the exact charge shows after the run.",
                    "documented": True}
        wf = await asyncio.to_thread(_client(request).whatif, body)
    except RemoteFormError as e:
        return {"buzz": None, "accounts": [], "insufficient": False, "per_second": None, "note": e.message,
                "code": e.code, "fix": e.fix}
    except orch.OrchestrationError as e:
        _note_scope(request, e)
        return {"buzz": None, "accounts": [], "insufficient": e.code == "insufficient_buzz", "per_second": None,
                "note": e.message, "code": e.code, "fix": e.fix,
                **({"resource": e.details} if e.code == "resource_disabled" else {})}
    _note_scope(request)
    cost = orch.summarize_cost(wf)
    note = None
    if cost["insufficient"]:
        note = "Not enough Buzz for this run."
    per_second = None
    for s in wf.get("steps") or []:
        usage = ((s.get("output") or {}).get("usage") or {})
        if isinstance(usage.get("buzzPerSecond"), (int, float)):
            per_second = float(usage["buzzPerSecond"])
    return {"buzz": cost["buzz"], "accounts": cost["accounts"], "insufficient": cost["insufficient"],
            "per_second": per_second, "note": note}


def _note_scope(request, e: Optional["orch.OrchestrationError"] = None) -> None:
    """Tell session B's capability store what a real orchestration call showed ("generate")."""
    try:
        from ..api.civitai_key import note_response
        if e is None:
            note_response(request, "generate", 200, "")
        elif e.code == "forbidden_scope":
            note_response(request, "generate", 403, f"required scope: {e.details or ''}")
    except Exception:
        pass


async def submit(form: dict, request, job, confirm: bool = False) -> None:
    """Check the spending guard, submit (wait=0), then follow the run in the background until it ends.

    Raises SpendRefused (nothing submitted) when the guard refuses, RemoteFormError for settings that can't run on
    Civitai, OrchestrationError when Civitai refuses the submit. The job is marked failed in the last two cases too.
    """
    client = _client(request) if get_civitai_key(request) else None
    try:
        body = build_body(form, job.id)
    except RemoteFormError as e:
        jobs_mod.update_job(job.id, state="failed", error=e.to_dict())
        raise
    media = body.pop("_media", None) or []
    is_canvas = form.get("mode") == "canvas"
    estimated: Optional[float] = None
    if is_canvas:
        estimated = float(form.get("max_buzz") or 0) or None
    elif not whatif_safe(body):
        # No whatif for these step types (Civitai billed a whatif once); use the published price.
        estimated = orch.price_body(body, media_sizes(media))
        if estimated is None:
            e = RemoteFormError("Civicomfy doesn't know the price of this setup, so it won't run it.",
                                "price_unknown", "Pick settings with a published price.")
            jobs_mod.update_job(job.id, state="failed", error=e.to_dict())
            raise e
    elif client is not None:
        try:
            wf = await asyncio.to_thread(client.whatif, body)
            c = orch.summarize_cost(wf)
            estimated = c["buzz"]
            if c["insufficient"]:
                err = {"code": "insufficient_buzz", "message": "Not enough Buzz for this run. No Buzz was spent.",
                       "fix": f"Buy or earn Buzz at {orch.BUZZ_PAGE}, or pick fewer images or a cheaper setup."}
                jobs_mod.update_job(job.id, state="failed", error=err, cost={"buzz": 0, "account": c["account"]})
                raise orch.OrchestrationError(err["code"], err["message"], err["fix"])
        except orch.OrchestrationError as e:
            _note_scope(request, e)
            if job_state(job.id) != "failed":
                jobs_mod.update_job(job.id, state="failed", error=e.to_dict())
            raise
    # Raises SpendRefused before anything is sent (no key / other computer / daily cap / over threshold).
    check_spend(request, estimated or 0, confirm=confirm)
    try:
        await _resolve_media(body, media, request)
    except (RemoteFormError, orch.OrchestrationError) as e:
        jobs_mod.update_job(job.id, state="failed", error=e.to_dict())
        raise
    try:
        wf = await asyncio.to_thread(client.submit, body)
    except orch.OrchestrationError as e:
        _note_scope(request, e)
        jobs_mod.update_job(job.id, state="failed", error=e.to_dict())
        raise
    _note_scope(request)
    wid = wf.get("id")
    expected = orch.summarize_cost(wf)["buzz"] or estimated or 0
    # Count it against today's cap now, so parallel runs can't overshoot; corrected when the real cost is known.
    _safe_record(request, expected)
    jobs_mod.update_job(job.id, state="queued", remote_id=wid, progress=orch.progress_of(wf),
                        cost={"buzz": expected, "account": None, "estimated": True})
    _start_follow(job.id, request, expected)


def _safe_record(request, buzz: Optional[float]) -> None:
    try:
        if buzz:
            record_spend(request, float(buzz))
    except Exception:
        log.warning("Civicomfy: couldn't record spending for today's cap.", exc_info=True)


def job_state(job_id: str) -> Optional[str]:
    j = jobs_mod.get_job(job_id)
    return j.state if j else None


# Set by server/routes/Create.py: async (job_id, request) -> None, run once a Civitai run has outputs.
ON_DONE = None


def _start_follow(job_id: str, request, recorded: float) -> None:
    old = _tasks.get(job_id)
    if old and not old.done():
        return
    key = get_civitai_key(request)
    task = asyncio.get_event_loop().create_task(follow(job_id, key, request, recorded))
    _tasks[job_id] = task
    task.add_done_callback(lambda t: _tasks.pop(job_id, None))


# ---------------------------------------------------------------------------
# Following a run
# ---------------------------------------------------------------------------
def _job_outputs(wf: Dict[str, Any]) -> List[Dict[str, Any]]:
    """job.outputs for a workflow: one entry per output blob, with kind (image | video | audio | 3d) and format.
    3D thumbnails and FBX exports come after the GLB with a role ("preview", "fbx", …)."""
    outs = []
    for step in (wf or {}).get("steps") or []:
        stype = step.get("$type")
        inp = step.get("input") or {}
        for b in orch.step_outputs(step):
            bid = b.get("id") or ""
            kind, fmt = orch.blob_kind(b)
            o = {"kind": kind, "format": fmt, "filename": bid, "subfolder": "", "type": "civitai",
                 "width": b.get("width"), "height": b.get("height"), "url": b.get("url"),
                 "thumb": b.get("previewUrl") or (b.get("url") if kind == "image" else None), "blob_id": bid,
                 "available": bool(b.get("available")), "nsfw_level": b.get("nsfwLevel"),
                 "blocked": b.get("blockedReason")}
            role = b.get("role")
            if role == "thumbnail":
                o["role"], o["kind"] = "preview", "image"
            elif role and role != "model":
                o["role"] = {"fbxModel": "fbx"}.get(role, role)
            if kind in ("video", "audio"):
                dur = b.get("duration") or inp.get("duration")
                if dur is not None:
                    o["duration"] = dur
                if kind == "video" and (b.get("fps") or inp.get("fps")):
                    o["fps"] = b.get("fps") or inp.get("fps")
            if stype == "imageBackgroundRemoval":
                o["alpha"] = True
            outs.append(o)
    return outs


def _trace_url(wf: Dict[str, Any]) -> Optional[str]:
    for s in wf.get("steps") or []:
        t = (s.get("output") or {}).get("traceUrl")
        if t:
            return t
    return None


def _runtime_cost(wf: Dict[str, Any], processing_since: Optional[float]) -> Optional[float]:
    """Buzz spent so far by a runtime-billed (customComfy) step."""
    for s in wf.get("steps") or []:
        usage = (s.get("output") or {}).get("usage") or {}
        per = usage.get("buzzPerSecond")
        secs = usage.get("runtimeSeconds")
        if isinstance(per, (int, float)) and isinstance(secs, (int, float)):
            return per * secs
    if processing_since is not None:
        return time.time() - processing_since  # 1 Buzz per second until usage is reported
    return None


async def follow(job_id: str, key: Optional[str], request=None, recorded: float = 0.0,
                 sleep=asyncio.sleep, blob_wait: float = BLOB_WAIT_SECONDS) -> None:
    """Poll the workflow and mirror it into the job until it ends."""
    job = jobs_mod.get_job(job_id)
    if not job or not job.remote_id:
        return
    client = orch.Orchestration(key)
    wid = job.remote_id
    max_buzz = float(job.form.get("max_buzz") or 0) if job.form.get("mode") == "canvas" else 0.0
    processing_since: Optional[float] = None
    ceiling_hit = False
    started = time.time()
    i = 0
    errors = 0
    wf: Dict[str, Any] = {}
    while True:
        delay = POLL_SCHEDULE[i] if i < len(POLL_SCHEDULE) else POLL_STEADY
        i += 1
        await sleep(delay)
        cur = jobs_mod.get_job(job_id)
        if cur is None:
            return  # deleted meanwhile
        try:
            wf = await asyncio.to_thread(client.get, wid)
            errors = 0
        except orch.OrchestrationError as e:
            errors += 1
            if e.code in ("unauthorized", "not_found", "forbidden_scope") or errors >= 10:
                jobs_mod.update_job(job_id, state="failed", error=e.to_dict())
                return
            continue
        status = wf.get("status")
        if status == "processing" and processing_since is None:
            processing_since = time.time()
        progress = orch.progress_of(wf)
        extra: Dict[str, Any] = {}
        trace = _trace_url(wf)
        if trace:
            progress["trace_url"] = trace
        if max_buzz and status in orch.RUNNING:
            spent = _runtime_cost(wf, processing_since) or 0
            progress["spent"] = round(spent, 2)
            progress["max_buzz"] = max_buzz
            if spent >= max_buzz and not ceiling_hit:
                ceiling_hit = True
                try:
                    await asyncio.to_thread(client.cancel, wid)
                except orch.OrchestrationError:
                    log.warning("Civicomfy: couldn't cancel a run that reached its Buzz ceiling.", exc_info=True)
        if status in orch.RUNNING:
            state = "generating" if status == "processing" else "queued"
            if cur.state == "cancelled":
                continue  # a cancel is in flight; keep polling until Civitai confirms
            jobs_mod.update_job(job_id, state=state, progress=progress, outputs=_job_outputs(wf), **extra)
            if time.time() - started > MAX_POLL_SECONDS:
                jobs_mod.update_job(job_id, state="failed", error={
                    "code": "timeout", "message": "Stopped following this run after 6 hours.",
                    "fix": "Check it under My generations on Civitai."})
                return
            continue
        break
    # Terminal
    def settle(final_wf):
        """The real cost from transactions; today's cap gets the difference from what submit recorded."""
        c = orch.summarize_cost(final_wf)
        if c["buzz"] is not None:
            diff = float(c["buzz"]) - float(recorded or 0)
            if diff > 0:
                _safe_record(request, diff)
        return {"buzz": c["buzz"] or 0, "account": c["account"], "accounts": c["accounts"]}

    cost = orch.summarize_cost(wf)
    cost_out = {"buzz": cost["buzz"] or 0, "account": cost["account"], "accounts": cost["accounts"]}
    status = wf.get("status")
    if status != "succeeded":
        if ceiling_hit:
            err = {"code": "max_buzz_reached",
                   "message": f"Stopped at your ceiling of {max_buzz:g} Buzz.",
                   "fix": "Raise \"Stop if it costs more than\" and run it again."}
            state = "cancelled"
        else:
            err = orch.failure_reason(wf)
            state = "cancelled" if status == "canceled" else "failed"
        cost_out = settle(wf)
        if state == "failed" and err.get("code") == "generation_failed" and not cost["buzz"]:
            err["message"] += " No Buzz was spent."
        jobs_mod.update_job(job_id, state=state, error=err, cost=cost_out, outputs=_job_outputs(wf),
                            progress={**orch.progress_of(wf), **({"trace_url": _trace_url(wf)} if _trace_url(wf) else {})})
        return
    # Succeeded: wait for blobs to be released.
    outs = _job_outputs(wf)
    pending = [o for o in outs if not o["available"] and not o.get("blocked")]
    if pending:
        jobs_mod.update_job(job_id, state="generating", outputs=outs, cost=cost_out,
                            progress={"phase": "finishing", "done": len(outs) - len(pending), "total": len(outs),
                                      "label": "Civitai is still preparing the file"})
        deadline = time.time() + blob_wait
        while pending and time.time() < deadline:
            await sleep(5)
            try:
                wf = await asyncio.to_thread(client.get, wid)
            except orch.OrchestrationError:
                continue
            outs = _job_outputs(wf)
            pending = [o for o in outs if not o["available"] and not o.get("blocked")]
            jobs_mod.update_job(job_id, outputs=outs, progress={
                "phase": "finishing", "done": len(outs) - len(pending), "total": len(outs),
                "label": "Civitai is still preparing the file"})
    cost_out = settle(wf)
    ready = [o for o in outs if o["available"]]
    blocked = [o for o in outs if o.get("blocked")]
    error = None
    if not ready:
        if blocked:
            error = {"code": "content_blocked", "message": "Civitai blocked this run's output.",
                     "fix": "Rework the prompt; the same input will be blocked again."}
        else:
            error = {"code": "output_withheld", "message": "Civitai didn't release this output.",
                     "fix": "Civitai withholds some outputs (often blank or tiny images). Try again with real content."}
    elif len(ready) < len(outs):
        error = {"code": "some_withheld",
                 "message": f"Civitai released {len(ready)} of {len(outs)} outputs.",
                 "fix": "The others were withheld or blocked by Civitai."}
    jobs_mod.update_job(job_id, state="done" if ready else "failed", outputs=outs, cost=cost_out, error=error,
                        progress={"phase": "done", "done": len(ready), "total": len(outs), "label": "Done",
                                  **({"trace_url": _trace_url(wf)} if _trace_url(wf) else {})})
    if ready and ON_DONE is not None:
        try:  # Create.py saves the outputs into ComfyUI's output folder (and so onto its Assets tab)
            await ON_DONE(job_id, request)
        except Exception:
            log.warning("Civicomfy: couldn't save a finished Civitai run to the output folder.", exc_info=True)


def resume_pending(key_for_request=None) -> int:
    """After a restart, follow Civitai jobs that were still running. Returns how many were resumed."""
    n = 0
    try:
        jobs = jobs_mod.list_jobs(200)
    except Exception:
        return 0
    for j in jobs:
        if j.target == "civitai" and j.remote_id and j.state not in TERMINAL_JOB_STATES:
            key = get_civitai_key(None)
            if not key:
                continue
            try:
                task = asyncio.get_event_loop().create_task(follow(j.id, key, None, 0.0))
            except RuntimeError:
                return n
            _tasks[j.id] = task
            n += 1
    return n


# ---------------------------------------------------------------------------
# Cancel / delete / save (called from session C's Create.py)
# ---------------------------------------------------------------------------
async def cancel(job, request) -> None:
    if not job.remote_id:
        jobs_mod.update_job(job.id, state="cancelled", error={"code": "cancelled", "message": "Cancelled."})
        return
    client = _client(request)
    try:
        await asyncio.to_thread(client.cancel, job.remote_id)
    except orch.OrchestrationError as e:
        if e.code != "conflict":  # already finished: leave the job as the poller sees it
            raise
        return
    jobs_mod.update_job(job.id, state="cancelled",
                        error={"code": "cancelled", "message": "Cancelled. Civitai charges only for runtime used."})
    t = _tasks.get(job.id)
    if t is None or t.done():
        _start_follow(job.id, request, float((job.cost or {}).get("buzz") or 0))


async def delete(job, request) -> None:
    """Delete the run on Civitai too (its outputs go with it)."""
    t = _tasks.pop(job.id, None)
    if t and not t.done():
        t.cancel()
    if job.remote_id and get_civitai_key(request):
        try:
            await asyncio.to_thread(_client(request).delete, job.remote_id)
        except orch.OrchestrationError as e:
            if e.code != "not_found":
                raise


async def _graphs_for(job, request) -> Dict[str, Any]:
    """{"workflow": UI graph or None, "prompt": API graph or None} to write back into saved PNGs: the canvas's own
    graphs, or session C's graph_for_form for form runs (None for API-only families)."""
    form = job.form or {}
    if form.get("mode") == "canvas":
        wf = form.get("workflow")
        return {"workflow": wf if isinstance(wf, dict) else None, "prompt": form.get("prompt")}
    if form.get("mode") == "upscale":
        return {"workflow": None, "prompt": None}
    try:
        from .resolve import Env, graph_for_form  # session C
        res = await graph_for_form(form, Env(request))
    except Exception:
        log.info("Civicomfy: couldn't rebuild the UI workflow for a Civitai run.", exc_info=True)
        return {"workflow": None, "prompt": None}
    res = res or {}
    wf = res.get("workflow")
    return {"workflow": wf if isinstance(wf, dict) and isinstance(wf.get("nodes"), list) else None,
            "prompt": res.get("prompt") if isinstance(res.get("prompt"), dict) else None}


def embed_workflow(png: bytes, workflow: Optional[Dict[str, Any]], prompt: Optional[Dict[str, Any]] = None) -> bytes:
    """Return PNG bytes with ComfyUI's "workflow" (and "prompt" if missing) text chunks set."""
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo

    im = Image.open(io.BytesIO(png))
    if im.format != "PNG":
        return png
    info = PngInfo()
    existing = dict(getattr(im, "text", {}) or {})
    for k, v in existing.items():
        if k in ("workflow",) and workflow is not None:
            continue
        if isinstance(v, str):
            info.add_text(k, v)
    if workflow is not None:
        info.add_text("workflow", json.dumps(workflow, separators=(",", ":")))
    if prompt is not None and "prompt" not in existing:
        info.add_text("prompt", json.dumps(prompt, separators=(",", ":")))
    out = io.BytesIO()
    im.save(out, format="PNG", pnginfo=info, compress_level=4)
    return out.getvalue()


MEDIA_CONTAINERS = {"mp4": "mp4", "webm": "webm", "mov": "mov", "mp3": "mp3", "wav": "wav", "flac": "flac"}


def _run_info(job, wf: Dict[str, Any]) -> Dict[str, Any]:
    """What a saved file records about the Civitai run that made it."""
    form = job.form or {}
    step = ((wf or {}).get("steps") or [{}])[0]
    inp = {k: v for k, v in (step.get("input") or {}).items()
           if not (isinstance(v, str) and (v.startswith("data:") or v.startswith("http")))}
    return {"source": "civitai", "workflow_id": job.remote_id, "job": job.id, "type": form.get("type") or "image",
            "step": step.get("$type"), "input": inp, "cost": job.cost}


def remux_with_metadata(data: bytes, ext: str, meta: Dict[str, Any]) -> bytes:
    """Copy a video/audio file's streams into a new container with ComfyUI-style metadata tags ("prompt",
    "workflow" as JSON strings, like SaveVideo/SaveAudio) plus "civicomfy". No re-encoding."""
    import av  # ComfyUI ships PyAV

    src = av.open(io.BytesIO(data))
    out_buf = io.BytesIO()
    fmt = MEDIA_CONTAINERS[ext]
    # Like ComfyUI's SaveVideo: mp4/mov keep custom tags only with use_metadata_tags.
    opts = {"movflags": "use_metadata_tags"} if fmt in ("mp4", "mov") else {}
    dst = av.open(out_buf, mode="w", format=fmt, options=opts)
    try:
        for k, v in src.metadata.items():
            dst.metadata[k] = v
        for k, v in meta.items():
            dst.metadata[k] = v if isinstance(v, str) else json.dumps(v, separators=(",", ":"))
        streams = {}
        for st in src.streams:
            if st.type in ("video", "audio"):
                streams[st.index] = dst.add_stream_from_template(st)
        for packet in src.demux():
            if packet.dts is None or packet.stream.index not in streams:
                continue
            packet.stream = streams[packet.stream.index]
            dst.mux(packet)
    finally:
        dst.close()
        src.close()
    return out_buf.getvalue()


def _to_png(data: bytes) -> bytes:
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        out = io.BytesIO()
        im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB").save(out, format="PNG", compress_level=4)
        return out.getvalue()


def _output_dir() -> str:
    import folder_paths
    d = os.path.join(folder_paths.get_output_directory(), "civicomfy")
    os.makedirs(d, exist_ok=True)
    return d


def _unique_name(directory: str, base: str, ext: str) -> str:
    n = 1
    while True:
        name = f"{base}_{n:05d}_{ext}"
        if not os.path.exists(os.path.join(directory, name)):
            return name
        n += 1


async def save_outputs(job, request, index: Optional[int] = None) -> List[Dict[str, Any]]:
    """Download outputs into output/civicomfy with the UI workflow added. Returns [{filename, subfolder, type}]."""
    if not job.remote_id:
        raise orch.OrchestrationError("not_found", "This run has nothing on Civitai to save.")
    client = _client(request)
    wf = await asyncio.to_thread(client.get, job.remote_id)  # fresh signed URLs
    outs = _job_outputs(wf)
    if index is not None:
        if index < 0 or index >= len(outs):
            raise orch.OrchestrationError("not_found", "That output doesn't exist.")
        outs = [outs[index]]
    graphs = await _graphs_for(job, request)
    if (job.form or {}).get("mode") == "upscale":
        # An upscale keeps the generation info of the image it came from (Civitai's upscaler returns a bare JPEG).
        src = jobs_mod.get_job((job.form or {}).get("source_job") or "")
        if src is not None:
            graphs = await _graphs_for(src, request)
    ui_wf, api_prompt = graphs["workflow"], graphs["prompt"]
    directory = _output_dir()
    saved: List[Dict[str, Any]] = []
    for o in outs:
        if not o["available"]:
            b = await asyncio.to_thread(client.wait_blob_available, job.remote_id, o["blob_id"], 30.0, 5.0)
            if not b:
                continue
            o["url"] = b.get("url")
        data = await asyncio.to_thread(client.download_blob, o["url"])
        ext = os.path.splitext(o["blob_id"])[1].lstrip(".").lower() or "png"
        if ext in ("jpg", "jpeg", "webp") and o["kind"] == "image" and (ui_wf or api_prompt):
            try:  # PNG so ComfyUI's prompt and workflow chunks can travel with the image
                data = await asyncio.to_thread(_to_png, data)
                ext = "png"
            except Exception:
                log.info("Civicomfy: couldn't convert a Civitai output to PNG.", exc_info=True)
        info = _run_info(job, wf)
        if ext == "png":
            try:
                data = await asyncio.to_thread(embed_workflow, data, ui_wf, api_prompt)
            except Exception:
                log.info("Civicomfy: couldn't add the workflow to a saved PNG.", exc_info=True)
        elif o["kind"] in ("video", "audio") and ext in MEDIA_CONTAINERS:
            meta = {"civicomfy": info}
            if api_prompt:
                meta["prompt"] = api_prompt
            if ui_wf:
                meta["workflow"] = ui_wf
            try:
                data = await asyncio.to_thread(remux_with_metadata, data, ext, meta)
            except Exception:
                log.info("Civicomfy: couldn't write metadata into a saved %s.", ext, exc_info=True)
        stem = f"civitai_{job.id}" + (f"_{o['role']}" if o.get("role") else "")
        name = _unique_name(directory, stem, "." + ext)
        path = os.path.join(directory, name)
        tmp = path + ".part"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
        if o["kind"] == "3d":  # GLB/FBX carry no ComfyUI metadata: a sidecar next to the file
            sidecar = {"civicomfy": info, "prompt": api_prompt, "workflow": ui_wf}
            with open(os.path.splitext(path)[0] + ".json", "w", encoding="utf-8") as fh:
                json.dump({k: v for k, v in sidecar.items() if v is not None}, fh, indent=1)
        width, height = o.get("width"), o.get("height")
        if not (width and height) and o["kind"] == "image":
            try:
                from PIL import Image
                with Image.open(io.BytesIO(data)) as im:
                    width, height = im.size
            except Exception:
                pass
        entry = {"filename": name, "subfolder": "civicomfy", "type": "output", "kind": o["kind"],
                 "width": width, "height": height, "format": ext}
        for k in ("duration", "fps", "role", "alpha"):
            if o.get(k) is not None:
                entry[k] = o[k]
        saved.append(entry)
    if not saved:
        raise orch.OrchestrationError("output_withheld", "Civitai didn't release these outputs.",
                                      "Try again in a minute; tiny or blank outputs are never released.")
    return saved


# ---------------------------------------------------------------------------
# Upscale (imageUpscaler), called from session C's create/upscale route
# ---------------------------------------------------------------------------
DEFAULT_UPSCALER = "urn:air:other:upscaler:civitai:147759@164821"  # 4x-Remacri, Civitai's default
# Per-image model fee Civitai adds on top of the documented price (cost.fees, live 2026-12-04: 512² at 4x cost
# base 2 + 0.25 = 3 after rounding up the total).
UPSCALER_FEE = 0.25


def upscale_price(width: Optional[int], height: Optional[int], repeats: int = 1) -> float:
    """Civitai's documented imageUpscaler price: max(1, ceil(megapixels)) x 2^repeats. Unknown size counts as 2 MP."""
    mp = (width * height / 1_000_000) if width and height else 2.0
    return float(max(1, math.ceil(mp)) * (2 ** max(1, min(3, int(repeats)))))


def _upscale_repeats(upscaler: Dict[str, Any]) -> int:
    """numberOfRepeats from the form: explicit, else from the total scale (4x-Remacri is 4x per pass)."""
    for k in ("number_of_repeats", "numberOfRepeats", "repeats"):
        if isinstance(upscaler.get(k), int):
            return max(1, min(3, upscaler[k]))
    scale = upscaler.get("scale") or 4
    try:
        return max(1, min(3, round(math.log(float(scale), 4))))
    except (TypeError, ValueError):
        return 1


def _image_size(data: bytes) -> Tuple[Optional[int], Optional[int]]:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            return im.size
    except Exception:
        return None, None


async def _upscale_sources(source_job, indexes: List[int], request) -> List[Dict[str, Any]]:
    """[{"image": URL or data URL, "width", "height"}] for the chosen outputs of a finished job."""
    outs = source_job.outputs or []
    fresh: Dict[str, Dict[str, Any]] = {}
    if source_job.target == "civitai" and source_job.remote_id:
        wf = await asyncio.to_thread(_client(request).get, source_job.remote_id)  # fresh signed URLs
        fresh = {b.get("id"): b for b in orch.all_outputs(wf)}
    res = []
    for i in indexes:
        if i < 0 or i >= len(outs):
            raise RemoteFormError("That image isn't in this batch anymore.", "bad_index")
        o = outs[i]
        w, h = o.get("width"), o.get("height")
        blob = fresh.get(o.get("blob_id")) if o.get("blob_id") else None
        if blob is not None:
            if not blob.get("available") or not blob.get("url"):
                raise RemoteFormError("Civitai hasn't released this image, so it can't be upscaled.", "output_withheld")
            res.append({"image": blob["url"], "width": w or blob.get("width"), "height": h or blob.get("height")})
            continue
        ref = o.get("saved") if isinstance(o.get("saved"), dict) else o
        if ref.get("type") not in ("output", "input", "temp") or not ref.get("filename"):
            raise RemoteFormError("This image isn't on Civitai or in ComfyUI's folders anymore.", "gone")
        url = await asyncio.to_thread(_image_data_url, ref)
        if not (w and h):
            import base64
            w, h = _image_size(base64.b64decode(url.split(",", 1)[1]))
        res.append({"image": url, "width": w, "height": h})
    return res


def upscale_body(sources: List[Dict[str, Any]], upscaler: Dict[str, Any], priority: Optional[str],
                 job_id: Optional[str] = None) -> Dict[str, Any]:
    repeats = _upscale_repeats(upscaler or {})
    model = (upscaler or {}).get("air") or (upscaler or {}).get("model") or DEFAULT_UPSCALER
    steps = []
    for n, src in enumerate(sources):
        step: Dict[str, Any] = {"$type": "imageUpscaler", "name": f"upscale-{n}",
                                "input": {"image": src["image"], "numberOfRepeats": repeats}}
        if model != DEFAULT_UPSCALER:
            step["input"]["model"] = model
        if priority:
            step["priority"] = priority
        steps.append(step)
    tags = ["civicomfy-upscale"] + ([f"civicomfy-job-{job_id}"] if job_id else [])
    body = orch.workflow_body(steps, tags=tags)
    if job_id:
        body["metadata"] = {"civicomfy_job": job_id}
    return body


async def upscale(source_job, indexes: List[int], request, job, confirm: bool = False) -> None:
    """Upscale outputs of a finished job on Civitai (imageUpscaler, 4x-Remacri by default).

    Same contract as submit: raises SpendRefused before anything is sent; otherwise returns once Civitai accepts
    the run and follows it in the background. No whatif: imageUpscaler isn't on the whatif allow-list, so the
    spending guard gets Civitai's price: max(1, ceil(MP)) x 2^repeats plus the model fee per image, rounded up.
    """
    form = job.form or {}
    upscaler = form.get("upscaler") or {}
    try:
        sources = await _upscale_sources(source_job, list(indexes), request)
    except RemoteFormError as e:
        jobs_mod.update_job(job.id, state="failed", error=e.to_dict())
        raise
    except orch.OrchestrationError as e:
        jobs_mod.update_job(job.id, state="failed", error=e.to_dict())
        raise
    repeats = _upscale_repeats(upscaler)
    estimated = float(math.ceil(sum(upscale_price(s.get("width"), s.get("height"), repeats) + UPSCALER_FEE
                                    for s in sources)))
    check_spend(request, estimated, confirm=confirm)  # raises SpendRefused; nothing sent
    body = upscale_body(sources, upscaler, form.get("priority"), job.id)
    try:
        wf = await asyncio.to_thread(_client(request).submit, body)
    except orch.OrchestrationError as e:
        _note_scope(request, e)
        jobs_mod.update_job(job.id, state="failed", error=e.to_dict())
        raise
    _note_scope(request)
    expected = orch.summarize_cost(wf)["buzz"] or estimated
    _safe_record(request, expected)
    jobs_mod.update_job(job.id, state="queued", remote_id=wf.get("id"), progress=orch.progress_of(wf),
                        cost={"buzz": expected, "account": None, "estimated": True})
    _start_follow(job.id, request, expected)


async def query_generations(request, cursor: Optional[str] = None, take: int = 20,
                            only_civicomfy: bool = False) -> Dict[str, Any]:
    """My generations: runs on Civitai (from Civicomfy or civitai.com), newest first."""
    client = _client(request)
    tags = (orch.CIVICOMFY_TAG,) if only_civicomfy else ()
    res = await asyncio.to_thread(client.query, tags, cursor, take)
    items = []
    for wf in res["items"]:
        step = (wf.get("steps") or [{}])[0]
        inp = step.get("input") or {}
        items.append({
            "id": wf.get("id"), "status": wf.get("status"), "created_at": wf.get("createdAt"),
            "tags": wf.get("tags") or [], "type": step.get("$type"),
            "prompt": inp.get("prompt") if isinstance(inp.get("prompt"), str) else None,
            "input": {k: v for k, v in inp.items() if k != "workflow"} if isinstance(inp, dict) else {},
            "outputs": _job_outputs(wf), "cost": orch.summarize_cost(wf),
            "error": orch.failure_reason(wf) if wf.get("status") in ("failed", "expired", "canceled") else None,
        })
    return {"items": items, "next_cursor": res.get("next")}
