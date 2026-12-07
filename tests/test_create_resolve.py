"""create/resolve.py against a fake library, fake Civitai and a fake machine. Pure Python, no network."""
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
from civicomfy.create import resolve as R  # noqa: E402

GB = 1024 ** 3
CORE_NODES = {"CheckpointLoaderSimple", "LoraLoader", "CLIPSetLastLayer", "CLIPTextEncode", "EmptyLatentImage",
              "KSampler", "VAEDecode", "SaveImage", "PreviewImage", "VAELoader", "LoadImage", "ImageScale",
              "VAEEncode", "RepeatLatentBatch", "ControlNetLoader", "ControlNetApplyAdvanced", "Canny",
              "SetUnionControlNetType", "UNETLoader", "CLIPLoader", "DualCLIPLoader", "ModelSamplingAuraFlow",
              "BasicScheduler", "T5TokenizerOptions", "MiniMaxH3ImageConditioning",
              "ConditioningZeroOut", "EmptySD3LatentImage", "LoraLoaderModelOnly", "EmptyFlux2LatentImage",
              "Flux2Scheduler", "CFGGuider", "RandomNoise", "SamplerCustomAdvanced", "KSamplerSelect", "FluxGuidance",
              "ModelSamplingSD3", "Wan22ImageToVideoLatent"}

DREAMSHAPER = {"id": 128713, "modelId": 4384, "name": "8", "baseModel": "SD 1.5", "usageControl": "Download",
               "images": [{"url": "https://image.civitai.com/x/abc/original=true/1.jpeg", "type": "image", "nsfwLevel": 2}],
               "status": "Published", "air": "urn:air:sd1:checkpoint:civitai:4384@128713", "model": {"name": "DreamShaper"},
               "files": [{"id": 1, "name": "DreamShaper8_pruned.safetensors", "sizeKB": 2082642.0, "primary": True,
                          "type": "Model", "hashes": {"SHA256": "879DB523C30D3B9017143D56705015E15A2CB5628762C11D086FED9538ABD7FD"}}]}
LORA = {"id": 555, "modelId": 55, "name": "v1", "baseModel": "SD 1.5", "usageControl": "Download", "status": "Published",
        "model": {"name": "Tiny Style"}, "files": [{"id": 2, "name": "tiny_style.safetensors", "sizeKB": 9000,
                                                    "primary": True, "type": "Model"}]}
XL_LORA = dict(LORA, id=556, baseModel="SDXL 1.0", files=[{"id": 3, "name": "xl_style.safetensors", "sizeKB": 100,
                                                          "primary": True, "type": "Model"}])
EMB = {"id": 777, "modelId": 77, "name": "v2", "baseModel": "SD 1.5", "usageControl": "Download", "status": "Published",
       "trainedWords": ["EasyNegative"], "model": {"name": "EasyNegative"},
       "files": [{"id": 4, "name": "EasyNegative.safetensors", "sizeKB": 24, "primary": True, "type": "Model"}]}
GEN_ONLY = dict(DREAMSHAPER, id=9999, usageControl="Generation")


class FakeEnv(R.Env):
    def __init__(self, installed=(), versions=None, disk=500 * GB, gpu=None, nodes=CORE_NODES, hf_token=False,
                 library=None):
        super().__init__(None)
        self._installed = {(f, n) for f, n in installed}
        self._v = versions or {}
        self._disk = disk
        self._gpu = gpu if gpu is not None else {"kind": "mps", "name": "mps", "total": 24 * GB, "shared": True}
        self._nodes = nodes
        self._hf = hf_token
        self._library = library or {}
        self.lookups = []

    def library_files(self, folder):
        return list(self._library.get(folder) or [])

    async def version_info(self, vid):
        self.lookups.append(vid)
        return self._v.get(int(vid), {"error": "HTTP Error: 404", "status_code": 404})

    def installed(self, folder, filename, version_id=None, sha256=None):
        if (folder, filename) in self._installed:
            return {"path": f"/models/{folder}/{filename}", "name": filename}
        return None

    def disk_free(self, folder):
        return self._disk

    def gpu(self):
        return self._gpu

    def node_classes(self):
        return self._nodes

    def hf_token_available(self):
        return self._hf


def run(form, target="local", **env):
    e = FakeEnv(**env)
    return asyncio.run(R.resolve(form, target, e)), e


def sd1_form(**kw):
    f = F.default_form("sd1")
    f.update({"prompt": "a cat", "seed": 1})
    f.update(kw)
    return f


V = {128713: DREAMSHAPER, 555: LORA, 556: XL_LORA, 777: EMB, 9999: GEN_ONLY}


class ResolveSD(unittest.TestCase):
    def test_fresh_machine_downloads_everything(self):
        f = sd1_form(resources=[{"source": "civitai", "type": "lora", "version_id": 555, "strength": 0.7}])
        res, env = run(f, versions=V)
        self.assertEqual([x["state"] for x in res["files"]], ["download", "download"])
        self.assertEqual(res["files"][0]["folder"], "checkpoints")
        self.assertEqual(res["files"][1]["folder"], "loras")
        self.assertEqual(res["download_bytes"], int(2082642.0 * 1024) + 9000 * 1024)
        self.assertTrue(res["can_run"]["local"])
        self.assertEqual(res["plan"]["checkpoint"], "DreamShaper8_pruned.safetensors")
        self.assertEqual(res["plan"]["loras"], [{"name": "tiny_style.safetensors", "strength": 0.7}])
        self.assertEqual(len(res["downloads"]), 2)
        self.assertEqual(res["downloads"][0], {"source": "civitai", "model_version_id": 128713, "file_id": 1,
                                               "folder": "checkpoints"})
        self.assertNotIn("download", res["files"][0])
        self.assertEqual(res["files"][0]["thumbnail"], {"url": "https://image.civitai.com/x/abc/original=true/1.jpeg",
                                                         "type": "image", "nsfw_level": 2})
        self.assertIsNone(res["files"][1]["thumbnail"])  # the LoRA's version has no images

    def test_installed_files_not_downloaded(self):
        res, _ = run(sd1_form(), versions=V, installed=[("checkpoints", "DreamShaper8_pruned.safetensors")])
        self.assertEqual(res["files"][0]["state"], "installed")
        self.assertEqual(res["download_bytes"], 0)
        self.assertEqual(res["downloads"], [])

    def test_embedding_and_trigger(self):
        f = sd1_form(resources=[{"source": "civitai", "type": "embedding", "version_id": 777, "negative": True}])
        res, _ = run(f, versions=V, installed=[("embeddings", "EasyNegative.safetensors")])
        self.assertEqual(res["plan"]["embeddings"], [{"name": "EasyNegative", "triggers": ["EasyNegative"],
                                                      "negative": True}])

    def test_wrong_base_model_warns(self):
        f = sd1_form(resources=[{"source": "civitai", "type": "lora", "version_id": 556}])
        res, _ = run(f, versions=V)
        self.assertTrue(any(w["code"] == "base_model" for w in res["warnings"]))
        self.assertTrue(res["can_run"]["local"])

    def test_generation_only_blocks_local(self):
        f = sd1_form(model=dict(F.default_form("sd1")["model"], version_id=9999))
        res, _ = run(f, versions=V)
        self.assertFalse(res["can_run"]["local"])
        b = next(b for b in res["blockers"] if b["code"] == "not_local")
        self.assertEqual(b["switch_to"], "civitai")
        self.assertIn("generation only", res["can_run"]["why"]["local"])

    def test_missing_version(self):
        f = sd1_form(model=dict(F.default_form("sd1")["model"], version_id=4242))
        res, _ = run(f, versions=V)
        self.assertTrue(any(b["code"] == "model_lookup" for b in res["blockers"]))
        self.assertFalse(res["can_run"]["local"])

    def test_not_enough_disk(self):
        res, _ = run(sd1_form(), versions=V, disk=1 * GB)
        b = next(b for b in res["blockers"] if b["code"] == "disk")
        self.assertEqual(b["switch_to"], "civitai")
        self.assertFalse(res["can_run"]["local"])
        self.assertTrue(res["can_run"]["civitai"])

    def test_gpu_unified_memory(self):
        res, _ = run(sd1_form(), versions=V)
        self.assertEqual(res["gpu"]["fits"], "yes")
        self.assertTrue(res["gpu"]["shared"])
        self.assertIn("24 GB shared", res["gpu"]["label"])
        res, _ = run(sd1_form(), versions=V, gpu={"kind": "cuda", "name": "x", "total": 2 * GB, "shared": False})
        self.assertEqual(res["gpu"]["fits"], "no")
        self.assertTrue(any(w["code"] == "gpu" for w in res["warnings"]))
        self.assertTrue(res["can_run"]["local"])  # a warning, not a blocker

    def test_controlnet_needs_aux(self):
        img = {"filename": "pose.png", "subfolder": "", "type": "input"}
        f = sd1_form(control_nets=[{"image": img, "preprocessor": "openpose", "weight": 0.8}])
        res, _ = run(f, versions=V)
        self.assertEqual(res["missing_nodes"], [{"class": "AIO_Preprocessor", "pack": "comfyui_controlnet_aux"}])
        self.assertTrue(any(b["code"] == "missing_nodes" for b in res["blockers"]))
        cn = next(x for x in res["files"] if x["role"] == "controlnet")
        self.assertEqual(cn["filename"], "control_v11p_sd15_openpose_fp16.safetensors")
        # Already processed image: no preprocessor, so it can run.
        f = sd1_form(control_nets=[{"image": img, "preprocessor": "none"}])
        res, _ = run(f, versions=V)
        self.assertEqual(res["missing_nodes"], [])
        self.assertTrue(res["can_run"]["local"])

    def test_sdxl_union_controlnet(self):
        img = {"filename": "pose.png", "subfolder": "", "type": "input"}
        f = F.default_form("illustrious")
        f.update({"prompt": "x", "control_nets": [{"image": img, "preprocessor": "canny"}]})
        res, _ = run(f, versions={889818: dict(DREAMSHAPER, id=889818, baseModel="Illustrious")})
        cn = next(x for x in res["files"] if x["role"] == "controlnet")
        self.assertEqual(cn["filename"], "xinsir_controlnet_union_sdxl_promax.safetensors")
        self.assertEqual(res["plan"]["controlnets"], [{"name": cn["filename"], "union_type": "auto"}])

    def test_empty_prompt_blocks_both(self):
        res, _ = run(sd1_form(prompt=""), versions=V)
        self.assertFalse(res["can_run"]["local"])
        self.assertFalse(res["can_run"]["civitai"])


class FillAirs(unittest.TestCase):
    def test_airs_from_versions(self):
        f = sd1_form(resources=[{"source": "civitai", "type": "lora", "version_id": 555, "strength": 0.5},
                                {"source": "civitai", "type": "lora", "version_id": 1, "air": "urn:keep"}])
        f["model"] = dict(f["model"], air=None)
        out = asyncio.run(R.fill_airs(f, FakeEnv(versions=V)))
        self.assertEqual(out["model"]["air"], "urn:air:sd1:checkpoint:civitai:4384@128713")  # from the version
        self.assertEqual(out["resources"][0]["air"], "urn:air:sd1:lora:civitai:55@555")      # built
        self.assertEqual(out["resources"][1]["air"], "urn:keep")
        self.assertIsNone(f["model"]["air"])  # the input isn't changed


class StartForm(unittest.TestCase):
    def job(self, form):
        return types.SimpleNamespace(form=form)

    def test_last_used_installed_model(self):
        f = sd1_form()
        env = FakeEnv(versions=V, installed=[("checkpoints", "DreamShaper8_pruned.safetensors")])
        out = R.start_form(env, [self.job(dict(f, mode="upscale")), self.job(f)])
        self.assertEqual((out["ecosystem"], out["model"]["version_id"], out["start_reason"]), ("sd1", 128713, "last_used"))

    def test_last_used_but_deleted_falls_back(self):
        f = sd1_form()
        out = R.start_form(FakeEnv(versions=V), [self.job(f)])
        self.assertEqual(out["start_reason"], "default")
        self.assertEqual(out["ecosystem"], F.DEFAULT_ECOSYSTEM)

    def test_installed_builtin(self):
        env = FakeEnv(installed=[("diffusion_models", "z_image_turbo_int8_convrot.safetensors")])
        out = R.start_form(env, [])
        self.assertEqual((out["ecosystem"], out["model"], out["steps"]), ("z_image", {"source": "builtin", "id": "turbo"}, 8))

    def test_library_checkpoint(self):
        rows = [
            {"filename": "dream.safetensors", "subdir": "sd15", "civitai": {"model_id": 4384, "version_id": 128713,
             "name": "DreamShaper", "version_name": "8", "base_model": "SD 1.5"}},
            {"filename": "v6.safetensors", "subdir": "", "civitai": {"model_id": 257749, "version_id": 290640,
             "name": "Pony Diffusion V6 XL", "version_name": "V6", "base_model": "Pony"}},
            {"filename": "mystery.safetensors", "subdir": "", "civitai": None}]
        out = R.start_form(FakeEnv(library={"checkpoints": rows}), [])
        self.assertEqual((out["ecosystem"], out["model"]["version_id"], out["start_reason"]), ("pony", 290640, "installed"))
        only_sd = R.start_form(FakeEnv(library={"checkpoints": rows[:1]}), [])
        self.assertEqual((only_sd["ecosystem"], only_sd["model"]["filename"]), ("sd1", "sd15/dream.safetensors"))


class GraphForForm(unittest.TestCase):
    def test_graph_and_workflow(self):
        out = asyncio.run(R.graph_for_form(sd1_form(seed=77), FakeEnv(versions=V)))
        ks = next(n for n in out["prompt"].values() if n["class_type"] == "KSampler")
        self.assertEqual(ks["inputs"]["seed"], 77)
        self.assertEqual(len(out["workflow"]["nodes"]), len(out["prompt"]))

    def test_api_only_has_no_graph(self):
        f = F.default_form("gpt_image")
        f["prompt"] = "x"
        self.assertIsNone(asyncio.run(R.graph_for_form(f, FakeEnv())))


class ResolveTemplates(unittest.TestCase):
    def test_z_image_builtin_with_companions(self):
        f = F.default_form("z_image")
        f["prompt"] = "a cat"
        res, _ = run(f)
        roles = [(x["role"], x["folder"], x["filename"]) for x in res["files"]]
        self.assertEqual(roles[0], ("diffusion_model", "diffusion_models", "z_image_turbo_int8_convrot.safetensors"))
        self.assertIn(("text_encoder", "text_encoders", "qwen_3_4b.safetensors"), roles)
        self.assertIn(("vae", "vae", "ae.safetensors"), roles)
        self.assertEqual(res["plan"]["recipe"], "z_image_turbo")
        self.assertEqual(res["plan"]["clip"], ["qwen_3_4b.safetensors"])
        self.assertTrue(all(d["source"] == "catalog" for d in res["downloads"]))
        self.assertTrue(res["can_run"]["local"])

    def test_installed_companion_variant_preferred(self):
        f = F.default_form("z_image")
        f["prompt"] = "a cat"
        res, _ = run(f, installed=[("text_encoders", "qwen_3_4b_fp4_mixed.safetensors")])
        self.assertEqual(res["plan"]["clip"], ["qwen_3_4b_fp4_mixed.safetensors"])
        te = next(x for x in res["files"] if x["role"] == "text_encoder")
        self.assertEqual(te["state"], "installed")

    def test_gated_hf_model_needs_token(self):
        eco = F.ECOSYSTEMS["flux2_klein_9b"]
        saved = eco["builtin_models"]
        eco["builtin_models"] = [dict(saved[0], variant_id="main:flux2_klein_9b:flux-2-klein-9b-fp8.safetensors")]
        self.addCleanup(lambda: eco.__setitem__("builtin_models", saved))
        f = F.default_form("flux2_klein_9b")
        f.update({"prompt": "x"})
        res, _ = run(f)
        main = res["files"][0]
        self.assertEqual(main["state"], "unavailable")
        self.assertIn("Hugging Face token", main["why"])
        self.assertFalse(res["can_run"]["local"])
        res, _ = run(f, hf_token=True)
        self.assertEqual(res["files"][0]["state"], "download")

    def test_qwen_edit_uses_edit_model(self):
        f = F.default_form("qwen_image")
        f.update({"prompt": "make it red", "operation": "editImage",
                  "image": {"filename": "a.png", "subfolder": "", "type": "input"}})
        res, _ = run(f)
        self.assertEqual(res["plan"]["recipe"], "qwen_image_edit")
        self.assertEqual(res["plan"]["unet"], "qwen_image_edit_2511_fp8mixed.safetensors")

    def test_wan_a14b_two_unets(self):
        f = F.default_form("wan22_a14b")
        f["prompt"] = "x"
        res, _ = run(f)
        self.assertEqual(len(res["plan"]["unet"]), 2)

    def test_api_only_explains_and_suggests_civitai(self):
        f = F.default_form("gpt_image")
        f["prompt"] = "x"
        res, _ = run(f)
        self.assertFalse(res["can_run"]["local"])
        self.assertTrue(res["can_run"]["civitai"])
        b = next(b for b in res["blockers"] if b["code"] == "not_local")
        self.assertEqual(b["switch_to"], "civitai")
        self.assertIn("maker's servers", b["message"])
        self.assertIsNone(res["plan"])

    def test_open_families_run_here(self):
        for eco in ("ernie", "chroma", "krea2", "minimax_h3_image", "anima"):
            f = F.default_form(eco)
            f["prompt"] = "x"
            res, _ = run(f)
            self.assertTrue(res["can_run"]["local"], (eco, res["can_run"]))


if __name__ == "__main__":
    unittest.main()
