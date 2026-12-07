"""Comfy's model list parsing (utils/comfy_hub.py). No network."""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import os
import sys
import types
import unittest
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_pkg = sys.modules.get("civicomfy") or types.ModuleType("civicomfy")
_pkg.__path__ = [REPO]
sys.modules["civicomfy"] = _pkg
from civicomfy.utils import comfy_hub as H  # noqa: E402

INDEX = """# Supported models in ComfyUI
## Models
- [qwen3vl_4b_int8_convrot.safetensors](https://comfy.org/hub/models/local/qwen3vl-4b-int8-convrot.md): Qwen3vl 4b INT8 Convrot, Text encoder, 4.86 GB, ComfyUI/models/text_encoders/, 4 workflow templates
- [ae.safetensors](https://comfy.org/hub/models/local/ae.md): Ae, VAE, 335 MB, ComfyUI/models/vae/, 43 workflow templates
- [broken line](https://example.com/x.md): nothing
"""
PAGE = """# qwen3vl_4b_int8_convrot.safetensors
- Folder: ComfyUI/models/text_encoders/
- Weights: https://huggingface.co/black-forest-labs/flux-3-image-klein-comfy/resolve/main/text_encoders/qwen3vl_4b_int8_convrot.safetensors
"""


class _Resp:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class Hub(unittest.TestCase):
    def setUp(self):
        H._index.update(at=0.0, ok=False, files={})
        H._pages.clear()

    def test_parse_index(self):
        files = H.parse_index(INDEX)
        self.assertEqual(set(files), {"qwen3vl_4b_int8_convrot.safetensors", "ae.safetensors"})
        self.assertEqual(files["ae.safetensors"]["folder"], "vae")
        self.assertEqual(files["ae.safetensors"]["size"], 335 * 1024 ** 2)

    def test_only_hugging_face_resolve_urls(self):
        self.assertEqual(H.parse_hf_weights("https://huggingface.co/a/b/resolve/main/x/y.safetensors"),
                         {"repo": "a/b", "revision": "main", "path": "x/y.safetensors"})
        self.assertIsNone(H.parse_hf_weights("https://huggingface.co/a/b/blob/main/y.safetensors"))
        self.assertIsNone(H.parse_hf_weights("https://example.com/a/b/resolve/main/y.safetensors"))
        self.assertIsNone(H.parse_hf_weights("https://huggingface.co/a/b/resolve/main/../y.safetensors"))

    def test_lookup(self):
        pages = {H.INDEX_URL: INDEX, "https://comfy.org/hub/models/local/qwen3vl-4b-int8-convrot.md": PAGE}
        session = types.SimpleNamespace(get=lambda url, timeout=0: _Resp(pages[url]))
        with patch.object(H, "_session", return_value=session):
            hit = H.lookup("sub\\qwen3vl_4b_int8_convrot.safetensors")
            self.assertEqual((hit["repo"], hit["path"], hit["folder"]),
                             ("black-forest-labs/flux-3-image-klein-comfy",
                              "text_encoders/qwen3vl_4b_int8_convrot.safetensors", "text_encoders"))
            self.assertIsNone(H.lookup("not_on_the_list.safetensors"))


if __name__ == "__main__":
    unittest.main()
