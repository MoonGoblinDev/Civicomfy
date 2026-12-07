"""Create mode "3D" (session A): the form rules, the files each graph loads, the graphs (checked against ComfyUI's
official 3D templates), and results. Network-free; no model weights needed.

The template checks read the `comfyui_workflow_templates_json` package ComfyUI ships; they are skipped when it isn't
importable. Run:

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest discover -s tests -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
import importlib.util
import json
import os
import sys
import types
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if "civicomfy" not in sys.modules:
    _pkg = types.ModuleType("civicomfy")
    _pkg.__path__ = [REPO]
    sys.modules["civicomfy"] = _pkg

from civicomfy.create.modes import three_d as M  # noqa: E402

IMG = {"filename": "chair.png", "subfolder": "", "type": "input"}
OUT_IMG = {"filename": "render_00001_.png", "subfolder": "Civicomfy/create", "type": "output"}


def _templates_dir():
    spec = importlib.util.find_spec("comfyui_workflow_templates_json")
    if spec and spec.submodule_search_locations:
        d = os.path.join(list(spec.submodule_search_locations)[0], "templates")
        if os.path.isdir(d):
            return d
    return None


TEMPLATES = _templates_dir()


def load_template(name):
    with open(os.path.join(TEMPLATES, name), encoding="utf-8") as f:
        return json.load(f)


def template_nodes(name):
    """Every node of a template (root and subgraphs) -> {id: node}, plus the subgraph wrappers' widget values."""
    d = load_template(name)
    out = {n["id"]: n for n in d.get("nodes", [])}
    for s in (d.get("definitions") or {}).get("subgraphs", []):
        for n in s.get("nodes", []):
            out[n["id"]] = n
    return out


def form(**kw):
    raw = {"image": IMG, "views": {v: IMG for v in M.VIEWS}, "seed": 7}
    raw.update(kw)
    f, problems = M.normalize(raw)
    return f, problems


def classes(graph):
    return [n["class_type"] for n in graph["prompt"].values()]


def by_class(graph, cls):
    return [(nid, n) for nid, n in graph["prompt"].items() if n["class_type"] == cls]


@unittest.skipUnless(TEMPLATES, "comfyui_workflow_templates_json isn't installed")
class MatchesOfficialTemplates(unittest.TestCase):
    """TEMPLATE_DEFAULTS must say what the installed templates say."""

    def hunyuan_values(self, name):
        nodes = template_nodes(name).values()
        get = lambda t: next(n for n in nodes if n.get("type") == t)
        ks = get("KSampler")["widgets_values"]
        return {"ckpt": get("ImageOnlyCheckpointLoader")["widgets_values"][0], "steps": ks[2], "cfg": ks[3],
                "sampler": ks[4], "scheduler": ks[5], "resolution": get("EmptyLatentHunyuan3Dv2")["widgets_values"][0],
                "num_chunks": get("VAEDecodeHunyuan3D")["widgets_values"][0],
                "octree": get("VAEDecodeHunyuan3D")["widgets_values"][1],
                "algorithm": get("VoxelToMesh")["widgets_values"][0], "threshold": get("VoxelToMesh")["widgets_values"][1],
                "crop": get("CLIPVisionEncode")["widgets_values"][0],
                "shift": get("ModelSamplingAuraFlow")["widgets_values"][0],
                "guidance": next((n["widgets_values"][0] for n in nodes if n.get("type") == "FluxGuidance"), None)}

    def test_hunyuan_recipes(self):
        for eco_id in ("hunyuan3d_2", "hunyuan3d_2_mv", "hunyuan3d_2_mv_turbo", "hunyuan3d_21"):
            d = M.TEMPLATE_DEFAULTS[eco_id]
            t = self.hunyuan_values(d["template"])
            # Subgraph templates hold the effective values on the wrapper node; read them too.
            wrapper = next((n for n in load_template(d["template"])["nodes"] if len(n.get("type", "")) == 36), None)
            if wrapper:
                wv = wrapper["widgets_values"]
                self.assertIn(d["ckpt"], wv, eco_id)
                self.assertIn(d["steps"], wv, eco_id)
                self.assertIn(d["cfg"], wv, eco_id)
                self.assertIn(d["resolution"], wv, eco_id)
            self.assertEqual(t["ckpt"], d["ckpt"], eco_id)
            self.assertEqual((t["steps"], float(t["cfg"])), (d["steps"], d["cfg"]), eco_id)
            self.assertEqual((t["sampler"], t["scheduler"]), (d["sampler"], d["scheduler"]), eco_id)
            self.assertEqual(t["resolution"], d["resolution"], eco_id)
            self.assertEqual((t["num_chunks"], t["octree"]), (d["num_chunks"], d["octree_resolution"]), eco_id)
            self.assertEqual((t["algorithm"], t["threshold"]), (d["algorithm"], d["threshold"]), eco_id)
            self.assertEqual(t["crop"], d["crop"], eco_id)
            self.assertAlmostEqual(float(t["shift"]), d["shift"], places=6, msg=eco_id)
            self.assertEqual(t["guidance"], d.get("guidance"), eco_id)

    def test_trellis_pipeline(self):
        T = M.TEMPLATE_DEFAULTS["trellis_pipeline"]
        n = template_nodes(T["template"])
        w = lambda i: n[i]["widgets_values"]
        self.assertEqual(w(319)[0], T["unet"]["pixal3d"])
        self.assertEqual(w(40)[0], T["unet"]["trellis2"])
        self.assertEqual(w(15)[0], T["clip_vision"])
        self.assertEqual((w(117)[0], w(118)[0]), (T["shape_vae"], T["texture_vae"]))
        self.assertEqual((w(55)[0], w(193)[0]), (T["moge"], T["bg_model"]))
        self.assertEqual(w(312), [T["crop"][k] for k in ("width", "height", "pad_factor", "grow_mask", "background")])
        self.assertEqual(w(56), [T["moge_inference"][k] for k in ("resolution_level", "fov_x_degrees", "batch_size",
                                                                    "force_projection", "apply_mask", "refine_steps")])
        self.assertEqual(w(298)[0], T["camera_angle_x"])
        for node, stage in ((3, "structure"), (18, "shape"), (23, "upsample"), (12, "texture")):
            v = w(node)
            s = T[stage]
            self.assertEqual((v[0], v[2], v[3], v[4], v[5]), (s["seed"], s["steps"], s["cfg"], s["sampler"], s["scheduler"]),
                             stage)
        self.assertEqual(w(199), T["structure_model"]["cfg_override"])
        self.assertEqual((w(125)[0], w(108)[0]), (T["structure_model"]["rescale"], T["structure_model"]["shift"]))
        self.assertEqual(w(279), T["shape_model"]["cfg_override"])
        self.assertEqual(w(126)[0], T["shape_model"]["rescale"])
        self.assertEqual(w(119)[0], T["structure_resolution"])
        self.assertEqual(w(94)[0], T["target_resolution"])
        r = T["remesh"]
        self.assertEqual(w(241), [r["resolution"], r["sign_mode"], r["sign_mode.fill"], r["sign_mode.qef"], r["band"],
                                  r["project_back"], r["fix_poles"], r["smooth_iters"], r["drop_small_components"],
                                  r["precluster_max_verts"]])
        self.assertEqual(w(186), [T["decimate"]["target_face_count"], T["decimate"]["placement_mode"]])
        self.assertEqual((w(238)[0], w(260)[0]), (T["crease_angle"], T["crease_angle"]))
        self.assertEqual([w(196)[0], w(196)[2], w(196)[3]], [T["unwrap"][k] for k in ("segmenter", "padding", "weld_distance")])
        self.assertEqual(w(288)[0], T["texture_size"])
        self.assertEqual(w(224), [T["normal_map"][k] for k in ("resolution", "cage_distance", "ignore_backfaces")])
        self.assertEqual(w(233), [T["occlusion"][k] for k in ("resolution", "samples", "max_distance", "strength", "bias")])

    def test_multiview_template(self):
        T = M.TEMPLATE_DEFAULTS["trellis_pipeline"]
        nodes = template_nodes(T["multiview_template"]).values()
        self.assertTrue(any(n.get("type") == "UNETLoader" and n["widgets_values"][0] == T["unet"]["pixal3d_mv"] for n in nodes))
        mv = next(n for n in nodes if n.get("type") == "Pixal3DMultiViewConditioning")
        self.assertEqual(mv["widgets_values"][0], T["multiview_fov"])

    def test_graphs_only_use_template_classes(self):
        """Our graphs keep the templates' compute nodes and add nothing else (besides SaveGLB, the output)."""
        cases = [("hunyuan3d_2", "image_to_3d", {}), ("hunyuan3d_2_mv", "multiview_to_3d", {}),
                 ("hunyuan3d_2_mv_turbo", "multiview_to_3d", {}), ("hunyuan3d_21", "image_to_3d", {}),
                 ("pixal3d", "image_to_3d", {"texture": "baked"}), ("pixal3d", "multiview_to_3d", {"texture": "vertex"}),
                 ("trellis2", "image_to_3d", {"texture": "baked"})]
        for eco_id, op, extra in cases:
            f, _ = form(ecosystem=eco_id, operation=op, **extra)
            g = M.build_graph(f, {})
            tname = (M.TEMPLATE_DEFAULTS[eco_id]["template"] if eco_id.startswith("hunyuan")
                     else M.TEMPLATE_DEFAULTS["trellis_pipeline"]["multiview_template" if op == "multiview_to_3d" else "template"])
            allowed = {n.get("type") for n in template_nodes(tname).values()} | {"SaveGLB"}
            self.assertFalse(set(classes(g)) - allowed, (eco_id, op, set(classes(g)) - allowed))


class Form(unittest.TestCase):
    def test_defaults_follow_the_template(self):
        f = M.default_form("hunyuan3d_21")
        self.assertEqual((f["type"], f["operation"], f["steps"], f["cfg"]), ("3d", "image_to_3d", 30, 5.0))
        self.assertEqual(M.default_form("pixal3d")["texture"], "baked")
        self.assertEqual(M.default_form("hunyuan3d_2")["texture"], "none")

    def test_operation_must_fit_the_model(self):
        f, problems = form(ecosystem="hunyuan3d_21", operation="multiview_to_3d")
        self.assertEqual(f["operation"], "image_to_3d")
        self.assertEqual(problems[0]["field"], "operation")
        self.assertIn("multi-view model", problems[0]["message"])

    def test_images_are_required(self):
        _, problems = M.normalize({"ecosystem": "hunyuan3d_2", "operation": "image_to_3d"})
        self.assertEqual([p["field"] for p in problems], ["image"])
        _, problems = M.normalize({"ecosystem": "hunyuan3d_2_mv", "operation": "multiview_to_3d",
                                   "views": {"left": IMG}})
        self.assertEqual([p["field"] for p in problems], ["views.front"])

    def test_numbers_clamped_and_bad_paths_dropped(self):
        f, _ = form(ecosystem="hunyuan3d_2", steps=999, cfg=-3, octree_resolution=9000, seed="x")
        self.assertEqual((f["steps"], f["cfg"], f["octree_resolution"], f["seed"]), (100, 0.0, 512, -1))
        f, problems = M.normalize({"ecosystem": "hunyuan3d_2", "image": {"filename": "../etc/passwd", "type": "input"}})
        self.assertIsNone(f["image"])
        self.assertEqual(problems[0]["field"], "image")
        f, _ = M.normalize({"ecosystem": "hunyuan3d_2", "image": {"filename": "a.png", "subfolder": "x/../..", "type": "input"}})
        self.assertIsNone(f["image"])

    def test_texture_only_where_supported(self):
        self.assertEqual(form(ecosystem="hunyuan3d_2", texture="baked")[0]["texture"], "none")
        self.assertEqual(form(ecosystem="trellis2", texture="vertex")[0]["texture"], "vertex")
        self.assertEqual(form(ecosystem="trellis2", texture="nonsense")[0]["texture"], "baked")
        self.assertEqual(form(ecosystem="pixal3d", detail=1234)[0]["detail"], 1536)

    def test_targets(self):
        self.assertEqual(M.target_support(M.default_form("pixal3d"))["local"], (True, None))
        ok, why = M.target_support(M.default_form("pixal3d"))["civitai"]
        self.assertFalse(ok)
        self.assertTrue(why)

    def test_mode_dict(self):
        self.assertEqual(M.MODE["id"], "3d")
        self.assertEqual(M.MODE["output_kinds"], ["3d"])
        ids = {e["id"] for e in M.MODE["ecosystems"]}
        self.assertEqual(ids, {"hunyuan3d_2", "hunyuan3d_21", "hunyuan3d_2_mini", "hunyuan3d_2_mv",
                               "hunyuan3d_2_mv_turbo", "pixal3d", "trellis2", "tripo", "meshy_6", "meshy_7", "meshy_71"})
        local = {e["id"] for e in M.ECOSYSTEMS if e["targets"]["local"]}
        civitai = {e["id"] for e in M.ECOSYSTEMS if e["targets"]["civitai"]}
        self.assertEqual(local, {"hunyuan3d_2", "hunyuan3d_21", "hunyuan3d_2_mini", "hunyuan3d_2_mv",
                                 "hunyuan3d_2_mv_turbo", "pixal3d", "trellis2"})
        self.assertEqual(civitai, {"hunyuan3d_2", "hunyuan3d_21", "hunyuan3d_2_mini", "tripo", "meshy_6", "meshy_7",
                                   "meshy_71"})
        civitai_only = {o["id"] for o in M.OPERATIONS if o.get("civitai_only")}
        for e in M.MODE["ecosystems"]:
            self.assertTrue(set(e["operations"]) <= {o["id"] for o in M.OPERATIONS})
            if e["targets"]["local"]:  # text to 3D is Civitai's only
                self.assertFalse(set(e["operations"]) & civitai_only, e["id"])
            self.assertTrue(e.get("local_why") or e["targets"]["local"])
            self.assertTrue(e.get("civitai_why") or e["targets"]["civitai"])
            self.assertIn(e["default_texture"], [o["value"] for o in e["texture_options"]])


class Files(unittest.TestCase):
    def roles(self, **kw):
        return [r for r, _ in M.required_variants(form(**kw)[0])]

    def test_hunyuan_is_one_checkpoint(self):
        self.assertEqual(M.required_variants(form(ecosystem="hunyuan3d_21")[0]),
                         [("checkpoint", "main:hunyuan3d:hunyuan_3d_v2.1.safetensors")])

    def test_pixal_needs_no_trellis_model(self):
        """Only the chosen branch is built, so Pixal3D never loads TRELLIS.2's 5 GB model."""
        variants = [v for _, v in M.required_variants(form(ecosystem="pixal3d", texture="baked")[0])]
        self.assertNotIn("main:trellis2:trellis_2_int8_convrot.safetensors", variants)
        self.assertIn("moge2@fp16", variants)

    def test_options_drop_files(self):
        self.assertNotIn("texture_vae", self.roles(ecosystem="trellis2", texture="none"))
        self.assertIn("texture_vae", self.roles(ecosystem="trellis2", texture="vertex"))
        self.assertNotIn("moge", self.roles(ecosystem="pixal3d", estimate_camera=False))
        self.assertNotIn("moge", self.roles(ecosystem="pixal3d", operation="multiview_to_3d"))
        mv = dict(M.required_variants(form(ecosystem="pixal3d", operation="multiview_to_3d")[0]))
        self.assertEqual(mv["unet"], "main:pixal3d:pixal3d_multiview_int8_convrot.safetensors")

    def test_every_variant_is_in_the_catalog(self):
        try:
            from civicomfy.companions import catalog
        except Exception as e:  # pragma: no cover
            self.skipTest(f"catalog unavailable: {e}")
        for eco in M.ECOSYSTEMS:
            for op in eco["operations"]:
                for texture in ("baked", "none"):
                    f, _ = form(ecosystem=eco["id"], operation=op, texture=texture)
                    for role, vid in M.required_variants(f):
                        v = catalog.get_variant(vid)
                        self.assertIsNotNone(v, vid)
                        self.assertTrue(v.get("filename") and v.get("folder"), vid)

    def test_resolve_files_uses_the_library(self):
        try:
            from civicomfy.companions import catalog  # noqa: F401
            from civicomfy.create import resolve  # noqa: F401
        except Exception as e:
            self.skipTest(f"resolve unavailable: {e}")

        class Env:
            def installed(self, folder, filename, version_id=None, sha256=None):
                return {"path": f"/m/{folder}/{filename}", "name": f"3d/{filename}"} if "dino" in filename else None
        res = M.resolve_files(form(ecosystem="trellis2", texture="baked")[0], Env())
        by_role = {f["role"]: f for f in res["files"]}
        self.assertEqual(by_role["clip_vision"]["state"], "installed")
        self.assertEqual(res["plan"]["files"]["clip_vision"], "3d/dino_v3_L_naf_fp32.safetensors")
        self.assertEqual(by_role["unet"]["state"], "download")
        self.assertEqual(by_role["unet"]["download"]["source"], "catalog")
        self.assertFalse(res["blockers"])


class Graphs(unittest.TestCase):
    def test_hunyuan_single_image(self):
        f, _ = form(ecosystem="hunyuan3d_2", steps=25, cfg=6.5, octree_resolution=384)
        g = M.build_graph(f, {"files": {"checkpoint": "sub/hunyuan3d-dit-v2_fp16.safetensors"}})
        p = g["prompt"]
        self.assertEqual(by_class(g, "ImageOnlyCheckpointLoader")[0][1]["inputs"]["ckpt_name"], "sub/hunyuan3d-dit-v2_fp16.safetensors")
        ks = by_class(g, "KSampler")[0][1]["inputs"]
        self.assertEqual((ks["seed"], ks["steps"], ks["cfg"], ks["sampler_name"], ks["scheduler"]), (7, 25, 6.5, "euler", "normal"))
        dec = by_class(g, "VAEDecodeHunyuan3D")[0][1]["inputs"]
        self.assertEqual((dec["octree_resolution"], dec["num_chunks"]), (384, 8000))
        self.assertEqual(by_class(g, "EmptyLatentHunyuan3Dv2")[0][1]["inputs"]["resolution"], 3072)
        self.assertEqual(by_class(g, "LoadImage")[0][1]["inputs"]["image"], "chair.png")
        save_id, save = by_class(g, "SaveGLB")[0]
        self.assertEqual(g["output_nodes"], [save_id])
        self.assertEqual(save["inputs"]["filename_prefix"], M.SAVE_PREFIX)
        self.assertEqual(p[save["inputs"]["mesh"][0]]["class_type"], "VoxelToMesh")

    def test_output_folder_image(self):
        f, _ = form(ecosystem="hunyuan3d_21", image=OUT_IMG)
        g = M.build_graph(f, {})
        self.assertEqual(by_class(g, "LoadImage")[0][1]["inputs"]["image"], "Civicomfy/create/render_00001_.png [output]")

    def test_multiview_uses_given_views_only(self):
        f, _ = form(ecosystem="hunyuan3d_2_mv", operation="multiview_to_3d", views={"front": IMG, "back": OUT_IMG})
        g = M.build_graph(f, {})
        cond = by_class(g, "Hunyuan3Dv2ConditioningMultiView")[0][1]["inputs"]
        self.assertEqual(sorted(cond), ["back", "front"])
        self.assertEqual(len(by_class(g, "CLIPVisionEncode")), 2)
        self.assertTrue(all(n["inputs"]["crop"] == "none" for _, n in by_class(g, "CLIPVisionEncode")))

    def test_turbo_guidance(self):
        f, _ = form(ecosystem="hunyuan3d_2_mv_turbo", operation="multiview_to_3d")
        g = M.build_graph(f, {})
        ks = by_class(g, "KSampler")[0][1]["inputs"]
        self.assertEqual(g["prompt"][ks["positive"][0]]["class_type"], "FluxGuidance")
        self.assertEqual(g["prompt"][ks["negative"][0]]["class_type"], "Hunyuan3Dv2ConditioningMultiView")

    def test_trellis_textured(self):
        f, _ = form(ecosystem="trellis2", texture="baked", steps=24, cfg=6, detail=2048, texture_size=2048)
        g = M.build_graph(f, {})
        c = classes(g)
        for cls in ("Trellis2Conditioning", "Trellis2ShapeStage", "Trellis2UpsampleStage", "Trellis2TextureStage",
                    "BakeTextureFromVoxel", "BakeNormalMapFromMesh", "BakeAmbientOcclusion", "ApplyTextureToMesh",
                    "UnwrapMesh", "RemeshMesh", "DecimateMesh", "MeshToFile3D", "SaveGLB"):
            self.assertIn(cls, c)
        self.assertNotIn("Pixal3DConditioning", c)
        self.assertEqual(c.count("KSampler"), 4)
        self.assertEqual(by_class(g, "UNETLoader")[0][1]["inputs"]["unet_name"], "trellis_2_int8_convrot.safetensors")
        up = by_class(g, "Trellis2UpsampleStage")[0][1]["inputs"]
        self.assertEqual(up["target_resolution"], 2048)
        self.assertEqual(by_class(g, "BakeTextureFromVoxel")[0][1]["inputs"]["texture_size"], 2048)
        self.assertEqual(by_class(g, "UnwrapMesh")[0][1]["inputs"]["resolution"], 2048)
        shape_ks = [n["inputs"] for _, n in by_class(g, "KSampler") if n["inputs"]["steps"] == 24]
        self.assertEqual(len(shape_ks), 1, "the form's steps drive the shape sampler only")
        self.assertEqual(shape_ks[0]["cfg"], 6.0)
        remesh = by_class(g, "RemeshMesh")[0][1]["inputs"]
        self.assertEqual((remesh["sign_mode"], remesh["sign_mode.fill"], remesh["sign_mode.qef"]), ("solid", 20.0, False))
        seeds = {n["inputs"]["seed"] for _, n in by_class(g, "KSampler")}
        self.assertEqual(seeds, {7})

    def test_trellis_shape_only_and_vertex(self):
        g = M.build_graph(form(ecosystem="trellis2", texture="none")[0], {})
        c = classes(g)
        self.assertNotIn("Trellis2TextureStage", c)
        self.assertNotIn("VaeDecodeTextureTrellis", c)
        self.assertEqual(c.count("KSampler"), 3)
        g = M.build_graph(form(ecosystem="trellis2", texture="vertex")[0], {})
        self.assertIn("PaintMesh", classes(g))
        self.assertNotIn("BakeTextureFromVoxel", classes(g))

    def test_pixal_camera(self):
        g = M.build_graph(form(ecosystem="pixal3d")[0], {})
        cond = by_class(g, "Pixal3DConditioning")[0][1]["inputs"]
        self.assertEqual(g["prompt"][cond["camera_angle_x"][0]]["class_type"], "MoGeGeometryToFOV")
        g = M.build_graph(form(ecosystem="pixal3d", estimate_camera=False)[0], {})
        self.assertEqual(by_class(g, "Pixal3DConditioning")[0][1]["inputs"]["camera_angle_x"], 49.13)
        self.assertNotIn("LoadMoGeModel", classes(g))

    def test_pixal_multiview(self):
        f, _ = form(ecosystem="pixal3d", operation="multiview_to_3d", views={"front": IMG, "right": IMG})
        g = M.build_graph(f, {})
        cond = by_class(g, "Pixal3DMultiViewConditioning")[0][1]["inputs"]
        self.assertEqual(sorted(k for k in cond if k in M.VIEWS), ["front", "right"])
        self.assertEqual(cond["fov"], 20.0)
        self.assertEqual(len(by_class(g, "RemoveBackground")), 2)
        self.assertEqual(by_class(g, "UNETLoader")[0][1]["inputs"]["unet_name"], "pixal3d_multiview_int8_convrot.safetensors")

    def test_random_seed_when_unset(self):
        f, _ = M.normalize({"ecosystem": "hunyuan3d_2", "image": IMG})
        ks = by_class(M.build_graph(f, {}), "KSampler")[0][1]["inputs"]
        self.assertGreaterEqual(ks["seed"], 0)

    def test_missing_image_is_a_clear_error(self):
        with self.assertRaises(ValueError) as e:
            M.build_graph(M.default_form("hunyuan3d_2"), {})
        self.assertIn("Pick the image", str(e.exception))


class Results(unittest.TestCase):
    def test_outputs_from_history(self):
        history = {"9": {"3d": [{"filename": "create_00001_.glb", "subfolder": "Civicomfy/3d", "type": "output"}],
                         "camera_info": [None]},
                   "4": {"images": [{"filename": "x.png"}]}}
        out = M.outputs_from_history(history, form(ecosystem="hunyuan3d_2", image=OUT_IMG)[0])
        self.assertEqual(out, [{"kind": "3d", "filename": "create_00001_.glb", "subfolder": "Civicomfy/3d",
                                "type": "output", "format": "glb", "poster": OUT_IMG}])

    def test_output_entry_for_civitai_results(self):
        e = M.output_entry("model.glb", "Civicomfy/civitai", url="https://blob/x.glb")
        self.assertEqual((e["kind"], e["format"], e["type"], e["url"]), ("3d", "glb", "output", "https://blob/x.glb"))

    def test_local_only_models_have_no_civitai_step(self):
        for eco in ("trellis2", "pixal3d", "hunyuan3d_2_mv"):
            o = M.to_orchestration(civ(ecosystem=eco)[0])
            self.assertIsNone(o["step"])
            self.assertTrue(o["unsupported"])

    def test_generic_panel_flat_view_keys(self):
        f, problems = M.normalize({"ecosystem": "hunyuan3d_2_mv", "operation": "multiview_to_3d", "views.front": IMG})
        self.assertEqual(f["views"]["front"], IMG)
        self.assertFalse(problems)



def civ(**kw):
    raw = {"image": IMG, "views": {v: IMG for v in M.VIEWS}, "seed": 7}
    raw.update(kw)
    return M.normalize(raw, "civitai")


try:
    from civicomfy.api import orchestration as O
    from civicomfy.create import remote_runner as R
except Exception:  # pragma: no cover - session D's modules
    O = R = None


class Civitai(unittest.TestCase):
    """polyGen bodies (developer.civitai.com/orchestration/recipes/3d), priced by session D's documented prices."""

    def step(self, **kw):
        f, problems = civ(**kw)
        self.assertEqual(problems, [])
        o = M.to_orchestration(f)
        self.assertEqual(o["unsupported"], [])
        self.assertEqual(o["workflow"], {"tags": ["civicomfy", "civicomfy-3d"], "allowMatureContent": False})
        self.assertEqual((o["step"]["$type"], o["step"]["priority"]), ("polyGen", "low"))
        return o

    def price(self, o):
        if O is None:
            self.skipTest("session D's orchestration module isn't here")
        return O.price_step(o["step"])

    def test_d_live_test_settings(self):
        """D's one approved live run: Hunyuan3D 2.0 mini, shape only, octree 128, 2 steps = 12 Buzz."""
        o = self.step(ecosystem="hunyuan3d_2_mini", texture="none", octree_resolution=128, civitai_steps=2, seed=-1)
        self.assertEqual(o["step"]["input"], {"engine": "comfy", "model": "hunyuan3D", "operation": "shapeGen",
                                              "modelVersion": "v2-mini", "imageUrl": None, "octreeResolution": 128,
                                              "steps": 2})
        self.assertEqual(o["images"], [{"path": ["input", "imageUrl"], "image": IMG}])
        self.assertEqual(self.price(o), 12)

    def test_hunyuan_versions_and_defaults(self):
        for eco, version, steps, buzz in (("hunyuan3d_2", "v2", 5, 60), ("hunyuan3d_21", "v2.1", 30, 60),
                                          ("hunyuan3d_2_mini", "v2-mini", 5, 60)):
            f = M.default_form(eco)
            self.assertEqual((f["civitai_steps"], f["texture"]), (steps, "none"))
            o = self.step(ecosystem=eco)
            inp = o["step"]["input"]
            self.assertEqual((inp["modelVersion"], inp["steps"], inp["octreeResolution"], inp["seed"]),
                             (version, steps, 256, 7))
            self.assertEqual(self.price(o), buzz)

    def test_hunyuan_textured(self):
        o = self.step(ecosystem="hunyuan3d_21", texture="textured")
        inp = o["step"]["input"]
        self.assertEqual((inp["operation"], inp["shouldTexture"]), ("imageTo3D", True))
        self.assertEqual(self.price(o), 160)
        self.assertEqual(self.price(self.step(ecosystem="hunyuan3d_2", texture="textured", octree_resolution=512)),
                         220)

    def test_local_steps_never_reach_civitai(self):
        """Hunyuan3D 2.0's local template runs 20 steps; Civitai's default is 5. Switching targets keeps both."""
        o = self.step(ecosystem="hunyuan3d_2", steps=20)
        self.assertEqual(o["step"]["input"]["steps"], 5)
        self.assertNotIn("cfgScale", o["step"]["input"])
        self.assertEqual(civ(ecosystem="hunyuan3d_2", civitai_steps=500)[0]["civitai_steps"], 100)

    def test_hunyuan_texture_is_civitai_only(self):
        self.assertEqual(form(ecosystem="hunyuan3d_21", texture="textured")[0]["texture"], "none")
        self.assertEqual(civ(ecosystem="hunyuan3d_21", texture="textured")[0]["texture"], "textured")
        self.assertEqual(civ(ecosystem="hunyuan3d_21", texture="baked")[0]["texture"], "none")

    def test_targets(self):
        self.assertEqual(M.target_support(M.default_form("hunyuan3d_21")), {"local": (True, None),
                                                                            "civitai": (True, None)})
        self.assertEqual(M.target_support(M.default_form("hunyuan3d_2_mini")), {"local": (True, None),
                                                                                "civitai": (True, None)})

    def test_civitai_only_models_load_nothing_here(self):
        for eco in ("tripo", "meshy_71"):
            self.assertEqual(M.required_variants(civ(ecosystem=eco)[0]), [])
            with self.assertRaises(ValueError):
                M.build_graph(civ(ecosystem=eco)[0], {})

    def test_seed(self):
        self.assertNotIn("seed", self.step(ecosystem="hunyuan3d_2", seed=-1)["step"]["input"])
        f, problems = civ(ecosystem="hunyuan3d_2", seed=2 ** 40)
        self.assertEqual([p["field"] for p in problems], ["seed"])
        self.assertEqual(form(ecosystem="hunyuan3d_2", seed=2 ** 40)[1], [])  # fine on this machine

    def test_tripo(self):
        o = self.step(ecosystem="tripo")  # the cheapest choice by default
        self.assertEqual(o["step"]["input"], {"engine": "fal", "model": "tripo", "imageUrl": None,
                                              "texture": "no", "seed": 7})
        self.assertEqual(self.price(o), 260)
        self.assertEqual(self.price(self.step(ecosystem="tripo", texture="standard")), 390)
        o = self.step(ecosystem="tripo", texture="hd", pbr=True, polycount=10000)
        self.assertEqual({k: o["step"]["input"][k] for k in ("texture", "pbr", "faceLimit")},
                         {"texture": "HD", "pbr": True, "faceLimit": 10000})
        self.assertEqual(self.price(o), 520)
        o = self.step(ecosystem="tripo", texture="none", pbr=True)  # PBR needs a texture: not sent
        self.assertEqual((o["step"]["input"]["texture"], "pbr" in o["step"]["input"]), ("no", False))
        self.assertEqual(self.price(o), 260)
        self.assertEqual(civ(ecosystem="tripo", operation="text_to_3d")[1][0]["field"], "operation")

    def test_meshy_text(self):
        o = self.step(ecosystem="meshy_6", operation="text_to_3d", prompt="  a wooden chair ", texture="textured")
        self.assertEqual(o["step"]["input"], {"engine": "fal", "model": "meshy", "version": "v6",
                                              "operation": "textTo3D", "prompt": "a wooden chair", "mode": "full",
                                              "topology": "triangle", "symmetryMode": "auto", "seed": 7})
        self.assertEqual(o["images"], [])
        self.assertEqual(self.price(o), 1040)
        o = self.step(ecosystem="meshy_71", operation="text_to_3d", prompt="a chair", texture="none",
                      geometry_resolution="4k")
        self.assertEqual((o["step"]["input"]["mode"], o["step"]["input"]["geometryResolution"]), ("preview", "4k"))
        self.assertEqual(self.price(o), 1560)  # 1040 + 4K 520, no texture
        self.assertEqual([p["field"] for p in civ(ecosystem="meshy_6", operation="text_to_3d")[1]], ["prompt"])
        self.assertEqual([p["field"] for p in civ(ecosystem="meshy_6", operation="text_to_3d", prompt="x" * 601)[1]],
                         ["prompt"])
        self.assertEqual(civ(ecosystem="meshy_7", operation="text_to_3d", prompt="a chair")[1][0]["field"], "operation")

    def test_meshy_image(self):
        self.assertEqual(self.price(self.step(ecosystem="meshy_7")), 1040)  # shape only by default
        o = self.step(ecosystem="meshy_7", texture="textured", ultra=True, pbr=True, polycount=50000,
                      topology="quad", texture_prompt="oak, varnished")
        inp = o["step"]["input"]
        self.assertEqual({k: inp.get(k) for k in ("version", "operation", "imageUrl", "shouldTexture", "ultraMode",
                                                 "enablePbr", "targetPolycount", "topology", "texturePrompt")},
                         {"version": "v7", "operation": "imageTo3D", "imageUrl": None, "shouldTexture": True,
                          "ultraMode": True, "enablePbr": True, "targetPolycount": 50000, "topology": "quad",
                          "texturePrompt": "oak, varnished"})
        self.assertNotIn("seed", inp)  # Meshy documents a seed for text to 3D only
        self.assertEqual(self.price(o), 1820)  # 1040 + texture 520 + ultra 260
        o = self.step(ecosystem="meshy_7", texture="none", pbr=True, texture_prompt="oak")
        self.assertEqual(o["step"]["input"]["shouldTexture"], False)
        self.assertFalse({"enablePbr", "texturePrompt"} & set(o["step"]["input"]))
        self.assertEqual(self.price(o), 1040)

    def test_meshy_multiview(self):
        views = {"front": IMG, "left": None, "back": OUT_IMG, "right": None}
        o = self.step(ecosystem="meshy_71", operation="multiview_to_3d", views=views, geometry_resolution="2k",
                      texture="textured")
        inp = o["step"]["input"]
        self.assertEqual((inp["operation"], inp["imageUrls"], inp["geometryResolution"]),
                         ("multiImageTo3D", [None, None], "2k"))
        self.assertNotIn("imageUrl", inp)
        self.assertEqual(o["images"], [{"path": ["input", "imageUrls", 0], "image": IMG},
                                       {"path": ["input", "imageUrls", 1], "image": OUT_IMG}])
        self.assertEqual(self.price(o), 1820)
        bad = civ(ecosystem="meshy_71", operation="multiview_to_3d", views=views, geometry_resolution="4k")[1]
        self.assertEqual([p["field"] for p in bad], ["geometry_resolution"])
        self.assertEqual([p["field"] for p in civ(ecosystem="meshy_7", operation="multiview_to_3d", views={})[1]],
                         ["views.front"])

    def test_runner_fills_the_image_slots(self):
        """Session D's _to_orchestration turns the images into media placeholders it uploads before submitting."""
        if R is None:
            self.skipTest("session D's runner isn't here")
        body = R._to_orchestration({"type": "3d", "ecosystem": "meshy_7", "operation": "multiview_to_3d",
                                    "views": {"front": IMG, "back": OUT_IMG}})
        self.assertEqual(body["steps"][0]["input"]["imageUrls"], ["media:0", "media:1"])
        self.assertEqual([m["image"] for m in body["_media"]], [IMG, OUT_IMG])
        self.assertEqual(body["tags"], ["civicomfy", "civicomfy-3d"])
        body = R._to_orchestration({"type": "3d", "ecosystem": "hunyuan3d_2_mini", "image": IMG, "texture": "none",
                                    "octree_resolution": 128, "civitai_steps": 2})
        self.assertEqual(body["steps"][0]["input"]["imageUrl"], "media:0")
        self.assertEqual(O.price_body(body), 12)
        with self.assertRaises(R.RemoteFormError):
            R._to_orchestration({"type": "3d", "ecosystem": "trellis2", "image": IMG})


if __name__ == "__main__":
    unittest.main()
