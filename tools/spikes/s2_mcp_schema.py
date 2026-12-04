"""Spike S2a: talk to Civitai's site MCP (Streamable HTTP JSON-RPC) from plain Python.

Without a key: initialize + tools/list, and print the input schemas of the tools Civicomfy needs.
With CIVITAI_API_KEY (or ~/.config/civicomfy/spike.key): also call whoami (read-only).
"""
import json
import os
import pathlib

import requests

URL = "https://mcp.civitai.com/mcp"
WANT = ["create_post", "upload_image", "publish_post", "delete_post", "toggle_favorite_model",
        "add_to_collection", "search_images", "get_image", "whoami"]


def load_key():
    k = os.environ.get("CIVITAI_API_KEY")
    p = pathlib.Path.home() / ".config/civicomfy/spike.key"
    if not k and p.exists():
        k = p.read_text().strip()
    return k or None


class MCP:
    def __init__(self, key=None):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": "Civicomfy-spike/0.1", "Content-Type": "application/json",
                               "Accept": "application/json, text/event-stream"})
        if key:
            self.s.headers["Authorization"] = f"Bearer {key}"
        self.id = 0

    def _parse(self, r):
        ct = r.headers.get("content-type", "")
        if "text/event-stream" in ct:
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    return json.loads(line[5:].strip())
            return None
        return r.json() if r.text else None

    def rpc(self, method, params=None, notify=False):
        body = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            self.id += 1
            body["id"] = self.id
        r = self.s.post(URL, json=body, timeout=60)
        sid = r.headers.get("mcp-session-id")
        if sid:
            self.s.headers["Mcp-Session-Id"] = sid
        if r.status_code >= 400:
            return {"http_error": r.status_code, "body": r.text[:300]}
        return None if notify else self._parse(r)


def main():
    key = load_key()
    m = MCP(key)
    init = m.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "civicomfy-spike", "version": "0.1"}})
    print("initialize:", json.dumps(init)[:300])
    m.rpc("notifications/initialized", notify=True)
    tl = m.rpc("tools/list", {})
    tools = (tl or {}).get("result", {}).get("tools", [])
    print("tool count:", len(tools))
    by = {t["name"]: t for t in tools}
    for name in WANT:
        t = by.get(name)
        if not t:
            print(f"\n## {name}: NOT LISTED")
            continue
        print(f"\n## {name}\n{t.get('description', '')[:400]}")
        print(json.dumps(t.get("inputSchema", {}), indent=1)[:2500])
    if key:
        r = m.rpc("tools/call", {"name": "whoami", "arguments": {}})
        txt = json.dumps(r)
        print("\nwhoami ok:", "error" not in txt.lower()[:200], "| fields:", txt[:200].replace(key, "<key>"))
    else:
        print("\n(no key: whoami skipped)")


if __name__ == "__main__":
    main()
