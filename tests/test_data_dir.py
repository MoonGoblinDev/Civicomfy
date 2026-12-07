"""utils/data_dir.py: one data folder (CIVICOMFY_DATA_DIR, else ComfyUI's user/__civicomfy), moving files earlier
versions kept in the plugin folder; cloud detection and volume detection; CIVICOMFY_MODELS_DIR and the volume
preference for downloads (utils/helpers.py)."""
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_pkg = sys.modules.get("civicomfy") or types.ModuleType("civicomfy")
_pkg.__path__ = [REPO]
sys.modules["civicomfy"] = _pkg
from civicomfy.utils import data_dir as D  # noqa: E402


class DataFolder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="civicomfy_dd_")
        self.plugin = os.path.join(self.tmp, "plugin")
        self.comfy_user = os.path.join(self.tmp, "ComfyUI", "user")
        os.makedirs(self.plugin)
        os.makedirs(self.comfy_user)
        env = {k: v for k, v in os.environ.items() if k not in ("CIVICOMFY_DATA_DIR", "RUNPOD_POD_ID", "VAST_CONTAINERLABEL",
                                                                 "MODAL_TASK_ID", "MODAL_ENVIRONMENT", "CIVICOMFY_CLOUD")}
        for p in (mock.patch.dict(os.environ, env, clear=True), mock.patch.object(D, "PLUGIN_ROOT", self.plugin),
                  mock.patch.object(D, "_comfy_system_dir", return_value=os.path.join(self.comfy_user, "__civicomfy"))):
            p.start()
            self.addCleanup(p.stop)
        D.reset_for_tests()
        self.addCleanup(D.reset_for_tests)

    def _put(self, folder, name, data):
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name), "w") as fh:
            json.dump(data, fh)

    def test_defaults_to_comfyui_system_user_folder(self):
        self.assertEqual(D.data_dir(), os.path.join(self.comfy_user, "__civicomfy"))
        self.assertEqual(D.data_source(), "comfyui")

    def test_env_wins(self):
        vol = os.path.join(self.tmp, "workspace", "civicomfy")
        os.environ["CIVICOMFY_DATA_DIR"] = vol
        self.assertEqual(D.data_dir(), vol)
        self.assertEqual(D.data_source(), "env")
        self.assertTrue(os.path.isdir(vol))

    def test_moves_plugin_folder_files_once(self):
        self._put(self.plugin, "spending.json", {"daily_cap": 77})
        self._put(self.plugin, "create_jobs.json", {"jobs": []})
        d = D.data_dir()
        self.assertEqual(json.load(open(os.path.join(d, "spending.json")))["daily_cap"], 77)
        self.assertTrue(os.path.isfile(os.path.join(d, "create_jobs.json")))
        self.assertFalse(os.path.exists(os.path.join(self.plugin, "spending.json")))

    def test_existing_file_in_data_folder_wins(self):
        d = os.path.join(self.comfy_user, "__civicomfy")
        self._put(d, "spending.json", {"daily_cap": 1})
        self._put(self.plugin, "spending.json", {"daily_cap": 2})
        D.data_dir()
        self.assertEqual(json.load(open(os.path.join(d, "spending.json")))["daily_cap"], 1)
        self.assertTrue(os.path.isfile(os.path.join(self.plugin, "spending.json")))  # left alone

    def test_moving_to_a_volume_brings_comfyui_folder_files(self):
        self._put(os.path.join(self.comfy_user, "__civicomfy"), "library_cache.json", {"files": {}})
        vol = os.path.join(self.tmp, "vol")
        os.environ["CIVICOMFY_DATA_DIR"] = vol
        D.data_dir()
        self.assertTrue(os.path.isfile(os.path.join(vol, "library_cache.json")))


class Cloud(unittest.TestCase):
    def test_providers(self):
        for env, name in (({"RUNPOD_POD_ID": "x"}, "RunPod"), ({"VAST_CONTAINERLABEL": "C.1"}, "Vast.ai"),
                          ({"MODAL_TASK_ID": "ta-1"}, "Modal"), ({"CIVICOMFY_CLOUD": "1"}, "Cloud"), ({}, None)):
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(D.cloud_provider(), name)

    def test_on_volume_compares_filesystems(self):
        devs = {"/": 1, "/workspace/models": 2, "/opt/ComfyUI/models": 1}
        with mock.patch.dict(os.environ, {"RUNPOD_POD_ID": "x"}, clear=True), \
                mock.patch.object(D, "_device", side_effect=lambda p: devs.get(p)):
            self.assertTrue(D.on_volume("/workspace/models"))
            self.assertFalse(D.on_volume("/opt/ComfyUI/models"))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(D.on_volume("/workspace/models"))  # not a cloud machine: no opinion


class ModelsFolder(unittest.TestCase):
    """Downloads: CIVICOMFY_MODELS_DIR first; on a cloud machine, a registered folder on a volume beats models/."""

    def setUp(self):
        try:
            from civicomfy.utils import helpers as H
        except Exception as e:  # needs ComfyUI's folder_paths
            self.skipTest(f"helpers unavailable: {e}")
        self.H = H

    def test_env_models_dir(self):
        vol = tempfile.mkdtemp(prefix="civicomfy_models_")
        with mock.patch.dict(os.environ, {"CIVICOMFY_MODELS_DIR": vol}):
            self.assertEqual(self.H.get_global_default_root(), os.path.abspath(vol))
            self.assertEqual(self.H.global_root_source(), "env")
            self.assertEqual(self.H.get_default_root("loras"), os.path.join(os.path.abspath(vol), "loras"))

    def test_volume_folder_preferred_on_cloud(self):
        paths = ["/opt/ComfyUI/models/loras", "/workspace/models/loras"]
        with mock.patch.object(self.H, "_registered_paths", return_value=paths), \
                mock.patch.object(self.H, "is_forbidden_write_root", return_value=False), \
                mock.patch.object(D, "on_volume", side_effect=lambda p: p.startswith("/workspace")):
            self.assertEqual(self.H._preferred_registered_path("loras"), "/workspace/models/loras")
        with mock.patch.object(self.H, "_registered_paths", return_value=paths), \
                mock.patch.object(self.H, "is_forbidden_write_root", return_value=False), \
                mock.patch.object(D, "on_volume", return_value=None):  # off the cloud: ComfyUI's order
            self.assertEqual(self.H._preferred_registered_path("loras"), "/opt/ComfyUI/models/loras")


if __name__ == "__main__":
    unittest.main()
