"""Tests for the companion catalog (companions/catalog.py). Pure Python, no network.

    python -m unittest discover -s tests -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import json
import os
import sys
import types
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
_pkg = sys.modules.get("civicomfy") or types.ModuleType("civicomfy")
_pkg.__path__ = [REPO]
sys.modules["civicomfy"] = _pkg
from civicomfy.companions import catalog as C  # noqa: E402

RAW = json.load(open(os.path.join(REPO, "companions", "catalog.json")))


def keys(base_model, version_name=""):
    return {c["key"] for c in C.get_companions(base_model, version_name)}


class Coverage(unittest.TestCase):
    def test_every_civitai_base_model_classified(self):
        for bm in RAW["base_models"]:
            with self.subTest(bm=bm):
                self.assertIsNotNone(C.get_family(bm))

    def test_named_families_resolve(self):
        for name in ("MiniMax H3", "MiniMax H3 Image", "MOSS Image", "Krea 2", "Anima", "Ernie", "Chroma",
                     "HiDream", "ZImageTurbo", "Flux.2 D", "LTXV 2.5", "Wan Video 2.2 TI2V-5B", "Qwen"):
            with self.subTest(name=name):
                fam = C.get_family(name)
                self.assertIsNotNone(fam)
                self.assertEqual(fam.get("classification"), "family")

    def test_variant_ids_unique_and_hf_hashed(self):
        seen = set()
        for comp in RAW["components"].values() if isinstance(RAW["components"], dict) else RAW["components"]:
            for v in comp.get("variants", []):
                self.assertNotIn(v["id"], seen)
                seen.add(v["id"])
                src = v.get("source") or {}
                if src.get("type") == "hf" and not v.get("gated"):
                    self.assertTrue(v.get("size"), v["id"])
                    self.assertTrue(v.get("sha256"), v["id"])


class Companions(unittest.TestCase):
    def test_wan22(self):
        self.assertTrue({"umt5_xxl", "wan22_vae"} <= keys("Wan Video 2.2 TI2V-5B"))
        a14b = keys("Wan Video 2.2 I2V-A14B", "I2V HIGH")
        self.assertTrue({"umt5_xxl", "wan21_vae"} <= a14b)
        self.assertNotIn("wan22_vae", a14b)
        self.assertIsNotNone(C.find_pair_hint("Wan Video 2.2 I2V-A14B", "I2V HIGH"))

    def test_flux2_klein_text_encoders_differ(self):
        self.assertIn("qwen3_8b", keys("Flux.2 Klein 9B"))
        self.assertNotIn("qwen3_8b", keys("Flux.2 Klein 4B"))

    def test_self_contained(self):
        for bm in ("SDXL 1.0", "Illustrious", "Pony", "SD 1.5"):
            with self.subTest(bm=bm):
                self.assertEqual(C.get_companions(bm), [])

    def test_fibo2_prompt_enhancer_optional(self):
        comps = {c["key"]: c["required"] for c in C.get_companions("Fibo 2.0")}
        self.assertTrue(comps["qwen3vl_4b"])
        self.assertFalse(comps["qwen3vl_8b"])

    def test_flux3_uploads_use_klein(self):
        self.assertEqual(C.get_family("Flux.3")["id"], "flux3_klein")
        self.assertEqual(C.get_family("Qwen 3")["classification"], "api_only")
        self.assertEqual(C.get_family("Qwen 2")["id"], C.get_family("Qwen Image 2.1")["id"])

    def test_reverse_lookup(self):
        hit = C.find_family_for_file("wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors")
        self.assertEqual(hit["family"]["id"], "wan22_a14b")
        self.assertEqual(hit["role"], "main")
        comp = C.find_family_for_file("umt5_xxl_fp8_e4m3fn_scaled.safetensors")
        self.assertEqual(comp["role"], "companion")


if __name__ == "__main__":
    unittest.main()
