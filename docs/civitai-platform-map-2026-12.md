# Civitai platform map for Civicomfy 2.0 (December 2026)

How Civitai's platform looks on 2026-12-04, and what Civicomfy 2.0 should do with each piece.

Sources:
- Read end to end: developer.civitai.com (all 259 pages via `llms-full.txt`), Civitai's weekly changelog
  (Aug–Nov 2026), education.civitai.com, and Civitai team articles.
- Code read: the `civitai/civitai` source at `main`, and `civitai/civitai-comfy-nodes`.
- Tested live: a few anonymous, read-only API calls.

Tags:

| Tag | Meaning |
|---|---|
| **DOC** | In Civitai's developer docs; the public contract. |
| **SRC** | Only in Civitai's source. Real, but it can change without notice. |
| **LIVE** | Seen in an anonymous request on 2026-12-04. |
| **?** | Unconfirmed. |

The old GitHub wiki API reference is deprecated (since 2026-04-30). The docs now live at
https://developer.civitai.com/site/reference.

---

## 1. Signing in

> **Decision (2026-12-04):** Civicomfy 2.0 uses the **personal API key only**. The OAuth details below are kept
> for a later release.

### OAuth 2.0: available, and it works from ComfyUI (DOC + SRC)

- **Flow:** Authorization Code with PKCE. Only S256 is accepted, and every client must use it. Public
  clients (no secret) are allowed. Refresh tokens are included.
- **Host:** `https://auth.civitai.com`. The old `civitai.com/api/auth/oauth/*` URLs redirect with a 308, which
  drops the `Authorization` header, so call auth.civitai.com directly.

| Endpoint | Use |
|---|---|
| `GET /api/auth/oauth/authorize` | `response_type=code`, `client_id`, `redirect_uri`, `scope` (decimal bitmask), `state`, `code_challenge`, `code_challenge_method=S256`. Limit: 10/min per user. |
| `POST /api/auth/oauth/token` | Grant types `authorization_code` (with `code_verifier`) and `refresh_token`. Limit: 20/min per IP. |
| `GET /api/auth/oauth/userinfo` | `sub, id, username, name, picture, email` |
| `POST /api/auth/oauth/revoke` | Needs a confidential client. A public client just deletes its tokens. |
| `/.well-known/openid-configuration` | OIDC discovery (LIVE) |

**Tokens**
- Format: opaque, prefixed `civitai_`.
- Access tokens last 1 h.
- Refresh tokens last 30 days and **rotate on every use**: save the new one before discarding the old.
- Authorization codes last 10 min and work once.
- If the user removes the app under Account → Connected Apps, the next refresh fails with `invalid_grant`.
  Treat that as signed out.

**Registering the app**
- Self-service, under civitai.com/user/account → **OAuth Apps**: name, redirect URIs, allowed scopes, public or
  confidential.
- Staff can add a "verified" badge on request (Discord).

**Redirects for a local ComfyUI**
- The docs say redirect URIs must match exactly and must be HTTPS, except `localhost`.
- The source goes further (`apps/auth/.../redirect-uri.ts`, RFC 8252 §7.3): if the registered URI is a loopback
  address, **any loopback host and any port** match, as long as the path is the same. A code comment names
  "the ComfyUI node pack" as the reason.
- So registering `http://localhost:8188/civicomfy/oauth/callback` also accepts `http://127.0.0.1:8189/...`.
  The callback can be a route on ComfyUI's own server, with no extra port to open.
- Loopback redirects always show the consent screen.

**Device flow**
- It appears in the discovery document, but apps you register can't use it. Only Civitai's own CLI can.
- Consequence: a remote ComfyUI (RunPod, `--listen` on a LAN box) has no OAuth path, because its callback
  isn't loopback for the browser. Those users keep using an **API key** or `CIVITAI_API_KEY`.

**Prior art**
- Civitai's own `civitai-comfy-nodes` uses a public client with PKCE and a callback on one of
  `localhost:{18188, 7853, 12793, …}/civitai/callback`.
- It stores tokens in `~/.civitai/comfy-oauth.json` and refreshes them automatically.

**CORS (DOC)**
- Authenticated requests are only accepted from Civitai's own origins.
- Every authenticated call must stay on Civicomfy's Python server. Tokens never go to the browser, which is
  how Civicomfy already handles the API key.

### Scopes (DOC)

Scopes are bits added together and sent as a decimal number. The app's registered scopes are a ceiling; each
sign-in can ask for less. The `scope` in the token response is what was actually granted.

| Scope | Bit value | Civicomfy use |
|---|---|---|
| UserRead | 1 | Always granted: profile, tier, membership |
| ModelsRead | 4 | **Required**: browse and download (scoped tokens without it get a 403 on downloads, behind a rollout flag, SRC) |
| BuzzRead | 65536 | Show the Buzz balance (tRPC only, see §5) |
| CollectionsRead | 131072 | `GET /models?favorites=true` (bookmarks) and `hidden=true` |
| VaultRead | 8388608 | Members' Vault list and downloads |
| VaultWrite | 16777216 | Optional: "Save to Vault" |
| AIServicesWrite | 32768 | Spends Buzz, within the budget the user sets. Asked for only when Create is first used (see §5b). |

- **Proposed request:** 1 + 4 + 65536 + 131072 + 8388608 = **8585221**.
- Presets for reference: Read Only 10701093, Full 33554431.

### Personal API keys (DOC + SRC)

- Created only on the website (Account → API Keys) and shown once.
- Each key now has its own scopes and an optional daily Buzz limit (SRC). Bare hex, no expiry.
- Send it as `Authorization: Bearer` (preferred). `?token=` works but ends up in logs, and some routes refuse it.
- Keep keys as the fallback, and as the only option for remote or headless setups.

---

## 2. REST API v1 (`https://civitai.com/api/v1`, also served on civitai.red)

There is no v2 site API.

**Errors**
- Envelope: `{code, message, error}`. A 401 is still `{"error":"Unauthorized"}`.

**Pagination**
- `/models` supports both pages and cursors. Combining `query` with `page` returns a 400.
- `page*limit > 1000` returns a 429 that says "use cursors".
- `/images`, `/articles` and `/collections` use cursors only. `/creators` and `/tags` use pages only.

**Caching and rate limits**
- Public responses are edge-cached for 5 minutes. Authenticated responses skip the cache.
- No rate limit is published as a contract. A 429 carries `Retry-After`.

| Endpoint | Auth | What it gives | Civicomfy 2.0 use |
|---|---|---|---|
| `GET /models` | mixed | Filters: `query, tag, username, types, baseModels, checkpointType, sort` (Highest Rated, Most Downloaded, Most Liked, Most Discussed, Most Collected, Most Images, Newest, Oldest), `period`, `nsfw, supportsGeneration, earlyAccess, primaryFileOnly`; with a token, `favorites` and `hidden` | Bookmarks and Hidden views; "earlyAccess" filter; fallback search |
| `GET /models/{id}` | public | Model plus versions, files and images. `mode` = Archived or TakenDown. | Detail page (already used) |
| `GET /model-versions/{id}` | mixed | `air, availability, usageControl` (Download / Generation / InternalGeneration), `earlyAccessConfig, earlyAccessEndsAt, trainedWords`; files with `metadata{format,size,fp}`, `hashes{AutoV1..3, SHA256, CRC32, BLAKE3}`, scan results | Variant picker, gating badges, trigger words |
| `GET /model-versions/mini/{id}` | mixed | `requireAuth, checkPermission, earlyAccessEndsAt, freeTrialLimit, downloadUrls[], hashes` | Cheap "can I download this?" check before queueing |
| `GET /model-versions/by-hash/{hash}` | public | Any hash type | Identify one local file |
| `POST /model-versions/by-hash` | public | Up to 100 SHA256s → full versions | Identify a batch of local files |
| `POST /model-versions/by-hash/ids` | public | Up to **10,000** SHA256s → `{modelVersionId, hash}` | **Library scan**: match local files to Civitai, check for updates |
| `POST /model-versions/gifts/claim` | ModelsWrite or full key | Redeem a creator's `cvg_…` gift code | "Redeem gift code" (needs a wider scope; later) |
| `GET /images` | public | Filters `modelVersionId, username, type, baseModels, tags, browsingLevel, sort`; `withMeta` adds `meta.civitaiResources[]` | Gallery; **"Download everything this image used"** |
| `GET /posts/{id}` | public | Post and its images | Gallery context |
| `GET /creators`, `/tags`, `/users` | public | Name lookups | Creator and tag autocomplete |
| `GET /collections`, `/collections/{id}` | public | **Public collections, metadata only; no item list.** Private ones return 404. | Limited. See §4. |
| `GET /articles[/{id}]` | public | Articles | Out of scope |
| `GET /enums` | public | `ModelType` (23), `ModelFileType` (17), `BaseModel` (123), `ActiveBaseModel` (85) | Filters and folder mapping (already used; keep it live) |
| `GET /me` | token | `id, username, tier, status, isMember, subscriptions[]`. No Buzz. | Account card |
| `GET /me/limits` | token | Post, comment and gift quotas only | Not useful for downloads |
| `GET /vault/get`, `/vault/all`, `/vault/check-vault`, `POST /vault/toggle-version` | token (members) | Vault storage, items and files | Vault tab, "Save to Vault" |
| `GET /permissions/check` | public | Whether a user may generate with a version | Not needed |

### Downloads (SRC + LIVE; the docs only give `downloadUrl`)

**Request**
- `GET /api/download/models/{versionId}`, with the key as Bearer or `?token=`.
- **307** redirect to a signed Cloudflare R2 URL (valid 24 h). The file name is in `response-content-disposition`.

**Choosing a file**

| Parameter | Values |
|---|---|
| `type` | Model, Text Encoder, Vision Encoder, Pruned Model, Negative, Training Data, VAE, Config, Archive, UNet, Diffusion Model, CLIPVision, ControlNet, Workflow, Upscaler, Enhancement LoRA, Other |
| `format` | SafeTensor, PickleTensor, GGUF, Diffusers, Core ML, ONNX, Other |
| `size` | full, pruned |
| `fp` | fp32, fp16, bf16, mxfp8, fp8_mixed, fp8_scaled, fp8, int8, nf4, nvfp4, int4 |
| `quantType` | Q8_0 … IQ1_M, TQ1_0 (about 35 GGUF types) |
| `fileId` | One exact file |

- Any selector that doesn't match the file returns 404. **Prefer `fileId`.**

**Other download routes**
- `/api/download/sha256/{hash}` and `/api/download/blake3/{hash}`: download by hash.
- `/api/download/vault/{id}`, `/api/download/training/{id}`.

**Server behaviour (changelog)**
- Range resume is supported, and resuming doesn't count against the daily limit.
- Files download under the name shown on the model page, and owners can rename files.

**Refusals, each needing its own message**

| Status | Body | Message to show |
|---|---|---|
| 401 | "…requires you to be logged in…" | Sign in |
| 401 | "…has disabled downloads…" (`usageControl` ≠ Download) | Generation only on Civitai; can't be downloaded |
| 403 | `{"error":"Early Access", deadline}` | Early access until {deadline}: buy it on Civitai or wait |
| 403 | "You do not have access to download this file" | Paid access (PAY): buy it on Civitai |
| 403 | "Your API key does not have the required scope" | Key or sign-in lacks Models: Read |
| 403 | security scan | Failed Civitai's security scan |
| 404 | "File not found" | Also what removed and real-person (POI) models return: "No longer available" |
| 410 | "Model archived" | Archived |
| 429 | "unusual amount of downloading" | Civitai's download limit; retry at `Retry-After` |

Buying early or paid access through the API is **blocked** for keys and OAuth (`blockApiKeys`, SRC). The only
way to get access through the API is a gift code. Everything else is a "Buy on Civitai" link.

---

## 3. Search

- **Official:** `GET /api/v1/models?query=…` with cursor paging (DOC), and the site MCP tool `search_models`.
- **Used by the site and by Civicomfy today:**
  - `POST https://civitai.com/api/search/multi-search` with index `models_v9` (SRC + LIVE). It works without
    signing in.
  - It has its own 429 ("Too many searches"). On the SFW host, profane queries return a 422.
- **Tenant tokens:** signed-in sessions get a 1 h Meilisearch token from `/api/search/token`. Anonymous
  requests get `null`, and the old public search key is dead.
- **Indexes:** `models_v9`, `articles_v5`, `users_v3`, `collections_v3`, `bounties_v3`, `tools_v2`.
  `images_v6` is **retired**, so images have no text search.
- **Fields of `models_v9` that 2.0 should add as filters:**
  - `fileFormats`: "Has GGUF".
  - `versions.pricing` / `hasActivePaidAccess`: "Hide paid".
  - `versions.hashes`: hash search.
  - `checkpointType`.
  - `insight.qualityScore` (sortable).
  - `lastVersionAtUnix`: date range.
- **Risk:** the proxy is undocumented. Keep the REST `query` path as a fallback, so a proxy change degrades
  search instead of breaking it.

---

## 4. Things with no REST API

**Writes**
- Likes and reactions, reviews, bookmark toggles, follows, notifications, collection management and comments
  have **no `/api/v1` endpoint**.
- They exist only as tools on the **site MCP server** (`https://mcp.civitai.com/mcp`, Streamable HTTP, same
  Bearer key or token) (DOC):
  - `react`, `upsert_resource_review`, `toggle_favorite_model`, `toggle_follow_user`
  - `list_notifications`, `mark_notifications_read`
  - `upsert_collection`, `add_to_collection`
  - `whoami`
- Write tools require an onboarded account that isn't muted. They are JSON-RPC calls, which Python can make
  without an SDK.
- **Decision for 2.0:** use only "Bookmark" (`toggle_favorite_model`) and maybe "Add to collection", or
  leave all writes for 2.1.

**Collection contents**
- No REST endpoint lists a collection's items. Bulk-downloading a collection would need MCP or tRPC.
  **Later**, and only if MCP offers a listing.

**Buzz balance**
- Only through tRPC (`/api/trpc/buzz.getBuzzAccount`, BuzzRead). The docs point to it, but tRPC is unversioned.
- Show the balance as optional, and hide it if the call fails.

---

## 5. Generation (orchestration)

- `https://orchestration.civitai.com/v2/consumer/...`, authenticated with a key or an OAuth token that has
  AIServicesWrite (DOC).
- Its ComfyUI recipes are `comfy` (limited nodes) and `customComfy` (raw graph with node packs, billed by
  runtime). It spends Buzz: blue, then green, then yellow.
- **In scope for 2.0 as Create** (see §5b). Civitai's own `civitai-comfy-nodes` exposes it as about 160 nodes; Civicomfy
  differs by running the *whole canvas workflow* (`customComfy`) and by a generate panel built on Civitai-hosted models.

---

## 5b. Create, Post and Gallery: what Civicomfy can use

### Create: generating on Civitai (orchestration, DOC)

**Endpoint and auth**
- Base URL: `https://orchestration.civitai.com/v2/consumer/...`.
- Authenticated with a personal key, or an OAuth token that has **AIServicesWrite** (32768).
- When the user consents, Civitai asks them for a **Buzz budget for Civicomfy** (absolute, sliding or
  rollover). They can change it later under Connected Apps.
- Running out of Buzz and hitting that budget both come back as `BAD_REQUEST`. The source tells them apart:
  the budget case is an orchestrator 402 with `budgetExceeded`.

**Recipes for quick generate**
- `POST /v2/consumer/recipes/{recipe}` with typed bodies per ecosystem: SD1, SDXL, Flux.1, Flux.2 (Klein,
  Dev, Pro), Z-Image, Qwen, Anima, ERNIE, WAN image and video, LTX2, Hunyuan, plus hosted models (OpenAI,
  Google, Seedream, Kling, Veo…).
- Utility recipes: image upscaling, background removal, prompt enhancement, conversion.
- LoRAs and checkpoints are referenced as Civitai AIRs, so **nothing has to be downloaded**.
- `?whatif=true` returns the cost before submitting, so the UI can show "Cost N Buzz" before Generate.

**Run canvas workflow**
- `POST /v2/consumer/recipes/customComfy` takes `{workflow: <raw graph>, resources: [AIR…, comfy:nodepack
  URNs], trace, minVramGb, useSageAttention, minimumDurationSeconds}`.
- Billing is for actual ComfyUI runtime. Infrastructure failures aren't charged. `traceUrl` streams ComfyUI's
  logs live.
- Every model must be declared as an AIR:
  - Civicomfy can find them by hashing local files and calling `POST /model-versions/by-hash/ids`.
  - A model that isn't on Civitai blocks a cloud run. The UI must say so per model.
- Custom nodes must be declared as `comfy:nodepack` URNs. The `comfyNodepackSnapshot` step exists to help with
  this.

**Results and limits**
- Workflows return `202` while they run. Poll `GET /v2/consumer/workflows/{id}`; the statuses are unassigned,
  preparing, scheduled, processing, then succeeded, failed, expired or canceled.
- Outputs are signed blob URLs that expire and can be refreshed.
- Civicomfy's "Save" downloads them into ComfyUI's output folder. "To canvas" loads them into a LoadImage node.
- **Free tier:** `GET /v2/consumer/free-tier` with `tier: "free"`.
- **Mature content:** `allowMatureContent: true` forces yellow Buzz. `upgradeMode` decides what happens when
  an output turns out mature.

### Create: every generator control and the API field behind it (DOC)

The Create screen has every control of Civitai's on-site generator, plus ComfyUI extras. Each one maps to a
field of the orchestration `imageGen` / `textToImage` step or a utility recipe.

**Main controls**

| Control | API field or call | Notes |
|---|---|---|
| Type: Image · Video · Audio · 3D · Upscale · Remove background | Step `$type` / recipe (`imageGen`, `videoGen`, ACE-Step, 3D, `imageUpscaler`, `imageBackgroundRemoval`) | Each type gets its own form; this screen designs the Image form |
| Operation: Text to image · Variation · Edit | `operation`: `createImage`, `createVariant` (with `image`, `strength` or `denoiseStrength`), `editImage` | **Edit** only on ecosystems that support it (Flux.1 Kontext, Flux.2 Klein, Qwen). Disable it elsewhere |
| Ecosystem + model, "Swap" | `ecosystem`, `engine` (`sdcpp` default, `comfy`), `model` (AIR) | Pick from Civitai search. Mark "installed here too" when the hash is local |
| Additional resources (up to 9) | `loras: {air: strength}`, `embeddings: [air]` (or `additionalNetworks` on `textToImage`) | Strength −1 to 2. Embeddings are referenced by name in the prompt |
| Prompt, Enhance | `prompt` (≤ 10,000 chars); Enhance = the `promptEnhancement` recipe for the ecosystem | Show the character count |
| Negative prompt | `negativePrompt` | Hidden for ecosystems that ignore it (Flux) |
| Aspect ratio cards + More | `width`, `height` | Use each ecosystem's recommended sizes (SDXL: 1024², 1216×832, 832×1216, 1344×768…; divisible by 16) |
| Format | `outputFormat` (`png`, `jpeg`, `webP`) | PNG keeps metadata. It is the default when "Save to output folder" is on |
| Priority | `priority` (`high`, `normal`, `low`, `idle`) | Civitai's "Boost" is the paid side of this. Show the cost change through `whatif` |
| Mature | `allowMatureContent` (forces yellow Buzz), `upgradeMode` | Off by default. Turning it on explains that yellow Buzz is needed |

**Advanced**

| Control | API field | Notes |
|---|---|---|
| CFG scale with presets (Creative / Balanced / Precise) | `cfgScale` (1–30) | Presets are Civicomfy's per-ecosystem values |
| Sampler (Fast / Popular / All) | `sampleMethod` + `schedule` (sdcpp) or `sampler` + `scheduler` (comfy); `scheduler` enum on `textToImage` | List only the chosen engine's values |
| Steps with presets | `steps` (1–150) | Turbo and LCM models default to 4–8 |
| Seed (Random / Custom) | `seed` (int64) | "Reuse settings" fills it from a past result |
| CLIP skip | `clipSkip` | **SD1-family only.** SDXL returns 400 if it's sent, so hide it for SDXL, Illustrious and Pony |
| VAE | `vaeModel` (AIR) | Default is the checkpoint's VAE |
| ControlNet (image + preprocessor + weight + start/end) | `controlNets[]{image, preprocessor (canny, depth*, openpose, dwpose, lineart*, scribble*, tile, inpaint…), weight, startStep, endStep}` on `textToImage` | The image can come from the canvas, the output folder or an upload (`imageUpload` step) |

**Footer and results**

| Control | API field or call | Notes |
|---|---|---|
| Quantity | `quantity` | sdcpp SD1/SDXL 1–12; others 1–4. Clamp per ecosystem |
| Generate · cost · "pay with" | Submit with `?whatif=true` first for the cost; `currencies: [blue, green, yellow]` picks the Buzz type | Blue can't make mature images without a membership |
| Queue slots ("2 of 4") | Count our own running workflows (`QueryWorkflows`, unfinished statuses) | Civitai's per-user concurrency limit isn't published; read it from refusals (**?**) |
| Queue / My generations, Newest, Filters | `QueryWorkflows` with tags (Civicomfy tags each submit `civicomfy`), `GetWorkflow` | "My generations" also lists ones made on civitai.com |
| Result actions | To canvas: download the blob into `input/` and add a LoadImage node. Save: into `output/`. Post: §Post. Upscale: `imageUpscaler`. Reuse settings: refill the form from the workflow's `input`. Delete: `DeleteWorkflow` | Blob URLs expire. Refresh them through `GetWorkflow` before downloading |

### Create: "Run on this machine" (the 2.0 headline)

The Create form is the same for both targets. The footer chooses where it runs:

| | **This machine** | **Civitai** |
|---|---|---|
| Cost | Free (your GPU and disk) | Buzz, shown up front with `whatif` |
| Before it starts | Downloads every missing checkpoint, LoRA, embedding, VAE and ControlNet, plus the family's companion files, into the right folders, verified by SHA256 | Nothing to download; models are referenced by AIR |
| Runs on | ComfyUI's own queue (`POST /prompt`), with progress from ComfyUI's websocket | The orchestrator (§5b) |
| Results | ComfyUI's output folder, with full metadata and workflow in the PNG | Blob URLs; Save copies them to the output folder |

**How a local run works**
1. **Resolve.** Every resource picked in the form is a Civitai version (or a Hugging Face or catalog file).
   - Check each against local files by hash, which the Library scan caches.
   - Add the family's companions from `companions/catalog.json`: text encoders and VAE for Flux, Wan, Qwen and
     others. The catalog already knows each family's loader, main folder and components.
2. **Check.**
   - Disk space against the total to download.
   - GPU memory from ComfyUI's `/system_stats` (`vram_total`) against a per-family estimate. Phrase it as "should
     fit", not a promise.
   - Missing custom nodes. ControlNet preprocessors such as OpenPose and depth need `comfyui_controlnet_aux`;
     without it, accept an already-processed control image or point to ComfyUI-Manager.
3. **Download** through the existing queue (multi-connection, resumable, hash-checked). The batch card shows
   "Downloading 1 of 2 files, then generates here".
4. **Build the graph** from the form, in ComfyUI API format.
   - SD1, SDXL, Pony and Illustrious use core nodes:
     - CheckpointLoaderSimple, then LoraLoader once per LoRA, then CLIPSetLastLayer (CLIP skip, SD1 only).
     - CLIPTextEncode ×2, with embeddings written as `embedding:<name>` in the text.
     - EmptyLatentImage (width, height, batch = quantity), or LoadImage + VAEEncode with denoise = strength for a
       Variation.
     - ControlNetLoader + ControlNetApplyAdvanced (strength, start and end percent).
     - KSampler (seed, steps, cfg, sampler_name, scheduler), then VAELoader if a VAE was chosen, VAEDecode and
       SaveImage.
   - Other families (Flux, Qwen, Z-Image, Wan, LTX…) start from ComfyUI's official template for the family. The
     catalog is already built from those templates. Civicomfy fills in the prompt, size, seed, steps and LoRAs.
   - Sampler names map from Civitai's to ComfyUI's, e.g. "Euler a" → `euler_ancestral` + `normal`, and
     "DPM++ 2M Karras" → `dpmpp_2m` + `karras`.
5. **Queue** with `POST /prompt`. Tag the run so the Create queue can follow it. "Open as workflow" puts the same
   graph on the canvas instead, so the user can edit it.

**What can run where** (decided per form, and explained next to the switch)

| Case | Runs here | Runs on Civitai |
|---|---|---|
| Open weights in a family ComfyUI supports (catalog: `family`, `self_contained`) | Yes | Yes, if Civitai's generator supports it |
| API-only models (catalog: `api_only`, e.g. GPT-Image, Kling, Veo, Seedream) | **No.** The switch goes to Civitai with the reason | Yes |
| Version whose creator allows generation only (`usageControl` ≠ Download) | **No** (it can't be downloaded) | Yes |
| Early access or paid version you haven't bought | No, until you buy it | Yes, if it's generatable for you |
| A private LoRA that isn't on Civitai, or a model from Hugging Face | Yes | **No** |
| Not enough GPU memory or disk | Warn and offer Civitai | Yes |

### Post: publishing to Civitai (site MCP, DOC)

**How Civicomfy would post**
- There is no REST endpoint for creating posts. The supported path for an outside app is the site MCP server
  (`https://mcp.civitai.com/mcp`):
  - `upload_image`: from a URL or base64, 10 MB cap. Returns a UUID.
  - `create_post`: atomic. Takes images by UUID or URL, publishes now or saves a draft. Needs **MediaWrite**
    (64).
  - `publish_post`, `delete_post`, `get_post`.
- The docs say the MCP server takes the same Bearer key as the API. The porting guide says OAuth access tokens
  are accepted too.
- Write tools need an onboarded account that isn't muted. `whoami` reports both.

**Rating**
- Civitai scans and rates every image after upload. Civicomfy can't set the rating; mature images appear on
  civitai.red only.

**Unconfirmed**
- Whether ComfyUI's PNG metadata (prompt and workflow) survives `upload_image`, so that Civitai shows the
  prompt and credits resources.
- The changelog says Civitai now parses ComfyUI metadata from PNGs and videos.
- Test this before promising "credits resources automatically".
- Fallback: send the resources ourselves if `create_post` accepts them. Check the live `tools/list` schema.

**Not for us**
- Civitai Apps' `useCreatePostFromApp` is for sandboxed page apps on civitai.com, not for outside clients.

### Gallery

**Feeds**
- `GET /api/v1/images` covers feeds: `modelVersionId`, `username`, `type`, `baseModels`, `browsingLevel`,
  `sort`, `period`, cursor paging.
- `withMeta` adds the prompt, settings and `civitaiResources`.
- **My images:** `username=<me>`.

**Search and detail**
- Text search over images exists only as the MCP tools `search_images` and `get_image`, which carry full
  generation metadata. The `images_v6` search index is retired, and `/images` ignores `query`.

**"Download everything this image used"**
- `civitaiResources` gives version IDs. Run them through the normal companion and download flow.

**"Open workflow on canvas"**
- Only when the image carries a ComfyUI workflow. Whether `/images` meta exposes it (e.g. a `comfy` field) is
  **unconfirmed**; check a ComfyUI-made image before building it.

### Permissions these features need on the API key

With a key, the user picks these when creating it on Civitai. A key missing one gets a 403, which Civicomfy shows as
"Not allowed" on the Accounts screen.

| Feature | Scope | Value |
|---|---|---|
| Create | AIServicesRead, AIServicesWrite | 16384, 32768 |
| Post | MediaWrite | 64 |
| Gallery: my images | MediaRead | 32 |

---

## 6. Changes in 2025–2026 that affect Civicomfy

1. **Two domains (since 2026-04-15).**
   - civitai.com is now SFW with card payments. civitai.red is the full catalogue with crypto payments.
     civitai.green redirects (301) to .com. Accounts and Buzz are shared.
   - The API answers on both. Today (US, LIVE) both return the same mature results, because the API clamps
     content by **region**, not by host (SRC).
   - Shortly after the split there were 403s on NSFW downloads through `.com`.
   - Keep the configurable host (default `civitai.red`) and accept links from all three domains.
     Civicomfy already does both.
2. **Per-site model cards (Nov 2026).** A model can have a different title, description and cover on each site.
   Show what the chosen host returns.
3. **Region blocks.** Defaults in the source: GB since 2025-07-24, AU since 2026-03-15. The block covers the
   API too (SRC). Show a clear "Civitai isn't available in your region" message instead of a generic error.
4. **Removals.**
   - Real-person likeness content (May 2025): those models return 404 to everyone except their owner.
   - Minor-tagged content (May 2026).
   - Older workflows will point at models that now return 404. Label them "no longer available", not as
     errors.
5. **Paid Access ("PAY", since 2026-07-31).** Permanent paid models that never become free. They return a 403
   "no access". Show a badge and a "Buy on Civitai" link. A "Hide paid" filter is on the site since Sep 2026.
6. **Gift links (Nov 2026).** Creators share `cvg_…` codes.
7. **Per-key scopes, and the ModelsRead gate on downloads.** Old full-access keys keep working. Narrowly
   scoped keys need Models: Read.
8. **New types and variants.**
   - New ModelTypes: TextEncoder, UNet, CLIPVision, CLIP, LLM, VisionLanguage. "Workflows" is the current
     workflow type; ComfyWorkflows is retired but still on old models.
   - New file types: Diffusion Model, Vision Encoder and others.
   - New formats: GGUF with quantType, plus fp8_scaled, mxfp8 and nvfp4.
   - Civicomfy already knows the types. What it lacks is a **variant picker**.
9. **`/images` defaults to PG** unless `browsingLevel` or `nsfw` is set. Images flagged as possibly depicting
   a minor are dropped.
10. **Python SDK retired** (`civitai-python` is archived). Calling the API directly, as Civicomfy does, is the
    supported path.

### Civitai now ships a competing ComfyUI pack

`civitai/civitai-comfy-nodes` v0.6.0 (Comfy Registry: "civitai-comfy-nodes") has:
- "Import from Civitai" in the Model Library sidebar, which downloads the main file plus its required
  CLIP and VAE.
- File-type folder routing.
- OAuth through auth.civitai.com.
- **Civitai Link**: pair once, then the website's "Download via Civitai Link" button pushes models into
  ComfyUI with a SHA256 check.

Link's relay protocol is not a public contract, and its LinkConnect scope can't be granted to apps
registered by users. **Civicomfy can't offer Link.**

Where Civicomfy is ahead, and where 2.0 should push:
- The family companion catalog ("everything it needs to run", across *all* families, with precisions).
- Hugging Face alongside Civitai.
- Workflow import with missing-model and missing-node resolution.
- Hash-verified, resumable, multi-connection downloads.
- A real browsing UI inside ComfyUI.

---

## 7. Civicomfy 2.0 feature map

Columns: **Have** = in 1.x today. **2.0** = proposed for the release. **Later** = after 2.0.

| Area | Have | 2.0 | Later |
|---|---|---|---|
| **Look and feel** | Tabbed modal | New brand and UI (Discover / Workflows / Library / Collections / Downloads / Settings). See the design canvas. | Sidebar-tab mode inside ComfyUI |
| **Account** | API key (setting or env) | **API key only** (decided 2026-12-04): stored server-side, checked with `/me`, capability probes, account card (tier, membership), Civicomfy spending limits | Buzz balance (tRPC); OAuth sign-in (deferred) |
| **Discovery** | Search via the proxy, type / base / sort | Variant-aware cards; filters for Has GGUF, Hide paid, Early access, date range, checkpoint type; "only what my setup can run"; cursor paging | Image-content search (no API yet) |
| **Model detail** | Preview, files, companions | Gallery with prompts, trigger words with copy, **variant picker** (format / fp / size / GGUF quant via `fileId`), gating badges (EA with deadline, PAY, generation-only, archived), licence flags | Reviews summary |
| **Gated content** | Generic EA message | Every refusal from §2 mapped to its own message and action; `mini` pre-check before queueing | Redeem gift code (needs a wider scope) |
| **Library** | n/a | **Scan local model folders**: hash them (cached), identify via `by-hash/ids` (10k per call), show the Civitai page, "update available", and what each family is still missing | Re-download missing previews and metadata |
| **Bookmarks & Vault** | n/a | Bookmarked models (`favorites=true`), Vault list and download (members) | Collections via MCP; Save to Vault |
| **Gallery** | n/a | Feed, My images, This model; image detail with prompt and settings; "Download everything this image used"; "Remix in Create" | Image text search via MCP; open embedded workflow (once confirmed) |
| **Create** | n/a | Full generator with **Run on: this machine (free, downloads what's missing) or Civitai (Buzz)**; Open as workflow; **Run canvas workflow on Civitai** (`customComfy`, models matched by hash, node packs, budget stop) | Upscale and remove background on outputs; LoRA training |
| **Post** | n/a | Post ComfyUI outputs or Create results with title, tags and workflow; publish or draft (site MCP `create_post`) | Post to a challenge or collection |
| **Workflows** | Inspect, save, open, find missing | Resolve unknown models by hash or AIR first; label removed or POI models as unavailable | n/a |
| **Downloads** | Queue, multi-connection, resume, SHA256 | Pause and resume in the UI, free disk space, retry at `Retry-After`, region and limit messages | n/a |

---

## 8. Open questions for the maintainer

1. ~~**OAuth client registration.**~~ **Decided:** API key only for now. OAuth stays documented in §1 for a later
   release.
2. **Social writes in 2.0** (bookmark, add to collection) through the site MCP: in or out? Post already needs the
   site MCP client, so these become cheap to add.
3. **Where the UI lives.** Keep the modal, or move to a ComfyUI sidebar tab (more room, and it sits next to the
   official pack's Model Library button)?
4. **Positioning against `civitai-comfy-nodes`.** Lead with what it lacks: the companion catalog, Hugging Face,
   workflows, and the library scan.

---

## Appendix: theming that follows ComfyUI's palette

This is not Civitai, but 2.0 depends on it.

**Where the colours come from**
- ComfyUI 1.59 and later write the active palette as about 19 theme tokens, set inline on `<html>`
  (ComfyUI_frontend ADR THEME-TOKENS-0044).
- Palettes that only define the old `comfy_base` colours get these tokens derived automatically, so custom
  palettes work too.

**Tokens Civicomfy uses**

| Token | Role in Civicomfy |
|---|---|
| `--background` | Window |
| `--card` | Cards |
| `--secondary` | Chips and tabs |
| `--muted` | Selected item, progress track |
| `--accent` | Hover |
| `--input` | Fields |
| `--foreground` | Text |
| `--muted-foreground` | Secondary text |
| `--primary` | Main action, progress, links |
| `--destructive` | Failed |
| `--warning` | Missing, early access, paid |
| `--success` | Installed, verified |
| `--border` | Lines |
| `--shadow-color` | Shadows |

**Rules for the 2.0 stylesheet**
- Read only these tokens, each with a legacy fallback for older frontends, e.g.
  `var(--card, var(--comfy-menu-secondary-bg, #262729))`.
- Never hard-code a colour except white text on `--primary` and dark overlays on images.
- `--success` may not be exposed as a CSS variable. Fall back with `var(--success, var(--color-success, #00cd72))`.
- Use Inter (ComfyUI's font): 13 px body, 8 px control radius, 12 px panel radius, fully rounded chips.

**Palette switches**
- ComfyUI switches palettes by rewriting the tokens on `<html>`. The UI then follows with no JavaScript;
  nothing needs to listen for the change.
