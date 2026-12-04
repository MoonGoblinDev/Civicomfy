"""Spike S2b step 1: make a 512x512 PNG carrying ComfyUI's `prompt` and `workflow` text chunks, like SaveImage does.

The graph names a real Civitai SDXL checkpoint file, so we can see whether Civitai credits it from ComfyUI metadata alone.
"""
import json
import sys

import requests
from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

OUT = sys.argv[1]
ver = requests.get("https://civitai.com/api/v1/model-versions/128078", headers={"User-Agent": "Civicomfy-spike/0.1"}, timeout=30).json()
ckpt = next(f["name"] for f in ver["files"] if f.get("primary")) if ver.get("files") else "sd_xl_base_1.0.safetensors"
print("checkpoint file name used:", ckpt, "| model:", ver.get("model", {}).get("name"), ver.get("name"))

POS = "a lighthouse on a rocky coast at dusk, oil painting, warm light"
NEG = "blurry, low quality"
prompt = {
    "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
    "5": {"class_type": "EmptyLatentImage", "inputs": {"width": 512, "height": 512, "batch_size": 1}},
    "6": {"class_type": "CLIPTextEncode", "inputs": {"text": POS, "clip": ["4", 1]}},
    "7": {"class_type": "CLIPTextEncode", "inputs": {"text": NEG, "clip": ["4", 1]}},
    "3": {"class_type": "KSampler", "inputs": {"seed": 123456789, "steps": 25, "cfg": 7.0, "sampler_name": "euler_ancestral",
                                               "scheduler": "normal", "denoise": 1.0, "model": ["4", 0],
                                               "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0]}},
    "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
    "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "ComfyUI", "images": ["8", 0]}},
}
# Minimal UI-format workflow mirroring the graph (enough for ComfyUI to load it).
links = [[1, 4, 0, 3, 0, "MODEL"], [2, 4, 1, 6, 0, "CLIP"], [3, 4, 1, 7, 0, "CLIP"], [4, 6, 0, 3, 1, "CONDITIONING"],
         [5, 7, 0, 3, 2, "CONDITIONING"], [6, 5, 0, 3, 3, "LATENT"], [7, 3, 0, 8, 0, "LATENT"], [8, 4, 2, 8, 1, "VAE"],
         [9, 8, 0, 9, 0, "IMAGE"]]
def node(i, t, pos, widgets, inputs=(), outputs=()):
    return {"id": i, "type": t, "pos": pos, "size": [315, 100], "flags": {}, "order": i, "mode": 0,
            "inputs": [{"name": n, "type": ty, "link": l} for n, ty, l in inputs],
            "outputs": [{"name": n, "type": ty, "links": ls} for n, ty, ls in outputs],
            "properties": {"Node name for S&R": t}, "widgets_values": widgets}
workflow = {"last_node_id": 9, "last_link_id": 9, "version": 0.4, "links": links, "groups": [], "config": {}, "extra": {},
  "nodes": [
    node(4, "CheckpointLoaderSimple", [26, 474], [ckpt], (), [("MODEL", "MODEL", [1]), ("CLIP", "CLIP", [2, 3]), ("VAE", "VAE", [8])]),
    node(5, "EmptyLatentImage", [473, 609], [512, 512, 1], (), [("LATENT", "LATENT", [6])]),
    node(6, "CLIPTextEncode", [415, 186], [POS], [("clip", "CLIP", 2)], [("CONDITIONING", "CONDITIONING", [4])]),
    node(7, "CLIPTextEncode", [413, 389], [NEG], [("clip", "CLIP", 3)], [("CONDITIONING", "CONDITIONING", [5])]),
    node(3, "KSampler", [863, 186], [123456789, "fixed", 25, 7.0, "euler_ancestral", "normal", 1.0],
         [("model", "MODEL", 1), ("positive", "CONDITIONING", 4), ("negative", "CONDITIONING", 5), ("latent_image", "LATENT", 6)],
         [("LATENT", "LATENT", [7])]),
    node(8, "VAEDecode", [1209, 188], [], [("samples", "LATENT", 7), ("vae", "VAE", 8)], [("IMAGE", "IMAGE", [9])]),
    node(9, "SaveImage", [1451, 189], ["ComfyUI"], [("images", "IMAGE", 9)], ()),
  ]}

img = Image.new("RGB", (512, 512), (24, 30, 52))
d = ImageDraw.Draw(img)
for i in range(60):  # dusk sky bands
    c = (24 + i * 3, 30 + i, 52 + i // 2)
    d.rectangle([0, i * 5, 512, i * 5 + 5], fill=c)
d.ellipse([330, 150, 410, 230], fill=(250, 200, 120))                      # sun
d.polygon([(0, 512), (0, 380), (140, 330), (260, 400), (512, 360), (512, 512)], fill=(40, 36, 44))  # rocks
d.rectangle([200, 200, 236, 360], fill=(235, 232, 225)); d.rectangle([200, 240, 236, 256], fill=(190, 60, 50))  # lighthouse
d.polygon([(194, 200), (242, 200), (218, 176)], fill=(190, 60, 50))
meta = PngInfo()
meta.add_text("prompt", json.dumps(prompt))
meta.add_text("workflow", json.dumps(workflow))
img.save(OUT, pnginfo=meta)
print("wrote", OUT)
