# Civicomfy - Civitai and Hugging Face Model Downloader for ComfyUI

Civicomfy brings Civitai and Hugging Face into ComfyUI: search, download, and organize models without leaving your workflow,
and get every file a model needs to run (text encoders, VAEs, CLIP Vision, upscalers, speed LoRAs) in one go.

## Features

- **Civitai and Hugging Face search**: search either source from ComfyUI; browse any Hugging Face repo's files.
- **Everything a model needs**: a built-in catalog knows what each model family needs in ComfyUI
  (Wan 2.x, LTX-2.x, Hunyuan Video, Flux.1/2/3, Qwen Image, Z-Image, Chroma, HiDream, MiniMax H3, MOSS, Krea 2,
  Anima, ERNIE, audio and 3D families and more). It covers every Civitai base model and every model family in
  ComfyUI's own workflow templates, and offers the missing pieces with the files you already have marked as installed.
- **Whole-version downloads**: every file a Civitai version ships (model, VAE, text encoder, upscaler, LoRA) goes to
  the right ComfyUI folder. Wan 2.2 high/low-noise pairs are offered together.
- **Right folder, verified file**: diffusion models, checkpoints, text encoders, VAEs and the rest land in ComfyUI's
  folders (all-in-one checkpoints are told apart from bare diffusion models by reading the file header), and every
  download is checked against its SHA256 hash.
- **Workflows**: get ComfyUI workflows from Civitai or Hugging Face (`.json`, or `.zip` packs) straight into
  ComfyUI's Workflows sidebar, open them on the canvas, and download every model they load in one go.
  Missing custom nodes are listed with the pack they come from.
- **Find missing models for any workflow**: run *Find missing models for this workflow* on whatever is open on the
  canvas to see what's installed, what can be downloaded, and from where.
- **Fast, resumable downloads**: multi-connection downloads with retry, queue and history.

## Installation

Git clone
```bash
cd ComfyUI/custom_nodes
git clone https://github.com/MoonGoblinDev/Civicomfy.git
```

Comfy-CLI
```bash
comfy node registry-install civicomfy
```

ComfyUI Manager

<img width="813" alt="Screenshot 2025-04-08 at 11 42 46" src="https://github.com/user-attachments/assets/5d4f5261-88f6-4aa0-9c66-d1811bb49e09" />

## Usage

1. Start ComfyUI with Civicomfy installed.
2. Open Civicomfy from the **Civicomfy** button in the top action bar, or from **Menu → Extensions → Civicomfy**.
3. Search Civitai or Hugging Face, or paste a link on the Download tab: a Civitai model / version link, or a
   Hugging Face repo, folder or file link (`https://huggingface.co/owner/repo/...`, or just `owner/repo`).
4. Pick what to download:
   - **Civitai**: the preview lists *Files in this version* and *Needed to run* (the companion files the model's family
     needs, with a choice of precision). Required files you don't have yet are pre-selected.
   - **Hugging Face**: the file browser suggests a folder for every file; selecting a model also shows *Needed to run*,
     and ticks companions that live in the same repo.
5. **Download selected** queues every file into its folder. Downloads are checked against their SHA256 hash and appear in
   ComfyUI's model lists when done. GGUF files need the [ComfyUI-GGUF](https://github.com/city96/ComfyUI-GGUF) custom node;
   Civicomfy warns when it isn't installed.

### Workflows

- Search Civitai with the **Workflows** type, or paste a Civitai workflow link or a Hugging Face `.json` / `.zip` link.
- The preview lists the workflows in the file and **Models this workflow needs**:
  - **Installed**: already in your model folders.
  - **Downloadable**: from the companion catalog, or from the link inside the workflow (Hugging Face or Civitai).
  - **Unknown**: with buttons to search Civitai or Hugging Face for it.

  It also shows **Missing custom nodes**. Install those with ComfyUI-Manager; Civicomfy doesn't install code.
- **Save workflow & download N models** saves the workflow to `user/<user>/workflows/<subfolder>/`, so it shows up in
  the Workflows sidebar, and queues the selected models.
- **Open on canvas** opens it in a new tab.
- For the workflow already on the canvas, use **Menu → Extensions → Find missing models for this workflow**, or
  **Check the current workflow** in the Civicomfy window.

## Configuration

All settings live in ComfyUI's settings panel under **Civicomfy** (also editable from the Settings tab in the Civicomfy window).

- **Civitai API key**: needed for many downloads (login-only, early access, and some creators' models).
  Create one at [civitai.com/user/account](https://civitai.com/user/account) with the **Models: Read** (`ModelsRead`) scope or full access.
  You can also set `CIVITAI_API_KEY` in the server environment (useful for RunPod and other cloud setups).
  The key is never written to Civicomfy's history file or logs, and it is only sent to Civitai itself.
- **Hugging Face token** (optional): needed for gated or private repos (for example FLUX.1-dev). A "Read" token from
  [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens) is enough; for gated repos also accept the
  license on the repo's page. You can instead set `HF_TOKEN` (or `HUGGING_FACE_HUB_TOKEN`) on the server, or log in with
  `huggingface-cli login`. The token is only ever sent to huggingface.co. Mirrors set through `HF_ENDPOINT` are not used.
- **Civitai site**: `civitai.red` (default, all content) or `civitai.com` (SFW site). Links from civitai.com, civitai.red and civitai.green all work.
  The server-side default can be set with `CIVITAI_HOST`.
- **Connections per file**: 1–16 parallel connections for large files (default 4).
- **Hide explicit models in search** and **blur level**: hide models with X/XXX-rated galleries, and blur thumbnails at or above a Civitai nsfwLevel.
- **Global download root** (optional, Settings tab): when set, Civicomfy saves to `<global_root>/<model_folder>`
  (for example `/runpod-volume/ComfyUI/loras`). When empty, it uses ComfyUI's model paths (`folder_paths` / `extra_model_paths.yaml`).
  It is stored in `custom_nodes/Civicomfy/root_settings.json`. System folders and ComfyUI's `custom_nodes`, `user`, `input` and `output` folders are refused.

Downloads only go into ComfyUI model folders (or your configured roots), and only model file types
(`.safetensors`, `.ckpt`, `.pt`, `.pth`, `.bin`, `.gguf`, `.onnx`, `.sft`, `.zip`, and a few config formats) are allowed.

## Companion catalog

The catalog lives in `companions/catalog.json` and is generated by `tools/build_catalog.py` from ComfyUI's workflow
templates, Civitai's base model list and live checks of every file (size and SHA256). To refresh it after a ComfyUI or
Civitai update:

```bash
python tools/build_catalog.py
```

The build fails if any Civitai base model, template model family or template model file is left unmapped.
Set `HF_TOKEN` to re-verify files in gated Hugging Face repos (the token's account must have accepted their
licenses); without it, hashes verified by earlier builds are kept as long as the file size hasn't changed.
To see what a rebuild changed:

```bash
python tools/catalog_diff.py old_catalog.json companions/catalog.json
```

A GitHub Action ([`.github/workflows/catalog-refresh.yml`](.github/workflows/catalog-refresh.yml)) rebuilds the
catalog on the 1st of every month (or on demand from the Actions tab):

- If ComfyUI or Civitai added something the catalog already knows how to map, it opens a pull request with a
  summary of the changes.
- If a new model needs mapping, it opens an issue listing what to add to `tools/build_catalog.py`.
- Merging doesn't publish a release; bump the version in `pyproject.toml` for that.
- An optional `HF_TOKEN` repository secret lets it re-verify gated files.

## Screenshots
<img width="911" alt="Screenshot 2025-04-08 at 11 24 40" src="https://github.com/user-attachments/assets/b9be0c32-729d-490e-be61-2dc072cd9b15" />
<img width="911" alt="Screenshot 2025-04-08 at 11 23 17" src="https://github.com/user-attachments/assets/cb747c22-afd0-4baf-a9a2-39c70fb11e46" />
<img width="911" alt="Screenshot 2025-04-08 at 11 25 15" src="https://github.com/user-attachments/assets/02b6d841-a0fa-484c-91a4-4095a7554c3f" />
<img width="911" alt="Screenshot 2025-04-08 at 11 25 24" src="https://github.com/user-attachments/assets/20fcfcb5-3345-4a72-89fe-ee9c50626ebc" />




## Requirements

- ComfyUI with the current frontend (the menu button uses the frontend's extension API; older frontends get a fallback button).
- Python 3.10+.

## Security note

Civicomfy's routes, like all of ComfyUI's, have no login: only start ComfyUI with `--listen` on a network you
trust, and never expose it directly to the internet. Anyone who can reach it can download models into your
model folders.

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.
