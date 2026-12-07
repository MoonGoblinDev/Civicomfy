"""Tests for api/orchestration.py (session D): error mapping, cost and output parsing, and the HTTP client
against a fake session. No network. Shapes are from the M0 live tests and live whatif calls (2026-12-04).

    python -m unittest tests.test_orchestration_client -v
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
if "civicomfy" not in sys.modules:
    _pkg = types.ModuleType("civicomfy")
    _pkg.__path__ = [REPO]
    sys.modules["civicomfy"] = _pkg
from civicomfy.api import orchestration as O  # noqa: E402

WHATIF = {
    "id": "x", "status": "unassigned",
    "transactions": {"list": [{"type": "debit", "amount": 10, "accountType": "blue"}], "insufficientBuzz": False},
    "cost": {"base": 6, "total": 10},
    "steps": [{"$type": "imageGen", "status": "unassigned", "queuePosition": None, "output": {"images": [
        {"id": "a-0.png", "available": False, "url": "https://orchestration-new.civitai.com/v2/consumer/blobs/a-0.png?sig=1",
         "previewUrl": "https://p/a-0.png", "width": 1024, "height": 1024}]}}],
}
CUSTOM_DONE = {
    "id": "w1", "status": "succeeded",
    "transactions": {"list": [{"type": "debit", "amount": 2, "id": "t", "accountType": "blue"}]},
    "cost": {"total": 2},
    "steps": [{"$type": "customComfy", "status": "succeeded", "output": {
        "blobs": [{"id": "b.png", "available": True, "url": "https://x/b.png", "nsfwLevel": "pg"}],
        "tempBlobs": [], "traceUrl": "https://x/trace.txt",
        "usage": {"buzzPerSecond": 1, "runtimeSeconds": 1.22, "estimatedCost": 2}}}],
}


class FakeResponse:
    def __init__(self, status=200, body=None, headers=None, text=None, content=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.text = text if text is not None else (json.dumps(body) if body is not None else "")
        self.content = content if content is not None else self.text.encode()

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body

    # streaming download
    def iter_content(self, n):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        return self.responses.pop(0)


class ErrorMappingTests(unittest.TestCase):
    def test_insufficient_buzz(self):
        e = O.map_http_error(400, {"title": "Bad Request", "detail": "Insufficient buzz to run this workflow"})
        self.assertEqual(e.code, "insufficient_buzz")
        self.assertIn("No Buzz was spent", e.message)
        self.assertTrue(e.fix)

    def test_402_budget(self):
        self.assertEqual(O.map_http_error(402, {"title": "budgetExceeded"}).code, "insufficient_buzz")

    def test_key_daily_limit(self):
        e = O.map_http_error(400, {"detail": "This API key has used its daily Buzz limit"})
        self.assertEqual(e.code, "key_buzz_limit")
        self.assertIn("civitai.com/user/account", e.fix)

    def test_auth(self):
        self.assertEqual(O.map_http_error(401, {"title": "Unauthorized"}).code, "unauthorized")
        self.assertEqual(O.map_http_error(403, {"title": "Forbidden"}).code, "forbidden_scope")
        self.assertEqual(O.map_http_error(403, {"detail": "missing the required scope AIServicesWrite"}).code,
                         "forbidden_scope")
        self.assertEqual(O.map_http_error(403, {"detail": "mature content is not permitted"}).code,
                         "mature_not_allowed")

    def test_rate_limit_and_server(self):
        e = O.map_http_error(429, None, "", retry_after=12)
        self.assertEqual((e.code, e.retry_after), ("rate_limited", 12))
        self.assertIn("12", e.fix)
        self.assertEqual(O.map_http_error(503, None, "oops").code, "civitai_unavailable")

    def test_validation_and_content(self):
        e = O.map_http_error(400, {"title": "One or more validation errors occurred.",
                                   "errors": {"steps[0].input.width": ["The value is too large."]}})
        self.assertEqual(e.code, "invalid_request")
        self.assertIn("steps[0].input.width", e.message)
        self.assertEqual(O.map_http_error(400, {"detail": "Prompt was blocked by moderation"}).code,
                         "content_blocked")

    def test_404_409(self):
        self.assertEqual(O.map_http_error(404, {"title": "Not Found"}).code, "not_found")
        self.assertEqual(O.map_http_error(409, {"title": "Conflict"}).code, "conflict")


class ParsingTests(unittest.TestCase):
    def test_cost_from_whatif(self):
        c = O.summarize_cost(WHATIF)
        self.assertEqual(c["buzz"], 10)
        self.assertEqual(c["account"], "blue")
        self.assertEqual(c["accounts"], [{"account": "blue", "amount": 10}])
        self.assertFalse(c["insufficient"])

    def test_cost_mixed_and_refund(self):
        wf = {"transactions": {"list": [
            {"type": "debit", "amount": 5, "accountType": "green"},
            {"type": "debit", "amount": 3, "accountType": "blue"},
            {"type": "credit", "amount": 1, "accountType": "blue"}], "insufficientBuzz": True}}
        c = O.summarize_cost(wf)
        self.assertEqual(c["buzz"], 7)
        self.assertEqual(c["account"], "green")
        self.assertTrue(c["insufficient"])

    def test_cost_missing(self):
        self.assertIsNone(O.summarize_cost({})["buzz"])
        self.assertEqual(O.summarize_cost({"cost": {"total": 4}})["buzz"], 4)

    def test_outputs(self):
        self.assertEqual([b["id"] for b in O.all_outputs(WHATIF)], ["a-0.png"])
        self.assertEqual([b["id"] for b in O.all_outputs(CUSTOM_DONE)], ["b.png"])
        self.assertEqual(O.step_outputs({"output": {"video": {"id": "v.mp4"}}})[0]["id"], "v.mp4")

    def test_failure_reasons(self):
        blocked = {"status": "failed", "steps": [{"jobs": [{"status": "failed", "reason": "blocked",
                                                             "blockedReason": "NSFW prompt"}]}]}
        self.assertEqual(O.failure_reason(blocked)["code"], "content_blocked")
        self.assertIn("NSFW prompt", O.failure_reason(blocked)["message"])
        self.assertEqual(O.failure_reason({"status": "failed", "steps": [{"jobs": [
            {"reason": "no_provider_available"}]}]})["code"], "no_provider")
        self.assertEqual(O.failure_reason({"status": "expired", "steps": []})["code"], "timeout")
        self.assertEqual(O.failure_reason({"status": "canceled", "steps": []})["code"], "cancelled")
        self.assertEqual(O.failure_reason({"status": "failed", "steps": []})["code"], "generation_failed")

    def test_progress(self):
        self.assertEqual(O.progress_of({"status": "processing", "steps": [{}]})["phase"], "generating")
        p = O.progress_of({"status": "scheduled", "steps": [{"queuePosition": {"precedingJobs": 3}}]})
        self.assertEqual(p["phase"], "queued")
        self.assertIn("3 ahead", p["label"])
        self.assertEqual(O.progress_of({"status": "preparing", "steps": [{}]})["phase"], "preparing")

    def test_body_helpers(self):
        body = O.workflow_body([{"$type": "imageGen", "input": {"outputFormat": "jpeg"}}],
                               tags=["civicomfy", "x"] + [f"t{i}" for i in range(12)], allowMatureContent=False,
                               currencies=None)
        self.assertEqual(body["tags"][0], "civicomfy")
        self.assertEqual(body["tags"].count("civicomfy"), 1)
        self.assertEqual(len(body["tags"]), 10)
        self.assertNotIn("currencies", body)
        self.assertEqual(O.force_png(body)["steps"][0]["input"]["outputFormat"], "png")
        cc = O.force_png({"steps": [{"$type": "customComfy", "input": {"workflow": {}}}]})
        self.assertNotIn("outputFormat", cc["steps"][0]["input"])


def vid(**inp):
    return {"$type": "videoGen", "input": inp}


def poly(**inp):
    return {"$type": "polyGen", "input": inp}


class PricingTests(unittest.TestCase):
    """Documented prices (developer.civitai.com recipe pages). Expected values are the docs' own worked examples."""

    def p(self, step, sizes=None):
        return O.price_step(step, sizes)

    def test_ltx2(self):
        self.assertEqual(self.p(vid(engine="ltx2.3", width=1280, height=720, duration=5, fps=24,
                                    numInferenceSteps=20)), 133)
        self.assertEqual(self.p(vid(engine="ltx2.3", width=1280, height=720, duration=5, fps=24,
                                    numInferenceSteps=40)), 266)
        self.assertEqual(self.p(vid(engine="ltx2.3", width=1920, height=1080, duration=5, fps=24,
                                    numInferenceSteps=20)), 299)
        # the live-test settings: cheapest documented clip
        self.assertEqual(self.p(vid(engine="ltx2.3", width=1280, height=720, duration=3, fps=24,
                                    numInferenceSteps=8)), 32)
        self.assertIsNone(self.p(vid(engine="ltx2.3", duration=5)))  # size unknown -> no price

    def test_wan(self):
        self.assertEqual(self.p(vid(engine="wan", version="v3.0", resolution="720p", duration=5)), 650)
        self.assertEqual(self.p(vid(engine="wan", version="v3.0", resolution="1080p", duration=5, usePrime=True)), 1820)
        self.assertEqual(self.p(vid(engine="wan", version="v2.7", duration=10)), 1300)
        self.assertEqual(self.p(vid(engine="wan", version="v2.6", resolution="1080p", duration=5)), 975)
        self.assertEqual(self.p(vid(engine="wan", version="v2.5", resolution="480p", duration=5)), 500)
        self.assertEqual(self.p(vid(engine="wan", version="v2.2", resolution="720p", useTurbo=True)), 130)
        self.assertEqual(self.p(vid(engine="wan", version="v2.2", resolution="720p", duration=5)), 520)
        self.assertEqual(self.p(vid(engine="wan", version="v2.2-5b", mode="fast")), 32.5)
        self.assertEqual(self.p(vid(engine="wan", version="v2.2-5b", provider="fal", resolution="720p", duration=5)), 142.35)
        self.assertEqual(self.p(vid(engine="wan", version="v2.1", provider="civitai", width=1280, height=720, duration=5)), 1000)
        self.assertIsNone(self.p(vid(engine="wan", version="v2.2", provider="comfy", resolution="720p", duration=5)))
        # C's body (Civitai's site client shape): 832x480, 5 s @ 16 fps, 20 steps -> 80 frames
        self.assertEqual(self.p(vid(engine="wan", version="v2.2", provider="comfy", width=832, height=480, duration=5,
                                    fps=16, steps=20, cfgScale=3.5, shift=5)), 125)
        self.assertEqual(self.p(vid(engine="veo3", duration=8, fastMode=True)), 2000)
        self.assertGreaterEqual(self.p(vid(engine="wan", version="v2.2", provider="comfy", width=832, height=480,
                                           length=81, steps=20)), 100)

    def test_hosted_video(self):
        self.assertEqual(self.p(vid(engine="kling-v3", mode="Standard", duration=5)), 1095)
        self.assertEqual(self.p(vid(engine="kling-v3", mode="Professional", generateAudio=True, duration=5)), 1820)
        self.assertEqual(self.p(vid(engine="kling-v3", operation="v2v-edit", mode="Standard", duration=5)), 1640)
        self.assertEqual(self.p(vid(engine="veo3", duration=8, mode="standard")), 3333)
        self.assertGreaterEqual(self.p(vid(engine="veo3", duration=8, mode="lite", generateAudio=False)), 667)
        self.assertIsNone(self.p(vid(engine="veo3", duration=5)))
        self.assertEqual(self.p(vid(engine="seedance", model="v2-mini", resolution="720p", duration=5)), 490)
        self.assertEqual(self.p(vid(engine="seedance", model="v2.5", resolution="480p", duration=30)), 4020)
        self.assertEqual(self.p(vid(engine="grok", resolution="480p", duration=6)), 390)
        self.assertEqual(self.p(vid(engine="vidu", duration=8)), 600)
        self.assertEqual(self.p(vid(engine="vidu-q3", turbo=True, resolution="720p", duration=5)), 500)
        self.assertEqual(self.p(vid(engine="vidu-q4", resolution="540p", duration=5)), 293)
        self.assertEqual(self.p(vid(engine="happy-horse", version="v1.1", resolution="720p", duration=5)), 910)
        self.assertEqual(self.p(vid(engine="flux3-video", draft=True, duration=5)), 390)
        self.assertEqual(self.p(vid(engine="flux", version="v3.0", draft=True, duration=5)), 390)
        self.assertEqual(self.p(vid(engine="flux", version="v3.0-max", resolution="1080p", duration=5)), 1885)
        self.assertEqual(self.p(vid(engine="minimax-h3", resolution="2K", duration=10)), 1700)
        self.assertEqual(self.p(vid(engine="minimax-h3", duration=10, referenceImages=[1] * 8)), 1856)
        self.assertEqual(self.p(vid(engine="gemini-omni", model="1.1-flash", resolution="720p")), 2500)
        self.assertEqual(self.p(vid(engine="gemini-omni", model="1.2-flash", resolution="720p", duration=10)), 1715)
        self.assertEqual(self.p(vid(engine="gemini-omni", model="1.2-flash", resolution="360p", duration=15)), 875)
        self.assertEqual(self.p(vid(engine="happyHorse", version="v1.1", resolution="1080p", duration=5)), 1170)
        self.assertEqual(self.p(vid(engine="ltx2.3", operation="createVideo", model="22b-distilled", width=1280,
                                    height=720, duration=3, fps=24, numInferenceSteps=8, generateAudio=False)), 32)
        self.assertEqual(self.p(vid(engine="hunyuan", width=854, height=480, duration=5, steps=40)), 1000)
        self.assertEqual(self.p(vid(engine="hunyuan", width=320, height=240, duration=1, steps=8)), 100)
        self.assertIsNone(self.p(vid(engine="kling", model="v2.5-turbo", duration="5")))  # not documented

    def test_3d(self):
        self.assertEqual(self.p(poly(model="hunyuan3D")), 160)
        self.assertEqual(self.p(poly(model="hunyuan3D", shouldTexture=False)), 60)
        self.assertEqual(self.p(poly(model="hunyuan3D", operation="shapeGen")), 60)
        self.assertEqual(self.p(poly(model="hunyuan3D", operation="texGen")), 100)
        self.assertEqual(self.p(poly(model="hunyuan3D", octreeResolution=512)), 220)
        self.assertEqual(self.p(poly(model="hunyuan3D", modelVersion="v2.1")), 160)
        # the live-test settings
        self.assertEqual(self.p(poly(model="hunyuan3D", operation="shapeGen", modelVersion="v2-mini",
                                     octreeResolution=128, steps=2)), 12)
        self.assertEqual(self.p(poly(model="tripo")), 390)
        self.assertEqual(self.p(poly(model="tripo", texture="no")), 260)
        self.assertEqual(self.p(poly(model="tripo", texture="HD", quad=True)), 585)
        self.assertEqual(self.p(poly(model="meshy", modelVersion="v6")), 1040)
        self.assertEqual(self.p(poly(model="meshy", modelVersion="v7")), 1560)
        self.assertEqual(self.p(poly(model="meshy", modelVersion="v7.1", geometryResolution="2k")), 1820)
        self.assertEqual(self.p(poly(model="meshy", modelVersion="v7", enableRigging=True, enableAnimation=True)), 1976)

    def test_audio_and_background(self):
        self.assertEqual(self.p({"$type": "aceStepAudio", "input": {"duration": 10}}), 2)
        self.assertEqual(self.p({"$type": "aceStepAudio", "input": {"duration": 15}}), 2.5)
        self.assertEqual(self.p({"$type": "aceStepAudio", "input": {"duration": 180}}), 19)
        bg = {"$type": "imageBackgroundRemoval", "input": {"image": "media:0"}}
        for size, want in (((512, 768), 6), ((1024, 1024), 7), ((2048, 2048), 9), ((4096, 4096), 18)):
            self.assertEqual(self.p(bg, {"media:0": size}), want)
        self.assertEqual(self.p(bg), 9)  # unknown size priced as 2048^2

    def test_body(self):
        body = {"steps": [{"$type": "aceStepAudio", "input": {"duration": 15}},
                          {"$type": "imageBackgroundRemoval", "input": {"image": "x"}}]}
        self.assertEqual(O.price_body(body, {"x": (512, 768)}), 9)  # 2.5 + 6, rounded up
        self.assertIsNone(O.price_body({"steps": [{"$type": "imageGen", "input": {}}]}))
        self.assertIsNone(O.price_body({"steps": [{"$type": "somethingNew", "input": {}}]}))

    def test_blob_kinds(self):
        self.assertEqual(O.blob_kind({"id": "a.mp4"}), ("video", "mp4"))
        self.assertEqual(O.blob_kind({"id": "a.mp3", "type": "audio"}), ("audio", "mp3"))
        self.assertEqual(O.blob_kind({"id": "m.glb", "format": "glb"}), ("3d", "glb"))
        self.assertEqual(O.blob_kind({"id": "x", "type": "model3d"}), ("3d", None))
        self.assertEqual(O.blob_kind({"id": "a.png"}), ("image", "png"))
        st = {"output": {"model": {"id": "m.glb"}, "fbxModel": {"id": "m.fbx"}, "thumbnail": {"id": "t.png"}}}
        self.assertEqual([(b["id"], b["role"]) for b in O.step_outputs(st)],
                         [("m.glb", "model"), ("m.fbx", "fbxModel"), ("t.png", "thumbnail")])


class ClientTests(unittest.TestCase):
    def setUp(self):
        self._sleep = O.time.sleep
        O.time.sleep = lambda s: None

    def tearDown(self):
        O.time.sleep = self._sleep

    def test_no_key(self):
        with self.assertRaises(O.OrchestrationError) as cm:
            O.Orchestration(None)
        self.assertEqual(cm.exception.code, "no_key")

    def test_whatif_retries_429(self):
        s = FakeSession([FakeResponse(429, {"title": "Too Many Requests"}, {"Retry-After": "1"}),
                         FakeResponse(200, WHATIF)])
        c = O.Orchestration("k" * 32, session=s)
        self.assertEqual(c.whatif({"steps": [{"$type": "imageGen", "input": {}}]})["id"], "x")
        self.assertEqual(len(s.calls), 2)
        method, url, kw = s.calls[0]
        self.assertEqual((method, kw["params"]), ("POST", {"whatif": "true"}))
        self.assertTrue(url.startswith("https://orchestration.civitai.com/v2/consumer/workflows"))
        self.assertEqual(kw["headers"]["Authorization"], "Bearer " + "k" * 32)

    def test_whatif_allow_list(self):
        s = FakeSession([])
        c = O.Orchestration("k" * 32, session=s)
        for steps in ([{"$type": "promptEnhancement", "input": {}}],
                      [{"$type": "comfyNodepackSnapshot", "input": {}}],
                      [{"$type": "imageGen", "input": {}}, {"$type": "imageUpscaler", "input": {}}],
                      []):
            with self.assertRaises(O.OrchestrationError) as cm:
                c.whatif({"steps": steps})
            self.assertEqual(cm.exception.code, "whatif_not_free")
        self.assertEqual(s.calls, [])  # nothing was sent
        self.assertEqual(O.WHATIF_SAFE_STEPS, frozenset({"imageGen", "customComfy"}))
        self.assertFalse(hasattr(O.Orchestration, "snapshot_nodepacks"))

    def test_submit_never_retried(self):
        s = FakeSession([FakeResponse(503, {"title": "Service Unavailable"}), FakeResponse(200, WHATIF)])
        c = O.Orchestration("k" * 32, session=s)
        with self.assertRaises(O.OrchestrationError) as cm:
            c.submit({"steps": []})
        self.assertEqual(cm.exception.code, "civitai_unavailable")
        self.assertEqual(len(s.calls), 1)
        self.assertEqual(s.calls[0][2]["params"], {"wait": 0})

    def test_submit_insufficient(self):
        s = FakeSession([FakeResponse(400, {"title": "Bad Request", "detail": "Insufficient buzz"})])
        with self.assertRaises(O.OrchestrationError) as cm:
            O.Orchestration("k" * 32, session=s).submit({"steps": []})
        self.assertEqual(cm.exception.code, "insufficient_buzz")

    def test_cancel_is_json_patch(self):
        s = FakeSession([FakeResponse(200, {"id": "w1", "status": "canceled"})])
        O.Orchestration("k" * 32, session=s).cancel("w1")
        method, url, kw = s.calls[0]
        self.assertEqual(method, "PATCH")
        self.assertTrue(url.endswith("/workflows/w1"))
        self.assertEqual(kw["json"], [{"op": "replace", "path": "/status", "value": "canceled"}])
        self.assertEqual(kw["headers"]["Content-Type"], "application/json-patch+json")

    def test_delete_and_query(self):
        s = FakeSession([FakeResponse(204, None, text=""), FakeResponse(200, {"items": [CUSTOM_DONE], "next": "c2"})])
        c = O.Orchestration("k" * 32, session=s)
        self.assertIsNone(c.delete("w1"))
        self.assertEqual(s.calls[0][0], "DELETE")
        res = c.query(cursor="c1", take=5, exclude_failed=True)
        self.assertEqual(res["next"], "c2")
        self.assertEqual(s.calls[1][2]["params"], {"take": 5, "tags": ["civicomfy"], "cursor": "c1",
                                                   "excludeFailed": "true"})

    def test_network_error(self):
        import requests
        s = FakeSession([requests.exceptions.ConnectionError("x")] * 4)
        with self.assertRaises(O.OrchestrationError) as cm:
            O.Orchestration("k" * 32, session=s).get("w1")
        self.assertEqual(cm.exception.code, "network")

    def test_wait_blob_available(self):
        pending = json.loads(json.dumps(CUSTOM_DONE))
        pending["steps"][0]["output"]["blobs"][0]["available"] = False
        s = FakeSession([FakeResponse(200, pending), FakeResponse(200, CUSTOM_DONE)])
        t = [0.0]
        b = O.Orchestration("k" * 32, session=s).wait_blob_available(
            "w1", "b.png", timeout=60, interval=5, sleep=lambda d: t.__setitem__(0, t[0] + d), clock=lambda: t[0])
        self.assertEqual(b["url"], "https://x/b.png")

    def test_wait_blob_timeout(self):
        pending = json.loads(json.dumps(CUSTOM_DONE))
        pending["steps"][0]["output"]["blobs"][0]["available"] = False
        s = FakeSession([FakeResponse(200, pending) for _ in range(5)])
        t = [0.0]
        b = O.Orchestration("k" * 32, session=s).wait_blob_available(
            "w1", "b.png", timeout=10, interval=5, sleep=lambda d: t.__setitem__(0, t[0] + d), clock=lambda: t[0])
        self.assertIsNone(b)

    def test_download_blob_sends_no_key(self):
        s = FakeSession([FakeResponse(200, None, text="", content=b"PNGDATA")])
        data = O.Orchestration("k" * 32, session=s).download_blob("https://x/b.png?sig=1")
        self.assertEqual(data, b"PNGDATA")
        self.assertNotIn("Authorization", s.calls[0][2].get("headers") or {})

    def test_download_blob_retries_once(self):
        import requests
        s = FakeSession([requests.exceptions.ReadTimeout("stall"), FakeResponse(200, None, text="", content=b"OK")])
        s.get = lambda url, **kw: (s.calls.append(("GET", url, kw)), s.responses.pop(0))[1] if not isinstance(
            s.responses[0], Exception) else (s.calls.append(("GET", url, kw)), (_ for _ in ()).throw(s.responses.pop(0)))[1]
        self.assertEqual(O.Orchestration("k" * 32, session=s).download_blob("https://x/b.png"), b"OK")
        self.assertEqual(len(s.calls), 2)

    def test_upload_blob(self):
        s = FakeSession([])
        s.posts = []

        def post(url, **kw):
            s.posts.append((url, kw))
            return FakeResponse(415, {"title": "Unsupported"}) if len(s.posts) == 1 else \
                FakeResponse(201, {"type": "image", "id": "b.png", "available": True, "url": "https://o/b.png"})
        s.post = post
        res = O.Orchestration("k" * 32, session=s).upload_blob(b"PNG", "a.png")
        self.assertEqual(res["url"], "https://o/b.png")
        self.assertTrue(s.posts[0][0].endswith("/v2/consumer/blobs"))
        self.assertEqual(s.posts[0][1]["headers"]["Content-Type"], "image/png")
        self.assertIn("files", s.posts[1][1])  # multipart fallback

    def test_mask(self):
        self.assertEqual(O.mask_key("abcdef1234"), "••••1234")


if __name__ == "__main__":
    unittest.main()
