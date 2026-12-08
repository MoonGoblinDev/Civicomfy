"""Run a Create form on this machine (2.0). OWNER: session C.

A local job:
1. downloads every missing file the resolver listed (checkpoint, LoRAs, embeddings, VAE, ControlNets, the
   family's companions) through Civicomfy's download queue, as one group;
2. builds the graph (create/graph_builder.py) and queues it on ComfyUI's own queue through ComfyUI's `/prompt`
   route on loopback, tagged `extra_data.civicomfy_job` and carrying the UI workflow for the PNG;
3. follows ComfyUI's execution events for its `prompt_id` (by observing `PromptServer.send_sync`), mapping them to
   job progress ("Downloading 1 of 2 files", then "step 18 of 30") and outputs.

Cancel stops our downloads, or removes the prompt from ComfyUI's queue / interrupts it while it runs.
`save_outputs` copies results into ComfyUI's output folder with metadata (PNG keeps the prompt and workflow;
JPEG and WebP carry them in EXIF, as ComfyUI's own WebP saver does).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from . import graph_builder as GB
from . import jobs as J
from . import resolve as R

log = logging.getLogger("civicomfy")

_POLL = 1.0
_tasks: Dict[str, asyncio.Task] = {}
_prompt_to_job: Dict[str, str] = {}
_job_state: Dict[str, dict] = {}       # job id -> {"prompt_id", "download_ids", "steps", "output_node", ...}
_lock = threading.RLock()
_hooked = False


# ------------------------------------------------------------------------------------------------
# ComfyUI plumbing
# ------------------------------------------------------------------------------------------------
def _server():
    import server
    return server.PromptServer.instance


def _base_url() -> str:
    ps = _server()
    addr = getattr(ps, "address", None) or "127.0.0.1"
    if addr in ("0.0.0.0", "::", "", None):
        addr = "127.0.0.1"
    if ":" in addr and not addr.startswith("["):
        addr = f"[{addr}]"
    scheme = "http"
    try:
        from comfy.cli_args import args
        if getattr(args, "tls_keyfile", None) and getattr(args, "tls_certfile", None):
            scheme = "https"
    except Exception:
        pass
    return f"{scheme}://{addr}:{getattr(ps, 'port', 8188)}"


async def _comfy_post(path: str, body: dict) -> tuple:
    import aiohttp
    url = f"{_base_url()}{path}"
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as s:
        async with s.post(url, json=body, ssl=False) as r:
            try:
                data = await r.json(content_type=None)
            except Exception:
                data = {"text": (await r.text())[:500]}
            return r.status, data


def install_hook() -> None:
    """Observe ComfyUI's execution events (they carry prompt_id) by wrapping PromptServer.send_sync once."""
    global _hooked
    if _hooked:
        return
    try:
        ps = _server()
        original = ps.send_sync
    except Exception:
        return

    def send_sync(event, data, sid=None):
        try:
            original(event, data, sid)
        finally:
            try:
                if isinstance(data, dict) and data.get("prompt_id") in _prompt_to_job:
                    _on_event(event, data)
            except Exception:
                log.debug("[Civicomfy] Create: event handler failed", exc_info=True)

    send_sync._civicomfy = True  # type: ignore[attr-defined]
    if not getattr(original, "_civicomfy", False):
        ps.send_sync = send_sync
    _hooked = True


# ------------------------------------------------------------------------------------------------
# events -> job
# ------------------------------------------------------------------------------------------------
def _on_event(event: str, data: dict) -> None:
    pid = data.get("prompt_id")
    with _lock:
        jid = _prompt_to_job.get(pid)
        st = _job_state.get(jid) if jid else None
    if not jid or st is None:
        return
    job = J.get_job(jid)
    if job is None or job.terminal:
        return
    qty = int((job.form or {}).get("quantity") or 1)
    what = f"{qty} images" if qty > 1 else "Image"
    if event == "execution_start":
        J.update_job(jid, state="generating",
                     progress={"phase": "generating", "done": 0, "total": 0, "label": "Starting"})
    elif event == "executing" and data.get("node"):
        cls = st.get("classes", {}).get(str(data["node"]))
        label = _NODE_LABELS.get(cls)
        if label and st.get("last_label") != label:
            st["last_label"] = label
            J.update_job(jid, state="generating", progress={"phase": "generating", "done": 0, "total": 0,
                                                            "label": label})
    elif event == "progress":
        node = str(data.get("node") or "")
        cls = st.get("classes", {}).get(node)
        if cls == "ImageUpscaleWithModel":
            v, m = int(data.get("value") or 0), int(data.get("max") or 0)
            ups = [n for n, c in st.get("classes", {}).items() if c == "ImageUpscaleWithModel"]
            which = f"image {ups.index(node) + 1} of {len(ups)} · " if len(ups) > 1 and node in ups else ""
            J.update_job(jid, state="generating", progress={"phase": "generating", "done": v, "total": m,
                                                            "label": f"Upscaling {which}tile {v} of {m}"})
        elif cls in ("KSampler", "KSamplerAdvanced", "SamplerCustomAdvanced"):
            v, m = int(data.get("value") or 0), int(data.get("max") or 0)
            label = f"{what} · step {v} of {m}"
            passes = st.get("sampler_nodes") or []
            if len(passes) > 1 and node in passes:
                label = f"{what} · pass {passes.index(node) + 1} of {len(passes)} · step {v} of {m}"
            J.update_job(jid, state="generating", progress={"phase": "generating", "done": v, "total": m,
                                                            "label": label})
    elif event == "executed":
        nodes = [str(n) for n in (st.get("output_nodes") or [st.get("output_node")]) if n is not None]
        node = str(data.get("node"))
        outs = outputs_from_ui(data.get("output") or {}) if node in nodes else []
        if outs:
            by_node = st.setdefault("outputs_by_node", {})
            by_node[node] = outs
            combined = [o for n in nodes for o in by_node.get(n, [])]  # in graph order (one save node per upscale)
            st["outputs"] = combined
            J.update_job(jid, outputs=combined)
    elif event == "execution_cached":
        pass
    elif event == "execution_success":
        _finish(jid, "done")
    elif event == "execution_error":
        msg = str(data.get("exception_message") or "ComfyUI stopped with an error.").strip()
        _finish(jid, "failed", _error_from_exception(msg, data.get("node_type")))
    elif event == "execution_interrupted":
        _finish(jid, "cancelled")


_VIDEO_EXT = (".mp4", ".webm", ".mov", ".mkv", ".gif")
_AUDIO_EXT = (".flac", ".mp3", ".wav", ".ogg", ".opus", ".m4a")
_3D_EXT = (".glb", ".gltf", ".obj", ".ply", ".stl", ".fbx", ".usdz")


def kind_of(filename: str, key: str = "images", animated: bool = False) -> str:
    low = str(filename or "").lower()
    if key == "audio" or low.endswith(_AUDIO_EXT):
        return "audio"
    if low.endswith(_3D_EXT):
        return "3d"
    if low.endswith(_VIDEO_EXT) or (animated and low.endswith((".webp", ".png"))):
        return "video"
    return "image"


def outputs_from_ui(ui: dict) -> List[dict]:
    """A node's executed "output" -> job outputs with a kind: images, videos (SaveVideo reports them as animated
    images), audio, and 3D files (Preview3D's "result" path, SaveGLB's "3d" entries)."""
    out: List[dict] = []
    animated = bool((ui.get("animated") or [False])[0]) if isinstance(ui.get("animated"), (list, tuple)) else False
    for key, items in ui.items():
        if key == "animated" or not isinstance(items, (list, tuple)):
            continue
        for it in items:
            if isinstance(it, dict) and it.get("filename"):
                kind = kind_of(it["filename"], key, animated)
                o = {"kind": kind, "filename": it["filename"], "subfolder": it.get("subfolder", ""),
                     "type": it.get("type", "output"), "format": os.path.splitext(it["filename"])[1].lstrip(".").lower()}
                if kind == "image":
                    o["width"], o["height"] = _image_size(o)
                out.append(o)
            elif key == "result" and isinstance(it, str) and it.lower().endswith(_3D_EXT):
                rel = it.replace("\\", "/").split(" [")[0]
                sub, name = os.path.split(rel)
                out.append({"kind": "3d", "filename": name, "subfolder": sub, "type": "output",
                            "format": os.path.splitext(name)[1].lstrip(".").lower()})
    return out


_NODE_LABELS = {
    "CheckpointLoaderSimple": "Loading the checkpoint", "UNETLoader": "Loading the model",
    "CLIPLoader": "Loading the text encoder", "DualCLIPLoader": "Loading the text encoders",
    "CLIPTextEncode": "Reading the prompt", "VAEDecode": "Decoding", "SaveImage": "Saving",
    "AIO_Preprocessor": "Preparing the control image", "LoraLoader": "Applying LoRAs",
    "LoraLoaderModelOnly": "Applying LoRAs", "UpscaleModelLoader": "Loading the upscale model",
    "ImageUpscaleWithModel": "Upscaling",
}


def count_label(outputs: List[dict]) -> str:
    """"2 images", "1 video", "1 video · 1 image"..."""
    counts: Dict[str, int] = {}
    for o in outputs or []:
        counts[o.get("kind") or "image"] = counts.get(o.get("kind") or "image", 0) + 1
    names = {"image": ("image", "images"), "video": ("video", "videos"), "audio": ("audio clip", "audio clips"),
             "3d": ("3D model", "3D models")}
    parts = [f"{n} {names.get(k, (k, k + 's'))[0 if n == 1 else 1]}" for k, n in counts.items()]
    return " · ".join(parts) or "0 images"


def _error_from_exception(msg: str, node_type: Optional[str]) -> dict:
    low = msg.lower()
    if "out of memory" in low or "mps backend out of memory" in low or "allocate" in low and "memory" in low:
        return {"code": "out_of_memory", "message": "Your GPU ran out of memory.",
                "fix": "Lower the size or quantity, close other apps, or run it on Civitai."}
    if "value not in list" in low or "not found" in low and ("ckpt" in low or "lora" in low or "model" in low):
        return {"code": "missing_file", "message": msg[:300], "fix": "Check the file is in the right folder, then retry."}
    where = f" in {node_type}" if node_type else ""
    return {"code": "comfy_error", "message": f"ComfyUI stopped{where}: {msg[:300]}"}


def _image_size(im: dict):
    try:
        import folder_paths
        from PIL import Image
        base = {"output": folder_paths.get_output_directory(), "temp": folder_paths.get_temp_directory(),
                "input": folder_paths.get_input_directory()}.get(im.get("type", "output"))
        path = os.path.join(base, im.get("subfolder", ""), im["filename"])
        with Image.open(path) as img:
            return img.width, img.height
    except Exception:
        return None, None


def _finish(jid: str, state: str, error: Optional[dict] = None) -> None:
    with _lock:
        st = _job_state.get(jid) or {}
        pid = st.get("prompt_id")
    job = J.get_job(jid)
    if job is None or job.terminal:
        return
    fields: Dict[str, Any] = {"state": state}
    if state == "done":
        outs = st.get("outputs") or job.outputs or []
        n = len(outs)
        fields["progress"] = {"phase": "done", "done": n, "total": n, "label": count_label(outs)}
    elif state == "cancelled":
        fields["progress"] = {"phase": "cancelled", "done": 0, "total": 0, "label": "Cancelled"}
    else:
        fields["progress"] = {"phase": "failed", "done": 0, "total": 0, "label": "Failed"}
    if error:
        fields["error"] = error
    if st.get("outputs") and not job.outputs:
        fields["outputs"] = st["outputs"]
    J.update_job(jid, **fields)
    with _lock:
        if pid:
            _prompt_to_job.pop(pid, None)


# ------------------------------------------------------------------------------------------------
# downloads
# ------------------------------------------------------------------------------------------------
def _manager():
    from ..downloader.manager import manager
    return manager


async def _queue_downloads(items: List[dict], group: str, request) -> List[dict]:
    """Queue `items` (the resolver's download dicts) as one download group.
    -> [{"index", "download_id"|None, "status": "queued"|"exists"|"error", "filename", "error"?, "status_code"?}]

    Uses session A's queue_download_items (same validation, folders and hash checks as /download_files, keys
    from the request's user); older builds fall back to the route's planning code in-process."""
    from ..server.routes import DownloadFiles as DF
    if hasattr(DF, "queue_download_items"):
        res = await DF.queue_download_items(items, group=group, request=request)
        return list((res or {}).get("results") or [])
    from ..server.routes._download_common import ItemError
    ctx = DF._Ctx({})
    plans = await asyncio.gather(*(DF._plan_item(ctx, it) for it in items), return_exceptions=True)
    out, seen = [], {}
    for i, (it, plan) in enumerate(zip(items, plans)):
        try:
            if isinstance(plan, BaseException):
                raise plan
            out.append(DF._finish(ctx, i, plan, seen))
        except ItemError as e:
            out.append({"index": i, "status": "error", "filename": DF._item_label(it), "error": e.message,
                        "details": e.details, "status_code": e.status})
        except Exception as e:
            log.warning("[Civicomfy] Create: queueing %s failed: %s", DF._item_label(it), e, exc_info=True)
            out.append({"index": i, "status": "error", "filename": DF._item_label(it), "error": "Internal error"})
    return out


def _download_snapshot(ids: List[str]) -> Dict[str, dict]:
    st = _manager().get_status()
    by_id = {}
    for bucket in ("history", "queue", "active"):
        for item in st.get(bucket) or []:
            if item.get("id") in ids:
                by_id[item["id"]] = item
    return by_id


# ------------------------------------------------------------------------------------------------
# run
# ------------------------------------------------------------------------------------------------
async def start(raw_form: dict, request=None) -> J.Job:
    """Resolve, create the job and run it in the background. Raises ValueError with the blocker message when
    the form can't run here (the route turns it into a 400/409)."""
    install_hook()
    res = await R.resolve(raw_form, "local", R.Env(request))
    if not res["can_run"]["local"]:
        raise RunRefused(res)
    from .form import fill_seed
    form = fill_seed(res["form"])
    job = J.create_job("local", form)
    task = asyncio.ensure_future(_run(job.id, res, request))
    _tasks[job.id] = task
    task.add_done_callback(lambda _t, jid=job.id: _tasks.pop(jid, None))
    return J.get_job(job.id)


async def start_upscale(source: J.Job, indexes: List[int], request=None, images: Optional[List[dict]] = None) -> J.Job:
    """Upscale results of `source` on this machine (4x, RealESRGAN x4plus from the companion catalog, downloaded
    first when it's missing). `images` are ComfyUI file refs; by default the source job's outputs at `indexes`."""
    install_hook()
    refs = images if images is not None else [source.outputs[i] for i in indexes]
    from ..companions import catalog
    v = catalog.get_variant(GB.UPSCALER_VARIANT)
    if not v:
        raise ValueError("The upscale model isn't in the companion catalog.")
    env = R.Env(request)
    hit = env.installed(v.get("folder") or "upscale_models", v["filename"], sha256=v.get("sha256"))
    downloads = [] if hit else [{"name": "RealESRGAN x4plus", "folder": v.get("folder") or "upscale_models",
                                 "filename": v["filename"], "size": int(v.get("size") or 0),
                                 "download": {"source": "catalog", "variant_id": GB.UPSCALER_VARIANT}}]
    sf = source.form or {}
    w = next((o.get("width") for o in refs if o.get("width")), sf.get("width"))
    h = next((o.get("height") for o in refs if o.get("height")), sf.get("height"))
    form = {"mode": "upscale", "operation": "upscale", "ecosystem": sf.get("ecosystem"), "source_job": source.id,
            "source_indexes": list(indexes), "images": [{k: o[k] for k in ("filename", "subfolder", "type") if k in o}
                                                        for o in refs],
            "upscaler": {"name": "RealESRGAN x4plus", "scale": 4, "variant_id": GB.UPSCALER_VARIANT},
            "prompt": sf.get("prompt") or "", "quantity": len(refs),
            "width": (w or 0) * 4 or None, "height": (h or 0) * 4 or None, "save_to_output": True}
    job = J.create_job("local", form)
    res = {"kind": "upscale", "upscaler_name": (hit or {}).get("name") or v["filename"], "download_files": downloads}
    task = asyncio.ensure_future(_run(job.id, res, request))
    _tasks[job.id] = task
    task.add_done_callback(lambda _t, jid=job.id: _tasks.pop(jid, None))
    return J.get_job(job.id)


class RunRefused(Exception):
    def __init__(self, resolved: dict):
        why = resolved["can_run"].get("why", {}).get("local") or "This can't run on this machine."
        super().__init__(why)
        self.resolved = resolved
        self.message = why
        first = next((b for b in resolved.get("blockers") or [] if b.get("message")), None)
        self.code = (first or {}).get("code") or "cannot_run"
        self.switch_to = (first or {}).get("switch_to")


async def _run(jid: str, res: dict, request) -> None:
    try:
        ok = await _download_phase(jid, res, request)
        if not ok:
            return
        await _queue_phase(jid, res)
    except asyncio.CancelledError:
        _finish(jid, "cancelled")
        raise
    except Exception as e:
        log.exception("[Civicomfy] Create: local run failed")
        _finish(jid, "failed", {"code": "internal", "message": f"Civicomfy hit an error: {e}"})


async def _download_phase(jid: str, res: dict, request) -> bool:
    items = [dict(f["download"]) for f in res.get("download_files") or [] if f.get("download")]
    if not items:
        return True
    names = [f["name"] for f in res["download_files"]]
    sizes = [int(f.get("size") or 0) for f in res["download_files"]]
    total_bytes = sum(sizes)
    n = len(items)
    J.update_job(jid, state="downloading",
                 progress={"phase": "downloading", "done": 0, "total": n,
                           "label": f"Downloading 0 of {n} files · then generates here", "bytes_total": total_bytes})
    group = f"create-{jid}"
    results = await _queue_downloads(items, group, request)
    errors = [r for r in results if r.get("status") == "error"]
    if errors:
        e = errors[0]
        idx = e.get("index", 0)
        name = names[idx] if idx < len(names) else e.get("filename")
        _finish(jid, "failed", {"code": "download_refused",
                                "message": f"{name}: {e.get('error')}" + (f" ({e.get('details')})" if e.get("details")
                                                                          and isinstance(e.get('details'), str) else ""),
                                "fix": _download_fix(e)})
        await _cancel_downloads([r.get("download_id") for r in results if r.get("download_id")
                                 and not r.get("already_queued")])
        return False
    ids = [r["download_id"] for r in results if r.get("status") == "queued" and r.get("download_id")]
    own = [r["download_id"] for r in results if r.get("status") == "queued" and r.get("download_id")
           and not r.get("already_queued")]
    with _lock:
        _job_state.setdefault(jid, {})["download_ids"] = own
    while ids:
        job = J.get_job(jid)
        if job is None or job.terminal:
            return False
        snap = _download_snapshot(ids)
        done = 0
        got_bytes = 0
        failed = None
        note = None
        for i, r in enumerate(results):
            did = r.get("download_id")
            if r.get("status") == "exists":
                done += 1
                got_bytes += sizes[i] if i < len(sizes) else 0
                continue
            item = snap.get(did) or {}
            stt = item.get("status")
            size = sizes[i] if i < len(sizes) else 0
            if stt == "completed":
                done += 1
                got_bytes += size
            elif stt in ("failed", "cancelled"):
                failed = (i, item)
            else:
                got_bytes += int(size * float(item.get("progress") or 0) / 100.0)
                if stt in ("waiting", "paused"):
                    note = ("paused in Downloads" if stt == "paused" else "Civitai asked to wait; retrying")
        if failed:
            i, item = failed
            name = names[i] if i < len(names) else item.get("filename")
            if item.get("status") == "cancelled":
                _finish(jid, "cancelled")
            else:
                _finish(jid, "failed", {"code": item.get("error_code") or "download_failed",
                                        "message": f"{name} didn't download: {item.get('error') or 'failed'}",
                                        "fix": item.get("fix") or "Retry it in Downloads, then generate again."})
            return False
        current = min(done + 1, n)
        label = (f"Downloading {current} of {n} files · {_fmt(got_bytes)} / {_fmt(total_bytes)} · then generates here"
                 if done < n else "Downloads finished")
        if note and done < n:
            label = f"Downloading {current} of {n} files · {note}"
        J.update_job(jid, progress={"phase": "downloading", "done": done, "total": n, "label": label,
                                    "bytes_done": got_bytes, "bytes_total": total_bytes})
        if done >= n:
            break
        await asyncio.sleep(_POLL)
    return True


def _download_fix(e: dict) -> Optional[str]:
    sc = e.get("status_code")
    if sc == 401:
        return "Add your Civitai API key in Accounts."
    if sc == 403:
        return "Your key can't download this one; open it on Civitai to check access."
    if sc == 404:
        return "It may have been removed from Civitai."
    if sc == 429:
        return "Civitai is rate-limiting downloads; try again in a minute."
    return None


def _fmt(n: int) -> str:
    return f"{n / 1024 ** 3:.1f} GB" if n >= 1024 ** 3 else f"{n / 1024 ** 2:.0f} MB"


async def _queue_phase(jid: str, res: dict) -> None:
    job = J.get_job(jid)
    if job is None or job.terminal:
        return
    form = job.form
    if res.get("kind") == "upscale":
        built = GB.build_upscale(form.get("images") or [], res["upscaler_name"])
        await _submit_built(jid, form, built)
        return
    # Re-resolve when something was downloaded: loader names can differ (subfolders, renamed duplicates).
    plan = res["plan"]
    if res.get("download_files"):
        fresh = await R.resolve(form, "local", R.Env())
        if not fresh["can_run"]["local"] or not fresh.get("plan"):
            why = fresh["can_run"].get("why", {}).get("local") or "A downloaded file isn't where Civicomfy expected."
            _finish(jid, "failed", {"code": "after_download", "message": why})
            return
        plan = fresh["plan"]
    built = GB.build(form, plan)
    await _submit_built(jid, form, built)


async def _submit_built(jid: str, form: dict, built: dict) -> None:
    """Queue a built graph on ComfyUI's queue and start following it."""
    prompt = built["prompt"]
    try:
        workflow = GB.to_ui(prompt)
    except Exception:
        log.debug("[Civicomfy] Create: UI workflow conversion failed", exc_info=True)
        workflow = None
    prompt_id = str(uuid.uuid4())
    classes = {nid: n["class_type"] for nid, n in prompt.items()}
    with _lock:
        st = _job_state.setdefault(jid, {})
        st.update({"prompt_id": prompt_id, "classes": classes, "output_node": built["output_node"],
                   "output_nodes": built.get("output_nodes") or [built["output_node"]],
                   "sampler_nodes": [nid for nid, c in classes.items()
                                     if c in ("KSampler", "KSamplerAdvanced", "SamplerCustomAdvanced")]})
        _prompt_to_job[prompt_id] = jid
    extra: Dict[str, Any] = {"civicomfy_job": jid}
    if workflow:
        extra["extra_pnginfo"] = {"workflow": workflow}
    body = {"prompt": prompt, "prompt_id": prompt_id, "client_id": f"civicomfy-create-{jid}", "extra_data": extra}
    if form.get("priority") == "high":
        body["front"] = True
    J.update_job(jid, state="generating", remote_id=prompt_id,
                 progress={"phase": "generating", "done": 0, "total": 0, "label": "Waiting in ComfyUI's queue"})
    status, data = await _comfy_post("/prompt", body)
    if status != 200:
        with _lock:
            _prompt_to_job.pop(prompt_id, None)
        _finish(jid, "failed", _prompt_error(data))
        return
    real = data.get("prompt_id")
    if real and real != prompt_id:  # an older ComfyUI that mints its own id
        with _lock:
            _prompt_to_job.pop(prompt_id, None)
            _prompt_to_job[real] = jid
            st["prompt_id"] = real
        J.update_job(jid, remote_id=real)


def _prompt_error(data: dict) -> dict:
    err = (data or {}).get("error") or {}
    node_errors = (data or {}).get("node_errors") or {}
    details = []
    for ne in node_errors.values():
        for e in ne.get("errors") or []:
            details.append(f"{ne.get('class_type')}: {e.get('message')} {e.get('details') or ''}".strip())
    msg = err.get("message") if isinstance(err, dict) else str(err)
    return {"code": "invalid_prompt", "message": f"ComfyUI refused the graph: {msg or 'invalid prompt'}",
            "details": details[:5], "fix": "Open it as a workflow to see the node in red."}


# ------------------------------------------------------------------------------------------------
# cancel
# ------------------------------------------------------------------------------------------------
async def _cancel_downloads(ids: List[str]) -> None:
    mgr = _manager()
    for did in ids or []:
        try:
            mgr.cancel_download(did, "Cancelled in Create")
        except TypeError:
            mgr.cancel_download(did)
        except Exception:
            pass


async def cancel(job_id: str) -> J.Job:
    job = J.get_job(job_id)
    if job is None:
        raise KeyError(job_id)
    if job.terminal:
        return job
    with _lock:
        st = dict(_job_state.get(job_id) or {})
    if job.state in ("queued", "downloading"):
        task = _tasks.get(job_id)
        await _cancel_downloads(st.get("download_ids") or [])
        if task and not task.done():
            task.cancel()
        _finish(job_id, "cancelled")
        return J.get_job(job_id)
    pid = st.get("prompt_id") or job.remote_id
    if pid:
        running = _is_running(pid)
        if running:
            await _comfy_post("/interrupt", {"prompt_id": pid})
        else:
            await _comfy_post("/queue", {"delete": [pid]})
            _finish(job_id, "cancelled")
    else:
        _finish(job_id, "cancelled")
    return J.get_job(job_id)


def _is_running(prompt_id: str) -> bool:
    try:
        running, _queued = _server().prompt_queue.get_current_queue()
        return any(len(item) > 1 and item[1] == prompt_id for item in running)
    except Exception:
        return True


# ------------------------------------------------------------------------------------------------
# outputs
# ------------------------------------------------------------------------------------------------
def output_path(o: dict) -> Optional[str]:
    import folder_paths
    base = {"output": folder_paths.get_output_directory(), "temp": folder_paths.get_temp_directory(),
            "input": folder_paths.get_input_directory()}.get(o.get("type", "output"))
    if not base or not o.get("filename"):
        return None
    # realpath on both sides: a symlink inside the folder must not lead outside it.
    base = os.path.realpath(base)
    path = os.path.realpath(os.path.join(base, o.get("subfolder") or "", o["filename"]))
    if not path.startswith(base + os.sep):
        return None
    return path


def save_outputs(job: J.Job, index: Optional[int] = None, fmt: Optional[str] = None,
                 workflow: Optional[dict] = None, prompt: Optional[dict] = None) -> List[dict]:
    """Copy outputs into ComfyUI's output folder (Civicomfy/…) with metadata. PNGs keep their chunks (or get the
    given prompt/workflow added); JPEG / WebP are converted with the metadata in EXIF. -> saved file refs."""
    import folder_paths
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo
    fmt = (fmt or (job.form or {}).get("output_format") or "png").lower()
    ext = {"png": ".png", "jpeg": ".jpg", "jpg": ".jpg", "webp": ".webp"}.get(fmt, ".png")
    out_dir = os.path.join(folder_paths.get_output_directory(), "Civicomfy")
    os.makedirs(out_dir, exist_ok=True)
    picked = [job.outputs[index]] if index is not None else list(job.outputs)
    saved = []
    for i, o in enumerate(picked):
        src = o.get("local_path") or output_path(o)
        if not src or not os.path.isfile(src):
            continue
        if (o.get("kind") or "image") != "image":
            # Video / audio / 3D: keep the file as ComfyUI wrote it (its container carries the metadata).
            if o.get("type") == "output" and not o.get("local_path"):
                saved.append({"kind": o.get("kind"), "filename": o["filename"], "subfolder": o.get("subfolder") or "",
                              "type": "output", "existing": True})
                continue
            oext = os.path.splitext(o["filename"])[1] or ".bin"
            dest = os.path.join(out_dir, f"create_{job.id}_{(index if index is not None else i):02d}{oext}")
            n = 1
            while os.path.exists(dest):
                dest = os.path.join(out_dir, f"create_{job.id}_{(index if index is not None else i):02d}_{n}{oext}")
                n += 1
            shutil.copyfile(src, dest)
            rel = os.path.relpath(dest, folder_paths.get_output_directory()).replace(os.sep, "/")
            sub, name = os.path.split(rel)
            saved.append({"kind": o.get("kind"), "filename": name, "subfolder": sub, "type": "output"})
            continue
        if (ext == ".png" and not o.get("local_path") and o.get("type") == "output"
                and src.lower().endswith(".png") and not (workflow or prompt)):
            # Already a PNG in the output folder, with its metadata: nothing to copy.
            saved.append({"kind": "image", "filename": o["filename"], "subfolder": o.get("subfolder") or "",
                          "type": "output", "existing": True})
            continue
        stem = f"create_{job.id}_{(index if index is not None else i):02d}"
        dest = os.path.join(out_dir, stem + ext)
        n = 1
        while os.path.exists(dest):
            dest = os.path.join(out_dir, f"{stem}_{n}{ext}")
            n += 1
        with Image.open(src) as img:
            info = dict(img.info or {})
            p_text = info.get("prompt") if isinstance(info.get("prompt"), str) else (json.dumps(prompt) if prompt else None)
            w_text = info.get("workflow") if isinstance(info.get("workflow"), str) else (json.dumps(workflow) if workflow else None)
            if ext == ".png":
                if src.lower().endswith(".png") and (info.get("workflow") or not w_text):
                    shutil.copyfile(src, dest)
                else:
                    meta = PngInfo()
                    for k, v in info.items():
                        if isinstance(v, str) and k not in ("prompt", "workflow"):
                            meta.add_text(k, v)
                    if p_text:
                        meta.add_text("prompt", p_text)
                    if w_text:
                        meta.add_text("workflow", w_text)
                    img.save(dest, pnginfo=meta, compress_level=4)
            else:
                exif = Image.Exif()
                if w_text:
                    exif[0x010F] = "workflow:" + w_text   # Make, as ComfyUI's WebP saver writes it
                if p_text:
                    exif[0x0110] = "prompt:" + p_text      # Model
                rgb = img.convert("RGB") if ext == ".jpg" else img
                rgb.save(dest, quality=95, exif=exif)
        rel = os.path.relpath(dest, folder_paths.get_output_directory()).replace(os.sep, "/")
        sub, name = os.path.split(rel)
        saved.append({"kind": "image", "filename": name, "subfolder": sub, "type": "output"})
    return saved


def delete_files(job: J.Job) -> int:
    """Delete a local job's output files (after the user confirmed). -> number removed."""
    n = 0
    for o in job.outputs or []:
        p = output_path(o)
        if p and os.path.isfile(p):
            try:
                os.remove(p)
                n += 1
            except OSError:
                pass
    return n
