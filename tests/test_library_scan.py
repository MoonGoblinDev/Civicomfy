"""Civicomfy 2.0 library: scan cache, background scanning, by-hash batching, identification and lookups.

Network-free: Civitai is a fake session. Run with a Python that can import ComfyUI:

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest discover -s tests -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import asyncio
import hashlib
import json
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY = os.environ.get("COMFYUI_PATH", "")
if not COMFY or not os.path.isfile(os.path.join(COMFY, "folder_paths.py")):
    raise unittest.SkipTest("Set COMFYUI_PATH to a ComfyUI checkout to run these tests")

sys.dont_write_bytecode = True
if "civicomfy" not in sys.modules:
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

from civicomfy.library import cache as C  # noqa: E402
from civicomfy.library import identify as I  # noqa: E402
from civicomfy.library import index as LI  # noqa: E402
from civicomfy.library import scan as S  # noqa: E402


def _write(path, data: bytes):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body) if body is not None else ""

    @property
    def ok(self):
        return 200 <= self.status_code < 400

    def json(self):
        return self._body


class FakeCivitai:
    """by-hash/ids, by-hash, model-versions/{id}, models?ids= over a small in-memory catalog."""

    def __init__(self):
        self.versions = {}   # vid -> version object
        self.models = {}     # mid -> model object
        self.calls = []

    def add(self, mid, vid, sha, filename, base="SDXL 1.0", mtype="LORA", primary=True, published="2025-01-01"):
        v = {"id": vid, "modelId": mid, "name": f"v{vid}", "baseModel": base, "publishedAt": published,
             "model": {"name": f"Model {mid}", "type": mtype, "nsfw": False},
             "images": [{"url": f"https://image.civitai.com/x/{vid}.jpeg", "nsfwLevel": 1, "type": "image"}],
             "files": [{"name": filename, "type": "Model", "primary": primary, "hashes": {"SHA256": sha.upper()}}]}
        self.versions[vid] = v
        m = self.models.setdefault(mid, {"id": mid, "name": f"Model {mid}", "type": mtype, "modelVersions": []})
        m["modelVersions"].append({"id": vid, "name": v["name"], "baseModel": base, "publishedAt": published})
        m["modelVersions"].sort(key=lambda x: x["publishedAt"], reverse=True)  # newest first, like the API
        return v

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw.get("json"), kw.get("params")))
        if url.endswith("/by-hash/ids"):
            want = {h.lower() for h in kw["json"]}
            out = []
            for vid, v in sorted(self.versions.items(), reverse=True):  # arbitrary pick: the newest
                for f in v["files"]:
                    h = f["hashes"]["SHA256"].lower()
                    if h in want and h not in {o["hash"].lower() for o in out}:
                        out.append({"modelVersionId": vid, "hash": f["hashes"]["SHA256"]})
            return FakeResponse(200, out)
        if url.endswith("/by-hash"):
            want = {h.lower() for h in kw["json"]}
            return FakeResponse(200, [v for v in self.versions.values()
                                      if any(f["hashes"]["SHA256"].lower() in want for f in v["files"])])
        if "/model-versions/" in url:
            vid = int(url.rsplit("/", 1)[1])
            return FakeResponse(200, self.versions[vid]) if vid in self.versions else FakeResponse(404)
        if url.endswith("/api/v1/models"):
            ids = [int(x) for x in kw["params"]["ids"].split(",")]
            return FakeResponse(200, {"items": [self.models[i] for i in ids if i in self.models]})
        return FakeResponse(404)


class LibBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="civicomfy_lib_")
        self.models = os.path.join(self.tmp, "models")
        self.cache = C.LibraryCache(os.path.join(self.tmp, "library_cache.json"))
        C.set_cache(self.cache)
        self.addCleanup(C.set_cache, None)
        self.roots = [("checkpoints", os.path.join(self.models, "checkpoints")),
                      ("loras", os.path.join(self.models, "loras")),
                      ("text_encoders", os.path.join(self.models, "text_encoders")),
                      ("vae", os.path.join(self.models, "vae"))]
        for _, r in self.roots:
            os.makedirs(r, exist_ok=True)
        p = mock.patch.object(S, "scan_roots", side_effect=lambda folders=None: [
            x for x in self.roots if not folders or x[0] in folders])
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch.object(LI, "_side", {"at": 0.0, "by_hash": {}, "by_version": {}})
        p2.start()
        self.addCleanup(p2.stop)
        p3 = mock.patch.dict(LI._fresh, {"prune": 0.0, "refresh": 0.0, "details": 0.0})
        p3.start()
        self.addCleanup(p3.stop)
        self.civ = FakeCivitai()
        self.events = []

    def scan(self, identify=False, **kw):
        sc = S.Scanner(cache=self.cache, emit=self.events.append)
        with mock.patch.object(I, "get_session", return_value=self.civ):
            sc.start(identify=identify, host="civitai.com", **kw)
            sc.join(60)
        self.assertFalse(sc.is_running())
        return sc


# --------------------------------------------------------------------------------------------------------------
# scanning and the cache
# --------------------------------------------------------------------------------------------------------------
class ScanTests(LibBase):
    def make_fixture(self, n=520):
        files = {}
        for i in range(n):
            folder = "loras" if i % 3 else "checkpoints"
            sub = f"set{i % 7}" if i % 2 else ""
            data = (f"model-{i}-".encode() * 200)[: 1024 + i]
            path = os.path.join(self.models, folder, sub, f"m{i:04d}.safetensors")
            _write(path, data)
            files[path] = _sha(data)
        _write(os.path.join(self.models, "loras", "notes.txt"), b"x" * 4000)         # not a model
        _write(os.path.join(self.models, "loras", "tiny.safetensors"), b"x" * 10)    # too small
        _write(os.path.join(self.models, "loras", ".hidden", "h.safetensors"), b"y" * 4000)
        return files

    def test_scan_500_plus_files_hashes_all_correctly(self):
        files = self.make_fixture()
        sc = self.scan()
        got = {p: r["sha256"] for p, r in self.cache.data["files"].items()}
        self.assertEqual(got, files)
        self.assertEqual(sc.state["done"], len(files))
        self.assertEqual(sc.state["total"], len(files))
        self.assertEqual(sc.state["hashed"], len(files))
        self.assertEqual(sc.state["state"], "idle")
        self.assertTrue(self.events and self.events[-1]["state"] == "idle")
        self.assertEqual({e["state"] for e in self.events}, {"scanning", "idle"})
        self.assertIsNotNone(self.cache.data["last_scan_at"])
        rec = next(r for r in self.cache.data["files"].values() if r["subdir"])
        self.assertRegex(rec["subdir"], r"^set\d$")

    def test_rescan_only_hashes_changed_files(self):
        files = self.make_fixture(60)
        self.scan()
        paths = sorted(files)
        # change two, delete one, add one
        _write(paths[0], b"changed" * 300)
        os.utime(paths[0], ns=(time.time_ns(), time.time_ns() + 5_000_000_000))
        _write(paths[1], b"also changed, longer" * 300)
        os.remove(paths[2])
        new = os.path.join(self.models, "loras", "new.safetensors")
        _write(new, b"new file" * 300)
        hashed = []
        real = S.sha256_file

        def counting(path, *a, **k):
            hashed.append(path)
            return real(path, *a, **k)

        with mock.patch.object(S, "sha256_file", side_effect=counting):
            sc = self.scan()
        self.assertEqual(sorted(hashed), sorted([paths[0], paths[1], new]))
        self.assertNotIn(paths[2], self.cache.data["files"])
        self.assertEqual(self.cache.data["files"][paths[0]]["sha256"], _sha(b"changed" * 300))
        self.assertEqual(sc.state["hashed"], 3)

        hashed.clear()
        with mock.patch.object(S, "sha256_file", side_effect=counting):
            self.scan()
        self.assertEqual(hashed, [])

    def test_cache_persists_and_reloads(self):
        files = self.make_fixture(20)
        self.scan()
        again = C.LibraryCache(self.cache.path)
        self.assertEqual({p: r["sha256"] for p, r in again.data["files"].items()}, files)
        with open(self.cache.path) as fh:
            self.assertEqual(json.load(fh)["schema"], C.SCHEMA)

    def test_corrupt_cache_starts_fresh(self):
        with open(self.cache.path, "w") as fh:
            fh.write("{not json")
        self.assertEqual(C.LibraryCache(self.cache.path).data["files"], {})

    def test_folder_limited_scan_keeps_other_folders(self):
        self.make_fixture(30)
        self.scan()
        n = len(self.cache.data["files"])
        loras_only = [p for p, r in self.cache.data["files"].items() if r["folder"] == "loras"]
        os.remove(loras_only[0])
        self.scan(folders=["loras"])
        self.assertEqual(len(self.cache.data["files"]), n - 1)

    def test_scan_does_not_block_the_event_loop(self):
        self.make_fixture(520)
        big = os.path.join(self.models, "checkpoints", "big.safetensors")
        _write(big, os.urandom(64 * 1024 * 1024))
        sc = S.Scanner(cache=self.cache, emit=self.events.append)

        async def main():
            loop = asyncio.get_running_loop()
            t0 = time.perf_counter()
            started = sc.start(identify=False)
            start_cost = time.perf_counter() - t0
            worst = 0.0
            last = loop.time()
            while sc.is_running():
                await asyncio.sleep(0.005)
                now = loop.time()
                worst = max(worst, now - last - 0.005)
                last = now
            return started, start_cost, worst

        started, start_cost, worst = asyncio.run(main())
        self.assertTrue(started)
        self.assertLess(start_cost, 0.05)
        self.assertLess(worst, 0.25, f"event loop stalled {worst:.3f}s during the scan")
        self.assertEqual(len(self.cache.data["files"]), 521)

    def test_second_start_while_running_rescans_after(self):
        self.make_fixture(200)
        sc = S.Scanner(cache=self.cache, emit=self.events.append)
        self.assertTrue(sc.start(identify=False))
        self.assertFalse(sc.start(identify=False))
        sc.join(60)
        self.assertFalse(sc.is_running())
        self.assertEqual(len(self.cache.data["files"]), 200)

    def test_file_changing_while_hashing_is_not_trusted(self):
        path = os.path.join(self.models, "loras", "moving.safetensors")
        _write(path, b"a" * 5000)
        real = S.sha256_file

        def grow(p, *a, **k):
            digest = real(p, *a, **k)
            with open(p, "ab") as fh:
                fh.write(b"more")
            return digest

        with mock.patch.object(S, "sha256_file", side_effect=grow):
            self.scan()
        self.assertIsNone(self.cache.data["files"][path]["sha256"])
        self.scan()
        self.assertEqual(self.cache.data["files"][path]["sha256"], _sha(b"a" * 5000 + b"more"))


# --------------------------------------------------------------------------------------------------------------
# identification
# --------------------------------------------------------------------------------------------------------------
class IdentifyTests(LibBase):
    def test_by_hash_ids_batches_of_10k(self):
        hashes = [hashlib.sha256(str(i).encode()).hexdigest() for i in range(25_001)]
        I.hash_ids(self.civ, "civitai.com", None, hashes)
        calls = [c for c in self.civ.calls if c[1].endswith("/by-hash/ids")]
        self.assertEqual([len(c[2]) for c in calls], [10_000, 10_000, 5_001])
        self.assertTrue(all(h == h.upper() for h in calls[0][2][:5]))

    def test_by_hash_batches_of_100_and_models_of_100(self):
        I.versions_by_hash(self.civ, "civitai.com", None, ["a" * 64] * 250)
        self.assertEqual([len(c[2]) for c in self.civ.calls if c[1].endswith("/by-hash")], [100, 100, 50])
        self.civ.calls.clear()
        I.models_by_ids(self.civ, "civitai.com", None, list(range(1, 151)))
        self.assertEqual([len(c[3]["ids"].split(",")) for c in self.civ.calls], [100, 50])

    def test_identify_pipeline_and_no_repeat_questions(self):
        a, b, c = b"lora-a" * 300, b"ckpt-b" * 300, b"unknown" * 300
        _write(os.path.join(self.models, "loras", "a.safetensors"), a)
        _write(os.path.join(self.models, "checkpoints", "b.safetensors"), b)
        _write(os.path.join(self.models, "loras", "c.safetensors"), c)
        self.civ.add(10, 100, _sha(a), "a.safetensors")
        self.civ.add(20, 200, _sha(b), "b.safetensors", base="SDXL 1.0", mtype="Checkpoint")
        self.scan(identify=True)
        items = {i["filename"]: i for i in LI.list_files()["items"]}
        self.assertEqual(items["a.safetensors"]["civitai"]["version_id"], 100)
        self.assertEqual(items["a.safetensors"]["civitai"]["name"], "Model 10")
        self.assertEqual(items["b.safetensors"]["civitai"]["type"], "Checkpoint")
        self.assertIsNone(items["c.safetensors"]["civitai"])
        self.assertIsNotNone(self.cache.data["last_identify_at"])

        n = len(self.civ.calls)
        self.scan(identify=True)
        self.assertEqual(len(self.civ.calls), n, "a re-scan asked Civitai again")

        # unmatched hashes are asked again after a week
        h = _sha(c)
        self.cache.data["hash_ids"][h]["checked_at"] -= I.RECHECK_UNMATCHED_SECONDS + 10
        self.scan(identify=True)
        asked = [c2[2] for c2 in self.civ.calls[n:] if c2[1].endswith("/by-hash/ids")]
        self.assertEqual(asked, [[h.upper()]])

    def test_picks_the_right_version_when_a_file_is_reuploaded(self):
        data = b"easy-negative" * 300
        _write(os.path.join(self.models, "loras", "EasyNegative.safetensors"), data)
        self.civ.add(7808, 9208, _sha(data), "easynegative.safetensors", published="2023-02-10")
        self.civ.add(1927692, 2837726, _sha(data), "NoUse.safetensors", published="2026-04-07")
        self.scan(identify=True)
        item = LI.list_files()["items"][0]
        self.assertEqual(item["civitai"]["version_id"], 9208)  # by-hash/ids said 2837726
        # the re-upload's primary file is the same bytes, so that version counts as installed too
        self.assertEqual(set(LI.lookup_versions([9208, 2837726])), {9208, 2837726})

    def test_pick_version_rules(self):
        v1, v2 = {"id": 1}, {"id": 2}
        f_named = {"name": "mine.safetensors", "primary": False, "type": "Model"}
        f_other = {"name": "other.safetensors", "primary": True, "type": "Model"}
        self.assertEqual(I.pick_version([(v1, f_other), (v2, f_named)], ["mine.safetensors"])["id"], 2)
        self.assertEqual(I.pick_version([(v2, f_other), (v1, f_other)], ["x"])["id"], 1)

    def test_sidecar_identifies_without_civitai_match(self):
        data = b"downloaded" * 300
        path = os.path.join(self.models, "loras", "dl.safetensors")
        _write(path, data)
        _write(os.path.join(self.models, "loras", "dl.cminfo.json"),
               json.dumps({"VersionId": 555, "ModelId": 55, "Hashes": {"SHA256": _sha(data).upper()}}).encode())
        self.civ.versions[555] = {"id": 555, "modelId": 55, "name": "v555", "baseModel": "Flux.1 D",
                                  "model": {"name": "Sidecar model", "type": "LORA"}, "files": []}
        self.scan(identify=True)  # by-hash/ids knows nothing about it
        item = LI.list_files()["items"][0]
        self.assertEqual(item["civitai"]["version_id"], 555)
        self.assertEqual(item["civitai"]["name"], "Sidecar model")

    def test_network_failure_is_reported_and_keeps_hashes(self):
        _write(os.path.join(self.models, "loras", "a.safetensors"), b"a" * 3000)

        class Down:
            def request(self, *a, **k):
                import requests
                raise requests.ConnectionError("offline")

        self.civ = Down()
        sc = self.scan(identify=True)
        self.assertIn("identify", sc.state["error"].lower())
        self.assertTrue(self.cache.data["identify_error"])
        self.assertEqual(len(self.cache.data["files"]), 1)


# --------------------------------------------------------------------------------------------------------------
# updates, companions, lookups
# --------------------------------------------------------------------------------------------------------------
class IndexTests(LibBase):
    def setUp(self):
        super().setUp()
        self.old = b"lora-v1" * 300
        _write(os.path.join(self.models, "loras", "style_v1.safetensors"), self.old)
        self.civ.add(30, 301, _sha(self.old), "style_v1.safetensors", published="2025-01-01")
        self.civ.add(30, 302, _sha(b"lora-v2" * 300), "style_v2.safetensors", published="2025-06-01")
        self.civ.add(30, 303, _sha(b"lora-pony" * 300), "style_pony.safetensors", base="Pony",
                     published="2025-09-01")

    def test_update_available_same_base_model(self):
        self.scan(identify=True)
        item = LI.list_files()["items"][0]
        self.assertEqual(item["update_available"]["version_id"], 302)  # not the newer Pony version

    def test_no_update_when_newest_is_installed(self):
        _write(os.path.join(self.models, "loras", "style_v2.safetensors"), b"lora-v2" * 300)
        self.scan(identify=True)
        items = {i["filename"]: i for i in LI.list_files()["items"]}
        self.assertIsNone(items["style_v1.safetensors"]["update_available"])
        self.assertIsNone(items["style_v2.safetensors"]["update_available"])
        self.assertEqual(LI.summary()["updates"], 0)

    def test_missing_companions_from_catalog(self):
        ckpt = b"wan-checkpoint" * 300
        _write(os.path.join(self.models, "checkpoints", "wan.safetensors"), ckpt)
        self.civ.add(40, 400, _sha(ckpt), "wan.safetensors", base="Wan Video 2.2 T2V-A14B", mtype="Checkpoint")
        self.scan(identify=True)
        item = next(i for i in LI.list_files()["items"] if i["filename"] == "wan.safetensors")
        keys = {c["key"] for c in item["missing_companions"]}
        self.assertIn("umt5_xxl", keys)
        enc = next(c for c in item["missing_companions"] if c["key"] == "umt5_xxl")
        self.assertEqual(enc["folder"], "text_encoders")
        self.assertTrue(enc["variant"]["filename"])
        # put the text encoder in place (any variant name counts) and it is no longer missing
        _write(os.path.join(self.models, "text_encoders", enc["variant"]["filename"]), b"enc" * 400)
        self.scan(identify=True)
        item = next(i for i in LI.list_files()["items"] if i["filename"] == "wan.safetensors")
        self.assertNotIn("umt5_xxl", {c["key"] for c in item["missing_companions"]})
        self.assertEqual(LI.list_files(show="missing")["total"], 1)
        # LoRAs never report companions
        self.assertEqual(next(i for i in LI.list_files()["items"]
                              if i["filename"] == "style_v1.safetensors")["missing_companions"], [])

    def test_text_encoder_labelled_checkpoint_needs_nothing(self):
        # Civitai lists Anima's text encoder as a "Checkpoint" with base model "Qwen".
        te = b"qwen-06b" * 300
        _write(os.path.join(self.models, "text_encoders", "qwen_3_06b_base.safetensors"), te)
        self.civ.add(41, 410, _sha(te), "qwen_3_06b_base.safetensors", base="Qwen", mtype="Checkpoint")
        self.scan(identify=True)
        item = next(i for i in LI.list_files()["items"] if i["filename"] == "qwen_3_06b_base.safetensors")
        self.assertEqual(item["missing_companions"], [])

    def test_lookups(self):
        self.scan(identify=True)
        h = _sha(self.old)
        hit = LI.lookup_hashes([h.upper(), "f" * 64, "junk"])
        self.assertEqual(list(hit), [h])
        self.assertEqual(hit[h]["filename"], "style_v1.safetensors")
        self.assertEqual(set(hit[h]), {"path", "folder", "filename", "size"})
        self.assertEqual(set(LI.lookup_versions([301, "302", None, "x"])), {301})
        self.assertEqual(LI.lookup_versions([301])[301]["sha256"], h)
        self.assertEqual(LI.find_by_filename("loras", "STYLE_V1.safetensors")["filename"], "style_v1.safetensors")
        self.assertIsNone(LI.find_by_filename("loras", "nope.safetensors"))
        self.assertTrue(LI.has_scanned())

    def test_lookups_before_scan_use_sidecars(self):
        data = b"sidecar-only" * 300
        path = os.path.join(self.models, "loras", "pre.safetensors")
        _write(path, data)
        _write(os.path.join(self.models, "loras", "pre.cminfo.json"),
               json.dumps({"VersionId": 777, "Hashes": {"SHA256": _sha(data)}}).encode())
        self.assertFalse(LI.has_scanned())
        self.assertEqual(LI.lookup_versions([777])[777]["path"], path)
        self.assertEqual(LI.lookup_hashes([_sha(data)])[_sha(data)]["path"], path)

    def test_add_file_registers_a_download(self):
        self.scan()
        data = b"just downloaded" * 300
        path = os.path.join(self.models, "loras", "fresh.safetensors")
        _write(path, data)
        LI.add_file(path, "loras", _sha(data).upper(), version_id=999)
        self.assertEqual(LI.lookup_versions([999])[999]["path"], path)
        self.assertIn(_sha(data), LI.lookup_hashes([_sha(data)]))

    def test_sha256_for_path_uses_and_fills_the_cache(self):
        data = b"canvas model" * 400
        path = os.path.join(self.models, "checkpoints", "canvas.safetensors")
        _write(path, data)
        self.assertIsNone(LI.sha256_for_path(path, compute=False))
        self.assertEqual(LI.sha256_for_path(path), _sha(data))
        with mock.patch.object(S, "sha256_file", side_effect=AssertionError("hashed again")):
            self.assertEqual(LI.sha256_for_path(path), _sha(data))       # cached by (path, size, mtime)
            self.assertEqual(LI.lookup_hashes([_sha(data)])[_sha(data)]["path"], os.path.abspath(path))
        _write(path, b"changed" * 400)
        os.utime(path, ns=(time.time_ns(), time.time_ns() + 5_000_000_000))
        self.assertIsNone(LI.sha256_for_path(path, compute=False))       # stale entry isn't trusted
        self.assertEqual(LI.sha256_for_path(path), _sha(b"changed" * 400))
        self.assertIsNone(LI.sha256_for_path(os.path.join(self.models, "nope.safetensors")))
        self.scan()  # a scan doesn't re-hash what sha256_for_path already did
        self.assertEqual(self.cache.data["files"][os.path.abspath(path)]["sha256"], _sha(b"changed" * 400))

    def test_list_files_filters_and_cursor(self):
        for i in range(5):
            _write(os.path.join(self.models, "checkpoints", f"c{i}.safetensors"), f"c{i}".encode() * 600)
        self.scan(identify=True)
        page = LI.list_files(limit=4)
        self.assertEqual(len(page["items"]), 4)
        self.assertEqual(page["total"], 6)
        rest = LI.list_files(limit=4, cursor=page["next_cursor"])
        self.assertEqual(len(rest["items"]), 2)
        self.assertIsNone(rest["next_cursor"])
        self.assertEqual(LI.list_files(folder="loras")["total"], 1)
        self.assertEqual(LI.list_files(q="model 30")["total"], 1)       # matches the Civitai name
        self.assertEqual(LI.list_files(q="c3")["total"], 1)
        self.assertEqual(LI.list_files(show="updates")["total"], 1)
        self.assertEqual(LI.list_files(show="unidentified")["total"], 5)
        summ = LI.summary()
        self.assertEqual((summ["files"], summ["identified"]), (6, 1))
        self.assertEqual({f["folder"]: f["files"] for f in summ["folders"]}, {"checkpoints": 5, "loras": 1})


class FreshnessTests(LibBase):
    """The Library never lists files that are gone, and picks up new ones without a manual rescan."""

    def setUp(self):
        super().setUp()
        self.bg = S.Scanner(cache=self.cache, emit=self.events.append)
        p = mock.patch.object(S, "get_scanner", return_value=self.bg)
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch.object(I, "get_session", return_value=self.civ)
        p2.start()
        self.addCleanup(p2.stop)

    def _names(self):
        return sorted(i["filename"] for i in LI.list_files()["items"])

    def test_deleted_file_disappears_without_rescan(self):
        a, b = b"keep" * 600, b"delete me" * 600
        _write(os.path.join(self.models, "loras", "keep.safetensors"), a)
        gone = os.path.join(self.models, "loras", "gone.safetensors")
        _write(gone, b)
        self.civ.add(1, 11, _sha(b), "gone.safetensors")
        self.scan(identify=True)
        self.assertEqual(self._names(), ["gone.safetensors", "keep.safetensors"])
        os.remove(gone)
        LI._fresh["prune"] = 0.0
        self.assertEqual(self._names(), ["keep.safetensors"])
        self.assertEqual(LI.lookup_hashes([_sha(b)]), {})
        self.assertEqual(LI.lookup_versions([11]), {})
        self.assertNotIn(gone, self.cache.data["files"])
        self.assertEqual(LI.summary()["files"], 1)

    def test_lookups_skip_a_file_deleted_moments_ago(self):
        data = b"just deleted" * 400
        path = os.path.join(self.models, "loras", "x.safetensors")
        _write(path, data)
        self.civ.add(2, 22, _sha(data), "x.safetensors")
        self.scan(identify=True)
        LI.list_files()  # prune ran just now, so the next sweep is throttled
        os.remove(path)
        self.assertEqual(LI.lookup_versions([22]), {})
        self.assertEqual(LI.lookup_hashes([_sha(data)]), {})

    def test_unplugged_drive_keeps_hashes(self):
        drive = os.path.join(self.models, "loras", "external")
        _write(os.path.join(drive, "big.safetensors"), b"external" * 600)
        self.scan()
        moved = drive + "-unplugged"
        os.rename(drive, moved)
        LI._fresh["prune"] = 0.0
        self.assertEqual(self._names(), [])                       # hidden while the drive is away
        self.scan()                                               # a full scan doesn't forget it either
        rec = self.cache.data["files"][os.path.join(drive, "big.safetensors")]
        self.assertTrue(rec["offline"])
        self.assertTrue(rec["sha256"])
        os.rename(moved, drive)
        hashed = []
        with mock.patch.object(S, "sha256_file", side_effect=lambda p, *a, **k: hashed.append(p)):
            self.scan()
        self.assertEqual(hashed, [])                              # back, without re-hashing
        self.assertEqual(self._names(), ["big.safetensors"])

    def test_opening_the_library_picks_up_new_files(self):
        _write(os.path.join(self.models, "loras", "old.safetensors"), b"old" * 600)
        self.scan()
        new = os.path.join(self.models, "loras", "new.safetensors")
        _write(new, b"brand new" * 600)
        self.assertTrue(LI.refresh(force=True))
        self.bg.join(30)
        self.assertEqual(self._names(), ["new.safetensors", "old.safetensors"])
        self.assertFalse(LI.refresh())                            # throttled right after
        LI._fresh["prune"] = 0.0
        os.remove(new)
        LI.refresh()
        self.assertEqual(self._names(), ["old.safetensors"])      # gone at once, before any scan

    def test_download_registered_by_version_gets_civitai_details(self):
        self.scan()
        data = b"dreamshaper" * 600
        path = os.path.join(self.models, "checkpoints", "DreamShaper8_pruned.safetensors")
        _write(path, data)
        self.civ.add(4384, 128713, _sha(data), "dreamshaper_8.safetensors", base="SD 1.5", mtype="Checkpoint")
        LI.add_file(path, "checkpoints", _sha(data), version_id=128713)
        self.bg.join(30)
        item = LI.list_files()["items"][0]
        self.assertEqual(item["civitai"]["name"], "Model 4384")
        self.assertEqual(item["civitai"]["version_name"], "v128713")
        self.assertEqual(item["civitai"]["base_model"], "SD 1.5")
        self.assertEqual(item["civitai"]["type"], "Checkpoint")
        self.assertTrue(item["civitai"]["thumbnail"]["url"])
        self.assertTrue(self.civ.calls)
        self.assertFalse(any(c[1].endswith("/by-hash/ids") for c in self.civ.calls))  # no re-identification

    def test_listing_heals_versions_missing_details(self):
        data = b"known by id only" * 300
        path = os.path.join(self.models, "loras", "byid.safetensors")
        _write(path, data)
        self.scan()
        with self.cache.lock:
            self.cache.data["hash_ids"][_sha(data)] = {"version_id": 77, "checked_at": 0, "source": "sidecar"}
            self.cache.touch()
        self.civ.add(7, 77, _sha(data), "byid.safetensors")
        t0 = time.perf_counter()
        LI.list_files()                                           # starts the fetch in the background
        self.assertLess(time.perf_counter() - t0, 1.0)
        self.bg.join(30)
        self.assertEqual(LI.list_files()["items"][0]["civitai"]["name"], "Model 7")


class CardTests(unittest.TestCase):
    def test_paid_and_early_access_from_paid_access(self):
        from civicomfy.api.civitai_account import model_to_card

        def card(pa, **v):
            return model_to_card({"id": 1, "name": "M", "type": "LORA", "modelVersions": [
                {"id": 2, "name": "v", "baseModel": "SDXL 1.0", "availability": "Public", "paidAccess": pa, **v,
                 "files": [{"id": 3, "name": "m.safetensors", "primary": True, "sizeKB": 1024,
                            "hashes": {"SHA256": "AB" * 32}}]}]}, "civitai.com")

        self.assertEqual(card({"permanent": True})["flags"]["paid"], True)
        ea = card({"permanent": False, "endsAt": "2999-01-01T00:00:00Z"})["flags"]
        self.assertEqual((ea["paid"], ea["early_access"]), (False, {"ends_at": "2999-01-01T00:00:00Z"}))
        self.assertIsNone(card({"permanent": False, "endsAt": "2001-01-01T00:00:00Z"})["flags"]["early_access"])
        c = card(None)
        self.assertEqual((c["flags"]["paid"], c["flags"]["early_access"]), (False, None))
        self.assertEqual(c["file"]["sha256"], "ab" * 32)
        self.assertEqual(c["size_bytes"], 1024 * 1024)
        self.assertEqual(c["url"], "https://civitai.com/models/1?modelVersionId=2")
        self.assertTrue(card(None, usageControl="Generation")["flags"]["generation_only"])


if __name__ == "__main__":
    unittest.main()
