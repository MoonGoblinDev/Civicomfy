<p align="center">
  <img src="docs/brand/civicomfy-lockup.svg" alt="Civicomfy" width="420">
</p>

<p align="center"><b>Find and use models without leaving ComfyUI.</b> Browse Civitai and Hugging Face,
download the files you need, and create on your computer or on Civitai.</p>

<p align="center"><img src="docs/images/discover-dark.jpg" alt="Civitai Discover in ComfyUI, featuring Anima, MiniMax H3, Krea 2, and Qwen Image 2.1" width="900"></p>

## What's new in 2.0

- **Browse both sites in one window.** See model previews on Civitai or read model descriptions on Hugging Face.
  Switch between the two and pick up where you left off.
- **Get all the files a model needs.** Civicomfy shows what you already have and what you're missing. Choose
  the files you want, download them together, and pause or resume as needed.
- **Create on your computer or on Civitai.** Civicomfy can build the workflow and download missing files when you
  run it locally. If you run it on Civitai, you'll see the cost in Buzz before you start.
- **See how an image was made.** Browse Civitai's Gallery, read the prompt, see which models were used, and
  open the workflow in ComfyUI when one is available. Post your own results or save a draft.
- **Find what you've saved.** See your downloaded models and available updates in Library, or open your Civitai
  bookmarks and members-only Vault.

The window follows the theme you choose in **ComfyUI Settings → Appearance**.

## Installation

**Try 2.0 beta:** See the [beta release](https://github.com/MoonGoblinDev/Civicomfy/releases/tag/v2.0.0-beta.1).
For a fresh Git install, run this from your ComfyUI folder:

```bash
git clone --branch v2.0.0-beta.1 https://github.com/MoonGoblinDev/Civicomfy.git custom_nodes/Civicomfy
```

If Civicomfy is already installed, update that copy instead of installing a second one.
For the beta, make sure `requests` and `markdown-it-py` are installed in the Python environment ComfyUI uses.

**Install the stable version:**

- **ComfyUI-Manager:** search for **Civicomfy**.
- **Comfy CLI:**
  ```bash
  comfy node registry-install civicomfy
  ```

Restart ComfyUI, then click **Civicomfy** in the top toolbar.

## Using it

| View | What you do there |
|---|---|
| **Discover** | Search for a model or paste its link. Pick the files you want and see what else the model needs. |
| **Gallery** | Browse images and see how they were made. Download missing models or start from an image with **Remix in Create**. |
| **Create** | Pick a model, write a prompt, and choose **This machine** or **Civitai**. Use **Open as workflow** to put your setup on the canvas. |
| **Workflows** | Open a workflow from Civitai or Hugging Face, or check the one on your canvas. See which models it needs and download the ones you're missing. |
| **Library** | See which models are on your computer, which have updates, and what extra files they need. |
| **Bookmarks** | Your Civitai bookmarks. |
| **Downloads** | See what's downloading or waiting, and pause, resume, or retry. |
| **Accounts** | Connect Civitai and Hugging Face, check your Buzz balance, and set spending limits. |

Posting is in Create (**Post** on any result) and in the Post dialog. Bookmark a model from its page in Discover.

### Discover and download

- On **Civitai**, use the eye button to hide models you already have, filter out paid models, or show only models
  your computer can run. Open a model, pick a version, and check **Needed to run** for any extra files.
- On **Hugging Face**, open a model to read about it on the left. On the right, tick the files you want, choose
  where to save them, and click **Download**.

<p align="center">
  <img src="docs/images/huggingface-discover-dark.jpg" alt="Hugging Face repository list with publisher logos, featuring Anima, MiniMax H3, and Krea 2" width="440">
  <img src="docs/images/huggingface-model-dark.jpg" alt="Hugging Face Krea 2 model card and download panel side by side" width="440">
</p>

The screenshots use a demo account and public model previews.

## Your Civitai API key

Civicomfy 2.0 connects to Civitai with a personal API key.

1. Open [civitai.com/user/account](https://civitai.com/user/account) → **API Keys** → **Add API key**, and name it
   "Civicomfy".
2. Choose what Civicomfy can do with the key, such as downloading models, using Buzz, or posting images.
3. Paste it into **Accounts** in Civicomfy. Accounts shows which features the key allows.

On RunPod or another server, you can set `CIVITAI_API_KEY` in the server's environment instead.

- **Where the key goes:** it is saved on the ComfyUI server, in Civicomfy's data folder
  (`user/__civicomfy/keys/<user>/credentials.json`, owner-only). It is never sent back to a browser, and ComfyUI
  never serves that folder.
- **Where it is sent:** only to Civitai: `civitai.com`, `civitai.red`, `orchestration.civitai.com` and
  `mcp.civitai.com`.
- **Upgrading from 1.x:** a key you set in 1.x moves to the server automatically, and is removed from ComfyUI's
  settings.

## Buzz, spending and posting

Civitai uses **Buzz** to charge for online generation. Running on your own computer doesn't spend Buzz.
In Create, **Run canvas workflow** and **Enhance** can also use Civitai.

**Before a run**
- Create shows the cost and which Buzz it uses.
- **Standard** priority adds no fee. Faster priorities add one, and the fee is shown.

**Your limits** (Accounts › Spending Buzz)
- Civicomfy asks before any run that costs more than your threshold (default 50 Buzz).
- It stops at a daily cap (default 500 Buzz).

**What a key may do** (download, bookmarks, spend Buzz, post) is up to you: set it in the key's permissions on
Civitai. Civicomfy's limits apply on top, from any browser that opens your ComfyUI.

Every Civitai run Civicomfy makes is tagged `civicomfy`, so you can tell them apart in your Civitai history.

## Use it from an AI assistant (MCP)

Civicomfy is also an MCP server: Claude, Cursor or any MCP client can search and download models, generate images
here or on Civitai, and read the prompts and models behind images, with the same spending limits as you. It's served
by ComfyUI itself, so it works locally and on a cloud pod:

```
claude mcp add --transport http civicomfy http://127.0.0.1:8188/api/civicomfy/mcp
```

Settings → **AI access (MCP)** shows the address and setup for each client. See [docs/mcp.md](docs/mcp.md).

## Hugging Face

Some Hugging Face models require you to sign in or accept a licence before downloading. For those models,
create a **Read** token on Hugging Face and add it to Civicomfy.
- Add the token in **Accounts**, set `HF_TOKEN` (or `HUGGING_FACE_HUB_TOKEN`) on the server, or log in with
  `huggingface-cli login`.
- The token is only ever sent to huggingface.co.

## Settings

| Setting | What it does |
|---|---|
| **Civitai site** | `civitai.red` (default, the full catalogue) or `civitai.com` (SFW). Links from civitai.com, civitai.red and civitai.green all work. Server default: `CIVITAI_HOST`. |
| **Connections per file** | 1–16 parallel connections for large files. |
| **Default folder, global download root** | Global root example: `/workspace/models`. Downloads only ever go into model folders, and only model file types are allowed. Server default: `CIVICOMFY_MODELS_DIR`. |
| **Storage** | Where Civicomfy keeps models, its data and keys, and generated images. On a cloud machine it marks each one *On volume* or *Container disk*. Data folder: `CIVICOMFY_DATA_DIR`. |
| **Blur and hide** | Blur mature thumbnails at or above a rating, and hide explicit results. |

## Requirements

- ComfyUI with the current frontend (1.59 or newer recommended).
- Python 3.10+, with `requests` and `markdown-it-py`.
- GGUF files need the [ComfyUI-GGUF](https://github.com/city96/ComfyUI-GGUF) custom node.
- ControlNet preprocessors other than Canny need [comfyui_controlnet_aux](https://github.com/Fannovel16/comfyui_controlnet_aux).
  Civicomfy tells you when one is missing.

## Security note

Like all of ComfyUI's routes, Civicomfy's have no login: anyone who can open your ComfyUI can use it, including the
keys you saved (up to your spending limits). Only start ComfyUI with `--listen` on a network you trust, and put a
login or a tunnel in front of a cloud pod.

**Running on RunPod, Vast.ai or Modal:** see [docs/cloud.md](docs/cloud.md) for keeping models and data on the
volume, and for keeping your pod private.

## Development

- **Companion catalog:** `companions/catalog.json` lists the extra files each model family needs. Rebuild with
  `python tools/build_catalog.py` or compare two versions with `python tools/catalog_diff.py old.json new.json`.
  The [catalog refresh workflow](.github/workflows/catalog-refresh.yml) runs monthly.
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
