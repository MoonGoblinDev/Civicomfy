"""Civicomfy 2.0 key store, capability checks and spending guard (api/civitai_key.py, server/routes/Auth.py).

Network-free: Civitai is a fake session. Run with a Python that can import ComfyUI:

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest discover -s tests -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import io
import json
import logging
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
if "civicomfy" not in sys.modules:  # first test module to load sets up ComfyUI + the package
    _TMP0 = tempfile.mkdtemp(prefix="civicomfy_test_")
    _BASE0 = os.path.join(_TMP0, "ComfyUI")
    for d in ("user", "input", "output", "temp", "models/checkpoints", "models/loras"):
        os.makedirs(os.path.join(_BASE0, d), exist_ok=True)
    sys.path.insert(0, COMFY)
    import comfy.options  # noqa: E402

    comfy.options.enable_args_parsing()
    sys.argv = ["test", "--base-directory", _BASE0]
    import folder_paths  # noqa: E402,F401
    from aiohttp import web  # noqa: E402

    _srv = types.ModuleType("server")
    _srv.PromptServer = type("PromptServer", (), {"instance": types.SimpleNamespace(routes=web.RouteTableDef())})
    sys.modules.setdefault("server", _srv)
    _pkg = types.ModuleType("civicomfy")
    _pkg.__path__ = [REPO]
    sys.modules["civicomfy"] = _pkg

import folder_paths  # noqa: E402
import server as comfy_server  # noqa: E402

from civicomfy.api import civitai_key as K  # noqa: E402

KEY = "0123456789abcdef0123456789abcdef"
FULL = 33554431


# --------------------------------------------------------------------------------------------------------------
# fakes
# --------------------------------------------------------------------------------------------------------------
class FakeResponse:
    def __init__(self, status=200, body=None, text=None):
        self.status_code = status
        self._body = body
        self.text = text if text is not None else (json.dumps(body) if body is not None else "")
        self.content = self.text.encode()

    @property
    def ok(self):
        return 200 <= self.status_code < 400

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeSession:
    """Routes by (METHOD, url substring). Records every call (with headers) so tests can check the key's path."""

    def __init__(self, me=None, me_status=200, favorites=200, whatif=200, favorites_text=None):
        self.calls = []
        self.me = me if me is not None else {"username": "tester", "tier": "gold", "isMember": True,
                                             "tokenScope": FULL, "buzzLimit": None, "email": "x@example.com"}
        self.me_status = me_status
        self.favorites = favorites
        self.favorites_text = favorites_text
        self.whatif = whatif

    def _answer(self, method, url, **kw):
        self.calls.append((method, url, kw.get("headers") or {}, kw.get("params")))
        if url.endswith("/api/v1/me"):
            return FakeResponse(self.me_status, self.me if self.me_status == 200 else {"error": "Unauthorized"})
        if "/api/v1/models" in url:
            if self.favorites == 200:
                return FakeResponse(200, {"items": [], "metadata": {}})
            return FakeResponse(self.favorites, None,
                                self.favorites_text or '{"error":"Your API key does not have the required scope"}')
        if "orchestration" in url:
            return FakeResponse(self.whatif, {"steps": []} if self.whatif == 200 else None, "forbidden")
        if "/api/v1/creators" in url:
            return FakeResponse(200, {"items": [{"username": "tester", "image": "https://image.civitai.com/a.jpg"}]})
        return FakeResponse(404, None, "not found")

    def get(self, url, **kw):
        return self._answer("GET", url, **kw)

    def post(self, url, **kw):
        return self._answer("POST", url, **kw)

    def request(self, method, url, **kw):
        return self._answer(method, url, **kw)


def _req(remote="127.0.0.1", headers=None):
    return types.SimpleNamespace(remote=remote, headers=headers or {})


class KeyTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="civicomfy_key_")
        self.users_root = os.path.join(self.tmp, "user")
        p1 = mock.patch.object(folder_paths, "get_public_user_directory",
                               side_effect=lambda u: os.path.join(self.users_root, u) if u else None)
        p2 = mock.patch.object(K, "SPENDING_FILE", os.path.join(self.tmp, "spending.json"))
        self.session = FakeSession()
        p3 = mock.patch.object(K, "_session", side_effect=lambda: self.session)
        p4 = mock.patch.dict(os.environ, {}, clear=False)
        # Each test: its own keys folder (<data folder>/keys) and no other earlier locations than the public one.
        self.keys_root = os.path.join(self.users_root, "__civicomfy", "keys")
        p5 = mock.patch.object(K, "_keys_root", return_value=self.keys_root)
        p6 = mock.patch.object(K, "_legacy_dirs", side_effect=lambda u: [os.path.join(self.users_root, u, "civicomfy")])
        K._moved.clear()
        for p in (p1, p2, p3, p4, p5, p6):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("CIVITAI_API_KEY", None)
        K._env_checks.clear()


# --------------------------------------------------------------------------------------------------------------
# store
# --------------------------------------------------------------------------------------------------------------
class SecretsNotServed(KeyTestBase):
    """ComfyUI's /api/userdata serves user/<user>/ to any browser: the key and the HF token must live in the System
    User folder user/__civicomfy/<user>/, which ComfyUI never serves."""

    def test_key_lives_in_the_private_folder(self):
        K.save_key(None, KEY)
        path = K.credentials_path(None)
        self.assertEqual(path, os.path.join(self.keys_root, "default", "credentials.json"))
        self.assertFalse(os.path.exists(os.path.join(self.users_root, "default", "civicomfy", "credentials.json")))

    def test_old_files_move_out_of_the_served_folder(self):
        old = os.path.join(self.users_root, "default", "civicomfy")
        os.makedirs(old)
        with open(os.path.join(old, "credentials.json"), "w") as fh:
            json.dump({"key": KEY}, fh)
        with open(os.path.join(old, "hf_token.json"), "w") as fh:
            json.dump({"token": "hf_abcdefghijklmnop"}, fh)
        d = K.credentials_dir(None)
        self.assertEqual(K._read_json(os.path.join(d, "credentials.json")).get("key"), KEY)
        self.assertEqual(K._read_json(os.path.join(d, "hf_token.json")).get("token"), "hf_abcdefghijklmnop")
        self.assertFalse(os.path.exists(old))  # the served copies are gone
        self.assertEqual(oct(os.stat(os.path.join(d, "credentials.json")).st_mode & 0o777), "0o600")

    def test_no_folder_for_odd_users(self):
        with mock.patch.object(K, "_user_id", return_value="__system"):
            self.assertIsNone(K.credentials_dir(None))


class StoreTests(KeyTestBase):
    def test_save_writes_owner_only_file_in_user_dir(self):
        st = K.save_key(None, "  " + KEY + "\n")
        path = os.path.join(self.users_root, "__civicomfy", "keys", "default", "credentials.json")
        self.assertTrue(os.path.isfile(path))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode) & 0o077, 0)
        with open(path) as fh:
            self.assertEqual(json.load(fh)["key"], KEY)
        self.assertEqual(os.listdir(os.path.dirname(path)), ["credentials.json"])  # no temp files left
        self.assertEqual(st["key_hint"], "••••" + KEY[-4:])
        self.assertEqual(st["source"], "stored")
        self.assertNotIn(KEY, json.dumps(st))
        self.assertNotIn("email", json.dumps(st))
        self.assertEqual(K.get_civitai_key(None), KEY)

    def test_key_only_goes_to_civitai_as_bearer(self):
        K.save_key(None, KEY)
        for method, url, headers, params in self.session.calls:
            self.assertNotIn(KEY, url)
            self.assertNotIn(KEY, json.dumps(params or {}))
            if headers.get("Authorization"):
                self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
                self.assertRegex(url, r"^https://(civitai\.com|orchestration\.civitai\.com)/")

    def test_invalid_key_is_not_stored(self):
        self.session.me_status = 401
        with self.assertRaises(K.InvalidKey) as cm:
            K.save_key(None, KEY)
        self.assertEqual(cm.exception.code, "invalid_key")
        self.assertIsNone(K.get_civitai_key(None))
        self.assertFalse(os.path.exists(os.path.join(self.users_root, "default", "civicomfy", "credentials.json")))

    def test_malformed_key_rejected_without_network(self):
        for bad in ("", "   ", "short", "has space inside the key value 123", "x" * 600, None, 42):
            with self.assertRaises(K.InvalidKey):
                K.save_key(None, bad)
        self.assertEqual(self.session.calls, [])

    def test_network_failure_keeps_old_key(self):
        K.save_key(None, KEY)
        self.session.me_status = 503
        with self.assertRaises(K.KeyCheckUnavailable):
            K.save_key(None, "f" * 32)
        self.assertEqual(K.get_civitai_key(None), KEY)

    def test_replace_and_remove(self):
        K.save_key(None, KEY)
        K.save_key(None, "f" * 32)
        self.assertEqual(K.get_civitai_key(None), "f" * 32)
        st = K.remove_key(None)
        self.assertFalse(st["has_key"])
        self.assertIsNone(K.get_civitai_key(None))

    def test_env_fallback_and_stored_wins(self):
        os.environ["CIVITAI_API_KEY"] = "e" * 32
        self.assertEqual(K.get_civitai_key(None), "e" * 32)
        st = K.get_status(None)
        self.assertEqual(st["source"], "env")
        self.assertEqual(st["key_hint"], "••••eeee")
        K.save_key(None, KEY)
        self.assertEqual(K.get_civitai_key(None), KEY)
        K.remove_key(None)
        self.assertEqual(K.get_civitai_key(None), "e" * 32)

    def test_status_cached_after_first_check(self):
        K.save_key(None, KEY)
        n = len(self.session.calls)
        K.get_status(None)
        K.get_status(None)
        self.assertEqual(len(self.session.calls), n)
        K.get_status(None, refresh=True)
        self.assertGreater(len(self.session.calls), n)

    def test_multi_user_keys_are_separate(self):
        manager = types.SimpleNamespace(get_request_user_id=lambda r: r.headers.get("comfy-user", "default"))
        with mock.patch.object(comfy_server.PromptServer, "instance",
                               types.SimpleNamespace(user_manager=manager, routes=None)):
            K.save_key(_req(headers={"comfy-user": "alice"}), KEY)
            self.assertEqual(K.get_civitai_key(_req(headers={"comfy-user": "alice"})), KEY)
            self.assertIsNone(K.get_civitai_key(_req(headers={"comfy-user": "bob"})))

    def test_unknown_user_has_no_stored_key(self):
        def unknown(r):
            raise KeyError("Unknown user")
        manager = types.SimpleNamespace(get_request_user_id=unknown)
        with mock.patch.object(comfy_server.PromptServer, "instance",
                               types.SimpleNamespace(user_manager=manager, routes=None)):
            self.assertIsNone(K.credentials_path(_req()))
            self.assertIsNone(K.get_civitai_key(_req()))

    def test_atomic_write_keeps_old_file_on_failure(self):
        path = os.path.join(self.tmp, "x", "data.json")
        K.atomic_write_json(path, {"a": 1})
        with self.assertRaises(TypeError):
            K.atomic_write_json(path, {"a": object()})
        with open(path) as fh:
            self.assertEqual(json.load(fh), {"a": 1})
        self.assertEqual(os.listdir(os.path.dirname(path)), ["data.json"])

    def test_key_never_logged(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        logger = logging.getLogger("civicomfy")
        old = logger.level
        logger.setLevel(logging.DEBUG)
        logger.addHandler(handler)
        try:
            K.save_key(None, KEY)
            K.get_status(None, refresh=True)
            self.session.me_status = 401
            try:
                K.save_key(None, "f" * 32)
            except K.InvalidKey:
                pass
            K.remove_key(None)
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old)
        self.assertNotIn(KEY, stream.getvalue())
        self.assertNotIn("f" * 32, stream.getvalue())


# --------------------------------------------------------------------------------------------------------------
# capabilities
# --------------------------------------------------------------------------------------------------------------
class CapabilityTests(KeyTestBase):
    def test_full_key(self):
        caps = K.save_key(None, KEY)["capabilities"]
        for c in K.CAPABILITIES:
            self.assertEqual(caps[c], "allowed", c)

    def test_limited_key_from_scope_bits(self):
        # Read-only-ish: profile + models + buzz, nothing else.
        self.session.me["tokenScope"] = 1 | 4 | 65536
        self.session.favorites = 403
        self.session.whatif = 403
        caps = K.save_key(None, KEY)["capabilities"]
        self.assertEqual(caps["profile"], "allowed")
        self.assertEqual(caps["download"], "allowed")
        self.assertEqual(caps["buzz"], "allowed")
        for c in ("bookmarks", "vault", "generate", "post"):
            self.assertEqual(caps[c], "denied", c)

    def test_ai_services_preset(self):
        self.session.me["tokenScope"] = 114689  # UserRead | AIServicesRead | AIServicesWrite | BuzzRead
        self.session.favorites = 403
        caps = K.save_key(None, KEY)["capabilities"]
        self.assertEqual(caps["generate"], "allowed")
        self.assertEqual(caps["download"], "denied")
        self.assertEqual(caps["bookmarks"], "denied")

    def test_probe_beats_scope_bits(self):
        self.session.whatif = 403  # e.g. orchestration refuses this account although the bit is set
        caps = K.save_key(None, KEY)["capabilities"]
        self.assertEqual(caps["generate"], "denied")

    def test_without_token_scope_probes_decide_and_post_is_unknown(self):
        del self.session.me["tokenScope"]
        self.session.favorites = 403
        caps = K.save_key(None, KEY)["capabilities"]
        self.assertEqual(caps["bookmarks"], "denied")
        self.assertEqual(caps["generate"], "allowed")
        self.assertEqual(caps["post"], "unknown")
        self.assertEqual(caps["profile"], "allowed")

    def test_probe_network_error_keeps_scope_answer(self):
        def boom(*a, **k):
            import requests
            raise requests.ConnectionError("down")
        self.session.post = boom
        caps = K.save_key(None, KEY)["capabilities"]
        self.assertEqual(caps["generate"], "allowed")

    def test_learn_from_required_scope_403(self):
        K.save_key(None, KEY)
        self.assertTrue(K.note_response(None, "post", 403, '{"error":"Your API key does not have the required scope"}'))
        self.assertEqual(K.capability(None, "post"), "denied")
        self.assertEqual(K.get_status(None)["capabilities"]["post"], "denied")
        self.assertFalse(K.note_response(None, "post", 200))
        self.assertEqual(K.capability(None, "post"), "allowed")
        self.assertFalse(K.note_response(None, "download", 403, "Early Access"))  # not a scope refusal
        self.assertEqual(K.capability(None, "download"), "allowed")

    def test_learning_works_for_env_key(self):
        os.environ["CIVITAI_API_KEY"] = KEY
        K.get_status(None)
        K.note_response(None, "vault", 403, "required scope")
        self.assertEqual(K.get_status(None)["capabilities"]["vault"], "denied")

    def test_generate_probe_is_a_tagged_free_imagegen_whatif(self):
        sent = []
        real_post = self.session.post

        def post(url, **kw):
            sent.append((url, kw))
            return real_post(url, **kw)

        self.session.post = post
        K.save_key(None, KEY)
        probes = [(u, kw) for u, kw in sent if "orchestration.civitai.com" in u]
        self.assertEqual(len(probes), 1)
        url, kw = probes[0]
        self.assertEqual(kw["params"], {"whatif": "true"})
        body = kw["json"]
        self.assertEqual(body["tags"], ["civicomfy", "civicomfy-keycheck"])
        self.assertEqual([s["$type"] for s in body["steps"]], ["imageGen"])

    def test_scope_fix_names_the_scope(self):
        self.assertIn("Media: Write", K.scope_fix("post"))
        self.assertIn("Replace key", K.scope_fix("post"))


# --------------------------------------------------------------------------------------------------------------
# migration
# --------------------------------------------------------------------------------------------------------------
class MigrationTests(KeyTestBase):
    def test_migrate_once_then_noop(self):
        st = K.migrate_key(None, KEY)
        self.assertTrue(st["has_key"])
        n = len(self.session.calls)
        st2 = K.migrate_key(None, KEY)
        self.assertEqual(st2["key_hint"], st["key_hint"])
        self.assertEqual(len(self.session.calls), n)  # no second check

    def test_stored_key_wins_over_1x_value(self):
        K.save_key(None, KEY)
        K.migrate_key(None, "f" * 32)
        self.assertEqual(K.get_civitai_key(None), KEY)

    def test_empty_or_invalid_value_changes_nothing(self):
        for v in ("", None, "  ", "nope"):
            st = K.migrate_key(None, v)
            self.assertFalse(st["has_key"])
        self.session.me_status = 401
        self.assertFalse(K.migrate_key(None, KEY)["has_key"])

    def test_offline_migration_keeps_the_key(self):
        self.session.me_status = 502
        st = K.migrate_key(None, KEY)
        self.assertTrue(st["has_key"])
        self.assertEqual(K.get_civitai_key(None), KEY)
        self.assertTrue(st["check_error"])


# --------------------------------------------------------------------------------------------------------------
# spending guard
# --------------------------------------------------------------------------------------------------------------
class SpendingTests(KeyTestBase):
    def setUp(self):
        super().setUp()
        K.save_key(None, KEY)

    def test_defaults(self):
        s = K.get_spending()
        self.assertEqual((s["confirm_over"], s["daily_cap"], s["spent_today"]), (50, 500, 0))
        self.assertNotIn("allow_remote", s)

    def test_under_threshold_passes(self):
        K.check_spend(_req(), 10)

    def test_over_threshold_needs_confirm(self):
        with self.assertRaises(K.SpendRefused) as cm:
            K.check_spend(_req(), 51)
        self.assertEqual(cm.exception.reason, "over_threshold")
        self.assertTrue(cm.exception.needs_confirm)
        K.check_spend(_req(), 51, confirm=True)

    def test_daily_cap_counts_our_spend(self):
        K.record_spend(_req(), 300)
        K.record_spend(_req(), 150.5)
        self.assertEqual(K.get_spending()["spent_today"], 450.5)
        K.check_spend(_req(), 49)
        with self.assertRaises(K.SpendRefused) as cm:
            K.check_spend(_req(), 50, confirm=True)  # 450.5 + 50 > 500
        self.assertEqual(cm.exception.reason, "daily_cap")
        self.assertFalse(cm.exception.needs_confirm)
        self.assertIn("49.5", cm.exception.message)

    def test_cap_checked_before_threshold(self):
        K.record_spend(_req(), 480)
        with self.assertRaises(K.SpendRefused) as cm:
            K.check_spend(_req(), 60)
        self.assertEqual(cm.exception.reason, "daily_cap")

    def test_new_day_resets(self):
        K.record_spend(_req(), 499)
        with mock.patch.object(K, "_today", return_value="2999-01-01"):
            self.assertEqual(K.get_spending()["spent_today"], 0)
            K.check_spend(_req(), 40)
            K.record_spend(_req(), 5)
        self.assertEqual(K.get_spending()["spent_today"], 0)  # today has moved on, from the test's view

    def test_no_limits(self):
        K.set_spending({"confirm_over": None, "daily_cap": ""})
        K.record_spend(_req(), 10_000)
        K.check_spend(_req(), 5_000)

    def test_zero_cap_blocks_everything(self):
        K.set_spending({"daily_cap": 0})
        with self.assertRaises(K.SpendRefused):
            K.check_spend(_req(), 1)

    def test_set_spending_validates_and_persists(self):
        s = K.set_spending({"confirm_over": "75", "daily_cap": 1000, "allow_remote": True})  # an old beta field: ignored
        self.assertEqual((s["confirm_over"], s["daily_cap"]), (75, 1000))
        with open(K.SPENDING_FILE) as fh:
            self.assertEqual(json.load(fh)["daily_cap"], 1000)
        for bad in (-1, "abc", True, float("nan")):
            with self.assertRaises(ValueError):
                K.set_spending({"daily_cap": bad})

    def test_any_computer_may_spend_and_post(self):
        """A cloud pod is used through its web link: other computers are the owner. The key's own permissions on
        Civitai and these limits decide what's spent, not where the browser is."""
        for where in (_req("192.168.1.20"), _req("10.0.0.5"), _req("127.0.0.1", {"X-Forwarded-For": "203.0.113.9"})):
            K.check_spend(where, 1)
            K.require_writes_allowed(where)
        self.assertFalse(hasattr(K, "require_settings_change_allowed"))

    def test_no_key(self):
        K.remove_key(None)
        with self.assertRaises(K.SpendRefused) as cm:
            K.check_spend(_req(), 1)
        self.assertEqual(cm.exception.reason, "no_key")
        with self.assertRaises(K.SpendRefused) as cm:
            K.require_writes_allowed(_req())
        self.assertEqual(cm.exception.reason, "no_key")

    def test_refusal_to_dict(self):
        try:
            K.check_spend(_req(), 80)
        except K.SpendRefused as e:
            d = e.to_dict()
        self.assertEqual(d["code"], "over_threshold")
        self.assertTrue(d["needs_confirm"])
        self.assertIn("message", d)


# --------------------------------------------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------------------------------------------
class RouteTests(KeyTestBase, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from aiohttp import web
        from aiohttp.test_utils import TestClient, TestServer

        import civicomfy.server.routes.Auth  # noqa: F401  (registers on the stub route table)

        app = web.Application()
        routes = [r for r in comfy_server.PromptServer.instance.routes
                  if getattr(r, "path", "").startswith(("/civicomfy/auth", "/civicomfy/settings", "/civicomfy/account"))]
        app.add_routes(routes)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def test_key_lifecycle_never_returns_key(self):
        r = await self.client.get("/civicomfy/auth/status")
        self.assertFalse((await r.json())["has_key"])
        r = await self.client.post("/civicomfy/auth/key", json={"key": KEY})
        body = await r.text()
        self.assertEqual(r.status, 200, body)
        self.assertNotIn(KEY, body)
        self.assertEqual((json.loads(body))["key_hint"], "••••" + KEY[-4:])
        r = await self.client.get("/civicomfy/auth/status")
        self.assertNotIn(KEY, await r.text())
        r = await self.client.delete("/civicomfy/auth/key")
        self.assertFalse((await r.json())["has_key"])

    async def test_bad_key_400(self):
        self.session.me_status = 401
        r = await self.client.post("/civicomfy/auth/key", json={"key": KEY})
        self.assertEqual(r.status, 400)
        self.assertEqual((await r.json())["code"], "invalid_key")

    async def test_migrate_idempotent(self):
        for _ in range(2):
            r = await self.client.post("/civicomfy/auth/migrate", json={"key": KEY})
            self.assertEqual(r.status, 200)
            self.assertTrue((await r.json())["has_key"])
        r = await self.client.post("/civicomfy/auth/migrate", json={"key": ""})
        self.assertTrue((await r.json())["has_key"])

    async def test_spending_routes(self):
        r = await self.client.post("/civicomfy/settings/spending", json={"confirm_over": 20, "daily_cap": 100})
        self.assertEqual(r.status, 200)
        self.assertEqual((await r.json())["daily_cap"], 100)
        r = await self.client.post("/civicomfy/settings/spending", json={"daily_cap": "lots"})
        self.assertEqual(r.status, 400)
        r = await self.client.get("/civicomfy/settings/spending")
        self.assertEqual((await r.json())["confirm_over"], 20)

    async def test_key_and_limits_from_another_computer(self):
        """Through a proxy (RunPod's link) the key and the limits can be set like on the computer itself."""
        r = await self.client.post("/civicomfy/settings/spending", json={"daily_cap": 77},
                                   headers={"X-Forwarded-For": "203.0.113.9"})
        self.assertEqual(r.status, 200)
        self.assertEqual(K.get_spending()["daily_cap"], 77)
        r = await self.client.get("/civicomfy/auth/status", headers={"X-Forwarded-For": "203.0.113.9"})
        body = await r.json()
        self.assertNotIn("can_change", body)
        self.assertNotIn("key", body)

    async def test_buzz_hidden_without_key(self):
        r = await self.client.get("/civicomfy/account/buzz")
        self.assertEqual(await r.json(), {"available": False})


if __name__ == "__main__":
    unittest.main()
