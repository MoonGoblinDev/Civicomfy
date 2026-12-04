// Settings: Civitai site, downloads, folders (global root), content & safety, Hugging Face token. The Civitai
// API key lives under Accounts (B's view).
import { html, useEffect, useState } from "../html.js";
import { store, useStore, navigate, setPref, MAX_CONNECTIONS } from "../store.js";
import { getJson, postJson, fetchJson, errorText } from "../api.js";
import {
  ViewHeader, Card, Field, Segmented, Select, NumberInput, Checkbox, TextInput, Button, Badge, StatusDot, Callout, toast,
  confirm, Icon,
} from "../components/index.js";
import { NSFW_LEVELS } from "../lib/format.js";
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

function FoldersCard() {
  const [root, setRoot] = useState({ value: "", saved: "", loading: true, busy: false });
  useEffect(() => {
    getJson("/civitai/global_root").then((r) => setRoot({ value: r?.global_root || "", saved: r?.global_root || "", loading: false, busy: false }))
      .catch(() => setRoot((x) => ({ ...x, loading: false })));
  }, []);
  const set = async () => {
    const path = root.value.trim();
    if (!path) return;
    setRoot((x) => ({ ...x, busy: true }));
    try {
      const r = await postJson("/civitai/global_root", { path });
      setRoot({ value: r.global_root || path, saved: r.global_root || path, loading: false, busy: false });
      loadFolders(true);
      toast(`Models now go to ${r.global_root || path}`, "success");
    } catch (e) {
      setRoot((x) => ({ ...x, busy: false }));
      toast(errorText(e), "error");
    }
  };
  const clear = async () => {
    if (!(await confirm({ title: "Use ComfyUI's folders again?", message: "New downloads go to ComfyUI's own model folders. Files already in the global root stay there.", confirmLabel: "Clear global root" }))) return;
    try {
      await postJson("/civitai/global_root/clear", {});
      setRoot({ value: "", saved: "", loading: false, busy: false });
      loadFolders(true);
      toast("Downloads go to ComfyUI's model folders again", "success");
    } catch (e) {
      toast(errorText(e), "error");
    }
  };
  return html`<${Card} pad as="section" aria-label="Folders">
    <span class="cv-strong" style="font-size:15px">Folders</span>
    <${Field} label="Global root" hint=${html`Optional. When set, downloads go to <span class="cv-mono">${"<global root>/<folder>"}</span> (e.g. …/loras) instead of ComfyUI's models folder. Saved on the server.`}>
      <${TextInput} mono value=${root.value} placeholder=${root.loading ? "Loading…" : "/path/to/models"} onChange=${(value) => setRoot((x) => ({ ...x, value }))}
        onEnter=${set} disabled=${root.loading} />
    <//>
    <div class="cv-row">
      <${Button} variant="secondary" busy=${root.busy} disabled=${!root.value.trim() || root.value.trim() === root.saved} onClick=${set}>Set global root<//>
      ${root.saved ? html`<${Button} variant="ghost" onClick=${clear}>Clear<//>` : null}
      <span class="cv-spacer"></span>
      ${root.saved ? html`<${Badge} tone="primary">In use<//>` : html`<span class="cv-small cv-muted">Using ComfyUI's model folders</span>`}
    </div>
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
  return html`<div class="cv-view">
    <${ViewHeader} title="Settings" actions=${html`<span class="cv-muted cv-small">Changes save as you make them.</span>`} />
    <div class="cv-scroll"><div class="cv-body" style="max-width:860px">
      <${CivitaiCard} />
      <${DownloadsCard} folders=${folders} />
      <${FoldersCard} />
      <${ContentCard} />
      <${HuggingFaceCard} />
      <${AboutCard} />
    </div></div>
  </div>`;
}

export default { id: "settings", label: "Settings", icon: "settings", order: 7, component: Settings };
