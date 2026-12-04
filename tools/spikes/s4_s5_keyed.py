"""Spikes S4 + S5 + key check, with a personal API key. Spends nothing (whatif only). Never prints the key."""
import json
import os
import pathlib
import urllib.parse

import requests

KEY = os.environ.get("CIVITAI_API_KEY") or (pathlib.Path.home() / ".config/civicomfy/spike.key").read_text().strip()
H = {"Authorization": f"Bearer {KEY}", "User-Agent": "Civicomfy-spike/0.1", "Content-Type": "application/json"}
ORCH = "https://orchestration.civitai.com"


def show(label, r, n=600):
    txt = r.text.replace(KEY, "<key>")[:n]
    print(f"\n## {label}: HTTP {r.status_code}\n{txt}")


# Key check
r = requests.get("https://civitai.com/api/v1/me", headers=H, timeout=30)
me = r.json() if r.ok else {}
print("## /api/v1/me:", r.status_code, {k: me.get(k) for k in ("username", "tier", "status", "isMember")})
r = requests.get("https://civitai.com/api/v1/models", params={"favorites": "true", "limit": 1}, headers=H, timeout=30)
print("## favorites probe:", r.status_code, "items:", len(r.json().get("items", [])) if r.ok else r.text[:200])

# S5: Buzz balance over tRPC
for proc in ("buzz.getUserAccount", "buzz.getBuzzAccount"):
    url = f"https://civitai.com/api/trpc/{proc}?input=" + urllib.parse.quote(json.dumps({"json": None, "meta": {"values": ["undefined"]}}))
    r = requests.get(url, headers=H, timeout=30)
    body = r.text.replace(KEY, "<key>")
    # show only the shape: keys and numbers, no account ids
    try:
        data = r.json().get("result", {}).get("data", {}).get("json")
        shape = {k: (v if isinstance(v, (int, float)) else type(v).__name__) for k, v in (data or {}).items()} if isinstance(data, dict) else type(data).__name__
    except Exception:
        shape = body[:200]
    print(f"## S5 {proc}: HTTP {r.status_code} -> {shape}")

# S4: orchestration
show("S4 free-tier", requests.get(f"{ORCH}/v2/consumer/free-tier", headers=H, timeout=30), 400)
sdxl = {"steps": [{"$type": "imageGen", "input": {
    "engine": "sdcpp", "ecosystem": "sdxl", "operation": "createImage",
    "model": "urn:air:sdxl:checkpoint:civitai:101055@128078",
    "prompt": "a lighthouse at dusk, oil painting", "negativePrompt": "blurry",
    "width": 1024, "height": 1024, "cfgScale": 7, "steps": 25, "quantity": 1}}]}
show("S4 whatif imageGen sdxl", requests.post(f"{ORCH}/v2/consumer/workflows", params={"whatif": "true"}, json=sdxl, headers=H, timeout=60), 900)
comfy = {"resources": ["urn:air:sdxl:checkpoint:civitai:101055@128078"], "trace": "none",
         "workflow": {"1": {"class_type": "EmptyImage", "inputs": {"width": 64, "height": 64, "batch_size": 1, "color": 0}},
                      "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": "spike"}}}}
show("S4 whatif customComfy", requests.post(f"{ORCH}/v2/consumer/recipes/customComfy", params={"whatif": "true"}, json=comfy, headers=H, timeout=60), 900)
