"""Tests for create/remote_runner.py and the canvas analysis in server/routes/CreateRemote.py (session D).

Mocked orchestration (shapes from the M0 live tests), an in-memory job store, and a stub spending guard. Needs
ComfyUI importable (folder_paths, PIL):

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest tests.test_orchestration_runner -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import asyncio
import io
import json
import os
import sys
import tempfile
import time
import types
import unittest
from dataclasses import asdict, dataclass, field
from typing import Optional

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY = os.environ.get("COMFYUI_PATH", "")
if not COMFY or not os.path.isfile(os.path.join(COMFY, "folder_paths.py")):
    raise unittest.SkipTest("Set COMFYUI_PATH to a ComfyUI checkout to run these tests")


def setUpModule():
    """Set up ComfyUI here, not at import: test_helpers must get its own folder_paths base when it loads first."""
    global O, SpendRefused, R, CR, folder_paths
    sys.dont_write_bytecode = True
    if "folder_paths" not in sys.modules:
        _tmp = tempfile.mkdtemp(prefix="civicomfy_d_")
        for d in ("custom_nodes", "user", "input", "output", "temp", "models/checkpoints", "models/loras"):
            os.makedirs(os.path.join(_tmp, d), exist_ok=True)
        sys.path.insert(0, COMFY)
        import comfy.options  # noqa: E402
        comfy.options.enable_args_parsing()
        sys.argv = ["test", "--base-directory", _tmp]
    import folder_paths  # noqa: E402,F401
    from aiohttp import web  # noqa: E402

    if "server" not in sys.modules:
        _srv = types.ModuleType("server")
        _srv.PromptServer = type("PromptServer", (), {"instance": types.SimpleNamespace(routes=web.RouteTableDef())})
        sys.modules["server"] = _srv
    if "civicomfy" not in sys.modules:
        _pkg = types.ModuleType("civicomfy")
        _pkg.__path__ = [REPO]
        sys.modules["civicomfy"] = _pkg
    from civicomfy.api import orchestration as O  # noqa: E402
    from civicomfy.api.civitai_key import SpendRefused  # noqa: E402
    from civicomfy.create import remote_runner as R  # noqa: E402
    from civicomfy.server.routes import CreateRemote as CR  # noqa: E402



# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------
@dataclass
class Job:
    id: str
    target: str
    state: str
    form: dict
    created_at: float = 0.0
    updated_at: float = 0.0
    progress: dict = field(default_factory=dict)
    outputs: list = field(default_factory=list)
    cost: Optional[dict] = None
    error: Optional[dict] = None
    remote_id: Optional[str] = None

    def to_dict(self):
        return asdict(self)


class FakeJobs:
    def __init__(self):
        self.jobs = {}
        self.history = []

    def create_job(self, target, form):
        j = Job(id=f"j{len(self.jobs) + 1}", target=target, state="queued", form=form)
        self.jobs[j.id] = j
        return j

    def update_job(self, job_id, **fields):
        j = self.jobs[job_id]
        for k, v in fields.items():
            setattr(j, k, v)
        self.history.append((job_id, dict(fields)))
        return j

    def get_job(self, job_id):
        return self.jobs.get(job_id)

    def list_jobs(self, limit=50):
        return list(self.jobs.values())

    def delete_job(self, job_id):
        return self.jobs.pop(job_id, None) is not None


def wf(status, blobs=None, tx=None, step_type="imageGen", usage=None, jobs=None, trace=None, insufficient=False):
    out = {}
    key = "images" if step_type == "imageGen" else "blobs"
    if blobs is not None:
        out[key] = blobs
    if usage:
        out["usage"] = usage
    if trace:
        out["traceUrl"] = trace
    return {"id": "wf1", "status": status,
            "transactions": {"list": tx or [], "insufficientBuzz": insufficient},
            "steps": [{"$type": step_type, "status": status, "output": out, "jobs": jobs or []}]}


BLOB = {"id": "wf1-0.png", "available": True, "url": "https://o/wf1-0.png?sig=1", "width": 1024, "height": 1024}
PENDING = dict(BLOB, available=False)
TX10 = [{"type": "debit", "amount": 10, "accountType": "blue"}]


class FakeClient:
    def __init__(self, whatif=None, submit=None, gets=None, submit_error=None):
        self._whatif = whatif or wf("unassigned", [PENDING], TX10)
        self._submit = submit or wf("unassigned", [PENDING], TX10)
        self.gets = list(gets or [])
        self.submit_error = submit_error
        self.calls = []

    def whatif(self, body):
        self.calls.append(("whatif", body))
        return self._whatif

    def submit(self, body):
        self.calls.append(("submit", body))
        if self.submit_error:
            raise self.submit_error
        return self._submit

    def get(self, wid):
        self.calls.append(("get", wid))
        return self.gets.pop(0) if len(self.gets) > 1 else self.gets[0]

    def cancel(self, wid):
        self.calls.append(("cancel", wid))
        return {"status": "canceled"}

    def delete(self, wid):
        self.calls.append(("delete", wid))


async def no_sleep(_):
    return None


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.jobs = FakeJobs()
        self.spent = []
        self.checks = []
        self.client = FakeClient()
        self.follows = []
        self.patches = {
            "jobs_mod": self.jobs,
            "get_civitai_key": lambda request=None: "k" * 32,
            "check_spend": self._check,
            "record_spend": lambda request, buzz: self.spent.append(buzz),
            "_client": lambda request: self.client,
            "_start_follow": lambda job_id, request, recorded: self.follows.append((job_id, recorded)),
        }
        self.saved = {k: getattr(R, k) for k in self.patches}
        for k, v in self.patches.items():
            setattr(R, k, v)
        self.orig_orch_cls = O.Orchestration
        R.orch.Orchestration = lambda key, **kw: self.client
        self.refuse = None

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(R, k, v)
        R.orch.Orchestration = self.orig_orch_cls

    def _check(self, request, est, confirm=False):
        self.checks.append((est, confirm))
        if self.refuse:
            raise self.refuse

    def run_async(self, coro):
        return asyncio.run(coro)

    FORM = {"orchestration": {"steps": [{"$type": "imageGen", "input": {"prompt": "x", "outputFormat": "jpeg"}}],
                              "allowMatureContent": False}}

    def test_build_body_tags_png_metadata(self):
        body = R.build_body(self.FORM, "j9")
        self.assertEqual(body["steps"][0]["input"]["outputFormat"], "png")
        self.assertIn("civicomfy", body["tags"])
        self.assertIn("civicomfy-job-j9", body["tags"])
        self.assertEqual(body["metadata"]["civicomfy_job"], "j9")
        self.assertFalse(body["allowMatureContent"])

    def test_c_shape_converted(self):
        fake_form = types.ModuleType("civicomfy.create.form")
        fake_form.normalize = lambda f, t: (dict(f, normalized=t), [])
        fake_form.to_orchestration = lambda f: {
            "step": {"$type": "imageGen", "name": "civicomfy", "priority": "low", "input": {"prompt": f["prompt"]}},
            "workflow": {"tags": ["civicomfy"], "allowMatureContent": True, "currencies": ["yellow"]},
            "images": [], "unsupported": []}
        saved = sys.modules.get("civicomfy.create.form")
        sys.modules["civicomfy.create.form"] = fake_form
        import civicomfy.create as C
        had = getattr(C, "form", None)
        C.form = fake_form
        try:
            body = R.build_body({"prompt": "cat"}, "j1")
            self.assertEqual(body["steps"][0]["input"]["prompt"], "cat")
            self.assertEqual(body["currencies"], ["yellow"])
            self.assertTrue(body["allowMatureContent"])
            fake_form.to_orchestration = lambda f: {"step": {"$type": "imageGen", "input": {}}, "workflow": {},
                                                    "images": [], "unsupported": ["My LoRA has no Civitai reference."]}
            with self.assertRaises(R.RemoteFormError) as cm:
                R.build_body({"prompt": "cat"})
            self.assertIn("My LoRA", cm.exception.message)
            fake_form.to_orchestration = lambda f: (_ for _ in ()).throw(ValueError("Chroma can't run on Civitai."))
            with self.assertRaises(R.RemoteFormError):
                R.build_body({})
        finally:
            if saved is not None:
                sys.modules["civicomfy.create.form"] = saved
            else:
                sys.modules.pop("civicomfy.create.form", None)
            if had is not None:
                C.form = had

    def test_estimate(self):
        res = self.run_async(R.estimate(self.FORM, None))
        self.assertEqual(res["buzz"], 10)
        self.assertEqual(res["accounts"], [{"account": "blue", "amount": 10}])
        self.assertFalse(res["insufficient"])
        canvas = self.run_async(R.estimate({"mode": "canvas"}, None))
        self.assertEqual(canvas["per_second"], 1.0)
        self.assertIsNone(canvas["buzz"])

    def test_estimate_error_is_named(self):
        def boom(body):
            raise O.OrchestrationError("forbidden_scope", "not allowed", "fix")
        self.client.whatif = boom
        res = self.run_async(R.estimate(self.FORM, None))
        self.assertEqual(res["code"], "forbidden_scope")

    def test_submit_success_then_follow(self):
        job = self.jobs.create_job("civitai", self.FORM)
        self.run_async(R.submit(self.FORM, None, job))
        self.assertEqual([c[0] for c in self.client.calls], ["whatif", "submit"])
        self.assertEqual(self.checks, [(10, False)])
        self.assertEqual(self.spent, [10])
        self.assertEqual(job.remote_id, "wf1")
        self.assertEqual(self.follows, [(job.id, 10)])
        # follow: processing, succeeded but pending blob, then available
        self.client.gets = [wf("processing", [PENDING], TX10), wf("succeeded", [PENDING], TX10),
                            wf("succeeded", [BLOB], [{"type": "debit", "amount": 12, "accountType": "blue"}])]
        self.run_async(R.follow(job.id, "k", None, 10, sleep=no_sleep, blob_wait=60))
        self.assertEqual(job.state, "done")
        self.assertEqual(job.outputs[0]["url"], BLOB["url"])
        self.assertTrue(job.outputs[0]["available"])
        self.assertEqual(job.cost["buzz"], 12)
        self.assertIsNone(job.error)
        states = [h[1].get("state") for h in self.jobs.history if h[1].get("state")]
        self.assertIn("generating", states)
        labels = [h[1].get("progress", {}).get("label") for h in self.jobs.history]
        self.assertIn("Civitai is still preparing the file", labels)

    def test_finished_run_is_handed_to_the_save_hook(self):
        job = self.jobs.create_job("civitai", self.FORM)
        self.run_async(R.submit(self.FORM, None, job))
        done = []

        async def hook(job_id, request):
            done.append((job_id, job.state))
        saved, R.ON_DONE = R.ON_DONE, hook
        try:
            self.client.gets = [wf("succeeded", [BLOB], TX10)]
            self.run_async(R.follow(job.id, "k", None, 10, sleep=no_sleep))
        finally:
            R.ON_DONE = saved
        self.assertEqual(done, [(job.id, "done")])

    def test_insufficient_buzz_never_submits(self):
        self.client._whatif = wf("unassigned", [PENDING], TX10, insufficient=True)
        job = self.jobs.create_job("civitai", self.FORM)
        with self.assertRaises(O.OrchestrationError) as cm:
            self.run_async(R.submit(self.FORM, None, job))
        self.assertEqual(cm.exception.code, "insufficient_buzz")
        self.assertEqual(job.state, "failed")
        self.assertEqual(job.error["code"], "insufficient_buzz")
        self.assertNotIn("submit", [c[0] for c in self.client.calls])

    def test_spend_refused_never_submits(self):
        self.refuse = SpendRefused("over_threshold", "Run it anyway?", needs_confirm=True)
        job = self.jobs.create_job("civitai", self.FORM)
        with self.assertRaises(SpendRefused):
            self.run_async(R.submit(self.FORM, None, job))
        self.assertNotIn("submit", [c[0] for c in self.client.calls])
        self.refuse = None
        self.run_async(R.submit(self.FORM, None, job, confirm=True))
        self.assertEqual(self.checks[-1], (10, True))

    def test_submit_refused_by_civitai(self):
        self.client.submit_error = O.OrchestrationError("key_buzz_limit", "This API key has used its daily Buzz limit on Civitai.", "fix")
        job = self.jobs.create_job("civitai", self.FORM)
        with self.assertRaises(O.OrchestrationError):
            self.run_async(R.submit(self.FORM, None, job))
        self.assertEqual(job.error["code"], "key_buzz_limit")
        self.assertEqual(self.spent, [])

    def test_failed_blocked(self):
        job = self.jobs.create_job("civitai", self.FORM)
        job.remote_id = "wf1"
        self.client.gets = [wf("failed", [], [], jobs=[{"reason": "blocked", "blockedReason": "prompt"}])]
        self.run_async(R.follow(job.id, "k", None, 0, sleep=no_sleep))
        self.assertEqual(job.state, "failed")
        self.assertEqual(job.error["code"], "content_blocked")

    def test_output_withheld(self):
        job = self.jobs.create_job("civitai", self.FORM)
        job.remote_id = "wf1"
        self.client.gets = [wf("succeeded", [PENDING], TX10)]
        self.run_async(R.follow(job.id, "k", None, 0, sleep=no_sleep, blob_wait=0))
        self.assertEqual(job.state, "failed")
        self.assertEqual(job.error["code"], "output_withheld")

    def test_canvas_ceiling_cancels(self):
        form = {"mode": "canvas", "prompt": {"1": {"class_type": "SaveImage", "inputs": {}}}, "resources": ["a"],
                "max_buzz": 5, "per_second": 1}
        job = self.jobs.create_job("civitai", form)
        job.remote_id = "wf1"
        self.client.gets = [wf("processing", [], [], step_type="customComfy",
                               usage={"buzzPerSecond": 1, "runtimeSeconds": 6}, trace="https://t/log.txt"),
                            wf("canceled", [], [{"type": "debit", "amount": 6, "accountType": "blue"}],
                               step_type="customComfy")]
        self.run_async(R.follow(job.id, "k", None, 5, sleep=no_sleep))
        self.assertIn(("cancel", "wf1"), self.client.calls)
        self.assertEqual(job.state, "cancelled")
        self.assertEqual(job.error["code"], "max_buzz_reached")
        self.assertEqual(self.spent, [1.0])  # 6 charged, 5 recorded at submit
        tr = [h[1].get("progress", {}).get("trace_url") for h in self.jobs.history]
        self.assertIn("https://t/log.txt", tr)

    def test_canvas_body(self):
        body = R.build_body({"mode": "canvas", "prompt": {"1": {}}, "resources": ["urn:a"], "min_vram_gb": 24,
                             "max_buzz": 30, "per_second": 1}, "j1")
        step = body["steps"][0]
        self.assertEqual(step["$type"], "customComfy")
        self.assertEqual(step["input"]["minVramGb"], 24)
        self.assertEqual(step["input"]["minimumDurationSeconds"], 30)
        self.assertEqual(step["input"]["trace"], "logs")
        self.assertNotIn("outputFormat", step["input"])

    def test_cancel(self):
        job = self.jobs.create_job("civitai", self.FORM)
        job.remote_id = "wf1"
        self.run_async(R.cancel(job, None))
        self.assertEqual(job.state, "cancelled")
        self.assertIn(("cancel", "wf1"), self.client.calls)

    def test_graphs_for_save(self):
        canvas = Job(id="c", target="civitai", state="done", form={"mode": "canvas", "workflow": {"nodes": [], "links": []},
                                                                     "prompt": {"1": {}}})
        self.assertEqual(self.run_async(R._graphs_for(canvas, None)), {"workflow": {"nodes": [], "links": []},
                                                                       "prompt": {"1": {}}})
        fake = types.ModuleType("civicomfy.create.resolve")
        fake.Env = lambda request=None: None

        async def gff(form, env):
            return {"prompt": {"3": {"class_type": "KSampler"}}, "workflow": {"nodes": [{"id": 3}], "links": []}}
        fake.graph_for_form = gff
        saved = sys.modules.get("civicomfy.create.resolve")
        sys.modules["civicomfy.create.resolve"] = fake
        import civicomfy.create as C
        had = getattr(C, "resolve", None)
        C.resolve = fake
        try:
            g = self.run_async(R._graphs_for(Job(id="f", target="civitai", state="done", form={"prompt": "x"}), None))
            self.assertEqual(g["workflow"]["nodes"], [{"id": 3}])
            async def none(form, env):
                return None
            fake.graph_for_form = none
            g = self.run_async(R._graphs_for(Job(id="f", target="civitai", state="done", form={}), None))
            self.assertEqual(g, {"workflow": None, "prompt": None})
        finally:
            if saved is not None:
                sys.modules["civicomfy.create.resolve"] = saved
            else:
                sys.modules.pop("civicomfy.create.resolve", None)
            if had is not None:
                C.resolve = had

    def test_upscale_save_keeps_source_metadata(self):
        from PIL import Image
        src = self.jobs.create_job("civitai", {"mode": "canvas", "workflow": {"nodes": [{"id": 1}], "links": []},
                                               "prompt": {"1": {"class_type": "SaveImage"}}})
        up = self.jobs.create_job("civitai", {"mode": "upscale", "source_job": src.id})
        up.remote_id = "up-wf"
        jpg = io.BytesIO()
        Image.new("RGB", (16, 16), (200, 10, 10)).save(jpg, format="JPEG")
        self.client.gets = [{"id": "up-wf", "status": "succeeded", "steps": [{"output": {"blob": {
            "id": "u.jpg", "available": True, "url": "https://o/u.jpg", "width": 16, "height": 16}}}]}]
        self.client.download_blob = lambda url: jpg.getvalue()
        tmp = tempfile.mkdtemp()
        saved_dir = R._output_dir
        R._output_dir = lambda: tmp
        try:
            files = self.run_async(R.save_outputs(up, None))
        finally:
            R._output_dir = saved_dir
        self.assertEqual(files[0]["filename"].rsplit(".", 1)[1], "png")
        im = Image.open(os.path.join(tmp, files[0]["filename"]))
        self.assertEqual(im.format, "PNG")
        self.assertEqual(json.loads(im.text["workflow"])["nodes"], [{"id": 1}])
        self.assertIn("prompt", im.text)

    def test_embed_workflow(self):
        from PIL import Image
        from PIL.PngImagePlugin import PngInfo
        im = Image.new("RGB", (8, 8))
        info = PngInfo()
        info.add_text("prompt", json.dumps({"1": {"class_type": "SaveImage"}}))
        buf = io.BytesIO()
        im.save(buf, format="PNG", pnginfo=info)
        out = R.embed_workflow(buf.getvalue(), {"nodes": [], "links": []})
        text = Image.open(io.BytesIO(out)).text
        self.assertIn("workflow", text)
        self.assertEqual(json.loads(text["prompt"])["1"]["class_type"], "SaveImage")


class UpscaleTests(RunnerTests):
    """remote_runner.upscale with a mocked orchestrator. Inherits RunnerTests' fakes (runs its tests too)."""

    def source(self, target="civitai", outputs=None):
        j = self.jobs.create_job(target, {"prompt": "x"})
        j.state = "done"
        j.remote_id = "src-wf" if target == "civitai" else None
        j.outputs = outputs if outputs is not None else [
            {"kind": "image", "blob_id": "b0.png", "filename": "b0.png", "type": "civitai", "width": 1024, "height": 1024},
            {"kind": "image", "blob_id": "b1.png", "filename": "b1.png", "type": "civitai", "width": 512, "height": 512}]
        return j

    def up_job(self, src, idx):
        return self.jobs.create_job("civitai", {"mode": "upscale", "source_job": src.id, "source_indexes": idx,
                                                "upscaler": {"name": "Civitai upscaler", "scale": 4}, "priority": "low"})

    def test_price_and_repeats(self):
        self.assertEqual(R.upscale_price(1024, 1024), 4.0)   # ceil(1.05 MP) = 2, x2
        self.assertEqual(R.upscale_price(512, 512), 2.0)     # min 1 MP, x2
        self.assertEqual(R.upscale_price(None, None), 4.0)   # unknown counts as 2 MP
        self.assertEqual(R.upscale_price(1000, 1000, 2), 4.0)
        self.assertEqual(R._upscale_repeats({"scale": 4}), 1)
        self.assertEqual(R._upscale_repeats({"scale": 16}), 2)
        self.assertEqual(R._upscale_repeats({"repeats": 9}), 3)

    def test_civitai_source(self):
        src = self.source()
        self.client.gets = [{"id": "src-wf", "status": "succeeded", "steps": [{"output": {"images": [
            {"id": "b0.png", "available": True, "url": "https://o/b0.png?sig=fresh"},
            {"id": "b1.png", "available": True, "url": "https://o/b1.png?sig=fresh"}]}}]}]
        self.client._submit = {"id": "up-wf", "status": "unassigned",
                               "transactions": {"list": [{"type": "debit", "amount": 6, "accountType": "blue"}]},
                               "steps": [{"status": "unassigned", "output": {}}]}
        job = self.up_job(src, [0, 1])
        self.run_async(R.upscale(src, [0, 1], None, job))
        self.assertEqual(self.checks, [(7.0, False)])  # 4 + 2 + 2 x 0.25 fee, rounded up
        kinds = [c[0] for c in self.client.calls]
        self.assertNotIn("whatif", kinds)
        body = [c[1] for c in self.client.calls if c[0] == "submit"][0]
        self.assertEqual([st["$type"] for st in body["steps"]], ["imageUpscaler", "imageUpscaler"])
        self.assertEqual(body["steps"][0]["input"], {"image": "https://o/b0.png?sig=fresh", "numberOfRepeats": 1})
        self.assertEqual(body["steps"][0]["priority"], "low")
        self.assertIn("civicomfy", body["tags"])
        self.assertIn(f"civicomfy-job-{job.id}", body["tags"])
        self.assertEqual((job.state, job.remote_id), ("queued", "up-wf"))
        self.assertEqual(self.spent, [6])
        self.assertEqual(self.follows, [(job.id, 6)])
        # follow picks up the upscaler's single `blob` output
        self.client.gets = [{"id": "up-wf", "status": "succeeded",
                             "transactions": {"list": [{"type": "debit", "amount": 6, "accountType": "blue"}]},
                             "steps": [{"status": "succeeded", "output": {"blob": {
                                 "id": "u0.png", "available": True, "url": "https://o/u0.png", "width": 4096,
                                 "height": 4096}}}]}]
        self.run_async(R.follow(job.id, "k", None, 6, sleep=no_sleep))
        self.assertEqual(job.state, "done")
        self.assertEqual(job.outputs[0]["blob_id"], "u0.png")
        self.assertEqual(job.cost["buzz"], 6)

    def test_refused_never_submits(self):
        src = self.source()
        self.client.gets = [{"id": "src-wf", "status": "succeeded", "steps": [{"output": {"images": [
            {"id": "b0.png", "available": True, "url": "https://o/b0.png"}]}}]}]
        self.refuse = SpendRefused("over_threshold", "Run it anyway?", needs_confirm=True)
        with self.assertRaises(SpendRefused):
            self.run_async(R.upscale(src, [0], None, self.up_job(src, [0])))
        self.assertNotIn("submit", [c[0] for c in self.client.calls])
        self.assertNotIn("whatif", [c[0] for c in self.client.calls])

    def test_withheld_source_fails_named(self):
        src = self.source()
        self.client.gets = [{"id": "src-wf", "status": "succeeded", "steps": [{"output": {"images": [
            {"id": "b0.png", "available": False}]}}]}]
        job = self.up_job(src, [0])
        with self.assertRaises(R.RemoteFormError):
            self.run_async(R.upscale(src, [0], None, job))
        self.assertEqual(job.error["code"], "output_withheld")
        self.assertNotIn("submit", [c[0] for c in self.client.calls])

    def test_local_source_is_data_url(self):
        from PIL import Image
        out = folder_paths.get_output_directory()
        os.makedirs(out, exist_ok=True)
        path = os.path.join(out, "civicomfy_D_upscale_test.png")
        Image.new("RGB", (300, 200)).save(path)
        try:
            src = self.source("local", [{"kind": "image", "filename": "civicomfy_D_upscale_test.png", "subfolder": "",
                                         "type": "output"}])
            job = self.up_job(src, [0])
            self.client._submit = {"id": "up-wf", "status": "unassigned", "steps": [{}]}
            self.run_async(R.upscale(src, [0], None, job))
            body = [c[1] for c in self.client.calls if c[0] == "submit"][0]
            self.assertTrue(body["steps"][0]["input"]["image"].startswith("data:image/png;base64,"))
            self.assertEqual(self.checks, [(3.0, False)])  # 2 + 0.25 fee, rounded up (live: 3)
            self.assertNotIn("get", [c[0] for c in self.client.calls])
        finally:
            os.unlink(path)


class ModeRunTests(RunnerTests):
    """Video / Audio / 3D / background forms through a fake mode module (session C's registry)."""

    def setUp(self):
        super().setUp()
        from civicomfy.create import modes
        self.modes = modes
        self.steps = None
        self.images = []
        mode = types.ModuleType("fake_mode")
        mode.MODE = {"id": "fake3d", "label": "Fake"}
        mode.normalize = lambda raw, target="local": (dict(raw), [])
        mode.resolve_files = lambda form, env: {}
        mode.build_graph = lambda form, plan: {}
        mode.to_orchestration = lambda form: {"steps": self.steps, "images": self.images,
                                              "workflow": {"tags": ["civicomfy"]}, "unsupported": []}
        modes.register(mode)
        self.uploads = []
        self.client.upload_blob = lambda data, name: (self.uploads.append(name) or
                                                      {"id": "up.png", "url": "https://o/up.png", "available": True})
        from PIL import Image
        self.out = folder_paths.get_output_directory()
        os.makedirs(self.out, exist_ok=True)
        self.src = os.path.join(self.out, "civicomfy_D_mode_src.png")
        Image.new("RGB", (512, 768)).save(self.src)

    def tearDown(self):
        self.modes.unregister("fake3d")
        if os.path.exists(self.src):
            os.unlink(self.src)
        super().tearDown()

    SRC = {"filename": "civicomfy_D_mode_src.png", "subfolder": "", "type": "output"}

    def test_3d_local_source_uploaded(self):
        self.steps = [{"$type": "polyGen", "input": {"engine": "comfy", "model": "hunyuan3D", "operation": "shapeGen",
                                                     "modelVersion": "v2-mini", "octreeResolution": 128, "steps": 2,
                                                     "imageUrl": None}}]
        self.images = [{"path": [0, "input", "imageUrl"], "image": self.SRC}]
        form = {"type": "fake3d"}
        est = self.run_async(R.estimate(form, None))
        self.assertEqual((est["buzz"], est.get("documented")), (12, True))
        job = self.jobs.create_job("civitai", form)
        self.client._submit = {"id": "w3d", "status": "unassigned", "steps": [{}]}
        self.run_async(R.submit(form, None, job))
        kinds = [c[0] for c in self.client.calls]
        self.assertNotIn("whatif", kinds)
        self.assertEqual(self.checks, [(12, False)])
        body = [c[1] for c in self.client.calls if c[0] == "submit"][0]
        self.assertEqual(body["steps"][0]["input"]["imageUrl"], "https://o/up.png")
        self.assertNotIn("_media", body)
        self.assertEqual(self.uploads, ["civicomfy_D_mode_src.png"])
        self.assertIn("civicomfy", body["tags"])

    def test_background_local_source_is_data_url_and_priced_by_size(self):
        self.steps = [{"$type": "imageBackgroundRemoval", "input": {"image": None, "format": "png"}}]
        self.images = [{"path": [0, "input", "image"], "image": self.SRC}]
        form = {"type": "fake3d"}
        job = self.jobs.create_job("civitai", form)
        self.client._submit = {"id": "wbg", "status": "unassigned", "steps": [{}]}
        self.run_async(R.submit(form, None, job))
        self.assertEqual(self.checks, [(6, False)])  # 512x768 -> 6
        body = [c[1] for c in self.client.calls if c[0] == "submit"][0]
        self.assertTrue(body["steps"][0]["input"]["image"].startswith("data:image/png;base64,"))
        self.assertEqual(self.uploads, [])

    def test_background_step_keyed_images(self):
        # background mode's shape: "step" and "steps" together, images keyed by {"step": i}
        two = [{"$type": "imageBackgroundRemoval", "input": {"image": None}} for _ in range(2)]
        self.steps = two
        self.images = [{"step": 1, "path": ["input", "image"], "image": self.SRC},
                       {"step": 0, "path": ["input", "image"], "image": self.SRC}]
        body = R.build_body({"type": "fake3d"}, "j1")
        self.assertEqual([st["input"]["image"] for st in body["steps"]], ["media:1", "media:0"])
        self.assertEqual(O.price_body(body, R.media_sizes(body["_media"])), 12)

    def test_civitai_source_uses_fresh_blob(self):
        src = self.jobs.create_job("civitai", {})
        src.remote_id, src.outputs = "srcwf", [{"blob_id": "s.png", "width": 512, "height": 512}]
        self.client.gets = [{"id": "srcwf", "steps": [{"output": {"images": [
            {"id": "s.png", "available": True, "url": "https://o/s.png?fresh"}]}}]}]
        self.steps = [{"$type": "videoGen", "input": {"engine": "ltx2.3", "operation": "createVideo", "width": 1280,
                                                      "height": 720, "duration": 3, "fps": 24,
                                                      "numInferenceSteps": 8, "images": [None]}}]
        self.images = [{"path": [0, "input", "images", 0], "image": {"civitai_job": src.id, "index": 0}}]
        job = self.jobs.create_job("civitai", {"type": "fake3d"})
        self.client._submit = {"id": "wv", "status": "unassigned", "steps": [{}]}
        self.run_async(R.submit({"type": "fake3d"}, None, job))
        self.assertEqual(self.checks, [(32, False)])
        body = [c[1] for c in self.client.calls if c[0] == "submit"][0]
        self.assertEqual(body["steps"][0]["input"]["images"], ["https://o/s.png?fresh"])

    def test_unknown_price_refused(self):
        self.steps = [{"$type": "videoGen", "input": {"engine": "kling", "model": "v2.5-turbo", "duration": "5"}}]
        self.images = []
        job = self.jobs.create_job("civitai", {"type": "fake3d"})
        with self.assertRaises(R.RemoteFormError) as cm:
            self.run_async(R.submit({"type": "fake3d"}, None, job))
        self.assertEqual(cm.exception.code, "price_unknown")
        self.assertEqual(job.error["code"], "price_unknown")
        self.assertEqual([c[0] for c in self.client.calls], [])
        est = self.run_async(R.estimate({"type": "fake3d"}, None))
        self.assertEqual(est["code"], "price_unknown")

    def test_outputs_by_kind(self):
        wfv = {"steps": [
            {"$type": "videoGen", "input": {"duration": 3, "fps": 24},
             "output": {"video": {"id": "v.mp4", "available": True, "url": "https://o/v.mp4", "width": 1280,
                                  "height": 720}}},
            {"$type": "aceStepAudio", "input": {"duration": 10},
             "output": {"blob": {"type": "audio", "id": "a.mp3", "available": True, "url": "https://o/a.mp3",
                                 "duration": 10}}},
            {"$type": "polyGen", "input": {},
             "output": {"model": {"id": "m.glb", "available": True, "url": "https://o/m.glb", "format": "glb"},
                        "thumbnail": {"id": "m-t.png", "available": True, "url": "https://o/t.png"}}},
            {"$type": "imageBackgroundRemoval", "input": {},
             "output": {"image": {"id": "c.png", "available": True, "url": "https://o/c.png"}}}]}
        outs = R._job_outputs(wfv)
        self.assertEqual([(o["kind"], o["format"], o.get("role")) for o in outs],
                         [("video", "mp4", None), ("audio", "mp3", None), ("3d", "glb", None),
                          ("image", "png", "preview"), ("image", "png", None)])
        self.assertEqual((outs[0]["duration"], outs[0]["fps"]), (3, 24))
        self.assertEqual(outs[1]["duration"], 10)
        self.assertTrue(outs[4]["alpha"])
        self.assertIsNone(outs[2]["thumb"])

    def test_remux_and_3d_sidecar(self):
        import av
        buf = io.BytesIO()
        c = av.open(buf, mode="w", format="mp4")
        st = c.add_stream("mpeg4", rate=8)
        st.width, st.height, st.pix_fmt = 64, 64, "yuv420p"
        for i in range(4):
            fr = av.VideoFrame.from_ndarray(__import__("numpy").full((64, 64, 3), i * 40, dtype="uint8"),
                                            format="rgb24")
            for pkt in st.encode(fr):
                c.mux(pkt)
        for pkt in st.encode():
            c.mux(pkt)
        c.close()
        out = R.remux_with_metadata(buf.getvalue(), "mp4", {"prompt": {"1": {"class_type": "X"}}, "civicomfy": {"a": 1}})
        with av.open(io.BytesIO(out)) as r:
            md = dict(r.metadata)
            frames = sum(1 for _ in r.decode(video=0))
        self.assertEqual(json.loads(md["prompt"]), {"1": {"class_type": "X"}})
        self.assertEqual(json.loads(md["civicomfy"]), {"a": 1})
        self.assertEqual(frames, 4)
        # 3D: the GLB is saved as-is with a .json sidecar
        job = self.jobs.create_job("civitai", {"type": "fake3d", "prompt": "a chair"})
        job.remote_id = "w3d"
        self.client.gets = [{"id": "w3d", "status": "succeeded", "steps": [{"$type": "polyGen", "input": {"steps": 2},
                             "output": {"model": {"id": "m.glb", "available": True, "url": "https://o/m.glb"}}}]}]
        self.client.download_blob = lambda url: b"glTF-binary"
        tmp = tempfile.mkdtemp()
        saved_dir = R._output_dir
        R._output_dir = lambda: tmp
        try:
            files = self.run_async(R.save_outputs(job, None))
        finally:
            R._output_dir = saved_dir
        self.assertEqual((files[0]["kind"], files[0]["format"]), ("3d", "glb"))
        side = json.load(open(os.path.join(tmp, os.path.splitext(files[0]["filename"])[0] + ".json")))
        self.assertEqual((side["civicomfy"]["workflow_id"], side["civicomfy"]["step"]), ("w3d", "polyGen"))


class CanvasTests(unittest.TestCase):
    def test_nodepack_urn(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "pyproject.toml"), "w") as fh:
            fh.write('[project]\nname = "ComfyUI-KJNodes"\nversion = "1.4.0"\n[tool.comfy]\nPublisherId = "kijai"\n')
        urn, info = CR.nodepack_urn(d)
        self.assertEqual(urn, "urn:air:comfy:nodepack:comfyregistry:kijai/comfyui-kjnodes@1.4.0")
        d2 = tempfile.mkdtemp()
        self.assertIsNone(CR.nodepack_urn(d2)[0])

    def test_find_and_prepare(self):
        prompt = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "sdxl/base.safetensors"},
                        "_meta": {"title": "Load"}},
                  "2": {"class_type": "LoraLoader", "inputs": {"lora_name": "style.safetensors", "model": ["1", 0]}},
                  "3": {"class_type": "SaveImage", "inputs": {"images": ["2", 0]}}}
        idx = {"sdxl/base.safetensors": "checkpoints", "style.safetensors": "loras"}
        found = CR.find_model_inputs(prompt, idx)
        self.assertEqual({(f["node"], f["input"]) for f in found}, {("1", "ckpt_name"), ("2", "lora_name")})
        saved = (CR._file_index, CR._model_folders, CR.folder_paths.get_full_path, CR.find_node_packs)
        tmp = tempfile.NamedTemporaryFile(delete=False)
        tmp.write(b"x")
        tmp.close()
        try:
            CR._file_index = lambda folders: idx
            CR._model_folders = lambda: ["checkpoints", "loras"]
            CR.folder_paths.get_full_path = lambda folder, name: tmp.name
            CR.find_node_packs = lambda p: ([{"name": "Pack", "urn": "urn:air:comfy:nodepack:comfyregistry:a/b@1",
                                              "classes": ["X"]}], [])
            hashes = iter(["aa", "bb"])
            a = CR.analyze(prompt, hasher=lambda p: next(hashes),
                           air_lookup=lambda hs: {"aa": {"air": "urn:air:sdxl:checkpoint:civitai:1@2", "version_id": 2}})
            self.assertFalse(a["can_run"])
            states = {m["name"]: m["state"] for m in a["models"]}
            self.assertEqual(states, {"sdxl/base.safetensors": "on_civitai", "style.safetensors": "not_on_civitai"})
            self.assertEqual(a["blockers"][0]["code"], "model_not_on_civitai")
            self.assertNotIn("_inputs", CR.public(a))
            hashes = iter(["aa", "bb"])
            a = CR.analyze(prompt, hasher=lambda p: next(hashes), air_lookup=lambda hs: {
                "aa": {"air": "urn:air:sdxl:checkpoint:civitai:1@2"}, "bb": {"air": "urn:air:sdxl:lora:civitai:3@4"}})
            self.assertTrue(a["can_run"], a["blockers"])
            g = CR.prepare(prompt, a)
            self.assertEqual(g["1"]["inputs"]["ckpt_name"], "urn:air:sdxl:checkpoint:civitai:1@2")
            self.assertEqual(g["2"]["inputs"]["lora_name"], "urn:air:sdxl:lora:civitai:3@4")
            self.assertNotIn("_meta", g["1"])
            self.assertEqual(a["_resources"], ["urn:air:sdxl:checkpoint:civitai:1@2", "urn:air:sdxl:lora:civitai:3@4",
                                               "urn:air:comfy:nodepack:comfyregistry:a/b@1"])
            no_save = {"1": prompt["1"]}
            hashes = iter(["aa"])
            a = CR.analyze(no_save, hasher=lambda p: next(hashes),
                           air_lookup=lambda hs: {"aa": {"air": "urn:air:sdxl:checkpoint:civitai:1@2"}})
            self.assertIn("no_output", [b["code"] for b in a["blockers"]])
        finally:
            CR._file_index, CR._model_folders, CR.folder_paths.get_full_path, CR.find_node_packs = saved
            os.unlink(tmp.name)

    def test_missing_local_model_blocks(self):
        prompt = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "gone.safetensors"}},
                  "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}}}
        found = CR.find_model_inputs(prompt, {})
        self.assertEqual(found[0]["folder"], None)
        saved = (CR._file_index, CR._model_folders, CR.find_node_packs)
        try:
            CR._file_index = lambda folders: {}
            CR._model_folders = lambda: []
            CR.find_node_packs = lambda p: ([], [])
            a = CR.analyze(prompt, hasher=lambda p: "x", air_lookup=lambda hs: {})
        finally:
            CR._file_index, CR._model_folders, CR.find_node_packs = saved
        self.assertFalse(a["can_run"])
        self.assertEqual(a["models"][0]["why"], "Not found on this computer, so it can't be matched to Civitai.")
        self.assertEqual([b["code"] for b in a["blockers"]], ["model_not_on_civitai"])

    def test_catalog_file_not_on_this_computer_is_matched_by_its_known_hash(self):
        prompt = {"1": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_3_4b.safetensors", "type": "lumina2"}},
                  "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}}}
        sha = "6c671498573ac2f7a5501502ccce8d2b08ea6ca2f661c458e708f36b36edfc5a"
        seen = {}

        def lookup(hashes, folders=None):
            seen.update(folders or {})
            return {sha: {"air": "urn:air:qwen:text_encoders:civitai:2742977@3085020"}}
        saved = (CR._file_index, CR._model_folders, CR.find_node_packs)
        try:
            CR._file_index = lambda folders: {}
            CR._model_folders = lambda: []
            CR.find_node_packs = lambda p: ([], [])
            a = CR.analyze(prompt, hasher=lambda p: "x", air_lookup=lookup)
        finally:
            CR._file_index, CR._model_folders, CR.find_node_packs = saved
        self.assertTrue(a["can_run"], a["blockers"])
        self.assertEqual(seen, {sha: "text_encoders"})

    def test_air_type_prefers_the_matching_upload(self):
        self.assertTrue(CR._air_fits("urn:air:qwen:text_encoders:civitai:1@2", "text_encoders"))
        self.assertFalse(CR._air_fits("urn:air:zimagebase:checkpoint:civitai:1@2", "text_encoders"))
        self.assertTrue(CR._air_fits("urn:air:zimageturbo:diffusionmodel:civitai:1@2", "diffusion_models"))

    def test_core_nodes_need_no_pack(self):
        packs, missing = CR.find_node_packs({"1": {"class_type": "KSampler", "inputs": {}},
                                             "2": {"class_type": "NoSuchNode_xyz", "inputs": {}}})
        self.assertEqual(packs, [])
        self.assertIn("NoSuchNode_xyz", missing)

    def test_enhance_helpers(self):
        body = CR.enhance_body("sdxl", "a cat", "ugly", None)
        self.assertEqual(body["steps"][0]["$type"], "promptEnhancement")
        self.assertEqual(body["steps"][0]["input"]["negativePrompt"], "ugly")
        res = CR.enhance_result({"steps": [{"output": {"enhancedPrompt": "a fluffy cat", "issues": [
            {"description": "vague", "severity": "warning"}], "recommendations": ["add light"]}}]})
        self.assertEqual(res["prompt"], "a fluffy cat")
        self.assertEqual(res["issues"], [{"message": "vague", "severity": "warning"}])


if __name__ == "__main__":
    unittest.main()
