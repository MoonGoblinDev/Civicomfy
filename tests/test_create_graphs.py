"""Golden-graph tests for Create: a form plus the resolver's file plan in, the exact ComfyUI API graph out.

Pure Python (no ComfyUI, no network). Goldens live in tests/golden/<case>.json. After an intended change, rewrite
them with:

    CIVICOMFY_UPDATE_GOLDEN=1 python -m unittest tests.test_create_graphs

and review the diff: each golden is also run in a real ComfyUI before release (see the report).
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import copy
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
from civicomfy.create import templates as T  # noqa: E402

GOLDEN = os.path.join(REPO, "tests", "golden")
UPDATE = os.environ.get("CIVICOMFY_UPDATE_GOLDEN") == "1"

SRC = {"filename": "source.png", "subfolder": "", "type": "input"}
OUT = {"filename": "create_00001_.png", "subfolder": "Civicomfy", "type": "output"}
POSE = {"filename": "pose.png", "subfolder": "", "type": "input"}


def form(eco, **over):
    f = F.default_form(eco)
    f.update({"prompt": "a lighthouse at dusk, film grain", "seed": 1234})
    f.update(over)
    n, problems = F.normalize(f)
    assert not problems, problems
    n["seed"] = 1234
    return n


def sd_plan(**over):
    p = {"recipe": "sd", "checkpoint": "model.safetensors", "loras": [], "embeddings": [], "controlnets": []}
    p.update(over)
    return p


def tpl_plan(recipe, unet, clip, vae, **over):
    p = {"recipe": recipe, "unet": unet, "clip": clip, "vae": vae, "loras": [], "embeddings": [], "controlnets": []}
    p.update(over)
    return p


LORA = [{"name": "style_lora.safetensors", "strength": 0.8}, {"name": "sub/detail.safetensors", "strength": -0.5}]

CASES = {
    # --- core builder ---
    "sd1_txt2img": (form("sd1", negative_prompt="easynegative, blurry", clip_skip=2, quantity=2,
                         sampler="DPM++ 2M Karras", steps=24, cfg_scale=6.5, width=512, height=768),
                    sd_plan(checkpoint="DreamShaper8_pruned.safetensors", loras=LORA, vae_override="vae-ft-mse.safetensors",
                            embeddings=[{"name": "easynegative", "triggers": ["easynegative"], "negative": True}])),
    "sd1_clipskip1_variation": (form("sd1", operation="createVariant", image=OUT, strength=0.55, clip_skip=1),
                                sd_plan()),
    "sd1_controlnet": (form("sd1", control_nets=[
        {"image": POSE, "preprocessor": "openpose", "weight": 0.8, "start": 0, "end": 0.9},
        {"image": SRC, "preprocessor": "canny", "weight": 0.5}]),
        sd_plan(controlnets=[{"name": "control_v11p_sd15_openpose_fp16.safetensors", "union_type": None},
                             {"name": "control_v11p_sd15_canny_fp16.safetensors", "union_type": None}])),
    "sdxl_txt2img": (form("sdxl", sampler="Euler a", width=1216, height=832), sd_plan(checkpoint="sd_xl_base_1.0.safetensors")),
    "illustrious_clipskip_ignored": (form("illustrious", clip_skip=2, quantity=4),
                                     sd_plan(checkpoint="Illustrious-XL-v0.1.safetensors", loras=LORA[:1])),
    "pony_controlnet_union": (form("pony", control_nets=[{"image": POSE, "preprocessor": "none", "weight": 1}]),
                              sd_plan(checkpoint="v6.safetensors",
                                      controlnets=[{"name": "xinsir_controlnet_union_sdxl_promax.safetensors",
                                                    "union_type": "auto"}])),
    "noobai_txt2img": (form("noobai"), sd_plan(checkpoint="NoobAI-XL-v1.1.safetensors")),
    "flux2_klein_9b": (form("flux2_klein_9b", quantity=2),
                       tpl_plan("flux2_klein_4b", "flux-2-klein-9b-kv-fp8.safetensors", ["qwen_3_8b_fp8mixed.safetensors"],
                                "flux2-vae.safetensors")),
    "sdxl_variation": (form("sdxl", operation="createVariant", image=SRC, strength=0.7, quantity=2), sd_plan()),
    # --- template families ---
    "flux1_dev": (form("flux1", model={"source": "builtin", "id": "dev"}),
                  tpl_plan("flux1_dev", "flux1-dev.safetensors", ["clip_l.safetensors", "t5xxl_fp16.safetensors"],
                           "ae.safetensors")),
    "flux1_dev_guidance_lora": (form("flux1", model={"source": "builtin", "id": "dev"}, cfg_scale=2.5, quantity=2),
                                tpl_plan("flux1_dev", "flux1-dev.safetensors",
                                         ["clip_l.safetensors", "t5xxl_fp8_e4m3fn.safetensors"], "ae.safetensors",
                                         loras=LORA[:1])),
    "flux1_schnell_checkpoint": (form("flux1", model={"source": "builtin", "id": "schnell"}),
                                 {"recipe": "flux1_schnell", "checkpoint": "flux1-schnell-fp8.safetensors",
                                  "loras": [], "embeddings": [], "controlnets": []}),
    "flux1_variation": (form("flux1", operation="createVariant", image=SRC, strength=0.6),
                        tpl_plan("flux1_dev", "flux1-krea-dev_fp8_scaled.safetensors",
                                 ["clip_l.safetensors", "t5xxl_fp16.safetensors"], "ae.safetensors")),
    "flux1_kontext_edit": (form("flux1_kontext", image=SRC, prompt="make it night"),
                           tpl_plan("flux1_kontext", "flux1-dev-kontext_fp8_scaled.safetensors",
                                    ["clip_l.safetensors", "t5xxl_fp8_e4m3fn_scaled.safetensors"], "ae.safetensors")),
    "flux2_klein_4b": (form("flux2_klein_4b"),
                       tpl_plan("flux2_klein_4b", "flux-2-klein-4b-fp8.safetensors", ["qwen_3_4b.safetensors"],
                                "flux2-vae.safetensors", loras=LORA[:1])),
    "flux2_klein_4b_base": (form("flux2_klein_4b", model={"source": "builtin", "id": "base"},
                                 negative_prompt="blurry"),
                            tpl_plan("flux2_klein_4b_base", "flux-2-klein-base-4b-fp8.safetensors",
                                     ["qwen_3_4b.safetensors"], "flux2-vae.safetensors")),
    "flux2_klein_edit": (form("flux2_klein_4b", operation="editImage", image=SRC, prompt="make the bag blue"),
                         tpl_plan("flux2_klein_4b", "flux-2-klein-4b-fp8.safetensors", ["qwen_3_4b.safetensors"],
                                  "flux2-vae.safetensors")),
    "flux2_klein_variation": (form("flux2_klein_4b", operation="createVariant", image=SRC, strength=0.5),
                              tpl_plan("flux2_klein_4b", "flux-2-klein-4b-fp8.safetensors",
                                       ["qwen_3_4b.safetensors"], "flux2-vae.safetensors")),
    "z_image_turbo": (form("z_image", quantity=2),
                      tpl_plan("z_image_turbo", "z_image_turbo_int8_convrot.safetensors",
                               ["qwen_3_4b_fp4_mixed.safetensors"], "ae.safetensors", loras=LORA[:1])),
    "z_image_base": (form("z_image", model={"source": "builtin", "id": "base"}, negative_prompt="blurry"),
                     tpl_plan("z_image_base", "z_image_int8_convrot.safetensors", ["qwen_3_4b.safetensors"],
                              "ae.safetensors")),
    "anima": (form("anima", negative_prompt="worst quality, low quality"),
              tpl_plan("anima", "anima-base-v1.0.safetensors", ["qwen_3_06b_base.safetensors"],
                       "qwen_image_vae.safetensors", loras=LORA[:1])),
    "chroma": (form("chroma", negative_prompt="blurry, low quality"),
               tpl_plan("chroma", "Chroma1-HD-fp8mixed.safetensors", ["t5xxl_fp8_e4m3fn_scaled.safetensors"],
                        "ae.safetensors", loras=LORA[:1])),
    "ernie_turbo": (form("ernie"),
                    tpl_plan("ernie_turbo", "ernie-image-turbo.safetensors", ["ministral-3-3b.safetensors"],
                             "flux2-vae.safetensors")),
    "ernie_base": (form("ernie", model={"source": "builtin", "id": "base"}, negative_prompt="blurry"),
                   tpl_plan("ernie", "ernie-image.safetensors", ["ministral-3-3b.safetensors"], "flux2-vae.safetensors")),
    "krea2": (form("krea2", quantity=2),
              tpl_plan("krea2", "krea2_turbo_int8_convrot.safetensors", ["qwen3vl_4b_int8_convrot.safetensors"],
                       "qwen_image_vae.safetensors", loras=LORA[:1])),
    "minimax_h3_image": (form("minimax_h3_image", quantity=2),
                         tpl_plan("minimax_h3_image", "minimax_h3_image_pruned_int8_convrot.safetensors",
                                  ["qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"],
                                  "minimax_h3_image_vae_fp16.safetensors")),
    # --- 2026 open families (create/templates_2026.py) ---
    "moss_image": (form("moss_image"), tpl_plan("moss_image", "moss_image_sft_int8_convrot.safetensors",
                   ["qwen3.5_9b_w4a8_gptq.safetensors"], "flux2-vae_small.safetensors", loras=LORA[:1])),
    "flux3_klein": (form("flux3_klein", quantity=2), tpl_plan("flux3_klein", "flux3-image-klein-int8-convrot.safetensors",
                    ["qwen3vl_4b_int8_convrot.safetensors"], "flux2-vae.safetensors")),
    "flux3_klein_base": (form("flux3_klein", model={"source": "builtin", "id": "base"}, negative_prompt="blurry"),
                         tpl_plan("flux3_klein_base", "flux3-image-klein-base-int8-convrot.safetensors",
                                  ["qwen3vl_4b_int8_convrot.safetensors"], "flux2-vae.safetensors")),
    "lens": (form("lens"), tpl_plan("lens", "lens_bf16.safetensors", ["gpt_oss_20b_nvfp4.safetensors"],
                                    "flux2-vae.safetensors", loras=LORA[:1])),
    "lens_turbo": (form("lens", model={"source": "builtin", "id": "turbo"}), tpl_plan(
        "lens_turbo", "lens_turbo_bf16.safetensors", ["gpt_oss_20b_nvfp4.safetensors"], "flux2-vae.safetensors")),
    "mage_flow": (form("mage_flow", negative_prompt="blurry"), tpl_plan(
        "mage_flow", "mage_flow_int8_convrot.safetensors", ["qwen3vl_4b_bf16.safetensors"], "mage_flow_vae_bf16.safetensors")),
    "mage_flow_turbo": (form("mage_flow", model={"source": "builtin", "id": "turbo"}), tpl_plan(
        "mage_flow_turbo", "mage_flow_turbo_int8_convrot.safetensors", ["qwen3vl_4b_bf16.safetensors"],
        "mage_flow_vae_bf16.safetensors")),
    "hidream_dev": (form("hidream"), tpl_plan("hidream_dev", "hidream_i1_dev_fp8.safetensors",
                    ["clip_l_hidream.safetensors", "clip_g_hidream.safetensors", "t5xxl_fp8_e4m3fn_scaled.safetensors",
                     "llama_3.1_8b_instruct_fp8_scaled.safetensors"], "ae.safetensors")),
    "hidream_full": (form("hidream", model={"source": "builtin", "id": "full"}), tpl_plan(
        "hidream_full", "hidream_i1_full_fp8.safetensors",
        ["clip_l_hidream.safetensors", "clip_g_hidream.safetensors", "t5xxl_fp8_e4m3fn_scaled.safetensors",
         "llama_3.1_8b_instruct_fp8_scaled.safetensors"], "ae.safetensors", loras=LORA[:1])),
    "hidream_o1_dev": (form("hidream_o1"), tpl_plan("hidream_o1_dev", "hidream_o1_image_dev_fp8_scaled.safetensors",
                                                    [], None)),
    "hidream_o1": (form("hidream_o1", model={"source": "builtin", "id": "full"}, negative_prompt="blurry"),
                   tpl_plan("hidream_o1", "hidream_o1_image_bf16.safetensors", [], None)),
    "ming": (form("ming"), tpl_plan("ming", "ming_image_0.2_design_int8_convrot.safetensors",
                                    ["ming_image_0.2_ling_mini_2.0_int8_convrot.safetensors"], "ming_image_vae_bf16.safetensors")),
    "boogu_turbo": (form("boogu"), tpl_plan("boogu_turbo", "boogu_image_turbo_fp8_scaled.safetensors",
                                            ["qwen3vl_8b_fp8_scaled.safetensors"], "ae.safetensors")),
    "qwen_image": (form("qwen_image", negative_prompt=""),
                   tpl_plan("qwen_image", "qwen_image_fp8_e4m3fn.safetensors",
                            ["qwen_2.5_vl_7b_fp8_scaled.safetensors"], "qwen_image_vae.safetensors")),
    "qwen_image_edit": (form("qwen_image", operation="editImage", image=SRC, prompt="turn the sofa to fur"),
                        tpl_plan("qwen_image_edit", "qwen_image_edit_2511_fp8mixed.safetensors",
                                 ["qwen_2.5_vl_7b_fp8_scaled.safetensors"], "qwen_image_vae.safetensors")),
    "wan22_5b": (form("wan22_5b", negative_prompt=""),
                 tpl_plan("wan22_5b", "wan2.2_ti2v_5B_fp16.safetensors", ["umt5_xxl_fp8_e4m3fn_scaled.safetensors"],
                          "wan2.2_vae.safetensors")),
    "wan22_a14b": (form("wan22_a14b", negative_prompt=""),
                   tpl_plan("wan22_a14b", ["wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors",
                                           "wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors"],
                            ["umt5_xxl_fp8_e4m3fn_scaled.safetensors"], "wan_2.1_vae.safetensors")),
}


class GoldenGraphs(unittest.TestCase):
    def test_goldens(self):
        os.makedirs(GOLDEN, exist_ok=True)
        for name, (f, plan) in CASES.items():
            with self.subTest(case=name):
                got = GB.build(copy.deepcopy(f), copy.deepcopy(plan))["prompt"]
                path = os.path.join(GOLDEN, f"{name}.json")
                if UPDATE or not os.path.exists(path):
                    with open(path, "w", encoding="utf-8") as fh:
                        json.dump(got, fh, indent=1, ensure_ascii=False, sort_keys=True)
                        fh.write("\n")
                with open(path, encoding="utf-8") as fh:
                    want = json.load(fh)
                self.assertEqual(json.loads(json.dumps(got)), want)

    def test_every_local_ecosystem_has_a_case(self):
        covered = {f["ecosystem"] for f, _ in CASES.values()}
        for eid, e in F.ECOSYSTEMS.items():
            if e["local"]:
                self.assertIn(eid, covered)

    def test_graphs_are_well_formed(self):
        for name, (f, plan) in CASES.items():
            with self.subTest(case=name):
                g = GB.build(copy.deepcopy(f), copy.deepcopy(plan))
                prompt = g["prompt"]
                self.assertIn(g["output_node"], prompt)
                for nid, node in prompt.items():
                    for k, v in node["inputs"].items():
                        if isinstance(v, list):
                            self.assertEqual(len(v), 2, (nid, k))
                            self.assertIn(v[0], prompt, (name, nid, k))


class Upscale(unittest.TestCase):
    def test_upscale_graph(self):
        g = GB.build_upscale([OUT, SRC], "RealESRGAN_x4plus.safetensors")
        p = g["prompt"]
        path = os.path.join(GOLDEN, "upscale_two_images.json")
        if UPDATE or not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(p, fh, indent=1, sort_keys=True)
                fh.write("\n")
        self.assertEqual(json.loads(json.dumps(p)), json.load(open(path, encoding="utf-8")))
        self.assertEqual([p[n]["class_type"] for n in g["output_nodes"]], ["SaveImage", "SaveImage"])
        self.assertEqual(sum(1 for n in p.values() if n["class_type"] == "UpscaleModelLoader"), 1)

    def test_upscale_needs_images(self):
        with self.assertRaises(GB.BuildError):
            GB.build_upscale([], "x.safetensors")


class CoreRules(unittest.TestCase):
    def test_clip_skip_sd1_only(self):
        g = GB.build(form("sd1", clip_skip=2), sd_plan())["prompt"]
        self.assertEqual([n["inputs"]["stop_at_clip_layer"] for n in g.values() if n["class_type"] == "CLIPSetLastLayer"], [-2])
        g = GB.build(form("sd1", clip_skip=1), sd_plan())["prompt"]
        self.assertFalse(any(n["class_type"] == "CLIPSetLastLayer" for n in g.values()))
        g = GB.build(form("sdxl", clip_skip=2), sd_plan())["prompt"]
        self.assertFalse(any(n["class_type"] == "CLIPSetLastLayer" for n in g.values()))

    def test_quantity_is_batch(self):
        g = GB.build(form("sd1", quantity=3), sd_plan())["prompt"]
        self.assertEqual([n["inputs"]["batch_size"] for n in g.values() if n["class_type"] == "EmptyLatentImage"], [3])

    def test_always_saves(self):  # Create has no "don't save" option: every result goes to the output folder
        g = GB.build(form("sd1", save_to_output=False), sd_plan())["prompt"]
        self.assertTrue(any(n["class_type"] == "SaveImage" for n in g.values()))

    def test_variation_needs_image(self):
        f = form("sd1")
        f["operation"] = "createVariant"
        with self.assertRaises(GB.BuildError):
            GB.build(f, sd_plan())

    def test_api_only_cant_build(self):
        f = F.default_form("gpt_image")
        f["prompt"] = "x"
        with self.assertRaises(GB.BuildError):
            GB.build(f, {})

    def test_output_image_reference(self):
        self.assertEqual(T.image_ref(OUT), "Civicomfy/create_00001_.png [output]")
        self.assertEqual(T.image_ref(SRC), "source.png")


class Embeddings(unittest.TestCase):
    def test_replace_trigger(self):
        p, n = GB.apply_embeddings("a cat, badhandv4", "", [{"name": "badhandv4", "triggers": ["badhandv4"]}])
        self.assertEqual(p, "a cat, embedding:badhandv4")

    def test_negative_embedding_appended(self):
        p, n = GB.apply_embeddings("a cat", "blurry", [{"name": "easynegative", "triggers": ["EasyNegative"],
                                                         "negative": True}])
        self.assertEqual((p, n), ("a cat", "blurry, embedding:easynegative"))

    def test_trigger_in_negative(self):
        p, n = GB.apply_embeddings("a cat", "EasyNegative, blurry", [{"name": "easynegative_v2",
                                                                       "triggers": ["EasyNegative"]}])
        self.assertEqual(n, "embedding:easynegative_v2, blurry")
        self.assertEqual(p, "a cat")

    def test_already_written_untouched(self):
        p, _ = GB.apply_embeddings("a cat, embedding:foo", "", [{"name": "foo", "triggers": []}])
        self.assertEqual(p, "a cat, embedding:foo")


FAKE_INFO = {
    "CheckpointLoaderSimple": {"input": {"required": {"ckpt_name": [["model.safetensors"]]}, "optional": {}},
                               "output": ["MODEL", "CLIP", "VAE"], "output_name": ["MODEL", "CLIP", "VAE"]},
    "CLIPTextEncode": {"input": {"required": {"text": ["STRING", {"multiline": True}], "clip": ["CLIP"]}},
                       "output": ["CONDITIONING"], "output_name": ["CONDITIONING"]},
    "EmptyLatentImage": {"input": {"required": {"width": ["INT", {}], "height": ["INT", {}], "batch_size": ["INT", {}]}},
                         "output": ["LATENT"], "output_name": ["LATENT"]},
    "KSampler": {"input": {"required": {
        "model": ["MODEL"], "seed": ["INT", {"control_after_generate": True}], "steps": ["INT", {}],
        "cfg": ["FLOAT", {}], "sampler_name": [["euler", "euler_ancestral"]], "scheduler": [["normal", "karras"]],
        "positive": ["CONDITIONING"], "negative": ["CONDITIONING"], "latent_image": ["LATENT"],
        "denoise": ["FLOAT", {}]}}, "output": ["LATENT"], "output_name": ["LATENT"]},
    "VAEDecode": {"input": {"required": {"samples": ["LATENT"], "vae": ["VAE"]}}, "output": ["IMAGE"],
                  "output_name": ["IMAGE"]},
    "SaveImage": {"input": {"required": {"images": ["IMAGE"], "filename_prefix": ["STRING", {}]}}, "output": [],
                  "output_name": []},
}


DYN_INFO = {
    "SaveAudioAdvanced": {"input": {"required": {
        "audio": ["AUDIO"], "filename_prefix": ["STRING", {"default": "audio/ComfyUI"}],
        "format": ["COMFY_DYNAMICCOMBO_V3", {"options": [
            {"key": "flac", "inputs": {"required": {}}},
            {"key": "mp3", "inputs": {"required": {"quality": [["V0", "128k", "320k"], {"default": "V0"}]}}}]}]}},
        "output": [], "output_name": []},
    "TextGen": {"input": {"required": {
        "prompt": ["STRING", {}], "max_length": ["INT", {"default": 256}],
        "sampling_mode": ["COMFY_DYNAMICCOMBO_V3", {"options": [
            {"key": "off", "inputs": {"required": {}}},
            {"key": "on", "inputs": {"required": {"temperature": ["FLOAT", {"default": 0.7}],
                                                  "seed": ["INT", {"default": 0, "control_after_generate": True}]}}}]}],
        "thinking": ["BOOLEAN", {"default": False}]}}, "output": ["STRING"], "output_name": ["STRING"]},
    "Src": {"input": {"required": {}}, "output": ["AUDIO"], "output_name": ["AUDIO"]},
}


class ToUIDynamicCombos(unittest.TestCase):
    def test_nested_values_follow_their_combo(self):
        prompt = {"1": {"class_type": "Src", "inputs": {}},
                  "2": {"class_type": "SaveAudioAdvanced", "inputs": {"audio": ["1", 0], "filename_prefix": "audio/x",
                                                                      "format": "mp3", "format.quality": "320k"}},
                  "3": {"class_type": "TextGen", "inputs": {"prompt": "hi", "max_length": 64, "sampling_mode": "on",
                                                            "sampling_mode.temperature": 0.5, "sampling_mode.seed": 9,
                                                            "thinking": True}}}
        ui = GB.to_ui(prompt, DYN_INFO)
        by = {n["type"]: n for n in ui["nodes"]}
        self.assertEqual(by["SaveAudioAdvanced"]["widgets_values"], ["audio/x", "mp3", "320k"])
        self.assertEqual(by["TextGen"]["widgets_values"], ["hi", 64, "on", 0.5, 9, "fixed", True])

    def test_option_without_inputs_and_missing_values(self):
        prompt = {"1": {"class_type": "Src", "inputs": {}},
                  "2": {"class_type": "SaveAudioAdvanced", "inputs": {"audio": ["1", 0], "format": "flac"}},
                  "3": {"class_type": "TextGen", "inputs": {"prompt": "", "sampling_mode": "on"}}}
        ui = GB.to_ui(prompt, DYN_INFO)
        by = {n["type"]: n for n in ui["nodes"]}
        self.assertEqual(by["SaveAudioAdvanced"]["widgets_values"], ["audio/ComfyUI", "flac"])
        self.assertEqual(by["TextGen"]["widgets_values"], ["", 256, "on", 0.7, 0, "fixed", False])


class ToUI(unittest.TestCase):
    def test_core_graph_to_ui(self):
        f = form("sd1", sampler="Euler a")
        prompt = GB.build(f, sd_plan())["prompt"]
        ui = GB.to_ui(prompt, FAKE_INFO)
        self.assertEqual(len(ui["nodes"]), len(prompt))
        ks = next(n for n in ui["nodes"] if n["type"] == "KSampler")
        self.assertEqual(ks["widgets_values"], [1234, "fixed", 25, 7.0, "euler_ancestral", "normal", 1.0])
        self.assertEqual([i["name"] for i in ks["inputs"]], ["model", "positive", "negative", "latent_image"])
        for link in ui["links"]:
            lid, o, oslot, t, tslot, typ = link
            target = next(n for n in ui["nodes"] if n["id"] == t)
            self.assertEqual(target["inputs"][tslot]["link"], lid)
            origin = next(n for n in ui["nodes"] if n["id"] == o)
            self.assertIn(lid, origin["outputs"][oslot]["links"])
        ck = next(n for n in ui["nodes"] if n["type"] == "CheckpointLoaderSimple")
        self.assertEqual(ck["pos"][0], 0)
        self.assertEqual(ui["last_link_id"], len(ui["links"]))


if __name__ == "__main__":
    unittest.main()
