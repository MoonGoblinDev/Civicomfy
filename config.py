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

# Plugin-local settings files (gitignored)
CUSTOM_ROOTS_FILE = os.path.join(PLUGIN_ROOT, "custom_roots.json")
ROOT_SETTINGS_FILE = os.path.join(PLUGIN_ROOT, "root_settings.json")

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

# --- Filename Suffixes ---
METADATA_SUFFIX = ".cminfo.json"
PREVIEW_SUFFIX = ".preview.jpeg"
