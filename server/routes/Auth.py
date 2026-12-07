# ================================================
# File: server/routes/Auth.py   (Civicomfy 2.0, session B)
# ================================================
"""Accounts: the Civitai API key, spending limits and the Buzz balance.

GET    /civicomfy/auth/status            -> status (never the key)
POST   /civicomfy/auth/key      {key}    -> saves after Civitai accepts it; 400 code "invalid_key"
DELETE /civicomfy/auth/key               -> status
POST   /civicomfy/auth/migrate  {key}    -> moves the 1.x setting into the store (idempotent)
GET    /civicomfy/settings/spending      -> {"confirm_over","daily_cap","spent_today"}
POST   /civicomfy/settings/spending      -> same
GET    /civicomfy/account/buzz           -> {"available": true, "blue","green","yellow","total"} | {"available": false}
GET    /civicomfy/account/summary        -> {"buzz", "vault"} for the Accounts screen (best effort)

Any browser that reaches this ComfyUI may set the key and the limits (a cloud pod is used through its web link).
The key itself never goes back to a browser.
"""
import asyncio
import logging

from aiohttp import web

import server  # ComfyUI server instance
from ..utils import json_error
from ...api import civitai_key as K
from ...api import civitai_account as A

logger = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance


async def _json(request) -> dict:
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


@prompt_server.routes.get("/civicomfy/auth/status")
async def route_auth_status(request):
    refresh = request.query.get("refresh") in ("1", "true", "yes")
    try:
        status = await asyncio.to_thread(K.get_status, request, refresh)
    except Exception:
        logger.exception("[Civicomfy] auth/status failed")
        return json_error(500, "Couldn't read the account status.")
    return web.json_response(status)


@prompt_server.routes.post("/civicomfy/auth/key")
async def route_auth_save_key(request):
    data = await _json(request)
    try:
        status = await asyncio.to_thread(K.save_key, request, data.get("key"))
    except K.InvalidKey as e:
        return json_error(400, e.message, code=e.code if e.code != "key_refused" else "invalid_key",
                          fix=e.fix or "Copy the key again from civitai.com/user/account → API Keys.")
    except K.KeyCheckUnavailable as e:
        return json_error(502, str(e), code="check_unavailable", fix="Check your connection and try again.")
    except OSError:
        logger.exception("[Civicomfy] Could not save the API key")
        return json_error(500, "Couldn't save the key on the ComfyUI server (file permissions?).", code="store_failed")
    return web.json_response(status)


@prompt_server.routes.delete("/civicomfy/auth/key")
async def route_auth_remove_key(request):
    try:
        status = await asyncio.to_thread(K.remove_key, request)
    except OSError:
        logger.exception("[Civicomfy] Could not remove the API key")
        return json_error(500, "Couldn't remove the key on the ComfyUI server (file permissions?).",
                          code="store_failed")
    return web.json_response(status)


@prompt_server.routes.post("/civicomfy/auth/migrate")
async def route_auth_migrate(request):
    """The frontend sends the 1.x ``Civicomfy.ApiKey`` value once, then clears it. A stored key always wins, so this
    is safe to repeat."""
    data = await _json(request)
    try:
        status = await asyncio.to_thread(K.migrate_key, request, data.get("key"))
    except OSError:
        logger.exception("[Civicomfy] Could not migrate the API key")
        return json_error(500, "Couldn't save the key on the ComfyUI server (file permissions?).", code="store_failed")
    return web.json_response(status)


@prompt_server.routes.get("/civicomfy/settings/spending")
async def route_get_spending(request):
    return web.json_response(K.get_spending())


@prompt_server.routes.post("/civicomfy/settings/spending")
async def route_set_spending(request):
    data = await _json(request)
    values = {k: data[k] for k in ("confirm_over", "daily_cap") if k in data}
    try:
        resp = await asyncio.to_thread(K.set_spending, values)
    except ValueError as e:
        return json_error(400, str(e), code="invalid_value")
    except OSError:
        logger.exception("[Civicomfy] Could not save spending settings")
        return json_error(500, "Couldn't save the spending limits on the ComfyUI server.", code="store_failed")
    return web.json_response(resp)


@prompt_server.routes.get("/civicomfy/account/buzz")
async def route_buzz(request):
    key = K.get_civitai_key(request)
    force = request.query.get("refresh") in ("1", "true", "yes")
    return web.json_response(await asyncio.to_thread(A.get_buzz, key, force))


@prompt_server.routes.get("/civicomfy/account/summary")
async def route_account_summary(request):
    """Buzz and Vault usage in one call for the Accounts screen. Each part is best effort."""
    key = K.get_civitai_key(request)
    if not key:
        return web.json_response({"buzz": {"available": False}, "vault": None})

    async def vault():
        try:
            return await asyncio.to_thread(A.vault_get, key, request)
        except A.AccountError as e:
            return {"member": None, "error": e.message, "code": e.code, "fix": e.fix}

    buzz, vault_info = await asyncio.gather(asyncio.to_thread(A.get_buzz, key), vault())
    return web.json_response({"buzz": buzz, "vault": vault_info})
