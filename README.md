<p align="center">
  <img src="docs/brand/civicomfy-lockup.svg" alt="Civicomfy" width="420">
</p>

<p align="center"><b>Models, wired in.</b> Civitai and Hugging Face inside ComfyUI: find a model, get every file it
needs, create with it on your own GPU or on Civitai, and post the result.</p>

<p align="center"><img src="docs/images/discover-dark.jpg" alt="Civicomfy Discover in ComfyUI" width="900"></p>

## What's new in 2.0

- **A new window that feels like ComfyUI.** It is built only from ComfyUI's theme colours, so it follows the palette
  you pick under Settings › Appearance, including custom palettes.
- **Create, on your machine or on Civitai.** The generator has every control Civitai's own has. Run it here for
  free: Civicomfy downloads whatever is missing (checkpoint, LoRAs, ControlNet, text encoders, VAE), builds the
  ComfyUI workflow and queues it. Or run it on Civitai's GPUs for Buzz, with the cost shown first. You can also run
  the workflow on your canvas on Civitai.
- **Gallery.** Browse Civitai's images. See each image's prompt, settings and the models it used, download the
  missing ones in one click, open its ComfyUI workflow on the canvas, or remix it in Create.
- **Post to Civitai.** Publish your ComfyUI outputs, with their prompt and workflow, as a post or a draft.
- **Library.** Civicomfy recognises the models you already have, shows which have updates, and lists what each
  family still needs to run.
- **Bookmarks and Vault.** Your Civitai bookmarks, plus Vault for Civitai members.
- **Smarter downloads.** A variant picker (format, precision, GGUF quantisation). Clear messages for every refusal
  (early access, paid, generation-only, archived, region, rate limit). Pause and resume. Automatic retry. SHA256
  verification.

## Installation

Use one of these:
- **ComfyUI-Manager:** search for **Civicomfy**.
- **Comfy CLI:**
  ```bash
  comfy node registry-install civicomfy
  ```
- **Git:**
  ```bash
  cd ComfyUI/custom_nodes && git clone https://github.com/MoonGoblinDev/Civicomfy.git
  ```

Restart ComfyUI, then click **Civicomfy** in the top action bar.

## Using it

| View | What you do there |
|---|---|
| **Discover** | Search Civitai or Hugging Face, or paste a link (Civitai, AIR, Hugging Face repo, folder or file). Filter by type, base model, rating, GGUF, paid or early access, or "only what my setup can run". The model page lists the version's files, a variant picker and **Needed to run** (companion files), and one button downloads it all. |
| **Gallery** | Browse feeds, your own images, or images made with a model. Each image shows its prompt and settings and **Made with**, marked installed or missing. From there: **Download missing**, **Open workflow on canvas** (when the image has one), or **Remix in Create**. |
| **Create** | Pick a model family, a model and up to 9 LoRAs or embeddings. Write a prompt, choose a size, and set the advanced options (CFG, sampler, steps, seed, CLIP skip, VAE, ControlNet). Under **Run on**, choose **This machine** (free) or **Civitai** (Buzz). **Open as workflow** puts the same setup on the canvas. **Run canvas workflow** sends the open workflow to Civitai. |
| **Workflows** | Check the workflow on the canvas, or one from Civitai or Hugging Face: what's installed, what's missing and where to get it. Save it, download its models, and open it on the canvas. |
| **Library** | Your model folders, recognised against Civitai, with update badges and missing companion files. |
| **Bookmarks** | Your Civitai bookmarks. |
| **Downloads** | Active, queued and past downloads. Pause, resume and retry. |
| **Accounts** | Your Civitai API key, what it is allowed to do, your Buzz, spending limits, and your Hugging Face token. |

Posting is in Create (**Post** on any result) and in the Post dialog. Bookmark a model from its page in Discover.

<p align="center">
  <img src="docs/images/create-dark.jpg" alt="Create: run on this machine, with results and a 4x upscale" width="440">
  <img src="docs/images/library-dark.jpg" alt="Library: your models recognised on Civitai" width="440">
</p>
<p align="center">
  <img src="docs/images/create-light.jpg" alt="Create in ComfyUI's Light palette" width="440">
</p>

## Your Civitai API key

Civicomfy 2.0 connects to Civitai with a personal API key.

1. Open [civitai.com/user/account](https://civitai.com/user/account) → **API Keys** → **Add API key**, and name it
   "Civicomfy".
2. Give it full access, or at least what you'll use: models, collections, Buzz, AI services, media.
3. Paste it into **Accounts** in Civicomfy. Accounts shows which features the key allows.

On RunPod or another server, you can set `CIVITAI_API_KEY` in the server's environment instead.

- **Where the key goes:** it is saved on the ComfyUI server (`user/<user>/civicomfy/credentials.json`, owner-only),
  never in the browser.
- **Where it is sent:** only to Civitai: `civitai.com`, `civitai.red`, `orchestration.civitai.com` and
  `mcp.civitai.com`.
- **Upgrading from 1.x:** a key you set in 1.x moves to the server automatically, and is removed from ComfyUI's
  settings.

## Buzz, spending and posting

Only **Create on Civitai** (including Run canvas workflow and Enhance) spends Buzz. Running on this machine is always
free.

**Before a run**
- Create shows the cost and which Buzz it uses.
- **Standard** priority adds no fee. Faster priorities add one, and the fee is shown.

**Your limits** (Accounts › Spending Buzz)
- Civicomfy asks before any run that costs more than your threshold (default 50 Buzz).
- It stops at a daily cap (default 500 Buzz).

**Network safety**
- ComfyUI has no login, so spending Buzz, posting, and changing the key or limits only work from the computer
  ComfyUI runs on.
- To allow them from other computers on a private network, turn on the option in Accounts, or set
  `CIVICOMFY_ALLOW_REMOTE_SPENDING=1` on the server.

Every Civitai run Civicomfy makes is tagged `civicomfy`, so you can tell them apart in your Civitai history.

## Hugging Face

A **Read** token is needed for gated or private repos (for example FLUX.1-dev). For gated repos, also accept the
licence on the repo's page.
- Add the token in **Accounts**, set `HF_TOKEN` (or `HUGGING_FACE_HUB_TOKEN`) on the server, or log in with
  `huggingface-cli login`.
- The token is only ever sent to huggingface.co.

## Settings

| Setting | What it does |
|---|---|
| **Civitai site** | `civitai.red` (default, the full catalogue) or `civitai.com` (SFW). Links from civitai.com, civitai.red and civitai.green all work. Server default: `CIVITAI_HOST`. |
| **Connections per file** | 1–16 parallel connections for large files. |
| **Default folder, global download root** | Global root example: `/runpod-volume/ComfyUI`. Downloads only ever go into model folders, and only model file types are allowed. |
| **Blur and hide** | Blur mature thumbnails at or above a rating, and hide explicit results. |

## Companion catalog

`companions/catalog.json` knows what each model family needs in ComfyUI. It covers every Civitai base model and
every family in ComfyUI's workflow templates.
- It is built by `tools/build_catalog.py` (`python tools/build_catalog.py`).
- It is refreshed monthly by [`.github/workflows/catalog-refresh.yml`](.github/workflows/catalog-refresh.yml).
- To see what a rebuild changed, run `python tools/catalog_diff.py old.json companions/catalog.json`.

## Requirements

- ComfyUI with the current frontend (1.59 or newer recommended).
- Python 3.10+. The only extra dependency is `requests`.
- GGUF files need the [ComfyUI-GGUF](https://github.com/city96/ComfyUI-GGUF) custom node.
- ControlNet preprocessors other than Canny need [comfyui_controlnet_aux](https://github.com/Fannovel16/comfyui_controlnet_aux).
  Civicomfy tells you when one is missing.

## Security note

Like all of ComfyUI's routes, Civicomfy's have no login. Only start ComfyUI with `--listen` on a network you trust,
and never expose it directly to the internet. Spending, posting and key changes are limited to the local machine
by default (see above).

## Development

- **Unit tests:**
  ```bash
  COMFYUI_PATH=/path/to/ComfyUI python -m unittest discover -s tests
  ```
- **End-to-end smoke test:** `tools/e2e` (see its README).
- **Design notes:**
  - [docs/2.0-build-plan.md](docs/2.0-build-plan.md)
  - [docs/2.0-contracts.md](docs/2.0-contracts.md)
  - [docs/civitai-platform-map-2026-12.md](docs/civitai-platform-map-2026-12.md)

## Credits and licence

Civicomfy is MIT licensed.
- It bundles [Preact](https://preactjs.com) (MIT) and [htm](https://github.com/developit/htm) (Apache-2.0). Their
  licences are in `web/js/vendor/`.
- Civicomfy is independent and unofficial. It is not affiliated with Civitai, Hugging Face or Comfy Org; their names
  only describe what it connects to.

Contributions are welcome. Please open an issue or a pull request.
