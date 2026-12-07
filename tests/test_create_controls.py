"""Every field Create shows does something: for each ecosystem, version and target, changing a shown field (negative
prompt, CFG, steps, sampler, scheduler, seed, CLIP skip, a LoRA) must change the local graph or the Civitai request.
A field the model ignores is hidden through create/form.py's control overrides (controls_for)."""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import copy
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
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from civicomfy.create import form as F  # noqa: E402
from civicomfy.create import graph_builder as GB  # noqa: E402
import test_create_graphs as TG  # noqa: E402

FIELDS = {"negative": ("negative_prompt", ("blurry", "ugly hands")), "cfg": ("cfg_scale", (3.0, 6.0)),
          "steps": ("steps", (11, 23)), "seed": ("seed", (5, 77)), "clip_skip": ("clip_skip", (1, 2)),
          "scheduler": ("scheduler", ("simple", "karras")), "sampler": ("sampler", None)}
LORA = {"type": "lora", "model_id": 9, "version_id": 99, "name": "Detail", "strength": 0.8,
        "air": "urn:air:sdxl:lora:civitai:9@99"}


def _pair(e, key):
    field, vals = FIELDS[key]
    if key == "sampler":
        s = [x["value"] for x in e.get("samplers") or []]
        vals = (s[0], s[1]) if len(s) > 1 else None
    return field, vals


def _shown(ctrl, key, form):
    v = ctrl.get(key)
    if v == "cfg>1":
        return float(form.get("cfg_scale") or 0) > 1
    return bool(v)


def _changes(form, field, a, b, out):
    f1, f2 = copy.deepcopy(form), copy.deepcopy(form)
    f1[field], f2[field] = a, b
    return out(f1) != out(f2)


def _civitai_input(form):
    try:
        return json.dumps(F.to_orchestration(form)["step"]["input"], sort_keys=True, default=str)
    except Exception as ex:  # an error is a result too: compared like any other output
        return f"error: {ex}"


def _civitai_forms():
    for eid, e in F.ECOSYSTEMS.items():
        if not e.get("civitai"):
            continue
        for m in [{"source": "builtin", "id": b["id"]} for b in e["builtin_models"]] or [None]:
            f = F.default_form(eid)
            f.update(prompt="a fox", seed=5)
            if m:
                f["model"] = m
            elif (f.get("model") or {}).get("source") != "builtin":
                f["model"] = {"source": "civitai", "model_id": 1, "version_id": 2, "name": "x",
                              "base_model": (e["base_models"] or [""])[0], "air": "urn:air:sdxl:checkpoint:civitai:1@2"}
            n, _ = F.normalize(f, "civitai")
            yield f"{eid}:{(m or {}).get('id', '-')}", e, n


class ShownFieldsAreUsed(unittest.TestCase):
    def test_local(self):
        for name, (form, plan) in TG.CASES.items():
            e = F.ECOSYSTEMS.get(form.get("ecosystem"))
            if not e:
                continue
            ctrl = F.controls_for(e, form, "local")
            for key in FIELDS:
                field, vals = _pair(e, key)
                if vals and _shown(ctrl, key, form):
                    with self.subTest(case=name, field=key):
                        self.assertTrue(_changes(form, field, *vals, lambda f: json.dumps(GB.build(f, plan)["prompt"],
                                                                                           sort_keys=True, default=str)),
                                        f"{name} shows {key} locally but its graph ignores it")

    def test_civitai(self):
        for name, e, form in _civitai_forms():
            ctrl = F.controls_for(e, form, "civitai")
            for key in FIELDS:
                field, vals = _pair(e, key)
                if vals and _shown(ctrl, key, form):
                    with self.subTest(case=name, field=key):
                        self.assertTrue(_changes(form, field, *vals, _civitai_input),
                                        f"{name} shows {key} on Civitai but the request ignores it")
            if "lora" in (ctrl.get("resources") or []):
                with self.subTest(case=name, field="lora"):
                    self.assertTrue(_changes(form, "resources", [], [LORA], _civitai_input),
                                    f"{name} offers LoRAs on Civitai but the request ignores them")


class Overrides(unittest.TestCase):
    def test_h3_image_has_no_negative_prompt(self):
        e = F.ECOSYSTEMS["minimax_h3_image"]
        for target in ("local", "civitai"):
            self.assertFalse(F.controls_for(e, F.default_form("minimax_h3_image"), target)["negative"])
        f = F.default_form("minimax_h3_image")
        f.update(prompt="x", negative_prompt="blurry")
        self.assertEqual(F.normalize(f, "civitai")[0]["negative_prompt"], "")

    def test_versions_differ(self):
        e = F.ECOSYSTEMS["hidream"]
        dev = F.controls_for(e, {"model": {"source": "builtin", "id": "dev"}}, "civitai")
        full = F.controls_for(e, {"model": {"source": "builtin", "id": "full"}}, "civitai")
        local = F.controls_for(e, {"model": {"source": "builtin", "id": "dev"}}, "local")
        self.assertFalse(dev["negative"])
        self.assertTrue(full["negative"])
        self.assertTrue(local["negative"] and local["steps"])

    def test_community_model_matches_by_base_model(self):
        e = F.ECOSYSTEMS["z_image"]
        turbo = {"source": "civitai", "version_id": 5, "base_model": "ZImageTurbo"}
        base = {"source": "civitai", "version_id": 6, "base_model": "ZImageBase"}
        self.assertFalse(F.controls_for(e, {"model": turbo}, "local")["negative"])
        self.assertTrue(F.controls_for(e, {"model": base}, "local")["negative"])


if __name__ == "__main__":
    unittest.main()
