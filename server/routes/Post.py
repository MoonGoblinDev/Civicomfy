# ================================================
# File: server/routes/Post.py
# ================================================
"""Post to Civitai, and Bookmark (2.0, session D). Everything goes through Civitai's site MCP.

POST /civicomfy/post/check      {files: [{filename, subfolder, type}]}  -> per file: size, prompt/workflow, warnings
POST /civicomfy/post/resources  {files: [...]}                           -> "Resources Civitai will credit"
POST /civicomfy/post/create     {title, detail, tags, model_version_id?, publish, files, strip_workflow?}
POST /civicomfy/post/delete     {post_id}                                -> {"ok"}
GET  /civicomfy/post/me                                                  -> {"username", "can_post", "code"?, ...}
POST /civicomfy/social/bookmark {model_id, version_id?, set_to}          -> {"ok", "bookmarked"}

What the M0 live test settled: ``upload_image`` stores the PNG byte-identical and Civitai extracts its metadata
(ComfyUI included) server-side, so the PNG's own chunks are what get credited. The site caps a ``comfy`` graph at
1 MB, so a bigger workflow is flagged ``workflow_too_big`` and can be posted with the prompt only. ``upload_image``
takes at most 10 MB; bigger files are converted (and the user is warned what that loses).
"""
import asyncio
import base64
import io
import json
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from aiohttp import web

import server  # ComfyUI server instance
from ..utils import get_request_json, json_error
from ...api.civitai_key import SpendRefused, get_civitai_key, require_writes_allowed
from ...api.civitai_mcp import CivitaiMCP, MCPError

try:
    import folder_paths
except Exception:  # pragma: no cover
    folder_paths = None

log = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_COMFY_BYTES = 1024 * 1024
MAX_FILES = 20
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif")
VIDEO_EXTS = (".mp4", ".webm")
AUDIO_EXTS = (".mp3", ".wav", ".flac", ".ogg")
MAX_MEDIA_BYTES = 200 * 1024 * 1024  # video/audio go by URL through Civitai's blob store, not upload_image


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------
class PostError(Exception):
    def __init__(self, status: int, message: str, code: str, fix: Optional[str] = None, **extra):
        super().__init__(message)
        self.status, self.message, self.code, self.fix, self.extra = status, message, code, fix, extra

    def response(self) -> web.Response:
        extra = {"code": self.code, **self.extra}
        if self.fix:
            extra["fix"] = self.fix
        return json_error(self.status, self.message, None, **extra)


def resolve_file(ref: Dict[str, Any]) -> str:
    """Absolute path of a ComfyUI {filename, subfolder, type} reference, confined to that type's directory."""
    if not isinstance(ref, dict):
        raise PostError(400, "Invalid file reference.", "invalid_file")
    name = ref.get("filename")
    kind = (ref.get("type") or "output").lower()
    sub = ref.get("subfolder") or ""
    if not isinstance(name, str) or not name or "/" in name or "\\" in name or name in (".", ".."):
        raise PostError(400, "Invalid file name.", "invalid_file")
    if kind not in ("output", "input", "temp"):
        raise PostError(400, "Only files from ComfyUI's output, input or temp folders can be posted.", "invalid_file")
    base = folder_paths.get_directory_by_type(kind)
    if not base:
        raise PostError(400, "Unknown folder.", "invalid_file")
    base = os.path.realpath(base)
    path = os.path.realpath(os.path.join(base, sub, name))
    if os.path.commonpath([base, path]) != base:
        raise PostError(400, "That file is outside ComfyUI's folders.", "invalid_file")
    if not os.path.isfile(path):
        raise PostError(404, f"{name} isn't in ComfyUI's {kind} folder anymore.", "file_missing",
                        "Pick it again from the output folder.")
    return path


def png_chunks(data: bytes) -> Dict[str, str]:
    """tEXt / iTXt / zTXt chunks of a PNG (ComfyUI writes "prompt" and "workflow")."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        if im.format != "PNG":
            return {}
        return {k: v for k, v in (getattr(im, "text", {}) or {}).items() if isinstance(v, str)}
    except Exception:
        return {}


def image_info(data: bytes) -> Tuple[Optional[str], Optional[int], Optional[int]]:
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        return im.format, im.width, im.height
    except Exception:
        return None, None, None


def media_info(data: bytes) -> Dict[str, Any]:
    """Container facts for a video/audio file: {"width", "height", "duration", "metadata"} (PyAV, ships with ComfyUI)."""
    try:
        import av
        with av.open(io.BytesIO(data)) as c:
            v = next((s for s in c.streams if s.type == "video"), None)
            dur = float(c.duration / 1_000_000) if c.duration else None
            return {"width": v.codec_context.width if v else None, "height": v.codec_context.height if v else None,
                    "duration": round(dur, 2) if dur else None, "metadata": dict(c.metadata)}
    except Exception:
        return {"width": None, "height": None, "duration": None, "metadata": {}}


def check_media(data: bytes, filename: str, kind: str) -> Dict[str, Any]:
    """Video/audio: ComfyUI's SaveVideo/SaveAudio put prompt/workflow into the container's metadata."""
    size = len(data)
    info = media_info(data)
    md = info["metadata"]
    warnings: List[Dict[str, str]] = []
    if not md.get("prompt"):
        warnings.append({"code": "no_metadata", "message": f"No prompt in this {kind}, so Civitai can't credit "
                         "resources automatically."})
    if size > MAX_MEDIA_BYTES:
        warnings.append({"code": "too_large", "message": f"{size / 1048576:.0f} MB is too large to post.",
                         "fix": "Export a shorter or smaller file."})
    return {"ok": size <= MAX_MEDIA_BYTES, "size": size, "has_prompt": bool(md.get("prompt")),
            "has_workflow": bool(md.get("workflow")), "workflow_too_big": False, "warnings": warnings,
            "width": info["width"], "height": info["height"], "duration": info["duration"],
            "format": os.path.splitext(filename)[1].lstrip(".").lower(), "kind": kind,
            "video": kind == "video"}


def check_bytes(data: bytes, filename: str) -> Dict[str, Any]:
    """The per-file check, on bytes (pure; tested)."""
    ext = os.path.splitext(filename)[1].lower()
    if ext in VIDEO_EXTS or ext in AUDIO_EXTS:
        return check_media(data, filename, "video" if ext in VIDEO_EXTS else "audio")
    size = len(data)
    fmt, w, h = image_info(data)
    warnings: List[Dict[str, str]] = []
    is_video = ext in VIDEO_EXTS
    if not fmt and not is_video:
        return {"ok": False, "size": size, "has_prompt": False, "has_workflow": False, "workflow_too_big": False,
                "warnings": [{"code": "not_an_image", "message": "This isn't an image Civitai accepts."}],
                "width": None, "height": None, "format": None}
    chunks = png_chunks(data) if fmt == "PNG" else {}
    has_prompt = "prompt" in chunks or "parameters" in chunks
    has_workflow = "workflow" in chunks
    comfy_size = len(chunks.get("prompt", "").encode()) + len(chunks.get("workflow", "").encode())
    too_big = has_workflow and comfy_size > MAX_COMFY_BYTES
    if too_big:
        warnings.append({"code": "workflow_too_big",
                         "message": f"The workflow is {comfy_size / 1048576:.1f} MB; Civitai keeps graphs up to 1 MB.",
                         "fix": "Post with the prompt only (the workflow is left out)."})
    if fmt and fmt != "PNG" and not has_prompt:
        warnings.append({"code": "no_metadata", "message": "No prompt or settings in this file, so Civitai can't "
                         "credit resources automatically."})
    elif fmt == "PNG" and not has_prompt:
        warnings.append({"code": "no_metadata", "message": "No prompt or settings in this PNG, so Civitai can't "
                         "credit resources automatically."})
    if size > MAX_UPLOAD_BYTES:
        if is_video:
            warnings.append({"code": "too_large", "message": f"{size / 1048576:.1f} MB is over Civitai's 10 MB limit.",
                             "fix": "Export a shorter or smaller video."})
            return {"ok": False, "size": size, "has_prompt": has_prompt, "has_workflow": has_workflow,
                    "workflow_too_big": too_big, "warnings": warnings, "width": w, "height": h, "format": fmt}
        warnings.append({"code": "will_convert",
                         "message": f"{size / 1048576:.1f} MB is over Civitai's 10 MB limit, so it will be converted "
                                    "to JPEG. The prompt is kept; the workflow isn't."})
    return {"ok": True, "size": size, "has_prompt": has_prompt, "has_workflow": has_workflow,
            "workflow_too_big": too_big, "warnings": warnings, "width": w, "height": h, "format": fmt,
            "video": is_video}


def prepare_upload(data: bytes, strip_workflow: bool) -> Tuple[bytes, Dict[str, Any]]:
    """Bytes to upload: workflow chunk dropped when asked or too big; recompressed or converted under 10 MB."""
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo

    notes: Dict[str, Any] = {"converted": None, "stripped": False}
    fmt, w, h = image_info(data)
    chunks = png_chunks(data) if fmt == "PNG" else {}
    comfy_size = len(chunks.get("prompt", "").encode()) + len(chunks.get("workflow", "").encode())
    drop_wf = "workflow" in chunks and (strip_workflow or comfy_size > MAX_COMFY_BYTES)
    if fmt == "PNG" and (drop_wf or len(data) > MAX_UPLOAD_BYTES):
        im = Image.open(io.BytesIO(data))
        info = PngInfo()
        for k, v in chunks.items():
            if k == "workflow" and drop_wf:
                continue
            info.add_text(k, v)
        out = io.BytesIO()
        im.save(out, format="PNG", pnginfo=info, optimize=True)
        data = out.getvalue()
        notes["stripped"] = drop_wf
    if len(data) > MAX_UPLOAD_BYTES:
        im = Image.open(io.BytesIO(data)).convert("RGB")
        for q in (92, 85, 75, 60):
            out = io.BytesIO()
            exif = None
            params = chunks.get("parameters")
            if params:
                try:
                    exif = Image.Exif()
                    exif[0x9286] = b"UNICODE\x00" + params.encode("utf-16-be")  # UserComment (A1111 style)
                except Exception:
                    exif = None
            im.save(out, format="JPEG", quality=q, **({"exif": exif} if exif is not None else {}))
            if out.tell() <= MAX_UPLOAD_BYTES:
                data = out.getvalue()
                notes["converted"] = "jpeg"
                break
        else:
            raise PostError(413, "This image is too large for Civitai even after converting it.", "too_large",
                            "Downscale it, then try again.")
    fmt2, w2, h2 = image_info(data)
    notes["width"], notes["height"] = w2 or w, h2 or h
    return data, notes


# ---------------------------------------------------------------------------
# MCP helpers
# ---------------------------------------------------------------------------
def _mcp(request) -> CivitaiMCP:
    return CivitaiMCP(get_civitai_key(request))


def _mcp_error(e: MCPError) -> web.Response:
    status = {"unauthorized": 401, "forbidden_scope": 403, "not_onboarded": 403, "muted": 403, "banned": 403,
              "rate_limited": 429, "not_found": 404, "not_allowed": 403, "unreachable": 503, "too_large": 413, "no_key": 401}.get(e.code, 502)
    extra = {"code": e.code}
    if e.fix:
        extra["fix"] = e.fix
    if e.link:
        extra["link"] = e.link
    return json_error(status, e.message, None, **extra)


def _note(request, cap: str, status: int, text: str = "") -> None:
    """Session B's capability store learns from real calls (403 "required scope" -> Not allowed)."""
    try:
        from ...api.civitai_key import note_response
        note_response(request, cap, status, text)
    except Exception:
        pass


def _refused(e: SpendRefused) -> web.Response:
    body = e.to_dict() if hasattr(e, "to_dict") else {"error": e.message, "code": e.reason, "message": e.message,
                                                       "needs_confirm": False}
    return web.json_response(body, status=409)


def _first(d: Dict[str, Any], *keys):
    for k in keys:
        v = d.get(k)
        if v not in (None, ""):
            return v
    return None


def do_post(mcp: CivitaiMCP, files: List[Tuple[str, bytes]], title: Optional[str], detail: Optional[str],
            tags: List[str], model_version_id: Optional[int], publish: bool, strip_workflow: bool,
            blobs=None) -> Dict[str, Any]:
    """Upload each file, then create the post. Blocking (run in a thread).

    Images go through MCP upload_image (byte-identical, metadata kept). upload_image takes images only, so video
    and audio are stored in Civitai's blob store (``blobs``: an api.orchestration.Orchestration) and handed to
    create_post by URL with their type."""
    me = mcp.require_can_write()
    images = []
    notes = []
    for name, data in files:
        ext = os.path.splitext(name)[1].lower()
        if ext in VIDEO_EXTS or ext in AUDIO_EXTS:
            kind = "video" if ext in VIDEO_EXTS else "audio"
            if blobs is None:
                raise MCPError("no_key", f"Posting a {kind} needs your Civitai API key.", None)
            if len(data) > MAX_MEDIA_BYTES:
                raise PostError(413, f"{name} is too large to post.", "too_large", "Export a smaller file.")
            up = blobs.upload_blob(data, name)
            if not up.get("url"):
                raise MCPError("upload_failed", f"Civitai didn't accept {name}.", "Try again.", None, up)
            item: Dict[str, Any] = {"url": up["url"], "type": kind}
            info = media_info(data) if kind == "video" else {}
            if info.get("width") and info.get("height"):
                item.update({"width": int(info["width"]), "height": int(info["height"])})
            images.append(item)
            notes.append({"filename": name, "converted": None, "stripped": False, "kind": kind})
            continue
        payload, note = prepare_upload(data, strip_workflow)
        up = mcp.call("upload_image", {"data": base64.b64encode(payload).decode("ascii")})
        uuid = _first(up, "uuid", "id", "imageUuid")
        if not uuid:
            raise MCPError("upload_failed", f"Civitai didn't accept {name}.", "Try again; if it keeps failing, "
                           "convert the image to JPEG.", None, up)
        img = {"uuid": uuid}
        width = _first(up, "width") or note.get("width")
        height = _first(up, "height") or note.get("height")
        if width and height:
            img.update({"width": int(width), "height": int(height)})
        images.append(img)
        notes.append({"filename": name, **{k: v for k, v in note.items() if k in ("converted", "stripped")}})
    args: Dict[str, Any] = {"images": images, "publish": bool(publish)}
    if title:
        args["title"] = title[:255]
    if detail:
        args["detail"] = detail
    if tags:
        args["tags"] = tags[:20]
    if model_version_id:
        args["modelVersionId"] = int(model_version_id)
    res = mcp.call("create_post", args)
    post_id = _first(res, "id", "postId") or (res.get("post") or {}).get("id")
    if not post_id:
        raise MCPError("post_failed", "Civitai didn't confirm the post.", "Check your drafts on civitai.com.", None, res)
    published = bool(res.get("publishedAt") or (res.get("post") or {}).get("publishedAt") or publish)
    return {"post_id": post_id, "url": f"https://civitai.com/posts/{post_id}", "published": published,
            "username": me.get("username"), "image_ids": res.get("imageIds") or [], "files": notes}


def _read(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@prompt_server.routes.post("/civicomfy/post/check")
async def route_post_check(request):
    data = await get_request_json(request) or {}
    refs = data.get("files")
    if not isinstance(refs, list) or not refs:
        return json_error(400, "Pick at least one image to post.", code="no_files")
    if len(refs) > MAX_FILES:
        return json_error(400, f"A post holds at most {MAX_FILES} images.", code="too_many_files")
    out = []
    for ref in refs:
        try:
            path = resolve_file(ref)
            raw = await asyncio.to_thread(_read, path)
            res = await asyncio.to_thread(check_bytes, raw, os.path.basename(path))
            res.update({"filename": ref.get("filename"), "subfolder": ref.get("subfolder") or "",
                        "type": ref.get("type") or "output"})
        except PostError as e:
            res = {"ok": False, "filename": ref.get("filename") if isinstance(ref, dict) else None,
                   "error": e.message, "code": e.code, "fix": e.fix, "warnings": [], "size": None,
                   "has_prompt": False, "has_workflow": False, "workflow_too_big": False}
        out.append(res)
    return web.json_response({"files": out})


def credited_resources(paths: List[str]) -> List[Dict[str, Any]]:
    """Models in the PNGs' ComfyUI prompts that Civitai can match by hash."""
    from .CreateRemote import _file_index, _model_folders, find_model_inputs, lookup_airs, sha256_for_path
    index = _file_index(_model_folders())
    files: Dict[Tuple[str, str], Optional[str]] = {}
    for p in paths:
        try:
            chunks = png_chunks(_read(p))
            prompt = json.loads(chunks["prompt"]) if "prompt" in chunks else None
        except Exception:
            prompt = None
        if isinstance(prompt, dict):
            for it in find_model_inputs(prompt, index):
                if it["folder"]:
                    files.setdefault((it["folder"], it["name"]), None)
    hashes = {}
    for key in files:
        try:
            full = folder_paths.get_full_path(key[0], key[1])
            if full:
                hashes[key] = sha256_for_path(full)
        except Exception:
            continue
    found = lookup_airs(list(hashes.values())) if hashes else {}
    out = []
    for (folder, name), sha in hashes.items():
        hit = found.get(sha)
        out.append({"name": (hit or {}).get("name") or os.path.basename(name), "file": name, "folder": folder,
                    "version_id": (hit or {}).get("version_id"),
                    "how": "matched by hash" if hit else "not on Civitai: won't be credited"})
    for (folder, name) in files:
        if (folder, name) not in hashes:
            out.append({"name": os.path.basename(name), "file": name, "folder": folder, "version_id": None,
                        "how": "not found on this computer"})
    return out


@prompt_server.routes.post("/civicomfy/post/resources")
async def route_post_resources(request):
    data = await get_request_json(request) or {}
    refs = data.get("files") or []
    paths = []
    for ref in refs[:MAX_FILES]:
        try:
            paths.append(resolve_file(ref))
        except PostError:
            continue
    try:
        res = await asyncio.to_thread(credited_resources, paths)
    except Exception as e:
        log.info("Civicomfy: couldn't work out credited resources", exc_info=True)
        return json_error(502, "Couldn't check which resources Civitai will credit.", str(e)[:200],
                          code="resources_unavailable")
    return web.json_response({"resources": res})


@prompt_server.routes.get("/civicomfy/post/me")
async def route_post_me(request):
    key = get_civitai_key(request)
    if not key:
        return web.json_response({"username": None, "can_post": False, "code": "no_key",
                                  "message": "Add your Civitai API key in Accounts to post."})
    try:
        me = await asyncio.to_thread(CivitaiMCP(key).require_can_write)
    except MCPError as e:
        return web.json_response({"username": None, "can_post": False, **e.to_dict()})
    return web.json_response({"username": me.get("username"), "can_post": True})


def _clean_tags(tags: Any) -> List[str]:
    if not isinstance(tags, list):
        return []
    out = []
    for t in tags:
        if isinstance(t, str) and t.strip():
            t = t.strip().lstrip("#")[:50]
            if t.lower() not in (x.lower() for x in out):
                out.append(t)
    return out[:20]


@prompt_server.routes.post("/civicomfy/post/create")
async def route_post_create(request):
    try:
        require_writes_allowed(request)
    except SpendRefused as e:
        return _refused(e)
    data = await get_request_json(request) or {}
    refs = data.get("files")
    if not isinstance(refs, list) or not refs:
        return json_error(400, "Pick at least one image to post.", code="no_files")
    if len(refs) > MAX_FILES:
        return json_error(400, f"A post holds at most {MAX_FILES} images.", code="too_many_files")
    mvid = data.get("model_version_id")
    try:
        mvid = int(mvid) if mvid not in (None, "") else None
    except (TypeError, ValueError):
        return json_error(400, "Invalid model version.", code="invalid_model_version")
    try:
        files = []
        for ref in refs:
            path = resolve_file(ref)
            files.append((os.path.basename(path), await asyncio.to_thread(_read, path)))
        blobs = None
        if any(os.path.splitext(n)[1].lower() in VIDEO_EXTS + AUDIO_EXTS for n, _ in files):
            from ...api.orchestration import Orchestration, OrchestrationError
            try:
                blobs = Orchestration(get_civitai_key(request))
            except OrchestrationError as e:
                return json_error(401, e.message, code=e.code, fix=e.fix)
        res = await asyncio.to_thread(
            do_post, _mcp(request), files, (data.get("title") or "").strip() or None,
            (data.get("detail") or "").strip() or None, _clean_tags(data.get("tags")), mvid,
            bool(data.get("publish")), bool(data.get("strip_workflow")), blobs)
    except PostError as e:
        return e.response()
    except MCPError as e:
        if e.code == "forbidden_scope":
            _note(request, "post", 403, f"required scope: {e.details or ''}")
        return _mcp_error(e)
    except Exception as e:  # blob-store upload of a video/audio file (api.orchestration.OrchestrationError)
        if getattr(e, "code", None) and getattr(e, "message", None):
            return json_error(502 if not getattr(e, "status", None) else e.status, e.message, code=e.code,
                              fix=getattr(e, "fix", None))
        raise
    _note(request, "post", 200)
    return web.json_response(res)


@prompt_server.routes.post("/civicomfy/post/delete")
async def route_post_delete(request):
    try:
        require_writes_allowed(request)
    except SpendRefused as e:
        return _refused(e)
    data = await get_request_json(request) or {}
    try:
        post_id = int(data.get("post_id"))
    except (TypeError, ValueError):
        return json_error(400, "Invalid post id.", code="invalid_post")
    try:
        await asyncio.to_thread(_mcp(request).call, "delete_post", {"id": post_id})
    except MCPError as e:
        return _mcp_error(e)
    return web.json_response({"ok": True, "post_id": post_id})


@prompt_server.routes.post("/civicomfy/social/bookmark")
async def route_bookmark(request):
    try:
        require_writes_allowed(request)
    except SpendRefused as e:
        return _refused(e)
    data = await get_request_json(request) or {}
    try:
        model_id = int(data.get("model_id"))
    except (TypeError, ValueError):
        return json_error(400, "Invalid model id.", code="invalid_model")
    args: Dict[str, Any] = {"modelId": model_id, "setTo": bool(data.get("set_to", True))}
    if data.get("version_id"):
        try:
            args["modelVersionId"] = int(data["version_id"])
        except (TypeError, ValueError):
            pass
    try:
        res = await asyncio.to_thread(_mcp(request).call, "toggle_favorite_model", args)
    except MCPError as e:
        if e.code == "forbidden_scope":
            _note(request, "bookmarks", 403, f"required scope: {e.details or ''}")
        return _mcp_error(e)
    state = res.get("favorited") if isinstance(res.get("favorited"), bool) else \
        res.get("bookmarked") if isinstance(res.get("bookmarked"), bool) else args["setTo"]
    return web.json_response({"ok": True, "bookmarked": state})


# ---------------------------------------------------------------------------
# Picking files for the dialog
# ---------------------------------------------------------------------------
def recent_outputs(limit: int = 60, offset: int = 0) -> Dict[str, Any]:
    """Newest images in ComfyUI's output folder, subfolders included (bounded walk)."""
    base = os.path.realpath(folder_paths.get_output_directory())
    found: List[Tuple[float, str, str, int]] = []
    seen = 0
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        depth = os.path.relpath(root, base).count(os.sep)
        if depth > 3:
            dirs[:] = []
        for f in files:
            if f.startswith(".") or not f.lower().endswith(IMAGE_EXTS + VIDEO_EXTS + AUDIO_EXTS):
                continue
            p = os.path.join(root, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            sub = os.path.relpath(root, base)
            found.append((st.st_mtime, "" if sub == "." else sub.replace(os.sep, "/"), f, st.st_size))
            seen += 1
            if seen > 20000:
                break
    found.sort(reverse=True)
    page = found[offset:offset + limit]
    return {"items": [{"filename": f, "subfolder": s, "type": "output", "size": size, "mtime": m}
                      for m, s, f, size in page],
            "next_offset": offset + limit if len(found) > offset + limit else None, "total": len(found)}


@prompt_server.routes.get("/civicomfy/post/outputs")
async def route_post_outputs(request):
    try:
        offset = max(0, int(request.query.get("offset", "0")))
        limit = min(120, max(1, int(request.query.get("limit", "60"))))
    except ValueError:
        offset, limit = 0, 60
    return web.json_response(await asyncio.to_thread(recent_outputs, limit, offset))


@prompt_server.routes.post("/civicomfy/post/from_job")
async def route_post_from_job(request):
    """A Create job's outputs as postable files. Civitai outputs are saved to output/civicomfy first (with the UI
    workflow written back), so the PNG Civitai receives carries the full metadata."""
    data = await get_request_json(request) or {}
    from ...create import jobs as jobs_mod
    job = jobs_mod.get_job(str(data.get("job_id") or ""))
    if not job:
        return json_error(404, "That Create run isn't in the queue anymore.", code="job_missing")
    index = data.get("index")
    index = int(index) if isinstance(index, int) or (isinstance(index, str) and index.isdigit()) else None
    if job.target == "civitai":
        from ...api.orchestration import OrchestrationError
        from .Create import saved_civitai_outputs
        try:  # the copies the automatic save made; only a missing one is fetched from Civitai
            files = await saved_civitai_outputs(job.id, index, request)
        except OrchestrationError as e:
            return json_error(502 if not e.status else e.status, e.message, code=e.code, fix=e.fix)
        return web.json_response({"files": [{"filename": f["filename"], "subfolder": f["subfolder"],
                                             "type": f["type"]} for f in files]})
    outs = [o for o in (job.outputs or []) if o.get("filename") and o.get("type") in ("output", "temp", "input")]
    if index is not None:
        outs = outs[index:index + 1]
    if not outs:
        return json_error(404, "This run has no saved images to post yet.", code="no_outputs",
                          fix="Wait until it's done, or save its results first.")
    return web.json_response({"files": [{"filename": o["filename"], "subfolder": o.get("subfolder") or "",
                                         "type": o.get("type") or "output"} for o in outs]})


def bookmark_state(key: str, model_id: int, host: str = "civitai.com") -> Optional[bool]:
    """Whether the key's user has bookmarked a model: GET /models?favorites=true&ids=<id> (CollectionsRead)."""
    import requests
    from ...api.civitai import USER_AGENT
    r = requests.get(f"https://{host}/api/v1/models", params={"favorites": "true", "ids": model_id, "limit": 1},
                     headers={"Authorization": f"Bearer {key}", "User-Agent": USER_AGENT}, timeout=(10, 30))
    if r.status_code in (401, 403):
        raise PostError(r.status_code, "This API key can't read your bookmarks.",
                        "forbidden_scope" if r.status_code == 403 else "unauthorized",
                        "Create a key with the Collections (read) permission, then save it in Accounts.",
                        scope_text=(r.text or "")[:200])
    if r.status_code >= 400:
        raise PostError(502, f"Civitai returned HTTP {r.status_code}.", "civitai_error", "Try again in a minute.")
    items = (r.json() or {}).get("items") or []
    return any(isinstance(m, dict) and m.get("id") == model_id for m in items)


@prompt_server.routes.get("/civicomfy/social/bookmark")
async def route_bookmark_state(request):
    """-> {"bookmarked": bool | null}. null (with code) when there's no key or it can't read bookmarks."""
    try:
        model_id = int(request.query.get("model_id", ""))
    except ValueError:
        return json_error(400, "Invalid model id.", code="invalid_model")
    key = get_civitai_key(request)
    if not key:
        return web.json_response({"bookmarked": None, "code": "no_key"})
    try:
        state = await asyncio.to_thread(bookmark_state, key, model_id)
    except PostError as e:
        if e.code == "forbidden_scope":
            _note(request, "bookmarks", 403, f"required scope {e.extra.get('scope_text', '')}")
        return web.json_response({"bookmarked": None, "code": e.code, "message": e.message, "fix": e.fix})
    except Exception:
        return web.json_response({"bookmarked": None, "code": "unreachable"})
    return web.json_response({"bookmarked": state})
