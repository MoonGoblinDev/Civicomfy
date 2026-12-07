"""The Create job store (create/jobs.py): persistence, the 200 limit, events, restart handling. Pure Python."""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import json
import os
import sys
import tempfile
import threading
import types
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
_pkg = sys.modules.get("civicomfy") or types.ModuleType("civicomfy")
_pkg.__path__ = [REPO]
sys.modules["civicomfy"] = _pkg
from civicomfy.create import jobs as J  # noqa: E402


class JobStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="civicomfy_jobs_")
        self.path = os.path.join(self.tmp, "create_jobs.json")
        J._reset_for_tests(self.path)
        self.events = []
        J.set_emitter(lambda ev, data: self.events.append((ev, data)))

    def tearDown(self):
        J.set_emitter(None)
        J._reset_for_tests(None)

    def test_create_update_emit_persist(self):
        job = J.create_job("local", {"prompt": "x"})
        self.assertEqual(job.state, "queued")
        J.update_job(job.id, state="generating", progress={"phase": "generating", "done": 3, "total": 20, "label": "s"})
        J.update_job(job.id, state="done", outputs=[{"kind": "image", "filename": "a.png"}])
        self.assertEqual([e[0] for e in self.events], ["civicomfy.create"] * 3)
        self.assertEqual(self.events[-1][1]["state"], "done")
        J.flush()
        data = json.load(open(self.path))
        self.assertEqual(data["jobs"][0]["outputs"][0]["filename"], "a.png")
        J._reset_for_tests(self.path)
        self.assertEqual(J.get_job(job.id).state, "done")

    def test_unknown_fields_rejected(self):
        job = J.create_job("local", {})
        with self.assertRaises(ValueError):
            J.update_job(job.id, colour="red")
        with self.assertRaises(ValueError):
            J.update_job(job.id, state="exploded")
        with self.assertRaises(KeyError):
            J.update_job("nope", state="done")
        with self.assertRaises(ValueError):
            J.create_job("mars", {})

    def test_terminal_state_is_sticky(self):
        job = J.create_job("civitai", {})
        J.update_job(job.id, state="cancelled")
        J.update_job(job.id, state="generating", outputs=[{"kind": "image"}])
        j = J.get_job(job.id)
        self.assertEqual(j.state, "cancelled")
        self.assertEqual(len(j.outputs), 1)

    def test_keeps_newest_200(self):
        ids = []
        for i in range(205):
            j = J.create_job("local", {"i": i})
            ids.append(j.id)
        J.flush()
        self.assertEqual(len(json.load(open(self.path))["jobs"]), 200)
        self.assertIsNone(J.get_job(ids[0]))
        self.assertEqual(J.list_jobs(5)[0].form["i"], 204)

    def test_restart_fails_unfinished_local_jobs(self):
        a = J.create_job("local", {})
        b = J.create_job("civitai", {})
        J.update_job(a.id, state="generating")
        J.update_job(b.id, state="generating")
        J.flush()
        J._reset_for_tests(self.path)
        self.assertEqual(J.get_job(a.id).state, "failed")
        self.assertEqual(J.get_job(a.id).error["code"], "restarted")
        self.assertEqual(J.get_job(b.id).state, "generating")

    def test_list_filter_delete_find(self):
        a = J.create_job("local", {})
        b = J.create_job("civitai", {})
        J.update_job(b.id, remote_id="wf_1")
        self.assertEqual([j.id for j in J.list_jobs(10, "civitai")], [b.id])
        self.assertEqual(J.find_by_remote_id("wf_1").id, b.id)
        self.assertTrue(J.delete_job(a.id))
        self.assertFalse(J.delete_job(a.id))

    def test_corrupt_file_starts_empty(self):
        with open(self.path, "w") as fh:
            fh.write("{not json")
        J._reset_for_tests(self.path)
        self.assertEqual(J.list_jobs(), [])

    def test_thread_safety(self):
        job = J.create_job("local", {})

        def work():
            for i in range(50):
                J.update_job(job.id, progress={"done": i})

        ts = [threading.Thread(target=work) for _ in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(self.events), 1 + 200)


if __name__ == "__main__":
    unittest.main()
