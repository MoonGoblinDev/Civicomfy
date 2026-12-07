"""The Create mode framework (create/modes): registry, dispatch from form / resolve / graph_builder, the Upscale mode,
and output kinds. Pure Python (no ComfyUI, no network)."""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import asyncio
import os
import sys
import types
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
_pkg = sys.modules.get("civicomfy") or types.ModuleType("civicomfy")
_pkg.__path__ = [REPO]
sys.modules["civicomfy"] = _pkg
from civicomfy.create import form as F  # noqa: E402
from civicomfy.create import graph_builder as GB  # noqa: E402
from civicomfy.create import modes as M  # noqa: E402
from civicomfy.create import resolve as R  # noqa: E402
from civicomfy.create import local_runner as L  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_create_resolve import FakeEnv  # noqa: E402

IMG = {"filename": "a.png", "subfolder": "", "type": "input"}


def fake_mode(**over):
    m = types.ModuleType("fake_mode")
    m.MODE = {"id": "fake", "label": "Fake", "order": 90, "operations": [{"id": "make", "label": "Make"}],
              "ecosystems": [{"id": "e1", "label": "E1", "targets": {"local": True, "civitai": False},
                              "civitai_why": "E1 is local only."}],
              "form_fields": [{"key": "prompt", "kind": "prompt", "label": "Prompt"}], "output_kinds": ["audio"]}
    m.default_form = lambda eco=None: {"type": "fake", "ecosystem": "e1", "prompt": "", "seed": None}

    def normalize(raw, target="local"):
        f = m.default_form()
        f["prompt"] = str(raw.get("prompt") or "")
        return f, ([] if f["prompt"] else [{"field": "prompt", "message": "Write something."}])
    m.normalize = normalize
    m.resolve_files = lambda form, env: {"files": [{"name": "w", "role": "diffusion_model", "folder": "diffusion_models",
                                                    "filename": "w.safetensors", "size": 10, "state": "download",
                                                    "source": "hf", "load_name": "w.safetensors",
                                                    "download": {"source": "catalog", "variant_id": "x"}}],
                                         "plan": {"unet": "w.safetensors"}, "blockers": []}

    def build_graph(form, plan):
        from civicomfy.create.templates import Graph
        g = Graph()
        u = g.add("UNETLoader", unet_name=plan["unet"], weight_dtype="default")
        s = g.add("SaveAudio", audio=Graph.o(u), filename_prefix="x")
        return {"prompt": g.nodes, "output_nodes": [s]}
    m.build_graph = build_graph
    m.to_orchestration = lambda form: {"step": {"$type": "fakeGen", "input": {"prompt": form["prompt"]}}}
    for k, v in over.items():
        setattr(m, k, v)
    return m


class Registry(unittest.TestCase):
    def setUp(self):
        M.register(fake_mode())
        self.addCleanup(M.unregister, "fake")

    def test_types_and_schema(self):
        ids = [t["id"] for t in M.types()]
        self.assertEqual(ids, ["image", "video", "audio", "3d", "upscale", "background"])
        up = next(t for t in M.types() if t["id"] == "upscale")
        self.assertTrue(up["available"])
        self.assertIn("fake", [m["id"] for m in M.schema()])
        s = F.schema()
        self.assertEqual(s["types"][0]["id"], "image")
        self.assertIn("upscale", [m["id"] for m in s["modes"]])

    def test_incomplete_mode_rejected(self):
        bad = fake_mode()
        del bad.build_graph
        with self.assertRaises(ValueError):
            M.register(bad)

    def test_dispatch_normalize_and_defaults(self):
        f = F.default_form(type_id="fake")
        self.assertEqual((f["type"], f["ecosystem"]), ("fake", "e1"))
        n, p = F.normalize({"type": "fake", "prompt": "hi"})
        self.assertEqual((n["type"], n["prompt"], p), ("fake", "hi", []))
        n, p = F.normalize({"type": "nope"})
        self.assertEqual(p[0]["field"], "type")

    def test_dispatch_target_support_and_orchestration(self):
        n, _ = F.normalize({"type": "fake", "prompt": "hi"})
        t = F.target_support(n)
        self.assertEqual((t["local"][0], t["civitai"]), (True, (False, "E1 is local only.")))
        o = F.to_orchestration(n)
        self.assertEqual(o["step"]["$type"], "fakeGen")
        self.assertEqual((o["images"], o["unsupported"], o["workflow"]["tags"]), ([], [], ["civicomfy"]))

    def test_dispatch_resolve(self):
        res = asyncio.run(R.resolve({"type": "fake", "prompt": "hi"}, "local",
                                    FakeEnv(nodes={"UNETLoader", "SaveAudio"})))
        self.assertTrue(res["can_run"]["local"])
        self.assertEqual(res["plan"], {"unet": "w.safetensors"})
        self.assertEqual(res["output_kinds"], ["audio"])
        self.assertEqual(res["download_bytes"], 10)
        self.assertEqual(res["download_files"][0]["download"], {"source": "catalog", "variant_id": "x"})
        res = asyncio.run(R.resolve({"type": "fake", "prompt": "hi"}, "local", FakeEnv(nodes={"UNETLoader"})))
        self.assertEqual(res["missing_nodes"], [{"class": "SaveAudio", "pack": None}])
        self.assertFalse(res["can_run"]["local"])
        res = asyncio.run(R.resolve({"type": "fake", "prompt": "hi"}, "civitai", FakeEnv()))
        self.assertFalse(res["can_run"]["civitai"])
        self.assertTrue(any(b["code"] == "not_civitai" for b in res["blockers"]))

    def test_dispatch_build(self):
        n, _ = F.normalize({"type": "fake", "prompt": "hi"})
        built = GB.build(n, {"unet": "w.safetensors"})
        self.assertEqual(built["output_nodes"], ["2"])
        self.assertEqual(built["output_node"], "2")

    def test_broken_resolve_files_is_a_blocker(self):
        M.register(fake_mode(resolve_files=lambda form, env: 1 / 0))
        res = asyncio.run(R.resolve({"type": "fake", "prompt": "hi"}, "local", FakeEnv()))
        self.assertFalse(res["can_run"]["local"])
        self.assertTrue(any(b["code"] == "mode" for b in res["blockers"]))

    def test_async_resolve_files(self):
        async def rf(form, env):
            return {"files": [], "plan": {"unet": "w.safetensors"}}
        M.register(fake_mode(resolve_files=rf))
        res = asyncio.run(R.resolve({"type": "fake", "prompt": "hi"}, "local", FakeEnv(nodes={"UNETLoader", "SaveAudio"})))
        self.assertTrue(res["can_run"]["local"])


class UpscaleMode(unittest.TestCase):
    def test_upscale_type(self):
        f, p = F.normalize({"type": "upscale"})
        self.assertEqual(p[0]["field"], "image")
        f, p = F.normalize({"type": "upscale", "image": IMG})
        self.assertEqual(p, [])
        res = asyncio.run(R.resolve(f, "local", FakeEnv(nodes={"UpscaleModelLoader", "LoadImage",
                                                                "ImageUpscaleWithModel", "SaveImage"})))
        self.assertTrue(res["can_run"]["local"])
        self.assertEqual(res["files"][0]["filename"], "RealESRGAN_x4plus.safetensors")
        built = GB.build(f, res["plan"])
        self.assertEqual([n["class_type"] for n in built["prompt"].values()],
                         ["UpscaleModelLoader", "LoadImage", "ImageUpscaleWithModel", "SaveImage"])
        o = F.to_orchestration(F.normalize({"type": "upscale", "image": IMG}, "civitai")[0])
        self.assertEqual(o["step"]["$type"], "imageUpscaler")
        self.assertEqual(o["images"], [{"path": ["input", "image"], "image": IMG}])
        self.assertIn("civicomfy", o["workflow"]["tags"])


class OutputKinds(unittest.TestCase):
    def test_kinds_from_ui_payloads(self):
        outs = L.outputs_from_ui({"images": [{"filename": "v_00001_.mp4", "subfolder": "video", "type": "output"}],
                                  "animated": [True]})
        self.assertEqual((outs[0]["kind"], outs[0]["format"]), ("video", "mp4"))
        outs = L.outputs_from_ui({"audio": [{"filename": "a.flac", "subfolder": "", "type": "output"}]})
        self.assertEqual(outs[0]["kind"], "audio")
        outs = L.outputs_from_ui({"result": ["3d/mesh_00001_.glb", {"camera": 1}, None]})
        self.assertEqual((outs[0]["kind"], outs[0]["subfolder"], outs[0]["filename"]), ("3d", "3d", "mesh_00001_.glb"))
        outs = L.outputs_from_ui({"images": [{"filename": "anim.webp", "subfolder": "", "type": "output"}], "animated": [True]})
        self.assertEqual(outs[0]["kind"], "video")

    def test_count_label(self):
        self.assertEqual(L.count_label([{"kind": "video"}]), "1 video")
        self.assertEqual(L.count_label([{"kind": "image"}, {"kind": "image"}, {"kind": "audio"}]),
                         "2 images · 1 audio clip")


class AlwaysSaved(unittest.TestCase):
    def test_every_form_saves_to_the_output_folder(self):
        for mid in ("video", "audio", "3d", "upscale", "background"):
            mode = M.get(mid)
            if mode is not None:
                with self.subTest(mode=mid):
                    self.assertIs(M.normalize(mode, {"save_to_output": False})[0]["save_to_output"], True)
        f = F.default_form("sdxl")
        f.update(prompt="x", save_to_output=False)
        self.assertIs(F.normalize(f, "local")[0]["save_to_output"], True)


if __name__ == "__main__":
    unittest.main()
