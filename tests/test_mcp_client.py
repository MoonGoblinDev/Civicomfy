"""Tests for api/civitai_mcp.py (session D): Streamable HTTP JSON-RPC, tools/list caching, structuredContent,
error mapping (not onboarded, muted, scope). No network.

    python -m unittest tests.test_mcp_client -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import json
import os
import sys
import types
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
if "civicomfy" not in sys.modules:
    _pkg = types.ModuleType("civicomfy")
    _pkg.__path__ = [REPO]
    sys.modules["civicomfy"] = _pkg
from civicomfy.api import civitai_mcp as M  # noqa: E402

KEY = "f" * 32
TOOLS = [
    {"name": "whoami", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "search_images", "inputSchema": {"type": "object", "properties": {
        "query": {"type": "string"}, "limit": {"type": "integer"}, "cursor": {"type": "string"}}}},
    {"name": "create_post", "inputSchema": {"type": "object", "properties": {
        "title": {}, "images": {}, "publish": {}, "tags": {}, "modelVersionId": {}, "detail": {}}}},
]


class Resp:
    def __init__(self, status=200, body=None, sse=False, headers=None):
        self.status_code = status
        self.headers = dict(headers or {})
        if sse:
            self.headers["content-type"] = "text/event-stream"
            self.text = "event: message\ndata: " + json.dumps(body) + "\n\n"
        else:
            self.headers.setdefault("content-type", "application/json")
            self.text = json.dumps(body) if body is not None else ""
        self.content = self.text.encode()

    def json(self):
        return json.loads(self.text)


class FakeMCPServer:
    """Answers JSON-RPC like mcp.civitai.com: SSE replies, a session id, scripted tool results."""

    def __init__(self, results=None, expire_once=False):
        self.headers = {}
        self.calls = []
        self.results = results or {}
        self.expire_once = expire_once
        self.inits = 0

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((json, dict(headers or {})))
        m = json.get("method")
        if m == "initialize":
            self.inits += 1
            return Resp(200, {"jsonrpc": "2.0", "id": json["id"], "result": {"protocolVersion": "2025-06-18"}},
                        sse=True, headers={"mcp-session-id": f"s{self.inits}"})
        if m == "notifications/initialized":
            return Resp(202, None)
        if self.expire_once and self.inits == 1:
            self.expire_once = False
            return Resp(404, {"error": "session not found"})
        if m == "tools/list":
            return Resp(200, {"jsonrpc": "2.0", "id": json["id"], "result": {"tools": TOOLS}}, sse=True)
        if m == "tools/call":
            name = json["params"]["name"]
            res = self.results.get(name, {"structuredContent": {"ok": True}})
            if callable(res):
                res = res(json["params"]["arguments"])
            return Resp(200, {"jsonrpc": "2.0", "id": json["id"], "result": res}, sse=True)
        return Resp(400, {"error": "?"})


def client(server, key=KEY):
    M.reset_tools_cache()
    c = M.CivitaiMCP(key, session=types.SimpleNamespace(headers={}, post=server.post))
    return c


class MCPClientTests(unittest.TestCase):
    def test_initialize_session_and_structured(self):
        srv = FakeMCPServer({"whoami": {"structuredContent": {"username": "me", "isOnboarded": True, "muted": False}}})
        c = client(srv)
        self.assertEqual(c.whoami()["username"], "me")
        methods = [b.get("method") for b, _ in srv.calls]
        self.assertEqual(methods[:2], ["initialize", "notifications/initialized"])
        # the session id is sent after initialize, and so is the key
        last_headers = srv.calls[-1][1]
        self.assertEqual(last_headers.get("Mcp-Session-Id"), "s1")
        self.assertEqual(last_headers.get("Authorization"), "Bearer " + KEY)

    def test_tools_list_cached(self):
        srv = FakeMCPServer()
        c = client(srv)
        c.call("search_images", {"query": "x"})
        c.call("search_images", {"query": "y"})
        self.assertEqual(sum(1 for b, _ in srv.calls if b.get("method") == "tools/list"), 1)
        self.assertTrue(c.has_tool("create_post"))
        self.assertFalse(c.has_tool("list_my_collections"))

    def test_unknown_args_dropped(self):
        seen = {}
        srv = FakeMCPServer({"search_images": lambda a: (seen.update(a), {"structuredContent": {"images": []}})[1]})
        client(srv).call("search_images", {"query": "x", "bogus": 1})
        self.assertEqual(seen, {"query": "x"})

    def test_text_fallback(self):
        srv = FakeMCPServer({"whoami": {"content": [{"type": "text", "text": '{"username": "me"}'}]},
                             "search_images": {"content": [{"type": "text", "text": "plain words"}]}})
        c = client(srv)
        self.assertEqual(c.call("whoami", {})["username"], "me")
        self.assertEqual(c.call("search_images", {})["text"], "plain words")

    def test_key_redacted_in_text(self):
        srv = FakeMCPServer({"whoami": {"content": [{"type": "text", "text": f"token {KEY} ok"}]}})
        self.assertNotIn(KEY, client(srv).call("whoami", {})["text"])

    def test_tool_errors(self):
        cases = {
            "Account must complete onboarding first": "not_onboarded",
            "You are muted and cannot post": "muted",
            "API key does not have the required scope MediaWrite": "forbidden_scope",
            "Unauthorized: not logged in": "unauthorized",
            "Post 12 not found": "not_found",
            "Error: post.get: Could not find entity": "not_found",
            "Error: post.delete: You are not authorized to perform this action": "not_allowed",
            "Something odd": "tool_error",
        }
        for text, code in cases.items():
            srv = FakeMCPServer({"create_post": {"isError": True, "content": [{"type": "text", "text": text}]}})
            with self.assertRaises(M.MCPError) as cm:
                client(srv).call("create_post", {"images": []})
            self.assertEqual(cm.exception.code, code, text)
        srv = FakeMCPServer({"create_post": {"isError": True, "content": [{"type": "text", "text": "onboarding"}]}})
        with self.assertRaises(M.MCPError) as cm:
            client(srv).call("create_post", {})
        self.assertEqual(cm.exception.link, M.ONBOARDING_URL)

    def test_require_can_write(self):
        for who, code in (({"isOnboarded": False, "muted": False}, "not_onboarded"),
                          ({"isOnboarded": True, "muted": True}, "muted"),
                          ({"isOnboarded": True, "muted": False, "bannedAt": "2026-01-01"}, "banned")):
            srv = FakeMCPServer({"whoami": {"structuredContent": who}})
            with self.assertRaises(M.MCPError) as cm:
                client(srv).require_can_write()
            self.assertEqual(cm.exception.code, code)
        srv = FakeMCPServer({"whoami": {"structuredContent": {"username": "me", "isOnboarded": True, "muted": False}}})
        self.assertEqual(client(srv).require_can_write()["username"], "me")
        with self.assertRaises(M.MCPError) as cm:
            client(FakeMCPServer(), key=None).require_can_write()
        self.assertEqual(cm.exception.code, "no_key")

    def test_http_errors(self):
        for status, code in ((401, "unauthorized"), (403, "forbidden_scope"), (429, "rate_limited"),
                             (500, "mcp_error")):
            srv = types.SimpleNamespace(headers={}, post=lambda *a, s=status, **k: Resp(s, {"error": "x"}))
            M.reset_tools_cache()
            with self.assertRaises(M.MCPError) as cm:
                M.CivitaiMCP(KEY, session=srv).whoami()
            self.assertEqual(cm.exception.code, code)

    def test_unreachable(self):
        import requests

        def boom(*a, **k):
            raise requests.exceptions.ConnectionError("down")
        M.reset_tools_cache()
        with self.assertRaises(M.MCPError) as cm:
            M.CivitaiMCP(None, session=types.SimpleNamespace(headers={}, post=boom)).call("search_images", {})
        self.assertEqual(cm.exception.code, "unreachable")

    def test_session_expiry_reinitializes(self):
        srv = FakeMCPServer({"whoami": {"structuredContent": {"username": "me"}}}, expire_once=True)
        c = client(srv)
        c._ensure_init()
        c._initialized = True
        self.assertEqual(c._with_session(lambda: c._rpc("tools/call", {"name": "whoami", "arguments": {}}))
                         ["structuredContent"]["username"], "me")
        self.assertEqual(srv.inits, 2)

    def test_no_key_reads(self):
        srv = FakeMCPServer({"search_images": {"structuredContent": {"images": [{"id": 1}], "nextCursor": "c"}}})
        res = client(srv, key=None).call("search_images", {"query": "x"})
        self.assertEqual(res["nextCursor"], "c")
        self.assertNotIn("Authorization", srv.calls[-1][1])


if __name__ == "__main__":
    unittest.main()
