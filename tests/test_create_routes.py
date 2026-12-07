"""/civicomfy/create/* routes (server/routes/Create.py) through aiohttp's test client.

Needs ComfyUI's folder_paths (COMFYUI_PATH), like the other route tests. No network: the resolver gets a fake
environment, the local runner's background task is stubbed and the Civitai runner is a fake.
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import asyncio
import json
import os
import sys
import tempfile
import types
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY = os.environ.get("COMFYUI_PATH", "")
if not COMFY or not os.path.isfile(os.path.join(COMFY, "folder_paths.py")):
    raise unittest.SkipTest("Set COMFYUI_PATH to a ComfyUI checkout to run these tests")


def setUpModule():
    global C, F, J, L, R, folder_paths, web, TestClient, TestServer, FakeEnv, SpendRefused
    sys.dont_write_bytecode = True
    if "folder_paths" not in sys.modules:
        tmp = tempfile.mkdtemp(prefix="civicomfy_c_")
        for d in ("custom_nodes", "user", "input", "output", "temp", "models/checkpoints", "models/loras"):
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
    from civicomfy.server.routes import Create as C
    from civicomfy.create import form as F, jobs as J, local_runner as L, resolve as R
    from civicomfy.api.civitai_key import SpendRefused
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from test_create_resolve import FakeEnv, V  # noqa: F401
    globals()["V"] = V


class Routes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="civicomfy_routes_")
        J._reset_for_tests(os.path.join(self.tmp, "jobs.json"))
        J.set_emitter(lambda *_: None)
        self._env = R.Env
        R.Env = lambda request=None: FakeEnv(versions=V)
        self._run = L._run

        async def no_run(jid, res, request):
            return None

        L._run = no_run
        self.remote = types.SimpleNamespace()
        self._remote = C._remote
        C._remote = lambda: self.remote

    def tearDown(self):
        R.Env = self._env
        L._run = self._run
        C._remote = self._remote
        J.set_emitter(None)
        J._reset_for_tests(None)

    def call(self, method, path, body=None):
        async def go():
            app = web.Application()
            app.add_routes(sys.modules["server"].PromptServer.instance.routes)
            async with TestClient(TestServer(app)) as client:
                r = await client.request(method, path, json=body)
                return r.status, await r.json()
        return asyncio.run(go())

    def form(self, **kw):
        f = F.default_form("sd1")
        f.update({"prompt": "a cat"})
        f.update(kw)
        return f

    def test_schema(self):
        status, data = self.call("GET", "/civicomfy/create/schema")
        self.assertEqual(status, 200)
        self.assertIn("ecosystems", data)

    def test_resolve(self):
        status, data = self.call("POST", "/civicomfy/create/resolve", {"form": self.form(), "target": "local"})
        self.assertEqual(status, 200)
        self.assertTrue(data["can_run"]["local"])
        self.assertNotIn("plan", data)
        self.assertEqual(data["files"][0]["state"], "download")
        status, _ = self.call("POST", "/civicomfy/create/resolve", {"nope": 1})
        self.assertEqual(status, 400)

    def test_run_local_and_cancel_delete(self):
        status, data = self.call("POST", "/civicomfy/create/run", {"form": self.form(), "target": "local"})
        self.assertEqual(status, 200)
        job = data["job"]
        self.assertEqual(job["target"], "local")
        self.assertIsInstance(job["form"]["seed"], int)  # a random seed is fixed into the job
        status, data = self.call("GET", "/civicomfy/create/jobs")
        self.assertEqual([j["id"] for j in data["jobs"]], [job["id"]])
        status, data = self.call("DELETE", f"/civicomfy/create/jobs/{job['id']}")
        self.assertEqual(status, 409)  # still running
        status, data = self.call("POST", f"/civicomfy/create/jobs/{job['id']}/cancel")
        self.assertEqual(data["job"]["state"], "cancelled")
        status, data = self.call("DELETE", f"/civicomfy/create/jobs/{job['id']}")
        self.assertEqual((status, data["deleted"]), (200, True))
        status, _ = self.call("GET", f"/civicomfy/create/jobs/{job['id']}")
        self.assertEqual(status, 404)

    def test_run_local_refused(self):
        f = F.default_form("gpt_image")
        f["prompt"] = "x"
        status, data = self.call("POST", "/civicomfy/create/run", {"form": f, "target": "local"})
        self.assertEqual(status, 409)
        self.assertEqual(data["code"], "not_local")
        self.assertEqual(data["switch_to"], "civitai")

    def test_run_civitai_spend_refused(self):
        async def submit(form, request, job, confirm=False):
            raise SpendRefused("over_threshold", "This run costs 60 Buzz, above your 50 Buzz limit.", needs_confirm=True)
        self.remote.submit = submit
        status, data = self.call("POST", "/civicomfy/create/run", {"form": self.form(), "target": "civitai"})
        self.assertEqual(status, 409)
        self.assertEqual((data["code"], data["needs_confirm"]), ("over_threshold", True))
        self.assertEqual(J.list_jobs(), [])

    def test_run_civitai_submits(self):
        seen = {}

        async def submit(form, request, job, confirm=False):
            seen["confirm"] = confirm
            J.update_job(job.id, remote_id="wf_123", state="generating")
            await asyncio.sleep(0)
        self.remote.submit = submit
        status, data = self.call("POST", "/civicomfy/create/run", {"form": self.form(), "target": "civitai",
                                                                    "confirm": True})
        self.assertEqual(status, 200)
        self.assertEqual((data["job"]["remote_id"], seen["confirm"]), ("wf_123", True))

    def test_estimate_passthrough(self):
        async def estimate(form, request):
            return {"buzz": 13, "accounts": [{"account": "blue", "amount": 13}], "insufficient": False}
        self.remote.estimate = estimate
        status, data = self.call("POST", "/civicomfy/create/estimate", {"form": self.form()})
        self.assertEqual((status, data["buzz"]), (200, 13))

    def test_graph(self):
        status, data = self.call("POST", "/civicomfy/create/graph", {"form": self.form(seed=5)})
        self.assertEqual(status, 200)
        classes = {n["class_type"] for n in data["prompt"].values()}
        self.assertIn("KSampler", classes)
        self.assertEqual(len(data["workflow"]["nodes"]), len(data["prompt"]))
        self.assertEqual(data["files"][0]["filename"], "DreamShaper8_pruned.safetensors")

    # --- outputs -------------------------------------------------------------------------------
    def raw(self, path):
        async def go():
            app = web.Application()
            app.add_routes(sys.modules["server"].PromptServer.instance.routes)
            async with TestClient(TestServer(app)) as client:
                r = await client.get(path)
                return r.status, await r.read(), r.headers.get("Content-Type")
        return asyncio.run(go())

    def png_bytes(self, color="red"):
        import io
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (4, 4), color).save(buf, "PNG")
        return buf.getvalue()

    def test_output_local_file(self):
        out = folder_paths.get_output_directory()
        os.makedirs(os.path.join(out, "Civicomfy"), exist_ok=True)
        with open(os.path.join(out, "Civicomfy", "o_00001_.png"), "wb") as fh:
            fh.write(self.png_bytes())
        job = J.create_job("local", {})
        J.update_job(job.id, state="done", outputs=[{"kind": "image", "filename": "o_00001_.png", "subfolder": "Civicomfy",
                                                    "type": "output"}])
        status, body, ctype = self.raw(f"/civicomfy/create/jobs/{job.id}/outputs/0")
        self.assertEqual((status, ctype), (200, "image/png"))
        status, _, _ = self.raw(f"/civicomfy/create/jobs/{job.id}/outputs/5")
        self.assertEqual(status, 404)

    def test_output_civitai_blob_refreshes_expired_url(self):
        from civicomfy.api import orchestration as orch
        calls = []

        class FakeOrch:
            def __init__(self, key):
                pass

            def download_blob(self, url):
                calls.append(url)
                if "expired" in url:
                    raise orch.OrchestrationError("blob_unavailable", "gone", None, 403)
                return png

            def get_blob_info(self, blob_id):
                return {"url": "https://blobs.example/fresh"}

            def get(self, wid):
                return {}

        png = self.png_bytes("blue")
        saved_orch, saved_key = orch.Orchestration, None
        orch.Orchestration = FakeOrch
        import civicomfy.api.civitai_key as ck
        saved_key = ck.get_civitai_key
        ck.get_civitai_key = lambda request=None: "k"
        try:
            job = J.create_job("civitai", {})
            blob = f"blob{job.id}.png"
            J.update_job(job.id, state="done", remote_id="wf_1", outputs=[{"kind": "image", "filename": blob, "type": "civitai",
                                                                         "blob_id": blob, "url": "https://blobs.example/expired"}])
            status, body, ctype = self.raw(f"/civicomfy/create/jobs/{job.id}/outputs/0")
            self.assertEqual((status, ctype, body), (200, "image/png", png))
            self.assertEqual(calls, ["https://blobs.example/expired", "https://blobs.example/fresh"])
            self.assertEqual(J.get_job(job.id).outputs[0]["url"], "https://blobs.example/fresh")
            status, _, _ = self.raw(f"/civicomfy/create/jobs/{job.id}/outputs/0")   # served from the cache
            self.assertEqual((status, len(calls)), (200, 2))
        finally:
            orch.Orchestration = saved_orch
            ck.get_civitai_key = saved_key

    def test_output_bad_blob_name_rejected(self):
        job = J.create_job("civitai", {})
        J.update_job(job.id, state="done", outputs=[{"kind": "image", "filename": "../../etc/passwd", "type": "civitai",
                                                    "blob_id": "../../etc/passwd", "url": "https://x"}])
        status, _, _ = self.raw(f"/civicomfy/create/jobs/{job.id}/outputs/0")
        self.assertEqual(status, 404)

    # --- start ---------------------------------------------------------------------------------
    def test_start_form(self):
        status, data = self.call("GET", "/civicomfy/create/start")
        self.assertEqual(status, 200)
        self.assertIn(data["form"]["ecosystem"], F.ECOSYSTEMS)

    # --- upscale -------------------------------------------------------------------------------
    def done_local_job(self):
        job = J.create_job("local", {"prompt": "a cat", "ecosystem": "sd1", "width": 512, "height": 512})
        J.update_job(job.id, state="done", outputs=[
            {"kind": "image", "filename": "a.png", "subfolder": "Civicomfy", "type": "output", "width": 512, "height": 512},
            {"kind": "image", "filename": "b.png", "subfolder": "Civicomfy", "type": "output", "width": 512, "height": 512}])
        return job

    def test_upscale_local(self):
        src = self.done_local_job()
        status, data = self.call("POST", "/civicomfy/create/upscale", {"job_id": src.id, "index": 1})
        self.assertEqual(status, 200)
        f = data["job"]["form"]
        self.assertEqual((data["job"]["target"], f["mode"], f["source_job"], f["images"][0]["filename"], f["width"]),
                         ("local", "upscale", src.id, "b.png", 2048))
        status, data = self.call("POST", "/civicomfy/create/upscale", {"job_id": src.id})
        self.assertEqual(len(data["job"]["form"]["images"]), 2)
        status, _ = self.call("POST", "/civicomfy/create/upscale", {"job_id": src.id, "index": 7})
        self.assertEqual(status, 400)

    def test_upscale_needs_finished_batch(self):
        job = J.create_job("local", {})
        status, data = self.call("POST", "/civicomfy/create/upscale", {"job_id": job.id})
        self.assertEqual((status, data["code"]), (409, "not_done"))

    def test_upscale_civitai_without_hook_suggests_here(self):
        src = self.done_local_job()
        status, data = self.call("POST", "/civicomfy/create/upscale", {"job_id": src.id, "target": "civitai"})
        self.assertEqual((status, data["code"], data["switch_to"]), (501, "not_ready", "local"))

    def test_upscale_civitai_spend_refused_and_ok(self):
        src = self.done_local_job()

        async def refuse(source, indexes, request, job, confirm=False):
            raise SpendRefused("over_threshold", "Costs more than your limit.", needs_confirm=True)
        self.remote.upscale = refuse
        before = len(J.list_jobs())
        status, data = self.call("POST", "/civicomfy/create/upscale", {"job_id": src.id, "target": "civitai"})
        self.assertEqual((status, data["needs_confirm"]), (409, True))
        self.assertEqual(len(J.list_jobs()), before)

        seen = {}

        async def ok(source, indexes, request, job, confirm=False):
            seen.update(indexes=indexes, confirm=confirm)
            J.update_job(job.id, remote_id="wf_up", state="generating")
        self.remote.upscale = ok
        status, data = self.call("POST", "/civicomfy/create/upscale", {"job_id": src.id, "target": "civitai", "confirm": True})
        self.assertEqual((status, data["job"]["remote_id"], seen), (200, "wf_up", {"indexes": [0, 1], "confirm": True}))

    def test_runner_collects_outputs_from_every_save_node(self):
        job = J.create_job("local", {"quantity": 2, "mode": "upscale"})
        J.update_job(job.id, state="generating")
        pid = "p-" + job.id
        L._prompt_to_job[pid] = job.id
        L._job_state[job.id] = {"prompt_id": pid, "classes": {"1": "UpscaleModelLoader", "3": "ImageUpscaleWithModel",
                                                              "4": "SaveImage", "7": "SaveImage"},
                                "output_node": "7", "output_nodes": ["4", "7"]}
        L._on_event("progress", {"prompt_id": pid, "node": "3", "value": 3, "max": 16})
        self.assertIn("tile 3 of 16", J.get_job(job.id).progress["label"])
        L._on_event("executed", {"prompt_id": pid, "node": "7", "output": {"images": [{"filename": "b.png", "subfolder": "", "type": "output"}]}})
        L._on_event("executed", {"prompt_id": pid, "node": "4", "output": {"images": [{"filename": "a.png", "subfolder": "", "type": "output"}]}})
        L._on_event("execution_success", {"prompt_id": pid})
        j = J.get_job(job.id)
        self.assertEqual((j.state, [o["filename"] for o in j.outputs]), ("done", ["a.png", "b.png"]))

    def test_save_png_and_webp(self):
        from PIL import Image
        from PIL.PngImagePlugin import PngInfo
        out = folder_paths.get_output_directory()
        os.makedirs(os.path.join(out, "Civicomfy"), exist_ok=True)
        meta = PngInfo()
        meta.add_text("prompt", json.dumps({"1": {"class_type": "KSampler"}}))
        meta.add_text("workflow", json.dumps({"nodes": []}))
        Image.new("RGB", (8, 8), "red").save(os.path.join(out, "Civicomfy", "create_00001_.png"), pnginfo=meta)
        job = J.create_job("local", {"output_format": "png"})
        J.update_job(job.id, state="done", outputs=[{"kind": "image", "filename": "create_00001_.png",
                                                    "subfolder": "Civicomfy", "type": "output"}])
        status, data = self.call("POST", f"/civicomfy/create/jobs/{job.id}/save", {"index": 0})
        self.assertEqual(status, 200)
        self.assertTrue(data["saved"][0]["existing"])  # a PNG already in output/ isn't copied again
        self.assertEqual(data["saved"][0]["filename"], "create_00001_.png")
        J.update_job(job.id, outputs=[{"kind": "image", "filename": "create_00001_.png", "subfolder": "Civicomfy",
                                       "type": "temp"}])
        tmpdir = os.path.join(folder_paths.get_temp_directory(), "Civicomfy")
        os.makedirs(tmpdir, exist_ok=True)
        import shutil
        shutil.copyfile(os.path.join(out, "Civicomfy", "create_00001_.png"), os.path.join(tmpdir, "create_00001_.png"))
        status, data = self.call("POST", f"/civicomfy/create/jobs/{job.id}/save", {"index": 0})
        saved = os.path.join(out, data["saved"][0]["subfolder"], data["saved"][0]["filename"])
        self.assertNotIn("existing", data["saved"][0])
        with Image.open(saved) as im:
            self.assertIn("workflow", im.info)
        status, data = self.call("POST", f"/civicomfy/create/jobs/{job.id}/save", {"format": "webp"})
        saved = os.path.join(out, data["saved"][0]["subfolder"], data["saved"][0]["filename"])
        self.assertTrue(saved.endswith(".webp"))
        with Image.open(saved) as im:
            self.assertTrue(str(im.getexif().get(0x0110, "")).startswith("prompt:"))
        status, _ = self.call("POST", f"/civicomfy/create/jobs/{job.id}/save", {"index": 9})
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
