# ================================================
# File: api/civitai_mcp.py
# ================================================
"""Civitai site MCP client (2.0, session D): Streamable HTTP JSON-RPC to https://mcp.civitai.com/mcp.

Synchronous (``requests``); async routes call it through ``asyncio.to_thread``.

- ``initialize`` once per client (the server hands back an ``Mcp-Session-Id``), then ``tools/call``.
- ``tools/list`` is cached for an hour per process, so parameter names come from the live schema.
- ``call`` returns ``structuredContent`` when the tool sends it, otherwise ``{"text": ...}``.
- Failures raise ``MCPError`` with a stable ``code``, user-facing ``message`` and ``fix``. Accounts that aren't
  onboarded or are muted get their own codes, so the UI can link to the fix.

Reads work without a key; writes need one. The key is sent only to mcp.civitai.com and never logged.
"""
import json
import logging
import threading
import time
from typing import Any, Dict, List, Optional

import requests

log = logging.getLogger("civicomfy")

MCP_URL = "https://mcp.civitai.com/mcp"
PROTOCOL_VERSION = "2025-06-18"
TOOLS_TTL = 3600.0
TIMEOUT = (10, 90)
ONBOARDING_URL = "https://civitai.com/user/onboarding"

try:
    from .civitai import USER_AGENT, PLUGIN_VERSION
except Exception:  # pragma: no cover
    USER_AGENT, PLUGIN_VERSION = "Civicomfy", ""

_tools_cache: Dict[str, Any] = {"tools": None, "at": 0.0}
_tools_lock = threading.Lock()


class MCPError(Exception):
    def __init__(self, code: str, message: str, fix: Optional[str] = None, status: Optional[int] = None,
                 details: Any = None, link: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fix = fix
        self.status = status
        self.details = details
        self.link = link

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"code": self.code, "message": self.message}
        if self.fix:
            d["fix"] = self.fix
        if self.link:
            d["link"] = self.link
        return d


def classify_tool_error(tool: str, text: str) -> MCPError:
    """Map a tool's error text (``isError: true``) to a named MCPError."""
    low = (text or "").lower()
    if "onboard" in low:
        return MCPError("not_onboarded", "Your Civitai account hasn't finished onboarding, so it can't post yet.",
                        "Finish onboarding on civitai.com, then try again.", None, text, ONBOARDING_URL)
    if "muted" in low:
        return MCPError("muted", "Your Civitai account is muted, so it can't post or react right now.",
                        "Check your notifications on civitai.com for why and for how long.", None, text,
                        "https://civitai.com/user/notifications")
    if "banned" in low:
        return MCPError("banned", "This Civitai account is banned.", None, None, text)
    if "scope" in low:
        return MCPError("forbidden_scope", "This API key isn't allowed to do that on Civitai.",
                        "Create a key with the Media (write) and User permissions, then save it in Accounts.",
                        None, text)
    if "not authorized" in low or "permission" in low or "forbidden" in low:
        return MCPError("not_allowed", "Civitai refused: you can only change your own posts and images, and this "
                        "one may already be gone.", "Check it on civitai.com.", None, text)
    if "unauthorized" in low or "api key" in low and "invalid" in low or "not logged in" in low \
            or "authentication" in low:
        return MCPError("unauthorized", "Civitai didn't accept the API key.",
                        "Check the key on the Accounts screen; it may have been revoked.", None, text)
    if "rate limit" in low or "too many" in low:
        return MCPError("rate_limited", "Civitai is limiting requests right now.", "Try again in a minute.",
                        None, text)
    if "not found" in low or "does not exist" in low or "could not find" in low:
        return MCPError("not_found", "Civitai couldn't find that.", None, None, text)
    if "too large" in low or "10 mb" in low or "file size" in low:
        return MCPError("too_large", "Civitai refused the file: it's too large (10 MB max).",
                        "Convert it to JPEG or WebP, or make it smaller.", None, text)
    return MCPError("tool_error", f"Civitai couldn't {tool.replace('_', ' ')}: {(text or 'unknown error')[:300]}",
                    None, None, text)


def _parse_body(r: requests.Response) -> Any:
    ct = r.headers.get("content-type", "")
    if "text/event-stream" in ct:
        last = None
        for line in (r.text or "").splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    try:
                        msg = json.loads(payload)
                    except ValueError:
                        continue
                    if isinstance(msg, dict) and ("result" in msg or "error" in msg):
                        return msg
                    last = msg
        return last
    if not r.content:
        return None
    try:
        return r.json()
    except ValueError:
        return None


class CivitaiMCP:
    """Streamable HTTP JSON-RPC client for https://mcp.civitai.com/mcp."""

    def __init__(self, key: Optional[str], url: str = MCP_URL, session: Optional[requests.Session] = None):
        self._key = key or None
        self.url = url
        self.s = session or requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT, "Content-Type": "application/json",
                               "Accept": "application/json, text/event-stream"})
        self._id = 0
        self._session_id: Optional[str] = None
        self._initialized = False
        self._lock = threading.Lock()

    @property
    def has_key(self) -> bool:
        return bool(self._key)

    # -- transport -------------------------------------------------------
    def _post(self, body: Dict[str, Any]) -> Any:
        headers: Dict[str, str] = {}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        try:
            r = self.s.post(self.url, json=body, headers=headers, timeout=TIMEOUT)
        except requests.exceptions.RequestException as e:
            raise MCPError("unreachable", "Couldn't reach Civitai's MCP server.",
                           "Check the internet connection and try again.", None, type(e).__name__)
        sid = r.headers.get("mcp-session-id")
        if sid:
            self._session_id = sid
        if r.status_code == 401:
            raise MCPError("unauthorized", "Civitai didn't accept the API key.",
                           "Check the key on the Accounts screen; it may have been revoked.", 401)
        if r.status_code == 403:
            raise MCPError("forbidden_scope", "This API key isn't allowed to do that on Civitai.",
                           "Create a key with the needed permissions, then save it in Accounts.", 403)
        if r.status_code == 429:
            raise MCPError("rate_limited", "Civitai is limiting requests right now.", "Try again in a minute.", 429)
        if r.status_code == 404 and self._session_id and body.get("method") != "initialize":
            # Session expired on the server: start over once.
            raise _SessionExpired()
        if r.status_code >= 400:
            raise MCPError("mcp_error", f"Civitai's MCP server returned HTTP {r.status_code}.",
                           "Try again in a few minutes.", r.status_code, (r.text or "")[:300])
        return _parse_body(r)

    def _rpc(self, method: str, params: Optional[Dict[str, Any]] = None, notify: bool = False) -> Any:
        body: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            self._id += 1
            body["id"] = self._id
        msg = self._post(body)
        if notify:
            return None
        if not isinstance(msg, dict):
            raise MCPError("mcp_error", "Civitai's MCP server sent an unreadable reply.", None)
        if msg.get("error"):
            err = msg["error"]
            text = err.get("message") if isinstance(err, dict) else str(err)
            raise classify_tool_error(params.get("name", method) if params else method, text or "")
        return msg.get("result")

    def _ensure_init(self) -> None:
        if self._initialized:
            return
        self._rpc("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                 "clientInfo": {"name": "civicomfy", "version": PLUGIN_VERSION or "2.0"}})
        self._rpc("notifications/initialized", notify=True)
        self._initialized = True

    def _with_session(self, fn):
        with self._lock:
            self._ensure_init()
            try:
                return fn()
            except _SessionExpired:
                self._initialized = False
                self._session_id = None
                self._ensure_init()
                return fn()

    # -- API --------------------------------------------------------------
    def list_tools(self, force: bool = False) -> List[Dict[str, Any]]:
        with _tools_lock:
            if not force and _tools_cache["tools"] is not None and time.time() - _tools_cache["at"] < TOOLS_TTL:
                return _tools_cache["tools"]
        result = self._with_session(lambda: self._rpc("tools/list", {})) or {}
        tools = result.get("tools") or []
        with _tools_lock:
            _tools_cache["tools"] = tools
            _tools_cache["at"] = time.time()
        return tools

    def tool_schema(self, name: str) -> Optional[Dict[str, Any]]:
        for t in self.list_tools():
            if t.get("name") == name:
                return t.get("inputSchema") or {}
        return None

    def has_tool(self, name: str) -> bool:
        try:
            return self.tool_schema(name) is not None
        except MCPError:
            return False

    def call(self, tool: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """Call a tool. Returns structuredContent, else {"text": ...}. Raises MCPError on isError."""
        schema = None
        try:
            schema = self.tool_schema(tool)
        except MCPError:
            schema = None  # tools/list failing shouldn't block the call itself
        if schema is not None:
            props = schema.get("properties")
            if isinstance(props, dict) and props:
                unknown = [k for k in args if k not in props]
                if unknown:
                    log.debug("MCP %s: dropping arguments the live schema doesn't list: %s", tool, unknown)
                    args = {k: v for k, v in args.items() if k in props}
        result = self._with_session(lambda: self._rpc("tools/call", {"name": tool, "arguments": args})) or {}
        text = " ".join(c.get("text", "") for c in result.get("content") or []
                        if isinstance(c, dict) and c.get("type") == "text").strip()
        if self._key and text:
            text = text.replace(self._key, "••••")
        if result.get("isError"):
            raise classify_tool_error(tool, text)
        sc = result.get("structuredContent")
        if sc is not None:
            return sc if isinstance(sc, dict) else {"items": sc}
        if text:
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return parsed
            except ValueError:
                pass
        return {"text": text}

    # -- conveniences ----------------------------------------------------
    def whoami(self) -> Dict[str, Any]:
        return self.call("whoami", {})

    def require_can_write(self) -> Dict[str, Any]:
        """whoami, then raise if the account can't use write tools (not onboarded, muted, banned)."""
        if not self._key:
            raise MCPError("no_key", "Add your Civitai API key to post.",
                           "Open Accounts and paste a key with the Media (write) permission.")
        me = self.whoami()
        if me.get("bannedAt"):
            raise MCPError("banned", "This Civitai account is banned.", None)
        if me.get("muted"):
            raise MCPError("muted", "Your Civitai account is muted, so it can't post right now.",
                           "Check your notifications on civitai.com for why and for how long.", None, None,
                           "https://civitai.com/user/notifications")
        if me.get("isOnboarded") is False:
            raise MCPError("not_onboarded",
                           "Your Civitai account hasn't finished onboarding, so it can't post yet.",
                           "Finish onboarding on civitai.com, then try again.", None, None, ONBOARDING_URL)
        return me


class _SessionExpired(Exception):
    pass


def reset_tools_cache() -> None:
    with _tools_lock:
        _tools_cache["tools"] = None
        _tools_cache["at"] = 0.0
