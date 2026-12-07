"""Download manager (session A): groups, pause / resume with partial data, restart restore, refusal codes, the
rate-limit wait, and websocket events. Network-free: a local HTTP server with Range support stands in for Civitai.

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest discover -s tests -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import hashlib
import http.server
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY = os.environ.get("COMFYUI_PATH", "")
if not COMFY or not os.path.isfile(os.path.join(COMFY, "folder_paths.py")):
    raise unittest.SkipTest("Set COMFYUI_PATH to a ComfyUI checkout to run these tests")

sys.dont_write_bytecode = True
TMP = tempfile.mkdtemp(prefix="civicomfy_dl_test_")
# Test files share one process under `discover`: reuse folder_paths if an earlier file set it up.
if "folder_paths" in sys.modules:
    BASE = os.path.dirname(sys.modules["folder_paths"].models_dir)
else:
    BASE = os.path.join(TMP, "ComfyUI")
for d in ("user", "input", "output", "temp", "models/loras", "models/checkpoints"):
    os.makedirs(os.path.join(BASE, d), exist_ok=True)
sys.path.insert(0, COMFY)
import comfy.options  # noqa: E402

comfy.options.enable_args_parsing()
sys.argv = ["test", "--base-directory", BASE]
import folder_paths  # noqa: E402,F401
from aiohttp import web  # noqa: E402

EVENTS = []
_srv = types.ModuleType("server")
_srv.PromptServer = type("PromptServer", (), {"instance": types.SimpleNamespace(
    routes=web.RouteTableDef(), loop=object(), send_sync=lambda t, d, sid=None: EVENTS.append((t, d)))})
sys.modules.setdefault("server", _srv)
_pkg = types.ModuleType("civicomfy")
_pkg.__path__ = [REPO]
sys.modules["civicomfy"] = _pkg

from civicomfy.downloader import manager as M  # noqa: E402
from civicomfy.downloader import chunk_downloader as CD  # noqa: E402

M.manager.shutdown(0.2)  # the module-level instance uses the real history file; tests use their own
M._send_event = lambda data: EVENTS.append((M.WS_EVENT, data))  # whatever `server` stub an earlier test file left

PAYLOAD = os.urandom(3 * 1024 * 1024 + 1234)
SHA = hashlib.sha256(PAYLOAD).hexdigest()


class _Handler(http.server.BaseHTTPRequestHandler):
    delay = 0.0
    status = None          # force an error status
    body = b""
    headers_extra = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        cls = type(self)
        if cls.status:
            self.send_response(cls.status)
            for k, v in cls.headers_extra.items():
                self.send_header(k, v)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(cls.body)))
            self.end_headers()
            self.wfile.write(cls.body)
            return
        rng = self.headers.get("Range")
        start, end = 0, len(PAYLOAD) - 1
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a)
            end = int(b) if b else len(PAYLOAD) - 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(PAYLOAD)}")
        else:
            self.send_response(200)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        pos = start
        try:
            while pos <= end:
                chunk = PAYLOAD[pos:min(end + 1, pos + 65536)]
                self.wfile.write(chunk)
                pos += len(chunk)
                if cls.delay:
                    time.sleep(cls.delay)
        except (BrokenPipeError, ConnectionResetError):
            pass


def _serve():
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


# Small reads, so a 3 MB test file reports progress (and can be paused) part-way, like a real multi-GB one.
_orig_init = CD.ChunkDownloader.__init__


def _small_reads(self, *a, **kw):
    kw.setdefault("chunk_size", 64 * 1024)
    _orig_init(self, *a, **kw)


CD.ChunkDownloader.__init__ = _small_reads

HTTPD = _serve()
URL = f"http://127.0.0.1:{HTTPD.server_address[1]}/file.safetensors"


def _wait(fn, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.05)
    return False


class Base(unittest.TestCase):
    def setUp(self):
        _Handler.delay = 0.0
        _Handler.status = None
        _Handler.headers_extra = {}
        self.dir = tempfile.mkdtemp(dir=TMP)
        self.hist = os.path.join(self.dir, "history.json")
        self.m = M.DownloadManager(max_concurrent=2, history_file=self.hist)
        CD.ChunkDownloader.MIN_SIZE_FOR_MULTI = 1024 * 1024
        CD.ChunkDownloader.MIN_SEGMENT_SIZE = 512 * 1024
        CD.ChunkDownloader.BACKOFF_BASE = 0.01
        CD.ChunkDownloader.STATUS_UPDATE_INTERVAL = 0.05
        EVENTS.clear()

    def tearDown(self):
        self.m.shutdown(1.0)

    def info(self, name="a.safetensors", **kw):
        d = {"url": URL, "output_path": os.path.join(self.dir, name), "num_connections": kw.pop("num_connections", 1),
             "filename": name, "model_type": "loras", "expected_sha256": SHA}
        d.update(kw)
        return d

    def status_of(self, dl_id):
        st = self.m.get_status()
        for key in ("active", "queue", "paused", "history"):
            for item in st[key]:
                if item["id"] == dl_id:
                    return item
        return None


class Groups(Base):
    def test_group_done_callback_and_status(self):
        done = []
        res = self.m.queue_files([self.info("a.safetensors"), self.info("b.safetensors")], group="g1")
        self.assertEqual(res["group"], "g1")
        self.assertTrue(all(r["success"] for r in res["results"]))
        self.m.on_group_done("g1", lambda st: done.append(st))
        self.assertTrue(_wait(lambda: done), "group callback never fired")
        st = done[0]
        self.assertEqual((st["total"], st["done"], st["failed"]), (2, 2, 0))
        self.assertTrue(st["finished"])
        self.assertEqual(self.m.group_status("g1")["done"], 2)
        # A callback added after the group finished runs at once.
        late = []
        self.m.on_group_done("g1", lambda s: late.append(s))
        self.assertEqual(len(late), 1)

    def test_group_counts_failures(self):
        _Handler.status = 404
        _Handler.body = b'{"error":"File not found"}'
        done = []
        self.m.queue_files([self.info("x.safetensors")], group="g2")
        self.m.on_group_done("g2", done.append)
        self.assertTrue(_wait(lambda: done))
        self.assertEqual(done[0]["failed"], 1)

    def test_events_carry_group(self):
        done = []
        self.m.queue_files([self.info("e.safetensors")], group="g3")
        self.m.on_group_done("g3", done.append)
        self.assertTrue(_wait(lambda: done))
        evs = [d for t, d in EVENTS if t == M.WS_EVENT]
        self.assertTrue(evs)
        self.assertTrue(all(e.get("group") == "g3" for e in evs))
        self.assertIn("completed", [e["status"] for e in evs])
        self.assertIn("queued", [e["status"] for e in evs])


class PauseResume(Base):
    def _pause_midway(self, connections):
        _Handler.delay = 0.04 * connections
        r = self.m.queue_download(self.info("p.safetensors", num_connections=connections))
        dl = r["download_id"]
        self.assertTrue(_wait(lambda: 0 < (self.status_of(dl) or {}).get("progress", 0) < 60))
        self.assertTrue(self.m.pause_download(dl)["success"])
        self.assertTrue(_wait(lambda: (self.status_of(dl) or {}).get("status") == "paused"))
        out = os.path.join(self.dir, "p.safetensors")
        self.assertTrue(os.path.isfile(out + ".resume.json"), "pause must keep the resume state")
        self.assertTrue(os.path.isfile(out + ".part") or os.path.isdir(out + ".parts"))
        return dl, out

    def _resume_and_finish(self, dl, out):
        _Handler.delay = 0.0
        self.assertTrue(self.m.resume_download(dl)["success"])
        self.assertTrue(_wait(lambda: (self.status_of(dl) or {}).get("status") in ("completed", "failed")))
        self.assertEqual(self.status_of(dl)["status"], "completed", self.status_of(dl).get("error"))
        with open(out, "rb") as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), SHA)
        self.assertFalse(os.path.exists(out + ".resume.json"))

    def test_single_connection(self):
        dl, out = self._pause_midway(1)
        self._resume_and_finish(dl, out)

    def test_multi_connection(self):
        dl, out = self._pause_midway(4)
        self._resume_and_finish(dl, out)

    def test_pause_queued_and_cancel_paused(self):
        self.m.max_concurrent = 0  # nothing starts
        dl = self.m.queue_download(self.info("q.safetensors"))["download_id"]
        self.assertTrue(self.m.pause_download(dl)["success"])
        self.assertEqual(self.status_of(dl)["status"], "paused")
        self.assertTrue(self.m.cancel_download(dl))
        self.assertEqual(self.status_of(dl)["status"], "cancelled")

    def test_restart_restores_paused(self):
        dl, out = self._pause_midway(1)
        self.m.shutdown(0.5)
        self.m = M.DownloadManager(max_concurrent=2, history_file=self.hist)
        st = self.status_of(dl)
        self.assertEqual(st["status"], "paused")
        self._resume_and_finish(dl, out)

    def test_interrupted_download_comes_back_paused(self):
        """A restart in the middle (no pause) keeps the partial data and offers Resume."""
        _Handler.delay = 0.08
        dl = self.m.queue_download(self.info("i.safetensors"))["download_id"]
        self.assertTrue(_wait(lambda: 0 < (self.status_of(dl) or {}).get("progress", 0) < 60))
        out = os.path.join(self.dir, "i.safetensors")
        # Simulate a hard kill: snapshot the history file (with its in-flight entry) as it is now.
        with open(self.hist, encoding="utf-8") as f:
            snapshot = f.read()
        part_copy = open(out + ".part", "rb").read()
        resume_copy = open(out + ".resume.json", encoding="utf-8").read()
        self.m.shutdown(0.5)
        with open(self.hist, "w", encoding="utf-8") as f:
            f.write(snapshot)
        with open(out + ".part", "wb") as f:
            f.write(part_copy)
        with open(out + ".resume.json", "w", encoding="utf-8") as f:
            f.write(resume_copy)
        self.m = M.DownloadManager(max_concurrent=2, history_file=self.hist)
        st = self.status_of(dl)
        self.assertEqual(st["status"], "paused")
        self.assertIn("Interrupted", st["error"])
        self._resume_and_finish(dl, out)


class Refusals(Base):
    def test_early_access_403_gets_code_and_deadline(self):
        _Handler.status = 403
        _Handler.body = json.dumps({"error": "Early Access", "deadline": "2099-01-01T00:00:00Z",
                                    "message": "This asset is in Early Access."}).encode()
        with mock.patch.object(M, "_host_kind", return_value="civitai"):
            dl = self.m.queue_download(self.info("ea.safetensors", civitai_model_id=1, civitai_version_id=2))["download_id"]
            self.assertTrue(_wait(lambda: (self.status_of(dl) or {}).get("status") == "failed"))
        st = self.status_of(dl)
        self.assertEqual(st["error_code"], "early_access")
        self.assertTrue(st["deadline"].startswith("2099-01-01"))
        self.assertEqual(st["action"]["kind"], "open_civitai")

    def test_paid_access_answered_as_early_access_is_paid(self):
        _Handler.status = 403
        _Handler.body = b'{"error":"Early Access","message":"This asset is in Early Access."}'
        with mock.patch.object(M, "_host_kind", return_value="civitai"):
            dl = self.m.queue_download(self.info("pay.safetensors", civitai_model_id=1, civitai_version_id=2,
                                                 civitai_version_info={"paidAccess": {"permanent": True}}))["download_id"]
            self.assertTrue(_wait(lambda: (self.status_of(dl) or {}).get("status") == "failed"))
        self.assertEqual(self.status_of(dl)["error_code"], "paid")

    def test_rate_limit_waits_then_retries(self):
        _Handler.status = 429
        _Handler.body = b'{"error":"unusual amount of downloading"}'
        _Handler.headers_extra = {"Retry-After": "1"}
        CD.ChunkDownloader.MAX_ATTEMPTS = 1
        try:
            with mock.patch.object(M, "_host_kind", return_value="civitai"):
                dl = self.m.queue_download(self.info("rl.safetensors"))["download_id"]
                self.assertTrue(_wait(lambda: (self.status_of(dl) or {}).get("status") == "waiting"))
                st = self.status_of(dl)
                self.assertEqual(st["error_code"], "rate_limited")
                self.assertTrue(st["retry_at"])
                _Handler.status = None  # the limit lifts
                self.assertTrue(_wait(lambda: (self.status_of(dl) or {}).get("status") == "completed", 15))
        finally:
            CD.ChunkDownloader.MAX_ATTEMPTS = 6

    def test_hash_mismatch_code(self):
        dl = self.m.queue_download(self.info("h.safetensors", expected_sha256="0" * 64))["download_id"]
        self.assertTrue(_wait(lambda: (self.status_of(dl) or {}).get("status") == "failed"))
        self.assertEqual(self.status_of(dl)["error_code"], "hash_mismatch")

    def test_failure_downloaded_later_is_superseded(self):
        """An older failed / cancelled entry for a file a later entry verified shows as "Downloaded later"."""
        a = os.path.join(self.dir, "a.safetensors")
        b = os.path.join(self.dir, "b.safetensors")
        rec = lambda i, st, path: {"id": i, "status": st, "output_path": path, "filename": os.path.basename(path)}
        with self.m.lock:  # newest first
            self.m.history = [rec("new-ok", "completed", a), rec("old-fail", "failed", a), rec("old-cancel", "cancelled", a),
                              rec("b-fail", "failed", b)]
        hist = {h["id"]: h for h in self.m.get_status()["history"]}
        self.assertTrue(hist["old-fail"].get("superseded"))
        self.assertTrue(hist["old-cancel"].get("superseded"))
        self.assertFalse(hist["b-fail"].get("superseded"), "no later download of b")
        self.assertFalse(hist["new-ok"].get("superseded"))
        self.assertNotIn("output_path", hist["old-fail"], "paths still never reach the UI")

    def test_failure_after_success_is_not_superseded(self):
        """A failure NEWER than the success (e.g. a forced re-download that failed) keeps its Retry."""
        a = os.path.join(self.dir, "a.safetensors")
        with self.m.lock:
            self.m.history = [{"id": "new-fail", "status": "failed", "output_path": a},
                              {"id": "old-ok", "status": "completed", "output_path": a}]
        hist = {h["id"]: h for h in self.m.get_status()["history"]}
        self.assertFalse(hist["new-fail"].get("superseded"))

    def test_real_retry_flow_supersedes(self):
        _Handler.status = 404
        _Handler.body = b'{"error":"File not found"}'
        dl = self.m.queue_download(self.info("r.safetensors"))["download_id"]
        self.assertTrue(_wait(lambda: (self.status_of(dl) or {}).get("status") == "failed"))
        _Handler.status = None
        dl2 = self.m.queue_download(self.info("r.safetensors"))["download_id"]
        self.assertTrue(_wait(lambda: (self.status_of(dl2) or {}).get("status") == "completed"))
        self.assertTrue(self.status_of(dl).get("superseded"))

    def test_disk_usage_in_status(self):
        st = self.m.get_status()
        self.assertIn("disk", st)
        self.assertIn("paused", st)


if __name__ == "__main__":
    unittest.main()
