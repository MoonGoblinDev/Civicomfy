"""Spike S2c: upload a ComfyUI PNG, create a DRAFT post, read back what Civitai parsed, then delete the post.

Writes to the key owner's Civitai account (a draft only), and always deletes it at the end.
"""
import base64
import json
import sys
import time

sys.path.insert(0, "tools/spikes")
from s2_mcp_schema import MCP, load_key  # noqa: E402

PNG = sys.argv[1]
key = load_key()
m = MCP(key)
m.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "civicomfy-spike", "version": "0.1"}})
m.rpc("notifications/initialized", notify=True)


def call(name, args):
    r = m.rpc("tools/call", {"name": name, "arguments": args})
    res = (r or {}).get("result") or {}
    text = " ".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
    return res.get("structuredContent"), text.replace(key, "<key>"), res.get("isError"), r


post_id = None
try:
    data = base64.b64encode(open(PNG, "rb").read()).decode()
    sc, text, err, raw = call("upload_image", {"data": data})
    print("upload_image:", "error" if err else "ok", "|", (json.dumps(sc) if sc else text)[:300])
    uuid = (sc or {}).get("uuid") or (sc or {}).get("id")
    if not uuid:
        sys.exit("no uuid; stopping")
    sc, text, err, raw = call("create_post", {"title": "Civicomfy test (draft, deleted right after)",
                                              "images": [{"uuid": uuid, "width": 512, "height": 512}], "publish": False})
    print("create_post:", "error" if err else "ok", "|", (json.dumps(sc) if sc else text)[:400])
    post_id = (sc or {}).get("id") or (sc or {}).get("postId") or ((sc or {}).get("post") or {}).get("id")
    if not post_id:
        sys.exit("no post id")
    image_id = ((sc or {}).get("imageIds") or [None])[0]
    for attempt in range(12):
        time.sleep(10)
        if image_id:
            isc, itext, ierr, iraw = call("get_image", {"ids": [image_id]})
            blob = json.dumps(isc) if isc else itext
            meta = None
            if isc:
                items = isc.get("images") or isc.get("items") or (isc if isinstance(isc, list) else [])
                if items:
                    meta = items[0].get("meta")
            has_prompt = "lighthouse" in blob
            has_comfy = '"comfy"' in blob or "comfy" in blob.lower()
            has_res = any(w in blob for w in ("civitaiResources", "resources", "128078", "101055"))
            print(f"t+{(attempt+1)*10}s image {image_id}: prompt parsed={has_prompt} comfy field={has_comfy} resource refs={has_res}")
            if has_prompt or attempt == 11:
                print("get_image structured keys:", sorted((isc or {}).keys()) if isinstance(isc, dict) else type(isc).__name__)
                print("meta keys:", sorted(meta.keys()) if isinstance(meta, dict) else meta)
                print("excerpt:", blob[:900])
                break
        else:
            print(f"t+{(attempt+1)*10}s: no image id yet | {(json.dumps(sc) if sc else text)[:200]}")
finally:
    if post_id:
        sc, text, err, raw = call("delete_post", {"id": post_id})
        print("delete_post:", "error" if err else "ok", "|", (json.dumps(sc) if sc else text)[:200])
        sc, text, err, raw = call("get_post", {"id": post_id})
        print("get_post after delete:", "error/not found" if err or "not found" in text.lower() else "STILL THERE", "|", text[:150])
