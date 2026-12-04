# Session B: `civitai_key` and `library.index` (landed)

Tests: `tests/test_key_store.py` (45), `tests/test_library_scan.py` (22). Full suite green.

## api/civitai_key.py (contract signatures, plus helpers)

```python
from ..api import civitai_key as K   # adjust dots to your module depth
K.get_civitai_key(request)          # stored key for the request's ComfyUI user, else env CIVITAI_API_KEY, else None
K.auth_headers(key)                 # {"Authorization": "Bearer …"} or {}
K.is_loopback(request)              # False when X-Forwarded-For/Forwarded/X-Real-IP is present (proxied)
K.check_spend(request, est_buzz, confirm=False)   # raises K.SpendRefused
K.record_spend(request, buzz)       # call once a run is submitted (with its cost)
K.require_writes_allowed(request)   # posting: raises SpendRefused("no_key" | "remote_client")
```

- `SpendRefused.reason` ∈ `no_key | remote_client | daily_cap | over_threshold`; `.needs_confirm` only for
  over_threshold; `.message` names the fix. **`e.to_dict()`** gives the 409 body the contract wants:
  `{"error", "code", "needs_confirm", "message", ...details}`.
- Order of checks: no key → remote client → daily cap (counts `record_spend`, local day) → ask-first threshold.
  `confirm_over` / `daily_cap` may be `None` (= no limit).
- **Learn capabilities from real calls:** `K.note_response(request, cap, status_code, response_text)`.
  A 403 whose body says "scope" marks it `denied`; a 2xx marks it `allowed`. `cap` ∈
  `profile | download | bookmarks | vault | generate | post | buzz`. `K.scope_fix(cap)` gives the user-facing fix.
  - D: call it with `"post"` after MCP posting, `"generate"` after orchestration calls.
  - A: call it with `"download"` when a download 403 says "required scope".
- `K.capability(request, cap)` → cached `"allowed" | "denied" | "unknown"` (no network).
- Finding: `GET /api/v1/me` returns **`tokenScope`** (bitmask) and **`buzzLimit`** for API keys. Capabilities come
  from the bits (UserRead 1, ModelsRead 4, MediaWrite 64, AIServicesWrite 32768, BuzzRead 65536,
  CollectionsRead 131072, VaultRead 8388608), confirmed by the favorites probe and a free whatif.
  `/me` also returns the account's **email**: never forward `/me` raw.

## library/index.py (contract lookups, plus `add_file`)

```python
from ..library import index as LI
LI.lookup_hashes(sha256s)        # {sha256_lower: {"path","folder","filename","size"}}  (input case doesn't matter)
LI.lookup_versions(version_ids)  # {int vid: {"path","folder","filename","size","sha256"}}
LI.find_by_filename(folder, filename)  # case-insensitive, any subfolder; cache first, then disk
LI.add_file(path, folder, sha256=None, version_id=None)  # A: call when a download finishes (verified sha + vid)
LI.has_scanned()
```

- Cheap (in-memory maps rebuilt when the cache changes); fine to call per request.
- Before the first scan: `lookup_versions` / `lookup_hashes` read Civicomfy's `.cminfo.json` sidecars, so files
  downloaded by Civicomfy count as installed even with no scan yet. `lookup_versions` always falls back to sidecars
  for misses, so a just-finished download shows up.
- A file that Civitai has in several versions (re-uploads) is identified as the best match (its own filename,
  primary file, original upload), and the other versions whose primary file is the same bytes also count as
  installed.

## Routes (B)
`auth/status|key|migrate`, `settings/spending`, `account/buzz`, `account/summary`, `library/scan|status|files|lookup|bookmarks`,
`vault/items|download|check|toggle`. Key and spending-limit changes are refused (403 `code: "remote_client"`)
from other computers unless remote spending is on; `auth/migrate` from another computer only fills an empty store.
Bookmarks return A's Discover item shape (+ `file: {id, name, sha256}`), `installed` filled from the library.
Websocket `civicomfy.library`: `{"state","phase","done","total","bytes_done","bytes_total","current","error"}`.
