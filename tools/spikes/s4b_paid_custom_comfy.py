"""Spike S4b: ONE small paid customComfy run (EmptyImage -> SaveImage) to see a real result and billing.

Submits through /v2/consumer/workflows (wait=0), polls, and cancels if it isn't done after 30 s of processing.
"""
import json
import os
import pathlib
import time

import requests

KEY = os.environ.get("CIVITAI_API_KEY") or (pathlib.Path.home() / ".config/civicomfy/spike.key").read_text().strip()
H = {"Authorization": f"Bearer {KEY}", "User-Agent": "Civicomfy-spike/0.1", "Content-Type": "application/json"}
O = "https://orchestration.civitai.com/v2/consumer"
step = {"$type": "customComfy", "input": {
    "resources": ["urn:air:sd1:checkpoint:civitai:4384@128713"], "trace": "logs",
    "workflow": {"1": {"class_type": "EmptyImage", "inputs": {"width": 512, "height": 512, "batch_size": 1, "color": 2050356}},
                 "2": {"class_type": "EmptyImage", "inputs": {"width": 256, "height": 320, "batch_size": 1, "color": 15779898}},
                 "3": {"class_type": "SolidMask", "inputs": {"value": 1.0, "width": 256, "height": 320}},
                 "4": {"class_type": "ImageCompositeMasked", "inputs": {"destination": ["1", 0], "source": ["2", 0], "x": 128, "y": 96,
                                                                         "resize_source": False, "mask": ["3", 0]}},
                 "5": {"class_type": "SaveImage", "inputs": {"images": ["4", 0], "filename_prefix": "civicomfy_spike"}}}}}
body = {"steps": [step], "tags": ["civicomfy-spike"]}


def safe(t):
    return t.replace(KEY, "<key>")


w = requests.post(f"{O}/workflows", params={"whatif": "true"}, json=body, headers=H, timeout=60)
print("whatif:", w.status_code, safe(json.dumps((w.json() if w.ok else {}).get("transactions")) if w.ok else w.text[:300]))
r = requests.post(f"{O}/workflows", params={"wait": 0}, json=body, headers=H, timeout=60)
print("submit:", r.status_code)
if not r.ok:
    print(safe(r.text[:600]))
    raise SystemExit
wf = r.json()
wid = wf["id"]
print("workflow id:", wid, "status:", wf.get("status"), "transactions:", json.dumps(wf.get("transactions")))
started = None
t0 = time.time()
while True:
    time.sleep(3)
    g = requests.get(f"{O}/workflows/{wid}", headers=H, timeout=60).json()
    st = g.get("status")
    if st == "processing" and started is None:
        started = time.time()
    print(f"t+{int(time.time()-t0)}s status={st}")
    if st in ("succeeded", "failed", "expired", "canceled"):
        break
    if (started and time.time() - started > 30) or time.time() - t0 > 240:
        c = requests.patch(f"{O}/workflows/{wid}", json=[{"op": "replace", "path": "/status", "value": "canceled"}],
                           headers={**H, "Content-Type": "application/json-patch+json"}, timeout=60)
        print("cancel requested:", c.status_code, safe(c.text[:200]))
start_wait = time.time()
out = g["steps"][0].get("output") or {}
print("final status:", g.get("status"))
print("transactions:", json.dumps(g.get("transactions")))
print("usage:", json.dumps(out.get("usage")))
print("blobs:", [{k: b.get(k) for k in ("id", "type", "available", "width", "height")} for b in out.get("blobs", [])])
print("blob url host:", [(b.get("url") or "")[:60] for b in out.get("blobs", [])])
print("traceUrl present:", bool(out.get("traceUrl")))
import io
from PIL import Image
for i in range(16):  # wait up to ~4 minutes for the output to become available
    g = requests.get(f"{O}/workflows/{wid}", headers=H, timeout=60).json()
    b = g["steps"][0]["output"]["blobs"][0]
    if b.get("available"):
        d = requests.get(b["url"], timeout=30)
        im = Image.open(io.BytesIO(d.content))
        print(f"output available after ~{i*15}s: {d.status_code} {im.format} {im.size} chunks={sorted(getattr(im, 'text', {}).keys())}")
        im.save(str(pathlib.Path.home() / ".config/civicomfy/spike_output.png"))
        break
    time.sleep(15)
else:
    print("output still not available after ~4 minutes")
