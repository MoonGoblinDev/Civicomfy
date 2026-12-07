"""Shell and settings (session A): every Civitai call resolves the key on the server (stored key, then
CIVITAI_API_KEY, then the 1.x body key during the transition); the Hugging Face token store; the request is bound
per task so helpers deep in a route pick the right user. Network-free.

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest discover -s tests -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import asyncio
import os
import stat
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY = os.environ.get("COMFYUI_PATH", "")
if not COMFY or not os.path.isfile(os.path.join(COMFY, "folder_paths.py")):
    raise unittest.SkipTest("Set COMFYUI_PATH to a ComfyUI checkout to run these tests")

sys.dont_write_bytecode = True
TMP = tempfile.mkdtemp(prefix="civicomfy_shell_test_")
# Test files share one process under `discover`: reuse folder_paths if an earlier file set it up.
if "folder_paths" in sys.modules:
    BASE = os.path.dirname(sys.modules["folder_paths"].models_dir)
else:
    BASE = os.path.join(TMP, "ComfyUI")
for d in ("user", "input", "output", "temp", "models/loras"):
    os.makedirs(os.path.join(BASE, d), exist_ok=True)
sys.path.insert(0, COMFY)
import comfy.options  # noqa: E402

comfy.options.enable_args_parsing()
sys.argv = ["test", "--base-directory", BASE]
import folder_paths  # noqa: E402,F401
from aiohttp import web  # noqa: E402

_srv = types.ModuleType("server")
_srv.PromptServer = type("PromptServer", (), {"instance": types.SimpleNamespace(routes=web.RouteTableDef())})
sys.modules.setdefault("server", _srv)
_pkg = types.ModuleType("civicomfy")
_pkg.__path__ = [REPO]
sys.modules["civicomfy"] = _pkg

from civicomfy.server import utils as U  # noqa: E402
from civicomfy.api import civitai_key as K  # noqa: E402


class KeyResolution(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        os.environ.pop("CIVITAI_API_KEY", None)
        U._REQUEST.set(None)

    def tearDown(self):
        self.env.stop()

    def test_stored_key_wins_over_body_key(self):
        with mock.patch.object(K, "get_civitai_key", return_value="stored-key"):
            self.assertEqual(U.resolve_civitai_api_key({"api_key": "old-1x-key"}), "stored-key")

    def test_body_key_is_the_transition_fallback(self):
        with mock.patch.object(K, "get_civitai_key", return_value=None):
            self.assertEqual(U.resolve_civitai_api_key({"api_key": " old "}), "old")
            self.assertIsNone(U.resolve_civitai_api_key({}))

    def test_bound_request_reaches_deep_helpers(self):
        seen = []

        def fake(request=None):
            seen.append(request)
            return "k"
        req = object()
        with mock.patch.object(K, "get_civitai_key", side_effect=fake):
            async def route():
                U.bind_request(req)
                # asyncio.to_thread copies the context, as the routes' worker calls do.
                return await asyncio.to_thread(U.resolve_civitai_api_key, None)
            self.assertEqual(asyncio.run(route()), "k")
        self.assertIs(seen[-1], req)

    def test_key_store_failure_never_breaks_a_request(self):
        with mock.patch.object(K, "get_civitai_key", side_effect=RuntimeError("disk")):
            os.environ["CIVITAI_API_KEY"] = "env-key"
            self.assertEqual(U.resolve_civitai_api_key({}), "env-key")


class HfToken(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=TMP)
        self.p = mock.patch.object(K, "credentials_dir", return_value=self.dir)
        self.p.start()
        self.env = mock.patch.dict(os.environ, {"HF_TOKEN_PATH": os.path.join(self.dir, "none")}, clear=False)
        self.env.start()
        for name in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
            os.environ.pop(name, None)
        U._REQUEST.set(None)

    def tearDown(self):
        self.p.stop()
        self.env.stop()

    def test_save_status_resolve_remove(self):
        self.assertEqual(U.hf_token_status(None), {"has_token": False, "source": None, "hint": None})
        U.save_hf_token(None, "hf_abcdefghijklmnop1234")
        path = os.path.join(self.dir, U.HF_TOKEN_FILE)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        st = U.hf_token_status(None)
        self.assertEqual((st["has_token"], st["source"], st["hint"]), (True, "stored", "••••1234"))
        self.assertNotIn("abcdefgh", str(st))
        self.assertEqual(U.resolve_hf_token({"hf_token": "hf_payload_token"}), "hf_abcdefghijklmnop1234")
        U.save_hf_token(None, None)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(U.resolve_hf_token({"hf_token": "hf_payload_token"}), "hf_payload_token")

    def test_env_and_bad_tokens(self):
        os.environ["HF_TOKEN"] = "hf_envtoken9999"
        self.assertEqual(U.hf_token_status(None)["source"], "env")
        with self.assertRaises(ValueError):
            U.save_hf_token(None, "has spaces in it")
        with self.assertRaises(ValueError):
            U.save_hf_token(None, "")


class Migration(unittest.TestCase):
    """The 1.x secrets move server-side: the shell posts Civicomfy.ApiKey to auth/migrate (B) and Civicomfy.HfToken
    to hf/token, then clears both ComfyUI settings. The server side of the HF half is checked here."""

    def test_hf_migration_route_stores_and_hides(self):
        d = tempfile.mkdtemp(dir=TMP)
        with mock.patch.object(K, "credentials_dir", return_value=d):
            from civicomfy.server.routes import HuggingFace as H

            class Req:
                remote = "127.0.0.1"
                headers = {}

                async def json(self):
                    return {"token": "hf_migrated_token_5678"}
            resp = asyncio.run(H.route_hf_token_save(Req()))
            self.assertEqual(resp.status, 200)
            self.assertIn(b"5678", resp.body)
            self.assertNotIn(b"migrated", resp.body)
            self.assertEqual(U.stored_hf_token(None), "hf_migrated_token_5678")


if __name__ == "__main__":
    unittest.main()
