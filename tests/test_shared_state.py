"""Several ComfyUIs on one data folder (Pods on a network volume): the shared lock, spending added up across
processes, and the Create queue and download history keeping each other's entries.

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest tests.test_shared_state -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest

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

from civicomfy.create import jobs as J  # noqa: E402
from civicomfy.downloader import manager as M  # noqa: E402
from civicomfy.utils import shared_state as S  # noqa: E402


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def beat(owner, age=0.0):
    """A heartbeat for ``owner``, ``age`` seconds old."""
    path = S._heartbeat_path(owner)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "a").close()
    t = time.time() - age
    os.utime(path, (t, t))


class Lock(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="civicomfy_lock_")
        self.path = os.path.join(self.dir, "state.json")

    def test_released_after_use(self):
        with S.file_lock(self.path) as held:
            self.assertTrue(held)
            self.assertTrue(os.path.exists(self.path + ".lock"))
        self.assertFalse(os.path.exists(self.path + ".lock"))

    def test_stale_lock_is_taken_over(self):
        with open(self.path + ".lock", "w") as fh:
            fh.write("dead-pod 1 x")
        old = time.time() - S.STALE_LOCK_SECONDS - 5
        os.utime(self.path + ".lock", (old, old))
        start = time.monotonic()
        with S.file_lock(self.path) as held:
            self.assertTrue(held)
        self.assertLess(time.monotonic() - start, 2)

    def test_fresh_lock_is_waited_for(self):
        with open(self.path + ".lock", "w") as fh:
            fh.write("other-pod 1 x")
        threading.Timer(0.3, os.unlink, args=(self.path + ".lock",)).start()
        start = time.monotonic()
        with S.file_lock(self.path) as held:
            self.assertTrue(held)
        self.assertGreaterEqual(time.monotonic() - start, 0.25)

    def test_never_removes_a_lock_taken_over_from_it(self):
        with S.file_lock(self.path):
            os.unlink(self.path + ".lock")  # as if a waiter decided ours was stale and took it
            with open(self.path + ".lock", "w") as fh:
                fh.write("other-pod 1 y")
        self.assertTrue(os.path.exists(self.path + ".lock"))

    def test_update_json_from_threads(self):
        def add(_):
            for _ in range(50):
                S.update_json(self.path, lambda d: {"n": (d or {}).get("n", 0) + 1}, default={})
        threads = [threading.Thread(target=add, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(S.read_json(self.path)["n"], 200)


SPEND_SCRIPT = """
import sys, types
pkg = types.ModuleType("civicomfy"); pkg.__path__ = [sys.argv[1]]; sys.modules["civicomfy"] = pkg
from civicomfy.api import civitai_key as K
for _ in range(int(sys.argv[2])):
    K.record_spend(None, 1.5)
"""


class SpendingAcrossProcesses(unittest.TestCase):
    def test_every_pod_s_spend_counts(self):
        data = tempfile.mkdtemp(prefix="civicomfy_spend_")
        procs = [subprocess.Popen([sys.executable, "-c", SPEND_SCRIPT, REPO, "40"],
                                  env={**os.environ, "CIVICOMFY_DATA_DIR": data, "CIVICOMFY_INSTANCE_ID": f"pod-{i}"},
                                  stderr=subprocess.PIPE)
                 for i in range(3)]
        for p in procs:
            _, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, err.decode()[-2000:])
        spent = load(os.path.join(data, "spending.json"))["spent"]
        self.assertEqual(spent["buzz"], 3 * 40 * 1.5)
        self.assertFalse(os.path.exists(os.path.join(data, "spending.json.lock")))


class CreateQueueShared(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(prefix="civicomfy_jobs_"), "create_jobs.json")
        J.set_emitter(lambda ev, data: None)

    def tearDown(self):
        S._reset_for_tests(None)
        J.set_emitter(None)
        J._reset_for_tests(None)

    def as_pod(self, name):
        S._reset_for_tests(name)
        J._reset_for_tests(self.path)

    def test_two_pods_keep_each_other_s_jobs(self):
        self.as_pod("pod-a")
        a = J.create_job("local", {"prompt": "a"})
        J.update_job(a.id, state="generating")
        beat("pod-a")
        self.as_pod("pod-b")
        self.assertIsNone(J.get_job(a.id))           # not B's to show or touch
        b = J.create_job("civitai", {"prompt": "b"})
        stored = {d["id"]: d for d in load(self.path)["jobs"]}
        self.assertEqual(stored[a.id]["state"], "generating")  # B's start didn't fail A's running job
        self.assertEqual(stored[a.id]["owner"], "pod-a")
        self.assertEqual(stored[b.id]["owner"], "pod-b")
        J.delete_job(b.id)
        stored = {d["id"] for d in load(self.path)["jobs"]}
        self.assertEqual(stored, {a.id})

    def test_a_stopped_pod_s_jobs_are_taken_over(self):
        self.as_pod("pod-a")
        a = J.create_job("local", {"prompt": "a"})
        J.update_job(a.id, state="generating")
        beat("pod-a", age=S.ALIVE_WITHIN_SECONDS + 60)
        self.as_pod("pod-b")
        job = J.get_job(a.id)
        self.assertEqual((job.owner, job.state, job.error["code"]), ("pod-b", "failed", "restarted"))

    def test_own_jobs_come_back_after_a_restart(self):
        self.as_pod("pod-a")
        a = J.create_job("local", {"prompt": "a"})
        J.update_job(a.id, state="done")
        beat("pod-a")
        self.as_pod("pod-a")
        self.assertEqual(J.get_job(a.id).state, "done")


class DownloadsShared(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="civicomfy_dlshared_")
        self.hist = os.path.join(self.dir, "history.json")
        self.out = os.path.join(self.dir, "model.safetensors")
        self.managers = []

    def tearDown(self):
        for m in self.managers:
            m.shutdown(1.0)
        S._reset_for_tests(None)

    def manager(self, pod):
        S._reset_for_tests(pod)
        m = M.DownloadManager(max_concurrent=1, history_file=self.hist, start=False)
        self.managers.append(m)
        return m

    def write_file(self, owner_in_flight="pod-a"):
        rec = {"id": "dl_a", "url": "https://civitai.com/api/download/models/1", "output_path": self.out,
               "status": "downloading", "filename": "model.safetensors", "owner": owner_in_flight}
        done = {"id": "dl_old", "url": "https://x/y", "output_path": self.out + ".old", "status": "completed",
                "end_time": "2026-12-01T00:00:00+00:00", "owner": "pod-a"}
        with open(self.hist, "w", encoding="utf-8") as fh:
            json.dump({"format": 2, "history": [done], "paused": [],
                       "in_flight": [{"record": rec, "temp_paths": [self.out + ".part", self.out + ".parts"],
                                      "owner": owner_in_flight}]}, fh)
        with open(self.out + ".part", "wb") as fh:
            fh.write(b"partial")

    def test_live_pod_s_download_is_left_alone(self):
        self.write_file()
        beat("pod-a")
        m = self.manager("pod-b")
        self.assertTrue(os.path.exists(self.out + ".part"))       # A's partial file is not deleted
        self.assertEqual(m.history, [])                            # nor shown as B's
        m.clear_history()
        data = load(self.hist)
        self.assertEqual([e["record"]["id"] for e in data["in_flight"]], ["dl_a"])
        self.assertEqual([r["id"] for r in data["history"]], ["dl_old"])  # B's clear keeps A's history

    def test_stopped_pod_s_download_is_taken_over(self):
        self.write_file()
        beat("pod-a", age=S.ALIVE_WITHIN_SECONDS + 60)
        m = self.manager("pod-b")
        self.assertFalse(os.path.exists(self.out + ".part"))       # interrupted, no resume state: cleaned up
        ids = {r["id"]: r for r in m.history}
        self.assertEqual(ids["dl_a"]["status"], "failed")
        self.assertEqual(ids["dl_a"]["owner"], "pod-b")
        self.assertEqual(load(self.hist)["in_flight"], [])

    def test_same_file_is_not_downloaded_twice(self):
        self.write_file()
        beat("pod-a")
        m = self.manager("pod-b")
        info = {"id": "dl_b", "url": "https://civitai.com/api/download/models/1", "output_path": self.out,
                "status": "starting", "filename": "model.safetensors", "owner": "pod-b"}
        with m.lock:
            m.active_downloads["dl_b"] = info
            m._in_flight["dl_b"] = {"record": M._make_history_record(info), "temp_paths": [], "owner": "pod-b"}
            m._mark_dirty_locked()
        self.assertEqual(m._flush_history(claim=["dl_b"]), {"dl_b": "pod-a"})
        m._fail_claimed_elsewhere("dl_b", "pod-a")
        rec = next(r for r in m.history if r["id"] == "dl_b")
        self.assertEqual((rec["status"], rec["error_code"]), ("failed", "duplicate"))
        self.assertIn("pod-a", rec["error"])
        flights = [e["record"]["id"] for e in load(self.hist)["in_flight"]]
        self.assertEqual(flights, ["dl_a"])

    def test_a_different_file_starts(self):
        self.write_file()
        beat("pod-a")
        m = self.manager("pod-b")
        other = os.path.join(self.dir, "other.safetensors")
        info = {"id": "dl_c", "url": "https://x/z", "output_path": other, "status": "starting", "owner": "pod-b"}
        with m.lock:
            m._in_flight["dl_c"] = {"record": M._make_history_record(info), "temp_paths": [], "owner": "pod-b"}
            m._mark_dirty_locked()
        self.assertEqual(m._flush_history(claim=["dl_c"]), {})
        flights = sorted(e["record"]["id"] for e in load(self.hist)["in_flight"])
        self.assertEqual(flights, ["dl_a", "dl_c"])


if __name__ == "__main__":
    unittest.main()
