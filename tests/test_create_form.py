"""Create form rules, the sampler map and the Civitai mapping (create/form.py, create/samplers.py). Pure Python."""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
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
from civicomfy.create import samplers as S  # noqa: E402

IMG = {"filename": "a.png", "subfolder": "", "type": "input"}


def norm(eco, target="local", **kw):
    f = F.default_form(eco)
    f["prompt"] = "a cat"
    f.update(kw)
    return F.normalize(f, target)


class Samplers(unittest.TestCase):
    def test_civitai_names(self):
        self.assertEqual(S.to_comfy("Euler a"), ("euler_ancestral", "normal"))
        self.assertEqual(S.to_comfy("DPM++ 2M Karras"), ("dpmpp_2m", "karras"))
        self.assertEqual(S.to_comfy("dpm++ sde karras"), ("dpmpp_sde", "karras"))
        self.assertEqual(S.to_comfy("DPM++ 2M SDE Exponential"), ("dpmpp_2m_sde", "exponential"))
        self.assertEqual(S.to_comfy("DDIM"), ("ddim", "ddim_uniform"))
        self.assertEqual(S.to_comfy("LCM"), ("lcm", "sgm_uniform"))

    def test_sdcpp_and_comfy_names(self):
        self.assertEqual(S.to_comfy("euler_a", "karras"), ("euler_ancestral", "karras"))
        self.assertEqual(S.to_comfy("dpm++2m", "discrete"), ("dpmpp_2m", "normal"))
        self.assertEqual(S.to_comfy("euler", None, ("euler", "simple")), ("euler", "simple"))
        self.assertEqual(S.to_comfy("res_multistep", "beta"), ("res_multistep", "beta"))

    def test_unknown_falls_back(self):
        self.assertEqual(S.to_comfy("Nonsense", None, ("euler", "simple")), ("euler", "simple"))
        self.assertEqual(S.to_comfy(None), ("euler", "normal"))

    def test_every_offered_sampler_maps_to_a_comfy_sampler(self):
        for eco in F.ECOSYSTEMS.values():
            for s in eco["samplers"]:
                with self.subTest(eco=eco["id"], sampler=s["value"]):
                    name, sched = S.to_comfy(s["value"], None, ("x", "simple"))
                    self.assertIn(name, S.KNOWN_COMFY_SAMPLERS)
                    self.assertIn(sched, S.KNOWN_COMFY_SCHEDULERS)

    def test_sdcpp_round_trip(self):
        self.assertEqual(S.to_sdcpp("Euler a"), ("euler_a", "discrete"))
        self.assertEqual(S.to_sdcpp("DPM++ 2M Karras"), ("dpm++2m", "karras"))
        self.assertEqual(S.to_civitai("dpmpp_2m", "karras"), "DPM++ 2M Karras")


class Normalize(unittest.TestCase):
    def test_defaults_are_valid_for_every_ecosystem(self):
        for eid, e in F.ECOSYSTEMS.items():
            with self.subTest(eco=eid):
                kw = {"image": IMG} if "createImage" not in e["operations"] else {}
                f, problems = norm(eid, **kw)
                self.assertEqual(problems, [] if not e.get("requires_model") or e["default_model"] else problems)
                self.assertEqual(f["width"] % e["size_step"], 0)

    def test_clip_skip_only_on_sd1(self):
        self.assertEqual(norm("sd1", clip_skip=2)[0]["clip_skip"], 2)
        for eco in ("sdxl", "pony", "illustrious", "noobai", "flux1"):
            self.assertIsNone(norm(eco, clip_skip=2)[0]["clip_skip"])

    def test_quantity_limits(self):
        self.assertEqual(norm("sd1", quantity=50)[0]["quantity"], 8)
        self.assertEqual(norm("sd1", "civitai", quantity=50)[0]["quantity"], 12)
        self.assertEqual(norm("flux1", "civitai", quantity=50)[0]["quantity"], 4)
        self.assertEqual(norm("sdxl", quantity=0)[0]["quantity"], 1)

    def test_sizes_clamped_and_rounded(self):
        f, _ = norm("sdxl", width=1000, height=99999)
        self.assertEqual((f["width"], f["height"]), (1008, 2048))
        f, _ = norm("flux1", width=512)
        self.assertEqual(f["width"], 832)

    def test_numbers_clamped(self):
        f, _ = norm("sd1", cfg_scale=99, steps=-5, seed="abc")
        self.assertEqual((f["cfg_scale"], f["steps"], f["seed"]), (30, 1, None))

    def test_edit_only_where_supported(self):
        f, problems = norm("sdxl", operation="editImage", image=IMG)
        self.assertEqual(f["operation"], "createImage")
        self.assertTrue(any(p["field"] == "operation" for p in problems))
        f, problems = norm("flux2_klein_4b", operation="editImage", image=IMG)
        self.assertEqual((f["operation"], problems), ("editImage", []))

    def test_variation_needs_image(self):
        _f, problems = norm("sd1", operation="createVariant")
        self.assertTrue(any(p["field"] == "image" for p in problems))

    def test_bad_image_paths_rejected(self):
        f, problems = norm("sd1", operation="createVariant", image={"filename": "../../etc/passwd", "type": "input"})
        self.assertIsNone(f["image"])

    def test_resource_limit_and_types(self):
        res = [{"source": "civitai", "type": "LORA", "version_id": i, "strength": 5} for i in range(1, 12)]
        f, problems = norm("sdxl", resources=res)
        self.assertEqual(len(f["resources"]), F.MAX_RESOURCES)
        self.assertEqual(f["resources"][0]["strength"], 2.0)
        f, problems = norm("flux1", resources=[{"source": "civitai", "type": "TextualInversion", "version_id": 1}])
        self.assertEqual(f["resources"], [])
        self.assertTrue(problems)

    def test_controlnet_only_sd_family(self):
        cn = [{"image": IMG, "preprocessor": "openpose", "weight": 3, "start": 0.8, "end": 0.2}]
        f, _ = norm("sd1", control_nets=cn)
        self.assertEqual(f["control_nets"][0]["weight"], 2)
        self.assertEqual((f["control_nets"][0]["start"], f["control_nets"][0]["end"]), (0.2, 0.8))
        self.assertEqual(norm("flux1", control_nets=cn)[0]["control_nets"], [])

    def test_negative_hidden_where_ignored(self):
        self.assertEqual(norm("flux1", negative_prompt="x")[0]["negative_prompt"], "")

    def test_builtin_model_defaults(self):
        f, _ = F.normalize({"ecosystem": "z_image", "prompt": "x", "model": {"source": "builtin", "id": "base"}})
        self.assertEqual((f["steps"], f["cfg_scale"]), (25, 4))
        f, _ = F.normalize({"ecosystem": "z_image", "prompt": "x", "model": {"source": "builtin", "id": "base"},
                            "steps": 30})
        self.assertEqual(f["steps"], 30)  # the user's value wins over the model's default

    def test_schema_shape(self):
        s = F.schema()
        self.assertEqual(s["limits"]["resources"], 9)
        ids = {e["id"] for e in s["ecosystems"]}
        self.assertTrue({"sd1", "sdxl", "flux1", "z_image", "qwen_image", "wan22_5b", "gpt_image"} <= ids)
        gpt = next(e for e in s["ecosystems"] if e["id"] == "gpt_image")
        self.assertEqual(gpt["targets"], {"local": False, "civitai": True})
        self.assertIn("maker's servers", gpt["local_why"])


class Targets(unittest.TestCase):
    def test_api_only(self):
        f, _ = norm("gpt_image")
        t = F.target_support(f)
        self.assertFalse(t["local"][0])
        self.assertTrue(t["civitai"][0])

    def test_generation_only_version(self):
        f, _ = norm("sdxl")
        t = F.target_support(f, {"usageControl": "Generation"})
        self.assertFalse(t["local"][0])
        self.assertIn("generation only", t["local"][1])

    def test_local_file_cant_run_on_civitai(self):
        f, _ = norm("sdxl", model={"source": "local", "folder": "checkpoints", "filename": "mine.safetensors"})
        self.assertFalse(F.target_support(f)["civitai"][0])

    def test_local_only_operation(self):
        f, _ = norm("z_image", operation="createVariant", image=IMG)
        t = F.target_support(f)
        self.assertTrue(t["local"][0])
        self.assertFalse(t["civitai"][0])


class Orchestration(unittest.TestCase):
    def test_sdxl_sdcpp(self):
        f, _ = norm("sdxl", "civitai", sampler="DPM++ 2M Karras", seed=7, resources=[
            {"source": "civitai", "type": "lora", "version_id": 2, "air": "urn:air:sdxl:lora:civitai:1@2", "strength": 0.7}])
        o = F.to_orchestration(f)
        i = o["step"]["input"]
        self.assertEqual((i["engine"], i["ecosystem"], i["sampleMethod"], i["schedule"]), ("sdcpp", "sdxl", "dpm++2m", "karras"))
        self.assertEqual(i["loras"], {"urn:air:sdxl:lora:civitai:1@2": 0.7})
        self.assertNotIn("clipSkip", i)
        self.assertEqual(o["workflow"]["tags"], ["civicomfy"])
        self.assertEqual(i["seed"], 7)

    def test_sd1_clip_skip_and_comfy_switch(self):
        f, _ = norm("sd1", "civitai", sampler="DPM++ SDE Karras", clip_skip=2)
        i = F.to_orchestration(f)["step"]["input"]
        self.assertEqual((i["engine"], i["sampler"], i["scheduler"], i["clipSkip"]), ("comfy", "dpmpp_sde", "karras", 2))

    def test_images_listed_for_upload(self):
        f, _ = norm("sdxl", "civitai", operation="createVariant", image=IMG, strength=0.5)
        o = F.to_orchestration(f)
        self.assertIsNone(o["step"]["input"]["image"])
        self.assertEqual(o["images"], [{"path": ["input", "image"], "image": IMG}])
        self.assertEqual(o["step"]["input"]["strength"], 0.5)

    def test_controlnets(self):
        f, _ = norm("sd1", "civitai", control_nets=[{"image": IMG, "preprocessor": "depth", "weight": 0.6}])
        o = F.to_orchestration(f)
        i = o["step"]["input"]
        self.assertEqual(i["engine"], "comfy")
        self.assertEqual(i["controlNets"][0]["preprocessor"], "depthAnythingV2")
        self.assertEqual(o["images"][0]["path"], ["input", "controlNets", 0, "image"])

    def test_mature_uses_yellow(self):
        f, _ = norm("sdxl", "civitai", mature=True)
        w = F.to_orchestration(f)["workflow"]
        self.assertEqual((w["allowMatureContent"], w["currencies"]), (True, ["yellow"]))

    def test_every_civitai_ecosystem_maps(self):
        for eid, e in F.ECOSYSTEMS.items():
            if not e["civitai"]:
                continue
            with self.subTest(eco=eid):
                op = "createImage" if "createImage" in e["operations_civitai"] else e["operations_civitai"][0]
                f, _ = norm(eid, "civitai", operation=op, image=IMG)
                o = F.to_orchestration(f)
                self.assertEqual(o["step"]["$type"], "imageGen")
                self.assertEqual(o["step"]["input"]["prompt"], "a cat")
                self.assertEqual(o["step"]["priority"], "low")

    def test_local_only_raises(self):
        f, _ = norm("sdxl")
        f["ecosystem"] = "nope"
        o = F.to_orchestration(f)  # unknown ecosystem falls back to the default (sdxl)
        self.assertEqual(o["step"]["input"]["ecosystem"], "sdxl")


class SizeLimits(unittest.TestCase):
    def test_every_listed_size_is_allowed(self):
        for eid, e in F.ECOSYSTEMS.items():
            lo, hi = e["size_range"]
            for sz in e["sizes"]:
                with self.subTest(eco=eid, size=sz["aspect"]):
                    f = F.default_form(eid)
                    f.update(prompt="x", width=sz["width"], height=sz["height"])
                    n, _ = F.normalize(f, "civitai")
                    self.assertEqual((n["width"], n["height"]), (sz["width"], sz["height"]))

    def test_h3_image_scales_into_4_to_20_megapixels(self):
        for w, h in [(1024, 1024), (1344, 768), (5120, 5120), (2048, 1568)]:
            f = F.default_form("minimax_h3_image")
            f.update(prompt="x", width=w, height=h)
            n, _ = F.normalize(f, "civitai")
            self.assertTrue(4 * 2 ** 20 <= n["width"] * n["height"] <= 20 * 2 ** 20, (w, h, n["width"], n["height"]))
            self.assertAlmostEqual(n["width"] / n["height"], w / h, delta=0.05)


if __name__ == "__main__":
    unittest.main()
