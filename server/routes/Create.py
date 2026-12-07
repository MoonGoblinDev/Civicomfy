"""Create routes (2.0): /civicomfy/create/*. OWNER: session C.

Local runs go through create/local_runner.py; Civitai runs and estimates through session D's
create/remote_runner.py. A refused spend (api/civitai_key.SpendRefused) becomes 409 with
{"code": reason, "needs_confirm", "message"}.
"""
import asyncio
import logging
import os
import tempfile
from typing import Any, Dict, List, Optional

from aiohttp import web

import server  # ComfyUI

from ..utils import get_request_json, json_error
from ...utils import comfy_assets
from ...create import form as F
from ...create import graph_builder as GB
from ...create import jobs as J
from ...create import local_runner as L
from ...create import resolve as R

log = logging.getLogger("civicomfy")
routes = server.PromptServer.instance.routes

try:
    from ...api.civitai_key import SpendRefused
except Exception:  # pragma: no cover
    class SpendRefused(Exception):  # type: ignore[no-redef]
        reason = "unknown"
        needs_confirm = False
        message = ""

L.install_hook()

_SUBMIT_WAIT = 45.0


def _remote():
    from ...create import remote_runner
    return remote_runner


async def _body(request) -> Optional[Dict[str, Any]]:
    try:
        data = await get_request_json(request)
    except web.HTTPException:
        return None
    return data if isinstance(data, dict) else None


def _spend_refused(e) -> web.Response:
    reason = getattr(e, "reason", None) or "refused"
    msg = getattr(e, "message", None) or str(e)
    return web.json_response({"error": msg, "code": reason, "needs_confirm": bool(getattr(e, "needs_confirm", False)),
                              "message": msg, "status_code": 409}, status=409)


def _job_or_404(job_id: str):
    job = J.get_job(job_id)
    if job is None:
        return None, json_error(404, "This generation isn't in the queue any more.", code="not_found")
    return job, None


# ------------------------------------------------------------------------------------------------
@routes.get("/civicomfy/create/schema")
async def route_schema(request):
    return web.json_response(F.schema())


@routes.get("/civicomfy/create/defaults")
async def route_defaults(request):
    eco = request.query.get("ecosystem")
    return web.json_response({"form": F.default_form(eco, request.query.get("type"))})


@routes.get("/civicomfy/create/start")
async def route_start(request):
    """The form to open with when this browser has none saved: the last-used installed model, else an installed one."""
    try:
        form = await asyncio.to_thread(R.start_form, R.Env(request), None, request.query.get("ecosystem") or None)
    except Exception:
        log.warning("[Civicomfy] create/start failed", exc_info=True)
        form = F.default_form()
    return web.json_response({"form": form})


@routes.post("/civicomfy/create/resolve")
async def route_resolve(request):
    data = await _body(request)
    if data is None or not isinstance(data.get("form"), dict):
        return json_error(400, "Send {form, target}.", code="bad_request")
    try:
        res = await R.resolve(data["form"], data.get("target") or "local", R.Env(request))
    except Exception as e:
        log.exception("[Civicomfy] create/resolve failed")
        return json_error(500, "Couldn't check what this needs.", str(e)[:300], code="internal")
    res.pop("plan", None)
    res.pop("downloads", None)
    res.pop("download_files", None)
    return web.json_response(res)


@routes.post("/civicomfy/create/estimate")
async def route_estimate(request):
    data = await _body(request)
    if data is None or not isinstance(data.get("form"), dict):
        return json_error(400, "Send {form}.", code="bad_request")
    try:
        form = await R.fill_airs(data["form"], R.Env(request))
        est = await _remote().estimate(form, request)
    except SpendRefused as e:
        return _spend_refused(e)
    except Exception as e:
        log.warning("[Civicomfy] create/estimate failed: %s", e, exc_info=True)
        return json_error(502, "Couldn't get the cost from Civitai.", str(e)[:300], code="estimate_failed",
                          fix="Check your connection and API key, then try again.")
    return web.json_response(est)


@routes.post("/civicomfy/create/run")
async def route_run(request):
    data = await _body(request)
    if data is None or not isinstance(data.get("form"), dict):
        return json_error(400, "Send {form, target}.", code="bad_request")
    target = data.get("target") or "local"
    if target == "local":
        try:
            job = await L.start(data["form"], request)
        except L.RunRefused as e:
            return json_error(409, e.message, code=e.code, switch_to=e.switch_to,
                              blockers=e.resolved.get("blockers"))
        except Exception as e:
            log.exception("[Civicomfy] create/run (local) failed")
            return json_error(500, "Couldn't start this generation.", str(e)[:300], code="internal")
        return web.json_response({"job": job.to_dict()})
    if target != "civitai":
        return json_error(400, "Unknown target.", code="bad_target")

    form, problems = F.normalize(await R.fill_airs(data["form"], R.Env(request)), "civitai")
    if problems:
        return json_error(400, problems[0]["message"], problems, code="form")
    support = F.target_support(form)
    if not support["civitai"][0]:
        return json_error(409, support["civitai"][1], code="not_civitai", switch_to="local")
    F.fill_seed(form)
    job = J.create_job("civitai", form)
    task = asyncio.ensure_future(_remote().submit(form, request, job,
                                                  bool(data.get("confirm"))))
    deadline = asyncio.get_event_loop().time() + _SUBMIT_WAIT
    while not task.done():
        cur = J.get_job(job.id)
        if cur and (cur.remote_id or cur.state != "queued"):
            break
        if asyncio.get_event_loop().time() > deadline:
            break
        await asyncio.sleep(0.2)
    if task.done():
        exc = task.exception()
        if isinstance(exc, SpendRefused):
            J.delete_job(job.id)
            return _spend_refused(exc)
        if exc is not None:
            log.warning("[Civicomfy] Civitai submit failed: %s", exc, exc_info=exc)
            cur = J.get_job(job.id)
            if cur and not cur.terminal:
                J.update_job(job.id, state="failed",
                             error={"code": "submit_failed", "message": f"Civitai didn't take the run: {exc}"})
    else:
        task.add_done_callback(_log_task)
    return web.json_response({"job": (J.get_job(job.id) or job).to_dict()})


def _log_task(t: asyncio.Task):
    if not t.cancelled() and t.exception() is not None:
        log.warning("[Civicomfy] Civitai run ended with an error: %s", t.exception())


@routes.post("/civicomfy/create/upscale")
async def route_upscale(request):
    """{job_id, index?, target?, confirm?} -> {"job"}: upscale a finished batch (or one image of it) 4x.
    Local: RealESRGAN x4plus in ComfyUI (downloaded first if missing). Civitai: session D's imageUpscaler run, through
    the spending guard (a refused spend is 409 with needs_confirm, like create/run)."""
    data = await _body(request)
    if data is None or not data.get("job_id"):
        return json_error(400, "Send {job_id}.", code="bad_request")
    source, err = _job_or_404(str(data["job_id"]))
    if err:
        return err
    if source.state != "done" or not source.outputs:
        return json_error(409, "Only finished batches can be upscaled.", code="not_done")
    index = data.get("index")
    try:
        indexes = [int(index)] if index is not None else list(range(len(source.outputs)))
        if any(not 0 <= i < len(source.outputs) for i in indexes):
            raise ValueError
    except (TypeError, ValueError):
        return json_error(400, "No such image in this batch.", code="bad_index")
    target = data.get("target") or source.target
    if target == "local":
        refs = []
        for i in indexes:
            o = source.outputs[i]
            ref = o.get("saved") if isinstance(o.get("saved"), dict) else (o if o.get("type") in ("output", "temp", "input") else None)
            if ref is None and source.target == "civitai":
                try:
                    saved = await _save_remote(source, i, "png", request)
                    _remember_saved(source.id, i, saved)
                    ref = saved[0] if saved else None
                except Exception as e:
                    return json_error(502, getattr(e, "message", None) or "Couldn't fetch the image from Civitai.",
                                      code=getattr(e, "code", None) or "fetch_failed", fix=getattr(e, "fix", None))
            if ref is None:
                return json_error(410, "The image is gone (moved or deleted).", code="gone")
            refs.append({k: ref[k] for k in ("filename", "subfolder", "type") if k in ref})
        try:
            job = await L.start_upscale(source, indexes, request, images=refs)
        except ValueError as e:
            return json_error(409, str(e), code="no_upscaler")
        return web.json_response({"job": job.to_dict()})
    if target != "civitai":
        return json_error(400, "Unknown target.", code="bad_target")
    rr = _remote()
    if not hasattr(rr, "upscale"):
        return json_error(501, "Upscaling on Civitai isn't available in this build yet.", code="not_ready",
                          fix="Upscale it on this machine instead.", switch_to="local")
    sf = source.form or {}
    form = {"mode": "upscale", "operation": "upscale", "ecosystem": sf.get("ecosystem"), "source_job": source.id,
            "source_indexes": indexes, "images": [dict(source.outputs[i]) for i in indexes],
            "upscaler": {"name": "4x-Remacri", "scale": 4}, "prompt": sf.get("prompt") or "",
            "quantity": len(indexes), "priority": sf.get("priority") or "low"}
    job = J.create_job("civitai", form)
    try:
        await rr.upscale(source, indexes, request, job, bool(data.get("confirm")))
    except SpendRefused as e:
        J.delete_job(job.id)
        return _spend_refused(e)
    except Exception as e:
        cur = J.get_job(job.id)
        if cur and not cur.terminal:
            J.update_job(job.id, state="failed", error={"code": getattr(e, "code", None) or "upscale_failed",
                                                        "message": getattr(e, "message", None) or str(e),
                                                        "fix": getattr(e, "fix", None)})
        log.info("[Civicomfy] Civitai upscale failed: %s", e)
    return web.json_response({"job": (J.get_job(job.id) or job).to_dict()})


@routes.post("/civicomfy/create/graph")
async def route_graph(request):
    """{form} -> {"workflow": UI graph, "prompt": API graph, "files": [...to download], "blockers"} for Open as workflow."""
    data = await _body(request)
    if data is None or not isinstance(data.get("form"), dict):
        return json_error(400, "Send {form}.", code="bad_request")
    res = await R.resolve(data["form"], "local", R.Env(request))
    if not res.get("plan"):
        why = res["can_run"]["why"].get("local") or next((b["message"] for b in res["blockers"]), None)
        return json_error(409, why or "This can't be built as a ComfyUI graph.", code="no_graph",
                          blockers=res["blockers"])
    form = F.fill_seed(dict(res["form"]))
    built = GB.build(form, res["plan"])
    try:
        workflow = GB.to_ui(built["prompt"])
    except Exception as e:
        log.warning("[Civicomfy] to_ui failed: %s", e, exc_info=True)
        workflow = None
    return web.json_response({"workflow": workflow, "prompt": built["prompt"], "form": form,
                              "files": [f for f in res["files"] if f["state"] != "installed"],
                              "missing_nodes": res["missing_nodes"]})


@routes.get("/civicomfy/create/jobs")
async def route_jobs(request):
    try:
        limit = max(1, min(200, int(request.query.get("limit", 50))))
    except ValueError:
        limit = 50
    target = request.query.get("target")
    jobs = J.list_jobs(limit, target if target in J.TARGETS else None)
    return web.json_response({"jobs": [j.to_dict() for j in jobs]})


# ------------------------------------------------------------------------------------------------
# outputs: one URL for every result, local or on Civitai
# ------------------------------------------------------------------------------------------------
_BLOB_CACHE_MAX = 400 * 1024 * 1024
_MIME = {b"\x89PNG": "image/png", b"\xff\xd8\xff": "image/jpeg", b"RIFF": "image/webp", b"GIF8": "image/gif"}


def _blob_cache_dir() -> str:
    import folder_paths
    d = os.path.join(folder_paths.get_temp_directory(), "civicomfy_blobs")
    os.makedirs(d, exist_ok=True)
    return d


def _safe_blob_name(blob_id: str) -> Optional[str]:
    import re
    name = os.path.basename(str(blob_id or ""))
    return name if re.fullmatch(r"[A-Za-z0-9._-]{1,200}", name) and name not in (".", "..") else None


def _sniff(data: bytes) -> str:
    for magic, mime in _MIME.items():
        if data.startswith(magic):
            return mime
    return "application/octet-stream"


def _trim_cache(directory: str) -> None:
    try:
        files = [(os.path.getmtime(os.path.join(directory, f)), os.path.join(directory, f)) for f in os.listdir(directory)]
        total = sum(os.path.getsize(p) for _, p in files)
        for _, p in sorted(files):
            if total <= _BLOB_CACHE_MAX:
                break
            total -= os.path.getsize(p)
            os.remove(p)
    except OSError:
        pass


def _fetch_blob(job, index: int, request) -> Optional[str]:
    """Civitai output -> a cached local file. Uses the job's signed URL; if it has expired, asks Civitai for a
    fresh one (RefreshBlob, then the workflow) and stores it on the job. Never sends the key to the blob host."""
    from ...api import orchestration as orch
    o = job.outputs[index]
    name = _safe_blob_name(o.get("blob_id") or o.get("filename"))
    if not name:
        return None
    path = os.path.join(_blob_cache_dir(), name)
    if os.path.isfile(path):
        return path
    from ...api.civitai_key import get_civitai_key
    key = get_civitai_key(request)
    client = orch.Orchestration(key) if key else None
    urls = [o.get("url")]
    data = None
    for attempt in range(3):
        url = urls[-1]
        if url:
            try:
                data = (client.download_blob(url) if client else _plain_download(url))
                break
            except Exception as e:
                log.info("[Civicomfy] blob %s: %s", name, getattr(e, "code", e))
        if not client or attempt == 2:
            break
        fresh = None
        try:
            fresh = (client.get_blob_info(name) or {}).get("url") if attempt == 0 else None
            if not fresh and job.remote_id:
                for b in orch.all_outputs(client.get(job.remote_id)):
                    if b.get("id") == name and b.get("available"):
                        fresh = b.get("url")
        except Exception as e:
            log.info("[Civicomfy] refreshing blob %s failed: %s", name, getattr(e, "code", e))
        if not fresh:
            break
        urls.append(fresh)
        try:
            outs = [dict(x) for x in job.outputs]
            outs[index]["url"] = fresh
            J.update_job(job.id, outputs=outs)
        except Exception:
            pass
    if not data:
        return None
    tmp = f"{path}.part"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)
    _trim_cache(os.path.dirname(path))
    return path


def _plain_download(url: str) -> bytes:
    import requests
    r = requests.get(url, timeout=(10, 120))
    r.raise_for_status()
    return r.content


@routes.get("/civicomfy/create/jobs/{job_id}/outputs/{index}")
async def route_output(request):
    """The image for one result: a local file (output/temp/input), the saved copy of a Civitai result, or the Civitai
    blob through a cache (signed URLs are refreshed when they expire)."""
    job, err = _job_or_404(request.match_info["job_id"])
    if err:
        return err
    try:
        index = int(request.match_info["index"])
        o = job.outputs[index]
    except (ValueError, IndexError):
        return json_error(404, "No such image in this batch.", code="bad_index")
    ref = o.get("saved") if isinstance(o.get("saved"), dict) else (o if o.get("type") in ("output", "temp", "input") else None)
    path = L.output_path(ref) if ref else None
    if not path and o.get("type") == "civitai":
        if o.get("blocked"):
            return json_error(451, "Civitai blocked this image.", code="content_blocked")
        path = await asyncio.to_thread(_fetch_blob, job, index, request)
        if not path:
            return json_error(404, "Civitai hasn't released this image yet.", code="not_ready",
                              fix="Try again in a minute.")
    if not path or not os.path.isfile(path):
        return json_error(410, "The file is gone (moved or deleted).", code="gone")
    with open(path, "rb") as fh:
        head = fh.read(8)
    ctype = _sniff(head)
    if ctype == "application/octet-stream":
        import mimetypes
        ctype = mimetypes.guess_type(path)[0] or {".glb": "model/gltf-binary", ".flac": "audio/flac",
                                                   ".webm": "video/webm"}.get(os.path.splitext(path)[1].lower(), ctype)
    return web.FileResponse(path, headers={"Content-Type": ctype, "Cache-Control": "private, max-age=3600"})


@routes.get("/civicomfy/create/jobs/{job_id}")
async def route_job(request):
    job, err = _job_or_404(request.match_info["job_id"])
    if err:
        return err
    return web.json_response({"job": job.to_dict()})


@routes.post("/civicomfy/create/jobs/{job_id}/cancel")
async def route_cancel(request):
    job, err = _job_or_404(request.match_info["job_id"])
    if err:
        return err
    if job.terminal:
        return web.json_response({"job": job.to_dict()})
    if job.target == "local":
        job = await L.cancel(job.id)
        return web.json_response({"job": job.to_dict()})
    rr = _remote()
    if hasattr(rr, "cancel"):
        try:
            await rr.cancel(job, request)
        except SpendRefused as e:
            return _spend_refused(e)
        except Exception as e:
            log.warning("[Civicomfy] Civitai cancel failed: %s", e, exc_info=True)
            return json_error(502, "Civitai didn't confirm the cancel.", str(e)[:300], code="cancel_failed",
                              fix="Try again in a moment.")
    cur = J.get_job(job.id)
    if cur and not cur.terminal:
        cur = J.update_job(job.id, state="cancelled",
                           progress={"phase": "cancelled", "done": 0, "total": 0, "label": "Cancelled"})
    return web.json_response({"job": cur.to_dict() if cur else job.to_dict()})


@routes.delete("/civicomfy/create/jobs/{job_id}")
async def route_delete(request):
    job, err = _job_or_404(request.match_info["job_id"])
    if err:
        return err
    if not job.terminal:
        return json_error(409, "Cancel it first.", code="running")
    removed = 0
    if job.target == "local" and request.query.get("files") in ("1", "true"):
        removed = await asyncio.to_thread(L.delete_files, job)
    elif job.target == "civitai":
        rr = _remote()
        if hasattr(rr, "delete"):
            try:
                await rr.delete(job, request)
            except Exception as e:
                log.info("[Civicomfy] Civitai delete failed: %s", e)
    J.delete_job(job.id)
    return web.json_response({"deleted": True, "files_removed": removed})


@routes.post("/civicomfy/create/jobs/{job_id}/save")
async def route_save(request):
    job, err = _job_or_404(request.match_info["job_id"])
    if err:
        return err
    data = await _body(request) or {}
    index = data.get("index")
    if index is not None:
        try:
            index = int(index)
            if not 0 <= index < len(job.outputs):
                raise ValueError
        except (TypeError, ValueError):
            return json_error(400, "No such image in this batch.", code="bad_index")
    if not job.outputs:
        return json_error(409, "Nothing to save yet.", code="no_outputs")
    fmt = data.get("format")
    try:
        if job.target == "civitai":
            saved = await saved_civitai_outputs(job.id, index, request, fmt)
        else:
            saved = await asyncio.to_thread(L.save_outputs, job, index, fmt)
    except Exception as e:
        if getattr(e, "code", None) and isinstance(getattr(e, "message", None), str):  # Civitai (orchestration) errors
            return json_error(502, e.message, code=e.code, fix=getattr(e, "fix", None))
        log.warning("[Civicomfy] save failed: %s", e, exc_info=True)
        return json_error(500, "Couldn't save to the output folder.", str(e)[:300], code="save_failed")
    if not saved:
        return json_error(410, "The files are gone (moved or deleted).", code="gone")
    if job.target != "civitai":  # saved_civitai_outputs registers what it saves
        await asyncio.to_thread(comfy_assets.register_outputs, comfy_assets.output_paths(saved), job.id)
    folder = f"output/{saved[0].get('subfolder')}" if saved and saved[0].get("subfolder") else "output/Civicomfy"
    return web.json_response({"saved": saved, "folder": folder})


def _remember_saved(job_id: str, index, saved) -> None:
    """Note where Civitai outputs were saved, so the queue shows the local copy from then on."""
    try:
        cur = J.get_job(job_id)
        if not cur or not saved:
            return
        outs = [dict(x) for x in cur.outputs]
        idx = [index] if index is not None else list(range(len(outs)))
        for i, ref in zip(idx, saved):
            if 0 <= i < len(outs) and isinstance(ref, dict):
                outs[i]["saved"] = {"filename": ref["filename"], "subfolder": ref.get("subfolder", ""), "type": "output"}
        J.update_job(job_id, outputs=outs)
    except Exception:
        log.debug("[Civicomfy] couldn't record saved outputs", exc_info=True)


_save_locks: dict = {}


def _save_lock(job_id: str) -> asyncio.Lock:
    """One save at a time per Civitai run: the automatic save, Save and Post share the copies it makes."""
    lock = _save_locks.get(job_id)
    if lock is None:
        lock = _save_locks[job_id] = asyncio.Lock()
    return lock


def _saved_copy(job, i: int):
    """The saved copy of Civitai output i, if its file is still there."""
    o = (job.outputs or [])[i] if 0 <= i < len(job.outputs or []) else None
    ref = o.get("saved") if isinstance(o, dict) and isinstance(o.get("saved"), dict) else None
    path = L.output_path(dict(ref, type="output")) if ref else None
    return dict(ref, type="output", kind=o.get("kind") or "image", existing=True) if path and os.path.isfile(path) else None


async def saved_civitai_outputs(job_id: str, index, request, fmt=None) -> list:
    """Civitai outputs as files in output/civicomfy: the copies already saved (by the automatic save) when they're
    there, else each missing one fetched and saved once. A different format than the run's makes a new copy."""
    job = J.get_job(job_id)
    if job is None:
        return []
    want = (fmt or (job.form or {}).get("output_format") or "png").lower()
    same_fmt = want == ((job.form or {}).get("output_format") or "png").lower()
    idx = [index] if index is not None else [i for i, o in enumerate(job.outputs or [])
                                             if o.get("available") is not False and o.get("role") != "preview"]
    out = []
    async with _save_lock(job_id):
        for i in idx:
            job = J.get_job(job_id) or job
            have = _saved_copy(job, i) if same_fmt else None
            if have:
                out.append(have)
                continue
            saved = await _save_remote(job, i, fmt, request)
            if saved:
                if same_fmt:
                    _remember_saved(job_id, i, saved[:1])
                await asyncio.to_thread(comfy_assets.register_outputs, comfy_assets.output_paths(saved[:1]), job_id)
                out += saved[:1]
    return out


async def _autosave_remote(job_id: str, request) -> None:
    """A finished Civitai run: download each output into output/civicomfy (with its workflow) like Save does, so it
    is on disk and on ComfyUI's Assets tab next to the runs made here. 3D thumbnails stay on Civitai."""
    job = J.get_job(job_id)
    if job is None or job.target != "civitai":
        return
    for i, o in enumerate(job.outputs or []):
        if not o.get("available") or o.get("saved") or o.get("role") == "preview":
            continue
        try:
            await saved_civitai_outputs(job_id, i, request)
        except Exception:
            log.info("[Civicomfy] couldn't save output %s of %s", i, job_id, exc_info=True)


try:
    _remote().ON_DONE = _autosave_remote
except Exception:  # pragma: no cover - remote runner missing
    log.debug("[Civicomfy] Civitai runs won't be saved automatically", exc_info=True)


async def _save_remote(job, index, fmt, request):
    """Civitai outputs: let D refresh/fetch the blob when it can, else download the signed URL; save with the
    form's settings as A1111-style parameters (what Civitai and most tools read) plus our UI workflow if any."""
    rr = _remote()
    if hasattr(rr, "save_outputs"):
        saved = await rr.save_outputs(job, request, index)
        want = (fmt or (job.form or {}).get("output_format") or "png").lower()
        if want in ("png",) or not saved:
            return saved
        # Convert what D saved (PNG with the workflow) into the chosen format, keeping the metadata in EXIF.
        import folder_paths
        conv = []
        for o in saved:
            src = os.path.join(folder_paths.get_output_directory(), o.get("subfolder") or "", o["filename"])
            fake = J.Job(**{**job.to_dict(), "outputs": [dict(o, local_path=src)]})
            conv += await asyncio.to_thread(L.save_outputs, fake, 0, want)
        return conv
    picked = [job.outputs[index]] if index is not None else list(job.outputs)
    local_outputs = []
    tmpdir = tempfile.mkdtemp(prefix="civicomfy-save-")
    for i, o in enumerate(picked):
        path = None
        if hasattr(rr, "fetch_output"):
            try:
                path = await rr.fetch_output(job, (index if index is not None else i), request)
            except Exception as e:
                log.info("[Civicomfy] fetch_output failed: %s", e)
        if not path and o.get("url"):
            path = os.path.join(tmpdir, f"{i}.img")
            await asyncio.to_thread(_download, o["url"], path)
        if path and os.path.isfile(path):
            local_outputs.append(dict(o, local_path=path))
    fake = J.Job(**{**job.to_dict(), "outputs": local_outputs})
    params = _parameters_text(job.form)
    return await asyncio.to_thread(_save_with_params, fake, fmt, params)


def _download(url: str, path: str) -> None:
    import requests
    with requests.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(path, "wb") as fh:
            for chunk in r.iter_content(1 << 16):
                fh.write(chunk)


def _parameters_text(form: dict) -> str:
    parts = [form.get("prompt") or ""]
    if form.get("negative_prompt"):
        parts.append(f"Negative prompt: {form['negative_prompt']}")
    kv = []
    for label, key in (("Steps", "steps"), ("Sampler", "sampler"), ("CFG scale", "cfg_scale"), ("Seed", "seed"),
                       ("Clip skip", "clip_skip")):
        if form.get(key) not in (None, ""):
            kv.append(f"{label}: {form[key]}")
    kv.append(f"Size: {form.get('width')}x{form.get('height')}")
    m = form.get("model") or {}
    if m.get("name"):
        kv.append(f"Model: {m['name']}")
    parts.append(", ".join(kv))
    return "\n".join(parts)


def _save_with_params(job, fmt, params: str):
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo
    saved = []
    for i, o in enumerate(job.outputs):
        src = o["local_path"]
        png = src.replace(".img", ".png")
        with Image.open(src) as img:
            meta = PngInfo()
            meta.add_text("parameters", params)
            img.save(png, pnginfo=meta)
        o2 = dict(o, local_path=png)
        sub = J.Job(**{**job.to_dict(), "outputs": [o2]})
        saved += L.save_outputs(sub, 0, fmt)
    return saved
