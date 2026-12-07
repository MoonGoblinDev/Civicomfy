# ================================================
# File: config.py
# ================================================
import os
import folder_paths  # ComfyUI's folder registry

# --- Configuration ---
MAX_CONCURRENT_DOWNLOADS = 3
DEFAULT_CHUNK_SIZE = 1024 * 1024  # 1MB
DEFAULT_CONNECTIONS = 4
MIN_CONNECTIONS = 1
MAX_CONNECTIONS = 16  # Upper bound for per-download connections (each one is a thread)
DOWNLOAD_HISTORY_LIMIT = 100
DOWNLOAD_TIMEOUT = 60  # Timeout for individual download chunks/requests (seconds)
HEAD_REQUEST_TIMEOUT = 25  # Timeout for the initial probe request (seconds)
METADATA_DOWNLOAD_TIMEOUT = 20  # Timeout for downloading the thumbnail (seconds)

# --- Paths ---
# The root directory of this extension
PLUGIN_ROOT = os.path.dirname(os.path.realpath(__file__))

WEB_DIRECTORY = os.path.join(PLUGIN_ROOT, "web")
JAVASCRIPT_PATH = os.path.join(WEB_DIRECTORY, "js")
PLACEHOLDER_IMAGE_PATH = os.path.join(WEB_DIRECTORY, "images", "placeholder.jpeg")

# ComfyUI base directory (folder_paths resolves --base-directory etc.)
COMFYUI_ROOT_DIR = folder_paths.base_path

# Settings files, in Civicomfy's data folder (utils/data_dir.py: CIVICOMFY_DATA_DIR, else user/__civicomfy)
from .utils.data_dir import data_path as _data_path  # noqa: E402

CUSTOM_ROOTS_FILE = _data_path("custom_roots.json")
ROOT_SETTINGS_FILE = _data_path("root_settings.json")

# --- Model folders ---
# Folder used when nothing else is known.
DEFAULT_MODEL_FOLDER = "checkpoints"

# Placeholders resolved at request time (custom nodes register their folders after we load):
#   MOTION_FOLDER    -> "animatediff_models" if registered/existing, else "motion_models"
#   DETECTION_FOLDER -> "ultralytics" if registered/existing, else "detection"
MOTION_FOLDER = "@motion"
DETECTION_FOLDER = "@detection"

# Civitai ModelType (from GET /api/v1/enums) -> ComfyUI model folder.
# Types without a sensible folder (AestheticGradient, Workflows, ComfyWorkflows, Other) are left out on
# purpose: the UI falls back to the default folder / the user's choice for those.
CIVITAI_TYPE_FOLDERS = {
    "Checkpoint": "checkpoints",
    "TextualInversion": "embeddings",
    "Hypernetwork": "hypernetworks",
    "LORA": "loras",
    "LoCon": "loras",
    "DoRA": "loras",
    "Controlnet": "controlnet",
    "Upscaler": "upscale_models",
    "MotionModule": MOTION_FOLDER,
    "VAE": "vae",
    "TextEncoder": "text_encoders",
    "CLIP": "text_encoders",
    "UNet": "diffusion_models",
    "CLIPVision": "clip_vision",
    "Poses": "poses",
    "Wildcards": "wildcards",
    "Detection": DETECTION_FOLDER,
    "VisionLanguage": "LLM",
    "LLM": "LLM",
}

# Legacy internal keys (older Civicomfy frontends / saved settings) -> folder.
# Keys are compared lowercased with spaces/dashes turned into underscores.
LEGACY_MODEL_TYPE_ALIASES = {
    "checkpoint": "checkpoints",
    "lora": "loras",
    "locon": "loras",
    "lycoris": "loras",
    "dora": "loras",
    "vae": "vae",
    "embedding": "embeddings",
    "textualinversion": "embeddings",
    "textual_inversion": "embeddings",
    "hypernetwork": "hypernetworks",
    "controlnet": "controlnet",
    "upscaler": "upscale_models",
    "upscalers": "upscale_models",
    "upscale_model": "upscale_models",
    "motionmodule": MOTION_FOLDER,
    "motionmodules": MOTION_FOLDER,
    "motion_module": MOTION_FOLDER,
    "motion_model": MOTION_FOLDER,
    "motion_models": MOTION_FOLDER,
    "unet": "diffusion_models",
    "diffusionmodel": "diffusion_models",
    "diffusionmodels": "diffusion_models",
    "diffusion_model": "diffusion_models",
    "clip": "text_encoders",
    "textencoder": "text_encoders",
    "text_encoder": "text_encoders",
    "clipvision": "clip_vision",
    "detection": DETECTION_FOLDER,
    "poses": "poses",
    "wildcards": "wildcards",
    "other": "other",
}

# Kept for backwards compatibility: legacy key -> (display name, folder).
MODEL_TYPE_DIRS = {
    "checkpoint": ("Checkpoint", "checkpoints"),
    "diffusionmodels": ("Diffusion Models", "diffusion_models"),
    "unet": ("UNet", "diffusion_models"),
    "lora": ("Lora", "loras"),
    "locon": ("LoCon", "loras"),
    "lycoris": ("LyCORIS", "loras"),
    "vae": ("VAE", "vae"),
    "embedding": ("Embedding", "embeddings"),
    "hypernetwork": ("Hypernetwork", "hypernetworks"),
    "controlnet": ("ControlNet", "controlnet"),
    "upscaler": ("Upscaler", "upscale_models"),
    "motionmodule": ("Motion Module", MOTION_FOLDER),
    "textencoder": ("Text Encoder", "text_encoders"),
    "clipvision": ("CLIP Vision", "clip_vision"),
    "detection": ("Detection", DETECTION_FOLDER),
    "poses": ("Poses", "poses"),
    "wildcards": ("Wildcards", "wildcards"),
}

# folder_paths keys that are never download targets.
EXCLUDED_FOLDER_KEYS = frozenset({
    "custom_nodes", "datasets", "configs", "classifiers",
    "input", "output", "temp", "user", "previews",
    "web", "app", "comfy", "blueprints",
})

# --- Downloads ---
# File extensions a download may be saved with. Everything else is refused.
ALLOWED_MODEL_EXTENSIONS = frozenset({
    ".safetensors", ".sft", ".ckpt", ".pt", ".pt2", ".pth", ".bin",
    ".gguf", ".onnx", ".zip", ".yaml", ".yml", ".json", ".txt",
})

# Default extension by Civitai file metadata.format (used when a file name has no usable extension).
FORMAT_DEFAULT_EXTENSIONS = {
    "safetensor": ".safetensors",
    "pickletensor": ".ckpt",
    "gguf": ".gguf",
    "diffusers": ".zip",
    "onnx": ".onnx",
    "core ml": ".zip",
}

# Civitai ModelFileType (files[].type, GET /api/v1/enums) -> ComfyUI folder.
# None = not a model file we place automatically (the caller / user decides).
# "Model" / "Pruned Model" are resolved per base model (catalog family main_folder) by the caller.
# "Upscaler" is split into upscale_models / latent_upscale_models by file name (see helpers).
FILE_TYPE_FOLDERS = {
    "Text Encoder": "text_encoders",
    "TextEncoder": "text_encoders",
    "VAE": "vae",
    "Diffusion Model": "diffusion_models",
    "UNet": "diffusion_models",
    "CLIPVision": "clip_vision",
    "Vision Encoder": "clip_vision",
    "Upscaler": "upscale_models",
    "Enhancement LoRA": "loras",
    "ControlNet": "controlnet",
    "Negative": "embeddings",
    "Config": None,
    "Workflow": None,
    "Training Data": None,
    "Archive": None,
    "Other": None,
}

# Legacy folder names ComfyUI still reads (both directions are searched by find_installed).
LEGACY_FOLDER_ALIASES = {
    "unet": "diffusion_models",
    "diffusion_models": "unet",
    "clip": "text_encoders",
    "text_encoders": "clip",
}

# find_installed: bounded recursive search of every allowed root of a folder.
FIND_INSTALLED_MAX_DEPTH = 6
FIND_INSTALLED_MAX_ENTRIES = 50000  # files + dirs visited per root
FIND_INSTALLED_CACHE_SECONDS = 10  # per-root directory index reuse (one request checks ~20 files)

# Multi-file downloads / companions
MAX_FILES_PER_REQUEST = 64
HEADER_INSPECT_MAX_BYTES = 32 * 1024 * 1024  # largest safetensors JSON header we read (ranged GET)
HEADER_INSPECT_TIMEOUT = (10, 30)  # (connect, read) seconds

# --- Filename Suffixes ---
METADATA_SUFFIX = ".cminfo.json"
PREVIEW_SUFFIX = ".preview.jpeg"
