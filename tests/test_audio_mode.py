"""Create → Audio and Create → Remove background modes (session B): forms, files, graphs, templates, Civitai bodies.

Network-free. Template checks read ComfyUI's installed `comfyui_workflow_templates_json` package (skipped if missing).

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest discover -s tests -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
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

from civicomfy.create.modes import audio as AU  # noqa: E402
from civicomfy.create.modes import background as BG  # noqa: E402

try:
    import comfyui_workflow_templates_json as _tpl_pkg
    TEMPLATES = os.path.join(os.path.dirname(_tpl_pkg.__file__), "templates")
except Exception:  # pragma: no cover
    TEMPLATES = None


def _template(name):
    with open(os.path.join(TEMPLATES, name), encoding="utf-8") as fh:
        return json.load(fh)


def _all_nodes(t):
    nodes = list(t.get("nodes") or [])
    for sg in (t.get("definitions") or {}).get("subgraphs") or []:
        nodes += sg.get("nodes") or []
    return nodes


def _first(t, ntype):
    return next(n for n in _all_nodes(t) if n.get("type") == ntype)


def _classes(prompt):
    return sorted(n["class_type"] for n in prompt.values())


def _by_class(prompt, cls):
    return [n for n in prompt.values() if n["class_type"] == cls]


class FakeEnv:
    """Just enough of create/resolve.Env: which files are installed."""

    def __init__(self, installed=()):
        self.have = set(installed)

    def installed(self, folder, filename, sha256=None):
        return {"name": filename, "path": f"/models/{folder}/{filename}"} if filename in self.have else None

    def hf_token_available(self):
        return False


# --------------------------------------------------------------------------------------------------------------
# audio: forms
# --------------------------------------------------------------------------------------------------------------
class AudioForm(unittest.TestCase):
    def test_defaults_per_ecosystem(self):
        for e in AU.ECOSYSTEMS:
            f = AU.default_form(e["id"])
            self.assertEqual(f["type"], "audio")
            self.assertEqual((f["steps"], f["cfg"]), (e["steps"], e["cfg"]), e["id"])
        self.assertEqual(AU.default_form()["ecosystem"], "ace15_turbo_aio")
        self.assertTrue(AU.default_form("stable_audio3")["instrumental"])

    def test_problems_name_the_fix(self):
        _, p = AU.normalize({"ecosystem": "ace15_turbo_aio"})
        fields = {x["field"] for x in p}
        self.assertEqual(fields, {"prompt", "lyrics"})
        _, p = AU.normalize({"ecosystem": "ace15_turbo_aio", "prompt": "jazz", "instrumental": True})
        self.assertEqual(p, [])
        _, p = AU.normalize({"ecosystem": "stable_audio_open", "prompt": "rain"})
        self.assertEqual(p, [])  # no lyrics for Stable Audio

    def test_edit_only_on_ace_step1(self):
        f, p = AU.normalize({"ecosystem": "ace15_turbo_aio", "operation": "edit_audio", "prompt": "x",
                             "instrumental": True})
        self.assertEqual(f["operation"], "text_to_audio")
        self.assertIn("ACE-Step 1", p[0]["message"])
        f, p = AU.normalize({"ecosystem": "ace_step1", "operation": "edit_audio", "prompt": "x", "instrumental": True})
        self.assertEqual([x["field"] for x in p], ["source_audio"])
        f, p = AU.normalize({"ecosystem": "ace_step1", "operation": "edit_audio", "prompt": "x", "instrumental": True,
                             "source_audio": {"filename": "../../etc/passwd"}})
        self.assertIsNone(f["source_audio"])

    def test_limits_and_civitai_rules(self):
        f, _ = AU.normalize({"ecosystem": "stable_audio_open", "prompt": "x", "duration": 500})
        self.assertEqual(f["duration"], 47)
        f, _ = AU.normalize({"ecosystem": "ace15_xl_turbo", "prompt": "x", "instrumental": True, "duration": 400,
                             "bpm": 250, "format": "flac"}, target="civitai")
        self.assertEqual((f["duration"], f["bpm"], f["format"]), (190, 200, "mp3"))
        _, p = AU.normalize({"ecosystem": "stable_audio3", "prompt": "x"}, target="civitai")
        self.assertIn("ecosystem", {x["field"] for x in p})
        self.assertFalse(AU.target_support({"ecosystem": "ace_step1"})["civitai"][0])
        self.assertTrue(AU.target_support({"ecosystem": "ace15_xl_sft"})["civitai"][0])

    def test_quality_follows_format(self):
        self.assertEqual(AU.normalize({"prompt": "x", "instrumental": True, "format": "mp3", "quality": "320k"})[0]["quality"], "320k")
        self.assertEqual(AU.normalize({"prompt": "x", "instrumental": True, "format": "opus", "quality": "V0"})[0]["quality"], "128k")
        self.assertIsNone(AU.normalize({"prompt": "x", "instrumental": True, "format": "flac"})[0]["quality"])
        self.assertEqual(AU.normalize({"prompt": "x", "instrumental": True, "format": "wav"})[0]["format"], "flac")

    def test_reprompt_only_for_stable_audio3(self):
        self.assertFalse(AU.normalize({"ecosystem": "ace15_turbo_aio", "prompt": "x", "reprompt": True})[0]["reprompt"])
        self.assertTrue(AU.normalize({"ecosystem": "stable_audio3", "prompt": "x", "reprompt": True})[0]["reprompt"])


# --------------------------------------------------------------------------------------------------------------
# audio: files
# --------------------------------------------------------------------------------------------------------------
class Presentation(unittest.TestCase):
    """Descriptions never hard-code a size; each ecosystem carries the catalog total the file list uses."""

    def test_icon_and_no_sizes_in_hints(self):
        self.assertEqual(AU.MODE["icon"], "audio")
        for e in AU.ECOSYSTEMS + BG.ECOSYSTEMS:
            self.assertNotRegex(e.get("hint") or "", r"\d\s*(GB|MB|KB)", e["id"])

    def test_sizes_equal_what_resolve_lists(self):
        for e in AU.ECOSYSTEMS:
            files = AU.resolve_files(AU.default_form(e["id"]), FakeEnv())["files"]
            self.assertEqual(e["download_files"], len(files), e["id"])
            self.assertEqual(e["download_bytes"], sum(f["size"] for f in files), e["id"])
            self.assertGreater(e["download_bytes"], 0, e["id"])
        form = AU.normalize({"ecosystem": "stable_audio3", "prompt": "x", "reprompt": True})[0]
        files = AU.resolve_files(form, FakeEnv())["files"]
        sa3 = next(e for e in AU.ECOSYSTEMS if e["id"] == "stable_audio3")
        self.assertEqual(sa3["download_bytes"] + sa3["reprompt_bytes"], sum(f["size"] for f in files))
        bg_files = BG.resolve_files(BG.default_form(), FakeEnv())["files"]
        self.assertEqual(BG.ECOSYSTEMS[0]["download_bytes"], bg_files[0]["size"])


class AudioFiles(unittest.TestCase):
    def test_aio_is_one_file(self):
        res = AU.resolve_files(AU.default_form("ace15_turbo_aio"), FakeEnv())
        self.assertEqual([f["filename"] for f in res["files"]], ["ace_step_1.5_turbo_aio.safetensors"])
        self.assertEqual(res["files"][0]["state"], "download")
        self.assertEqual(res["files"][0]["download"], {"source": "catalog",
                                                       "variant_id": "main:ace_step15:ace_step_1.5_turbo_aio.safetensors"})
        self.assertEqual(res["plan"], {"ckpt": "ace_step_1.5_turbo_aio.safetensors"})

    def test_split_files_and_planner_size(self):
        res = AU.resolve_files(AU.default_form("ace15_xl_turbo"), FakeEnv({"ace_1.5_vae.safetensors"}))
        names = {f["filename"]: f["state"] for f in res["files"]}
        self.assertEqual(names, {"acestep_v1.5_xl_turbo_bf16.safetensors": "download",
                                 "qwen_0.6b_ace15.safetensors": "download", "qwen_4b_ace15.safetensors": "download",
                                 "ace_1.5_vae.safetensors": "installed"})
        self.assertEqual(res["plan"]["clip"], ["qwen_0.6b_ace15.safetensors", "qwen_4b_ace15.safetensors"])
        res = AU.resolve_files(AU.default_form("ace15_turbo"), FakeEnv())
        self.assertIn("qwen_1.7b_ace15.safetensors", {f["filename"] for f in res["files"]})

    def test_stable_audio3_rewriter_is_optional(self):
        form = AU.normalize({"ecosystem": "stable_audio3", "prompt": "x"})[0]
        self.assertEqual({f["filename"] for f in AU.resolve_files(form, FakeEnv())["files"]},
                         {"stable_audio_3_medium.safetensors", "t5gemma_b_b_ul2.safetensors"})
        form["reprompt"] = True
        self.assertIn("qwen3.5_2b_bf16.safetensors", {f["filename"] for f in AU.resolve_files(form, FakeEnv())["files"]})

    def test_stable_audio_open_and_ace1(self):
        self.assertEqual({f["filename"] for f in AU.resolve_files(AU.default_form("stable_audio_open"), FakeEnv())["files"]},
                         {"stable-audio-open-1.0.safetensors", "t5-base.safetensors"})
        self.assertEqual([f["filename"] for f in AU.resolve_files(AU.default_form("ace_step1"), FakeEnv())["files"]],
                         ["ace_step_v1_3.5b.safetensors"])


# --------------------------------------------------------------------------------------------------------------
# audio: graphs
# --------------------------------------------------------------------------------------------------------------
class AudioGraphs(unittest.TestCase):
    def build(self, **raw):
        raw.setdefault("prompt", "lofi piano")
        raw.setdefault("lyrics", "[Verse]\nhello")
        raw.setdefault("seed", 11)
        form, _ = AU.normalize(raw)
        return AU.build_graph(form, {}), form

    def test_ace15_aio(self):
        g, _ = self.build(ecosystem="ace15_turbo_aio", duration=30, bpm=95, keyscale="E minor", format="mp3",
                          quality="320k")
        p = g["prompt"]
        self.assertEqual(_classes(p), sorted([
            "CheckpointLoaderSimple", "TextEncodeAceStepAudio1.5", "ConditioningZeroOut", "ModelSamplingAuraFlow",
            "EmptyAceStep1.5LatentAudio", "KSampler", "VAEDecodeAudio", "SaveAudioAdvanced"]))
        enc = _by_class(p, "TextEncodeAceStepAudio1.5")[0]["inputs"]
        ks = _by_class(p, "KSampler")[0]["inputs"]
        self.assertEqual((enc["seed"], ks["seed"]), (11, 11))  # one seed drives both, as in the template
        self.assertEqual((enc["duration"], _by_class(p, "EmptyAceStep1.5LatentAudio")[0]["inputs"]["seconds"]), (30, 30))
        self.assertEqual((enc["bpm"], enc["keyscale"], enc["lyrics"]), (95, "E minor", "[Verse]\nhello"))
        self.assertEqual((ks["steps"], ks["cfg"], ks["sampler_name"], ks["scheduler"]), (8, 1.0, "euler", "simple"))
        save = p[g["output_nodes"][0]]
        self.assertEqual(save["class_type"], "SaveAudioAdvanced")
        self.assertEqual((save["inputs"]["format"], save["inputs"]["format.quality"]), ("mp3", "320k"))
        self.assertTrue(save["inputs"]["filename_prefix"].startswith("Civicomfy/"))

    def test_ace15_split_uses_dual_clip(self):
        g, _ = self.build(ecosystem="ace15_xl_base", instrumental=True)
        p = g["prompt"]
        dual = _by_class(p, "DualCLIPLoader")[0]["inputs"]
        self.assertEqual((dual["clip_name2"], dual["type"]), ("qwen_4b_ace15.safetensors", "ace"))
        self.assertEqual(_by_class(p, "TextEncodeAceStepAudio1.5")[0]["inputs"]["lyrics"], "[Instrumental]")
        self.assertEqual((_by_class(p, "KSampler")[0]["inputs"]["steps"], _by_class(p, "KSampler")[0]["inputs"]["cfg"]),
                         (50, 6.0))

    def test_ace1_text_and_edit(self):
        g, _ = self.build(ecosystem="ace_step1")
        self.assertIn("LatentApplyOperationCFG", _classes(g["prompt"]))
        self.assertIn("EmptyAceStepLatentAudio", _classes(g["prompt"]))
        g, _ = self.build(ecosystem="ace_step1", operation="edit_audio", denoise=0.45, format="flac",
                          source_audio={"filename": "song.mp3", "subfolder": "in", "type": "input"})
        p = g["prompt"]
        self.assertEqual(_by_class(p, "LoadAudio")[0]["inputs"]["audio"], "in/song.mp3")
        self.assertIn("VAEEncodeAudio", _classes(p))
        self.assertNotIn("EmptyAceStepLatentAudio", _classes(p))
        self.assertEqual(_by_class(p, "KSampler")[0]["inputs"]["denoise"], 0.45)
        self.assertNotIn("format.quality", p[g["output_nodes"][0]]["inputs"])

    def test_stable_audio(self):
        g, _ = self.build(ecosystem="stable_audio_open", duration=20, negative="vocals")
        p = g["prompt"]
        texts = sorted(n["inputs"]["text"] for n in _by_class(p, "CLIPTextEncode"))
        self.assertEqual(texts, ["lofi piano", "vocals"])
        self.assertEqual(_by_class(p, "CLIPLoader")[0]["inputs"]["type"], "stable_audio")
        self.assertEqual(_by_class(p, "EmptyLatentAudio")[0]["inputs"]["seconds"], 20)
        g, form = self.build(ecosystem="stable_audio3", reprompt=True, category="SFX", duration=12)
        p = g["prompt"]
        gen = _by_class(p, "TextGenerateV2")[0]["inputs"]
        pos = next(n for n in _by_class(p, "CLIPTextEncode") if isinstance(n["inputs"]["text"], list))
        self.assertEqual(p[pos["inputs"]["text"][0]]["class_type"], "TextGenerateV2")
        self.assertIn("Input: lofi piano", gen["prompt"])
        self.assertIn("Target audio length: 12 seconds.", gen["prompt"])
        if TEMPLATES:
            self.assertNotIn("SYSTEM_PROMPTS", gen["prompt"])
            self.assertIn(AU._reprompt_system_prompts()["SFX"][:40], gen["prompt"])
        self.assertEqual(gen["sampling_mode.temperature"], 0.7)

    def test_every_ecosystem_builds_a_valid_api_graph(self):
        for e in AU.ECOSYSTEMS:
            g, _ = self.build(ecosystem=e["id"], instrumental=True)
            p = g["prompt"]
            for nid, node in p.items():
                for v in node["inputs"].values():
                    if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str):
                        self.assertIn(v[0], p, f"{e['id']}: dangling link in {node['class_type']}")
            self.assertEqual([p[o]["class_type"] for o in g["output_nodes"]], ["SaveAudioAdvanced"])


@unittest.skipUnless(TEMPLATES, "ComfyUI's workflow templates package isn't installed")
class AudioMatchesTemplates(unittest.TestCase):
    """TEMPLATE_DEFAULTS must agree with the official templates, so a template update fails here, not silently."""

    def test_defaults_match(self):
        for key, d in AU.TEMPLATE_DEFAULTS.items():
            t = _template(d["template"])
            ks = _first(t, "KSampler")["widgets_values"]
            self.assertEqual((ks[2], float(ks[3]), ks[4], ks[5]), (d["steps"], d["cfg"], d["sampler"], d["scheduler"]), key)
            if "ckpt" in d:
                self.assertEqual(_first(t, "CheckpointLoaderSimple")["widgets_values"][0], d["ckpt"], key)
            if "unet" in d:
                self.assertEqual(_first(t, "UNETLoader")["widgets_values"][0], d["unet"], key)
                dual = _first(t, "DualCLIPLoader")["widgets_values"]
                self.assertEqual(dual[:3], d["clip"] + [d["clip_type"]], key)
                self.assertEqual(_first(t, "VAELoader")["widgets_values"][0], d["vae"], key)
            if key.startswith("ace15"):
                self.assertEqual(float(_first(t, "ModelSamplingAuraFlow")["widgets_values"][0]), d["shift"], key)
                enc = _first(t, "TextEncodeAceStepAudio1.5")["widgets_values"]
                if "lm_cfg" in d:
                    self.assertEqual((float(enc[10]), enc[11], float(enc[12])), (d["lm_cfg"], d["temperature"], d["top_p"]), key)
            if key.startswith("ace_step1"):
                self.assertAlmostEqual(_first(t, "TextEncodeAceStepAudio")["widgets_values"][2], d["lyrics_strength"], 3)
                self.assertAlmostEqual(_first(t, "ModelSamplingSD3")["widgets_values"][0], d["shift"], 3)
                self.assertAlmostEqual(_first(t, "LatentOperationTonemapReinhard")["widgets_values"][0], d["tonemap"], 3)
                if "denoise" in d:
                    self.assertAlmostEqual(ks[6], d["denoise"], 3)
            if key.startswith("stable_audio"):
                clip = [n for n in _all_nodes(t) if n["type"] == "CLIPLoader"]
                self.assertIn([d["clip"], d["clip_type"]], [c["widgets_values"][:2] for c in clip], key)
                if "reprompt_clip" in d:
                    self.assertIn([d["reprompt_clip"], d["reprompt_clip_type"]], [c["widgets_values"][:2] for c in clip])
            save = _first(t, "SaveAudioAdvanced")["widgets_values"]
            self.assertEqual(save[1], d["format"], key)

    def test_reprompt_settings_match(self):
        t = _template("audio_stable_audio_3_medium.json")
        w = _first(t, "TextGenerateV2")["widgets_values"]
        r = AU.REPROMPT_DEFAULTS
        self.assertEqual(w[1:], [r["max_length"], r["sampling_mode"], r["temperature"], r["top_k"], r["top_p"],
                                 r["min_p"], r["repetition_penalty"], r["presence_penalty"], r["seed"], r["thinking"],
                                 r["use_default_template"], r["mtp"]])
        rep = next(n for n in _all_nodes(t) if n["type"] == "StringReplace" and "SYSTEM_PROMPTS" in n["widgets_values"][0])
        self.assertEqual(rep["widgets_values"][0], AU.REPROMPT_TEMPLATE)
        self.assertEqual(sorted(AU._reprompt_system_prompts()), sorted(AU.CATEGORIES))

    def test_graph_nodes_match_template_nodes(self):
        ui_only = {"PrimitiveNode", "MarkdownNote", "Note", "PrimitiveFloat", "PrimitiveBoolean", "PrimitiveInt", "SeedNode",
                   "PrimitiveStringMultiline", "PreviewAny", "ComfySwitchNode", "StringReplace", "ComfyMathExpression",
                   "CustomCombo", "JsonExtractString"}
        cases = {"ace15_turbo_aio": {}, "ace15_turbo": {}, "ace15_xl_turbo": {}, "ace15_xl_base": {},
                 "ace15_xl_sft": {}, "ace_step1": {}, "stable_audio_open": {}, "stable_audio3": {"reprompt": True},
                 "stable_audio3_base": {"reprompt": True}}
        for eid, extra in cases.items():
            t = _template(AU.TEMPLATE_DEFAULTS[eid]["template"])
            want = sorted(n["type"] for n in _all_nodes(t) if n["type"] not in ui_only and n.get("mode") not in (2, 4)
                          and "-" not in n["type"])  # subgraph instances have uuid types
            form, _ = AU.normalize({"ecosystem": eid, "prompt": "x", "lyrics": "y", **extra})
            got = _classes(AU.build_graph(form, {})["prompt"])
            self.assertEqual(got, want, eid)
        t = _template("audio_ace_step_1_m2m_editing.json")
        want = sorted(n["type"] for n in _all_nodes(t) if n["type"] not in ui_only)
        form, _ = AU.normalize({"ecosystem": "ace_step1", "operation": "edit_audio", "prompt": "x", "lyrics": "y",
                                "source_audio": {"filename": "a.mp3"}})
        self.assertEqual(_classes(AU.build_graph(form, {})["prompt"]), want)


# --------------------------------------------------------------------------------------------------------------
# audio: Civitai
# --------------------------------------------------------------------------------------------------------------
class AudioCivitai(unittest.TestCase):
    def test_ace_step_body(self):
        form, _ = AU.normalize({"ecosystem": "ace15_turbo_aio", "prompt": "Neo-Soul: warm", "lyrics": "[Verse]\nla",
                                "seed": 2 ** 40 + 5, "duration": 30, "bpm": 95, "keyscale": "D major"}, target="civitai")
        o = AU.to_orchestration(form)
        self.assertEqual(o["step"]["$type"], "aceStepAudio")
        inp = o["step"]["input"]
        self.assertEqual((inp["musicDescription"], inp["lyrics"], inp["duration"], inp["bpm"], inp["key"]),
                         ("Neo-Soul: warm", "[Verse]\nla", 30, 95, "D major"))
        self.assertLess(inp["seed"], 2 ** 31)
        self.assertNotIn("diffusionModel", inp)
        self.assertEqual(o["buzz"], 4)  # 1 + 0.1 × 30 s
        self.assertEqual([AU.estimate_buzz(d) for d in (10, 1, 60, 190)], [2, 2, 7, 20])
        self.assertIn("civicomfy", o["workflow"]["tags"])
        self.assertEqual(o["images"], [])

    def test_instrumental_and_model_override(self):
        form, _ = AU.normalize({"ecosystem": "ace15_xl_turbo", "prompt": "x", "instrumental": True}, target="civitai")
        inp = AU.to_orchestration(form)["step"]["input"]
        self.assertEqual((inp["lyrics"], inp["vocalWeight"], inp["instrumentalWeight"]), ("", 0.0, 1.0))
        self.assertEqual(inp["diffusionModel"], "urn:air:ace:checkpoint:civitai:2549270@2864949")

    def test_local_only_models_refuse(self):
        for eid in ("ace_step1", "stable_audio3", "stable_audio_open"):
            with self.assertRaises(ValueError):
                AU.to_orchestration(AU.default_form(eid))


# --------------------------------------------------------------------------------------------------------------
# remove background
# --------------------------------------------------------------------------------------------------------------
IMG = {"filename": "photo.png", "subfolder": "", "type": "input", "width": 512, "height": 768}


class Background(unittest.TestCase):
    def test_form(self):
        f, p = BG.normalize({})
        self.assertEqual([x["field"] for x in p], ["images"])
        f, p = BG.normalize({"images": [IMG] * 20, "save_mask": 1})
        self.assertEqual(len(f["images"]), BG.MAX_IMAGES)
        self.assertTrue(f["save_mask"])
        self.assertIn("16", p[0]["message"])
        f, _ = BG.normalize({"image": IMG})
        self.assertEqual(len(f["images"]), 1)
        f, _ = BG.normalize({"images": [{"filename": "../x.png"}, IMG]})
        self.assertEqual(len(f["images"]), 1)

    def test_files(self):
        res = BG.resolve_files(BG.default_form(), FakeEnv())
        self.assertEqual([(x["filename"], x["folder"], x["state"]) for x in res["files"]],
                         [("birefnet.safetensors", "background_removal", "download")])
        self.assertAlmostEqual(res["files"][0]["size"] / 1e9, 0.44, 1)
        self.assertEqual(BG.resolve_files(BG.default_form(), FakeEnv({"birefnet.safetensors"}))["files"][0]["state"],
                         "installed")

    def test_graph_batch_shares_one_model(self):
        f, _ = BG.normalize({"images": [IMG, dict(IMG, filename="b.png", subfolder="sub", type="output")],
                             "save_mask": True})
        g = BG.build_graph(f, {})
        p = g["prompt"]
        self.assertEqual(len(_by_class(p, "LoadBackgroundRemovalModel")), 1)
        self.assertEqual(len(_by_class(p, "RemoveBackground")), 2)
        self.assertEqual([n["inputs"]["image"] for n in _by_class(p, "LoadImage")], ["photo.png", "sub/b.png [output]"])
        self.assertEqual(len(g["output_nodes"]), 4)  # cutout + mask per image
        prefixes = sorted(p[o]["inputs"]["filename_prefix"] for o in g["output_nodes"])
        self.assertEqual(prefixes, [BG.SAVE_PREFIX] * 2 + [BG.MASK_PREFIX] * 2)
        join = _by_class(p, "JoinImageWithAlpha")[0]["inputs"]
        self.assertEqual(p[join["alpha"][0]]["class_type"], "InvertMask")

    @unittest.skipUnless(TEMPLATES, "ComfyUI's workflow templates package isn't installed")
    def test_matches_template(self):
        t = _template(BG.TEMPLATE_DEFAULTS["birefnet"]["template"])
        self.assertEqual(_first(t, "LoadBackgroundRemovalModel")["widgets_values"][0], "birefnet.safetensors")
        sg = t["definitions"]["subgraphs"][0]
        self.assertEqual(sorted(n["type"] for n in sg["nodes"]), sorted(BG.TEMPLATE_DEFAULTS["birefnet"]["chain"]))
        f, _ = BG.normalize({"images": [IMG]})
        got = _classes(BG.build_graph(f, {})["prompt"])
        self.assertEqual(got, sorted(BG.TEMPLATE_DEFAULTS["birefnet"]["chain"] + ["LoadImage", "SaveImage"]))

    def test_civitai_one_step_per_image(self):
        f, _ = BG.normalize({"images": [IMG, dict(IMG, width=1024, height=1024)], "format": "webp", "save_mask": True})
        o = BG.to_orchestration(f)
        self.assertEqual([s["$type"] for s in o["steps"]], ["imageBackgroundRemoval"] * 2)
        self.assertEqual(o["step"], o["steps"][0])
        self.assertEqual(o["steps"][1]["input"], {"image": None, "format": "webp"})
        self.assertEqual([(i["step"], i["path"]) for i in o["images"]], [(0, ["input", "image"]), (1, ["input", "image"])])
        self.assertEqual(o["buzz"], 6 + 7)
        self.assertTrue(o["unsupported"])

    def test_documented_prices(self):
        self.assertEqual([BG.estimate_buzz(w, h) for w, h in ((512, 768), (1024, 1024), (2048, 2048), (4096, 4096))],
                         [6, 7, 9, 18])


if __name__ == "__main__":
    unittest.main()
