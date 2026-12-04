# Civicomfy - Civitai Model Downloader for ComfyUI

Civicomfy seamlessly integrates Civitai's vast model repository directly into ComfyUI, allowing you to search, download, and organize AI models without leaving your workflow.

## Features

- **Integrated Model Search**: Search Civitai's extensive library directly from ComfyUI
- **One-Click Downloads**: Download models with associated metadata and thumbnails
- **Automatic Organization**: Models are automatically saved to their appropriate directories
- **Clean UI**: Clean, intuitive interface that complements ComfyUI's aesthetic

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
3. Search Civitai (filter by type and base model), or paste a model / version link on the Download tab.
4. Pick a version: Civicomfy fills in the download form and chooses the matching model folder.
5. Downloads are checked against Civitai's SHA256 hash and appear in ComfyUI's model lists when done.

## Configuration

All settings live in ComfyUI's settings panel under **Civicomfy** (also editable from the Settings tab in the Civicomfy window).

- **Civitai API key**: needed for many downloads (login-only, early access, and some creators' models).
  Create one at [civitai.com/user/account](https://civitai.com/user/account) with the **Models: Read** (`ModelsRead`) scope or full access.
  You can also set `CIVITAI_API_KEY` in the server environment (useful for RunPod and other cloud setups).
  The key is never written to Civicomfy's history file or logs, and it is only sent to Civitai itself.
- **Civitai site**: `civitai.red` (default, all content) or `civitai.com` (SFW site). Links from civitai.com, civitai.red and civitai.green all work.
  The server-side default can be set with `CIVITAI_HOST`.
- **Connections per file**: 1–16 parallel connections for large files (default 4).
- **Hide explicit models in search** and **blur level**: hide models with X/XXX-rated galleries, and blur thumbnails at or above a Civitai nsfwLevel.
- **Global download root** (optional, Settings tab): when set, Civicomfy saves to `<global_root>/<model_folder>`
  (for example `/runpod-volume/ComfyUI/loras`). When empty, it uses ComfyUI's model paths (`folder_paths` / `extra_model_paths.yaml`).
  It is stored in `custom_nodes/Civicomfy/root_settings.json`. System folders and ComfyUI's `custom_nodes`, `user`, `input` and `output` folders are refused.

Downloads only go into ComfyUI model folders (or your configured roots), and only model file types
(`.safetensors`, `.ckpt`, `.pt`, `.pth`, `.bin`, `.gguf`, `.onnx`, `.sft`, `.zip`, and a few config formats) are allowed.

## Screenshots
<img width="911" alt="Screenshot 2025-04-08 at 11 24 40" src="https://github.com/user-attachments/assets/b9be0c32-729d-490e-be61-2dc072cd9b15" />
<img width="911" alt="Screenshot 2025-04-08 at 11 23 17" src="https://github.com/user-attachments/assets/cb747c22-afd0-4baf-a9a2-39c70fb11e46" />
<img width="911" alt="Screenshot 2025-04-08 at 11 25 15" src="https://github.com/user-attachments/assets/02b6d841-a0fa-484c-91a4-4095a7554c3f" />
<img width="911" alt="Screenshot 2025-04-08 at 11 25 24" src="https://github.com/user-attachments/assets/20fcfcb5-3345-4a72-89fe-ee9c50626ebc" />




## Requirements

- ComfyUI with the current frontend (the menu button uses the frontend's extension API; older frontends get a fallback button).
- Python 3.10+.

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.
