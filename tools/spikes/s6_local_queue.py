"""Spike S6: queue a tiny graph in a running ComfyUI, tag it, and follow its events over the websocket.

Graph: EmptyImage -> PreviewImage (no models, writes only to ComfyUI's temp folder).
"""
import asyncio
import json
import sys
import uuid

import aiohttp

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8188"


async def main():
    client_id = f"civicomfy-spike-{uuid.uuid4().hex[:8]}"
    graph = {
        "1": {"class_type": "EmptyImage", "inputs": {"width": 64, "height": 64, "batch_size": 1, "color": 0}},
        "2": {"class_type": "PreviewImage", "inputs": {"images": ["1", 0]}},
    }
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(f"{BASE.replace('http', 'ws')}/ws?clientId={client_id}") as ws:
            body = {"prompt": graph, "client_id": client_id,
                    "extra_data": {"civicomfy_job": "spike-job-1"}}
            async with s.post(f"{BASE}/prompt", json=body) as r:
                res = await r.json()
                print("POST /prompt ->", r.status, res)
            pid = res.get("prompt_id")
            events = []
            try:
                while True:
                    msg = await asyncio.wait_for(ws.receive(), timeout=20)
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        continue
                    d = json.loads(msg.data)
                    t = d.get("type")
                    data = d.get("data", {})
                    if data.get("prompt_id") not in (None, pid):
                        continue
                    events.append((t, sorted(data.keys())))
                    if t in ("execution_success", "execution_error", "execution_interrupted"):
                        break
            except asyncio.TimeoutError:
                events.append(("timeout", []))
            for e in events:
                print("ws:", e)
        async with s.get(f"{BASE}/history/{pid}") as r:
            h = (await r.json()).get(pid, {})
            prompt_entry = h.get("prompt", [])
            extra = prompt_entry[3] if len(prompt_entry) > 3 else None
            print("history status:", (h.get("status") or {}).get("status_str"))
            print("history keeps extra_data.civicomfy_job:", isinstance(extra, dict) and extra.get("civicomfy_job"))
            print("outputs:", json.dumps(h.get("outputs", {}))[:300])
        async with s.get(f"{BASE}/system_stats") as r:
            st = await r.json()
            dev = (st.get("devices") or [{}])[0]
            print("system_stats device:", dev.get("type"), "vram_total:", dev.get("vram_total"), "vram_free:", dev.get("vram_free"))


asyncio.run(main())
