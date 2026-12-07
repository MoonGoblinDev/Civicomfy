"""Video mode (create/modes/video.py): golden graphs per ecosystem and operation, the recipes against ComfyUI's
official templates, frame counts, form rules and the Civitai videoGen bodies. Pure Python; the template test needs the
comfyui_workflow_templates_json package (it comes with ComfyUI) and is skipped without it.

    CIVICOMFY_UPDATE_GOLDEN=1 python -m unittest tests.test_create_video     # after an intended change
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import asyncio
import json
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
from civicomfy.create import resolve as R  # noqa: E402
from civicomfy.create.modes import video as V  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_create_resolve import FakeEnv  # noqa: E402
from test_create_templates import TDIR, Flat  # noqa: E402

GOLDEN = os.path.join(REPO, "tests", "golden")
UPDATE = os.environ.get("CIVICOMFY_UPDATE_GOLDEN") == "1"
IMG = {"filename": "start.png", "subfolder": "", "type": "input"}


def build(eco, op=V.T2V, **over):
    raw = {"type": "video", "ecosystem": eco, "operation": op, "prompt": "a red fox running through snow", "seed": 7}
    if op in (V.I2V, V.FLF):
        raw["image"] = IMG
    if op == V.FLF:
        raw["end_image"] = dict(IMG, filename="last.png")
    raw.update(over)
    res = asyncio.run(R.resolve(raw, "local", FakeEnv(hf_token=True, nodes=None)))
    assert res["plan"], res["blockers"]
    form = dict(res["form"], seed=7)
    return form, GB.build(form, res["plan"])["prompt"]


CASES = [(e["id"], op) for e in V.ECOSYSTEMS if not e.get("hosted") for op in e["operations"]]
OPTIONAL = [("ltx23", V.T2V, {"enhance_prompt": True}), ("ltx23", V.I2V, {"enhance_prompt": True}),
            ("ltx25", V.T2V, {"enhance_prompt": True}), ("ltx25", V.I2V, {"enhance_prompt": True}),
            ("hunyuan_video15", V.T2V, {"super_resolution": True}), ("hunyuan_video15", V.I2V, {"super_resolution": True})]


class Goldens(unittest.TestCase):
    def test_goldens(self):
        for eco, op in CASES:
            with self.subTest(eco=eco, op=op):
                _, prompt = build(eco, op)
                path = os.path.join(GOLDEN, f"video_{eco}_{op}.json")
                if UPDATE or not os.path.exists(path):
                    with open(path, "w", encoding="utf-8") as fh:
                        json.dump(prompt, fh, indent=1, ensure_ascii=False, sort_keys=True)
                        fh.write("\n")
                with open(path, encoding="utf-8") as fh:
                    self.assertEqual(json.loads(json.dumps(prompt)), json.load(fh))

    def test_optional_goldens(self):
        for eco, op, extra in OPTIONAL:
            with self.subTest(eco=eco, op=op, extra=extra):
                _, prompt = build(eco, op, **extra)
                name = "_".join(k for k in extra)
                path = os.path.join(GOLDEN, f"video_{eco}_{op}_{name}.json")
                if UPDATE or not os.path.exists(path):
                    with open(path, "w", encoding="utf-8") as fh:
                        json.dump(prompt, fh, indent=1, ensure_ascii=False, sort_keys=True)
                        fh.write("\n")
                with open(path, encoding="utf-8") as fh:
                    self.assertEqual(json.loads(json.dumps(prompt)), json.load(fh))

    def test_optional_steps_off_by_default_and_local_only(self):
        _, p = build("ltx23")
        self.assertFalse(any(n["class_type"] == "TextGenerateLTX2Prompt" for n in p.values()))
        _, p = build("hunyuan_video15")
        self.assertFalse(any(n["class_type"] == "HunyuanVideo15SuperResolution" for n in p.values()))
        f, _ = F.normalize({"type": "video", "ecosystem": "ltx23", "prompt": "x", "enhance_prompt": True}, "civitai")
        self.assertFalse(f["enhance_prompt"])
        _, p = build("hunyuan_video15", super_resolution=True)
        saves = [n["inputs"]["filename_prefix"] for n in p.values() if n["class_type"] == "SaveVideo"]
        self.assertEqual(saves, ["Civicomfy/video", "Civicomfy/video_1080p"])

    def test_well_formed(self):
        for eco, op in CASES:
            with self.subTest(eco=eco, op=op):
                _, p = build(eco, op)
                for nid, n in p.items():
                    for k, v in n["inputs"].items():
                        if isinstance(v, list):
                            self.assertIn(v[0], p, (eco, op, nid, k))
                self.assertEqual(sum(1 for n in p.values() if n["class_type"] == "SaveVideo"), 1)
                if op == V.I2V:
                    self.assertTrue(any(n["class_type"] == "LoadImage" for n in p.values()))

    def test_loras_and_audio(self):
        lora = [{"source": "local", "type": "lora", "folder": "loras", "filename": "style.safetensors", "strength": 0.6}]
        env = FakeEnv(hf_token=True, nodes=None, installed=[("loras", "style.safetensors")])
        res = asyncio.run(R.resolve({"type": "video", "ecosystem": "wan22_a14b", "prompt": "x", "resources": lora},
                                    "local", env))
        p = GB.build(res["form"], res["plan"])["prompt"]
        self.assertEqual(sum(1 for n in p.values() if n["class_type"] == "LoraLoaderModelOnly"), 2)  # both experts
        _, p = build("ltx23", generate_audio=False)
        cv = next(n for n in p.values() if n["class_type"] == "CreateVideo")
        self.assertNotIn("audio", cv["inputs"])
        _, p = build("ltx23")
        cv = next(n for n in p.values() if n["class_type"] == "CreateVideo")
        self.assertIn("audio", cv["inputs"])


class FormRules(unittest.TestCase):
    def test_frames(self):
        wan = V.ecosystem("wan22_a14b")
        self.assertEqual(V.frames_for(wan, 5, 16), 81)
        self.assertEqual(V.frames_for(V.ecosystem("wan21_1_3b"), 2, 16), 33)
        self.assertEqual(V.frames_for(V.ecosystem("ltx23"), 5, 25), 126)   # LTX-2.x: seconds × fps + 1
        self.assertEqual(V.frames_for(V.ecosystem("ltxv"), 4, 24), 97)     # 8k + 1
        self.assertEqual((V.frames_for(wan, 3, 16) - 1) % 4, 0)

    def test_normalize(self):
        f, p = F.normalize({"type": "video", "ecosystem": "wan21_1_3b", "operation": V.I2V, "prompt": "x"})
        self.assertEqual(f["operation"], V.T2V)
        self.assertEqual(p[0]["field"], "operation")
        f, p = F.normalize({"type": "video", "ecosystem": "wan22_5b", "operation": V.I2V, "prompt": "x"})
        self.assertEqual(p[0]["field"], "image")
        f, p = F.normalize({"type": "video", "ecosystem": "ltx2", "prompt": "x", "duration": 99, "fps": 7,
                            "size": "720x1280"})
        self.assertEqual((f["duration"], f["fps"], f["width"], f["height"], f["frames"]), (5, 24, 720, 1280, 121))
        f, _ = F.normalize({"type": "video", "ecosystem": "hunyuan_video", "prompt": "x", "negative_prompt": "no"})
        self.assertEqual(f["negative_prompt"], "")

    def test_targets(self):
        f, _ = F.normalize({"type": "video", "ecosystem": "ltxv", "prompt": "x"})
        self.assertEqual(F.target_support(f)["civitai"][0], False)
        f, _ = F.normalize({"type": "video", "ecosystem": "wan22_5b", "prompt": "x"})
        self.assertEqual(F.target_support(f), {"local": (True, None), "civitai": (True, None)})


class Orchestration(unittest.TestCase):
    def orch(self, eco, op=V.T2V, **over):
        raw = {"type": "video", "ecosystem": eco, "operation": op, "prompt": "a fox", "seed": 5, **over}
        if op == V.I2V:
            raw["image"] = IMG
        return F.to_orchestration(F.normalize(raw, "civitai")[0])

    def test_wan(self):
        o = self.orch("wan22_5b", V.I2V)
        i = o["step"]["input"]
        self.assertEqual((o["step"]["$type"], i["engine"], i["version"], i["provider"], i["operation"]),
                         ("videoGen", "wan", "v2.2-5b", "fal", "image-to-video"))
        self.assertEqual((i["resolution"], i["aspectRatio"], i["images"]), ("720p", "16:9", [None]))
        self.assertEqual(o["images"], [{"path": ["input", "images", 0], "image": IMG}])
        self.assertIn("civicomfy", o["workflow"]["tags"])
        self.assertEqual((i["enhancePrompt"], i["numInferenceSteps"]), (False, 20))
        i = self.orch("wan21_1_3b")["step"]["input"]
        self.assertEqual((i["provider"], i["width"], i["height"]), ("civitai", 832, 480))
        self.assertNotIn("operation", i)
        # 2.2 14B on Civitai's comfy workers: priced per pixel per step, so width / height / fps / steps are explicit
        i = self.orch("wan22_a14b", size="832x480", duration=5)["step"]["input"]
        self.assertEqual({k: i[k] for k in ("provider", "width", "height", "duration", "fps", "steps", "cfgScale", "shift")},
                         {"provider": "comfy", "width": 832, "height": 480, "duration": 5, "fps": 16, "steps": 20,
                          "cfgScale": 3.5, "shift": 5.0})
        self.assertFalse({"operation", "resolution", "aspectRatio", "enablePromptExpansion"} & set(i))

    def test_ltx_and_hunyuan(self):
        i = self.orch("ltx23", duration=3)["step"]["input"]
        self.assertEqual((i["engine"], i["model"], i["operation"], i["duration"], i["fps"], i["generateAudio"]),
                         ("ltx2.3", "22b-dev", "createVideo", 3, 24, True))   # 25 fps isn't offered on Civitai
        i = self.orch("hunyuan_video")["step"]["input"]
        self.assertEqual((i["engine"], i["steps"], i["cfgScale"]), ("hunyuan", 20, 6.0))

    def test_cheapest_ltx23_clip(self):
        # D's live test: 1280×720, 3 s, 24 fps, 8 steps on LTX-2.3 distilled (32 Buzz by the documented price).
        i = self.orch("ltx23_distilled", size="1280x720", duration=3, fps=24, steps=8)["step"]["input"]
        self.assertEqual((i["engine"], i["model"], i["width"], i["height"], i["duration"], i["fps"], i["numInferenceSteps"]),
                         ("ltx2.3", "22b-distilled", 1280, 720, 3, 24, 8))
        self.assertIn("generateAudio", i)

    def test_civitai_ranges(self):
        i = self.orch("ltx23", duration=1, fps=25, steps=2)["step"]["input"]
        self.assertEqual((i["duration"], i["fps"], i["numInferenceSteps"]), (3, 24, 8))
        i = self.orch("ltx2", duration=4)["step"]["input"]
        self.assertEqual(i["duration"], 3)
        f, _ = F.normalize({"type": "video", "ecosystem": "ltx23", "prompt": "x", "fps": 25, "duration": 1})
        self.assertEqual((f["fps"], f["duration"]), (25, 1))   # here, any length and 25 fps are fine

    def test_lora_without_air_is_unsupported(self):
        o = self.orch("ltx2", resources=[{"source": "civitai", "type": "lora", "version_id": 9, "name": "Style"}])
        self.assertTrue(o["unsupported"])
        o = self.orch("ltx2", resources=[{"source": "civitai", "type": "lora", "version_id": 9, "air": "urn:a", "strength": 0.5}])
        self.assertEqual(o["step"]["input"]["loras"], {"urn:a": 0.5})

    def test_local_only_raises(self):
        with self.assertRaises(ValueError):
            V.to_orchestration(F.normalize({"type": "video", "ecosystem": "ltxv", "prompt": "x"})[0])


@unittest.skipUnless(TDIR, "ComfyUI's workflow templates package isn't installed")
class HostedFamilies(unittest.TestCase):
    """Civitai-only families (create/modes/video_hosted.py): forms, target support and videoGen bodies."""
    IMGS = [{"filename": f"ref{i}.png", "subfolder": "", "type": "input"} for i in range(12)]

    def raw(self, eco, op, **over):
        e = V.ecosystem(eco)
        raw = {"type": "video", "ecosystem": eco, "operation": op, "prompt": "a lighthouse in a storm"}
        if op in (V.I2V, V.FLF):
            raw["image"] = IMG
        if op == V.FLF:
            raw["end_image"] = dict(IMG, filename="end.png")
        if op == V.REF:
            raw["reference_images"] = self.IMGS[:max(e["min_reference_images"], 1)]
        raw.update(over)
        return raw

    def body(self, eco, op=V.T2V, **over):
        form, problems = F.normalize(self.raw(eco, op, **over), "civitai")
        self.assertEqual(problems, [], (eco, op))
        out = F.to_orchestration(form)
        self.assertEqual(out["unsupported"], [], (eco, op))
        return form, out["step"]["input"], out["images"]

    def test_listed_civitai_only(self):
        ids = [e["id"] for e in V.ECOSYSTEMS if e.get("hosted")]
        self.assertEqual(ids, ["kling_v3", "veo3", "seedance", "grok", "vidu_q3", "vidu_q4", "happy_horse",
                               "flux_video", "minimax_h3", "gemini_omni"])
        for eco in ids:
            e = V.ecosystem(eco)
            self.assertEqual(e["targets"], {"local": False, "civitai": True})
            sup = F.target_support(F.default_form(eco, "video"))
            self.assertFalse(sup["local"][0])
            self.assertTrue(sup["civitai"][0])

    def test_every_operation_builds_a_complete_body(self):
        for e in [x for x in V.ECOSYSTEMS if x.get("hosted")]:
            for op in e["operations"]:
                with self.subTest(eco=e["id"], op=op):
                    form, inp, images = self.body(e["id"], op)
                    self.assertEqual(inp["engine"], e["civitai"]["engine"])
                    self.assertIn("prompt", inp)
                    # every image path points at a placeholder in the body
                    for im in images:
                        node = {"input": inp}
                        for k in im["path"][:-1]:
                            node = node[k]
                        self.assertIsNone(node[im["path"][-1]])
                    want = {V.T2V: 0, V.I2V: 1, V.FLF: 2, V.REF: max(e["min_reference_images"], 1)}[op]
                    self.assertEqual(len(images), want)
                    # price drivers are explicit
                    if e["id"] != "gemini_omni" or form["version"] == "1.2-flash":
                        self.assertIsInstance(inp["duration"], int)
                    for key, field in (("resolution_options", "resolution"), ("version_options", None)):
                        if e[key] and field:
                            self.assertEqual(inp[field], form["resolution"])

    def test_bodies(self):
        _, inp, images = self.body("kling_v3", V.FLF, tier="Professional", duration=3, generate_audio=True)
        self.assertEqual(inp, {"engine": "kling-v3", "operation": "image-to-video", "prompt": "a lighthouse in a storm",
                               "mode": "Professional", "duration": 3, "generateAudio": True, "sourceImage": None,
                               "endImage": None})
        self.assertEqual([i["path"] for i in images], [["input", "sourceImage"], ["input", "endImage"]])
        _, inp, _ = self.body("veo3", V.T2V, tier="lite", duration=4, generate_audio=False, seed=5)
        self.assertEqual(inp, {"engine": "veo3", "version": "3.1", "mode": "lite", "prompt": "a lighthouse in a storm",
                               "duration": 4, "aspectRatio": "16:9", "generateAudio": False, "seed": 5})
        _, inp, images = self.body("veo3", V.REF)
        self.assertEqual(inp["images"], [None, None, None])
        _, inp, _ = self.body("seedance", V.T2V, version="v2-mini", resolution="480p", duration=4)
        self.assertEqual((inp["model"], inp["resolution"], inp["duration"], inp["generateAudio"]),
                         ("v2-mini", "480p", 4, True))
        _, inp, _ = self.body("seedance", V.T2V, version="v2.5", duration=30, seed=9)
        self.assertNotIn("seed", inp)  # 2.5 takes no seed
        _, inp, images = self.body("grok", V.I2V, resolution="480p", duration=1)
        self.assertEqual(inp, {"engine": "grok", "version": "v1.0", "operation": "image-to-video",
                               "prompt": "a lighthouse in a storm",
                               "duration": 1, "resolution": "480p", "images": [None]})
        _, inp, _ = self.body("vidu_q3", V.T2V, tier="turbo", resolution="360p", duration=1)
        self.assertEqual((inp["turbo"], inp["resolution"], inp["duration"], inp["generateAudio"]), (True, "360p", 1, True))
        _, inp, images = self.body("vidu_q4", V.I2V, prompt="")
        self.assertEqual(inp, {"engine": "vidu-q4", "operation": "imageToVideo", "prompt": "", "duration": 5,
                               "resolution": "720p", "image": None})
        _, inp, _ = self.body("vidu_q4", V.REF, generate_audio=True)
        self.assertEqual((inp["operation"], inp["generateAudio"], inp["referenceImages"]), ("referenceToVideo", True, [None]))
        _, inp, _ = self.body("happy_horse", V.I2V, resolution="720p", duration=3)
        self.assertEqual(inp, {"engine": "happyHorse", "version": "v1.1", "operation": "imageToVideo",
                               "prompt": "a lighthouse in a storm", "resolution": "720p", "duration": 3, "image": None})
        _, inp, _ = self.body("flux_video", V.T2V, tier="draft", resolution="1080p")
        self.assertEqual((inp["draft"], inp["resolution"], inp["duration"]), (True, "720p", 5))
        _, inp, images = self.body("flux_video", V.FLF)
        self.assertEqual((inp["operation"], [i["path"][1] for i in images]),
                         ("firstLastFrameToVideo", ["startImage", "endImage"]))
        _, inp, images = self.body("flux_video", V.FLF, version="v3.0-max", tier="draft", seed=3)
        self.assertEqual((inp["operation"], "draft" in inp, inp["resolution"], inp["seed"], [i["path"][1] for i in images]),
                         ("imageToVideo", False, "720p", 3, ["image", "endImage"]))
        _, inp, images = self.body("minimax_h3", V.FLF)
        self.assertEqual(inp, {"engine": "minimax-h3", "prompt": "a lighthouse in a storm", "resolution": "2K",
                               "duration": 5, "watermark": False, "firstFrameImage": None, "lastFrameImage": None})
        _, inp, _ = self.body("gemini_omni", V.T2V, version="1.1-flash", resolution="360p")
        self.assertEqual(inp, {"engine": "gemini-omni", "model": "1.1-flash", "prompt": "a lighthouse in a storm",
                               "resolution": "360p", "aspectRatio": "16:9"})
        _, inp, _ = self.body("gemini_omni", V.T2V, resolution="360p", duration=3)
        self.assertEqual((inp["model"], inp["duration"]), ("1.2-flash", 3))

    def test_rules_never_change_price_drivers_silently(self):
        cases = [("veo3", V.T2V, {"tier": "lite", "version": "3.0"}, "tier"),
                 ("veo3", V.FLF, {"tier": "lite"}, "operation"),
                 ("veo3", V.T2V, {"duration": 5}, "duration"),
                 ("seedance", V.T2V, {"version": "v2.5", "resolution": "1080p"}, "resolution"),
                 ("seedance", V.T2V, {"duration": 30}, "duration"),
                 ("gemini_omni", V.FLF, {"duration": 12}, "duration"),
                 ("grok", V.FLF, {}, "operation"),
                 ("happy_horse", V.T2V, {"prompt": "x" * 2600}, "prompt"),
                 ("kling_v3", V.T2V, {"prompt": ""}, "prompt"),
                 ("veo3", V.REF, {"reference_images": self.IMGS[:2]}, "reference_images"),
                 ("kling_v3", V.FLF, {"end_image": None}, "end_image")]
        for eco, op, over, field in cases:
            with self.subTest(eco=eco, field=field):
                _, problems = F.normalize(self.raw(eco, op, **over), "civitai")
                self.assertIn(field, [p["field"] for p in problems])

    def test_resolve(self):
        raw = self.raw("seedance", V.I2V)
        local = asyncio.run(R.resolve(raw, "local", FakeEnv(hf_token=True, nodes=None)))
        self.assertFalse(local["can_run"]["local"])
        self.assertEqual(local["files"], [])
        civ = asyncio.run(R.resolve(raw, "civitai", FakeEnv(hf_token=True, nodes=None)))
        self.assertTrue(civ["can_run"]["civitai"], civ["blockers"])
        with self.assertRaises(ValueError):
            GB.build(civ["form"], {})

    def test_schema_fields(self):
        keys = [f["key"] for f in V.MODE["form_fields"]]
        for k in ("version", "tier", "resolution", "aspect_ratio", "end_image", "reference_images"):
            self.assertIn(k, keys)
        e = V.ecosystem("seedance")
        self.assertEqual(e["duration_range"]["by_version"]["v2.5"]["max"], 30)
        # local forms keep working and carry the new keys empty
        f = F.default_form("wan22_5b", "video")
        self.assertEqual((f["reference_images"], f["end_image"]), ([], None))


class MatchesOfficialTemplates(unittest.TestCase):
    def widgets(self, flat, cls, idx=0):
        return [(n.get("widgets_values") or [None] * (idx + 1))[idx] for _g, n in flat.nodes(cls)]

    def names(self, flat, *classes):
        out = set()
        for cls in classes:
            for _g, n in flat.nodes(cls):
                out |= {v for v in (n.get("widgets_values") or []) if isinstance(v, str)}
        return out

    def test_recipes(self):
        for key, d in V.TEMPLATE_DEFAULTS.items():
            eco, op = key.split("/")
            op = V.T2V if op == "t2v" else V.I2V
            path = os.path.join(TDIR, d["template"])
            if not os.path.isfile(path):
                continue
            with self.subTest(recipe=key):
                t = Flat(json.load(open(path, encoding="utf-8")))
                kw = {}
                if d.get("size"):
                    w, h, n = d["size"]
                    if any(s["width"] == w and s["height"] == h for s in V.ecosystem(eco)["size_options"]):
                        kw["size"] = f"{w}x{h}"
                form, built = build(eco, op, **kw)
                classes = lambda c: [n for n in built.values() if n["class_type"] == c]  # noqa: E731
                for u in d.get("unet", []):
                    self.assertIn(u, self.widgets(t, "UNETLoader"))
                    self.assertIn(u, [n["inputs"]["unet_name"] for n in classes("UNETLoader")])
                if d.get("ckpt"):
                    self.assertIn(d["ckpt"], self.widgets(t, "CheckpointLoaderSimple"))
                    self.assertEqual(classes("CheckpointLoaderSimple")[0]["inputs"]["ckpt_name"], d["ckpt"])
                if d.get("clip"):
                    self.assertIn(d["clip"], self.names(t, "CLIPLoader", "DualCLIPLoader", "LTXAVTextEncoderLoader"))
                    used = {v for c in ("CLIPLoader", "DualCLIPLoader", "LTXAVTextEncoderLoader") for n in classes(c)
                            for v in n["inputs"].values() if isinstance(v, str)}
                    self.assertIn(d["clip"], used)
                if d.get("vae"):
                    self.assertIn(d["vae"], self.widgets(t, "VAELoader"))
                    self.assertIn(d["vae"], [n["inputs"]["vae_name"] for n in classes("VAELoader")])
                if d.get("clip_vision"):
                    self.assertIn(d["clip_vision"], self.widgets(t, "CLIPVisionLoader"))
                    self.assertEqual(classes("CLIPVisionLoader")[0]["inputs"]["clip_name"], d["clip_vision"])
                if d.get("upscaler"):
                    self.assertIn(d["upscaler"], self.widgets(t, "LatentUpscaleModelLoader"))
                    self.assertEqual(classes("LatentUpscaleModelLoader")[0]["inputs"]["model_name"], d["upscaler"])
                if d.get("lora"):
                    self.assertIn(d["lora"], self.widgets(t, "LoraLoaderModelOnly"))
                    self.assertIn(d["lora"], [n["inputs"]["lora_name"] for n in classes("LoraLoaderModelOnly")])
                if d.get("shift"):
                    self.assertTrue(any(abs(float(s) - d["shift"]) < 1e-3 for s in self.widgets(t, "ModelSamplingSD3")))
                    self.assertTrue(all(abs(n["inputs"]["shift"] - d["shift"]) < 1e-3 for n in classes("ModelSamplingSD3")))
                for sig in d.get("sigmas", []):
                    self.assertIn(sig, self.widgets(t, "ManualSigmas"))
                    built_sigs = [n["inputs"]["sigmas"] for n in classes("ManualSigmas")]
                    self.assertTrue(any(s.replace(" ", "").replace("1.,", "1.0,") == sig.replace(" ", "").replace("1.,", "1.0,")
                                        for s in built_sigs), (sig, built_sigs))
                self.check_sampling(t, d, built)
                if d.get("size"):
                    w, h, n = d["size"]
                    sizes = [tuple((x.get("widgets_values") or [])[:3]) for cls in
                             ("EmptyHunyuanLatentVideo", "WanImageToVideo", "Wan22ImageToVideoLatent", "EmptyLTXVLatentVideo",
                              "LTXVImgToVideo", "EmptyHunyuanVideo15Latent", "HunyuanVideo15ImageToVideo")
                             for _g, x in t.nodes(cls)]
                    self.assertIn((w, h, n), sizes)
                    if kw.get("size"):
                        self.assertEqual((form["width"], form["height"], form["frames"]), (w, h, n))
                if d.get("fps"):
                    fps = self.widgets(t, "CreateVideo")
                    self.assertTrue(any(abs(float(f) - d["fps"]) < 1e-3 for f in fps if f is not None), fps)
                    self.assertEqual(classes("CreateVideo")[0]["inputs"]["fps"], float(d["fps"]))

    def all_nodes(self, name, cls):
        """Every node of a class in a template, muted ones included (the optional steps are muted there)."""
        data = json.load(open(os.path.join(TDIR, name), encoding="utf-8"))
        graphs = [data] + list(((data.get("definitions") or {}).get("subgraphs")) or [])
        return [n for g in graphs for n in g.get("nodes") or [] if n.get("type") == cls]

    def test_prompt_rewrite_matches_templates(self):
        for eco, template in (("ltx23", "video_ltx2_3_t2v.json"), ("ltx25", "video_ltx2_5_t2v.json")):
            if not os.path.isfile(os.path.join(TDIR, template)):
                continue
            with self.subTest(eco=eco):
                tw = self.all_nodes(template, "TextGenerateLTX2Prompt")[0]["widgets_values"]
                _, p = build(eco, enhance_prompt=True)
                gen = next(n["inputs"] for n in p.values() if n["class_type"] == "TextGenerateLTX2Prompt")
                self.assertEqual([gen["max_length"], gen["sampling_mode"], gen["sampling_mode.temperature"],
                                  gen["sampling_mode.top_k"], gen["sampling_mode.top_p"], gen["sampling_mode.min_p"],
                                  gen["sampling_mode.repetition_penalty"], gen["sampling_mode.seed"],
                                  gen["sampling_mode.presence_penalty"], gen["thinking"], gen["use_default_template"]],
                                 tw[1:12])
                if eco == "ltx23":
                    lora = self.all_nodes(template, "LoraLoader")[0]["widgets_values"][0]
                    self.assertIn(lora, [n["inputs"]["lora_name"] for n in p.values() if n["class_type"] == "LoraLoader"])

    def test_1080p_pass_matches_template(self):
        template = "video_hunyuan_video_1.5_720p_t2v.json"
        if not os.path.isfile(os.path.join(TDIR, template)):
            self.skipTest("template missing")
        _, p = build("hunyuan_video15", super_resolution=True)
        cls = lambda c: [n["inputs"] for n in p.values() if n["class_type"] == c]  # noqa: E731
        sr = self.all_nodes(template, "HunyuanVideo15SuperResolution")[0]["widgets_values"]
        self.assertEqual(cls("HunyuanVideo15SuperResolution")[0]["noise_augmentation"], sr[0])
        self.assertIn(["simple", 8, 1], [n["widgets_values"] for n in self.all_nodes(template, "BasicScheduler")])
        self.assertIn({"scheduler": "simple", "steps": 8, "denoise": 1.0},
                      [{k: v for k, v in b.items() if k != "model"} for b in cls("BasicScheduler")])
        self.assertIn([4], [n["widgets_values"] for n in self.all_nodes(template, "SplitSigmas")])
        self.assertEqual(cls("SplitSigmas")[0]["step"], 4)
        unets = [n["widgets_values"][0] for n in self.all_nodes(template, "UNETLoader")]
        self.assertTrue(any(u in unets for u in [x["unet_name"] for x in cls("UNETLoader")][1:]))
        ups = [n["widgets_values"][0] for n in self.all_nodes(template, "LatentUpscaleModelLoader")]
        self.assertIn(cls("LatentUpscaleModelLoader")[0]["model_name"], ups)
        up = cls("HunyuanVideo15LatentUpscaleWithModel")[0]
        self.assertEqual((up["width"], up["height"], up["crop"]), (1920, 1088, "disabled"))

    def check_sampling(self, t, d, built):
        ks = [n for n in built.values() if n["class_type"] in ("KSampler", "KSamplerAdvanced")]
        if "steps" in d and ks:
            tks = list(t.nodes("KSampler")) or list(t.nodes("KSamplerAdvanced"))
            g, n = tks[0]
            adv = n["type"] == "KSamplerAdvanced"
            self.assertEqual(int(t.value(g, n, "steps", 3 if adv else 2)), d["steps"])
            self.assertAlmostEqual(float(t.value(g, n, "cfg", 4 if adv else 3)), d["cfg"], places=3)
            self.assertEqual(n["widgets_values"][5 if adv else 4], d["sampler"])
            self.assertEqual(ks[0]["inputs"]["steps"], d["steps"])
            self.assertAlmostEqual(ks[0]["inputs"]["cfg"], d["cfg"], places=3)
            self.assertEqual((ks[0]["inputs"]["sampler_name"], ks[0]["inputs"]["scheduler"]), (d["sampler"], d["scheduler"]))
        elif "steps" in d and any(n["class_type"] == "LTXVScheduler" for n in built.values()):
            self.assertIn(d["steps"], self.widgets(t, "LTXVScheduler"))
            self.assertIn(d["cfg"], [(n.get("widgets_values") or [None] * 4)[3] for _g, n in t.nodes("SamplerCustom")])
        elif "steps" in d:
            steps = [(n.get("widgets_values") or [None, None])[1] for _g, n in t.nodes("BasicScheduler")]
            self.assertIn(d["steps"], steps)
            self.assertIn(d["steps"], [n["inputs"]["steps"] for n in built.values() if n["class_type"] == "BasicScheduler"])
            if "guidance" in d:
                self.assertIn(d["guidance"], self.widgets(t, "FluxGuidance"))
            if "cfg" in d:
                self.assertIn(d["cfg"], self.widgets(t, "CFGGuider"))


if __name__ == "__main__":
    unittest.main()
