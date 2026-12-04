# ================================================
# File: server/routes/GetModelDetails.py
# ================================================
import asyncio
import logging
import os

from aiohttp import web

import server  # ComfyUI server instance
from ..utils import (
    bind_request,
    CivitaiLookupError,
    get_request_json,
    http_error_response,
    is_model_archived,
    json_error,
    resolve_civitai_api_key,
    resolve_civitai_host,
    resolve_civitai_model,
)
from ...api.civitai import CivitaiAPI
from ...config import PLACEHOLDER_IMAGE_PATH

log = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance


def _guess_precision(file_dict):
    try:
        name = (file_dict.get('name') or '').lower()
        meta = (file_dict.get('metadata') or {})
        for key in ('precision', 'dtype', 'fp'):
            val = meta.get(key)
            if isinstance(val, str) and val.strip():
                return val.lower()
        if 'fp8' in name or 'int8' in name or '8bit' in name or '8-bit' in name:
            return 'fp8'
        if 'fp16' in name or 'bf16' in name or '16bit' in name or '16-bit' in name:
            return 'fp16'
        if 'fp32' in name or '32bit' in name or '32-bit' in name:
            return 'fp32'
    except Exception:
        pass
    return 'N/A'


def _html_or_placeholder(value):
    if value is None:
        return "<p><em>No description provided.</em></p>"
    if not isinstance(value, str):
        return "<p><em>Invalid description format.</em></p>"
    if not value.strip():
        return "<p><em>Description is empty.</em></p>"
    return value  # raw HTML; the frontend sanitizes it


def _placeholder_url():
    name = os.path.basename(PLACEHOLDER_IMAGE_PATH) if PLACEHOLDER_IMAGE_PATH else "placeholder.jpeg"
    return f"./{name}"


@prompt_server.routes.post("/civitai/get_model_details")
async def route_get_model_details(request):
    bind_request(request)
    """Model/version details for the download preview."""
    try:
        data = await get_request_json(request)
        if not isinstance(data, dict):
            return json_error(400, "Request body must be a JSON object", success=False)
        model_url_or_id = data.get("model_url_or_id")
        if model_url_or_id is None or not str(model_url_or_id).strip():
            return json_error(400, "Missing 'model_url_or_id'", success=False)

        host = resolve_civitai_host(data)
        api = CivitaiAPI(resolve_civitai_api_key(data), host)

        details = await asyncio.to_thread(
            resolve_civitai_model, api, model_url_or_id,
            data.get("model_version_id"), data.get("file_id"), data.get("file_name_contains"),
        )
        model_info = details['model_info']
        version_info = details['version_info']
        primary_file = details['primary_file']
        target_model_id = details['target_model_id']
        target_version_id = details['target_version_id']

        creator = model_info.get('creator') if isinstance(model_info.get('creator'), dict) else {}
        stats = model_info.get('stats') or version_info.get('stats') or {}

        _meta = primary_file.get('metadata') or {}

        # Thumbnail: first image/video of the version
        thumbnail_url = None
        thumbnail_type = "image"
        nsfw_level = None
        images = version_info.get("images")
        if isinstance(images, list) and images and isinstance(images[0], dict) and images[0].get("url"):
            first_image = images[0]
            thumbnail_url = first_image["url"]
            thumbnail_type = "video" if first_image.get("type") == "video" else "image"
            try:
                lvl = first_image.get("nsfwLevel")
                nsfw_level = int(lvl) if lvl is not None else None
            except (TypeError, ValueError):
                nsfw_level = None
        if not thumbnail_url:
            thumbnail_url = _placeholder_url()

        files_list = []
        for f in version_info.get("files") or []:
            if not isinstance(f, dict):
                continue
            _fmeta = f.get("metadata") or {}
            files_list.append({
                "id": f.get("id"),
                "name": f.get("name"),
                "size_kb": f.get("sizeKB"),
                "format": _fmeta.get("format"),
                "model_size": _fmeta.get("size"),
                "precision": _guess_precision(f),
                "downloadable": bool(f.get("downloadUrl")),
                "type": f.get("type"),
                "primary": bool(f.get("primary")),
                "hashes": f.get("hashes") if isinstance(f.get("hashes"), dict) else {},
            })

        # Access state
        paid_access = version_info.get("paidAccess") if isinstance(version_info.get("paidAccess"), dict) else None
        early_access_deadline = version_info.get("earlyAccessDeadline") or version_info.get("earlyAccessEndsAt")
        if not early_access_deadline and paid_access and not paid_access.get("permanent"):
            early_access_deadline = paid_access.get("endsAt")
        requires_paid_access = bool(paid_access) or bool(model_info.get("hasActivePaidAccess") and early_access_deadline)

        return web.json_response({
            "success": True,
            "model_id": target_model_id,
            "version_id": target_version_id,
            "model_name": model_info.get('name'),
            "version_name": version_info.get('name') or 'Unknown Version',
            "creator_username": creator.get('username') or 'Unknown Creator',
            "model_type": model_info.get('type') or 'Unknown',
            "description_html": _html_or_placeholder(model_info.get('description')),
            "version_description_html": _html_or_placeholder(version_info.get('description')),
            "stats": {
                "downloads": stats.get('downloadCount', 0),
                "likes": stats.get('thumbsUpCount', 0),
                "dislikes": stats.get('thumbsDownCount', 0),
                "buzz": stats.get('tippedAmountCount', 0),
            },
            "file_info": {
                "id": primary_file.get('id'),
                "name": primary_file.get('name', 'N/A'),
                "size_kb": primary_file.get('sizeKB', 0),
                "format": _meta.get('format', 'N/A'),
                "model_size": _meta.get('size', 'N/A'),
                "precision": _guess_precision(primary_file),
                "hashes": primary_file.get("hashes") if isinstance(primary_file.get("hashes"), dict) else {},
            },
            "files": files_list,
            "thumbnail_url": thumbnail_url,
            "thumbnail_type": thumbnail_type,
            "nsfw_level": nsfw_level,
            "base_model": version_info.get("baseModel") or "N/A",
            "early_access_deadline": early_access_deadline,
            "requires_paid_access": requires_paid_access,
            "archived": is_model_archived(model_info),
            "usage_control": version_info.get("usageControl"),
            "civitai_url": api.model_page_url(target_model_id, target_version_id),
            "civitai_host": host,
        })

    except CivitaiLookupError as err:
        log.info("Model details lookup failed (%s): %s", err.status, err.message)
        return err.to_response(success=False)
    except web.HTTPException as http_err:
        return http_error_response(http_err)
    except Exception as e:
        log.exception("Unhandled error in /civitai/get_model_details")
        return json_error(500, "Internal Server Error", f"An unexpected error occurred: {e}", success=False)
