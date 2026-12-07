# ================================================
# File: api/orchestration.py
# ================================================
"""Civitai orchestration client (2.0, session D): https://orchestration.civitai.com/v2/consumer.

Synchronous (``requests``); async routes call it through ``asyncio.to_thread``.

- ``whatif``: free cost preview. ``submit``: wait=0, returns at once. ``get`` / ``query`` / ``cancel`` (JSON Patch
  ``/status`` -> ``canceled``) / ``delete``.
- Blobs: ``wait_blob_available`` polls the workflow until an output blob is ``available`` (Civitai withholds some
  outputs for a while, and tiny or blank ones forever), then hands back a fresh signed URL.
- Every HTTP failure is raised as ``OrchestrationError`` with a stable ``code``, a user-facing ``message`` and a
  ``fix``. Shapes are from the M0 live tests (docs/2.0-build-plan.md) and live ``whatif`` calls.

The key is only ever sent to orchestration.civitai.com, never logged.
"""
import re
import logging
import math
import random
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import requests

log = logging.getLogger("civicomfy")

ORCH_HOST = "orchestration.civitai.com"
ORCH_BASE = f"https://{ORCH_HOST}/v2/consumer"
TERMINAL = ("succeeded", "failed", "expired", "canceled")
RUNNING = ("unassigned", "preparing", "scheduled", "processing")
CIVICOMFY_TAG = "civicomfy"
# Step types whose whatif=true previews were seen to be free. promptEnhancement's was billed (2026-12-04), so
# everything not listed is refused by Orchestration.whatif.
WHATIF_SAFE_STEPS = frozenset({"imageGen", "customComfy"})
TIMEOUT = (10, 60)

try:  # share the plugin's User-Agent when available
    from .civitai import USER_AGENT
except Exception:  # pragma: no cover
    USER_AGENT = "Civicomfy"

_session = requests.Session()
_session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})

BUZZ_PAGE = "https://civitai.com/purchase/buzz"
KEYS_PAGE = "https://civitai.com/user/account#api-keys"


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
class OrchestrationError(Exception):
    """A refusal or failure from the orchestrator, already in user-facing words."""

    def __init__(self, code: str, message: str, fix: Optional[str] = None, status: Optional[int] = None,
                 details: Any = None, retry_after: Optional[int] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fix = fix
        self.status = status
        self.details = details
        self.retry_after = retry_after

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"code": self.code, "message": self.message}
        if self.fix:
            d["fix"] = self.fix
        if self.retry_after is not None:
            d["retry_after"] = self.retry_after
        return d


def _problem_text(body: Any, text: str) -> str:
    """All human-readable text in an RFC 7807 problem (title, detail, errors{})."""
    if not isinstance(body, dict):
        return (text or "")[:600]
    parts: List[str] = []
    for k in ("title", "detail", "message", "error"):
        v = body.get(k)
        if isinstance(v, str) and v.strip():
            parts.append(v.strip())
    errs = body.get("errors")
    if isinstance(errs, dict):
        for field, msgs in errs.items():
            if isinstance(msgs, list):
                parts.extend(f"{field}: {m}" for m in msgs if isinstance(m, str))
            elif isinstance(msgs, str):
                parts.append(f"{field}: {msgs}")
    return " · ".join(parts)[:600]


def map_http_error(status: int, body: Any, text: str = "", retry_after: Optional[int] = None) -> OrchestrationError:
    """Turn an orchestrator HTTP error into a named OrchestrationError."""
    msg = _problem_text(body, text)
    low = msg.lower()
    if "daily buzz limit" in low or ("api key" in low and "limit" in low and "buzz" in low):
        return OrchestrationError(
            "key_buzz_limit", "This API key has used its daily Buzz limit on Civitai.",
            "Raise or remove the key's Buzz limit at civitai.com/user/account, or wait until tomorrow.",
            status, msg)
    if (status == 402 or "insufficient" in low or "not enough buzz" in low or "insufficientbuzz" in low
            or "budgetexceeded" in low.replace(" ", "")):
        return OrchestrationError(
            "insufficient_buzz", "Not enough Buzz for this run. No Buzz was spent.",
            f"Buy or earn Buzz at {BUZZ_PAGE}, or pick fewer images or a cheaper setup.", status, msg)
    if status == 401:
        return OrchestrationError(
            "unauthorized", "Civitai didn't accept the API key.",
            "Check the key on the Accounts screen; it may have been revoked.", status, msg)
    if status == 403:
        if "scope" in low or "permission" in low or not msg or low.strip() == "forbidden":
            return OrchestrationError(
                "forbidden_scope", "This API key isn't allowed to generate on Civitai.",
                "Create a key with the AI Services (read and write) permissions, then save it in Accounts.",
                status, msg)
        if "mature" in low:
            return OrchestrationError(
                "mature_not_allowed", "Civitai won't make mature content with this account or Buzz type.",
                "Turn off Mature, or pay with yellow Buzz.", status, msg)
        return OrchestrationError("forbidden", f"Civitai refused this run: {msg}", None, status, msg)
    if status == 404:
        return OrchestrationError("not_found", "Civitai has no record of this run anymore.",
                                  "It may have expired (runs are kept 30 days) or been deleted.", status, msg)
    if status == 409:
        return OrchestrationError("conflict", "That run can't be changed in its current state.", None, status, msg)
    if status == 429:
        return OrchestrationError(
            "rate_limited", "Civitai is limiting requests right now.",
            f"Try again in {retry_after} s." if retry_after else "Try again in a minute.", status, msg,
            retry_after)
    if status == 400:
        if any(w in low for w in ("blocked", "moderat", "prohibited", "not allowed content", "inappropriate")):
            return OrchestrationError("content_blocked", "Civitai blocked this prompt or image.",
                                      "Rework the prompt or image; the same input will be blocked again.",
                                      status, msg)
        m = re.search(r"(?:messages:\s*)?([^·]+?) is not enabled for generation", msg or "")
        if m:  # a LoRA / checkpoint its creator hasn't opened to Civitai's generator
            name = re.sub(r"^\s*messages:\s*", "", m.group(1)).strip()
            return OrchestrationError(
                "resource_disabled", f"Civitai's generator can't use {name}.",
                "Its creator hasn't enabled it for on-site generation. Remove it to run on Civitai, or run locally.",
                status, name)
        m = re.search(r"does not have access to resource (urn:air:[^:\s]+:[^:\s]+:civitai:(\d+)@(\d+))", msg or "")
        if m:  # e.g. the official Flux.3 Klein weights, refused for this account by the orchestrator
            return OrchestrationError(
                "resource_access", "Your Civitai account can't generate with this model yet.",
                f"Open it on Civitai (civitai.com/models/{m.group(2)}?modelVersionId={m.group(3)}) and generate "
                "once there; Civitai may ask you to accept its licence. Then try again here.", status, msg)
        return OrchestrationError("invalid_request", f"Civitai rejected the settings: {msg or 'bad request'}",
                                  "Change the highlighted setting and try again.", status, body if isinstance(body, dict) else msg)
    if status >= 500:
        return OrchestrationError("civitai_unavailable", "Civitai's generator is having trouble right now.",
                                  "Try again in a few minutes.", status, msg)
    return OrchestrationError("civitai_error", f"Civitai returned HTTP {status}: {msg}", None, status, msg)


# ---------------------------------------------------------------------------
# Workflow helpers (pure)
# ---------------------------------------------------------------------------
def summarize_cost(workflow: Dict[str, Any]) -> Dict[str, Any]:
    """{"buzz": total debit or None, "account": main colour, "accounts": [{account, amount}], "insufficient"}."""
    tx = (workflow or {}).get("transactions") or {}
    items = tx.get("list") if isinstance(tx, dict) else tx
    by: Dict[str, float] = {}
    for t in items or []:
        if not isinstance(t, dict):
            continue
        amount = t.get("amount")
        if not isinstance(amount, (int, float)):
            continue
        acct = t.get("accountType") or t.get("account") or "blue"
        sign = -1 if (t.get("type") or "debit").lower() in ("credit", "refund") else 1
        by[acct] = by.get(acct, 0) + sign * amount
    accounts = [{"account": a, "amount": v} for a, v in by.items() if v]
    total = sum(v for v in by.values()) if by else None
    if total is None:
        cost = (workflow or {}).get("cost") or {}
        if isinstance(cost.get("total"), (int, float)) and cost.get("total"):
            total = cost["total"]
    main = max(accounts, key=lambda a: a["amount"])["account"] if accounts else None
    return {"buzz": total, "account": main, "accounts": accounts,
            "insufficient": bool(isinstance(tx, dict) and tx.get("insufficientBuzz"))}


def step_outputs(step: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Output blobs of a step: imageGen -> output.images[], videoGen -> output.video, comfy -> output.blobs[]."""
    out = (step or {}).get("output") or {}
    blobs: List[Dict[str, Any]] = []
    for key in ("images", "blobs", "videos"):
        v = out.get(key)
        if isinstance(v, list):
            blobs.extend(b for b in v if isinstance(b, dict))
    if isinstance(out.get("video"), dict):
        blobs.append(out["video"])
    if isinstance(out.get("image"), dict):
        blobs.append(out["image"])
    if isinstance(out.get("blob"), dict):  # imageUpscaler, aceStepAudio
        blobs.append(out["blob"])
    for key in POLYGEN_OUTPUT_KEYS:  # polyGen (3D): the GLB first, then its extras
        b = out.get(key)
        if isinstance(b, dict):
            blobs.append(dict(b, role=b.get("role") or key))
    return blobs


POLYGEN_OUTPUT_KEYS = ("model", "fbxModel", "thumbnail", "riggedModel", "riggedFbxModel", "animatedModel",
                      "animatedFbxModel")
_EXT_KIND = {"mp4": "video", "webm": "video", "mov": "video", "mp3": "audio", "wav": "audio", "flac": "audio",
             "ogg": "audio", "glb": "3d", "fbx": "3d", "gltf": "3d", "png": "image", "jpg": "image",
             "jpeg": "image", "webp": "image", "gif": "image"}


def blob_kind(blob: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    """(kind, format) of an output blob: image | video | audio | 3d, from its type, format or extension."""
    bid = str(blob.get("id") or "")
    ext = bid.rsplit(".", 1)[-1].lower() if "." in bid else None
    fmt = (blob.get("format") or ext or "").lower() or None
    t = (blob.get("type") or "").lower()
    if t in ("video", "audio", "image"):
        return t, fmt
    if t in ("model3d", "3d"):
        return "3d", fmt
    return _EXT_KIND.get(fmt or "", "image"), fmt


def all_outputs(workflow: Dict[str, Any]) -> List[Dict[str, Any]]:
    res: List[Dict[str, Any]] = []
    for s in (workflow or {}).get("steps") or []:
        res.extend(step_outputs(s))
    return res


def failure_reason(workflow: Dict[str, Any]) -> Dict[str, Any]:
    """Best error for a workflow that ended failed / expired / canceled."""
    status = (workflow or {}).get("status")
    reasons: List[str] = []
    blocked: List[str] = []
    for s in (workflow or {}).get("steps") or []:
        for j in s.get("jobs") or []:
            if j.get("reason"):
                reasons.append(str(j["reason"]))
            if j.get("blockedReason"):
                blocked.append(str(j["blockedReason"]))
        for b in step_outputs(s):
            if b.get("blockedReason"):
                blocked.append(str(b["blockedReason"]))
        for w in s.get("warnings") or []:
            if isinstance(w, str) and "block" in w.lower():
                blocked.append(w)
    if blocked or "blocked" in reasons:
        why = blocked[0] if blocked else ""
        return {"code": "content_blocked",
                "message": "Civitai blocked this run's content" + (f": {why}" if why else "."),
                "fix": "Rework the prompt or image; the same input will be blocked again."}
    if "no_provider_available" in reasons:
        return {"code": "no_provider", "message": "No Civitai GPU can run these settings right now.",
                "fix": "Try a more common size, fewer images, or again later."}
    if status == "expired" or any(r in ("timeout", "expired") for r in reasons):
        return {"code": "timeout", "message": "The run took too long on Civitai and was stopped.",
                "fix": "Try again, possibly with a smaller workload."}
    if status == "canceled":
        return {"code": "cancelled", "message": "The run was cancelled.",
                "fix": "If you didn't cancel it, your Buzz may have run out mid-run."}
    detail = reasons[0] if reasons else "no reason given"
    return {"code": "generation_failed", "message": f"Civitai couldn't finish this run ({detail}).",
            "fix": "Try again once; if it fails again, change the settings."}


def progress_of(workflow: Dict[str, Any]) -> Dict[str, Any]:
    """A Job.progress dict from a workflow's status."""
    status = (workflow or {}).get("status") or "unassigned"
    steps = (workflow or {}).get("steps") or []
    total = len(steps) or 1
    done = sum(1 for s in steps if s.get("status") == "succeeded")
    qpos = None
    for s in steps:
        q = s.get("queuePosition")
        if isinstance(q, dict):
            q = q.get("precedingJobs") if isinstance(q.get("precedingJobs"), int) else q.get("position")
        if isinstance(q, int):
            qpos = q
    if status in ("unassigned", "scheduled"):
        label = "Waiting for a Civitai GPU" + (f" · {qpos} ahead" if qpos else "")
        phase = "queued"
    elif status == "preparing":
        label, phase = "Civitai is loading the models", "preparing"
    elif status == "processing":
        label, phase = "Generating on Civitai", "generating"
    else:
        label, phase = status.capitalize(), "finishing"
    return {"phase": phase, "done": done, "total": total, "label": label}


def workflow_body(steps: List[Dict[str, Any]], tags: Iterable[str] = (), **extra: Any) -> Dict[str, Any]:
    """A WorkflowTemplate with Civicomfy's tag (Civitai allows at most 10 tags)."""
    all_tags = [CIVICOMFY_TAG] + [t for t in tags if t and t != CIVICOMFY_TAG]
    body: Dict[str, Any] = {"steps": steps, "tags": all_tags[:10]}
    body.update({k: v for k, v in extra.items() if v is not None})
    return body


def force_png(body: Dict[str, Any]) -> Dict[str, Any]:
    """Every image step outputs PNG (keeps metadata). customComfy steps are left alone (SaveImage writes PNG)."""
    for s in body.get("steps") or []:
        if s.get("$type") in ("imageGen", "textToImage", "comfy") and isinstance(s.get("input"), dict):
            s["input"]["outputFormat"] = "png"
    return body


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------
class Orchestration:
    def __init__(self, key: Optional[str], session: Optional[requests.Session] = None,
                 base: str = ORCH_BASE, max_retries: int = 3):
        if not key:
            raise OrchestrationError("no_key", "Add your Civitai API key to run on Civitai.",
                                     "Open Accounts and paste a key with the AI Services permissions.")
        self._key = key
        self.base = base
        self.s = session or _session
        self.max_retries = max_retries

    # -- transport -------------------------------------------------------
    def _req(self, method: str, path: str, params: Optional[Dict[str, Any]] = None, json: Any = None,
             content_type: str = "application/json", retry: bool = True) -> Any:
        url = f"{self.base}/{path.lstrip('/')}"
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": content_type}
        attempt = 0
        while True:
            try:
                r = self.s.request(method, url, params=params, json=json, headers=headers, timeout=TIMEOUT)
            except requests.exceptions.RequestException as e:
                if retry and attempt < self.max_retries:
                    attempt += 1
                    time.sleep(min(30, 2 ** attempt) * (0.5 + random.random() / 2))
                    continue
                raise OrchestrationError("network", "Couldn't reach Civitai's generator.",
                                         "Check the internet connection and try again.",
                                         None, type(e).__name__)
            if r.status_code < 400:
                if r.status_code == 204 or not r.content:
                    return None
                try:
                    return r.json()
                except ValueError:
                    raise OrchestrationError("civitai_error", "Civitai sent an unreadable reply.", None,
                                             r.status_code, (r.text or "")[:200])
            retry_after = None
            ra = r.headers.get("Retry-After")
            if ra:
                try:
                    retry_after = max(0, int(float(ra)))
                except ValueError:
                    retry_after = None
            # Retry 429/5xx for idempotent reads only (never re-submit a paid run).
            if retry and (r.status_code == 429 or r.status_code >= 500) and attempt < self.max_retries:
                attempt += 1
                time.sleep(min(30, retry_after if retry_after else 2 ** attempt) * (0.5 + random.random() / 2))
                continue
            try:
                body = r.json()
            except ValueError:
                body = None
            err = map_http_error(r.status_code, body, r.text or "", retry_after)
            log.info("Civitai orchestration %s %s -> HTTP %s (%s)", method, path.split("?")[0], r.status_code,
                     err.code)
            raise err

    # -- workflows -------------------------------------------------------
    def whatif(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Cost preview, only for step types where whatif has been seen to be free (WHATIF_SAFE_STEPS).

        Civitai ran and billed a whatif=true promptEnhancement call (2026-12-04), so any other step type is refused
        here before anything is sent."""
        types = [s.get("$type") for s in (body or {}).get("steps") or [] if isinstance(s, dict)]
        unsafe = [t for t in types if t not in WHATIF_SAFE_STEPS]
        if not types or unsafe:
            raise OrchestrationError(
                "whatif_not_free", "Civicomfy only previews the cost of image and canvas runs.",
                None, None, {"step_types": types})
        return self._req("POST", "workflows", params={"whatif": "true"}, json=body, retry=True)

    def submit(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Submit with wait=0. Never retried automatically: a retry could double-spend."""
        return self._req("POST", "workflows", params={"wait": 0}, json=body, retry=False)

    def submit_wait(self, body: Dict[str, Any], wait: int = 60) -> Dict[str, Any]:
        """Submit and wait up to ``wait`` s inline (short recipes such as promptEnhancement). Never retried."""
        return self._req("POST", "workflows", params={"wait": int(wait)}, json=body, retry=False)

    def get(self, workflow_id: str) -> Dict[str, Any]:
        return self._req("GET", f"workflows/{workflow_id}")

    def cancel(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        return self._req("PATCH", f"workflows/{workflow_id}",
                         json=[{"op": "replace", "path": "/status", "value": "canceled"}],
                         content_type="application/json-patch+json", retry=True)

    def delete(self, workflow_id: str) -> None:
        self._req("DELETE", f"workflows/{workflow_id}")

    def query(self, tags: Iterable[str] = (CIVICOMFY_TAG,), cursor: Optional[str] = None, take: int = 20,
              exclude_failed: bool = False, ascending: bool = False,
              hide_mature: Optional[bool] = None) -> Dict[str, Any]:
        params: Dict[str, Any] = {"take": int(take)}
        tags = [t for t in tags if t]
        if tags:
            params["tags"] = tags
        if cursor:
            params["cursor"] = cursor
        if exclude_failed:
            params["excludeFailed"] = "true"
        if ascending:
            params["ascending"] = "true"
        if hide_mature is not None:
            params["hideMatureContent"] = "true" if hide_mature else "false"
        res = self._req("GET", "workflows", params=params) or {}
        return {"items": res.get("items") or [], "next": res.get("next")}

    # -- blobs ----------------------------------------------------------
    def get_blob_info(self, blob_id: str) -> Dict[str, Any]:
        """Fresh signed URL for a blob (RefreshBlob)."""
        return self._req("POST", f"blobs/{blob_id}/refresh") or {}

    def wait_blob_available(self, workflow_id: str, blob_id: str, timeout: float = 120.0, interval: float = 5.0,
                            sleep: Callable[[float], None] = time.sleep,
                            clock: Callable[[], float] = time.monotonic) -> Optional[Dict[str, Any]]:
        """Poll the workflow until the blob is available. Returns the blob (fresh URL) or None on timeout."""
        deadline = clock() + timeout
        while True:
            wf = self.get(workflow_id)
            for b in all_outputs(wf):
                if b.get("id") == blob_id and b.get("available"):
                    return b
            if clock() >= deadline:
                return None
            sleep(interval)

    def download_blob(self, url: str, max_bytes: int = 512 * 1024 * 1024, attempts: int = 2) -> bytes:
        """Download a signed blob URL (no auth header: signed URLs don't need the key).

        A fresh connection each attempt, short read timeout, one retry: right after a run, a pooled connection to
        the blob host was seen to stall for minutes (2026-12-04), while a new request took under 5 s."""
        getter = self.s.get if self.s is not _session else requests.get
        last: Optional[Exception] = None
        for _ in range(max(1, attempts)):
            try:
                with getter(url, timeout=(10, 30), stream=True,
                            headers={"User-Agent": USER_AGENT, "Connection": "close"}) as r:
                    if r.status_code >= 400:
                        raise OrchestrationError("blob_unavailable", "Civitai couldn't hand over this output.",
                                                 "Try saving again; the link is refreshed each time.", r.status_code)
                    chunks: List[bytes] = []
                    size = 0
                    for chunk in r.iter_content(1 << 16):
                        size += len(chunk)
                        if size > max_bytes:
                            raise OrchestrationError("blob_too_big", "This output is larger than expected.", None)
                        chunks.append(chunk)
                    return b"".join(chunks)
            except requests.exceptions.RequestException as e:
                last = e
        raise OrchestrationError("network", "Couldn't download the output from Civitai.", "Try again.", None,
                                 type(last).__name__ if last else None)

    def upload_blob(self, data: bytes, filename: str = "source.png") -> Dict[str, Any]:
        """Store a local file in Civitai's blob store (POST /v2/consumer/blobs) -> Blob {id, url, available, ...}.

        For recipes that only accept Civitai-hosted sources (LTX2, Hunyuan3D). Not a step, so nothing is billed.
        The body format isn't documented: send the raw bytes, then fall back to a multipart form."""
        import mimetypes
        ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        url = f"{self.base}/blobs"
        headers = {"Authorization": f"Bearer {self._key}", "User-Agent": USER_AGENT}
        try:
            r = self.s.post(url, data=data, headers={**headers, "Content-Type": ctype}, timeout=(10, 120))
            if r.status_code in (400, 415):
                r = self.s.post(url, files={"file": (filename, data, ctype)}, headers=headers, timeout=(10, 120))
        except requests.exceptions.RequestException as e:
            raise OrchestrationError("network", "Couldn't upload the source file to Civitai.", "Try again.", None,
                                     type(e).__name__)
        if r.status_code == 413:
            raise OrchestrationError("too_large", "The source file is too large for Civitai.",
                                     "Use a smaller file.", 413)
        if r.status_code >= 400:
            try:
                body = r.json()
            except ValueError:
                body = None
            raise map_http_error(r.status_code, body, r.text or "")
        try:
            return r.json() or {}
        except ValueError:
            raise OrchestrationError("civitai_error", "Civitai sent an unreadable reply to the upload.", None,
                                     r.status_code)

    # -- tiers / misc ---------------------------------------------------
    def free_tier(self) -> Dict[str, Any]:
        return self._req("GET", "free-tier") or {}


# ---------------------------------------------------------------------------
# Documented prices (developer.civitai.com recipe pages, read 2026-12-04/05)
# ---------------------------------------------------------------------------
# whatif is only trusted for WHATIF_SAFE_STEPS; every other step type is priced here from the published formula, so
# the spending guard knows the cost before anything is sent. A setup whose price isn't documented returns None, and
# callers refuse to run it (code "price_unknown").
def _num(v: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _res_key(v: Any) -> str:
    r = str(v or "").lower().replace(" ", "")
    return {"2k": "2k", "4k": "4k"}.get(r, r)


def _video_price(inp: Dict[str, Any]) -> Optional[float]:
    eng = str(inp.get("engine") or "").lower()
    dur = _num(inp.get("duration"))
    if eng in ("ltx2", "ltx2.3"):
        w, h = _num(inp.get("width")), _num(inp.get("height"))
        fps = _num(inp.get("fps"), 24.0)
        steps = _num(inp.get("numInferenceSteps") or inp.get("steps"), 20.0)
        if not (w and h and dur):
            return None
        return float(math.ceil(w * h * dur * fps / 1_000_000 * 1.2 * steps / 20))
    if eng == "wan":
        ver = str(inp.get("version") or "").lower().lstrip("v")
        prov = str(inp.get("provider") or "fal").lower()
        res = _res_key(inp.get("resolution"))
        if ver == "3.0":
            rate = {"480p": 65, "720p": 130, "1080p": 260}.get(res)
            prime = {"480p": 88.4, "720p": 182, "1080p": 364}.get(res)
            r = prime if inp.get("usePrime") else rate
            return r * dur if r and dur else None
        if ver == "2.7":
            return 130 * dur if dur else None
        if ver == "2.6":
            r = {"720p": 130, "1080p": 195}.get(res)
            return r * dur if r and dur else None
        if ver in ("2.5", "2.1"):
            f = {"480p": 1, "720p": 2, "1080p": 3}.get(res)
            if f is None and ver == "2.1" and _num(inp.get("height")) and _num(inp.get("width")):
                short = min(_num(inp.get("height")), _num(inp.get("width")))  # civitai provider: width/height
                f = 1 if short <= 480 else 2 if short <= 720 else 3
            return 100 * f * dur if f and dur else None
        if ver == "2.2-5b":
            # Standard (and image-to-video) is the documented default; "fast" / "distill" are the cheaper modes.
            return {"fast": 32.5, "distill": 75.9, "standard": 142.35}.get(str(inp.get("mode") or "standard").lower())
        if ver == "2.2" and prov == "comfy":
            w, h = _num(inp.get("width")), _num(inp.get("height"))
            length = _num(inp.get("length") or inp.get("numFrames"))
            if not length and dur and _num(inp.get("fps")):
                length = dur * _num(inp.get("fps"))  # Civitai's site client sends duration + fps, no frame count
            steps = _num(inp.get("steps"))
            if not (w and h and length and steps):
                return None
            a, b = (1.22e-6, -0.14) if inp.get("images") or inp.get("sourceImage") else (2.53e-7, -0.0259)
            area = max(a * w * h + b, 0)
            return float(max(100, math.ceil((length * steps * area * 14 / 15) / 25) * 25))
        if ver == "2.2":
            if inp.get("useTurbo") or inp.get("turbo"):
                return {"720p": 130, "580p": 97.5, "480p": 65}.get(res)
            if inp.get("loras"):
                return 94.9 * dur if dur else None
            r = {"720p": 104, "580p": 78, "480p": 52}.get(res)
            return r * dur if r and dur else None
        return None
    if eng == "kling-v3":
        op = str(inp.get("operation") or "text-to-video").lower()
        pro = str(inp.get("mode") or "standard").lower().startswith("pro")
        if "v2v" in op or "video-to-video" in op or "edit" in op:
            r = 437 if pro else 328
        else:
            audio = bool(inp.get("generateAudio") or inp.get("sound"))
            r = (364 if audio else 292) if pro else (292 if audio else 219)
        return r * dur if dur else None
    if eng in ("veo3", "veo-3", "veo"):
        base = {4: 1667, 6: 2500, 8: 3333}.get(int(dur or 0))
        if not base:
            return None
        mode_name = inp.get("mode") or ("fast" if inp.get("fastMode") else "standard")  # site client: fastMode
        mode = {"standard": 1.0, "fast": 0.6, "lite": 0.3}.get(str(mode_name).lower())
        audio = 1.0 if inp.get("generateAudio", True) else 0.67
        return float(math.ceil(base * audio * mode)) if mode else None
    if eng == "seedance":
        rates = {"v2": {"480p": 90, "720p": 200, "1080p": 490}, "v2-fast": {"480p": 55, "720p": 120},
                 "v2-mini": {"480p": 44, "720p": 98, "1080p": 223}, "v2.5": {"480p": 134, "720p": 300}}
        r = rates.get(str(inp.get("model") or "v2").lower(), {}).get(_res_key(inp.get("resolution")))
        return r * dur if r and dur else None
    if eng == "grok":
        edit = "edit" in str(inp.get("operation") or "")
        r = {("480p", False): 65, ("720p", False): 91, ("480p", True): 78, ("720p", True): 104}.get(
            (_res_key(inp.get("resolution")), edit))
        return r * min(dur, 8 if edit else dur) if r and dur else None
    if eng == "vidu":
        return 600.0
    if eng == "vidu-q3":
        res = _res_key(inp.get("resolution"))
        hi = res in ("720p", "1080p")
        r = (100 if hi else 46) if inp.get("turbo") else (200 if hi else 91)
        return r * dur if dur and res in ("360p", "540p", "720p", "1080p") else None
    if eng == "vidu-q4":
        r = {"540p": 58.5, "720p": 123.5, "1080p": 156, "2k": 247, "4k": 507}.get(_res_key(inp.get("resolution")))
        return float(math.ceil(r * dur)) if r and dur else None
    if eng in ("happy-horse", "happyhorse"):
        v11 = str(inp.get("version") or "v1.1").lower().lstrip("v") == "1.1"
        res = _res_key(inp.get("resolution"))
        edit = "edit" in str(inp.get("operation") or "").lower()
        r = ({"720p": 182, "1080p": 234} if v11 else
             ({"720p": 364, "1080p": 728} if edit else {"720p": 182, "1080p": 364})).get(res)
        return r * dur if r and dur else None
    if eng == "minimax-h3":
        refs = inp.get("referenceImages") or []
        return 170 * dur + 52 * max(0, len(refs) - 5) if dur else None
    if eng == "gemini-omni":
        v12 = "1.2" in str(inp.get("model") or "")
        res = _res_key(inp.get("resolution"))
        rate = ({"360p": 58.286, "720p": 171.429, "1080p": 205.714, "4k": 274.286} if v12 else
                {"360p": 85, "720p": 250, "1080p": 300, "4k": 400}).get(res)
        # What Civitai reserves at submit (1.2: the requested seconds, 10 when omitted; 1.1: its 10 s cap); the
        # charge settles to the delivered length afterwards.
        secs = (dur or 10.0) if v12 else 10.0
        return float(math.ceil(rate * secs)) if rate else None
    if eng in ("flux3-video", "flux3", "flux"):
        op = str(inp.get("operation") or "textToVideo")
        draft = bool(inp.get("draft")) and "max" not in str(inp.get("version") or "")
        res = _res_key(inp.get("resolution"))
        if op == "extendVideo":
            r = 156 if draft else {"720p": 533, "1080p": 689}.get(res)
        elif op == "draftEnhance":
            r = 377
        else:
            r = 78 if draft else {"720p": 221, "1080p": 377}.get(res)
        return r * dur if r and dur else None
    if eng == "hunyuan":
        # Documented only as ranges ("rounded to the nearest 25, minimum 100"): use the top of the published range,
        # scaled from 854x480 / 5 s / 40 steps -> 1000, so the guard never under-counts.
        w, h = _num(inp.get("width"), 854.0), _num(inp.get("height"), 480.0)
        steps = _num(inp.get("steps"), 40.0)
        if not dur:
            return None
        est = 1000 * (w * h) / (854 * 480) * (dur / 5) * (steps / 40)
        return float(max(100, math.ceil(est / 25) * 25))
    return None


def _polygen_price(inp: Dict[str, Any]) -> Optional[float]:
    model = str(inp.get("model") or "").lower()
    if model in ("hunyuan3d", "hunyuan3d-2", "hunyuan"):
        ver = str(inp.get("modelVersion") or "v2").lower()
        default_steps = 30 if ver == "v2.1" else 5
        op = str(inp.get("operation") or "imageTo3D")
        shape = 60 * (_num(inp.get("octreeResolution"), 256.0) / 256) * (_num(inp.get("steps"), default_steps) /
                                                                         default_steps)
        if op == "texGen":
            return 100.0
        if op == "shapeGen":
            return float(math.ceil(shape))
        return float(math.ceil(shape + (100 if inp.get("shouldTexture", True) else 0)))
    if model == "tripo":
        tex = str(inp.get("texture") or "standard").lower()
        t = {"no": 390 if inp.get("pbr") else 260, "standard": 390, "hd": 520}.get(tex)
        return float(t + (65 if inp.get("quad") else 0)) if t else None
    if model == "meshy":
        ver = str(inp.get("modelVersion") or inp.get("version") or "v6").lower()
        if ver in ("v6", "6"):
            return 1040.0
        textured = inp.get("shouldTexture", True) if "shouldTexture" in inp else \
            str(inp.get("mode") or "full").lower() != "preview"
        total = 1040 + (520 if textured else 0)
        if ver in ("v7.1", "7.1"):
            total += {"2k": 260, "4k": 520}.get(_res_key(inp.get("geometryResolution")), 0)
        elif inp.get("ultraMode"):
            total += 260
        if inp.get("enableRigging"):
            total += 260
            if inp.get("enableAnimation"):
                total += 156
        return float(total)
    return None


def price_step(step: Dict[str, Any], sizes: Optional[Dict[str, Tuple[int, int]]] = None) -> Optional[float]:
    """Buzz for one step from Civitai's documented prices, or None when it isn't documented. ``sizes`` maps an
    image input value (URL) to its (width, height) for the per-megapixel recipes."""
    t = step.get("$type")
    inp = step.get("input") or {}
    sizes = sizes or {}
    if t == "videoGen":
        return _video_price(inp)
    if t == "aceStepAudio":
        return 1 + 0.1 * _num(inp.get("duration"), 60.0)
    if t == "polyGen":
        return _polygen_price(inp)
    if t == "imageBackgroundRemoval":
        w, h = sizes.get(str(inp.get("image")), (None, None))
        mp = (w * h / 1_000_000) if w and h else 4.0  # unknown size: price it as a 2048x2048 source
        return float(max(1, round((4.7 + 0.6 * mp) * 10 / 8)))
    if t == "imageUpscaler":
        w, h = sizes.get(str(inp.get("image")), (None, None))
        mp = (w * h / 1_000_000) if w and h else 2.0
        return max(1, math.ceil(mp)) * (2 ** max(1, min(3, int(inp.get("numberOfRepeats") or 1)))) + 0.25
    return None


def price_body(body: Dict[str, Any], sizes: Optional[Dict[str, Tuple[int, int]]] = None) -> Optional[float]:
    """Total documented price of a workflow body (rounded up), or None if any step's price isn't documented."""
    total = 0.0
    for st in (body or {}).get("steps") or []:
        p = price_step(st, sizes)
        if p is None:
            return None
        total += p
    return float(math.ceil(total))


def mask_key(key: Optional[str]) -> str:
    return f"••••{key[-4:]}" if key and len(key) >= 4 else "••••"
