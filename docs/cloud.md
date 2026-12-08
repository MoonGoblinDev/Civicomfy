# Civicomfy on a cloud GPU (RunPod, Vast.ai, Modal)

Civicomfy runs inside ComfyUI, so it works wherever ComfyUI does. On a rented GPU, two things need a moment of
setup: **where things are stored** (so a new container doesn't start from zero) and **who can open your pod**.

## Runpod's ComfyUI template

Runpod's official ComfyUI template keeps ComfyUI on the pod's volume (`/workspace/runpod-slim/ComfyUI`), so models,
Civicomfy's data and keys, and outputs all persist with no extra settings: Settings → Storage shows each on *On
volume*. If it ships Civicomfy 1.x, update it to 2.0 in ComfyUI-Manager (or run `git pull` in
`custom_nodes/Civicomfy`) and restart ComfyUI.

It puts a password in front of ComfyUI (`COMFYUI_PASSWORD`, set when you deploy): sign in with it in the browser, and
send `Authorization: Bearer <COMFYUI_PASSWORD>` from an MCP client (see [mcp.md](mcp.md)).

## 1. Keep your data on the volume

A cloud container's own disk disappears when the container is replaced. Anything you want to keep must be on the
**persistent volume** (RunPod: Network Volume or `/workspace`; Vast.ai: the instance volume; Modal: a `Volume`).

Civicomfy stores two kinds of things:

| What | Where by default | Set this to keep it on a volume |
|---|---|---|
| Downloaded models | ComfyUI's model folders | `CIVICOMFY_MODELS_DIR=/workspace/models` |
| Keys, spending limits, download history, Create queue, folder settings, Library index | ComfyUI's `user/__civicomfy` | `CIVICOMFY_DATA_DIR=/workspace/civicomfy` |

Generated images are saved by ComfyUI itself: start it with `--output-directory /workspace/output`.

Set the variables in your pod or template's environment settings, then restart ComfyUI. Civicomfy moves files it
already had into the new data folder the first time it starts.

**If ComfyUI itself is installed on the volume** (common RunPod templates put it in `/workspace/ComfyUI`),
everything already persists and you don't need these variables.

`CIVICOMFY_MODELS_DIR` is also added to ComfyUI's own model folders when ComfyUI starts, so its loaders list
everything Civicomfy downloads there.

**Models already on a volume through `extra_model_paths.yaml`:** on a recognised cloud machine (RunPod, Vast.ai,
Modal, or `CIVICOMFY_CLOUD=1`), Civicomfy downloads into the folder on the volume rather than ComfyUI's own
`models/` folder. `CIVICOMFY_MODELS_DIR` always wins if set.

**Check it:** Civicomfy → Settings → **Storage** shows where each thing goes, and on a cloud machine marks each one
*On volume* or *Container disk*, with a warning and the variable to set for anything that would be lost.

### Example: RunPod

Environment variables on the pod or template:

```
CIVICOMFY_DATA_DIR=/workspace/civicomfy
CIVICOMFY_MODELS_DIR=/workspace/models
```

### Example: Modal

```python
vol = modal.Volume.from_name("comfy-data", create_if_missing=True)

@app.function(gpu="L40S", volumes={"/data": vol},
              secrets=[modal.Secret.from_dict({"CIVICOMFY_DATA_DIR": "/data/civicomfy",
                                               "CIVICOMFY_MODELS_DIR": "/data/models"})])
@modal.web_server(8188)
def ui():
    subprocess.Popen("comfy launch -- --listen 0.0.0.0 --port 8188 --output-directory /data/output", shell=True)
```

Modal containers stop when idle; Civicomfy is an interactive panel, so run ComfyUI as a long-lived `web_server`
like above, and call `vol.commit()` (or let Modal commit on shutdown) so downloads are kept.

### Several Pods on one volume

Several Pods can share one network volume and one data folder at the same time:

- **Spending adds up.** Every Civitai run, from any Pod, counts toward the same daily cap.
- **Keys and limits are shared.** A key or limit you change on one Pod applies to all of them.
- **Each Pod shows its own work.** Create and Downloads list what that Pod started. A Pod never touches another
  running Pod's jobs or downloads. When a Pod is stopped, the next one to start takes its unfinished work over.
- **A file is downloaded once.** If another Pod is already downloading the same file to the same place, the
  download stops with a message; retry it when the other one is done.

Each ComfyUI is identified by its Pod id (or hostname) and port, and marks itself as running in the data folder's
`instances` folder every minute. A Pod that hasn't done so for 3 minutes counts as stopped. If two ComfyUIs would
get the same name (say, two containers with the same hostname and port), give each one a different
`CIVICOMFY_INSTANCE_ID`.

Two Pods that both start a Civitai run at the same moment can each pass the daily cap check, so the cap can be
passed by one run per Pod.

## 2. Add your keys

Open Civicomfy → **Accounts** in the browser and paste your Civitai API key and Hugging Face token, exactly like on
your own computer. They're saved on the pod (in the data folder above), as owner-only files that are never sent back
to a browser and that ComfyUI never serves.

You can also set them as environment variables instead: `CIVITAI_API_KEY` and `HF_TOKEN`. A key saved in Accounts
takes precedence.

What a key may do (download, bookmarks, spend Buzz, post) is set on Civitai, in the key's permissions. Civicomfy's
own limits (Accounts → *Spending Buzz*: ask before runs over N Buzz, a daily cap) apply on top.

## 3. Who can open your pod

**ComfyUI has no login.** Anyone who has your pod's address can use it: run workflows, install custom nodes, and use
the keys you saved, including spending Buzz up to your limits. That's true of ComfyUI itself, not just Civicomfy.

- Don't share the pod's URL. RunPod's proxy URLs and Vast's open ports are reachable by anyone who has them.
- Prefer access that needs a login or a tunnel: Vast/RunPod SSH port forwarding, Tailscale, Cloudflare Access, or
  a proxy with authentication in front of ComfyUI.
- Give the key only the permissions you need, and keep a daily Buzz cap.
- Stop the pod when you're done.
