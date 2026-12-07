"""Tests for workflow support (utils/workflows.py, server/routes/Workflows.py).

The parsing / extraction / analysis tests are pure Python (no ComfyUI, no network):

    python -m unittest discover -s tests -v

The parts that need ComfyUI (real node definitions, the user manager, filename sanitizing through
utils.helpers) run only when COMFYUI_PATH points at a ComfyUI checkout:

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest discover -s tests -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import io
import json
import os
import sys
import tempfile
import types
import unittest
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY = os.environ.get("COMFYUI_PATH", "")
HAVE_COMFY = bool(COMFY) and os.path.isfile(os.path.join(COMFY, "folder_paths.py"))
sys.dont_write_bytecode = True
_pkg = sys.modules.get("civicomfy") or types.ModuleType("civicomfy")
_pkg.__path__ = [REPO]
sys.modules["civicomfy"] = _pkg
from civicomfy.utils import workflows as W  # noqa: E402


def mkzip(members, mode=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members:
            zi = zipfile.ZipInfo(name)
            zi.compress_type = zipfile.ZIP_DEFLATED
            if mode is not None and name.endswith(".lnk.json"):
                zi.external_attr = mode << 16
            zf.writestr(zi, data)
    return buf.getvalue()


def ui(nodes, **extra):
    doc = {"last_node_id": len(nodes), "nodes": nodes, "links": [], "version": 0.4}
    doc.update(extra)
    return doc


def models_of(doc, fmt="ui", resolver=None):
    walker = W.walk_workflow(doc, fmt, resolver or W.NodeResolver(None))
    return {m["name"]: m for m in W.merge_refs([("wf", walker)])}, walker


SIMPLE = ui([{"id": 1, "type": "UNETLoader", "widgets_values": ["wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors", "default"]},
             {"id": 2, "type": "KSampler", "widgets_values": [1, "randomize", 20, 8, "euler", "normal", 1]}])


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------
class ZipSafety(unittest.TestCase):
    def test_plain_json(self):
        files, warn = W.extract_workflow_files("wf.json", b"{}")
        self.assertEqual(files[0]["data"], b"{}")
        self.assertEqual(warn, [])

    def test_traversal_absolute_and_junk_skipped(self):
        data = mkzip([("../evil.json", b"{}"), ("/abs.json", b"{}"), ("C:/win.json", b"{}"), ("a/../../x.json", b"{}"),
                      ("__MACOSX/._wf.json", b"x"), ("good/wf.json", json.dumps(SIMPLE).encode())])
        files, warn = W.extract_workflow_files("pack.zip", data)
        self.assertEqual([f["member"] for f in files], ["good/wf.json"])
        self.assertEqual(sum("unsafe" in w for w in warn), 4)

    def test_non_json_members_ignored(self):
        data = mkzip([("readme.txt", b"x"), ("img.png", b"x"), ("model.safetensors", b"x"), ("wf.JSON", b"{}")])
        files, _warn = W.extract_workflow_files("pack.zip", data)
        self.assertEqual([f["member"] for f in files], ["wf.JSON"])

    def test_no_json_at_all(self):
        with self.assertRaises(W.WorkflowError) as cm:
            W.extract_workflow_files("pack.zip", mkzip([("readme.txt", b"x")]))
        self.assertEqual(cm.exception.status, 422)

    def test_symlink_member_skipped(self):
        data = mkzip([("link.lnk.json", b"/etc/passwd"), ("ok.json", b"{}")], mode=0o120777)
        files, warn = W.extract_workflow_files("pack.zip", data)
        self.assertEqual([f["member"] for f in files], ["ok.json"])
        self.assertTrue(any("symbolic link" in w for w in warn))

    def test_oversized_member_declared(self):
        old = W.MAX_WORKFLOW_BYTES
        W.MAX_WORKFLOW_BYTES = 1000
        try:
            data = mkzip([("big.json", b"{" + b" " * 5000 + b"}"), ("ok.json", b"{}")])
            files, _ = W.extract_workflow_files("pack.zip", data)
        finally:
            W.MAX_WORKFLOW_BYTES = old
        by = {f["member"]: f for f in files}
        self.assertIsNone(by["big.json"]["data"])
        self.assertIn("Too large", by["big.json"]["error"])
        self.assertEqual(by["ok.json"]["data"], b"{}")

    def test_total_uncompressed_cap(self):
        old = W.MAX_ZIP_TOTAL_BYTES
        W.MAX_ZIP_TOTAL_BYTES = 3000
        try:
            data = mkzip([(f"w{i}.json", b"[" + b" " * 1000 + b"]") for i in range(5)])
            files, _ = W.extract_workflow_files("pack.zip", data)
        finally:
            W.MAX_ZIP_TOTAL_BYTES = old
        self.assertEqual(sum(1 for f in files if f["data"] is not None), 2)
        self.assertTrue(all(f["error"] for f in files if f["data"] is None))

    def test_streamed_size_is_capped_even_if_header_lies(self):
        # A member whose declared size passes the check but whose stream is bigger than the budget.
        data = bytearray(mkzip([("w.json", b"{" + b" " * 4000 + b"}")]))
        old = W.MAX_WORKFLOW_BYTES
        W.MAX_WORKFLOW_BYTES = 2000
        try:
            zf = zipfile.ZipFile(io.BytesIO(bytes(data)))
            info = zf.infolist()[0]
            info.file_size = 10  # lie in memory: the reader must still stop at the budget
            orig = zipfile.ZipFile.infolist
            zipfile.ZipFile.infolist = lambda self: [info] if self.filelist and self.filelist[0].filename == "w.json" else orig(self)
            try:
                files, _ = W.extract_workflow_files("pack.zip", bytes(data))
            finally:
                zipfile.ZipFile.infolist = orig
        finally:
            W.MAX_WORKFLOW_BYTES = old
        self.assertIsNone(files[0]["data"])
        self.assertTrue(files[0]["error"])

    def test_too_many_members(self):
        data = mkzip([(f"w{i}.json", b"{}") for i in range(W.MAX_ZIP_MEMBERS + 1)])
        with self.assertRaises(W.WorkflowError) as cm:
            W.extract_workflow_files("pack.zip", data)
        self.assertEqual(cm.exception.status, 413)

    def test_zip_too_large_and_not_a_zip(self):
        with self.assertRaises(W.WorkflowError) as cm:
            W.extract_workflow_files("pack.zip", b"PK\x03\x04" + b"\0" * 100)
        self.assertEqual(cm.exception.status, 422)
        old = W.MAX_ZIP_BYTES
        W.MAX_ZIP_BYTES = 10
        try:
            with self.assertRaises(W.WorkflowError) as cm:
                W.extract_workflow_files("pack.zip", mkzip([("a.json", b"{}")]))
        finally:
            W.MAX_ZIP_BYTES = old
        self.assertEqual(cm.exception.status, 413)

    def test_json_too_large(self):
        old = W.MAX_WORKFLOW_BYTES
        W.MAX_WORKFLOW_BYTES = 10
        try:
            with self.assertRaises(W.WorkflowError):
                W.extract_workflow_files("wf.json", b"{" + b" " * 100 + b"}")
        finally:
            W.MAX_WORKFLOW_BYTES = old


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
class Parsing(unittest.TestCase):
    def test_ui_api_wrapped(self):
        doc, fmt, wrapped = W.parse_workflow(json.dumps(SIMPLE).encode())
        self.assertEqual((fmt, wrapped), ("ui", False))
        api = {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "x.safetensors"}}}
        self.assertEqual(W.parse_workflow(json.dumps(api).encode())[1], "api")
        self.assertEqual(W.parse_workflow(json.dumps({"workflow": SIMPLE}).encode())[1:], ("ui", True))
        self.assertEqual(W.parse_workflow(json.dumps({"prompt": api}).encode())[1:], ("api", True))

    def test_bom_and_errors(self):
        self.assertEqual(W.parse_workflow(b"\xef\xbb\xbf" + json.dumps(SIMPLE).encode())[1], "ui")
        for bad, msg in ((b"{nope", "Invalid JSON"), (b'{"a": 1}', "not a ComfyUI workflow"), (b"[1,2]", "not a ComfyUI workflow"),
                         (b"\xff\xfe", "Invalid JSON")):
            with self.assertRaises(W.WorkflowError) as cm:
                W.parse_workflow(bad)
            self.assertEqual(cm.exception.message, msg)

    def test_node_count_includes_subgraphs(self):
        doc = ui([{"id": 1, "type": "sg-1"}], definitions={"subgraphs": [{"id": "sg-1", "nodes": [{"id": 1}, {"id": 2}]}]})
        self.assertEqual(W.node_count(doc, "ui"), 3)


# ---------------------------------------------------------------------------
# Loader extraction
# ---------------------------------------------------------------------------
class Loaders(unittest.TestCase):
    def test_core_loaders(self):
        doc = ui([
            {"id": 1, "type": "DualCLIPLoader", "widgets_values": ["clip_l.safetensors", "t5xxl_fp16.safetensors", "flux", "default"]},
            {"id": 2, "type": "CheckpointLoader", "widgets_values": ["v1-inference.yaml", "sd15.ckpt"]},
            {"id": 3, "type": "LoraLoader", "widgets_values": ["styles\\anime.safetensors", 1, 1], "mode": 4},
            {"id": 4, "type": "VAELoader", "widgets_values": ["taesd"]},
            {"id": 5, "type": "Note", "widgets_values": ["get model.safetensors"]},
            {"id": 6, "type": "SaveLora", "widgets_values": ["loras/out.safetensors"]},
            {"id": 7, "type": "CLIPVisionLoader", "widgets_values": {"clip_name": "clip_vision_h.safetensors"}},
        ])
        models, _ = models_of(doc)
        self.assertEqual(models["clip_l.safetensors"]["folder"], "text_encoders")
        self.assertEqual(models["t5xxl_fp16.safetensors"]["folder"], "text_encoders")
        self.assertEqual(models["sd15.ckpt"]["folder"], "checkpoints")
        self.assertNotIn("v1-inference.yaml", models)
        self.assertEqual(models["styles/anime.safetensors"]["folder"], "loras")
        self.assertTrue(models["styles/anime.safetensors"]["optional"])
        self.assertEqual(models["clip_vision_h.safetensors"]["folder"], "clip_vision")
        for name in ("taesd", "model.safetensors", "loras/out.safetensors", "out.safetensors"):
            self.assertNotIn(name, models)

    def test_widget_count_drift_falls_back_to_order(self):
        doc = ui([{"id": 1, "type": "UNETLoader", "widgets_values": ["flux/model.safetensors", "default", "extra"]}])
        models, _ = models_of(doc)
        self.assertEqual(models["flux/model.safetensors"]["folder"], "diffusion_models")

    def test_absolute_and_traversal_names_reduced(self):
        doc = ui([{"id": 1, "type": "VAELoader", "widgets_values": ["C:\\models\\vae\\ae.safetensors"]},
                  {"id": 2, "type": "LoraLoader", "widgets_values": ["../../x.safetensors", 1, 1]}])
        models, _ = models_of(doc)
        self.assertIn("ae.safetensors", models)
        self.assertIn("x.safetensors", models)

    def test_api_format(self):
        api = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "sdxl.safetensors"}},
               "2": {"class_type": "LoraLoader", "inputs": {"lora_name": "a.safetensors", "model": ["1", 0]}},
               "3": {"class_type": "SomeCustomLoader", "inputs": {"vae_name": "custom_vae.safetensors"}}}
        models, walker = models_of(api, "api")
        self.assertEqual(models["sdxl.safetensors"]["folder"], "checkpoints")
        self.assertEqual(models["a.safetensors"]["folder"], "loras")
        self.assertEqual(models["custom_vae.safetensors"]["folder"], "vae")  # input-name hint
        missing = W.missing_node_types([walker], {"CheckpointLoaderSimple", "LoraLoader"})
        self.assertEqual(missing, [{"type": "SomeCustomLoader", "count": 1}])

    def test_subgraph_promoted_widgets(self):
        sg = {"id": "11111111-2222-3333-4444-555555555555",
              "inputs": [{"name": "unet_name", "linkIds": [5]}, {"name": "image", "linkIds": [6]}],
              "links": [{"id": 5, "origin_id": -10, "origin_slot": 0, "target_id": 7, "target_slot": 0},
                        {"id": 6, "origin_id": -10, "origin_slot": 1, "target_id": 8, "target_slot": 0}],
              "nodes": [{"id": 7, "type": "UNETLoader", "widgets_values": ["stale.safetensors", "default"],
                         "inputs": [{"name": "unet_name", "widget": {"name": "unet_name"}, "link": 5}]},
                        {"id": 8, "type": "VAEDecode", "inputs": [{"name": "samples", "link": 6}]},
                        {"id": 9, "type": "VAELoader", "widgets_values": ["ae.safetensors"]}]}
        doc = ui([{"id": 1, "type": sg["id"], "widgets_values": ["real.safetensors"]}],
                 definitions={"subgraphs": [sg]})
        models, walker = models_of(doc)
        self.assertEqual(models["real.safetensors"]["folder"], "diffusion_models")
        self.assertEqual(models["real.safetensors"]["used_by"], ["UNETLoader"])
        self.assertNotIn("stale.safetensors", models)  # the instance value wins
        self.assertEqual(models["ae.safetensors"]["folder"], "vae")
        missing = W.missing_node_types([walker], {"UNETLoader", "VAELoader", "VAEDecode"})
        self.assertEqual(missing, [])  # subgraph instance types are never "missing"

    def test_subgraph_proxy_widgets_use_inner_values(self):
        sg = {"id": "aaaaaaaa-2222-3333-4444-555555555555", "inputs": [],
              "nodes": [{"id": 7, "type": "UNETLoader", "widgets_values": ["inner.safetensors", "default"]}]}
        doc = ui([{"id": 1, "type": sg["id"], "widgets_values": [],
                   "properties": {"proxyWidgets": [["7", "unet_name"]]}}], definitions={"subgraphs": [sg]})
        models, _ = models_of(doc)
        self.assertEqual(models["inner.safetensors"]["folder"], "diffusion_models")

    def test_group_nodes(self):
        doc = ui([{"id": 1, "type": "workflow>Loaders", "widgets_values": ["x.safetensors", "default", "vae.safetensors"]}],
                 extra={"groupNodes": {"Loaders": {"nodes": [
                     {"type": "UNETLoader", "widgets_values": ["old.safetensors", "default"]},
                     {"type": "VAELoader", "widgets_values": ["oldvae.safetensors"]}]}}})
        models, walker = models_of(doc)
        self.assertEqual(models["x.safetensors"]["folder"], "diffusion_models")
        self.assertEqual(models["vae.safetensors"]["folder"], "vae")
        self.assertEqual(W.missing_node_types([walker], {"UNETLoader", "VAELoader"}), [])

    def test_properties_models_and_custom_nodes(self):
        doc = ui([{"id": 1, "type": "WanVideoModelLoader", "widgets_values": ["wan_custom.safetensors", "bf16"],
                   "properties": {"cnr_id": "comfyui-wanvideowrapper", "models": [
                       {"name": "wan_custom.safetensors", "url": "https://huggingface.co/o/r/resolve/main/x/wan_custom.safetensors",
                        "directory": "diffusion_models"}]}},
                  {"id": 2, "type": "Power Lora Loader (rgthree)", "widgets_values": [{}, {"on": True, "lora": "detail.safetensors"}]},
                  {"id": 3, "type": "Note", "widgets_values": ["text"]}])
        models, walker = models_of(doc)
        m = models["wan_custom.safetensors"]
        self.assertEqual(m["folder"], "diffusion_models")
        self.assertTrue(m["url"].startswith("https://huggingface.co/"))
        self.assertEqual(sorted(m["discovered_by"]), ["loader", "properties"])
        self.assertEqual(models["detail.safetensors"]["folder"], "loras")
        missing = W.missing_node_types([walker], set())
        self.assertEqual({e["type"] for e in missing}, {"WanVideoModelLoader", "Power Lora Loader (rgthree)"})
        self.assertEqual(next(e for e in missing if e["type"] == "WanVideoModelLoader")["pack"], "comfyui-wanvideowrapper")

    def test_template_hints_for_a_file_no_longer_loaded_are_ignored(self):
        # Built from the Z-Image template, then switched to other files in the dropdowns: the nodes keep the
        # template's properties.models (qwen_3_4b, z_image_turbo_bf16), which the workflow no longer loads.
        hint = lambda name, folder: {"name": name, "directory": folder,  # noqa: E731
                                     "url": f"https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/{name}"}
        doc = ui([{"id": 62, "type": "CLIPLoader", "widgets_values": ["qwen_3_06b_base.safetensors", "lumina2", "default"],
                   "properties": {"models": [hint("qwen_3_4b.safetensors", "text_encoders")]}},
                  {"id": 66, "type": "UNETLoader", "widgets_values": ["unholyDesireMix_v20.safetensors", "default"],
                   "properties": {"models": [hint("z_image_turbo_bf16.safetensors", "diffusion_models")]}},
                  {"id": 63, "type": "VAELoader", "widgets_values": ["ae.safetensors"],
                   "properties": {"models": [hint("ae.safetensors", "vae")]}},
                  {"id": 64, "type": "UNETLoader", "inputs": [{"name": "unet_name", "widget": {"name": "unet_name"}, "link": 1}],
                   "properties": {"models": [hint("linked.safetensors", "diffusion_models")]}}])
        models, _ = models_of(doc)
        self.assertNotIn("qwen_3_4b.safetensors", models)
        self.assertNotIn("z_image_turbo_bf16.safetensors", models)
        self.assertIn("qwen_3_06b_base.safetensors", models)
        self.assertIn("unholyDesireMix_v20.safetensors", models)
        self.assertTrue(models["ae.safetensors"]["url"].startswith("https://huggingface.co/"))  # matching hint kept
        self.assertIn("linked.safetensors", models)  # no dropdown value: the hint is all there is

    def test_catalog_resolution_for_unknown_nodes(self):
        doc = ui([{"id": 1, "type": "MysteryNode", "widgets_values": ["umt5_xxl_fp8_e4m3fn_scaled.safetensors", "nothing.bin"]}])
        models, _ = models_of(doc)
        self.assertEqual(models["umt5_xxl_fp8_e4m3fn_scaled.safetensors"]["folder"], "text_encoders")
        self.assertTrue(models["umt5_xxl_fp8_e4m3fn_scaled.safetensors"]["folder_guessed"])
        self.assertIsNone(models["nothing.bin"]["folder"])
        index = W.catalog_variants_by_filename()
        self.assertTrue(index.get("umt5_xxl_fp8_e4m3fn_scaled.safetensors"))

    def test_hostile_input_does_not_crash(self):
        for doc in (ui([None, 1, "x", {"type": None}, {"type": "UNETLoader", "widgets_values": "x"}]),
                    ui([{"id": 1, "type": "x", "widgets_values": [[[[[[["a.safetensors"]]]]]]]}]),
                    ui([], definitions={"subgraphs": [None, {"id": 5}, {"id": "s", "inputs": [None, {"linkIds": [None]}],
                                                                         "links": [[1], None], "nodes": None}]})):
            models_of(doc)


# ---------------------------------------------------------------------------
# Links in properties.models
# ---------------------------------------------------------------------------
class LinkConversion(unittest.TestCase):
    def test_hf(self):
        s = W.convert_model_url("https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors?download=true")
        self.assertEqual((s["kind"], s["repo"], s["revision"], s["path"]),
                         ("hf", "Comfy-Org/Wan_2.2_ComfyUI_Repackaged", "main", "split_files/vae/wan_2.1_vae.safetensors"))
        s = W.convert_model_url("https://huggingface.co/a/b/blob/dev/x.safetensors")
        self.assertEqual((s["kind"], s["revision"]), ("hf", "dev"))
        self.assertEqual(W.convert_model_url("https://huggingface.co/a/b")["kind"], "link")

    def test_civitai(self):
        s = W.convert_model_url("https://civitai.com/api/download/models/1234?type=Model&format=SafeTensor&fileId=99")
        self.assertEqual((s["kind"], s["model_version_id"], s["file_id"]), ("civitai", 1234, 99))
        s = W.convert_model_url("https://civitai.red/models/55/slug?modelVersionId=66")
        self.assertEqual((s["model_id"], s["model_version_id"]), (55, 66))
        self.assertEqual(W.convert_model_url("https://civitai.com/user/foo")["kind"], "link")

    def test_other_hosts_and_junk(self):
        s = W.convert_model_url("https://github.com/x/y/releases/download/v1/model.pth")
        self.assertEqual((s["kind"], s["label"]), ("link", "github.com"))
        for bad in ("javascript:alert(1)", "file:///etc/passwd", "ftp://x/y", "", None, "https://a b", "x" * 3000):
            self.assertIsNone(W.convert_model_url(bad))

    def test_search_hint(self):
        self.assertEqual(W.search_hint("wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors"), "wan2.2 i2v high noise 14B")
        self.assertEqual(W.search_hint("sub/Flux-Dev.Q4_K_M.gguf"), "Flux Dev")


# ---------------------------------------------------------------------------
# Cache and network
# ---------------------------------------------------------------------------
class Cache(unittest.TestCase):
    def test_ids_and_eviction(self):
        a = W.workflow_id("civitai:1:*", "x.zip!a.json", b"{}")
        self.assertEqual(a, W.workflow_id("civitai:1:*", "x.zip!a.json", b"{}"))
        self.assertNotEqual(a, W.workflow_id("civitai:2:*", "x.zip!a.json", b"{}"))
        self.assertRegex(a, r"^wf_[0-9a-f]{24}$")
        c = W.WorkflowCache(ttl=1000, max_entries=2, max_bytes=10)
        c.put("1", {"data": b"12345"})
        c.put("2", {"data": b"12345"})
        c.put("3", {"data": b"1"})
        self.assertIsNone(c.get("1"))
        self.assertIsNotNone(c.get("3"))
        c2 = W.WorkflowCache(ttl=-1)
        c2.put("x", {"data": b"1"})
        self.assertIsNone(c2.get("x"))


class _Resp:
    def __init__(self, status, headers=None, body=b""):
        self.status_code, self.headers, self._body = status, headers or {}, body
        self.raw = None

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self._body), 7):
            yield self._body[i:i + 7]

    def close(self):
        pass


class _Session:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, headers=None, **kw):
        self.calls.append((url, dict(headers or {})))
        return self.routes[url.split("?")[0]]()


class Fetch(unittest.TestCase):
    def test_auth_only_to_api_hosts(self):
        sess = _Session({
            "https://civitai.com/api/download/models/1": lambda: _Resp(307, {"Location": "https://cdn.example.r2.cloudflarestorage.com/f.zip?sig=1"}),
            "https://cdn.example.r2.cloudflarestorage.com/f.zip": lambda: _Resp(200, {"Content-Disposition": 'attachment; filename="f.zip"'}, b"x" * 30),
        })
        data, name = W.fetch_capped("https://civitai.com/api/download/models/1", 100, civitai_key="KEY", hf_token="TOK",
                                    session=sess)
        self.assertEqual((data, name), (b"x" * 30, "f.zip"))
        self.assertEqual(sess.calls[0][1].get("Authorization"), "Bearer KEY")
        self.assertNotIn("Authorization", sess.calls[1][1])
        sess = _Session({
            "https://huggingface.co/a/b/resolve/main/w.json": lambda: _Resp(302, {"Location": "https://cas-bridge.xethub.hf.co/x"}),
            "https://cas-bridge.xethub.hf.co/x": lambda: _Resp(200, {}, b"{}"),
        })
        W.fetch_capped("https://huggingface.co/a/b/resolve/main/w.json", 100, civitai_key="KEY", hf_token="TOK", session=sess)
        self.assertEqual(sess.calls[0][1].get("Authorization"), "Bearer TOK")
        self.assertNotIn("Authorization", sess.calls[1][1])

    def test_refusals_and_errors(self):
        sess = _Session({"https://civitai.com/a": lambda: _Resp(302, {"Location": "http://insecure.example/x"})})
        with self.assertRaises(W.WorkflowError) as cm:
            W.fetch_capped("https://civitai.com/a", 100, session=sess)
        self.assertEqual(cm.exception.status, 400)
        sess = _Session({"https://civitai.com/a": lambda: _Resp(200, {"Content-Length": "1000"}, b"x")})
        with self.assertRaises(W.WorkflowError) as cm:
            W.fetch_capped("https://civitai.com/a", 100, session=sess)
        self.assertEqual(cm.exception.status, 413)
        sess = _Session({"https://civitai.com/a": lambda: _Resp(200, {}, b"x" * 500)})  # no length, streamed cap
        with self.assertRaises(W.WorkflowError) as cm:
            W.fetch_capped("https://civitai.com/a", 100, session=sess)
        self.assertEqual(cm.exception.status, 413)
        sess = _Session({"https://civitai.com/a": lambda: _Resp(401)})
        with self.assertRaises(W.WorkflowError) as cm:
            W.fetch_capped("https://civitai.com/a", 100, session=sess)
        self.assertEqual((cm.exception.status, cm.exception.message), (401, "Civitai API key required"))
        sess = _Session({"https://civitai.com/a": lambda: _Resp(302, {"Location": "https://civitai.com/a"})})
        with self.assertRaises(W.WorkflowError):
            W.fetch_capped("https://civitai.com/a", 100, session=sess)

    def test_workflow_files_of_a_version(self):
        self.assertTrue(W.is_workflow_file({"name": "a.zip", "type": "Archive"}, "LORA"))
        self.assertTrue(W.is_workflow_file({"name": "a.json", "type": "Config"}, "Workflows"))
        self.assertFalse(W.is_workflow_file({"name": "a.json", "type": "Config"}, "Checkpoint"))
        self.assertFalse(W.is_workflow_file({"name": "a.safetensors", "type": "Model"}, "Workflows"))


# ---------------------------------------------------------------------------
# ComfyUI-dependent parts
# ---------------------------------------------------------------------------
@unittest.skipUnless(HAVE_COMFY, "Set COMFYUI_PATH to a ComfyUI checkout to run these tests")
class WithComfy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if "folder_paths" not in sys.modules:
            tmp = tempfile.mkdtemp(prefix="civicomfy_wf_test_")
            base = os.path.join(tmp, "ComfyUI")
            for d in ("custom_nodes", "user", "input", "output", "temp", "models/loras", "models/diffusion_models"):
                os.makedirs(os.path.join(base, d), exist_ok=True)
            sys.path.insert(0, COMFY)
            import comfy.options
            comfy.options.enable_args_parsing()
            sys.argv = ["test", "--base-directory", base]
        import folder_paths
        from aiohttp import web
        srv = types.ModuleType("server")
        srv.PromptServer = type("PromptServer", (), {"instance": types.SimpleNamespace(routes=web.RouteTableDef())})
        sys.modules.setdefault("server", srv)
        cls.fp = folder_paths
        os.makedirs(os.path.join(folder_paths.models_dir, "loras"), exist_ok=True)
        open(os.path.join(folder_paths.models_dir, "loras", "wf_test_lora.safetensors"), "wb").write(b"x")
        folder_paths.filename_list_cache.clear() if hasattr(folder_paths, "filename_list_cache") else None

    def test_real_node_defs_map_combos_to_folders(self):
        fp = self.fp

        class MyLoader:
            @classmethod
            def INPUT_TYPES(cls):
                return {"required": {"strength": ("FLOAT", {}), "lora": (["None"] + fp.get_filename_list("loras"),),
                                     "mode": (["a", "b"],)}}

        nodes = types.ModuleType("nodes")
        nodes.NODE_CLASS_MAPPINGS = {"MyLoader": MyLoader}
        saved = sys.modules.get("nodes")
        sys.modules["nodes"] = nodes
        try:
            real = W.RealNodeDefs()
            info = real.info("MyLoader")
            self.assertEqual(info.widgets, ("strength", "lora", "mode"))
            self.assertEqual(info.files, {"lora": "loras"})
            self.assertIsNone(real.info("NotLoaded"))
            self.assertEqual(real.node_types(), {"MyLoader"})
            doc = ui([{"id": 1, "type": "MyLoader", "widgets_values": [1.0, "new_one.safetensors", "a"]}])
            models, _ = models_of(doc, resolver=W.NodeResolver(real))
            self.assertEqual(models["new_one.safetensors"]["folder"], "loras")
        finally:
            if saved is not None:
                sys.modules["nodes"] = saved
            else:
                sys.modules.pop("nodes", None)

    def _routes(self):
        for sub in ("civicomfy.server", "civicomfy.server.routes"):
            if sub not in sys.modules:
                m = types.ModuleType(sub)
                m.__path__ = [os.path.join(REPO, *sub.split(".")[1:])]
                sys.modules[sub] = m
        if "civicomfy.downloader.manager" not in sys.modules:
            mgr = types.ModuleType("civicomfy.downloader.manager")
            mgr.manager = types.SimpleNamespace(queue_download=lambda info: {})
            sys.modules["civicomfy.downloader.manager"] = mgr
        from civicomfy.server.routes import Workflows as WR
        return WR

    def test_names_and_subdirs(self):
        WR = self._routes()
        self.assertEqual(WR.safe_workflow_name("My Flow.json"), "My Flow.json")
        self.assertEqual(WR.safe_workflow_name("..%2f..%2fcomfy.settings"), "2f.._2fcomfy.settings.json")
        self.assertEqual(WR.safe_workflow_name("a/b\\c"), "a_b_c.json")
        self.assertEqual(WR.safe_workflow_name(""), "workflow.json")
        self.assertEqual(WR.safe_subdir("civitai"), "civitai")
        self.assertEqual(WR.safe_subdir(""), "")
        for bad in ("../x", "a/b", "..", "a\\b", 5):
            with self.assertRaises(Exception):
                WR.safe_subdir(bad)

    def test_save_through_user_manager(self):
        WR = self._routes()
        from comfy.cli_args import args
        from app.user_manager import UserManager
        user_dir = self.fp.get_user_directory()
        os.makedirs(user_dir, exist_ok=True)
        old_multi = args.multi_user
        args.multi_user = True
        try:
            with open(os.path.join(user_dir, "users.json"), "w") as fh:
                json.dump({"u1": "one"}, fh)
            um = UserManager()
            req = types.SimpleNamespace(headers={"comfy-user": "u1"})
            entry = {"name": "Flow", "format": "ui", "data": json.dumps(SIMPLE).encode()}
            out = WR.save_workflows(req, um, [("wf_" + "a" * 24, entry)], "civitai", False, {})
            self.assertEqual((out[0]["status"], out[0]["path"]), ("saved", "workflows/civitai/Flow.json"))
            self.assertTrue(os.path.isfile(os.path.join(user_dir, "u1", "workflows", "civitai", "Flow.json")))
            again = WR.save_workflows(req, um, [("wf_" + "a" * 24, entry)], "civitai", False, {})
            self.assertEqual(again[0]["status"], "exists")
            self.assertTrue(again[0]["identical"])
            entry2 = dict(entry, data=b"{}")
            diff = WR.save_workflows(req, um, [("wf_" + "b" * 24, entry2)], "civitai", False, {})
            self.assertEqual(diff[0]["suggested_name"], "Flow (2)")
            with self.assertRaises(WR.ItemError):
                WR.save_workflows(types.SimpleNamespace(headers={"comfy-user": "nobody"}), um,
                                  [("wf_" + "a" * 24, entry)], "", False, {})
        finally:
            args.multi_user = old_multi


if __name__ == "__main__":
    unittest.main()
