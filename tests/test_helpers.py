"""Unit tests for Civicomfy's path-safety and Civitai parsing helpers.

Uses ComfyUI's real folder_paths with --base-directory pointed at a temp dir, so nothing
touches a real install. Run with a Python that can import ComfyUI:

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest discover -s tests -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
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
TMP = tempfile.mkdtemp(prefix="civicomfy_test_")
# Test files share one process under `discover`: reuse folder_paths if an earlier file set it up.
if "folder_paths" in sys.modules:
    BASE = os.path.dirname(sys.modules["folder_paths"].models_dir)
else:
    BASE = os.path.join(TMP, "ComfyUI")
for d in ("custom_nodes/SomeNode", "user", "input", "output", "temp",
          "models/checkpoints", "models/loras", "models/diffusion_models", "models/text_encoders"):
    os.makedirs(os.path.join(BASE, d), exist_ok=True)

sys.path.insert(0, COMFY)
import comfy.options  # noqa: E402

comfy.options.enable_args_parsing()
sys.argv = ["test", "--base-directory", BASE]
import folder_paths  # noqa: E402

# The plugin imports ComfyUI's `server` module; give it a stand-in route table.
from aiohttp import web  # noqa: E402

_srv = types.ModuleType("server")
_srv.PromptServer = type("PromptServer", (), {"instance": types.SimpleNamespace(routes=web.RouteTableDef())})
sys.modules.setdefault("server", _srv)

# Import the plugin as a package without running its __init__ (which registers routes).
_pkg = types.ModuleType("civicomfy")
_pkg.__path__ = [REPO]
sys.modules["civicomfy"] = _pkg
from civicomfy.utils import helpers as H  # noqa: E402

H.CUSTOM_ROOTS_FILE = os.path.join(TMP, "custom_roots.json")
H.ROOT_SETTINGS_FILE = os.path.join(TMP, "root_settings.json")
MODELS = os.path.join(BASE, "models")


class ParseCivitaiInput(unittest.TestCase):
    def test_forms(self):
        cases = {
            "12345": (12345, None),
            " 12345 ": (12345, None),
            "https://civitai.com/models/12345": (12345, None),
            "https://civitai.red/models/12345/some-slug?modelVersionId=678": (12345, 678),
            "https://www.civitai.com/models/12345/slug": (12345, None),
            "https://civitai.green/models/12345": (12345, None),
            "https://civitai.red/model-versions/678": (None, 678),
            "https://civitai.com/api/download/models/678": (None, 678),
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(H.parse_civitai_input(raw), expected)

    def test_rejects_other_hosts(self):
        for raw in ("https://evil.example/models/12345", "https://civitai.com.evil.example/models/1", "", "abc"):
            with self.subTest(raw=raw):
                self.assertEqual(H.parse_civitai_input(raw), (None, None))


class SanitizeFilename(unittest.TestCase):
    def test_strips_paths_and_bad_chars(self):
        for raw in ("../../etc/passwd", "a/b\\c.safetensors", "x<>:|?*.ckpt"):
            with self.subTest(raw=raw):
                out = H.sanitize_filename(raw)
                self.assertNotIn("/", out)
                self.assertNotIn("\\", out)
                self.assertNotIn("..", out.replace(".safetensors", "").replace(".ckpt", ""))

    def test_windows_reserved(self):
        self.assertNotEqual(H.sanitize_filename("CON").upper(), "CON")
        self.assertNotEqual(H.sanitize_filename("nul.txt").lower(), "nul.txt")


class SelectPrimaryFile(unittest.TestCase):
    def test_prefers_primary_safetensors(self):
        files = [
            {"id": 1, "name": "a.ckpt", "primary": False, "downloadUrl": "u1", "metadata": {"format": "PickleTensor"}},
            {"id": 2, "name": "b.safetensors", "primary": True, "downloadUrl": "u2", "metadata": {"format": "SafeTensor"}},
        ]
        self.assertEqual(H.select_primary_file(files)["id"], 2)

    def test_skips_files_without_url(self):
        files = [{"id": 1, "name": "a.safetensors", "primary": True},
                 {"id": 2, "name": "b.safetensors", "downloadUrl": "u2"}]
        self.assertEqual(H.select_primary_file(files)["id"], 2)

    def test_empty(self):
        self.assertIsNone(H.select_primary_file([]))


class ModelTypeResolution(unittest.TestCase):
    def test_known_types(self):
        expected = {
            "checkpoint": "checkpoints", "checkpoints": "checkpoints", "Checkpoint": "checkpoints",
            "LORA": "loras", "lora": "loras", "LoCon": "loras", "DoRA": "loras",
            "TextualInversion": "embeddings", "UNet": "diffusion_models", "TextEncoder": "text_encoders",
            "VAE": "vae", "Upscaler": "upscale_models",
        }
        for raw, folder in expected.items():
            with self.subTest(raw=raw):
                self.assertEqual(H.resolve_model_type_folder(raw), folder)

    def test_rejects_unsafe_types(self):
        for raw in ("custom_nodes", "../../x", "/tmp/x", "..", "", "user", "input", "output", "loras/../../"):
            with self.subTest(raw=raw):
                self.assertIsNone(H.resolve_model_type_folder(raw))


class DownloadTarget(unittest.TestCase):
    def test_normal_target(self):
        t = H.resolve_download_target("LORA", "style.safetensors", subdir="sdxl/style")
        self.assertTrue(t["output_path"].startswith(os.path.realpath(MODELS)) or t["output_path"].startswith(MODELS))
        self.assertTrue(t["output_path"].endswith(os.path.join("loras", "sdxl", "style", "style.safetensors")))

    def test_attacks_rejected(self):
        attacks = [
            dict(model_type="custom_nodes", filename="x.safetensors"),
            dict(model_type="../../x", filename="x.safetensors"),
            dict(model_type="/tmp/x", filename="x.safetensors"),
            dict(model_type="lora", filename="x.py"),
            dict(model_type="lora", filename="../x.safetensors"),
            dict(model_type="lora", filename="x.safetensors", save_root="/etc"),
            dict(model_type="lora", filename="x.safetensors", save_root=os.path.join(BASE, "custom_nodes")),
        ]
        for kw in attacks:
            with self.subTest(**kw):
                with self.assertRaises(H.PathValidationError):
                    H.resolve_download_target(**kw)

    def test_subdir_traversal_stays_inside(self):
        try:
            t = H.resolve_download_target("lora", "x.safetensors", subdir="../../custom_nodes")
        except H.PathValidationError:
            return
        root = os.path.realpath(t["root"])
        self.assertTrue(os.path.realpath(t["output_path"]).startswith(root + os.sep))


if __name__ == "__main__":
    unittest.main()
