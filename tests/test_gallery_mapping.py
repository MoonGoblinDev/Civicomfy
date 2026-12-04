"""Tests for server/routes/Gallery.py (session D): meta unwrapping, meta.comfy parsing, settings, resource
references, card mapping, view parameters and resource resolution against the library. No network.

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest tests.test_gallery_mapping -v
"""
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
        self.saved = (G.fetch_version, G._installed, G._folder_for, G.fetch_image, G.version_for_hash)
        G.fetch_version = lambda host, vid: self.VERSIONS.get(vid)
        G._installed = lambda vid, sha, folder, fn: "/m/flux.safetensors" if vid == 111 else None
        G._folder_for = lambda v, f: "loras" if (v.get("model") or {}).get("type") == "LORA" else "checkpoints"
        G.fetch_image = lambda host, iid, key=None: ITEM if iid == ITEM["id"] else None
        G.version_for_hash = lambda host, h: 444

    def tearDown(self):
        G.fetch_version, G._installed, G._folder_for, G.fetch_image, G.version_for_hash = self.saved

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
