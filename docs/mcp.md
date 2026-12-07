# Use Civicomfy from an AI assistant (MCP)

Civicomfy is an [MCP](https://modelcontextprotocol.io) server, so Claude, Cursor or any MCP client can use it to find
models, download them with everything they need, generate images, and read the prompts and models behind Civitai
images. It runs inside ComfyUI, so it works the same on your own computer and on a cloud pod: there's nothing else to
install or start.

## Connect

The address is your ComfyUI's address plus `/api/civicomfy/mcp`:

- this computer: `http://127.0.0.1:8188/api/civicomfy/mcp`
- a RunPod pod: `https://<pod-id>-8188.proxy.runpod.net/api/civicomfy/mcp`

Civicomfy → **Settings → AI access (MCP)** shows yours, with setup you can copy for each client.

**Claude Code**

```
claude mcp add --transport http civicomfy http://127.0.0.1:8188/api/civicomfy/mcp
```

**Cursor**, and other clients configured with JSON:

```json
{ "mcpServers": { "civicomfy": { "url": "http://127.0.0.1:8188/api/civicomfy/mcp" } } }
```

**Claude Desktop** (through `mcp-remote`):

```json
{ "mcpServers": { "civicomfy": { "command": "npx", "args": ["-y", "mcp-remote", "http://127.0.0.1:8188/api/civicomfy/mcp"] } } }
```

With an access token (below), add the header `X-Civicomfy-Token: <token>`: `--header "X-Civicomfy-Token: …"` for
Claude Code, `"headers": {"X-Civicomfy-Token": "…"}` in JSON, `"--header", "X-Civicomfy-Token: …"` for `mcp-remote`.
(`Authorization: Bearer <token>` works too, when nothing in front of ComfyUI needs that header.)

**Runpod's ComfyUI template** puts a password in front of ComfyUI: every request needs
`Authorization: Bearer <COMFYUI_PASSWORD>`. Send that header from your MCP client; it already keeps strangers out, so a
Civicomfy token is optional there (if you add one, send it as `X-Civicomfy-Token`). For Claude Code:

```
claude mcp add --transport http civicomfy https://<pod-id>-8188.proxy.runpod.net/api/civicomfy/mcp \
  --header "Authorization: Bearer <COMFYUI_PASSWORD>"
```

An assistant can also read `/api/civicomfy/llms.txt` on your ComfyUI for a summary of the tools.

## Tools

| Tool | What it does |
|---|---|
| `search_models` | Search Civitai or Hugging Face. |
| `get_model` | A Civitai model's versions, files, trigger words and access limits. |
| `get_requirements` | The text encoders, VAE and LoRAs a version needs, and whether they're installed. |
| `download_model` | Download a version with what it needs; skips what's installed. |
| `download_status` | Downloads running, waiting and recently finished. |
| `list_installed` | Model files on this machine, with what Civitai knows about them. |
| `list_ecosystems` | The model families Create can run, where, and their sizes and settings. |
| `estimate_cost` | What a run on Civitai would cost in Buzz (free check), and your balance. |
| `generate_image` | Generate here (free) or on Civitai (Buzz). |
| `get_job` | A run's progress; when done, its images (the assistant sees them) and links. |
| `search_images` | Civitai images with their prompts. |
| `get_image_info` | An image's prompt, settings and the models and LoRAs behind it. |
| `check_workflow` | A ComfyUI workflow's missing models and where to get them. |
| `account_status` | Whether a Civitai key is set and what it allows, Buzz balance, spending limits. |

## What an assistant can't do without you

- **Spend Buzz over your limit.** Your limits (Accounts → Spending Buzz) apply. A run over your "ask first" amount
  comes back as `needs_confirmation`, and only starts when the assistant calls again with `confirm_spend`; tell it
  whether you agree. The daily cap can't be passed.
- **Download models for a run.** If a local run needs files you don't have, `generate_image` returns the list and total
  size (`needs_downloads`) instead of starting; it downloads only when called again with `allow_downloads`.
  (`download_model` downloads when asked to, since that's what it's for.)
- **See your keys.** No tool returns your Civitai key or Hugging Face token.

## Access token

Like the rest of ComfyUI, the MCP server is open to anything that can reach your ComfyUI. Turn on **Require an access
token** in Settings → AI access (or set `CIVICOMFY_MCP_TOKEN` on the server) and clients must send it
(`X-Civicomfy-Token`). Do this on a
cloud pod or a shared network. Requests from a web page on another site are always refused.
