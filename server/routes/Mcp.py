# ================================================
# File: server/routes/Mcp.py
# ================================================
"""Civicomfy as an MCP server, so an AI assistant (Claude Code / Desktop, Cursor, any MCP client) can find, download
and run models on this ComfyUI, local or on a cloud pod.

Transport: MCP Streamable HTTP, stateless, served by ComfyUI itself at ``POST /civicomfy/mcp`` (JSON-RPC 2.0 in, JSON
out; no server-sent events). GET and DELETE answer 405, as the spec allows for a server without streams.

Access: like the rest of ComfyUI, open to whoever can reach it, unless an access token is set (Settings -> AI access,
or ``CIVICOMFY_MCP_TOKEN``): then every call needs it, in ``X-Civicomfy-Token: <token>`` (works behind a proxy that
uses Authorization for its own password) or ``Authorization: Bearer <token>``. A browser request from another
site (an Origin that isn't this host) is refused either way (DNS rebinding).

Each tool calls Civicomfy's own routes over loopback, so an assistant gets exactly what the UI gets: the same
validation, spending limits and Buzz confirmations, the same downloads queue.
"""
import asyncio
import base64
import hmac
import json
import logging
import os
import secrets
import urllib.parse
from typing import Any, Callable, Dict, List, Optional, Tuple

import aiohttp
from aiohttp import web

import server  # ComfyUI server instance

from ...api.civitai_key import atomic_write_json
from ...utils.data_dir import data_path

log = logging.getLogger("civicomfy")
prompt_server = server.PromptServer.instance

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
ENV_TOKEN = "CIVICOMFY_MCP_TOKEN"
TOKEN_FILE = "mcp.json"
ENDPOINT = "/civicomfy/mcp"
try:
    from ...api.civitai import PLUGIN_VERSION as _VERSION
except Exception:
    _VERSION = ""

INSTRUCTIONS = """Civicomfy connects this ComfyUI to Civitai and Hugging Face.
- Find models: search_models, then get_model for versions and files; get_requirements lists the text encoders, VAEs
  and LoRAs a model needs. download_model downloads a version together with what it needs to run;
  download_status follows downloads; list_installed shows what's on this machine.
- Generate images: list_ecosystems shows the model families and their settings. generate_image runs on this GPU
  (target "local", free) or on Civitai (target "civitai", costs Buzz: call estimate_cost first and ask the user before
  spending; a run over their limit returns needs_confirmation). get_job waits for a run and returns its images.
- Learn from images: search_images and get_image_info give prompts, settings and the models behind Civitai images.
- check_workflow lists a ComfyUI workflow's missing models and where to get them.
Ids: Civitai model ids and model *version* ids are different numbers; most tools want the version id."""


# ---------------------------------------------------------------------------------------------------------------
# access
# ---------------------------------------------------------------------------------------------------------------
def stored_token() -> Optional[str]:
    try:
        with open(data_path(TOKEN_FILE), "r", encoding="utf-8") as fh:
            t = (json.load(fh) or {}).get("token")
        return t if isinstance(t, str) and len(t) >= 16 else None
    except (OSError, ValueError):
        return None


def active_token() -> Tuple[Optional[str], Optional[str]]:
    """(token, "env"|"stored") or (None, None) when the endpoint is open."""
    env = os.environ.get(ENV_TOKEN, "").strip()
    if env:
        return env, "env"
    t = stored_token()
    return (t, "stored") if t else (None, None)


def set_token(on: bool) -> Optional[str]:
    path = data_path(TOKEN_FILE)
    if not on:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return None
    token = "cvc_" + secrets.token_urlsafe(32)
    atomic_write_json(path, {"token": token}, mode=0o600)
    return token


def _origin_ok(request) -> bool:
    origin = request.headers.get("Origin")
    if not origin:
        return True  # not a browser: MCP clients send no Origin
    try:
        o = urllib.parse.urlsplit(origin)
        host = (request.headers.get("X-Forwarded-Host") or request.headers.get("Host") or "").split(",")[0].strip()
        return bool(o.netloc) and o.netloc.lower() == host.lower()
    except ValueError:
        return False


TOKEN_HEADER = "X-Civicomfy-Token"


def _authorized(request) -> bool:
    """The token in X-Civicomfy-Token, or as `Authorization: Bearer`. A proxy in front of ComfyUI that wants its own
    password in Authorization (Runpod's ComfyUI template) leaves X-Civicomfy-Token for Civicomfy."""
    token, _ = active_token()
    if not token:
        return True
    got = request.headers.get(TOKEN_HEADER, "").strip()
    if not got:
        auth = request.headers.get("Authorization", "")
        got = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    return bool(got) and hmac.compare_digest(got, token)


def public_base(request) -> str:
    """This ComfyUI as the client reached it (a pod's proxy URL included): for links in results."""
    proto = (request.headers.get("X-Forwarded-Proto") or request.scheme or "http").split(",")[0].strip()
    host = (request.headers.get("X-Forwarded-Host") or request.host or "").split(",")[0].strip()
    return f"{proto}://{host}"


# ---------------------------------------------------------------------------------------------------------------
# calling Civicomfy's own routes
# ---------------------------------------------------------------------------------------------------------------
class ToolError(Exception):
    """A failure the assistant should read: message plus what to do about it."""

    def __init__(self, message: str, fix: Optional[str] = None, data: Any = None):
        super().__init__(message)
        self.message, self.fix, self.data = message, fix, data


def _loopback_base() -> str:
    try:
        from comfy.cli_args import args
        scheme = "https" if getattr(args, "tls_keyfile", None) and getattr(args, "tls_certfile", None) else "http"
    except Exception:
        scheme = "http"
    port = getattr(prompt_server, "port", None) or 8188
    addr = str(getattr(prompt_server, "address", "") or "127.0.0.1")
    if addr in ("0.0.0.0", "::", "", "localhost") or "," in addr:
        addr = "127.0.0.1"
    if ":" in addr and not addr.startswith("["):
        addr = f"[{addr}]"
    return f"{scheme}://{addr}:{port}/api"


class Api:
    """Calls to this ComfyUI's routes for one MCP request (keeps the caller's ComfyUI user)."""

    def __init__(self, request):
        self.request = request
        self.headers = {"Accept": "application/json"}
        if request.headers.get("comfy-user"):
            self.headers["comfy-user"] = request.headers["comfy-user"]
        self._session: Optional[aiohttp.ClientSession] = None

    async def __aenter__(self):
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=180),
                                              connector=aiohttp.TCPConnector(ssl=False))
        return self

    async def __aexit__(self, *exc):
        await self._session.close()

    async def call(self, method: str, path: str, *, query: Optional[dict] = None, body: Any = None,
                   ok: Tuple[int, ...] = (200,)) -> Tuple[int, Any]:
        q = {k: (",".join(map(str, v)) if isinstance(v, (list, tuple)) else v)
             for k, v in (query or {}).items() if v is not None and v != "" and v != []}
        url = _loopback_base() + path
        async with self._session.request(method, url, params=q, json=body, headers=self.headers) as r:
            text = await r.text()
            try:
                data = json.loads(text) if text else None
            except ValueError:
                data = {"error": text[:300]}
            if r.status not in ok:
                msg = (data or {}).get("message") or (data or {}).get("error") or f"HTTP {r.status}"
                fix = (data or {}).get("fix") or (data or {}).get("details")
                raise ToolError(str(msg), fix if isinstance(fix, str) else None, data)
            return r.status, data

    async def get(self, path, **query):
        return (await self.call("GET", path, query=query))[1]

    async def post(self, path, body, ok=(200,)):
        return await self.call("POST", path, body=body, ok=ok)

    async def raw(self, path: str, query: Optional[dict] = None) -> Tuple[Optional[str], bytes]:
        async with self._session.get(_loopback_base() + path, params=query or {}, headers=self.headers) as r:
            if r.status != 200:
                return None, b""
            return r.headers.get("Content-Type"), await r.read()


# ---------------------------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------------------------
def _trim(s: Any, n: int = 400) -> Optional[str]:
    if not isinstance(s, str) or not s.strip():
        return None
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _drop_empty(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


async def _civitai_version(version_id: int) -> Dict[str, Any]:
    """Public Civitai version info (no key): modelId, name, baseModel, model type, air."""
    def fetch():
        import requests
        from ...api.civitai import USER_AGENT
        r = requests.get(f"https://civitai.com/api/v1/model-versions/{int(version_id)}",
                         headers={"User-Agent": USER_AGENT}, timeout=(5, 20))
        if r.status_code == 404:
            raise ToolError(f"Civitai has no model version {version_id}.",
                            "Use a model *version* id (get_model lists them), not the model id.")
        r.raise_for_status()
        return r.json()
    return await asyncio.to_thread(fetch)


def _ecosystem_for(schema: dict, base_model: str) -> Optional[str]:
    b = (base_model or "").strip().lower()
    for e in schema.get("ecosystems") or []:
        if any(b == str(x).lower() for x in e.get("base_models") or []):
            return e["id"]
    return None


def _model_ref(v: Dict[str, Any]) -> Dict[str, Any]:
    return {"source": "civitai", "model_id": v.get("modelId"), "version_id": v.get("id"),
            "name": (v.get("model") or {}).get("name") or v.get("name"), "version_name": v.get("name"),
            "base_model": v.get("baseModel"), "air": v.get("air")}


# ---------------------------------------------------------------------------------------------------------------
# tools
# ---------------------------------------------------------------------------------------------------------------
TOOLS: Dict[str, Dict[str, Any]] = {}


def tool(name: str, title: str, description: str, schema: Dict[str, Any], *, read_only: bool = True,
         destructive: bool = False, open_world: bool = True):
    def wrap(fn: Callable):
        TOOLS[name] = {"fn": fn, "def": {
            "name": name, "title": title, "description": description,
            "inputSchema": {"type": "object", "additionalProperties": False, **schema},
            "annotations": {"title": title, "readOnlyHint": read_only, "destructiveHint": destructive,
                            "idempotentHint": read_only, "openWorldHint": open_world}}}
        return fn
    return wrap


_INT = {"type": "integer", "minimum": 1}


@tool("search_models", "Search models",
      "Search Civitai (default) or Hugging Face for models: checkpoints, LoRAs, embeddings, VAEs and more. Returns ids, "
      "names, types, base models and whether each is already installed here.",
      {"properties": {
          "query": {"type": "string", "description": "Words to search for. Empty: the most popular models."},
          "source": {"type": "string", "enum": ["civitai", "huggingface"], "default": "civitai"},
          "types": {"type": "array", "items": {"type": "string"},
                    "description": "Civitai model types, e.g. [\"Checkpoint\"], [\"LORA\"], [\"TextualInversion\"]."},
          "base_models": {"type": "array", "items": {"type": "string"},
                          "description": "Civitai base models, e.g. [\"Illustrious\"], [\"Flux.1 D\"], [\"SDXL 1.0\"]."},
          "sort": {"type": "string", "enum": ["Relevancy", "Most Downloaded", "Highest Rated", "Newest"]},
          "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 12}}})
async def t_search_models(api: Api, a: dict, req) -> dict:
    src = "hf" if a.get("source") == "huggingface" else "civitai"
    q = {"source": src, "q": a.get("query") or "", "limit": a.get("limit") or 12}
    if src == "civitai":
        q.update(types=a.get("types"), base=a.get("base_models"), sort=a.get("sort") or ("Relevancy" if a.get("query") else None))
    res = await api.get("/civicomfy/discover/search", **q)
    items = []
    for it in (res or {}).get("items") or []:
        if src == "hf":
            items.append(_drop_empty({"repo": it.get("id") or it.get("repo"), "task": it.get("pipeline_tag"),
                                      "downloads": it.get("downloads"), "likes": it.get("likes")}))
        else:
            items.append(_drop_empty({"model_id": it.get("id"), "name": it.get("name"), "type": it.get("type"),
                                      "base_model": it.get("base_model"),
                                      "creator": (it.get("creator") or {}).get("username") if isinstance(it.get("creator"), dict) else it.get("creator"),
                                      "downloads": (it.get("stats") or {}).get("downloads"),
                                      "installed": bool(it.get("installed")) or None,
                                      "generation_only": bool((it.get("flags") or {}).get("generation_only")) or None,
                                      "url": it.get("url")}))
    return {"results": items, "more": bool((res or {}).get("next_cursor")),
            "next_step": "get_model with a model_id for its versions and files." if src == "civitai" else None}


@tool("get_model", "Model details",
      "A Civitai model: its versions (each with its own version id and base model), and for one version its files, "
      "trigger words, access limits and description.",
      {"properties": {"model_id": _INT, "version_id": {**_INT, "description": "Which version; default the newest."}},
       "required": ["model_id"]})
async def t_get_model(api: Api, a: dict, req) -> dict:
    d = await api.get(f"/civicomfy/discover/model/{int(a['model_id'])}", version=a.get("version_id"))
    m, v = d.get("model") or {}, d.get("version") or {}
    gating = v.get("gating") or {}
    return _drop_empty({
        "model_id": m.get("id"), "name": m.get("name"), "type": m.get("type"), "url": m.get("url"),
        "creator": (m.get("creator") or {}).get("username"), "tags": (m.get("tags") or [])[:12],
        "versions": [_drop_empty({"version_id": x.get("id"), "name": x.get("name"), "base_model": x.get("base_model")})
                     for x in (d.get("versions") or [])[:25]],
        "version": _drop_empty({
            "version_id": v.get("id"), "name": v.get("name"), "base_model": v.get("base_model"), "air": v.get("air"),
            "trigger_words": v.get("trained_words"), "installed": bool(v.get("installed")) or None,
            "files": [_drop_empty({"file_id": f.get("id"), "name": f.get("name"), "kind": f.get("kind"),
                                   "size_mb": round((f.get("size_bytes") or f.get("size") or 0) / 1e6) or None,
                                   "format": f.get("format"), "precision": f.get("fp") or f.get("quant"),
                                   "primary": bool(f.get("primary")) or None, "installed": bool(f.get("installed")) or None})
                      for f in v.get("files") or []],
            "access": _drop_empty({k: gating.get(k) for k in ("generation_only", "paid", "early_access", "archived")
                                   if gating.get(k)}),
            "about": _trim(_strip_html(v.get("description") or ""), 600)}),
        "about": _trim(_strip_html(m.get("description") or ""), 800),
        "next_step": "get_requirements, then download_model with this version_id."})


def _strip_html(s: str) -> str:
    import re
    return re.sub(r"<[^>]+>", " ", s or "")


@tool("get_requirements", "What a model needs to run",
      "The extra files a Civitai model version needs in ComfyUI (text encoders, VAE, optional LoRAs) and whether each "
      "is already installed. download_model downloads the required ones for you.",
      {"properties": {"version_id": _INT, "file_id": {**_INT, "description": "A specific file; default the main one."}},
       "required": ["version_id"]})
async def t_get_requirements(api: Api, a: dict, req) -> dict:
    v = await _civitai_version(a["version_id"])
    _, d = await api.post("/civicomfy/companions", {"model_url_or_id": str(v.get("modelId")),
                                                     "model_version_id": int(a["version_id"]), "file_id": a.get("file_id")})
    fam = (d or {}).get("family") or {}
    return _drop_empty({
        "family": fam.get("label"), "self_contained": bool(fam.get("self_contained")) or None,
        "needs": [_drop_empty({"what": c.get("label"), "folder": c.get("folder"), "required": bool(c.get("required")),
                               "installed": bool(c.get("installed")), "note": c.get("note") or None,
                               "file": (next((x for x in c.get("variants") or [] if x.get("default")), None)
                                        or (c.get("variants") or [{}])[0]).get("filename")})
                  for c in (d or {}).get("companions") or []],
        "warnings": (d or {}).get("warnings")})


@tool("download_model", "Download a model",
      "Download a Civitai model version into this ComfyUI's model folders, together with the files it needs to run "
      "(text encoders, VAE). Skips what's already installed. Returns at once; follow with download_status.",
      {"properties": {
          "version_id": _INT,
          "file_id": {**_INT, "description": "A specific file of the version (get_model lists them); default the main one."},
          "include_requirements": {"type": "boolean", "default": True},
          "folder": {"type": "string", "description": "ComfyUI model folder to save into, e.g. \"loras\"; default by type."}},
       "required": ["version_id"]}, read_only=False)
async def t_download_model(api: Api, a: dict, req) -> dict:
    vid = int(a["version_id"])
    v = await _civitai_version(vid)
    d = await api.get(f"/civicomfy/discover/model/{int(v['modelId'])}", version=vid)
    files = (d.get("version") or {}).get("files") or []
    mains = [f for f in files if f.get("kind") == "model"] or files
    main = next((f for f in files if f.get("id") == a.get("file_id")), None) if a.get("file_id") else \
        next((f for f in mains if f.get("primary")), mains[0] if mains else None)
    if not main:
        raise ToolError("This version has no file to download.", "Check get_model for its files.")
    items = [_drop_empty({"source": "civitai", "model_version_id": vid, "file_id": main["id"],
                          "folder": a.get("folder") or main.get("folder")})]
    needs = []
    if a.get("include_requirements", True):
        try:
            _, comp = await api.post("/civicomfy/companions", {"model_url_or_id": str(v["modelId"]),
                                                               "model_version_id": vid, "file_id": main["id"]})
            for c in (comp or {}).get("companions") or []:
                if c.get("required") and not c.get("installed") and c.get("variants"):
                    var = next((x for x in c["variants"] if x.get("default")), c["variants"][0])
                    items.append({"source": "catalog", "variant_id": str(var["id"])})
                    needs.append(c.get("label"))
        except ToolError as e:
            needs.append(f"(couldn't check what it needs: {e.message})")
    _, res = await api.post("/civicomfy/download_files", {"items": items, "civitai_host": "civitai.com"})
    results = (res or {}).get("results") or []
    return _drop_empty({
        "queued": [r.get("filename") for r in results if r.get("status") == "queued"],
        "already_installed": [r.get("filename") for r in results if r.get("status") == "exists"],
        "failed": [_drop_empty({"file": r.get("filename"), "error": r.get("error"), "details": r.get("details")})
                   for r in results if r.get("status") == "error"],
        "requirements_added": needs, "next_step": "download_status to follow progress."})


@tool("download_status", "Downloads",
      "Downloads in progress and waiting, and the most recent finished or failed ones.",
      {"properties": {}})
async def t_download_status(api: Api, a: dict, req) -> dict:
    s = await api.get("/civitai/status")

    def row(x, done=False):
        return _drop_empty({"file": x.get("filename"), "status": x.get("status"),
                            "progress_pct": None if done else round(float(x.get("progress") or 0), 1),
                            "speed_mb_s": None if done else round(float(x.get("speed") or 0) / 1e6, 1) or None,
                            "error": x.get("error")})
    return {"active": [row(x) for x in s.get("active") or []], "waiting": [row(x) for x in s.get("queue") or []],
            "recent": [row(x, True) for x in (s.get("history") or [])[:10]]}


@tool("list_installed", "Installed models",
      "Model files on this machine (from Civicomfy's Library), with what Civitai knows about them.",
      {"properties": {"query": {"type": "string"}, "folder": {"type": "string", "description": "e.g. checkpoints, loras"},
                      "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}}})
async def t_list_installed(api: Api, a: dict, req) -> dict:
    r = await api.get("/civicomfy/library/files", q=a.get("query"), folder=a.get("folder"), limit=a.get("limit") or 50)
    out = []
    for f in r.get("items") or r.get("files") or []:
        civ = f.get("civitai") or {}
        out.append(_drop_empty({"file": f.get("filename") or f.get("name"), "folder": f.get("folder"),
                                "size_mb": round((f.get("size") or 0) / 1e6) or None,
                                "civitai_model": civ.get("name") if civ.get("name") != f.get("filename") else None,
                                "version": civ.get("version_name"), "model_id": civ.get("model_id"),
                                "version_id": civ.get("version_id"), "base_model": civ.get("base_model"),
                                "type": civ.get("type"), "trigger_words": civ.get("trained_words"),
                                "update_available": bool(f.get("update_available")) or None,
                                "missing_requirements": [c.get("label") or c for c in f.get("missing_companions") or []]}))
    return {"files": out, "total": r.get("total"), "more": bool(r.get("next_cursor"))}


@tool("list_ecosystems", "Model families for generating",
      "The model families generate_image can run (SDXL, Illustrious, Flux, Anima, …): where each runs (this GPU, "
      "Civitai), its built-in models, sizes and which settings it takes.",
      {"properties": {"family": {"type": "string", "description": "One family id for its full details."}}})
async def t_list_ecosystems(api: Api, a: dict, req) -> dict:
    s = await api.get("/civicomfy/create/schema")
    out = []
    for e in s.get("ecosystems") or []:
        if a.get("family") and e["id"] != a["family"]:
            continue
        brief = _drop_empty({"id": e["id"], "label": e.get("label"), "runs_local": bool(e.get("local")),
                             "runs_on_civitai": bool(e.get("civitai")), "base_models": e.get("base_models")})
        if a.get("family"):
            c = e.get("controls") or {}
            brief.update(_drop_empty({
                "operations": e.get("operations"),
                "builtin_models": [{"id": b["id"], "label": b.get("label")} for b in e.get("builtin_models") or []],
                "sizes": [f"{x.get('aspect')} {x.get('width')}x{x.get('height')}" for x in e.get("sizes") or []],
                "settings": [k for k in ("negative", "cfg", "steps", "sampler", "scheduler", "seed") if c.get(k)],
                "loras": "lora" in (c.get("resources") or []), "defaults": e.get("defaults"),
                "notes": " ".join(x for x in (e.get("notes"), e.get("notes_local"), e.get("notes_civitai")) if x) or None}))
        out.append(brief)
    if a.get("family") and not out:
        raise ToolError(f"No family {a['family']!r}.", "Call list_ecosystems without arguments for the ids.")
    return {"families": out, "default": s.get("default_ecosystem")}


_GEN_SCHEMA = {"properties": {
    "prompt": {"type": "string"},
    "negative_prompt": {"type": "string"},
    "family": {"type": "string", "description": "Model family id (list_ecosystems). Default: from model_version_id, "
                                                "else the last-used installed model."},
    "model_version_id": {**_INT, "description": "A Civitai checkpoint version to use."},
    "builtin_model": {"type": "string", "description": "A built-in model id of the family (list_ecosystems family=…)."},
    "loras": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                         "properties": {"version_id": _INT, "strength": {"type": "number", "default": 1}},
                                         "required": ["version_id"]}},
    "aspect": {"type": "string", "description": "e.g. \"1:1\", \"2:3\", \"16:9\" (the family's sizes)."},
    "width": _INT, "height": _INT,
    "steps": _INT, "cfg_scale": {"type": "number"}, "seed": {"type": "integer", "minimum": 0},
    "quantity": {"type": "integer", "minimum": 1, "maximum": 4, "default": 1},
    "target": {"type": "string", "enum": ["local", "civitai"], "default": "local",
               "description": "local: this machine's GPU, free. civitai: Civitai's servers, costs Buzz."}},
    "required": ["prompt"]}


async def _build_form(api: Api, a: dict) -> Tuple[dict, dict]:
    schema = await api.get("/civicomfy/create/schema")
    model = None
    fam = a.get("family")
    if a.get("model_version_id"):
        v = await _civitai_version(a["model_version_id"])
        model = _model_ref(v)
        fam = fam or _ecosystem_for(schema, v.get("baseModel"))
        if not fam:
            raise ToolError(f"Civicomfy can't generate with {v.get('baseModel')!r} models.",
                            "list_ecosystems shows the families it can run.")
    if fam and (model or a.get("builtin_model")):
        form = (await api.get("/civicomfy/create/defaults", ecosystem=fam))["form"]
    else:  # no model named: one already installed (of this family), like Create opens with
        form = (await api.get("/civicomfy/create/start", ecosystem=fam))["form"]
        form.pop("start_reason", None)
    eco = next((e for e in schema.get("ecosystems") or [] if e["id"] == form.get("ecosystem")), {})
    if model:
        form["model"] = model
    elif a.get("builtin_model"):
        if not any(b["id"] == a["builtin_model"] for b in eco.get("builtin_models") or []):
            raise ToolError(f"{eco.get('label')} has no built-in model {a['builtin_model']!r}.",
                            f"list_ecosystems family={eco.get('id')} lists them.")
        form["model"] = {"source": "builtin", "id": a["builtin_model"]}
    res = []
    for l in a.get("loras") or []:
        lv = await _civitai_version(l["version_id"])
        res.append({"type": "lora", "model_id": lv.get("modelId"), "version_id": lv.get("id"),
                    "name": (lv.get("model") or {}).get("name"), "version_name": lv.get("name"),
                    "strength": float(l.get("strength", 1)), "air": lv.get("air"), "base_model": lv.get("baseModel")})
    if res:
        form["resources"] = res
    form["prompt"] = a["prompt"]
    if a.get("negative_prompt") is not None:
        form["negative_prompt"] = a["negative_prompt"]
    if a.get("aspect"):
        size = next((s for s in eco.get("sizes") or [] if s.get("aspect") == a["aspect"]), None)
        if not size:
            raise ToolError(f"{eco.get('label')} has no {a['aspect']} size.",
                            "Sizes: " + ", ".join(s.get("aspect") for s in eco.get("sizes") or []))
        form.update(width=size["width"], height=size["height"], aspect=size["aspect"])
    for k in ("width", "height", "steps", "cfg_scale", "seed", "quantity"):
        if a.get(k) is not None:
            form[k] = a[k]
    if a.get("width") or a.get("height"):
        form["aspect"] = "custom"
    return form, eco


@tool("estimate_cost", "Cost on Civitai",
      "How much Buzz a generate_image run on Civitai would cost (free check, nothing is spent), and your balance.",
      _GEN_SCHEMA)
async def t_estimate_cost(api: Api, a: dict, req) -> dict:
    form, eco = await _build_form(api, a)
    _, e = await api.post("/civicomfy/create/estimate", {"form": form})
    if e.get("buzz") is None and e.get("note"):
        raise ToolError(e["note"], e.get("fix"))
    buzz = await api.get("/civicomfy/account/buzz")
    spend = await api.get("/civicomfy/settings/spending")
    return _drop_empty({"family": eco.get("label"), "buzz": e.get("buzz"), "per_second": e.get("per_second"),
                        "insufficient": bool(e.get("insufficient")) or None,
                        "balance": {k: buzz.get(k) for k in ("blue", "yellow", "green") if buzz.get(k) is not None} or None,
                        "asks_before_runs_over": spend.get("confirm_over"), "daily_cap": spend.get("daily_cap"),
                        "spent_today": spend.get("spent_today")})


@tool("generate_image", "Generate images",
      "Generate images with Civicomfy's Create: on this machine's GPU (target local, free; missing model files are "
      "downloaded first) or on Civitai (target civitai, costs Buzz; ask the user first). Returns a job id at once: "
      "follow with get_job.",
      {**_GEN_SCHEMA, "properties": {**_GEN_SCHEMA["properties"], "confirm_spend": {
          "type": "boolean", "default": False,
          "description": "Civitai runs over the user's ask-first limit only start with true, after the user agreed."},
          "allow_downloads": {
          "type": "boolean", "default": False,
          "description": "A local run whose model files aren't installed yet only starts with true (it downloads them "
                         "first). Without it you get the list and sizes to ask the user about."}}},
      read_only=False)
async def t_generate_image(api: Api, a: dict, req) -> dict:
    target = a.get("target") or "local"
    form, eco = await _build_form(api, a)
    _, r = await api.post("/civicomfy/create/resolve", {"form": form, "target": target})
    can = (r.get("can_run") or {})
    if not can.get(target):
        why = (can.get("why") or {}).get(target) or next((b.get("message") for b in r.get("blockers") or []), None)
        other = "civitai" if target == "local" else "local"
        raise ToolError(f"Can't run this {'here' if target == 'local' else 'on Civitai'}: {why or 'not available'}",
                        f"Try target \"{other}\"." if can.get(other) else None)
    downloads = [f for f in r.get("files") or [] if f.get("state") == "download"]
    if target == "local" and downloads and not a.get("allow_downloads"):
        total = sum(int(f.get("size") or 0) for f in downloads)
        return {"needs_downloads": True, "family": eco.get("label"),
                "files": [_drop_empty({"name": f.get("name"), "file": f.get("filename"), "folder": f.get("folder"),
                                       "size_mb": round((f.get("size") or 0) / 1e6) or None}) for f in downloads],
                "total_gb": round(total / 1e9, 2),
                "next_step": "Ask the user; to go ahead call generate_image again with allow_downloads true, or pick an "
                             "installed model (list_installed) or target \"civitai\"."}
    status, out = await api.call("POST", "/civicomfy/create/run",
                                 body={"form": r.get("form") or form, "target": target, "confirm": bool(a.get("confirm_spend"))},
                                 ok=(200, 409))
    if status == 409:
        if out.get("needs_confirm"):
            return {"needs_confirmation": True, "message": out.get("message"),
                    "next_step": "Ask the user; if they agree, call generate_image again with confirm_spend true."}
        raise ToolError(out.get("message") or "Refused.", out.get("fix"))
    job = out.get("job") or {}
    return _drop_empty({"job_id": job.get("id"), "state": job.get("state"), "family": eco.get("label"),
                        "target": target, "downloading_first": [f.get("name") or f.get("filename") for f in downloads],
                        "next_step": "get_job with this job_id and wait_seconds to get the images."})


@tool("get_job", "Generation job",
      "A generate_image job: its state, progress, and when done its images (shown to you, plus links). "
      "wait_seconds waits for it to finish.",
      {"properties": {"job_id": {"type": "string"},
                      "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 120, "default": 0},
                      "include_images": {"type": "boolean", "default": True}},
       "required": ["job_id"]})
async def t_get_job(api: Api, a: dict, req) -> dict:
    jid = str(a["job_id"])
    wait = max(0, min(120, int(a.get("wait_seconds") or 0)))
    loop = asyncio.get_event_loop()
    deadline = loop.time() + wait
    while True:
        job = (await api.get(f"/civicomfy/create/jobs/{urllib.parse.quote(jid)}")).get("job") or {}
        if job.get("state") in ("done", "failed", "cancelled") or loop.time() >= deadline:
            break
        await asyncio.sleep(1.5)
    base = public_base(req)
    outs = job.get("outputs") or []
    result = _drop_empty({
        "job_id": job.get("id"), "state": job.get("state"),
        "progress": (job.get("progress") or {}).get("label"),
        "error": _drop_empty({k: (job.get("error") or {}).get(k) for k in ("message", "fix")}) or None,
        "cost_buzz": (job.get("cost") or {}).get("total") if isinstance(job.get("cost"), dict) else job.get("cost"),
        "outputs": [_drop_empty({"kind": o.get("kind") or "image",
                                 "url": f"{base}/api/civicomfy/create/jobs/{urllib.parse.quote(jid)}/outputs/{i}",
                                 "saved_as": (o.get("saved") or {}).get("filename") or (o.get("filename") if o.get("type") == "output" else None)})
                    for i, o in enumerate(outs)]})
    images = []
    if job.get("state") == "done" and a.get("include_images", True):
        for i, o in enumerate(outs[:4]):
            if (o.get("kind") or "image") != "image":
                continue
            ref = o.get("saved") if isinstance(o.get("saved"), dict) else (o if o.get("type") in ("output", "temp") else None)
            if ref and ref.get("filename"):
                ctype, data = await api.raw("/view", {"filename": ref["filename"], "subfolder": ref.get("subfolder") or "",
                                                      "type": ref.get("type") or "output", "preview": "webp;80"})
            else:
                ctype, data = await api.raw(f"/civicomfy/create/jobs/{urllib.parse.quote(jid)}/outputs/{i}")
            if data and len(data) < 3_000_000:
                images.append({"type": "image", "data": base64.b64encode(data).decode(),
                               "mimeType": (ctype or "image/webp").split(";")[0]})
    if job.get("state") not in ("done", "failed", "cancelled"):
        result["next_step"] = "Call get_job again (wait_seconds up to 120) until state is done."
    return {"_result": result, "_images": images}


@tool("search_images", "Search Civitai images",
      "Images on Civitai with their prompts: for ideas, or to see what a model makes.",
      {"properties": {"query": {"type": "string"},
                      "model_version_id": {**_INT, "description": "Only images made with this version."},
                      "base_model": {"type": "string"},
                      "sort": {"type": "string", "enum": ["Most Reactions", "Newest", "Most Comments", "Most Collected"]},
                      "limit": {"type": "integer", "minimum": 1, "maximum": 40, "default": 12}}})
async def t_search_images(api: Api, a: dict, req) -> dict:
    view = "model" if a.get("model_version_id") else "feed"
    r = await api.get("/civicomfy/gallery/images", view=view, q=a.get("query"), sort=a.get("sort") or "Most Reactions",
                      period="AllTime" if view == "model" else "Week", base_model=a.get("base_model"),
                      model_version_id=a.get("model_version_id"), limit=a.get("limit") or 12, browsing_level=7)
    return {"images": [_drop_empty({"image_id": it.get("id"), "url": it.get("url"), "base_model": it.get("base_model"),
                                    "prompt": _trim((it.get("meta") or {}).get("prompt"), 300),
                                    "has_workflow": bool(it.get("has_workflow")) or None})
                       for it in r.get("items") or []],
            "next_step": "get_image_info for an image's full settings and the models that made it."}


@tool("get_image_info", "Image details",
      "A Civitai image's prompt, settings and the models and LoRAs that made it, with whether each is installed here.",
      {"properties": {"image_id": _INT}, "required": ["image_id"]})
async def t_get_image_info(api: Api, a: dict, req) -> dict:
    d = await api.get(f"/civicomfy/gallery/image/{int(a['image_id'])}")
    m = d.get("meta") or {}
    return _drop_empty({
        "image_id": d.get("id"), "url": d.get("page_url"), "base_model": d.get("base_model"),
        "prompt": m.get("prompt"), "negative_prompt": m.get("negative"),
        "settings": _drop_empty({k: m.get(k) for k in ("sampler", "scheduler", "steps", "cfg", "seed", "clip_skip")}),
        "size": m.get("size"),
        "made_with": [_drop_empty({"name": r.get("name"), "type": r.get("type"), "version_id": r.get("version_id"),
                                   "weight": r.get("weight"), "installed": bool(r.get("installed")),
                                   "state": r.get("state")}) for r in d.get("resources") or []],
        "has_comfy_workflow": bool((d.get("workflow") or {}).get("has_ui")) or None})


@tool("check_workflow", "Check a workflow's models",
      "Which models a ComfyUI workflow (JSON, UI or API format) uses, which are missing here, and where to get them.",
      {"properties": {"workflow": {"type": "object", "description": "The workflow JSON."}}, "required": ["workflow"]})
async def t_check_workflow(api: Api, a: dict, req) -> dict:
    _, r = await api.post("/civicomfy/workflow/inspect", {"source": "graph", "workflow": a["workflow"], "name": "from AI"})
    out = []
    for m in (r or {}).get("models") or []:
        src = (m.get("sources") or [{}])[0]
        out.append(_drop_empty({"file": m.get("filename") or m.get("name"), "folder": m.get("folder"),
                                "installed": bool(m.get("installed")), "optional": bool(m.get("optional")) or None,
                                "size_mb": round((m.get("size") or 0) / 1e6) or None,
                                "get_it_from": src.get("label"), "civitai_version_id": src.get("model_version_id"),
                                "status": m.get("status")}))
    return _drop_empty({"models": out, "missing": sum(1 for x in out if not x.get("installed")),
                        "missing_custom_nodes": [n.get("pack") or n.get("class") or n for n in (r or {}).get("missing_nodes") or []],
                        "warnings": (r or {}).get("warnings")})


@tool("account_status", "Civitai account",
      "Whether a Civitai API key is set and what it allows, the Buzz balance, and the spending limits.",
      {"properties": {}})
async def t_account_status(api: Api, a: dict, req) -> dict:
    st = await api.get("/civicomfy/auth/status")
    buzz = await api.get("/civicomfy/account/buzz")
    spend = await api.get("/civicomfy/settings/spending")
    return _drop_empty({"has_key": bool(st.get("has_key")), "username": st.get("username"),
                        "key_allows": st.get("capabilities"),
                        "balance": {k: buzz.get(k) for k in ("blue", "yellow", "green") if buzz.get(k) is not None} or None,
                        "spending": spend,
                        "setup": None if st.get("has_key") else "Ask the user to add a Civitai API key in Civicomfy → Accounts."})


# ---------------------------------------------------------------------------------------------------------------
# JSON-RPC
# ---------------------------------------------------------------------------------------------------------------
def _ok(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid, code: int, message: str, data: Any = None):
    e = {"code": code, "message": message}
    if data is not None:
        e["data"] = data
    return {"jsonrpc": "2.0", "id": mid, "error": e}


def _validate(schema: dict, args: dict) -> Optional[str]:
    if not isinstance(args, dict):
        return "arguments must be an object"
    props = schema.get("properties") or {}
    for k in schema.get("required") or []:
        if args.get(k) in (None, ""):
            return f"missing {k!r}"
    for k in args:
        if k not in props:
            return f"unknown argument {k!r} (takes: {', '.join(props) or 'nothing'})"
    return None


async def _call_tool(request, params: dict) -> dict:
    name = params.get("name")
    args = params.get("arguments") or {}
    t = TOOLS.get(name)
    if not t:
        raise LookupError(name)
    problem = _validate(t["def"]["inputSchema"], args)
    if problem:
        return {"content": [{"type": "text", "text": f"Invalid arguments: {problem}."}], "isError": True}
    try:
        async with Api(request) as api:
            res = await t["fn"](api, args, request)
    except ToolError as e:
        body = _drop_empty({"error": e.message, "fix": e.fix})
        return {"content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}], "isError": True}
    except Exception as e:  # a bug or an outage: say so plainly
        log.warning("[Civicomfy] MCP tool %s failed: %s", name, e, exc_info=True)
        return {"content": [{"type": "text", "text": json.dumps({"error": f"{name} failed: {e}"})}], "isError": True}
    images = []
    if isinstance(res, dict) and "_result" in res:
        images, res = res.get("_images") or [], res["_result"]
    res = {k: v for k, v in res.items() if v is not None} if isinstance(res, dict) else res
    return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}, *images],
            "structuredContent": res if isinstance(res, dict) else {"result": res}, "isError": False}


async def _handle(request, msg: Any) -> Optional[dict]:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _err(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
    mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:  # a notification (notifications/initialized, cancelled…): nothing to answer
        return None
    if method == "initialize":
        asked = params.get("protocolVersion")
        return _ok(mid, {"protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                         "capabilities": {"tools": {"listChanged": False}},
                         "serverInfo": {"name": "civicomfy", "title": "Civicomfy", "version": str(_VERSION or "2.0")},
                         "instructions": INSTRUCTIONS})
    if method == "ping":
        return _ok(mid, {})
    if method == "tools/list":
        return _ok(mid, {"tools": [t["def"] for t in TOOLS.values()]})
    if method == "tools/call":
        try:
            return _ok(mid, await _call_tool(request, params))
        except LookupError:
            return _err(mid, -32602, f"Unknown tool: {params.get('name')}")
    if method in ("resources/list", "prompts/list"):
        return _ok(mid, {method.split("/")[0]: []})
    return _err(mid, -32601, f"Method not found: {method}")


@prompt_server.routes.post(ENDPOINT)
async def route_mcp(request):
    if not _origin_ok(request):
        return web.json_response(_err(None, -32000, "Cross-site requests aren't allowed."), status=403)
    if not _authorized(request):
        return web.json_response(_err(None, -32001, "Civicomfy's MCP access token is missing or wrong."), status=401,
                                 headers={"WWW-Authenticate": 'Bearer realm="civicomfy"'})
    try:
        body = await request.json()
    except Exception:
        return web.json_response(_err(None, -32700, "Parse error"), status=400)
    if isinstance(body, list):
        replies = [r for r in [await _handle(request, m) for m in body] if r is not None]
        return web.json_response(replies) if replies else web.Response(status=202)
    reply = await _handle(request, body)
    return web.json_response(reply) if reply is not None else web.Response(status=202)


@prompt_server.routes.get(ENDPOINT)
async def route_mcp_get(request):
    return web.Response(status=405, headers={"Allow": "POST"}, text="Civicomfy's MCP server takes POST requests.")


@prompt_server.routes.delete(ENDPOINT)
async def route_mcp_delete(request):
    return web.Response(status=405, headers={"Allow": "POST"})


# ---------------------------------------------------------------------------------------------------------------
# settings (Settings -> AI access)
# ---------------------------------------------------------------------------------------------------------------
# Password proxies some images put in front of ComfyUI, by the variable that holds the password: clients must send
# it as `Authorization: Bearer <password>`. Only the variable's name is ever shown, never its value.
_PROXY_PASSWORD_VARS = ("COMFYUI_PASSWORD",)


def _settings(request) -> dict:
    token, source = active_token()
    proxy = next((v for v in _PROXY_PASSWORD_VARS if os.environ.get(v)), None)
    return {"url": public_base(request) + "/api" + ENDPOINT, "token_required": bool(token), "token_source": source,
            "token": token if source == "stored" else None, "proxy_password_var": proxy,
            "tools": [t["def"]["name"] for t in TOOLS.values()]}


@prompt_server.routes.get("/civicomfy/mcp/settings")
async def route_mcp_settings(request):
    return web.json_response(_settings(request))


@prompt_server.routes.post("/civicomfy/mcp/settings")
async def route_mcp_settings_set(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    if os.environ.get(ENV_TOKEN, "").strip():
        return web.json_response({"error": f"The token is set by {ENV_TOKEN} on the server.", "code": "env_token"},
                                 status=409)
    await asyncio.to_thread(set_token, bool((data or {}).get("require_token")))
    return web.json_response(_settings(request))


# llms.txt: what an AI needs to know to connect, at a URL it can fetch.
@prompt_server.routes.get("/civicomfy/llms.txt")
async def route_llms_txt(request):
    url = public_base(request) + "/api" + ENDPOINT
    lines = ["# Civicomfy", "", "> Civicomfy connects this ComfyUI to Civitai and Hugging Face: find and download models "
             "with what they need, generate images here or on Civitai, and read the prompts and models behind images.",
             "", "## MCP server", "", f"- Endpoint (MCP Streamable HTTP): {url}",
             f"- Access token: {'required: send X-Civicomfy-Token: <token> (or Authorization: Bearer <token>)' if active_token()[0] else 'not required'}",
             f"- Claude Code: `claude mcp add --transport http civicomfy {url}`", "", "## Tools", ""]
    for t in TOOLS.values():
        d = t["def"]
        lines.append(f"- {d['name']}: {d['description']}")
    lines += ["", "## Notes", "", INSTRUCTIONS]
    return web.Response(text="\n".join(lines) + "\n", content_type="text/plain")
