"""create/templates_2026.py against ComfyUI's installed templates: every file, text-encoder type, sampler and scheduler
a recipe uses appears in the template it rebuilds. Skipped when the templates package isn't installed."""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import json
import os
import sys
import types
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_pkg = sys.modules.get("civicomfy") or types.ModuleType("civicomfy")
_pkg.__path__ = [REPO]
sys.modules["civicomfy"] = _pkg
from civicomfy.create import templates_2026 as T  # noqa: E402


def _template_dir():
    try:
        import comfyui_workflow_templates_json as pkg  # noqa: F401
        return os.path.join(os.path.dirname(pkg.__file__), "templates")
    except Exception:
        root = os.environ.get("COMFYUI_PATH")
        if not root:
            return None
        for dirpath, dirnames, _ in os.walk(os.path.join(root, ".venv", "lib")):
            if dirpath.endswith(os.path.join("comfyui_workflow_templates_json", "templates")):
                return dirpath
        return None


TDIR = _template_dir()


@unittest.skipUnless(TDIR and os.path.isdir(TDIR), "ComfyUI workflow templates not installed")
class MatchesOfficialTemplates(unittest.TestCase):
    def test_recipes(self):
        for key, d in T.DEFAULTS.items():
            with self.subTest(recipe=key, template=d["template"]):
                text = open(os.path.join(TDIR, d["template"]), encoding="utf-8").read()
                json.loads(text)
                for name in [d.get("unet"), d.get("ckpt"), d.get("vae"), *(d.get("clip") or []),
                             d.get("clip_type"), d.get("sampler"), d.get("scheduler")]:
                    if name:
                        self.assertTrue(f'"{name}"' in text, f"{name!r} isn't in {d['template']}")
                if d.get("sampler_node"):
                    self.assertTrue(f'"type": "{d["sampler_node"]}"' in text, d["sampler_node"])

    def test_every_family_has_a_builder_and_recipe(self):
        for eco, recipe in T.ECO_RECIPES.items():
            self.assertIn(eco, T.BUILDERS)
            self.assertIn(recipe, T.DEFAULTS)

    def test_recipe_from_names(self):
        self.assertEqual(T.recipe_for("flux3_klein", "Klein-Base flux3-image-klein-base.safetensors"), "flux3_klein_base")
        self.assertEqual(T.recipe_for("hidream", "hidream_i1_fast_fp8"), "hidream_fast")
        self.assertEqual(T.recipe_for("hidream_o1", "Standard hidream_o1_image_fp8_scaled"), "hidream_o1")
        self.assertEqual(T.recipe_for("lens", "Lens Turbo"), "lens_turbo")


if __name__ == "__main__":
    unittest.main()
