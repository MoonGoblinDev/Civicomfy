"""Civicomfy's MCP server (server/routes/Mcp.py): the JSON-RPC protocol, tool definitions, argument checks, the
access token and the cross-site check, through aiohttp's test client. Tools that call other routes are covered by a
fake Api; no network."""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import asyncio
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY = os.environ.get("COMFYUI_PATH", "")
if not COMFY or not os.path.isfile(os.path.join(COMFY, "folder_paths.py")):
    raise unittest.SkipTest("Set COMFYUI_PATH to a ComfyUI checkout to run these tests")


def setUpModule():
    global M, web, TestClient, TestServer
    sys.dont_write_bytecode = True
    if "folder_paths" not in sys.modules:
        tmp = tempfile.mkdtemp(prefix="civicomfy_mcp_")
        for d in ("custom_nodes", "user", "input", "output", "temp", "models/checkpoints"):
            os.makedirs(os.path.join(tmp, d), exist_ok=True)
        sys.path.insert(0, COMFY)
        import comfy.options
        comfy.options.enable_args_parsing()
        sys.argv = ["test", "--base-directory", tmp]
    import folder_paths  # noqa: F401
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    if "server" not in sys.modules:
        srv = types.ModuleType("server")
        srv.PromptServer = type("PromptServer", (), {"instance": types.SimpleNamespace(routes=web.RouteTableDef())})
        sys.modules["server"] = srv
    if "civicomfy" not in sys.modules:
        pkg = types.ModuleType("civicomfy")
        pkg.__path__ = [REPO]
        sys.modules["civicomfy"] = pkg
    from civicomfy.server.routes import Mcp as M


class McpServer(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp(prefix="civicomfy_mcp_")
        self._p = [mock.patch.object(M, "data_path", side_effect=lambda n: os.path.join(self.tmp, n)),
                   mock.patch.dict(os.environ, {}, clear=False)]
        for p in self._p:
            p.start()
        os.environ.pop(M.ENV_TOKEN, None)
        app = web.Application()
        app.router.add_post(M.ENDPOINT, M.route_mcp)
        app.router.add_get(M.ENDPOINT, M.route_mcp_get)
        app.router.add_get("/civicomfy/mcp/settings", M.route_mcp_settings)
        app.router.add_post("/civicomfy/mcp/settings", M.route_mcp_settings_set)
        app.router.add_get("/civicomfy/llms.txt", M.route_llms_txt)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        for p in self._p:
            p.stop()

    async def rpc(self, method, params=None, mid=1, headers=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if mid is not None:
            msg["id"] = mid
        r = await self.client.post(M.ENDPOINT, json=msg, headers=headers or {})
        return r.status, (await r.json() if r.status not in (202,) else None)

    async def test_handshake(self):
        st, r = await self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                              "clientInfo": {"name": "t", "version": "1"}})
        self.assertEqual(st, 200)
        self.assertEqual(r["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", r["result"]["capabilities"])
        self.assertTrue(r["result"]["instructions"])
        st, _ = await self.rpc("notifications/initialized", mid=None)
        self.assertEqual(st, 202)
        st, r = await self.rpc("initialize", {"protocolVersion": "1999-01-01"})
        self.assertEqual(r["result"]["protocolVersion"], M.PROTOCOL_VERSIONS[0])  # unknown: our newest
        st, r = await self.rpc("ping")
        self.assertEqual(r["result"], {})

    async def test_tools_are_well_formed(self):
        _, r = await self.rpc("tools/list")
        tools = r["result"]["tools"]
        self.assertGreaterEqual(len(tools), 14)
        for t in tools:
            with self.subTest(tool=t["name"]):
                self.assertRegex(t["name"], r"^[a-z_]+$")
                self.assertGreater(len(t["description"]), 40)
                s = t["inputSchema"]
                self.assertEqual(s["type"], "object")
                for req in s.get("required") or []:
                    self.assertIn(req, s["properties"])
                json.dumps(t)  # serialisable
        writes = {t["name"] for t in tools if not t["annotations"]["readOnlyHint"]}
        self.assertEqual(writes, {"download_model", "generate_image"})

    async def test_errors(self):
        _, r = await self.rpc("nope/nope")
        self.assertEqual(r["error"]["code"], -32601)
        _, r = await self.rpc("tools/call", {"name": "no_such_tool", "arguments": {}})
        self.assertEqual(r["error"]["code"], -32602)
        _, r = await self.rpc("tools/call", {"name": "get_model", "arguments": {"model_id": 1, "bogus": 2}})
        self.assertTrue(r["result"]["isError"])
        self.assertIn("bogus", r["result"]["content"][0]["text"])
        _, r = await self.rpc("tools/call", {"name": "get_model", "arguments": {}})
        self.assertIn("model_id", r["result"]["content"][0]["text"])
        resp = await self.client.post(M.ENDPOINT, data="{not json", headers={"Content-Type": "application/json"})
        self.assertEqual((await resp.json())["error"]["code"], -32700)
        resp = await self.client.get(M.ENDPOINT)
        self.assertEqual(resp.status, 405)

    async def test_tool_result_and_tool_error(self):
        class FakeApi:
            def __init__(self, request):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *e):
                return False

            async def get(self, path, **q):
                if path == "/civitai/status":
                    return {"active": [{"filename": "a.safetensors", "progress": 41.5, "speed": 12e6}], "queue": [],
                            "history": [{"filename": "b.safetensors", "status": "failed", "error": "Hash mismatch"}]}
                raise M.ToolError("Civitai is limiting requests right now.", "Try again in a minute.")
        with mock.patch.object(M, "Api", FakeApi):
            _, r = await self.rpc("tools/call", {"name": "download_status", "arguments": {}})
            res = r["result"]
            self.assertFalse(res["isError"])
            self.assertEqual(res["structuredContent"]["active"][0]["progress_pct"], 41.5)
            self.assertEqual(json.loads(res["content"][0]["text"]), res["structuredContent"])
            _, r = await self.rpc("tools/call", {"name": "list_ecosystems", "arguments": {}})
            body = json.loads(r["result"]["content"][0]["text"])
            self.assertTrue(r["result"]["isError"])
            self.assertEqual(body["fix"], "Try again in a minute.")

    async def test_token(self):
        _, r = await self.rpc("ping")
        self.assertIn("result", r)  # open by default
        s = await (await self.client.post("/civicomfy/mcp/settings", json={"require_token": True})).json()
        self.assertTrue(s["token_required"])
        token = s["token"]
        self.assertTrue(token.startswith("cvc_"))
        st, r = await self.rpc("ping")
        self.assertEqual(st, 401)
        st, r = await self.rpc("ping", headers={"Authorization": "Bearer wrong"})
        self.assertEqual(st, 401)
        st, r = await self.rpc("ping", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(st, 200)
        # behind a proxy that wants its own password in Authorization (Runpod's ComfyUI template)
        st, r = await self.rpc("ping", headers={"Authorization": "Bearer proxy-password", "X-Civicomfy-Token": token})
        self.assertEqual(st, 200)
        st, r = await self.rpc("ping", headers={"Authorization": f"Bearer {token}", "X-Civicomfy-Token": "wrong"})
        self.assertEqual(st, 401)
        await self.client.post("/civicomfy/mcp/settings", json={"require_token": False})
        st, _ = await self.rpc("ping")
        self.assertEqual(st, 200)
        os.environ[M.ENV_TOKEN] = "env-token-0123456789"
        st, _ = await self.rpc("ping")
        self.assertEqual(st, 401)
        st, _ = await self.rpc("ping", headers={"Authorization": "Bearer env-token-0123456789"})
        self.assertEqual(st, 200)
        s = await (await self.client.get("/civicomfy/mcp/settings")).json()
        self.assertEqual(s["token_source"], "env")
        os.environ["COMFYUI_PASSWORD"] = "secret-proxy-password"
        s = await (await self.client.get("/civicomfy/mcp/settings")).json()
        self.assertEqual(s["proxy_password_var"], "COMFYUI_PASSWORD")
        self.assertNotIn("secret-proxy-password", json.dumps(s))
        os.environ.pop("COMFYUI_PASSWORD")
        self.assertIsNone(s["token"])  # an environment token is never shown

    async def test_cross_site_refused(self):
        host = f"{self.client.host}:{self.client.port}"
        st, _ = await self.rpc("ping", headers={"Origin": "https://evil.example"})
        self.assertEqual(st, 403)
        st, _ = await self.rpc("ping", headers={"Origin": f"http://{host}"})
        self.assertEqual(st, 200)

    async def test_llms_txt(self):
        r = await self.client.get("/civicomfy/llms.txt")
        text = await r.text()
        self.assertIn("/api/civicomfy/mcp", text)
        self.assertIn("generate_image", text)


if __name__ == "__main__":
    unittest.main()
