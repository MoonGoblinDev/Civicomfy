// Settings: Civitai site, downloads, folders, content & safety, Hugging Face token. The Civitai
// API key lives under Accounts (B's view).
import { html, useEffect, useState } from "../html.js";
import { store, useStore, navigate, setPref, MAX_CONNECTIONS } from "../store.js";
import { getJson, postJson, fetchJson, errorText } from "../api.js";
import {
  ViewHeader, Card, Field, Segmented, Select, NumberInput, Checkbox, TextInput, Button, Badge, StatusDot, Callout, toast,
  confirm, Icon,
} from "../components/index.js";
import { NSFW_LEVELS, copyText } from "../lib/format.js";
import { useFolders, loadFolders } from "./discover/common.js";

function Row({ label, hint, children }) {
  return html`<div class="cv-row" style="align-items:flex-start;gap:16px;padding:6px 0">
    <div class="cv-col" style="gap:2px;flex:1;min-width:0"><span style="font-weight:500">${label}</span>
      ${hint ? html`<span class="cv-small cv-muted" style="line-height:1.5">${hint}</span>` : null}</div>
    <div style="flex-shrink:0;min-width:220px;display:flex;justify-content:flex-end">${children}</div>
  </div>`;
}

function save(key, value, label) {
  setPref(key, value).then(() => label && toast(`${label} saved`, "success", { duration: 1800 }))
    .catch((e) => toast(`Couldn't save: ${errorText(e)}`, "error"));
}

function CivitaiCard() {
  const prefs = useStore((s) => s.prefs);
  const account = useStore((s) => s.account);
  const hasAccounts = useStore((s) => (s.viewsReady || []).includes("accounts"));
  return html`<${Card} pad as="section" aria-label="Civitai">
    <div class="cv-row"><span class="cv-strong" style="font-size:15px">Civitai</span></div>
    <${Row} label="Site" hint="civitai.red has the full catalogue; civitai.com is Civitai's SFW site. Links from either (and civitai.green) work.">
      <${Segmented} label="Civitai site" value=${prefs.civitaiHost} onChange=${(v) => save("civitaiHost", v, "Civitai site")}
        options=${[{ value: "civitai.red", label: "civitai.red" }, { value: "civitai.com", label: "civitai.com" }]} />
    <//>
    <${Row} label="API key" hint="Saved on the ComfyUI server, never in the browser.">
      <div class="cv-row" style="gap:10px">
        ${account?.has_key ? html`<${StatusDot} tone="success">${account.user?.username || "Key saved"} ${account.key_hint ? html`<span class="cv-mono cv-muted">${account.key_hint}</span>` : null}<//>`
          : html`<${StatusDot} tone="warning">No key<//>`}
        <${Button} size="sm" iconRight="arrow-right" onClick=${() => navigate(hasAccounts ? "accounts" : "settings")} disabled=${!hasAccounts}>Accounts<//>
      </div>
    <//>
  <//>`;
}

function DownloadsCard({ folders }) {
  const prefs = useStore((s) => s.prefs);
  const list = folders?.folders || [];
  return html`<${Card} pad as="section" aria-label="Downloads">
    <span class="cv-strong" style="font-size:15px">Downloads</span>
    <${Row} label="Connections per file" hint="1 is the safest. More connections speed up big files on fast lines.">
      <${NumberInput} label="Connections per file" value=${prefs.numConnections} min=${1} max=${MAX_CONNECTIONS}
        onChange=${(v) => save("numConnections", v)} />
    <//>
    <${Row} label="Default folder" hint="Used when Civicomfy can't tell where a file belongs.">
      <${Select} value=${prefs.defaultModelType} options=${[...new Set([prefs.defaultModelType, ...list].filter(Boolean))]}
        onChange=${(v) => save("defaultModelType", v, "Default folder")} style="width:220px" />
    <//>
    <${Row} label="After starting a download" hint="Stay where you are (a notice links to Downloads), or jump to Downloads.">
      <${Checkbox} fg checked=${prefs.autoOpenDownloads} onChange=${(v) => save("autoOpenDownloads", v)} label="Open Downloads" />
    <//>
  <//>`;
}

const SOURCE_LABEL = { env: "Environment variable", comfyui: "ComfyUI user folder", plugin: "Plugin folder",
  setting: "Set below", comfyui_models: "ComfyUI's model folders" };

/** Where Civicomfy keeps things; on a cloud machine, whether each one outlives the container. */
function StorageCard({ info, error }) {
  if (error) return html`<${Card} pad as="section" aria-label="Storage"><span class="cv-strong" style="font-size:15px">Storage</span>
    <${Callout} tone="danger">${errorText(error)}<//><//>`;
  if (!info) return null;
  const vol = (v) => (v === true ? html`<${Badge} tone="success">On volume<//>` : v === false ? html`<${Badge} tone="warning">Container disk<//>` : null);
  const row = (label, path, source, onVol, note = null) => html`<div class="cvs-store-row">
      <span class="cvs-store-label">${label}</span>
      <span class="cvs-store-path cv-mono" title=${path || ""}><bdi>${path || "—"}</bdi></span>
      <span class="cvs-store-tags">${source ? html`<span class="cv-small cv-muted">${source}</span>` : null}${vol(onVol)}</span>
      ${note ? html`<span class="cv-small cv-muted cvs-store-note">${note}</span>` : null}
    </div>`;
  return html`<${Card} pad as="section" aria-label="Storage">
    <div class="cv-row"><span class="cv-strong" style="font-size:15px">Storage</span><span class="cv-spacer"></span>
      ${info.cloud ? html`<${Badge} tone="primary">${info.cloud}<//>` : null}</div>
    ${(info.warnings || []).map((w) => html`<${Callout} tone="warning" key=${w.code} title=${w.message}>${w.fix}<//>`)}
    <div class="cvs-store">
      ${row("Civicomfy data", info.data.path, info.data.source === "env" ? "CIVICOMFY_DATA_DIR" : SOURCE_LABEL[info.data.source], info.data.on_volume,
        "Spending limits, download history, the Create queue, folder settings and the Library index.")}
      ${row("Keys", info.keys.path, null, info.data.on_volume, "Your Civitai key and Hugging Face token: owner-only files, never served to a browser.")}
      ${row("Model downloads", info.models.path, info.models.source === "env" ? "CIVICOMFY_MODELS_DIR"
        : info.models.source === "setting" ? "Global root (Folders)" : "ComfyUI's model folders", info.models.on_volume)}
      ${row("Generated images", info.output.path, "ComfyUI output folder", info.output.on_volume)}
    </div>
    ${info.volumes?.length ? html`<span class="cv-small cv-muted">Volumes on this machine: <span class="cv-mono">${info.volumes.join(", ")}</span></span>` : null}
  <//>`;
}

// extra_model_paths.yaml section for a models folder: the usual subfolders, and is_default so downloads go there first.
const YAML_FOLDERS = ["checkpoints", "loras", "vae", "text_encoders", "diffusion_models", "clip_vision", "controlnet",
  "upscale_models", "embeddings"];
function yamlSnippet(path) {
  const p = path.trim() || "/path/to/models";
  const quoted = /^[\s"'&*!|>%@`#{}[\],?-]|[:#]\s|\s$|[:]$/.test(p) ? JSON.stringify(p) : p;
  return ["civicomfy:", `  base_path: ${quoted}`, "  is_default: true", ...YAML_FOLDERS.map((f) => `  ${f}: ${f}`)].join("\n");
}

/** Where downloads go. A folder is never set from a request path (ComfyUI has no login, so a path from a browser could
 * point anywhere): "Choose folder…" opens the system's folder dialog on ComfyUI's own computer, and otherwise the
 * folder is added on the server (extra_model_paths.yaml, CIVICOMFY_MODELS_DIR). */
function FoldersCard() {
  const [st, setSt] = useState(null);
  const [path, setPath] = useState("");
  const [choosing, setChoosing] = useState(false);
  const load = () => getJson("/civitai/global_root").then(setSt).catch(() => setSt({ error: true }));
  useEffect(() => { load(); }, []);
  const stop = async () => {
    if (!(await confirm({ title: "Stop using this folder?", message: "New downloads go to ComfyUI's model folders. Files already there stay where they are.", confirmLabel: "Stop using" }))) return;
    try {
      await postJson("/civitai/global_root/clear", {});
      await load();
      loadFolders(true);
      toast("Downloads go to ComfyUI's model folders again", "success");
    } catch (e) {
      toast(errorText(e), "error");
    }
  };
  const choose = async () => {
    setChoosing(true);
    try {
      const r = await postJson("/civicomfy/folders/choose", {});
      if (r?.cancelled) return;
      await load();
      loadFolders(true);
      toast(r.added ? `New downloads go to ${r.path}` : `${r.path} is already a models folder: new downloads go there`, "success");
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setChoosing(false);
    }
  };
  const copy = async (text) => {
    const ok = await copyText(text);
    toast(ok === false ? "Couldn't copy: select the text and copy it yourself." : "Copied", ok === false ? "error" : "success");
  };
  if (!st || st.error) return null;
  const yaml = st.extra_model_paths || {};
  const file = yaml.files?.[0] || yaml.default || "extra_model_paths.yaml";
  const snippet = yamlSnippet(path);
  const downloadsTo = (st.downloads_to || "").replace(/[\\/]checkpoints$/, "");
  const manual = html`
    <${Field} label=${st.can_choose_folder ? "Folder" : "Add a folder"} hint=${html`Add these lines to <span class="cv-mono">${file}</span>${yaml.files?.length ? "" : " (create the file if it isn't there)"}, then restart ComfyUI.
      ComfyUI and Civicomfy both use it, and new downloads go there first.`}>
      <${TextInput} mono value=${path} placeholder="/path/to/models" onChange=${setPath} aria-label="Folder for models" />
    <//>
    <pre class="cvs-mcp-snip cv-mono">${snippet}</pre>
    <div class="cv-row"><${Button} size="sm" variant="secondary" onClick=${() => copy(snippet)}>Copy<//>
      <span class="cv-small cv-muted" style="margin-left:8px">On a server or cloud Pod you can set <span class="cv-mono">CIVICOMFY_MODELS_DIR</span> instead.</span></div>`;
  return html`<${Card} pad as="section" aria-label="Folders">
    <span class="cv-strong" style="font-size:15px">Folders</span>
    ${st.source === "env" ? html`<${Callout} tone="info" title="Set by CIVICOMFY_MODELS_DIR">Downloads go to
      <span class="cv-mono">${st.global_root}</span>, and ComfyUI loads models from there too. Change the variable and restart ComfyUI to use another folder.<//>`
      : st.source === "setting" ? html`<div class="cv-row" style="gap:8px">
        <span class="cv-col cv-grow" style="gap:2px"><span>Downloads go to <span class="cv-mono">${st.global_root}</span></span>
          <span class="cv-small cv-muted">Set in an earlier version of Civicomfy.</span></span>
        <${Button} size="sm" variant="ghost" onClick=${stop}>Stop using<//></div>`
      : html`<span>Downloads go to <span class="cv-mono">${downloadsTo || "ComfyUI's model folders"}</span></span>`}
    ${st.can_choose_folder ? html`
      <div class="cv-row" style="gap:10px">
        <${Button} variant="secondary" icon="folder" busy=${choosing} onClick=${choose}>Choose folder…<//>
        <span class="cv-small cv-muted">${choosing ? "Pick a folder in the window that opened." : "Add a drive or folder for models. ComfyUI uses it too, without a restart."}</span>
      </div>
      <details class="cvs-manual"><summary class="cv-small cv-muted">Add it by hand</summary>
        <div class="cv-col" style="gap:10px;margin-top:10px">${manual}</div></details>` : manual}
  <//>`;
}

function ContentCard() {
  const prefs = useStore((s) => s.prefs);
  return html`<${Card} pad as="section" aria-label="Content and safety">
    <span class="cv-strong" style="font-size:15px">Content & safety</span>
    <${Row} label="Blur images rated" hint="Click a blurred image to show it. Applies to Discover, model pages and Gallery.">
      <${Select} value=${prefs.nsfwBlurMinLevel} options=${NSFW_LEVELS} onChange=${(v) => save("nsfwBlurMinLevel", Number(v))} style="width:220px" />
    <//>
    <${Row} label="Hide explicit models" hint="Discover starts at the R rating (hides X and XXX). You can still change Rating per search.">
      <${Checkbox} fg checked=${prefs.hideMature} onChange=${(v) => save("hideMature", v)} label="Hide X and above" />
    <//>
    <${Row} label="Results per page">
      <${NumberInput} label="Results per page" value=${prefs.searchLimit} min=${5} max=${100} step=${1} onChange=${(v) => save("searchLimit", v)} />
    <//>
  <//>`;
}

/** AI access: Civicomfy's MCP server (server/routes/Mcp.py) and how to connect an assistant to it. */
function McpCard() {
  const [st, setSt] = useState(null);
  const [busy, setBusy] = useState(false);
  const [client, setClient] = useState("claude-code");
  useEffect(() => { getJson("/civicomfy/mcp/settings").then(setSt).catch(() => setSt({ error: true })); }, []);
  if (!st) return null;
  if (st.error) return null;
  const copy = async (text, what) => {
    const ok = await copyText(text);
    toast(ok === false ? "Couldn't copy: select the text and copy it yourself." : `${what} copied`, ok === false ? "error" : "success");
  };
  const toggle = async (on) => {
    if (!on && !(await confirm({ title: "Turn off the access token?", message: "Any MCP client that can reach this ComfyUI can then use Civicomfy without one.", confirmLabel: "Turn off" }))) return;
    setBusy(true);
    try { setSt(await postJson("/civicomfy/mcp/settings", { require_token: on })); toast(on ? "Access token created" : "Access token turned off", "success"); }
    catch (e) { toast(errorText(e), "error"); }
    finally { setBusy(false); }
  };
  const token = st.token_required ? (st.token || "<your token>") : null;
  // X-Civicomfy-Token, not Authorization: a proxy in front of ComfyUI (Runpod's template) may want Authorization.
  // Behind a password proxy (Runpod's ComfyUI template: COMFYUI_PASSWORD), every request needs that password too.
  const proxyAuth = st.proxy_password_var ? `Bearer <your ${st.proxy_password_var}>` : null;
  const hdrs = [proxyAuth ? ["Authorization", proxyAuth] : null, token ? ["X-Civicomfy-Token", token] : null].filter(Boolean);
  const auth = hdrs.map(([k, v]) => ` --header "${k}: ${v}"`).join("");
  const header = hdrs.length ? `,\n      "headers": { ${hdrs.map(([k, v]) => `"${k}": "${v}"`).join(", ")} }` : "";
  const snippets = {
    "claude-code": { label: "Claude Code", text: `claude mcp add --transport http civicomfy ${st.url}${auth}` },
    cursor: { label: "Cursor / JSON config", text: `{\n  "mcpServers": {\n    "civicomfy": {\n      "url": "${st.url}"${header}\n    }\n  }\n}` },
    "claude-desktop": { label: "Claude Desktop", text: `{\n  "mcpServers": {\n    "civicomfy": {\n      "command": "npx",\n      "args": ["-y", "mcp-remote", "${st.url}"${hdrs.map(([k, v]) => `, "--header", "${k}: ${v}"`).join("")}]\n    }\n  }\n}` },
  };
  const snip = snippets[client];
  return html`<${Card} pad as="section" aria-label="AI access">
    <div class="cv-col" style="gap:2px">
      <span class="cv-strong" style="font-size:15px">AI access (MCP)</span>
      <span class="cv-muted">Let an AI assistant search, download and generate with Civicomfy on this machine: Claude, Cursor or any MCP client.
        It gets the same spending limits and Buzz confirmations as you.</span>
    </div>
    <${Field} label="Server address">
      <div class="cv-row" style="gap:8px"><span class="cv-mono cvs-mcp-url cv-grow">${st.url}</span>
        <${Button} size="sm" variant="secondary" onClick=${() => copy(st.url, "Address")}>Copy<//></div>
    <//>
    <div class="cv-col" style="gap:8px">
      <div class="cv-row" style="gap:8px"><span class="cv-label">Connect</span>
        <${Segmented} label="Client" value=${client} onChange=${setClient}
          options=${Object.entries(snippets).map(([value, x]) => ({ value, label: x.label }))} /></div>
      <pre class="cvs-mcp-snip cv-mono">${snip.text}</pre>
      <div class="cv-row"><${Button} size="sm" variant="secondary" onClick=${() => copy(snip.text, snip.label + " setup")}>Copy<//>
        <span class="cv-small cv-muted" style="margin-left:8px">An AI can also read <span class="cv-mono">/api/civicomfy/llms.txt</span> on this server.</span></div>
    </div>
    <div class="cv-col" style="gap:6px">
      ${st.token_source === "env" ? html`<${Callout} tone="info" title="Access token set by CIVICOMFY_MCP_TOKEN">Clients must send it as a Bearer token.<//>` : html`
        <${Checkbox} fg checked=${st.token_required} disabled=${busy} onChange=${toggle} label="Require an access token" />
        ${st.token_required ? html`<div class="cv-row" style="gap:8px"><span class="cv-mono cvs-mcp-url cv-grow">${st.token}</span>
          <${Button} size="sm" variant="secondary" onClick=${() => copy(st.token, "Token")}>Copy<//></div>` : null}`}
      ${st.proxy_password_var ? html`<span class="cv-small cv-muted">This ComfyUI is behind a password
        (<span class="cv-mono">${st.proxy_password_var}</span>): clients send it as <span class="cv-mono">Authorization: Bearer …</span>,
        which already keeps strangers out.</span>` : null}
      <span class="cvb-note cv-small cv-muted">${st.token_required
        ? "Clients without this token (in the X-Civicomfy-Token header) are refused. Turn it off and on again for a new one."
        : "Without a token, anything that can reach this ComfyUI can use it, as with the rest of ComfyUI. Turn it on for a cloud pod or a shared network."}</span>
    </div>
  <//>`;
}

function HuggingFaceCard() {
  const status = useStore((s) => s.hfToken);
  const canChange = useStore((s) => s.account?.can_change !== false);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  useEffect(() => {
    getJson("/civicomfy/hf/token").then((st) => store.set({ hfToken: st })).catch(() => {});
  }, []);
  const saveToken = async () => {
    setBusy(true);
    setError(null);
    try {
      const st = await postJson("/civicomfy/hf/token", { token: value.trim() });
      store.set({ hfToken: st });
      setValue("");
      toast("Hugging Face token saved on the server", "success");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!(await confirm({ title: "Remove the Hugging Face token?", message: "Gated and private repos stop working until you add a token again.", confirmLabel: "Remove", danger: true }))) return;
    try {
      store.set({ hfToken: await fetchJson("/civicomfy/hf/token", { method: "DELETE" }) });
      toast("Hugging Face token removed", "success");
    } catch (e) {
      toast(errorText(e), "error");
    }
  };
  const source = { stored: "Saved on this server", env: "From HF_TOKEN on the server", file: "From huggingface-cli login" }[status?.source];
  return html`<${Card} pad as="section" aria-label="Hugging Face">
    <div class="cv-row" style="gap:12px">
      <div style="width:40px;height:40px;border-radius:10px;background:color-mix(in srgb, var(--cv-warning) 18%, var(--cv-card));display:flex;align-items:center;justify-content:center;font-weight:700;color:var(--cv-warning)">HF</div>
      <div class="cv-col cv-grow" style="gap:2px"><span class="cv-strong" style="font-size:15px">Hugging Face</span>
        <span class="cv-muted">${status?.has_token ? html`${source} · <span class="cv-mono">${status.hint}</span> · gated repos you accepted are available`
          : "Public repos work without a token. Gated and private repos need a read token."}</span></div>
      ${status?.has_token ? html`<span class="cv-success-text cv-strong">Connected</span>` : null}
    </div>
    ${!canChange ? html`<${Callout} tone="info">Only the computer running ComfyUI can change tokens. Set HF_TOKEN on the server instead.<//>`
      : html`<div class="cv-row">
        <${TextInput} type="password" value=${value} onChange=${setValue} onEnter=${saveToken} aria-label="Hugging Face token"
          placeholder=${status?.source === "stored" ? "Paste a new token to replace it" : "Paste a Hugging Face read token (hf_…)"} aria-invalid=${error ? "true" : undefined} />
        <${Button} variant="primary" busy=${busy} disabled=${!value.trim()} onClick=${saveToken}>Save<//>
        ${status?.source === "stored" ? html`<${Button} variant="secondary" class="cv-btn--danger" onClick=${remove}>Remove<//>` : null}
      </div>
      ${error ? html`<span class="cv-small cv-danger-text" role="alert">${error}</span>` : null}
      <span class="cv-small cv-muted">Create one at <a href="https://huggingface.co/settings/tokens" target="_blank" rel="noopener noreferrer">huggingface.co/settings/tokens</a> (Read is enough). Or run <span class="cv-mono">hf auth login</span> on the server.</span>`}
  <//>`;
}

function AboutCard() {
  return html`<${Card} pad as="section" aria-label="About">
    <span class="cv-strong" style="font-size:15px">About</span>
    <span class="cv-muted" style="line-height:1.55">Civicomfy brings Civitai and Hugging Face into ComfyUI: find a model, get every file it needs, and have it land in the right folder.
      Independent and unofficial; not affiliated with Civitai, Hugging Face or Comfy Org.</span>
    <div class="cv-row cv-wrap"><${Button} size="sm" href="https://github.com/MoonGoblinDev/Civicomfy" iconRight="external">Project page<//>
      <${Button} size="sm" href="https://github.com/MoonGoblinDev/Civicomfy/issues" iconRight="external">Report a problem<//></div>
  <//>`;
}

function Settings() {
  const folders = useFolders();
  const [storage, setStorage] = useState({ info: null, error: null });
  useEffect(() => { getJson("/civicomfy/storage").then((info) => setStorage({ info, error: null })).catch((error) => setStorage({ info: null, error })); }, []);
  return html`<div class="cv-view">
    <${ViewHeader} title="Settings" actions=${html`<span class="cv-muted cv-small">Changes save as you make them.</span>`} />
    <div class="cv-scroll"><div class="cv-body">
      <${CivitaiCard} />
      <${DownloadsCard} folders=${folders} />
      <${StorageCard} info=${storage.info} error=${storage.error} />
      <${FoldersCard} />
      <${ContentCard} />
      <${HuggingFaceCard} />
      <${McpCard} />
      <${AboutCard} />
    </div></div>
  </div>`;
}

export default { id: "settings", label: "Settings", icon: "settings", order: 7, component: Settings };
