"""Tests for server/routes/Gallery.py (session D): meta unwrapping, meta.comfy parsing, settings, resource
references, card mapping, view parameters and resource resolution against the library. No network.

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest tests.test_gallery_mapping -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import json
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY = os.environ.get("COMFYUI_PATH", "")
if not COMFY or not os.path.isfile(os.path.join(COMFY, "folder_paths.py")):
    raise unittest.SkipTest("Set COMFYUI_PATH to a ComfyUI checkout to run these tests")


def setUpModule():
    """Set up ComfyUI here, not at import: test_helpers must get its own folder_paths base when it loads first."""
    global G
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
    from civicomfy.server.routes import Gallery as G  # noqa: E402


UI = {"nodes": [{"id": 1, "type": "KSampler"}], "links": []}
API = {"3": {"class_type": "KSampler", "inputs": {}}}
ITEM = {
    "id": 151143111, "url": "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/abc/original=true/abc.jpeg",
    "width": 896, "height": 1152, "nsfwLevel": "None", "browsingLevel": 1, "type": "image",
    "username": "maker", "baseModel": "Flux.1 D", "postId": 9, "createdAt": "2026-12-01T00:00:00Z",
    "stats": {"likeCount": 10, "heartCount": 5, "commentCount": 2, "dislikeCount": 1},
    "modelVersionIds": [111, 222],
    "meta": {"prompt": "a jazz singer", "negativePrompt": "blurry", "sampler": "Euler", "steps": 28,
             "cfgScale": 3.5, "seed": 42, "Size": "896x1152", "clipSkip": 2,
             "civitaiResources": [{"type": "checkpoint", "modelVersionId": 111},
                                  {"type": "lora", "weight": 0.8, "modelVersionId": 333}],
             "resources": [{"name": "x", "type": "lora", "hash": "ABCDEF0123"}],
             "comfy": json.dumps({"prompt": API, "workflow": UI})},
}


class MappingTests(unittest.TestCase):
    def test_unwrap(self):
        self.assertEqual(G.unwrap_meta({"id": 1, "meta": {"prompt": "x"}}), {"prompt": "x"})
        self.assertEqual(G.unwrap_meta({"prompt": "y"}), {"prompt": "y"})
        self.assertEqual(G.unwrap_meta(None), {})

    def test_parse_comfy(self):
        self.assertEqual(G.parse_comfy({"comfy": json.dumps({"prompt": API, "workflow": UI})}),
                         {"workflow": UI, "prompt": API})
        only_api = G.parse_comfy({"comfy": json.dumps({"prompt": API})})
        self.assertIsNone(only_api["workflow"])
        self.assertEqual(only_api["prompt"], API)
        nested_str = G.parse_comfy({"comfy": json.dumps({"prompt": json.dumps(API), "workflow": json.dumps(UI)})})
        self.assertEqual(nested_str["workflow"], UI)
        self.assertEqual(G.parse_comfy({"comfy": "{not json"}), {"workflow": None, "prompt": None})
        self.assertEqual(G.parse_comfy({"workflow": "txt2img"}), {"workflow": None, "prompt": None})

    def test_settings(self):
        s = G.settings_from_meta(ITEM["meta"], ITEM)
        self.assertEqual((s["prompt"], s["negative"], s["sampler"], s["steps"], s["cfg"], s["seed"]),
                         ("a jazz singer", "blurry", "Euler", 28, 3.5, 42))
        self.assertEqual(s["size"], {"width": 896, "height": 1152})
        self.assertEqual(G.settings_from_meta({"steps": "20", "CFG scale": "7.5"})["cfg"], 7.5)

    def test_resource_refs(self):
        refs, hashes = G.resource_refs(ITEM["meta"], ITEM)
        self.assertEqual([r["version_id"] for r in refs], [111, 333, 222])
        self.assertEqual(refs[1]["weight"], 0.8)
        self.assertEqual(hashes, ["abcdef0123"])

    def test_map_item(self):
        c = G.map_item(ITEM, "civitai.com")
        self.assertTrue(c["has_workflow"])
        self.assertEqual(c["nsfw_level"], 1)
        self.assertIn("width=450", c["thumb"])
        self.assertEqual(c["stats"]["reactions"], 15)
        self.assertEqual(c["page_url"], "https://civitai.com/images/151143111")
        v = G.map_item(dict(ITEM, type="video", url="https://image.civitai.com/a/b/original=true/b.mp4"))
        self.assertEqual(v["thumb"], "https://image.civitai.com/a/b/width=450/b.mp4")
        self.assertIn("anim=false", v["poster"])
        a = G.map_item(dict(ITEM, type="audio", url="https://image.civitai.com/a/c/original=true/c.mp3"))
        self.assertEqual((a["type"], a["thumb"], a["url"]), ("audio", None, "https://image.civitai.com/a/c/original=true/c.mp3"))
        no_wf = G.map_item(dict(ITEM, meta={"prompt": "x"}))
        self.assertFalse(no_wf["has_workflow"])

    def test_nsfw_levels(self):
        self.assertEqual(G.nsfw_level_num({"nsfwLevel": "Mature"}), 4)
        self.assertEqual(G.nsfw_level_num({"nsfwLevel": "X"}), 8)
        self.assertEqual(G.nsfw_level_num({"browsingLevel": 16}), 16)
        self.assertEqual(G.clamp_browsing_level("99"), 31)
        self.assertEqual(G.clamp_browsing_level("x"), 1)


class ParamsTests(unittest.TestCase):
    def test_feed(self):
        p, level = G.build_params({"view": "feed", "browsing_level": "7", "base_model": "Flux.1 D",
                                   "sort": "Newest", "cursor": "c1"}, None)
        self.assertEqual(level, 7)
        self.assertEqual(p["browsingLevel"], 7)
        self.assertEqual(p["baseModels"], "Flux.1 D")
        self.assertEqual(p["sort"], "Newest")
        self.assertEqual(p["period"], "Week")
        self.assertEqual(p["cursor"], "c1")
        self.assertEqual(p["withMeta"], "true")
        self.assertEqual(G.build_params({"sort": "Bogus"}, None)[0]["sort"], "Most Reactions")

    def test_mine_needs_key(self):
        with self.assertRaises(G.GalleryError) as cm:
            G.build_params({"view": "mine"}, None)
        self.assertEqual(cm.exception.code, "no_key")
        p, _ = G.build_params({"view": "mine"}, "me")
        self.assertEqual((p["username"], p["sort"], p["period"]), ("me", "Newest", "AllTime"))

    def test_model(self):
        self.assertEqual(G.build_params({"view": "model", "model_version_id": "5"}, None)[0]["modelVersionId"], 5)
        self.assertEqual(G.build_params({"view": "model", "model_id": "6"}, None)[0]["modelId"], 6)
        with self.assertRaises(G.GalleryError) as cm:
            G.build_params({"view": "model"}, None)
        self.assertEqual(cm.exception.code, "no_model")
        with self.assertRaises(G.GalleryError):
            G.build_params({"view": "nope"}, None)


class ResolveTests(unittest.TestCase):
    VERSIONS = {
        111: {"id": 111, "modelId": 1, "name": "fp8", "baseModel": "Flux.1 D", "air": "urn:air:flux1:checkpoint:civitai:1@111",
              "usageControl": "Download", "model": {"name": "Flux dev", "type": "Checkpoint"},
              "files": [{"id": 9, "name": "flux.safetensors", "primary": True, "sizeKB": 1024, "type": "Model",
                         "hashes": {"SHA256": "AA"}}]},
        333: {"id": 333, "modelId": 3, "name": "v3", "baseModel": "Flux.1 D", "air": "urn:air:flux1:lora:civitai:3@333",
              "usageControl": "Download", "model": {"name": "Portrait", "type": "LORA"},
              "files": [{"id": 8, "name": "portrait.safetensors", "primary": True, "sizeKB": 2048, "type": "Model",
                         "hashes": {"SHA256": "BB"}}]},
        444: {"id": 444, "modelId": 4, "name": "gen", "usageControl": "Generation", "model": {"name": "Gen only",
              "type": "LORA"}, "files": [{"id": 7, "name": "g.safetensors", "primary": True, "sizeKB": 1}]},
    }

    def setUp(self):
        ResolveTests._saved_folder_for = G._folder_for
        self.saved = (G.fetch_version, G._installed, G._folder_for, G.fetch_image, G.version_for_hash, G.generation_refs,
                      G._civitai_by_filename, G._hf_by_filename, G._hub_source, G._hf_gated)
        G.fetch_version = lambda host, vid: self.VERSIONS.get(vid)
        G._installed = lambda vid, sha, folder, fn: "/m/flux.safetensors" if vid == 111 else None
        G._folder_for = lambda v, f: "loras" if (v.get("model") or {}).get("type") == "LORA" else "checkpoints"
        G.fetch_image = lambda host, iid, key=None: ITEM if iid == ITEM["id"] else None
        G.version_for_hash = lambda host, h: 444
        G.generation_refs = lambda *args: []
        G._civitai_by_filename = lambda *args: None  # no network in unit tests
        G._hf_by_filename = lambda *args: None
        G._hub_source = lambda *args: None
        G._hf_gated = lambda repo: False

    def tearDown(self):
        (G.fetch_version, G._installed, G._folder_for, G.fetch_image, G.version_for_hash, G.generation_refs,
         G._civitai_by_filename, G._hf_by_filename, G._hub_source, G._hf_gated) = self.saved

    def test_states(self):
        inst = G.resolve_resource("civitai.com", {"version_id": 111})
        self.assertEqual((inst["state"], inst["installed"], inst["download"]), ("installed", True, None))
        miss = G.resolve_resource("civitai.com", {"version_id": 333, "weight": 0.8})
        self.assertEqual(miss["state"], "missing")
        self.assertEqual(miss["download"]["model_version_id"], 333)
        self.assertEqual(miss["download"]["file_id"], 8)
        self.assertEqual(miss["download"]["folder"], "loras")
        self.assertEqual(miss["download"]["size_bytes"], 2048 * 1024)
        gen = G.resolve_resource("civitai.com", {"version_id": 444})
        self.assertEqual(gen["state"], "unavailable")
        self.assertIn("generation only", gen["why"])
        gone = G.resolve_resource("civitai.com", {"version_id": 999})
        self.assertEqual(gone["state"], "unavailable")

    def test_paid_version_prechecked(self):
        paid = dict(self.VERSIONS[333], id=555, paidAccess={"permanent": True})
        self.VERSIONS[555] = paid
        saved = G._precheck
        G._precheck = lambda host, key, vid, fid, usage: {"ok": False, "code": "paid", "message": "Paid on Civitai",
                                                          "action": {"url": "https://civitai.com/models/3"}}
        try:
            r = G.resolve_resource("civitai.com", {"version_id": 555}, "k")
            self.assertEqual((r["state"], r["download"]), ("gated", None))
            self.assertEqual(r["gate"]["code"], "paid")
            G._precheck = lambda *a: {"ok": True, "checked": True, "bought": True}
            r = G.resolve_resource("civitai.com", {"version_id": 555}, "k")
            self.assertEqual(r["state"], "missing")
            self.assertTrue(r["download"]["bought"])
            G._precheck = lambda *a: {"ok": True, "checked": True, "bought": False}
            r = G.resolve_resource("civitai.com", {"version_id": 555}, "k")
            self.assertEqual((r["state"], r["gate"]["code"]), ("gated", "paid"))
        finally:
            G._precheck = saved
            self.VERSIONS.pop(555)

    def test_folder_by_type(self):
        saved = G._folder_for
        G._folder_for = ResolveTests._saved_folder_for
        try:
            self.assertEqual(G._folder_for({"model": {"type": "LORA"}, "baseModel": "Krea 2"},
                                           {"name": "Krea_2_in_real.safetensors", "type": "Model"}), "loras")
        finally:
            G._folder_for = saved

    def test_detail(self):
        d = G.image_detail("civitai.com", ITEM["id"], None)
        self.assertEqual(d["meta"]["prompt"], "a jazz singer")
        self.assertEqual(d["workflow"], {"has_ui": True, "has_prompt": True})
        self.assertEqual(d["resources"][0]["type"], "Checkpoint")
        self.assertEqual(d["missing"]["count"], 1)
        self.assertEqual(d["missing"]["bytes"], 2048 * 1024)
        ids = [r["version_id"] for r in d["resources"]]
        self.assertIn(444, ids)  # found through the meta hash
        with self.assertRaises(G.GalleryError):
            G.image_detail("civitai.com", 1, None)

    def test_unmatched_named_files(self):
        meta = {"prompt": "x", "models": ["krea.safetensors"], "vaes": ["qwen_vae.safetensors"],
                "additionalResources": [{"name": "Marc.safetensors", "type": "lora", "strength": 1}]}
        self.assertEqual([(n["filename"], n["type"]) for n in G.named_files(meta)],
                         [("krea.safetensors", "Checkpoint"), ("Marc.safetensors", "LORA"),
                          ("qwen_vae.safetensors", "VAE")])
        saved = G._installed_by_name
        G._installed_by_name = lambda t, fn: "/m/vae" if t == "VAE" else None
        G.fetch_image = lambda host, iid, key=None: {"id": 5, "modelVersionIds": [], "meta": meta}
        try:
            d = G.image_detail("civitai.com", 5, None)
        finally:
            G._installed_by_name = saved
        states = {r["name"]: r["state"] for r in d["resources"]}
        self.assertEqual(states, {"krea.safetensors": "unmatched", "Marc.safetensors": "unmatched",
                                  "qwen_vae.safetensors": "installed"})
        self.assertEqual(d["resources"][0]["search"], "krea")

    def test_generation_resources_and_exact_upscaler(self):
        upscaler = "2x-AnimeSharpV4_Fast_RCAN_PU.safetensors"
        G.fetch_image = lambda *args: {"id": 150702790, "type": "image", "modelVersionIds": [], "meta": {
            "models": ["anima_turboV11.safetensors"],
            "additionalResources": [{"name": "@sawkmm_ANIMA.safetensors", "type": "lora", "strength": 1}],
            "upscalers": [upscaler, "unknown-upscaler.safetensors"],
        }}
        generation = [
            {"version_id": 3263843, "type": "Checkpoint", "name": "Anima", "weight": 1},
            {"version_id": 3496023, "type": "LORA", "name": "Style LoRA", "weight": 1},
        ]
        versions = {
            3263843: {"modelId": 2458426, "name": "turbo-v1.1", "model": {"name": "Anima", "type": "Checkpoint"},
                      "files": [{"id": 3, "name": "anima-turbo-v1.1.gguf", "primary": True},
                                {"id": 4, "name": "anima-turbo-v1.1.safetensors"}]},
            3496023: {"modelId": 3069663, "name": "V1", "model": {"name": "Style LoRA", "type": "LORA"},
                      "files": [{"id": 8, "name": "@sawkmm_ANIMA.safetensors", "primary": True}]},
        }
        with patch.object(G, "generation_refs", return_value=generation) as refs, \
                patch.object(G, "fetch_version", side_effect=lambda host, vid: versions.get(vid)), \
                patch.object(G, "_installed_by_name", return_value=None):
            detail = G.image_detail("civitai.red", 150702790, None)
        refs.assert_called_once_with("civitai.red", 150702790, "image", None)
        anima, lora, upscale, unknown = detail["resources"]
        self.assertEqual((anima["download"]["file_id"], anima["download"]["save_as"]), (4, "anima_turboV11.safetensors"))
        self.assertEqual((lora["version_id"], lora["download"]["file_id"]), (3496023, 8))
        self.assertEqual((upscale["download"]["source"], upscale["download"]["repo"], upscale["download"]["folder"]),
                         ("catalog", "Kim2091/2x-AnimeSharpV4", "upscale_models"))
        self.assertEqual((unknown["state"], unknown["download"]), ("unmatched", None))
        self.assertEqual(detail["missing"]["count"], 3)

    def test_catalog_vae_named_by_the_workflow_is_downloadable(self):
        G.fetch_image = lambda *args: {"id": 1, "type": "video", "modelVersionIds": [], "meta": {
            "vaes": ["minimax_h3_video_vae_fp16.safetensors", "made_up_vae.safetensors"]}}
        with patch.object(G, "generation_refs", return_value=[]), patch.object(G, "_installed_by_name", return_value=None):
            known, unknown = G.image_detail("civitai.com", 1, None)["resources"]
        self.assertEqual((known["state"], known["download"]["source"], known["download"]["folder"]),
                         ("missing", "catalog", "vae"))
        self.assertEqual(known["download"]["repo"], "Comfy-Org/MiniMax-H3")
        self.assertEqual((unknown["state"], unknown["download"]), ("unmatched", None))

    def test_files_only_in_the_embedded_workflow_are_listed(self):
        prompt = {"1": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
                                                               "type": "minimax", "device": "default"}},
                  "2": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_video_vae_fp16.safetensors"}},
                  "3": {"class_type": "FrameInterpolationModelLoader", "inputs": {"model_name": "rife_v4.26.safetensors"}}}
        G.fetch_image = lambda *args: {"id": 2, "type": "video", "modelVersionIds": [], "meta": {
            "vaes": ["minimax_h3_video_vae_fp16.safetensors"], "comfy": json.dumps({"prompt": prompt})}}
        with patch.object(G, "generation_refs", return_value=[]), patch.object(G, "_installed_by_name", return_value=None):
            rows = G.image_detail("civitai.com", 2, None)["resources"]
        self.assertEqual([(r["filename"], r["type"]) for r in rows],
                         [("minimax_h3_video_vae_fp16.safetensors", "VAE"),
                          ("qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "Text encoder")])
        self.assertEqual(rows[1]["download"]["folder"], "text_encoders")

    def _detail(self, meta, generation, versions, **extra):
        G.fetch_image = lambda *args: {"id": 9, "type": "image", "modelVersionIds": [], "meta": meta}
        with patch.object(G, "generation_refs", return_value=generation), \
                patch.object(G, "fetch_version", side_effect=lambda host, vid: versions.get(vid)), \
                patch.object(G, "_installed_by_name", return_value=None):
            for name, value in extra.items():
                setattr(G, name, value)
            return G.image_detail("civitai.com", 9, None)["resources"]

    def test_two_workflow_models_one_civitai_entry_pairs_by_name(self):
        # Civitai lists only Flux.2 Klein; the workflow loads a Krea 2 finetune and a Klein int8 build.
        meta = {"models": ["krea2\\homofidelisKrea2NSFW_v10TURBOINT8Convrot.safetensors",
                           "klein9b\\flux-2-klein-9b-int8-ConvRot-comfyui.safetensors"]}
        versions = {1: {"modelId": 10, "name": "9B", "model": {"name": "Flux.2 Klein", "type": "Checkpoint"},
                        "files": [{"id": 5, "name": "flux-2-klein-9b.safetensors", "primary": True}]}}
        rows = self._detail(meta, [{"version_id": 1, "type": "Checkpoint", "name": "Flux.2 Klein", "weight": 1}], versions)
        klein = next(r for r in rows if r.get("version_id") == 1)
        self.assertEqual(klein["download"]["save_as"], "flux-2-klein-9b-int8-ConvRot-comfyui.safetensors")
        other = [r for r in rows if not r.get("version_id")]
        self.assertEqual([r["state"] for r in other], ["unmatched"])
        self.assertIn("homofidelis", other[0]["filename"])

    def test_air_names_are_civitai_versions(self):
        air = "urn:air:wanvideo-22-i2v-a14b:checkpoint:civitai:1981116@2953474"
        versions = {2953474: {"modelId": 1981116, "name": "High", "model": {"name": "DaSiWa", "type": "Checkpoint"},
                              "files": [{"id": 7, "name": "Checkpoint_2837908.safetensors", "primary": True}]}}
        rows = self._detail({"models": [air]}, [], versions)
        self.assertEqual([(r["version_id"], r["state"]) for r in rows], [(2953474, "missing")])

    def test_model_row_never_takes_the_uploads_bundled_vae(self):
        meta = {"models": ["z_image_turbo_bf16.safetensors"], "vaes": ["ae.safetensors"]}
        versions = {3: {"modelId": 30, "name": "Turbo", "model": {"name": "Z Image Turbo", "type": "Checkpoint"},
                        "files": [{"id": 1, "name": "ae.safetensors", "type": "VAE"},
                                  {"id": 2, "name": "z_image_turbo_bf16.safetensors", "type": "Diffusion Model", "primary": True}]}}
        rows = self._detail(meta, [{"version_id": 3, "type": "Checkpoint", "name": "Z Image Turbo", "weight": 1}], versions)
        self.assertEqual(rows[0]["filename"], "z_image_turbo_bf16.safetensors")
        self.assertEqual((rows[1]["filename"], rows[1]["download"]["source"]), ("ae.safetensors", "catalog"))

    def test_text_encoder_bundled_in_a_civitai_upload(self):
        meta = {"models": ["anima_baseV10.safetensors"], "comfy": json.dumps({"prompt": {
            "1": {"class_type": "CLIPLoader", "inputs": {"clip_name": "anima_baseV10_txt.safetensors", "type": "stable_diffusion"}}}})}
        versions = {4: {"modelId": 40, "name": "base-v1.0", "model": {"name": "Anima", "type": "Checkpoint"},
                        "files": [{"id": 11, "name": "qwen_3_06b_base.safetensors", "type": "Text Encoder", "sizeKB": 10},
                                  {"id": 12, "name": "anima-base-v1.0.safetensors", "type": "Model", "primary": True}]}}
        rows = self._detail(meta, [{"version_id": 4, "type": "Checkpoint", "name": "Anima", "weight": 1}], versions)
        te = next(r for r in rows if r["type"] == "Text encoder")
        self.assertEqual((te["download"]["file_id"], te["download"]["save_as"], te["download"]["folder"]),
                         (11, "anima_baseV10_txt.safetensors", "text_encoders"))

    def test_extra_file_is_missing_even_when_the_uploads_model_is_installed(self):
        r = {"version_id": 4, "model_id": 40, "name": "Anima", "version_name": "base-v1.0", "state": "installed"}
        row = G._side_file_row(r, {"id": 11, "name": "qwen_3_06b_base.safetensors", "sizeKB": 10},
                               {"filename": "anima_baseV10_txt.safetensors", "type": "Text encoder"})
        self.assertEqual((row["state"], row["download"]["file_id"]), ("missing", 11))

    def test_hf_queries_follow_repo_names(self):
        self.assertEqual(G._hf_queries("qwen3vl-4b-heretic_int8_convrot")[:2], ["qwen3-vl-4b-heretic", "qwen3-vl-4b-heretic-int8"])
        self.assertIn("qwen3-8b", G._hf_queries("qwen_3_8b_int8_convrot"))
        self.assertEqual(G._hf_queries("ViT-L-14-TEXT-detail-improved-hiT-GmP-TE-only-HF")[0], "ViT-L14-TEXT-detail")

    def test_text_encoder_found_on_hugging_face(self):
        hit = {"source": "hf", "repo": "DreamFast/Qwen3-VL-4b-Heretic-ComfyUI", "revision": "main",
               "path": "qwen3-vl-4b-heretic_int8.safetensors", "folder": "text_encoders", "size_bytes": 4500000000}
        meta = {"comfy": json.dumps({"prompt": {"1": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": "qwen3-vl-4b-heretic_int8.safetensors", "type": "krea2"}}}})}
        rows = self._detail(meta, [], {}, _hf_by_filename=lambda fn, nf: dict(hit))
        self.assertEqual((rows[0]["state"], rows[0]["download"]["repo"], rows[0]["download"]["folder"]),
                         ("missing", "DreamFast/Qwen3-VL-4b-Heretic-ComfyUI", "text_encoders"))
        self.assertIn("Hugging Face", rows[0]["why"])

    def test_downloads_keep_the_workflows_subfolder(self):
        self.assertEqual(G._workflow_subdir("Flux\\Chroma1-HD_int8crl256.safetensors"), "Flux")
        self.assertEqual(G._workflow_subdir("../evil/x.safetensors"), None)
        self.assertEqual(G._workflow_subdir("urn:air:sdxl:checkpoint:civitai:1@2"), None)
        hit = {"source": "hf", "repo": "a/b", "revision": "main", "path": "Chroma1-HD_int8crl256.safetensors",
               "folder": "diffusion_models", "size_bytes": 1}
        rows = self._detail({"models": ["Flux\\Chroma1-HD_int8crl256.safetensors"]}, [], {},
                            _hf_by_filename=lambda fn, nf: dict(hit))
        self.assertEqual(rows[0]["download"]["subdir"], "Flux")
        self.assertFalse(any(k.startswith("_") for k in rows[0]))

    def test_comfy_hub_file_wins_over_a_name_search(self):
        hub = {"source": "hf", "repo": "lightx2v/Wan2.2-Distill-Loras", "revision": "main",
               "path": "wan2.2_i2v_A14b_low_noise_lora_rank64_lightx2v_4step_1022.safetensors", "folder": "loras",
               "size_bytes": 1, "hub": "https://comfy.org/hub/models/local/x/"}
        searched = []
        rows = self._detail({"additionalResources": [{"name": hub["path"], "type": "lora", "strength": 1}]}, [], {},
                            _hub_source=lambda fn, nf: dict(hub),
                            _hf_by_filename=lambda fn, nf: searched.append(fn))
        self.assertEqual((rows[0]["download"]["repo"], rows[0]["why"]), (hub["repo"], "Official file from Comfy's model list."))
        self.assertEqual(searched, [])

    def test_gated_hugging_face_repo(self):
        def row():
            return {"state": "missing", "why": "x", "download": {"source": "hf", "repo": "black-forest-labs/FLUX.2-klein-9B"}}
        with patch.object(G, "_hf_gated", return_value=True):
            no_token, token = [row()], [row()]
            G._mark_hf_gated(no_token, False)
            G._mark_hf_gated(token, True)
        self.assertEqual((no_token[0]["state"], no_token[0]["download"], no_token[0]["gate"]["code"]), ("gated", None, "hf_gated"))
        self.assertEqual((token[0]["state"], token[0]["download"]["gated"]), ("missing", True))

    def test_workflow_weights_replace_civitais(self):
        meta = {"additionalResources": [{"name": "pencil.safetensors", "type": "lora", "strength": 0.3}]}
        versions = {5: {"modelId": 50, "name": "v1", "model": {"name": "Pencil", "type": "LORA"},
                        "files": [{"id": 3, "name": "pencil.safetensors", "primary": True}]}}
        rows = self._detail(meta, [{"version_id": 5, "type": "LORA", "name": "Pencil", "weight": 0.9}], versions)
        self.assertEqual(rows[0]["weight"], 0.3)

    def test_unlinked_file_found_by_exact_civitai_file_name(self):
        versions = {6: {"modelId": 60, "name": "v1", "model": {"name": "Add More Details", "type": "LORA"},
                        "files": [{"id": 4, "name": "more_details.safetensors", "primary": True}]}}
        ref = {"version_id": 6, "type": "LORA", "name": "Add More Details", "weight": None, "_file": "more_details.safetensors"}
        rows = self._detail({"additionalResources": [{"name": "more_details.safetensors", "type": "lora", "strength": 2}]},
                            [], versions, _civitai_by_filename=lambda *a: ref)
        self.assertEqual((rows[0]["version_id"], rows[0]["state"], rows[0]["weight"]), (6, "missing", 2))

    def test_differently_named_files_pair_with_civitai_resources(self):
        G.fetch_image = lambda *args: {"id": 150583215, "type": "image", "modelVersionIds": [], "meta": {
            "models": ["prefectAnima_v10.safetensors"],
            "additionalResources": [{"name": "bbbs", "type": "lora", "strength": 1}],
            "upscalers": ["realesrganX4plusAnime_v1.pt"],
        }}
        generation = [{"version_id": 3335043, "type": "Checkpoint", "name": "Prefect Anima", "weight": 1},
                      {"version_id": 3494588, "type": "LORA", "name": "bbbs", "weight": 1}]
        versions = {
            3335043: {"modelId": 1, "name": "v1.0", "model": {"name": "Prefect Anima", "type": "Checkpoint"},
                      "files": [{"id": 5, "name": "prefect_anima_B1.safetensors", "primary": True}]},
            3494588: {"modelId": 2, "name": "Anima", "model": {"name": "bbbs", "type": "LORA"},
                      "files": [{"id": 6, "name": "bbbs.safetensors", "primary": True}]},
            164904: {"modelId": 147821, "name": "v1", "model": {"name": "RealESRGAN_x4Plus Anime 6B", "type": "Upscaler"},
                     "files": [{"id": 7, "name": "RealESRGAN_x4plus_anime_6B.pt", "primary": True}]},
        }
        upscaler = {"version_id": 164904, "type": "Upscaler", "name": "RealESRGAN_x4Plus Anime 6B", "weight": None,
                    "_file": "RealESRGAN_x4plus_anime_6B.pt"}
        with patch.object(G, "generation_refs", return_value=generation), \
                patch.object(G, "fetch_version", side_effect=lambda host, vid: versions.get(vid)), \
                patch.object(G, "_civitai_upscaler", return_value=upscaler), \
                patch.object(G, "_installed_by_name", return_value=None):
            detail = G.image_detail("civitai.red", 150583215, None)
        self.assertEqual([r["version_id"] for r in detail["resources"]], [3335043, 3494588, 164904])
        self.assertEqual(detail["resources"][0]["download"]["save_as"], "prefectAnima_v10.safetensors")
        self.assertNotIn("save_as", detail["resources"][1]["download"])
        self.assertEqual(detail["resources"][2]["download"]["save_as"], "realesrganX4plusAnime_v1.pt")

    def test_workflow_route_logic(self):
        self.assertEqual(G.image_workflow("civitai.com", ITEM["id"], None), {"workflow": UI})
        G.fetch_image = lambda host, iid, key=None: dict(ITEM, meta={"comfy": json.dumps({"prompt": API})})
        self.assertEqual(G.image_workflow("civitai.com", 5, None), {"prompt": API})
        G.fetch_image = lambda host, iid, key=None: dict(ITEM, meta={"prompt": "x"})
        with self.assertRaises(G.GalleryError) as cm:
            G.image_workflow("civitai.com", 5, None)
        self.assertEqual(cm.exception.code, "no_workflow")


if __name__ == "__main__":
    unittest.main()
