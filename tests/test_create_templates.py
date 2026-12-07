"""The template recipes (create/templates.py) must match ComfyUI's official templates.

Reads the installed `comfyui_workflow_templates_json` package (it comes with ComfyUI) and checks every value
`TEMPLATE_DEFAULTS` records: loader file names, text-encoder type, VAE, shift, sampler, scheduler, steps and CFG.
Steps/CFG that the template drives through switch nodes are read from the non-Lightning ("on_false") branch.
Skipped when the package isn't importable (run with ComfyUI's Python).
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
from civicomfy.create import templates as T  # noqa: E402


def _templates_dir():
    import importlib.util
    spec = importlib.util.find_spec("comfyui_workflow_templates_json")
    if not spec or not spec.submodule_search_locations:
        return None
    d = os.path.join(list(spec.submodule_search_locations)[0], "templates")
    return d if os.path.isdir(d) else None


TDIR = _templates_dir()


class Flat:
    """All nodes of a template (top level and subgraphs) with link resolution inside each graph."""

    def __init__(self, data):
        self.graphs = [data] + list(((data.get("definitions") or {}).get("subgraphs")) or [])

    def nodes(self, cls):
        for g in self.graphs:
            for n in g.get("nodes") or []:
                if n.get("type") == cls and n.get("mode", 0) not in (2, 4):
                    yield g, n

    @staticmethod
    def _link(g, link_id):
        for l in g.get("links") or []:
            if isinstance(l, list) and l[0] == link_id:
                return l[1]
            if isinstance(l, dict) and l.get("id") == link_id:
                return l.get("origin_id")
        return None

    def value(self, g, node, input_name, widget_index):
        """A widget's effective value: follows a link to a Primitive or to a switch's on_false branch."""
        for inp in node.get("inputs") or []:
            if inp.get("name") == input_name and inp.get("link") is not None:
                src = self._node(g, self._link(g, inp["link"]))
                got = self._resolve(g, src)
                if got is not None:
                    return got
                break  # a subgraph input: the template keeps the value on the widget
        return (node.get("widgets_values") or [None] * (widget_index + 1))[widget_index]

    def _node(self, g, nid):
        return next((n for n in g.get("nodes") or [] if n.get("id") == nid), None)

    def _resolve(self, g, src, depth=0):
        if src is None or depth > 5:
            return None
        if src.get("type", "").startswith("Primitive"):
            return (src.get("widgets_values") or [None])[0]
        if src.get("type") == "ComfySwitchNode":
            for inp in src.get("inputs") or []:
                if inp.get("name") == "on_false" and inp.get("link") is not None:
                    return self._resolve(g, self._node(g, self._link(g, inp["link"])), depth + 1)
        return None


@unittest.skipUnless(TDIR, "ComfyUI's workflow templates package isn't installed")
class MatchesOfficialTemplates(unittest.TestCase):
    def load(self, name):
        path = os.path.join(TDIR, name)
        if not os.path.isfile(path):
            self.skipTest(f"{name} isn't in this templates version")
        with open(path, encoding="utf-8") as fh:
            return Flat(json.load(fh))

    def widgets(self, flat, cls, idx=0):
        return [(n.get("widgets_values") or [None])[idx] for _g, n in flat.nodes(cls)]

    def test_recipes(self):
        for key, d in T.TEMPLATE_DEFAULTS.items():
            with self.subTest(recipe=key, template=d["template"]):
                t = self.load(d["template"])
                unets = d["unet"] if isinstance(d["unet"], list) else [d["unet"]]
                for u in unets:
                    self.assertIn(u, self.widgets(t, "UNETLoader"))
                clip_loaders = [n for _g, n in t.nodes("CLIPLoader")] + [n for _g, n in t.nodes("DualCLIPLoader")]
                names = {v for n in clip_loaders for v in (n.get("widgets_values") or []) if isinstance(v, str)}
                for c in d["clip"]:
                    self.assertIn(c, names)
                self.assertIn(d["clip_type"], names)
                self.assertIn(d["vae"], self.widgets(t, "VAELoader"))
                if "shift" in d:
                    shifts = self.widgets(t, "ModelSamplingAuraFlow") + self.widgets(t, "ModelSamplingSD3")
                    self.assertTrue(any(abs(float(s) - d["shift"]) < 1e-3 for s in shifts), shifts)
                self.check_sampling(t, d)

    def check_sampling(self, t, d):
        ks = list(t.nodes("KSampler"))
        ksa = list(t.nodes("KSamplerAdvanced"))
        if ks:
            g, n = ks[0]
            self.assertEqual(int(t.value(g, n, "steps", 2)), d["steps"])
            self.assertAlmostEqual(float(t.value(g, n, "cfg", 3)), d["cfg"], places=3)
            self.assertEqual(n["widgets_values"][4], d["sampler"])
            self.assertEqual(n["widgets_values"][5], d["scheduler"])
        elif ksa:
            g, n = ksa[0]
            self.assertEqual(int(t.value(g, n, "steps", 3)), d["steps"])
            self.assertAlmostEqual(float(t.value(g, n, "cfg", 4)), d["cfg"], places=3)
            self.assertEqual(n["widgets_values"][5], d["sampler"])
            self.assertEqual(n["widgets_values"][6], d["scheduler"])
            ends = [int(t.value(gg, nn, "end_at_step", 8)) for gg, nn in ksa]
            self.assertIn(d["switch_at"], ends)
        else:
            sched = list(t.nodes("Flux2Scheduler")) or list(t.nodes("BasicScheduler"))
            guid = list(t.nodes("CFGGuider"))
            sel = list(t.nodes("KSamplerSelect"))
            self.assertTrue(sched and guid and sel)
            vals = [(int(t.value(g, n, "steps", 0 if n["type"] == "Flux2Scheduler" else 1))) for g, n in sched]
            self.assertIn(d["steps"], vals)
            cfgs = [float(t.value(g, n, "cfg", 0)) for g, n in guid]
            self.assertTrue(any(abs(c - d["cfg"]) < 1e-3 for c in cfgs), cfgs)
            self.assertIn(d["sampler"], [n["widgets_values"][0] for _g, n in sel])

    def test_wan_negative_matches(self):
        t = self.load("video_wan2_2_5B_ti2v.json")
        texts = [v for _g, n in t.nodes("CLIPTextEncode") for v in (n.get("widgets_values") or [])]
        self.assertIn(T.WAN_DEFAULT_NEGATIVE, texts)


if __name__ == "__main__":
    unittest.main()
