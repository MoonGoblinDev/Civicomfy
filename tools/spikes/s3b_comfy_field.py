"""Spike S3b: what is inside meta.comfy and meta.workflow on /api/v1/images? Prints structure only."""
import collections
import json

import requests

UA = {"User-Agent": "Civicomfy-spike/0.1"}
shapes = collections.Counter()
wf_values = collections.Counter()
classes = collections.Counter()
cursor = None
seen = 0
for _ in range(4):
    params = {"limit": 100, "withMeta": "true", "sort": "Newest", "nsfw": "None"}
    if cursor:
        params["cursor"] = cursor
    d = requests.get("https://civitai.com/api/v1/images", params=params, headers=UA, timeout=30).json()
    for img in d.get("items", []):
        m = img.get("meta") or {}
        if isinstance(m.get("workflow"), str):
            wf_values[m["workflow"][:40]] += 1
        c = m.get("comfy")
        if c is None:
            continue
        seen += 1
        try:
            obj = json.loads(c) if isinstance(c, str) else c
        except Exception:
            shapes["unparseable"] += 1
            continue
        top = tuple(sorted(obj.keys()))[:6] if isinstance(obj, dict) else type(obj).__name__
        shapes[str(top)] += 1
        prompt = obj.get("prompt") if isinstance(obj, dict) else None
        wf = obj.get("workflow") if isinstance(obj, dict) else None
        if isinstance(prompt, dict):
            for node in prompt.values():
                if isinstance(node, dict):
                    classes[node.get("class_type")] += 1
        shapes["has_ui_workflow(nodes+links)" if isinstance(wf, dict) and "nodes" in wf else "no_ui_workflow"] += 1
    cursor = (d.get("metadata") or {}).get("nextCursor")
print("images with comfy field:", seen)
print("shapes:", shapes.most_common())
print("meta.workflow values:", wf_values.most_common(10))
print("node classes in comfy.prompt:", classes.most_common(25))
