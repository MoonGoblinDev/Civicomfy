"""What the registry review flagged: download folders can't be set over HTTP (they come from extra_model_paths.yaml
and CIVICOMFY_MODELS_DIR, registered with ComfyUI), "Show in folder" only works on ComfyUI's own computer and reveals
the file instead of opening it, and output paths resolve symlinks.

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest tests.test_folder_security -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import importlib
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY = os.environ.get("COMFYUI_PATH", "")
if not COMFY or not os.path.isfile(os.path.join(COMFY, "folder_paths.py")):
    raise unittest.SkipTest("Set COMFYUI_PATH to a ComfyUI checkout to run these tests")

sys.dont_write_bytecode = True
if "civicomfy" not in sys.modules:  # first test module to load sets up ComfyUI + the package
    _TMP0 = tempfile.mkdtemp(prefix="civicomfy_test_")
    _BASE0 = os.path.join(_TMP0, "ComfyUI")
    for d in ("user", "input", "output", "temp", "models/checkpoints", "models/loras"):
        os.makedirs(os.path.join(_BASE0, d), exist_ok=True)
    sys.path.insert(0, COMFY)
    import comfy.options  # noqa: E402

    comfy.options.enable_args_parsing()
    sys.argv = ["test", "--base-directory", _BASE0]
    import folder_paths  # noqa: E402,F401
    from aiohttp import web  # noqa: E402

    _srv = types.ModuleType("server")
    _srv.PromptServer = type("PromptServer", (), {"instance": types.SimpleNamespace(routes=web.RouteTableDef())})
    sys.modules.setdefault("server", _srv)
    _pkg = types.ModuleType("civicomfy")
    _pkg.__path__ = [REPO]
    sys.modules["civicomfy"] = _pkg

import folder_paths  # noqa: E402

from civicomfy.create import local_runner as L  # noqa: E402
from civicomfy.downloader import manager as M  # noqa: E402
from civicomfy.server import utils as SU  # noqa: E402
from civicomfy.utils import helpers as H  # noqa: E402
from civicomfy.utils import model_paths as MP  # noqa: E402

CLOUD_VARS = ("RUNPOD_POD_ID", "VAST_CONTAINERLABEL", "MODAL_TASK_ID", "MODAL_ENVIRONMENT", "CIVICOMFY_CLOUD")


def req(remote="127.0.0.1", headers=None):
    return types.SimpleNamespace(remote=remote, headers=headers or {})


def no_cloud():
    env = {k: v for k, v in os.environ.items() if k not in CLOUD_VARS}
    return mock.patch.dict(os.environ, env, clear=True)


class SameMachine(unittest.TestCase):
    def test_loopback_without_proxy(self):
        with no_cloud():
            self.assertTrue(SU.is_same_machine(req("127.0.0.1")))
            self.assertTrue(SU.is_same_machine(req("::1")))

    def test_other_computer(self):
        with no_cloud():
            self.assertFalse(SU.is_same_machine(req("192.168.1.20")))
            self.assertFalse(SU.is_same_machine(req(None)))
            self.assertFalse(SU.is_same_machine(req("not-an-ip")))

    def test_proxy_on_the_same_machine(self):
        with no_cloud():
            for h in ("X-Forwarded-For", "X-Real-IP", "Forwarded", "CF-Connecting-IP"):
                self.assertFalse(SU.is_same_machine(req("127.0.0.1", {h: "203.0.113.9"})), h)

    def test_cloud_machine(self):
        with no_cloud(), mock.patch.dict(os.environ, {"RUNPOD_POD_ID": "abc"}):
            self.assertFalse(SU.is_same_machine(req("127.0.0.1")))


class ShowInFolder(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="civicomfy_models_"))
        self.file = os.path.join(self.root, "loras", "a.safetensors")
        os.makedirs(os.path.dirname(self.file))
        open(self.file, "wb").close()
        self.m = M.DownloadManager(max_concurrent=1, history_file=os.path.join(self.root, "h.json"), start=False)
        self.m.history = [{"id": "dl_1", "status": "completed", "output_path": self.file}]
        self.roots = mock.patch.object(M.DownloadManager, "_allowed_open_roots", staticmethod(lambda: [self.root]))
        self.roots.start()

    def tearDown(self):
        self.roots.stop()
        self.m.shutdown(0.5)

    def test_macos_reveals_the_file(self):
        with mock.patch.object(M.platform, "system", return_value="Darwin"), \
                mock.patch.object(M.subprocess, "run") as run:
            self.assertTrue(self.m.open_containing_folder("dl_1")["success"])
        self.assertEqual(run.call_args[0][0], ["open", "-R", self.file])

    def test_windows_selects_the_file(self):
        with mock.patch.object(M.platform, "system", return_value="Windows"), \
                mock.patch.object(M.subprocess, "Popen") as popen:
            self.assertTrue(self.m.open_containing_folder("dl_1")["success"])
        self.assertEqual(popen.call_args[0][0], ["explorer", "/select,", self.file])

    def test_outside_the_model_folders(self):
        outside = os.path.join(os.path.realpath(tempfile.mkdtemp()), "Calculator.app", "x.txt")
        os.makedirs(os.path.dirname(outside))
        open(outside, "w").close()
        self.m.history = [{"id": "dl_2", "status": "completed", "output_path": outside}]
        with mock.patch.object(M.subprocess, "run") as run, mock.patch.object(M.subprocess, "Popen") as popen:
            self.assertFalse(self.m.open_containing_folder("dl_2")["success"])
        run.assert_not_called()
        popen.assert_not_called()

    def test_missing_file(self):
        os.remove(self.file)
        with mock.patch.object(M.subprocess, "run") as run:
            self.assertFalse(self.m.open_containing_folder("dl_1")["success"])
        run.assert_not_called()


class NoFoldersOverHttp(unittest.TestCase):
    def test_setter_routes_are_gone(self):
        mod = importlib.import_module("civicomfy.server.routes.GetModelDirs")
        self.assertFalse(hasattr(mod, "route_create_model_root"))
        self.assertFalse(hasattr(mod, "route_set_global_root"))
        self.assertTrue(hasattr(mod, "route_clear_global_root"))  # removing a saved folder is still possible
        self.assertFalse(hasattr(H, "set_global_default_root"))
        self.assertFalse(hasattr(H, "save_custom_roots"))


class RegisterWithComfyUI(unittest.TestCase):
    def setUp(self):
        self.saved = {k: (list(v[0]), v[1]) for k, v in folder_paths.folder_names_and_paths.items()}

    def tearDown(self):
        for k, (paths, exts) in self.saved.items():
            folder_paths.folder_names_and_paths[k] = (paths, exts)

    def test_models_dir_becomes_a_comfyui_folder(self):
        vol = os.path.realpath(tempfile.mkdtemp(prefix="civicomfy_vol_"))
        with mock.patch.dict(os.environ, {"CIVICOMFY_MODELS_DIR": vol}), \
                mock.patch.object(H, "load_custom_roots", return_value={}):
            added = H.register_roots_with_comfyui()
            self.assertIn(os.path.join(vol, "loras"), folder_paths.get_folder_paths("loras"))
            self.assertIn(os.path.join(vol, "checkpoints"), added)
            self.assertEqual(H.register_roots_with_comfyui(), [])  # twice adds nothing
        self.assertNotIn("custom_nodes", {os.path.basename(p) for p in added})

    def test_nothing_configured(self):
        with mock.patch.object(H, "get_global_default_root", return_value=None), \
                mock.patch.object(H, "load_custom_roots", return_value={}):
            self.assertEqual(H.register_roots_with_comfyui(), [])

    def test_yaml_files(self):
        info = H.extra_model_paths_files()
        main_dir = os.path.dirname(os.path.realpath(folder_paths.__file__))
        self.assertEqual(info["default"], os.path.join(main_dir, "extra_model_paths.yaml"))
        self.assertIsInstance(info["files"], list)

    def test_generated_yaml_is_not_offered(self):
        d = tempfile.mkdtemp()
        gen, mine = os.path.join(d, "desktop.yaml"), os.path.join(d, "mine.yaml")
        with open(gen, "w") as fh:
            fh.write("# Generated by Comfy Desktop \u2014 do not edit manually.\nx:\n  base_path: /a\n")
        with open(mine, "w") as fh:
            fh.write("mine:\n  base_path: /b\n")
        args = types.SimpleNamespace(extra_model_paths_config=[[gen, mine]])
        with mock.patch("comfy.cli_args.args", args):
            files = H.extra_model_paths_files()["files"]
        self.assertIn(mine, files)
        self.assertNotIn(gen, files)


class OutputPathSymlinks(unittest.TestCase):
    def test_symlink_out_of_the_output_folder(self):
        out = folder_paths.get_output_directory()
        os.makedirs(out, exist_ok=True)
        secret_dir = tempfile.mkdtemp(prefix="civicomfy_secret_")
        open(os.path.join(secret_dir, "s.png"), "w").close()
        link = os.path.join(out, "civicomfy_link_test")
        if os.path.lexists(link):
            os.remove(link)
        os.symlink(secret_dir, link)
        try:
            self.assertIsNone(L.output_path({"type": "output", "subfolder": "civicomfy_link_test", "filename": "s.png"}))
            self.assertIsNone(L.output_path({"type": "output", "subfolder": "..", "filename": "x.png"}))
            ok = L.output_path({"type": "output", "subfolder": "", "filename": "fine.png"})
            self.assertEqual(ok, os.path.join(os.path.realpath(out), "fine.png"))
        finally:
            os.remove(link)


class ChooseFolder(unittest.TestCase):
    """"Choose folder…": the system's dialog picks the path, which is appended to extra_model_paths.yaml."""

    def setUp(self):
        self.saved = {k: (list(v[0]), v[1]) for k, v in folder_paths.folder_names_and_paths.items()}
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="civicomfy_yaml_"))
        self.yaml = os.path.join(self.dir, "extra_model_paths.yaml")
        self.models = os.path.join(self.dir, "My Models")
        os.makedirs(self.models)
        self.p = mock.patch.object(MP, "_yaml_file", return_value=self.yaml)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        for k, (paths, exts) in self.saved.items():
            folder_paths.folder_names_and_paths[k] = (paths, exts)

    def test_appends_and_registers(self):
        mine = "# my own config\nother:\n  base_path: /somewhere\n  loras: loras\n"
        with open(self.yaml, "w") as fh:
            fh.write(mine)
        r = MP.add_folder(self.models)
        self.assertTrue(r["added"])
        text = open(self.yaml).read()
        self.assertTrue(text.startswith(mine))                       # the person's lines are kept as written
        import yaml
        data = yaml.safe_load(text)
        self.assertEqual(data["civicomfy"]["base_path"], self.models)
        self.assertTrue(data["civicomfy"]["is_default"])
        self.assertEqual(folder_paths.get_folder_paths("loras")[0], os.path.join(self.models, "loras"))
        self.assertFalse(MP.add_folder(self.models)["added"])     # twice: no second section
        self.assertEqual(open(self.yaml).read().count("base_path: " + '"' + self.models), 1)

    def test_new_file_and_second_folder(self):
        MP.add_folder(self.models)
        other = os.path.join(self.dir, "Other")
        os.makedirs(other)
        MP.add_folder(other)
        import yaml
        data = yaml.safe_load(open(self.yaml))
        self.assertEqual(data["civicomfy_2"]["base_path"], other)

    def test_refuses_system_folders_and_broken_yaml(self):
        with self.assertRaises(H.PathValidationError):
            MP.add_folder("/etc")
        with open(self.yaml, "w") as fh:
            fh.write("bad: [unclosed\n")
        with self.assertRaises(H.PathValidationError):
            MP.add_folder(self.models)
        self.assertEqual(open(self.yaml).read(), "bad: [unclosed\n")   # left untouched

    def test_chosen_folder_first_again_after_a_restart(self):
        MP.add_folder(self.models)
        app = os.path.join(self.dir, "AppShared")
        folder_paths.add_model_folder_path("loras", os.path.join(app, "loras"), is_default=True)  # an app's YAML, read later
        self.assertNotEqual(folder_paths.get_folder_paths("loras")[0], os.path.join(self.models, "loras"))
        self.assertEqual(MP.restore_chosen_default(), self.models)
        self.assertEqual(folder_paths.get_folder_paths("loras")[0], os.path.join(self.models, "loras"))

    def test_nothing_chosen(self):
        self.assertIsNone(MP.restore_chosen_default())

    def test_picker_commands(self):
        with mock.patch.object(MP.platform, "system", return_value="Darwin"), \
                mock.patch.object(MP.shutil, "which", return_value="/usr/bin/osascript"):
            self.assertEqual(MP._picker_command()[0], "osascript")
        with mock.patch.object(MP.platform, "system", return_value="Linux"), \
                mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(MP._picker_command())                 # no screen: no picker
        with mock.patch.object(MP.platform, "system", return_value="Linux"), \
                mock.patch.dict(os.environ, {"DISPLAY": ":0"}), \
                mock.patch.object(MP.shutil, "which", side_effect=lambda c: "/usr/bin/zenity" if c == "zenity" else None):
            self.assertEqual(MP._picker_command()[:3], ["zenity", "--file-selection", "--directory"])

    def test_pick_result_and_cancel(self):
        done = types.SimpleNamespace(returncode=0, stdout=(self.models + "/\n").encode())
        cancel = types.SimpleNamespace(returncode=1, stdout=b"")
        with mock.patch.object(MP, "_picker_command", return_value=["x"]), \
                mock.patch.object(MP.subprocess, "run", return_value=done):
            self.assertEqual(MP.pick_folder(), self.models)
        with mock.patch.object(MP, "_picker_command", return_value=["x"]), \
                mock.patch.object(MP.subprocess, "run", return_value=cancel):
            self.assertIsNone(MP.pick_folder())


if __name__ == "__main__":
    unittest.main()
