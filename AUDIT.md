# Civicomfy audit and release checklist

## 2.0 status (2026-12-08)

2.0.0 is released: `main`, tag `v2.0.0`, published to the Comfy Registry. The beta was `2.0.0-beta.1` on the
`civicomfy-2.0` branch. The
[build plan](docs/2.0-build-plan.md) records the milestones and live Civitai probes;
the [contracts](docs/2.0-contracts.md) and [development notes](docs/2.0-dev-notes/) cover the implementation.

### Closed from the 1.x audit

- [x] **Search and Civitai compatibility (P0, P3):** search uses Civitai's site proxy, handles array-valued
  ratings and rate limits, and supports signed-in search. Model types and base models use the live enums
  with fallbacks. Civitai site links and download refusals are handled by the current adapters.
- [x] **Download and credential safeguards (P1):** download destinations are restricted to allowed model
  folders and file types. Credentials are kept server-side and out of download history. ComfyUI routes
  still lack built-in authentication; spending, posting and account changes are local-only by default.
- [x] **Downloader overhaul (P2):** partial downloads use temporary files; completed files are checked
  against SHA256 when a hash is available. Cancel, pause, resume, retry and rate-limit handling are covered
  by downloader tests.
- [x] **ComfyUI integration and release metadata (P4, P6):** the extension uses the native action bar and
  follows the frontend palette. The README documents setup, 1.x key migration and network access, with
  updated screenshots. Package metadata declares Python 3.10+ and `requests`.
- [x] **Automated coverage (P5):** 535 tests passed with the local ComfyUI virtualenv and `COMFYUI_PATH`
  set, including the ComfyUI-dependent tests. The browser smoke test is in [tools/e2e](tools/e2e/README.md).

### Browser verification (2026-12-06)

- [x] The 2.0 browser smoke test passed on ComfyUI frontend 1.59.15 and 1.62.0 from isolated
  copies of the staged source. On 1.62.0, `badhandv4.pt` also appeared in Library immediately
  after it completed in Downloads.
- [x] Civicomfy opened on frontend 1.49.6 and used the legacy foreground and background colours
  in both Dark and Light. This was a palette check only; ComfyUI 0.47.2 warns that its minimum
  supported frontend is 1.59.15.

### Registry review findings (2026-12-08)

The registry flagged 1.1.0 by hand ("arbitrary file write", "arbitrary-file-read", then "arbitrary-file-launch,
path-traversal"), and 1.3.0 pending review. The reasons are only visible through
`https://api.comfy.org/nodes/civicomfy/versions?include_status_reason=true`. Addressed in 2.0.1:

- [x] Download folders can no longer be set over HTTP (`POST /civitai/create_root` and `POST /civitai/global_root`
  are gone). They come from `extra_model_paths.yaml` and `CIVICOMFY_MODELS_DIR`, set on the server; the latter is
  registered with ComfyUI at startup. A folder saved by an earlier version keeps working and can only be cleared.
- [x] "Choose folder…" takes no path either: on ComfyUI's own computer it opens the system's folder dialog
  (`osascript`, PowerShell, zenity/kdialog), and appends what a person picks to ComfyUI's `extra_model_paths.yaml`.
- [x] "Show in folder" only answers requests from ComfyUI's own computer (loopback, no proxy headers, not a cloud
  machine), and reveals the file (`open -R`, `explorer /select,`) instead of opening its folder, which on macOS could
  launch an app bundle.
- [x] Output files are resolved with `realpath` before the containment check, so a symlink can't lead outside.

### Remaining release checks

- [ ] Verify download destinations, Library scanning, and workflow save/open on Windows. Path tests run
  on macOS, including cases for Windows-style filenames; a native Windows run is still unrecorded.
- [x] Review beta feedback before merging 2.0 into `main` and publishing the stable release to the
  ComfyUI registry. No issues were reported against the beta.
- [x] Cloud: a real RunPod Pod (official ComfyUI template) ran the 1.x → 2.0 upgrade, data on the volume, keys and
  limits from a remote browser, and MCP through the template's password proxy.

### Follow-up verification and cleanup

- [ ] Verify the Accounts experience with a real limited-scope Civitai key and test a download with a
  Vault-enabled account. The dev key had full access and the account wasn't a Vault member.
- [ ] Verify that a published Civitai post exposes the ComfyUI prompt and workflow, with approval to
  publish. The live draft test confirmed that the stored original retained both metadata chunks.
- [ ] Run Flux, Z-Image, Qwen Image and Wan 2.2 locally when the weights and disk space are available.
  Their workflow graphs were validated without the weights; SD 1.5 and Canny ControlNet were run live.
- [ ] Add Light-palette screenshots for Discover and Library to complement the existing Create screenshot.
- [ ] Check whether the 2.0 folder handling supersedes [PR #14](https://github.com/MoonGoblinDev/Civicomfy/pull/14).
- [ ] Confirm whether to remove the 2.13 GB DreamShaper 8 checkpoint from the isolated development install.

## 1.x audit history (2026-12-04)

## Round 3: workflow support (2026-12-04)

Added:
- **`POST /civicomfy/workflow/inspect`** reads workflows from Civitai versions, Hugging Face files, or the graph on
  the canvas (UI and API format, subgraphs, group nodes).
  - `.zip` packs are unpacked safely: `.json` members only, size and count caps, no path tricks.
  - It finds every model the workflow loads, using node `properties.models`, the loader widgets (folder taken from
    ComfyUI's real node definitions, with a static table as fallback) and any other model-file widget value.
  - It reports what's installed, sources for what's missing (catalog first, then links in the workflow), the
    families' companions, and missing custom nodes with their packs.
- **`POST /civicomfy/workflow/save`** saves into the requesting user's workflows folder through ComfyUI's user
  manager (multi-user aware). **`POST /civicomfy/workflow/content`** returns a workflow for "Open on canvas".
- **UI:**
  - Workflows in search;
  - a workflow panel with "Save workflow & download N models" and "Open on canvas" (opens the saved file's tab and
    refreshes the Workflows sidebar);
  - "Find missing models for this workflow" for the canvas.
- A Civitai link inside a workflow is only downloadable when the exact file is known. Otherwise it becomes a "pick
  the file on Civitai" link, so a wrong file is never fetched.

Verified:
- All 732 ComfyUI templates: every `properties.models` entry found in its stated folder, no loader value left unplaced.
- In ComfyUI 0.47 / frontend 1.59:
  - a Civitai workflow pack (5 workflows, 19 models, 47 missing node types with packs) saved into the sidebar and
    opened as the saved file's tab;
  - the Wan 2.2 I2V template on the canvas: all 6 models found with folders and sources, including the subgraph.

## Round 2: Hugging Face + companion models (2026-12-04)

Added:
- **Hugging Face**: search, repo/folder/file links, a file browser with a suggested folder per file, an HF token
  (setting, `HF_TOKEN`, `HUGGING_FACE_HUB_TOKEN`, or the `huggingface-cli login` token file), clear messages for
  gated repos, and follow-through on renamed repos. The token only goes to huggingface.co.
- **Companion catalog** (`companions/`, built by `tools/build_catalog.py`): covers all 123 Civitai base models
  (family / self-contained / API-only / unsupported), all 101 ComfyUI template families with local weights, and
  all 380 template model files. 128 families and 189 components. Hugging Face variants carry a verified size and
  SHA256, and Civitai mirror versions are offered as alternatives.
- **`POST /civicomfy/companions`** returns, for a Civitai version or for Hugging Face files:
  - the version's own files with target folders;
  - the files the family needs, with whether each is installed;
  - the Wan 2.2 high/low pair;
  - whether the main file is a full checkpoint or a bare diffusion model (from the safetensors header);
  - warnings (GGUF, no files, early access).
- **`POST /civicomfy/download_files`**: one request queues many files from Civitai, Hugging Face or the catalog,
  each into its own validated folder. Raw URLs are refused.

Verified in a real ComfyUI 0.47 run:
- HF search and repo browsing (old repo names are followed);
- the gated-repo message;
- companions for Z-Image Turbo, Krea 2, the Wan 2.2 pair, LTX 2.5 and the GGUF warnings;
- a real HF download (SHA256 checked);
- a catalog companion queued from HF and cancelled cleanly;
- the HF token kept out of history and logs;
- the official Hugging Face logo in the UI.

Round 2 follow-ups:
- [x] Gated catalog files (Flux.3 Klein prompt upsampler; LTX-2.5 Gemma encoder, VAEs and upscaler) now carry
      verified SHA256 hashes, read with a token whose account accepted the licenses. Downloading them still needs
      an HF token with the license accepted; `tools/build_catalog.py` reads `HF_TOKEN` for this (sent to
      huggingface.co only).
- [x] Signed-in checks with a real Civitai key:
  - search returns mature models when signed in (anonymous search only gets SFW thumbnails), and "Hide explicit"
    still filters them;
  - login-only downloads work with a `ModelsRead` key.
  Neither key appeared in the history file, the logs or the catalog.
- [x] `flux2-vae.safetensors` exists in two slightly different builds. Either one counts as installed (by design).
- [x] Judgement calls in the catalog, checked against live Civitai uploads and the ComfyUI templates:
  - "Qwen 2" maps to Qwen Image 2.1: every upload under it is a Qwen Image 2.1 asset.
  - "Flux.3" maps to Flux.3 Klein. Community uploads under it are LoRAs and workflows that load the Klein weights,
    and the official "Flux 3" entry has no files.
  - "Qwen 3" is API-only: it holds only the Qwen Image API model plus workflows and tools.
  - FIBO 2: Qwen3-VL 4B is its text encoder. Qwen3-VL 8B is optional, because the `*_pe` templates load it only
    for the prompt enhancer.
- [x] Catalog freshness: `.github/workflows/catalog-refresh.yml` rebuilds the catalog monthly. It opens a PR
      (summarised by `tools/catalog_diff.py`) when something changed, or an issue when new models need mapping.
      Tokenless rebuilds keep previously verified hashes.

## Status after the overhaul (2026-12-04)

The 1.x overhaul was verified end to end in a real ComfyUI 0.47 / frontend 1.62 run (isolated base dir):
- live search on civitai.red
- details preview
- a single-connection download and a 4-connection 36 MB download, both SHA256-verified
- path-attack rejections
- the API key not persisted
- the action-bar button, the Extensions menu entry and the native settings panel

Decisions made along the way:
- **Default site is civitai.red.** civitai.com is selectable; both behave the same for the API, search and downloads.
- **"Hide mature" became "Hide explicit"** (`NOT nsfwLevel IN [8,16,32]`). A hit's `nsfwLevel` is the set of
  ratings across the model's whole gallery, so also excluding R would hide most popular general models.
  R thumbnails are still blurred.
- **Connections default is 4.** Old saved settings with 1 (forced by the old UI) are not carried over.

1.x follow-ups:
- [x] Signed-in search returns mature models; checked with a real key (see round 2).
- [x] Replaced the 2025 README screenshots for 2.0.
- [x] `tests/` is tracked now. The catalog tests run with plain Python; the path-safety tests run when
      `COMFYUI_PATH` points at a ComfyUI checkout and are skipped otherwise.
- [x] With `--listen`, every ComfyUI route (Civicomfy's included) is unauthenticated on the network. That is
      inherent to ComfyUI; the routes are now restricted to model folders, and the README has a security note.

Sources: a full read of the code, live checks against Civitai's endpoints (2026-12-04), Civitai's and ComfyUI's
GitHub source and docs, and a local ComfyUI install. The items marked **verified** were checked by hand against the code or a live
endpoint.

<details>
<summary>Original P0–P6 findings and proposed fixes (before the 1.x overhaul)</summary>

These are the original findings, with their original checkbox states and source paths. For the active
checklist, see [2.0 status](#20-status-2026-12-05).

## P0 — Broken at the time of the audit

- [ ] **Search is dead.** `search.civitai.com/multi-search` with the hardcoded token returns **403 invalid_api_key**
      (**verified**). On 2026-10-20 Civitai moved to 1-hour per-user search tokens. Move search to
      `POST https://civitai.com/api/search/multi-search`: same Meili body, no auth needed, `models_v9` is still the index
      (**verified**). Handle 429 + `Retry-After`. Delete the token. — [api/civitai.py:331](api/civitai.py:331)
- [ ] **Search hits changed shape.** `hit.nsfwLevel` is now an **array** (`[1,2]`), so `Number()` gives NaN and blurring
      breaks (**verified**). Use `images[0].nsfwLevel`, or the max of the array. — [searchRenderer.js:37](web/js/ui/searchRenderer.js:37)
- [ ] **`UNET` type is rejected** by the REST API (400). The correct name is `UNet` (**verified**). — [config.py:179](config.py:179)
- [ ] **Anonymous search appears to return SFW only now.** Check whether sending the user's API key to the proxy lifts
      that. If it doesn't, the "hide mature" setting needs rethinking.

## P1 — Security

- [ ] **Unsafe HTML from Civitai goes straight into the page (XSS)** (**verified**). Model and version descriptions are inserted
      as raw HTML. Model name, creator, tags, version names, filenames and error text are put in `innerHTML` unescaped.
      This runs on the ComfyUI page, where a script can call every Civicomfy/ComfyUI route, including install-node
      routes. Fix: escape all text and sanitize the description HTML (DOMPurify, or sanitize server-side).
      — [previewRenderer.js](web/js/ui/previewRenderer.js), [searchRenderer.js](web/js/ui/searchRenderer.js),
      [statusRenderer.js](web/js/ui/statusRenderer.js)
- [ ] **Arbitrary file write through `model_type`** (**verified**). It is used as-is as a folder key or literal folder name
      (`custom_nodes`, `../../x`, absolute paths). Combined with `custom_filename="x.py"` and `force_redownload`, this
      writes into `custom_nodes`, or overwrites any file. Fix: allowlist model types and roots, check that `realpath`
      stays inside the root, and allowlist model extensions.
      — [DownloadModel.py:32](server/routes/DownloadModel.py:32), [helpers.py:53](utils/helpers.py:53)
- [ ] **Routes that take any path:** `create_root`, `global_root`, `model_dirs?root=`, and `create_dir` with `root`. Each one
      lets the caller create or list folders anywhere. Restrict them to configured roots.
      — [GetModelDirs.py:169-327](server/routes/GetModelDirs.py:169)
- [ ] **API key leaks:**
  - [ ] It is written to `download_history.json` in plain text. — [manager.py:282](downloader/manager.py:282)
  - [ ] Retry runs `print(retry_info)`, which prints the key to logs (exposed via `/internal/logs`) (**verified**).
        — [manager.py:696](downloader/manager.py:696)
  - [ ] It is re-sent as `Authorization: Bearer` to the R2 storage host after the redirect. Send it only to civitai.com.
        — [chunk_downloader.py:67-200](downloader/chunk_downloader.py:67)
  - [ ] It is sent to the image CDN when fetching previews. — [manager.py:574](downloader/manager.py:574)
  - [ ] The frontend stores it in a **cookie**, so it rides along on every request to ComfyUI. Move it to ComfyUI's
        settings store, or keep it server-side only.
- [ ] Clamp `num_connections` (it is unbounded and spawns that many threads). Sanitize `base_models` before putting them in the
      Meili filter string.

## P2 — Downloader correctness (the "flaky download" bugs)

- [ ] **Deadlock:** the code calls `_update_download_status` while already holding the non-reentrant lock. Cancelling
      during "starting" can hang all of ComfyUI (**verified**). — [manager.py:616](downloader/manager.py:616)
- [ ] **Cancel doesn't stop segment threads** (the loop is missing a `break`/`return`) (**verified**).
      — [chunk_downloader.py:206](downloader/chunk_downloader.py:206)
- [ ] Every segment retry fails, because bytes from the failed attempt are counted twice, which gives "size mismatch".
- [ ] Real failures (401 and network errors) show up as "cancelled by user", because `cancel()` overwrites the error.
- [ ] Sync `requests` calls inside async routes block the event loop (download, details and search routes, and status
      under the lock). Wrap them in `asyncio.to_thread`, or use aiohttp.
- [ ] **No integrity check:** the SHA256 from Civitai is never compared, size mismatches are let through, segments don't
      check for a 206 response, and byte ranges come from `sizeKB` instead of Content-Length. Hash the file while
      writing it.
- [ ] Write to `name.part` and `os.replace` on success. Today a failed download can delete a file that was already
      there, and two queued downloads to the same path collide.
- [ ] Use `GET Range: bytes=0-0` instead of HEAD on presigned URLs. This is probably why multi-connection was flagged as "still
      not working".
- [ ] Handle errors by status code: 401/403/404/410 fail fast with a clear message, 429 honors `Retry-After`, and 5xx
      backs off.
- [ ] `retry_download` can return `None`, which raises AttributeError and gives a 500. `CancelDownload` with no ID
      gives a 500. There are also NameError risks inside `except` blocks.
- [ ] "Open folder" refuses normal model folders, because `get_directory_by_type` only knows input/output/temp.
- [ ] History stores the full `model_info` for every entry and runs `json.dump` while holding the lock. Store a slim
      record instead.

## P3 — Catch up with Civitai

- [ ] Load model types and base models from **`GET /api/v1/enums`** at runtime (with a cached fallback) instead of the
      hardcoded lists (**verified live**). It currently lists 123 base models: Flux.2, Flux.3, Qwen, Chroma, HiDream,
      Wan 2.2/2.5/2.7/3.0, LTXV2, ZImage, Pony V7, Krea and others. SD3/3.5, SVD and similar are now hidden.
      — [config.py:183](config.py:183)
- [ ] New model types to map to folders: TextEncoder, CLIPVision, CLIP, Detection, VisionLanguage, LLM,
      ComfyWorkflows, DoRA.
- [ ] Clear messages for the new download errors:
  - 401: login required, or downloads disabled by the creator
  - 403: Early Access (show the deadline), paid access, failed scan, or **API key missing the `ModelsRead` scope**
  - 410: archived
  - 429: rate limited
- [ ] Accept **civitai.red** URLs (in April 2026 Civitai split into .com for SFW and .red for mature).
      — [helpers.py:184](utils/helpers.py:184)
- [ ] Show model state from the search hits: `earlyAccessDeadline`, `hasActivePaidAccess`, archived/no files.
- [ ] File formats: handle GGUF / Diffusers / ONNX in file selection and the default extension.
- [ ] REST search pitfalls, if it's ever used: `query`+`page` returns 400 (use the cursor), and page×limit over 1000
      returns 429.
- [ ] Optional: use the download-by-hash routes (`/api/download/sha256/{hash}`) to detect models already downloaded.

## P4 — Catch up with ComfyUI (frontend v1.62 / core 0.47)

- [ ] Replace the DOM-injected button (`.comfyui-button-group` plus polling) with supported APIs:
      `commands` + `menuCommands`, `actionBarButtons`, or `registerSidebarTab`.
      — [civitaiDownloader.js:13](web/js/civitaiDownloader.js:13)
- [ ] Settings: move from the cookie to `settings: [...]` + `app.extensionManager.setting`.
- [ ] Toasts and confirms: use `app.extensionManager.toast` / `.dialog` instead of the custom toast and modal.
- [ ] Stop loading Font Awesome 5 from cdnjs. Use inline SVG or bundle the icons (they don't load offline).
- [ ] CSS: drop any PrimeVue `--p-*` variables (PrimeVue was removed) and use `--primary`/`--foreground`/`--background`/
      `--border`.
- [ ] Model folder mapping: `diffusion_models` (not `diffusers`, which is for multi-file diffusers repos),
      `text_encoders`, `clip_vision`, `model_patches`, `latent_upscale_models`, `audio_encoders`, `detection`,
      and so on. Build it from `folder_paths.folder_names_and_paths` instead of a fixed table. — [config.py:145](config.py:145)
- [ ] Stop creating `poses`/`wildcards`/`other` folders inside `models/` at startup. — [__init__.py:91](__init__.py:91)
- [ ] Consider calling routes under `/api/civitai/...` (both prefixes are still served).

## P5 — Code quality / cleanup

- [ ] Version and file resolution is duplicated: [DownloadModel.py:51-214](server/routes/DownloadModel.py:51) vs
      [server/utils.py:42](server/utils.py:42). The details route ignores `file_id`.
- [ ] Four copy-pasted HTTPError handlers, and `await http_err.text()` is wrong (`.text` is a property in aiohttp 3).
- [ ] Inconsistent response shapes (`status` / `success` / `error`). Pick one.
- [ ] `print` everywhere: switch to `logging` and cut the startup banner noise. Remove leftover
      `console.log('Model type for badge')`.
- [ ] Dead code: `missing_keys`, `other_models`, unused `CSS_PATH`, the period selector (Meili search ignores it),
      `search_models` (REST, unused).
- [ ] Preview is always saved as `.jpeg` whatever its real format, and fetched at width 256.
- [ ] Add `custom_roots.json`, `root_settings.json` and `download_history.json` to `.gitignore`.
- [ ] Three near-identical NSFW blur handlers in [eventListeners.js:100-185](web/js/ui/handlers/eventListeners.js:100).
- [ ] No tests at all. Add at least unit tests for `parse_civitai_input`, `select_primary_file`, path containment and
      `sanitize_filename`.

## P6 — Packaging / docs

- [ ] `pyproject.toml`: add `requires-python = ">=3.10"`, a `dependencies` list (`requests`) and `classifiers`, and
      optionally a `comfyui-frontend-package` constraint. Fix `Icon = ""` (set a URL or remove it).
- [ ] Registry scanner: no eval or runtime pip install (OK today). Removing the hardcoded token also cleans up a flag.
- [ ] README: the new menu location, API key scope requirement (`ModelsRead`), civitai.red, the env var, and fresh
      screenshots.
- [ ] Positioning: Comfy Desktop and the frontend now download missing models themselves. Civicomfy's edge is
      **search and browse**, so put the work there.

## Suggested order

1. P0: search endpoint, nsfwLevel array, UNet. Ship this as a quick patch release.
2. P1 security: XSS, path containment, key handling.
3. P2 downloader rewrite (temp file + hash + correct cancel/retry/locking + to_thread).
4. P3 + P4: dynamic enums, new types and folders, ComfyUI menu/settings APIs.
5. P5/P6 cleanup, tests, README, release.

</details>
