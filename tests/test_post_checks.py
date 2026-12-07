"""Tests for server/routes/Post.py (session D): PNG chunk checks, the 1 MB workflow cap, the 10 MB upload limit
(convert), path confinement and the upload -> create_post sequence against a fake MCP client. No network.

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest tests.test_post_checks -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import io
import json
import os
import random
import sys
import tempfile
import types
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY = os.environ.get("COMFYUI_PATH", "")
if not COMFY or not os.path.isfile(os.path.join(COMFY, "folder_paths.py")):
    raise unittest.SkipTest("Set COMFYUI_PATH to a ComfyUI checkout to run these tests")
from PIL import Image  # noqa: E402
from PIL.PngImagePlugin import PngInfo  # noqa: E402


def setUpModule():
    """Set up ComfyUI here, not at import: test_helpers must get its own folder_paths base when it loads first."""
    global MCPError, P, folder_paths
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
    from civicomfy.api.civitai_mcp import MCPError  # noqa: E402
    from civicomfy.server.routes import Post as P  # noqa: E402



def png(size=(64, 64), prompt=None, workflow=None, noise=False):
    if noise:
        rnd = random.Random(1)
        im = Image.frombytes("RGB", size, bytes(rnd.getrandbits(8) for _ in range(size[0] * size[1] * 3)))
    else:
        im = Image.new("RGB", size, (20, 40, 60))
    info = PngInfo()
    if prompt is not None:
        info.add_text("prompt", json.dumps(prompt))
    if workflow is not None:
        info.add_text("workflow", json.dumps(workflow))
    buf = io.BytesIO()
    im.save(buf, format="PNG", pnginfo=info, compress_level=0)
    return buf.getvalue()


PROMPT = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "a.safetensors"}}}
UI = {"nodes": [], "links": []}


class CheckTests(unittest.TestCase):
    def test_good_png(self):
        r = P.check_bytes(png(prompt=PROMPT, workflow=UI), "a.png")
        self.assertTrue(r["ok"])
        self.assertTrue(r["has_prompt"] and r["has_workflow"])
        self.assertFalse(r["workflow_too_big"])
        self.assertEqual(r["warnings"], [])
        self.assertEqual((r["width"], r["height"]), (64, 64))

    def test_no_metadata(self):
        r = P.check_bytes(png(), "a.png")
        self.assertTrue(r["ok"])
        self.assertEqual([w["code"] for w in r["warnings"]], ["no_metadata"])

    def test_workflow_too_big(self):
        big = {"nodes": [{"id": i, "type": "Note", "widgets_values": ["x" * 2000]} for i in range(600)], "links": []}
        r = P.check_bytes(png(prompt=PROMPT, workflow=big), "a.png")
        self.assertTrue(r["workflow_too_big"])
        self.assertIn("workflow_too_big", [w["code"] for w in r["warnings"]])
        data, notes = P.prepare_upload(png(prompt=PROMPT, workflow=big), strip_workflow=False)
        self.assertTrue(notes["stripped"])
        text = Image.open(io.BytesIO(data)).text
        self.assertNotIn("workflow", text)
        self.assertIn("prompt", text)

    def test_strip_on_request(self):
        data, notes = P.prepare_upload(png(prompt=PROMPT, workflow=UI), strip_workflow=True)
        self.assertTrue(notes["stripped"])
        self.assertNotIn("workflow", Image.open(io.BytesIO(data)).text)
        data, notes = P.prepare_upload(png(prompt=PROMPT, workflow=UI), strip_workflow=False)
        self.assertFalse(notes["stripped"])
        self.assertIn("workflow", Image.open(io.BytesIO(data)).text)

    def test_over_10mb_converts(self):
        big = png(size=(2200, 1700), prompt=PROMPT, noise=True)
        self.assertGreater(len(big), P.MAX_UPLOAD_BYTES)
        r = P.check_bytes(big, "big.png")
        self.assertTrue(r["ok"])
        self.assertIn("will_convert", [w["code"] for w in r["warnings"]])
        data, notes = P.prepare_upload(big, strip_workflow=False)
        self.assertLessEqual(len(data), P.MAX_UPLOAD_BYTES)
        self.assertEqual(notes["converted"], "jpeg")

    def test_not_an_image(self):
        r = P.check_bytes(b"hello", "x.png")
        self.assertFalse(r["ok"])
        self.assertEqual(r["warnings"][0]["code"], "not_an_image")

    def test_resolve_file_confined(self):
        out = folder_paths.get_output_directory()
        os.makedirs(out, exist_ok=True)
        path = os.path.join(out, "civicomfy_test_post.png")
        with open(path, "wb") as fh:
            fh.write(png())
        try:
            self.assertEqual(os.path.realpath(P.resolve_file({"filename": "civicomfy_test_post.png", "type": "output"})),
                             os.path.realpath(path))
            for bad in ({"filename": "../x.png", "type": "output"}, {"filename": "a.png", "subfolder": "../..",
                                                                     "type": "output"},
                        {"filename": "a.png", "type": "models"}, {"filename": "", "type": "output"}):
                with self.assertRaises(P.PostError):
                    P.resolve_file(bad)
            with self.assertRaises(P.PostError) as cm:
                P.resolve_file({"filename": "missing_zz.png", "type": "output"})
            self.assertEqual(cm.exception.code, "file_missing")
        finally:
            os.unlink(path)

    def test_tags(self):
        self.assertEqual(P._clean_tags(["#Portrait", "portrait", " cinematic ", 3, ""]), ["Portrait", "cinematic"])


class BookmarkStateTests(unittest.TestCase):
    def test_state(self):
        import requests

        class R:
            def __init__(self, status, items):
                self.status_code, self._items, self.text = status, items, ""

            def json(self):
                return {"items": self._items}
        saved = requests.get
        try:
            requests.get = lambda url, params=None, headers=None, timeout=None: R(200, [{"id": params["ids"]}] if params["ids"] == 7 else [])
            self.assertTrue(P.bookmark_state("k", 7))
            self.assertFalse(P.bookmark_state("k", 8))
            requests.get = lambda *a, **k: R(403, [])
            with self.assertRaises(P.PostError) as cm:
                P.bookmark_state("k", 7)
            self.assertEqual(cm.exception.code, "forbidden_scope")
        finally:
            requests.get = saved


def tiny_mp4(meta=None):
    import av
    import numpy
    buf = io.BytesIO()
    c = av.open(buf, mode="w", format="mp4", options={"movflags": "use_metadata_tags"})
    for k, v in (meta or {}).items():
        c.metadata[k] = v
    st = c.add_stream("mpeg4", rate=8)
    st.width, st.height, st.pix_fmt = 64, 48, "yuv420p"
    for i in range(4):
        for pkt in st.encode(av.VideoFrame.from_ndarray(numpy.full((48, 64, 3), i * 50, dtype="uint8"),
                                                        format="rgb24")):
            c.mux(pkt)
    for pkt in st.encode():
        c.mux(pkt)
    c.close()
    return buf.getvalue()


class MediaPostTests(unittest.TestCase):
    def test_check_video(self):
        r = P.check_bytes(tiny_mp4({"prompt": json.dumps(PROMPT), "workflow": json.dumps(UI)}), "clip.mp4")
        self.assertTrue(r["ok"])
        self.assertEqual((r["kind"], r["format"], r["width"], r["height"]), ("video", "mp4", 64, 48))
        self.assertTrue(r["has_prompt"] and r["has_workflow"])
        bare = P.check_bytes(tiny_mp4(), "clip.mp4")
        self.assertEqual([w["code"] for w in bare["warnings"]], ["no_metadata"])

    def test_video_posted_by_blob_url(self):
        class Blobs:
            def __init__(self):
                self.names = []

            def upload_blob(self, data, name):
                self.names.append(name)
                return {"url": "https://o/clip.mp4", "available": True}
        m, b = FakeMCP(), Blobs()
        res = P.do_post(m, [("clip.mp4", tiny_mp4()), ("a.png", png())], "T", None, [], None, False, False, b)
        self.assertEqual(b.names, ["clip.mp4"])
        args = m.calls[-1][1]
        self.assertEqual(args["images"][0], {"url": "https://o/clip.mp4", "type": "video", "width": 64, "height": 48})
        self.assertIn("uuid", args["images"][1])
        self.assertEqual([c[0] for c in m.calls], ["upload_image", "create_post"])  # only the PNG via upload_image
        self.assertEqual(res["files"][0]["kind"], "video")
        with self.assertRaises(MCPError):
            P.do_post(FakeMCP(), [("song.mp3", b"ID3")], None, None, [], None, False, False, None)


class FakeMCP:
    def __init__(self, who=None, fail=None):
        self.calls = []
        self.who = who or {"username": "me", "isOnboarded": True, "muted": False}
        self.fail = fail

    def require_can_write(self):
        if self.who.get("muted"):
            raise MCPError("muted", "muted")
        return self.who

    def call(self, tool, args):
        self.calls.append((tool, args))
        if self.fail == tool:
            raise MCPError("tool_error", "nope")
        if tool == "upload_image":
            return {"uuid": f"u{len(self.calls)}", "width": 64, "height": 64}
        if tool == "create_post":
            return {"id": 77, "imageIds": [1, 2]}
        return {}


class DoPostTests(unittest.TestCase):
    def test_sequence(self):
        m = FakeMCP()
        res = P.do_post(m, [("a.png", png(prompt=PROMPT, workflow=UI)), ("b.png", png())], "Title", "Desc",
                        ["portrait"], 123, False, False)
        self.assertEqual([c[0] for c in m.calls], ["upload_image", "upload_image", "create_post"])
        args = m.calls[-1][1]
        self.assertEqual(args["images"], [{"uuid": "u1", "width": 64, "height": 64},
                                          {"uuid": "u2", "width": 64, "height": 64}])
        self.assertEqual((args["title"], args["detail"], args["tags"], args["modelVersionId"], args["publish"]),
                         ("Title", "Desc", ["portrait"], 123, False))
        self.assertEqual(res, {"post_id": 77, "url": "https://civitai.com/posts/77", "published": False,
                               "username": "me", "image_ids": [1, 2],
                               "files": [{"filename": "a.png", "converted": None, "stripped": False},
                                         {"filename": "b.png", "converted": None, "stripped": False}]})

    def test_muted_stops_before_upload(self):
        m = FakeMCP(who={"muted": True})
        with self.assertRaises(MCPError):
            P.do_post(m, [("a.png", png())], None, None, [], None, True, False)
        self.assertEqual(m.calls, [])

    def test_upload_failure(self):
        m = FakeMCP(fail="upload_image")
        with self.assertRaises(MCPError):
            P.do_post(m, [("a.png", png())], None, None, [], None, True, False)
        self.assertNotIn("create_post", [c[0] for c in m.calls])


if __name__ == "__main__":
    unittest.main()
