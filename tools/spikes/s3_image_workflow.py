"""Spike S3: does /api/v1/images?withMeta=true expose a ComfyUI workflow for ComfyUI-made images?

Anonymous, read-only. Prints counts and the meta keys seen; never prints prompts.
"""
import collections
import json
import sys

import requests

UA = {"User-Agent": "Civicomfy-spike/0.1"}
BASE = "https://civitai.com/api/v1/images"


def main(pages: int = 3) -> None:
    keys = collections.Counter()
    comfy_like = 0
    total = 0
    examples = []
    cursor = None
    for _ in range(pages):
        params = {"limit": 100, "withMeta": "true", "sort": "Newest", "nsfw": "None"}
        if cursor:
            params["cursor"] = cursor
        r = requests.get(BASE, params=params, headers=UA, timeout=30)
        r.raise_for_status()
        data = r.json()
        for img in data.get("items", []):
            total += 1
            meta = img.get("meta") or {}
            if isinstance(meta, dict) and "meta" in meta and isinstance(meta["meta"], dict):
                meta = meta["meta"]  # some responses nest it
            for k in (meta or {}):
                keys[k] += 1
            blob = json.dumps(meta or {})
            if "comfy" in blob.lower() or "workflow" in blob.lower():
                comfy_like += 1
                if len(examples) < 3:
                    examples.append({"id": img.get("id"), "keys": sorted((meta or {}).keys())[:30],
                                     "comfy_type": type((meta or {}).get("comfy")).__name__,
                                     "comfy_len": len(json.dumps((meta or {}).get("comfy") or ""))})
        cursor = (data.get("metadata") or {}).get("nextCursor")
        if not cursor:
            break
    print(f"images checked: {total}; with comfy/workflow in meta: {comfy_like}")
    print("most common meta keys:", keys.most_common(40))
    print("examples:", json.dumps(examples, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 3)
