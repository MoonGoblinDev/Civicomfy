# ================================================
# File: server/routes/SearchModels.py
# ================================================
import asyncio
import logging
import math

from aiohttp import web

import server  # ComfyUI server instance
from ..utils import (
    bind_request,
    get_request_json,
    http_error_response,
    json_error,
    resolve_civitai_api_key,
    resolve_civitai_host,
)
from ...api.civitai import (
    CivitaiAPI,
    DEFAULT_SORT,
    SEARCH_MAX_HITS,
    SEARCH_MAX_LIMIT,
    SORT_MAP,
    normalize_base_model,
    normalize_model_type,
    process_search_hit,
)

log = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance

_ANY_VALUES = {"", "any", "all"}


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return list(value)
    return None


def _parse_nsfw(value):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("true", "1", "yes"):
            return True
        if v in ("false", "0", "no", ""):
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return None


@prompt_server.routes.post("/civitai/search")
async def route_search_models(request):
    bind_request(request)
    """Search Civitai models through the Meilisearch proxy at https://{host}/api/search/multi-search."""
    try:
        data = await get_request_json(request)
        if not isinstance(data, dict):
            return json_error(400, "Request body must be a JSON object")

        query = data.get("query") or ""
        if not isinstance(query, str):
            return json_error(400, "'query' must be a string")
        query = query.strip()[:200]

        try:
            limit = max(1, min(SEARCH_MAX_LIMIT, int(data.get("limit", 20))))
            page = max(1, int(data.get("page", 1)))
        except (TypeError, ValueError):
            return json_error(400, "'limit' and 'page' must be integers")

        sort = data.get("sort") or DEFAULT_SORT
        if sort not in SORT_MAP:
            log.info("Unknown search sort %r; using %s", sort, DEFAULT_SORT)
            sort = DEFAULT_SORT

        nsfw = _parse_nsfw(data.get("nsfw"))

        # --- Model types: exact Civitai ModelType names, legacy internal keys accepted ---
        raw_types = _as_list(data.get("model_types"))
        if raw_types is None:
            return json_error(400, "'model_types' must be a list of strings")
        types = []
        unknown_types = []
        for t in raw_types:
            if isinstance(t, str) and t.strip().lower() in _ANY_VALUES:
                continue
            norm = normalize_model_type(t)
            if norm is None:
                unknown_types.append(t)
            elif norm not in types:
                types.append(norm)
        if unknown_types:
            return json_error(400, "Unknown model type", f"Not a Civitai model type: {', '.join(map(str, unknown_types))}")

        # --- Base models: validated / escaped before they go into the Meili filter ---
        raw_bases = _as_list(data.get("base_models"))
        if raw_bases is None:
            return json_error(400, "'base_models' must be a list of strings")
        base_models = []
        bad_bases = []
        for b in raw_bases:
            if isinstance(b, str) and b.strip().lower() in _ANY_VALUES:
                continue
            norm = normalize_base_model(b)
            if norm is None:
                bad_bases.append(b)
            elif norm not in base_models:
                base_models.append(norm)
        if bad_bases:
            return json_error(400, "Invalid base model", f"Not a valid base model: {', '.join(map(str, bad_bases))}")

        host = resolve_civitai_host(data)
        api = CivitaiAPI(resolve_civitai_api_key(data), host)

        log.debug("Search on %s: q=%r types=%s base=%s sort=%s nsfw=%s page=%s limit=%s",
                  host, query, types or "any", base_models or "any", sort, nsfw, page, limit)

        result = await asyncio.to_thread(
            api.search_models_meili,
            query=query, types=types or None, base_models=base_models or None,
            sort=sort, limit=limit, page=page, nsfw=nsfw,
        )

        if isinstance(result, dict) and "error" in result:
            status = result.get("status_code")
            api_text = result.get("details")
            api_text = api_text if isinstance(api_text, str) else (str(api_text) if api_text else "")
            if status == 429:
                retry_after = result.get("retry_after")
                retry_after = retry_after if retry_after is not None else 10
                return json_error(429, "Rate limited by Civitai",
                                  f"Civitai is rate limiting searches. Try again in {retry_after} s.",
                                  retry_after=retry_after)
            if status is None:
                return json_error(502, "Could not reach Civitai search",
                                  f"Could not reach Civitai search: {api_text}")
            if status == 400:
                return json_error(400, "Civitai rejected the search", f"Civitai rejected the search: {api_text}")
            return json_error(502, f"Civitai search failed (HTTP {status})",
                              f"Civitai search failed (HTTP {status}). {api_text}".strip())

        items = [process_search_hit(hit, host) for hit in result.get("hits", []) if isinstance(hit, dict)]

        total_hits = int(result.get("estimatedTotalHits") or 0)
        reachable = min(total_hits, SEARCH_MAX_HITS)
        total_pages = math.ceil(reachable / limit) if reachable else 0

        return web.json_response({
            "items": items,
            "metadata": {
                "totalItems": total_hits,
                "currentPage": page,
                "pageSize": limit,
                "totalPages": total_pages,
                # Civitai caps search results at 1000; totalItems is then a lower bound.
                "totalItemsCapped": total_hits >= SEARCH_MAX_HITS,
                "civitaiHost": host,
                "meiliProcessingTimeMs": result.get("processingTimeMs"),
                "meiliOffset": result.get("offset"),
            },
        })

    except web.HTTPException as http_err:
        return http_error_response(http_err)
    except Exception as e:
        log.exception("Unhandled error in /civitai/search")
        return json_error(500, "Internal Server Error", f"An unexpected search error occurred: {e}")
