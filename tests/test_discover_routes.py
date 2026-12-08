"""Discover (session A): pasted links, models_v9 filters, hit -> item mapping, variant files, licence, gating, the
mini precheck, and the refusal table (platform map §2). Network-free (the Civitai client is mocked).

    COMFYUI_PATH=/path/to/ComfyUI python -m unittest discover -s tests -v
"""
import os as _os  # noqa: E402  Civicomfy's data folder: a temporary one for the whole test run, never the real one
_os.environ.setdefault("CIVICOMFY_DATA_DIR", _os.path.join(__import__("tempfile").gettempdir(), f"civicomfy-tests-{_os.getpid()}"))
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
TMP = tempfile.mkdtemp(prefix="civicomfy_discover_test_")
# Test files share one process under `discover`: reuse folder_paths if an earlier file set it up.
if "folder_paths" in sys.modules:
    BASE = os.path.dirname(sys.modules["folder_paths"].models_dir)
else:
    BASE = os.path.join(TMP, "ComfyUI")
for d in ("user", "input", "output", "temp", "models/loras", "models/checkpoints", "models/vae"):
    os.makedirs(os.path.join(BASE, d), exist_ok=True)
sys.path.insert(0, COMFY)
import comfy.options  # noqa: E402

comfy.options.enable_args_parsing()
sys.argv = ["test", "--base-directory", BASE]
import folder_paths  # noqa: E402,F401
from aiohttp import web  # noqa: E402

_srv = types.ModuleType("server")
_srv.PromptServer = type("PromptServer", (), {"instance": types.SimpleNamespace(routes=web.RouteTableDef())})
sys.modules.setdefault("server", _srv)
_pkg = types.ModuleType("civicomfy")
_pkg.__path__ = [REPO]
sys.modules["civicomfy"] = _pkg

from civicomfy.server.routes import Discover as D  # noqa: E402
from civicomfy.utils import refusals as R  # noqa: E402

FUTURE = "2099-01-01T00:00:00.000Z"
PAST = "2001-01-01T00:00:00.000Z"


class Links(unittest.TestCase):
    def test_civitai_forms(self):
        self.assertEqual(D.detect_link("https://civitai.com/models/4201/realistic?modelVersionId=130072"),
                         {"kind": "civitai", "model_id": 4201, "version_id": 130072})
        self.assertEqual(D.detect_link("https://civitai.red/model-versions/130072")["version_id"], 130072)
        self.assertEqual(D.detect_link("civitai.green/models/12")["model_id"], 12)
        self.assertEqual(D.detect_link("urn:air:sdxl:lora:civitai:328553@368189"),
                         {"kind": "civitai", "model_id": 328553, "version_id": 368189})
        self.assertEqual(D.detect_link("civitai:12@34"), {"kind": "civitai", "model_id": 12, "version_id": 34})

    def test_hf_forms(self):
        link = D.detect_link("https://huggingface.co/Comfy-Org/flux1-dev/blob/main/flux1-dev-fp8.safetensors")
        self.assertEqual((link["kind"], link["repo"], link["path"]), ("hf", "Comfy-Org/flux1-dev", "flux1-dev-fp8.safetensors"))
        self.assertEqual(D.detect_link("hf:black-forest-labs/FLUX.1-dev")["repo"], "black-forest-labs/FLUX.1-dev")
        # A bare owner/repo is a link only when Hugging Face is the source.
        self.assertIsNone(D.detect_link("Comfy-Org/flux1-dev", "civitai"))
        self.assertEqual(D.detect_link("Comfy-Org/flux1-dev", "hf")["repo"], "Comfy-Org/flux1-dev")

    def test_plain_text_is_search(self):
        for q in ("flux lora", "portrait", "12345", "a/b c", ""):
            self.assertIsNone(D.detect_link(q), q)


def _params(**kw):
    p = dict(q="", source="civitai", types=[], base_models=[], sort="Most Downloaded", period="all", rating="r",
             gguf=False, hide_paid=False, early_access="", checkpoint_type="", hide_installed=False, runnable=False,
             hide_generation_only=False, cursor="", limit=24)
    p.update(kw)
    return p


class Filters(unittest.TestCase):
    def test_defaults(self):
        f = D.build_v9_filters(_params())
        self.assertEqual(f[0], "availability = Public")
        self.assertIn("NOT nsfwLevel IN [8, 16, 32]", f)

    def test_every_filter(self):
        f = D.build_v9_filters(_params(types=["LORA"], base_models=["Flux.1 D", "SDXL 1.0"], rating="pg", period="week",
                                       gguf=True, hide_paid=True, checkpoint_type="Merge"))
        self.assertIn(['"type"="LORA"'], f)
        self.assertIn(['"version.baseModel"="Flux.1 D"', '"version.baseModel"="SDXL 1.0"'], f)
        self.assertIn("NOT nsfwLevel IN [2, 4, 8, 16, 32]", f)
        self.assertTrue(any(isinstance(x, str) and x.startswith("lastVersionAtUnix > ") for x in f))
        self.assertIn('fileFormats = "GGUF"', f)
        self.assertIn("NOT hasActivePaidAccess = true", f)
        self.assertIn('checkpointType = "Merge"', f)

    def test_everything_rating_has_no_level_filter(self):
        self.assertFalse(any("nsfwLevel" in str(x) for x in D.build_v9_filters(_params(rating="all"))))

    def test_post_filter(self):
        items = [{"flags": {"early_access": {"ends_at": FUTURE}}, "installed": False},
                 {"flags": {"early_access": None}, "installed": True},
                 {"flags": {"early_access": None}, "installed": False}]
        self.assertEqual(len(D._post_filter(items, _params(early_access="hide"))), 2)
        self.assertEqual(len(D._post_filter(items, _params(early_access="only"))), 1)
        self.assertEqual(len(D._post_filter(items, _params(hide_installed=True))), 2)

    def test_hide_generation_only(self):
        items = [{"flags": {"generation_only": True}}, {"flags": {"generation_only": False}}, {"flags": {}}]
        self.assertEqual(len(D._post_filter(items, _params(hide_generation_only=True))), 2)
        self.assertEqual(len(D._post_filter(items, _params())), 3)

    def test_rest_item_reads_usage_control(self):
        model = {"id": 1, "name": "M", "type": "Checkpoint", "modelVersions": [{"id": 2, "usageControl": "Generation"}]}
        self.assertTrue(D.rest_to_item(model, "civitai.com")["flags"]["generation_only"])
        model["modelVersions"][0]["usageControl"] = "Download"
        self.assertFalse(D.rest_to_item(model, "civitai.com")["flags"]["generation_only"])


class HitMapping(unittest.TestCase):
    def hit(self, **kw):
        h = {"id": 5, "name": "M", "type": "LORA", "user": {"username": "u"}, "metrics": {"downloadCount": 9, "thumbsUpCount": 3},
             "images": [{"url": "abc-uuid", "type": "image", "nsfwLevel": 4}], "nsfwLevel": [1, 4],
             "version": {"id": 50, "name": "v1", "baseModel": "SDXL 1.0", "usageControl": "Download"}}
        h.update(kw)
        return h

    def test_basic(self):
        it = D.hit_to_item(self.hit(), "civitai.red")
        self.assertEqual((it["id"], it["type"], it["base_model"], it["creator"]["username"]), (5, "LoRA", "SDXL 1.0", "u"))
        self.assertEqual(it["image"]["nsfw_level"], 4)
        self.assertIn("/width=450", it["image"]["url"])
        self.assertEqual(it["url"], "https://civitai.red/models/5?modelVersionId=50")
        self.assertEqual(it["flags"], {"early_access": None, "paid": False, "generation_only": False, "archived": False})

    def test_gating_flags(self):
        self.assertEqual(D.hit_to_item(self.hit(earlyAccessDeadline=FUTURE, hasActivePaidAccess=True), "x")["flags"]["early_access"],
                         {"ends_at": FUTURE})
        self.assertFalse(D.hit_to_item(self.hit(earlyAccessDeadline=FUTURE, hasActivePaidAccess=True), "x")["flags"]["paid"])
        self.assertTrue(D.hit_to_item(self.hit(hasActivePaidAccess=True), "x")["flags"]["paid"])
        self.assertIsNone(D.hit_to_item(self.hit(earlyAccessDeadline=PAST), "x")["flags"]["early_access"])
        gen = self.hit()
        gen["version"]["usageControl"] = "Generation"
        self.assertTrue(D.hit_to_item(gen, "x")["flags"]["generation_only"])
        self.assertTrue(D.hit_to_item(self.hit(mode="Archived"), "x")["flags"]["archived"])

    def test_installed_marking(self):
        items = [D.hit_to_item(self.hit(), "x"), D.hit_to_item(self.hit(id=6, version={"id": 60}), "x")]
        with mock.patch.object(D, "_installed_versions", return_value={60: {"path": "/m/a.safetensors"}}):
            D.mark_installed(items)
        self.assertEqual([i["installed"] for i in items], [False, True])
        self.assertEqual(items[1]["installed_path"], "/m/a.safetensors")


class Runnable(unittest.TestCase):
    """"Only what my setup can run": Create's local-run rules applied to cards."""

    def item(self, **kw):
        it = {"source": "civitai", "base_model": "SDXL 1.0", "civitai_type": "Checkpoint",
              "flags": {"early_access": None, "paid": False, "generation_only": False, "archived": False}}
        flags = kw.pop("flags", {})
        it["flags"].update(flags)
        it.update(kw)
        return it

    def check(self, item, family=None, eco=None, gpu=None):
        with mock.patch.object(D, "_family", return_value=family), mock.patch.object(D, "_ecosystem", return_value=eco):
            return D.runnable(item, gpu)

    def test_gated_versions(self):
        for flag in ("generation_only", "archived", "paid"):
            self.assertFalse(self.check(self.item(flags={flag: True}))[0], flag)
        self.assertFalse(self.check(self.item(flags={"early_access": {"ends_at": FUTURE}}))[0])

    def test_family_classes(self):
        ok, why = self.check(self.item(base_model="OpenAI"), family={"classification": "api_only", "label": "OpenAI image"})
        self.assertFalse(ok)
        self.assertIn("API-only", why)
        self.assertFalse(self.check(self.item(base_model="Kolors"), family={"classification": "unsupported_in_comfyui", "label": "Kolors"})[0])
        self.assertTrue(self.check(self.item(), family={"classification": "family", "label": "SDXL"})[0])
        self.assertTrue(self.check(self.item(base_model="Something new"))[0], "unknown families stay")

    def test_ecosystem_local_flag(self):
        ok, why = self.check(self.item(), eco={"local": False, "local_why": "Civitai only"})
        self.assertEqual((ok, why), (False, "Civitai only"))

    def test_gpu_fit(self):
        big = {"local": True, "vram_gb": 24, "label": "Qwen Image"}
        small_gpu = {"total": 8 * D.GB, "shared": False}
        self.assertFalse(self.check(self.item(), eco=big, gpu=small_gpu)[0])
        self.assertTrue(self.check(self.item(), eco=big, gpu={"total": 32 * D.GB, "shared": False})[0])
        self.assertTrue(self.check(self.item(civitai_type="VAE"), eco=big, gpu=small_gpu)[0], "only main models are sized")
        self.assertTrue(self.check(self.item(), eco=big, gpu=None)[0], "no GPU info: don't hide")

    def test_filter_uses_rules(self):
        items = [self.item(), self.item(flags={"paid": True})]
        with mock.patch.object(D, "_family", return_value=None), mock.patch.object(D, "_ecosystem", return_value=None):
            self.assertEqual(len(D._post_filter(items, _params(runnable=True))), 1)
            self.assertEqual(len(D._post_filter(items, _params())), 2)


class Detail(unittest.TestCase):
    def test_file_entry_variants(self):
        f = {"id": 1, "name": "model-Q4_K_M.gguf", "type": "Model", "primary": True, "sizeKB": 1024,
             "metadata": {"format": "GGUF", "fp": None, "size": "full"}, "hashes": {"SHA256": "AB" * 32},
             "virusScanResult": "Success", "pickleScanResult": "Success"}
        e = D.file_entry(f, version={"baseModel": "Flux.1 D"}, model_type="Checkpoint", folders=["checkpoints", "unet"],
                         installed_by_hash={("ab" * 32): {"path": "/x"}}, type_folders={"Checkpoint": "checkpoints"})
        self.assertEqual((e["kind"], e["format"], e["quant"], e["size_bytes"], e["folder"]), ("model", "GGUF", "Q4_K_M", 1024 * 1024, "checkpoints"))
        self.assertTrue(e["installed"])
        self.assertFalse(e["scan"]["danger"])
        vae = D.file_entry({"id": 2, "name": "vae.safetensors", "type": "VAE", "metadata": {}, "hashes": {},
                            "pickleScanResult": "Danger"}, version={}, model_type="Checkpoint",
                           folders=["vae"], installed_by_hash={}, type_folders={})
        self.assertEqual(vae["kind"], "extra")
        self.assertTrue(vae["scan"]["danger"])

    def test_lora_goes_to_loras(self):
        e = D.file_entry({"id": 3, "name": "x.safetensors", "type": "Model", "metadata": {}, "hashes": {}},
                         version={"baseModel": "NoobAI"}, model_type="LORA", folders=["checkpoints", "loras"],
                         installed_by_hash={}, type_folders={"LORA": "loras"})
        self.assertEqual(e["folder"], "loras")

    def test_licence(self):
        lic = {x["key"]: x["allowed"] for x in D._licence({"allowNoCredit": False, "allowCommercialUse": ["Image", "Rent"],
                                                             "allowDerivatives": True, "allowDifferentLicense": False})}
        self.assertEqual(lic, {"credit": False, "sell_images": True, "generation_services": True, "sell_model": False,
                               "merges": True, "relicense": False})

    def test_gating_from_paid_access(self):
        g = D._version_gating({"paidAccess": {"permanent": True}}, None, {})
        self.assertTrue(g["paid"])
        g = D._version_gating({"paidAccess": {"permanent": False, "endsAt": FUTURE}}, None, {})
        self.assertEqual(g["early_access"], {"ends_at": FUTURE})
        g = D._version_gating({}, {"usageControl": "Generation"}, {"mode": "Archived"})
        self.assertTrue(g["generation_only"] and g["archived"])


class _Api:
    def __init__(self, mini=None, probe=None, version=None):
        self.mini, self.probe, self.version = mini, probe, version or {}
        self.probed = False

    def get_model_version_info(self, vid):
        return self.version

    def get_version_mini(self, vid):
        return self.mini

    def probe_download(self, vid, fid=None):
        self.probed = True
        return self.probe


class Precheck(unittest.TestCase):
    def test_free_file_ok_without_probe(self):
        api = _Api(mini={"requireAuth": True, "checkPermission": False, "air": "urn:air:x"})
        r = D.precheck(api, 1, None, None, True, "civitai.red")
        self.assertTrue(r["ok"])
        self.assertFalse(api.probed)

    def test_no_key_sign_in(self):
        r = D.precheck(_Api(mini={"requireAuth": True}), 1, None, None, False, "civitai.red")
        self.assertEqual((r["ok"], r["code"]), (False, "sign_in"))

    def test_generation_only(self):
        r = D.precheck(_Api(mini={}), 1, None, "Generation", True, "civitai.red")
        self.assertEqual(r["code"], "generation_only")

    def test_early_access_probe(self):
        api = _Api(mini={"checkPermission": True, "earlyAccessEndsAt": FUTURE},
                   probe={"ok": False, "status": 403, "body": f"Early Access - deadline: {FUTURE}", "retry_after": None})
        r = D.precheck(api, 1, None, None, True, "civitai.red", model_id=9)
        self.assertTrue(api.probed)
        self.assertEqual(r["code"], "early_access")
        self.assertIn("models/9", r["action"]["url"])

    def test_bought_early_access_passes(self):
        api = _Api(mini={"checkPermission": True, "earlyAccessEndsAt": FUTURE}, probe={"ok": True, "status": 307})
        self.assertTrue(D.precheck(api, 1, None, None, True, "civitai.red")["ok"])

    def test_paid_answered_as_early_access(self):
        api = _Api(mini={"checkPermission": True, "earlyAccessEndsAt": None},
                   probe={"ok": False, "status": 403, "body": "Early Access - This asset is in Early Access.", "retry_after": None})
        self.assertEqual(D.precheck(api, 1, None, None, True, "civitai.red")["code"], "paid")

    def test_paid_without_check_permission_is_probed(self):
        """Live case (version 3341474): mini has no checkPermission, but REST paidAccess is permanent."""
        api = _Api(mini={"requireAuth": True}, version={"paidAccess": {"permanent": True}},
                   probe={"ok": False, "status": 403, "body": "Early Access - This asset is in Early Access.", "retry_after": None})
        r = D.precheck(api, 3341474, 3228179, None, True, "civitai.red")
        self.assertTrue(api.probed)
        self.assertEqual((r["ok"], r["code"]), (False, "paid"))

    def test_bought_paid_version_passes(self):
        api = _Api(mini={"requireAuth": True}, version={"paidAccess": {"permanent": True}}, probe={"ok": True, "status": 307})
        r = D.precheck(api, 1, None, None, True, "civitai.red")
        self.assertEqual((r["ok"], r["bought"]), (True, True))

    def test_early_access_from_rest_without_key(self):
        api = _Api(mini={}, version={"paidAccess": {"permanent": False, "endsAt": FUTURE}})
        r = D.precheck(api, 1, None, None, False, "civitai.red")
        self.assertEqual(r["code"], "early_access")
        self.assertFalse(api.probed)

    def test_usage_control_from_rest(self):
        r = D.precheck(_Api(mini={}, version={"usageControl": "Generation"}), 1, None, None, True, "civitai.red")
        self.assertEqual(r["code"], "generation_only")

    def test_unavailable(self):
        r = D.precheck(_Api(mini={"error": "x", "details": "File not found", "status_code": 404}), 1, None, None, True, "civitai.red")
        self.assertEqual(r["code"], "unavailable")

    def test_network_does_not_block(self):
        r = D.precheck(_Api(mini={"error": "x", "details": "", "status_code": None}), 1, None, None, True, "civitai.red")
        self.assertTrue(r["ok"])
        self.assertFalse(r["checked"])


class RefusalTable(unittest.TestCase):
    """Every row of the platform map's §2 refusal table, plus the region block and local failures."""

    def code(self, status, body, **kw):
        return R.classify(status, body, **kw).code

    def test_table(self):
        cases = [
            (401, "The creator requires you to be logged in to download", {"has_key": False}, R.SIGN_IN),
            (401, "The creator of this asset has disabled downloads on this file", {}, R.GENERATION_ONLY),
            (403, 'Early Access - deadline: 2099-01-01T00:00:00Z', {}, R.EARLY_ACCESS),
            (403, "You do not have access to download this file", {"has_key": True}, R.PAID),
            (403, "Your API key does not have the required scope", {}, R.SCOPE),
            (403, "This file failed the security scan", {}, R.SCAN_FAILED),
            (404, "File not found", {}, R.UNAVAILABLE),
            (410, "Model archived", {}, R.ARCHIVED),
            (429, "unusual amount of downloading", {"retry_after": 120}, R.RATE_LIMITED),
            (451, "", {}, R.REGION_BLOCKED),
            (403, "Civitai is not available in your region", {}, R.REGION_BLOCKED),
            (403, "SignatureDoesNotMatch", {"host": "storage"}, R.LINK_EXPIRED),
            (403, "gated repo", {"host": "hf"}, R.HF_GATED),
            (401, "", {"host": "hf"}, R.HF_AUTH),
            (502, "", {}, R.SERVER_ERROR),
            (None, "SHA256 mismatch: expected 1234…", {}, R.HASH_MISMATCH),
            (None, "[Errno 28] No space left on device", {}, R.DISK_FULL),
            (None, "Network error after 6 attempts: ConnectionError", {}, R.NETWORK),
            (None, "Rate limited by Civitai (429).", {}, R.RATE_LIMITED),
        ]
        for status, body, kw, expected in cases:
            self.assertEqual(self.code(status, body, **kw), expected, (status, body))

    def test_messages_name_the_fix(self):
        ea = R.classify(403, "Early Access - deadline: 2099-01-05T00:00:00Z", page_url="https://civitai.red/models/1")
        self.assertIn("2099", ea.message)
        self.assertEqual(ea.action, {"kind": "open_civitai", "label": "Open on Civitai", "url": "https://civitai.red/models/1"})
        rl = R.classify(429, "", retry_after=42)
        self.assertEqual((rl.retry_after, rl.action["kind"]), (42, "retry_at"))
        self.assertEqual(R.classify(401, "", has_key=False).action["kind"], "accounts")
        for r in (ea, rl):
            self.assertTrue(r.fix)

    def test_paid_flags(self):
        self.assertEqual(R.paid_flags({"permanent": True}), {"paid": True, "early_access": None})
        self.assertEqual(R.paid_flags({"permanent": False, "endsAt": FUTURE})["early_access"], {"ends_at": FUTURE})
        self.assertEqual(R.paid_flags({"permanent": False, "endsAt": PAST}), {"paid": False, "early_access": None})
        self.assertEqual(R.paid_flags(None), {"paid": False, "early_access": None})


if __name__ == "__main__":
    unittest.main()
