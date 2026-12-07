"""utils/comfy_assets.py: Civicomfy's files onto ComfyUI's Assets tab. No ComfyUI needed."""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import os
import sys
import tempfile
import types
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_pkg = sys.modules.get("civicomfy") or types.ModuleType("civicomfy")
_pkg.__path__ = [REPO]
sys.modules["civicomfy"] = _pkg
from civicomfy.utils import comfy_assets as A  # noqa: E402


class Assets(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.out = os.path.join(self.tmp, "output")
        os.makedirs(os.path.join(self.out, "civicomfy"))
        self.file = os.path.join(self.out, "civicomfy", "civitai_00001_.png")
        with open(self.file, "wb") as fh:
            fh.write(b"png")
        self.outside = os.path.join(self.tmp, "elsewhere.png")
        with open(self.outside, "wb") as fh:
            fh.write(b"png")
        self.registered, self.events = [], []
        self.manager = types.SimpleNamespace(
            enabled=True, register_executed_output=lambda p, j: self.registered.append((p, j)) or object())
        inst = types.SimpleNamespace(asset_manager=self.manager, send_sync=lambda e, d: self.events.append((e, d)))
        self.saved = {k: sys.modules.get(k) for k in ("server", "folder_paths")}
        sys.modules["server"] = types.SimpleNamespace(PromptServer=types.SimpleNamespace(instance=inst))
        sys.modules["folder_paths"] = types.SimpleNamespace(get_output_directory=lambda: self.out)

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v

    def test_registers_output_files_and_refreshes_the_tab(self):
        paths = A.output_paths([{"filename": "civitai_00001_.png", "subfolder": "civicomfy", "type": "output"}])
        self.assertEqual(A.register_outputs(paths + [self.outside, "/nope.png"], "d8ae031db074"), 1)
        # Create's job ids aren't UUIDs: the Assets tab would reject the whole list, so none is sent.
        self.assertEqual(self.registered, [(os.path.realpath(self.file), None)])
        self.assertEqual(self.events[0][0], "assets.seed.completed")
        self.assertEqual((self.events[0][1]["phase"], self.events[0][1]["created"]), ("fast", 1))

    def test_comfy_prompt_ids_are_kept(self):
        pid = "0f5c7a51-3c3e-4d6a-9a43-2b1f0c9e8d11"
        A.register_outputs([self.file], pid)
        self.assertEqual(self.registered[0][1], pid)

    def test_nothing_when_assets_are_off(self):
        self.manager.enabled = False
        self.assertEqual(A.register_outputs([self.file]), 0)
        self.assertEqual(self.events, [])


if __name__ == "__main__":
    unittest.main()
