<p align="center">
  <img src="docs/brand/civicomfy-lockup.svg" alt="Civicomfy" width="420">
</p>

<h3 align="center">Find and use models without leaving ComfyUI.</h3>

<p align="center">
  Browse Civitai and Hugging Face, download everything a model needs,<br>
  and create on your own GPU or on Civitai, all from one window inside ComfyUI.
</p>

<p align="center">
  <a href="https://github.com/MoonGoblinDev/Civicomfy/releases/latest"><img src="https://img.shields.io/badge/version-2.0.1-2f6bf0" alt="Version 2.0.1"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-2f6bf0" alt="MIT licence"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-2f6bf0" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/ComfyUI-custom%20node-2f6bf0" alt="ComfyUI custom node">
  <img src="https://img.shields.io/badge/MCP-ready-2f6bf0" alt="MCP ready">
</p>

<p align="center">
  <a href="#features">Features</a> ·
  <a href="#installation">Installation</a> ·
  <a href="#setup">Setup</a> ·
  <a href="#cloud-gpus">Cloud GPUs</a> ·
  <a href="#ai-assistants-mcp">AI assistants</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#privacy-and-security">Security</a>
</p>

<p align="center">
  <img src="docs/images/discover.webp" alt="Discover: Civitai models in a grid with type, base model and visibility filters" width="900">
</p>

---

## Features

### Discover models on Civitai and Hugging Face
Search both sites in one window, or paste any model link. On Civitai, hide models you already have, paid models, or
generation-only models you can't download, or show only what your GPU can run. On Hugging Face, read the model card next to its file list.

### Get every file a model needs
**Needed to run** lists the text encoders, VAEs and other files a model depends on, marks what you already have, and
downloads the rest together. Downloads use parallel connections, can be paused and resumed, and only ever go into
your model folders.

<p align="center">
  <img src="docs/images/model.webp" alt="A model page: preview images and description, the file to download, and Needed to run showing which extra files are installed" width="900">
</p>

### Create locally or on Civitai
Pick a model, write a prompt, and choose **This machine** or **Civitai**. Locally, Civicomfy builds the workflow and
fetches missing files first. On Civitai, you see the Buzz cost before you start. **Open as workflow** puts your
setup on the canvas.

<p align="center">
  <img src="docs/images/create.webp" alt="Create: model, prompt and aspect ratio on the left, the queue with a finished Civitai run and its Buzz cost on the right" width="900">
</p>

### See how an image was made
Browse Civitai's Gallery, read the prompt and settings, see which models were used, and open the workflow in ComfyUI
when there is one. Download the missing models, or start from the image with **Remix in Create**.

<p align="center">
  <img src="docs/images/gallery.webp" alt="Gallery: a grid of images, with the selected image's prompt, settings and models on the right" width="440">
  <img src="docs/images/gallery-image.webp" alt="An image opened full size, with its prompt, settings, the models it was made with, and Download missing models" width="440">
</p>

### Keep your library up to date
**Library** shows the models on your disk, which have updates, and which extra files they still need. Your Civitai
bookmarks and members-only Vault are one click away.


### Also included
- **Workflows:** open a workflow from Civitai or Hugging Face, or check the one on your canvas, and download what it's missing.
- **Posting:** post results to Civitai or save a draft, from Create or the Post dialog.
- **Spending limits:** a confirm threshold and a daily cap on Buzz, applied to every browser and AI assistant.
- **Cloud-ready:** detects RunPod, Vast.ai and Modal, and keeps models, keys and data on the persistent volume.
- **AI assistants:** a built-in MCP server lets Claude, Cursor and other clients search, download and generate.
- **Follows your theme:** the window takes its colours from **ComfyUI Settings → Appearance**.

## Installation

- **ComfyUI-Manager:** search for **Civicomfy** and click **Install**.
- **Comfy CLI:** `comfy node install civicomfy`
- **Git:** from your ComfyUI folder, then install the two packages with the Python that ComfyUI uses (for example
  `.venv/bin/pip`, or `python_embeded\python.exe -m pip` on Windows Portable):
  ```bash
  git clone https://github.com/MoonGoblinDev/Civicomfy.git custom_nodes/Civicomfy
  pip install -r custom_nodes/Civicomfy/requirements.txt
  ```

**Upgrading from 1.x:** update Civicomfy in ComfyUI-Manager (or `git pull` in `custom_nodes/Civicomfy`). Your API
key, download folders and history carry over: a key saved in 1.x moves to the server on the first start.

Restart ComfyUI, then click **Civicomfy** in the top toolbar.

## Setup

### 1. Connect Civitai

Civicomfy connects to Civitai with a personal API key.

1. Open [civitai.com/user/account](https://civitai.com/user/account) → **API Keys** → **Add API key**, and name it
   "Civicomfy".
2. Choose what the key may do: download models, use bookmarks, spend Buzz, post images.
3. Paste it into **Accounts** in Civicomfy. Accounts shows which features your key allows.

On a server you can set `CIVITAI_API_KEY` in the environment instead.

### 2. Connect Hugging Face (optional)

Some Hugging Face models need you to sign in or accept a licence. For those, create a **Read** token on Hugging Face
and add it in **Accounts**, set `HF_TOKEN` on the server, or run `huggingface-cli login`.

### 3. Set your spending limits

In **Accounts → Spending Buzz**:

| Limit | Default | What it does |
|---|---|---|
| Confirm above | 50 Buzz | Civicomfy asks before any run that costs more. |
| Daily cap | 500 Buzz | Civicomfy stops Civitai runs for the rest of the day. |

Running on your own GPU never spends Buzz. **Standard** priority adds no fee; faster priorities show theirs before
you start. Every Civitai run is tagged `civicomfy`, so you can find it in your Civitai history.

### 4. Choose where models go (optional)

By default, downloads go to ComfyUI's model folders. To use another drive, open **Settings → Folders** and click
**Choose folder…**: pick it in your computer's folder window, and ComfyUI and Civicomfy both use it at once (it's
added to ComfyUI's `extra_model_paths.yaml`). On a server or cloud Pod, add it to `extra_model_paths.yaml` yourself
(Settings shows the lines to copy) or set `CIVICOMFY_MODELS_DIR`.

For safety, a folder path is never typed into the browser: ComfyUI has no login, so anyone who can open it could
point downloads anywhere. **Choose folder…** only works on the computer running ComfyUI, and only uses what you pick
in its folder window.

### Where to find things

| View | What you do there |
|---|---|
| **Discover** | Search for a model or paste its link. Pick the files you want and see what else it needs. |
| **Gallery** | Browse images and see how they were made. Download missing models or **Remix in Create**. |
| **Create** | Generate on **This machine** or on **Civitai**. **Post** any result. |
| **Workflows** | Open a workflow from Civitai or Hugging Face, or check the one on your canvas. |
| **Library** | Your downloaded models, their updates, and the extra files they need. |
| **Bookmarks** | Your Civitai bookmarks and Vault. |
| **Downloads** | What's downloading or waiting. Pause, resume or retry. |
| **Accounts** | Civitai and Hugging Face connections, Buzz balance, spending limits. |

## Cloud GPUs

Civicomfy runs on RunPod, Vast.ai, Modal and any other server. It recognises these platforms, and
**Settings → Storage** marks each location as *On volume* or *Container disk*, so you can see what will survive a
restart.

To keep everything on the persistent volume, point Civicomfy at it:

```bash
CIVICOMFY_MODELS_DIR=/workspace/models
CIVICOMFY_DATA_DIR=/workspace/civicomfy
CIVITAI_API_KEY=...        # optional: instead of pasting it into Accounts
```

On RunPod's official ComfyUI template, ComfyUI already lives on `/workspace`, so this works without any settings.
See **[docs/cloud.md](docs/cloud.md)** for each platform, and for keeping your pod private.

## AI assistants (MCP)

Civicomfy is also an MCP server, served by ComfyUI itself. Claude, Cursor or any MCP client can search and download
models, generate images locally or on Civitai, and read the prompts and models behind images, within your spending
limits.

```bash
claude mcp add --transport http civicomfy http://127.0.0.1:8188/api/civicomfy/mcp
```

An assistant must ask before a run above your confirm amount or one that needs downloads, can't pass your daily
cap, and never sees your keys. **Settings → AI access (MCP)** shows the address and
setup for each client, including on a cloud pod. See **[docs/mcp.md](docs/mcp.md)** for the tools and the access token.

## Configuration

### Settings

| Setting | What it does |
|---|---|
| **Civitai site** | `civitai.red` (default, the full catalogue) or `civitai.com` (SFW). Links from civitai.com, .red and .green all work. |
| **Connections per file** | 1–16 parallel connections for large files. |
| **Folders** | Where downloads go. **Choose folder…** adds a drive or folder (on ComfyUI's own computer); otherwise copy the `extra_model_paths.yaml` lines. Only model folders and model file types are allowed. |
| **Storage** | Where models, Civicomfy's data and keys, and outputs are kept, and whether each is on a volume. |
| **AI access (MCP)** | The MCP address, setup snippets and access token. |
| **Blur and hide** | Blur mature thumbnails at or above a rating, and hide explicit results. |

### Environment variables

| Variable | What it does |
|---|---|
| `CIVITAI_API_KEY` | Civitai key, used when none is saved in Accounts. |
| `HF_TOKEN` / `HUGGING_FACE_HUB_TOKEN` | Hugging Face token. |
| `CIVITAI_HOST` | Default Civitai site: `civitai.red` or `civitai.com`. |
| `CIVICOMFY_MODELS_DIR` | Download folder, for example a volume's `models` folder. Its subfolders are added to ComfyUI's model folders. |
| `CIVICOMFY_DATA_DIR` | Civicomfy's data folder: keys, limits, history, library index. |
| `CIVICOMFY_MCP_TOKEN` | Require this token for the MCP server. |
| `CIVICOMFY_INSTANCE_ID` | Name for this ComfyUI when several share one data folder (default: Pod id or hostname, plus port). |
| `CIVICOMFY_CLOUD` | Set to `1` to enable cloud storage checks on platforms Civicomfy doesn't recognise. |

### Requirements

- ComfyUI with the current frontend (1.59 or newer recommended).
- Python 3.10+, with `requests` and `markdown-it-py`.
- GGUF models need [ComfyUI-GGUF](https://github.com/city96/ComfyUI-GGUF).
- ControlNet preprocessors other than Canny need [comfyui_controlnet_aux](https://github.com/Fannovel16/comfyui_controlnet_aux).
  Civicomfy tells you when one is missing.

## Privacy and security

- **Keys stay on the server.** They're saved in Civicomfy's data folder (`user/__civicomfy/keys/<user>/`, owner-only),
  which ComfyUI never serves. They're never sent back to a browser.
- **Keys only go where they belong.** The Civitai key is sent only to Civitai (`civitai.com`, `civitai.red`,
  `orchestration.civitai.com`, `mcp.civitai.com`); the Hugging Face token only to `huggingface.co`.
- **What a key may do is up to you.** Set it in the key's permissions on Civitai. Civicomfy's spending limits apply
  on top.

> [!IMPORTANT]
> Like all of ComfyUI, Civicomfy has no login: anyone who can open your ComfyUI can use it, including your saved keys
> (up to your spending limits). Only use `--listen` on a network you trust, and put a login or tunnel in front of a
> cloud pod. See [docs/cloud.md](docs/cloud.md#3-who-can-open-your-pod).

## Development

```bash
COMFYUI_PATH=/path/to/ComfyUI python -m unittest discover -s tests
```

- **Companion catalog:** `companions/catalog.json` lists the extra files each model family needs. Rebuild it with
  `python tools/build_catalog.py`, or compare versions with `python tools/catalog_diff.py old.json new.json`. The
  [catalog refresh workflow](.github/workflows/catalog-refresh.yml) runs monthly.
- **End-to-end smoke test:** see `tools/e2e`.
- **Design notes:** [build plan](docs/2.0-build-plan.md), [contracts](docs/2.0-contracts.md),
  [Civitai platform map](docs/civitai-platform-map-2026-12.md), [brand](docs/brand/README.md).

Contributions are welcome. Please open an [issue](https://github.com/MoonGoblinDev/Civicomfy/issues) or a pull request.

## Credits and licence

Civicomfy is [MIT licensed](LICENSE). It bundles [Preact](https://preactjs.com) (MIT) and
[htm](https://github.com/developit/htm) (Apache-2.0); their licences are in `web/js/vendor/`.

Civicomfy is independent and unofficial. It is not affiliated with Civitai, Hugging Face or Comfy Org; their names
only describe what it connects to.

<p align="center">
  <img src="docs/brand/civicomfy-mark.svg" alt="" width="48">
</p>
