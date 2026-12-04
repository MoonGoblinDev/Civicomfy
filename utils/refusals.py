"""Civitai and download refusals mapped to one code, a message that says what happened, and the fix.

Every refusal in the platform map's §2 table has its own code, plus the region block, Hugging Face gating and the
local failures (hash mismatch, disk full). The UI shows ``message``, offers ``action``, and for ``rate_limited``
waits until ``retry_after`` seconds before retrying.

    classify(status, body, host="civitai") -> Refusal(code, message, fix, action, retry_after, deadline)
"""
import datetime
import re
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, Optional

# Codes (stable; the frontend switches on them).
SIGN_IN = "sign_in"                    # 401: login required, no key / bad key
GENERATION_ONLY = "generation_only"    # 401 "disabled downloads" / usageControl != Download
EARLY_ACCESS = "early_access"          # 403 {"error": "Early Access", deadline}
PAID = "paid"                          # 403 "You do not have access to download this file" (Paid access)
SCOPE = "scope"                        # 403 "API key does not have the required scope"
SCAN_FAILED = "scan_failed"            # 403 security scan
UNAVAILABLE = "unavailable"            # 404: removed, private, POI, wrong id
ARCHIVED = "archived"                  # 410
RATE_LIMITED = "rate_limited"          # 429 "unusual amount of downloading" (Retry-After)
REGION_BLOCKED = "region_blocked"      # 451 / "not available in your region"
LINK_EXPIRED = "link_expired"          # storage 403/400: signed URL expired
HF_GATED = "hf_gated"                  # Hugging Face gated repo, terms not accepted
HF_AUTH = "hf_auth"                    # Hugging Face token missing / invalid
HASH_MISMATCH = "hash_mismatch"        # SHA256 differs: file discarded
SIZE_MISMATCH = "size_mismatch"
DISK_FULL = "disk_full"
NETWORK = "network"                    # could not reach the server
SERVER_ERROR = "server_error"          # 5xx
INTERRUPTED = "interrupted"            # ComfyUI stopped during the download
CANCELLED = "cancelled"
UNKNOWN = "unknown"


@dataclass
class Refusal:
    code: str
    message: str
    fix: Optional[str] = None
    # {"kind": "open_civitai" | "accounts" | "settings" | "retry" | "retry_at" | "open_hf", "label": str, "url"?: str}
    action: Optional[Dict[str, Any]] = None
    retry_after: Optional[int] = None
    deadline: Optional[str] = None
    status: Optional[int] = None
    details: Optional[str] = field(default=None)

    def to_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


_DEADLINE_RE = re.compile(r"deadline:\s*([0-9T:\-\.Z+ ]{8,40})", re.I)


def _deadline(body: str) -> Optional[str]:
    m = _DEADLINE_RE.search(body or "")
    return m.group(1).strip() if m else None


def _deadline_text(deadline: Optional[str]) -> str:
    if not deadline:
        return ""
    try:
        d = datetime.datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        return d.strftime("%b %-d, %Y") if hasattr(d, "strftime") else deadline
    except (ValueError, TypeError):
        return deadline


def _open_civitai(url: Optional[str], label: str = "Open on Civitai") -> Dict[str, Any]:
    action: Dict[str, Any] = {"kind": "open_civitai", "label": label}
    if url:
        action["url"] = url
    return action


def classify(status: Optional[int], body: str = "", *, host: str = "civitai", page_url: Optional[str] = None,
             retry_after: Optional[float] = None, has_key: Optional[bool] = None) -> Refusal:
    """Map an HTTP refusal (or a downloader error message with status None) to a Refusal.

    host: "civitai" | "hf" | "storage" (a signed CDN URL). page_url: the model page for "Open on Civitai".
    """
    text = (body or "").strip()
    low = text.lower()
    ra = int(retry_after) if isinstance(retry_after, (int, float)) and retry_after > 0 else None

    # --- local / transport failures carried as messages ---
    if status is None:
        if "sha256 mismatch" in low:
            return Refusal(HASH_MISMATCH, "Hash mismatch: the file didn't match Civitai's SHA256 and was discarded.",
                           "Retry; if it fails again the file on the server may be damaged.",
                           {"kind": "retry", "label": "Retry"}, details=text)
        if "size mismatch" in low or "more data than expected" in low:
            return Refusal(SIZE_MISMATCH, "The file arrived with the wrong size and was discarded.", "Retry.",
                           {"kind": "retry", "label": "Retry"}, details=text)
        if "no space left" in low or "errno 28" in low or "disk full" in low:
            return Refusal(DISK_FULL, "The models drive is full.", "Free some space, then retry.",
                           {"kind": "retry", "label": "Retry"}, details=text)
        if "interrupted" in low:
            return Refusal(INTERRUPTED, "Interrupted: ComfyUI stopped during the download.", "Retry to start again.",
                           {"kind": "retry", "label": "Retry"}, details=text)
        if "cancel" in low:
            return Refusal(CANCELLED, "Cancelled.", None, {"kind": "retry", "label": "Retry"})
        if "network error" in low or "could not reach" in low or "connection" in low or "timed out" in low:
            return Refusal(NETWORK, "Couldn't reach the server.", "Check your connection and retry.",
                           {"kind": "retry", "label": "Retry"}, details=text)
        m = re.search(r"\((\d{3})\)", text)
        if m:
            return classify(int(m.group(1)), text, host=host, page_url=page_url, retry_after=retry_after,
                            has_key=has_key)
        return Refusal(UNKNOWN, text or "The download failed.", "Retry.", {"kind": "retry", "label": "Retry"})

    # --- Hugging Face ---
    if host == "hf":
        if status in (401,) or ("token" in low and status == 403 and "gated" not in low):
            return Refusal(HF_AUTH, "Hugging Face needs a valid access token for this file.",
                           "Add a read token under Settings › Hugging Face.", {"kind": "settings", "label": "Open Settings"},
                           status=status, details=text)
        if status == 403 or "gated" in low or "accept" in low:
            return Refusal(HF_GATED, "This Hugging Face repo is gated: accept its terms on huggingface.co first.",
                           "Open the repo, accept the terms with the same account as your token, then retry.",
                           {"kind": "open_hf", "label": "Open on Hugging Face", **({"url": page_url} if page_url else {})},
                           status=status, details=text)
        if status == 404:
            return Refusal(UNAVAILABLE, "No longer available on Hugging Face (moved, renamed or private).", None,
                           None, status=status, details=text)
        if status == 429:
            return Refusal(RATE_LIMITED, "Hugging Face is rate limiting downloads.",
                           "Civicomfy retries automatically." if ra else "Retry in a few minutes.",
                           {"kind": "retry_at" if ra else "retry", "label": "Retry"}, retry_after=ra, status=status)
        if status >= 500:
            return Refusal(SERVER_ERROR, f"Hugging Face had a server error ({status}).", "Retry later.",
                           {"kind": "retry", "label": "Retry"}, status=status)

    # --- signed storage URL (Cloudflare R2 etc.) ---
    if host == "storage" and status in (400, 403):
        return Refusal(LINK_EXPIRED, "The download link expired.", "Retry: Civicomfy asks Civitai for a fresh link.",
                       {"kind": "retry", "label": "Retry"}, status=status, details=text)

    # --- region block (GB, AU…): may come as 451 or as a 403 with a region message ---
    if status == 451 or "region" in low or "country" in low or "not available in your" in low:
        return Refusal(REGION_BLOCKED, "Civitai isn't available in your region.",
                       "Civitai blocks downloads from some countries; Civicomfy can't work around that.",
                       None, status=status, details=text)

    if status == 401:
        if "disabled download" in low or "disabled the download" in low or "generation" in low:
            return Refusal(GENERATION_ONLY, "Generation only: the creator allows this model only on Civitai's generator.",
                           "It can't be downloaded. Use Create on Civitai instead.", _open_civitai(page_url),
                           status=status, details=text)
        if has_key:
            return Refusal(SIGN_IN, "Civitai didn't accept your API key.",
                           "Replace the key under Accounts (it may have been deleted on Civitai).",
                           {"kind": "accounts", "label": "Open Accounts"}, status=status, details=text)
        return Refusal(SIGN_IN, "Sign in needed: Civitai only lets signed-in users download this file.",
                       "Add your Civitai API key under Accounts.", {"kind": "accounts", "label": "Add API key"},
                       status=status, details=text)

    if status == 403:
        if "scope" in low:
            return Refusal(SCOPE, "Your API key can't download models (it lacks Models: Read).",
                           "Create a key with Models: Read on Civitai and replace it under Accounts.",
                           {"kind": "accounts", "label": "Open Accounts"}, status=status, details=text)
        if "early access" in low or "early-access" in low or "earlyaccess" in low:
            deadline = _deadline(text)
            when = _deadline_text(deadline)
            msg = f"Needs early access until {when}." if when else "Needs early access."
            return Refusal(EARLY_ACCESS, msg, "Buy early access on Civitai, or wait until it's free.",
                           _open_civitai(page_url), deadline=deadline, status=status, details=text)
        if "scan" in low or "virus" in low or "malware" in low or "unsafe" in low:
            return Refusal(SCAN_FAILED, "Blocked: the file failed Civitai's security scan.",
                           "Don't download it; pick another version.", _open_civitai(page_url), status=status,
                           details=text)
        if "do not have access" in low or "no access" in low or "no-access" in low or "purchase" in low \
                or "paid" in low or "buy" in low:
            return Refusal(PAID, "Paid access: this model is sold on Civitai.",
                           "Buy it on Civitai with the account of your API key, then retry.",
                           _open_civitai(page_url, "Buy on Civitai"), status=status, details=text)
        return Refusal(PAID if has_key else SIGN_IN,
                       "Civitai refused this download." if has_key else "Sign in needed for this download.",
                       "Open it on Civitai to see why." if has_key else "Add your Civitai API key under Accounts.",
                       _open_civitai(page_url) if has_key else {"kind": "accounts", "label": "Add API key"},
                       status=status, details=text)

    if status == 404:
        return Refusal(UNAVAILABLE, "No longer available on Civitai.",
                       "It was removed, made private, or taken down (real-person models are hidden for everyone).",
                       None, status=status, details=text)
    if status == 410:
        return Refusal(ARCHIVED, "Archived: the creator archived this model, so its files can't be downloaded.",
                       None, _open_civitai(page_url), status=status, details=text)
    if status == 429:
        if ra:
            mins = max(1, round(ra / 60))
            msg = f"Civitai's download limit: retrying in {mins} min." if ra >= 90 else \
                f"Civitai's download limit: retrying in {ra} s."
        else:
            msg = "Civitai's download limit was reached."
        return Refusal(RATE_LIMITED, msg, "Civicomfy retries automatically when Civitai allows it." if ra
                       else "Wait a while, then retry.", {"kind": "retry_at" if ra else "retry", "label": "Retry"},
                       retry_after=ra, status=status, details=text)
    if status in (408,) or status >= 500:
        return Refusal(SERVER_ERROR, f"Civitai had a server error ({status}).", "Retry in a few minutes.",
                       {"kind": "retry", "label": "Retry"}, status=status, details=text)
    if status == 400:
        return Refusal(UNKNOWN, "Civitai rejected the request.", "Retry, or open the model on Civitai.",
                       {"kind": "retry", "label": "Retry"}, status=status, details=text)
    return Refusal(UNKNOWN, f"Civitai error {status}.", "Retry.", {"kind": "retry", "label": "Retry"},
                   status=status, details=text)


def from_mini(mini: Dict[str, Any], *, has_key: bool, page_url: Optional[str] = None,
              usage_control: Optional[str] = None) -> Optional[Refusal]:
    """First step of the precheck, from GET /model-versions/mini/{id} (no download is started).

    Returns a Refusal when the answer is already certain, else None. When ``mini["checkPermission"]`` is true
    (early access or paid), only the download route itself can tell whether this key has bought access: the caller
    then asks it without following the redirect (see needs_access_probe).
    """
    if not isinstance(mini, dict):
        return None
    usage = str(usage_control or mini.get("usageControl") or "Download")
    if usage != "Download":
        return classify(401, "disabled downloads", page_url=page_url, has_key=has_key)
    if mini.get("requireAuth") and not has_key:
        return classify(401, "requires you to be logged in", page_url=page_url, has_key=False)
    if mini.get("checkPermission") and not has_key:
        ea = mini.get("earlyAccessEndsAt")
        if ea and _is_future(ea):
            return classify(403, f"Early Access deadline: {ea}", page_url=page_url, has_key=False)
        return classify(401, "requires you to be logged in", page_url=page_url, has_key=False)
    return None


def needs_access_probe(mini: Dict[str, Any]) -> bool:
    return isinstance(mini, dict) and bool(mini.get("checkPermission"))


def paid_flags(paid_access: Any) -> Dict[str, Any]:
    """REST version.paidAccess -> {"paid": bool, "early_access": {"ends_at"} | None}.
    {permanent: true} is Paid access (PAY); {permanent: false, endsAt} is early access until endsAt."""
    if not isinstance(paid_access, dict):
        return {"paid": False, "early_access": None}
    if paid_access.get("permanent"):
        return {"paid": True, "early_access": None}
    ends = paid_access.get("endsAt")
    if ends and _is_future(ends):
        return {"paid": False, "early_access": {"ends_at": ends}}
    return {"paid": False, "early_access": None}


def _is_future(value: Any) -> bool:
    try:
        if isinstance(value, (int, float)):
            ts = value / 1000 if value > 1e12 else value
            return ts > datetime.datetime.now(datetime.timezone.utc).timestamp()
        d = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=datetime.timezone.utc)
        return d > datetime.datetime.now(datetime.timezone.utc)
    except (ValueError, TypeError):
        return False


def is_future(value: Any) -> bool:
    return _is_future(value)
