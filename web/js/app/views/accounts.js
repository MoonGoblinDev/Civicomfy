// Accounts (session B): the Civitai API key, what it can do, Buzz, bookmarks, Vault, spending limits, Hugging Face.
// The key itself never reaches the browser: the server answers with a hint ("••••3f9a") and what the key may do.
import { html, useState, useEffect, useCallback } from "../html.js";
import {
  ViewHeader, Button, Card, Callout, Checkbox, Field, TextInput, Skeleton, Spinner, StatusDot, toast, confirm,
} from "../components/index.js";
import { store, useStore, navigate } from "../store.js";
import { getJson, postJson, fetchJson, errorText } from "../api.js";
import { formatBytes, formatCount, timeAgo } from "../lib/format.js";
import { ensureStyles, tierLabel, secs, API_KEYS_URL, scopeFix } from "./account/shared.js";

const STATE = {
  allowed: { tone: "success", label: "Allowed", color: "var(--cv-success)" },
  denied: { tone: "danger", label: "Not allowed", color: "var(--cv-destructive)" },
  unknown: { tone: "muted", label: "Not checked yet", color: "var(--cv-muted-fg)" },
};

function combine(...states) {
  if (states.some((s) => s === "denied")) return "denied";
  if (states.every((s) => s === "allowed")) return "allowed";
  return "unknown";
}

// ---------------------------------------------------------------------------------------------------------------
// The key form (no key yet, or replacing one)
// ---------------------------------------------------------------------------------------------------------------
function KeyForm({ onSaved, onCancel = null, locked = false }) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const save = async () => {
    if (!value.trim()) {
      setError("Paste your Civitai API key first.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const status = await postJson("/civicomfy/auth/key", { key: value });
      setValue("");
      onSaved(status);
      toast(status?.user?.username ? `Connected as ${status.user.username}` : "API key saved", "success");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return html`<div class="cv-col" style="gap:6px">
    <div class="cv-row">
      <${TextInput} type="password" value=${value} onChange=${(v) => { setValue(v); setError(null); }} onEnter=${save}
        aria-label="Civitai API key" placeholder="Paste your Civitai API key" class="cv-grow" disabled=${locked}
        autoFocus=${!!onCancel} aria-invalid=${error ? "true" : undefined} />
      <${Button} variant="primary" busy=${busy} onClick=${save} disabled=${locked}>Save and check<//>
      ${onCancel ? html`<${Button} variant="ghost" onClick=${onCancel} disabled=${busy}>Cancel<//>` : null}
    </div>
    ${error ? html`<span class="cv-small cv-danger-text" role="alert">${error}</span>` : null}
  </div>`;
}

function NoKey({ onSaved, locked }) {
  return html`
    <div class="cv-col" style="gap:4px">
      <span class="cvb-h2">Connect your Civitai account</span>
      <span class="cvb-lead" style="line-height:1.5">A Civitai API key unlocks login-only and purchased models, your
        bookmarks and Vault, generating on Civitai, and posting.</span>
    </div>
    <ol class="cvb-steps">
      <li>Open <a href=${API_KEYS_URL} target="_blank" rel="noopener noreferrer">civitai.com/user/account</a>${" → "}<b>API Keys</b>${" → "}<b>Add API key</b>, and name it “Civicomfy”.</li>
      <li>Give it full access, or at least what you'll use: models, collections, Buzz, AI services, media.</li>
      <li>Paste it here. Civitai shows a key only once.</li>
    </ol>
    <${KeyForm} onSaved=${onSaved} locked=${locked} />
    <span class="cvb-note">Running ComfyUI on RunPod or a server? You can set <span class="cv-mono">CIVITAI_API_KEY</span> there instead.</span>`;
}

// ---------------------------------------------------------------------------------------------------------------
// Key saved
// ---------------------------------------------------------------------------------------------------------------
function BuzzTile({ buzz, cap }) {
  let body;
  if (cap === "denied") {
    body = html`<span class="cv-small cv-danger-text">Not allowed for this key</span>`;
  } else if (!buzz) {
    body = html`<${Skeleton} width=${90} height=${18} />`;
  } else if (!buzz.available) {
    body = html`<span class="cv-mono cvb-tile-value cv-muted">—</span><span class="cv-tiny cv-muted">Civitai didn't share the balance right now</span>`;
  } else {
    const parts = [
      ["blue", "Blue", "var(--cv-primary)"],
      ["yellow", "Yellow", "var(--cv-warning)"],
      ["green", "Green", "var(--cv-success)"],
    ];
    body = html`<span class="cv-mono cvb-tile-value" title=${`${buzz.total} Buzz`}>${formatCount(buzz.total)}</span>
      <span class="cvb-buzz">${parts.map(([k, label, color]) => html`<span key=${k} title=${`${label} Buzz`}>
        <span class="cvb-buzz-dot" style=${`background:${color}`}></span>${label} <span class="cv-mono" style="color:var(--cv-fg)">${formatCount(buzz[k] || 0)}</span></span>`)}</span>`;
  }
  return html`<div class="cvb-tile"><span class="cv-label">Buzz</span>${body}</div>`;
}

function VaultTile({ vault, cap }) {
  let body;
  if (cap === "denied") body = html`<span class="cv-small cv-danger-text">Not allowed for this key</span>`;
  else if (vault === undefined) body = html`<${Skeleton} width=${110} height=${18} />`;
  else if (!vault || vault.error) body = html`<span class="cv-small cv-muted">${vault?.error || "Couldn't load the Vault"}</span>`;
  else if (!vault.member) {
    body = html`<span class="cv-small cv-muted">For Civitai members</span>
      <a class="cvb-link cv-small" href="https://civitai.com/pricing" target="_blank" rel="noopener noreferrer">See membership →</a>`;
  } else {
    body = html`<span class="cv-mono cvb-tile-value">${formatBytes((vault.used_kb || 0) * 1024)} / ${formatBytes((vault.total_kb || 0) * 1024)}</span>
      <button type="button" class="cvb-tile-link cv-small" style="font-size:12px" onClick=${() => navigate("bookmarks", { tab: "vault" })}>Open Vault →</button>`;
  }
  return html`<div class="cvb-tile"><span class="cv-label">Vault</span>${body}</div>`;
}

function CapabilityRow({ name, state, fix, unknownLabel }) {
  const st = STATE[state] || STATE.unknown;
  const label = state === "unknown" && unknownLabel ? unknownLabel : st.label;
  return html`<div class="cvb-cap">
    <div class="cvb-cap-row">
      <span class="cv-dot" style=${`background:${st.color}`} aria-hidden="true"></span>
      <span class="cv-grow">${name}</span>
      <span class="cvb-cap-state" style=${`color:${st.color}`}>${label}</span>
    </div>
    ${state === "denied" && fix ? html`<div class="cvb-cap-fix">${fix}
      <a class="cvb-link" href=${API_KEYS_URL} target="_blank" rel="noopener noreferrer" style="margin-left:6px">Open API keys →</a></div>` : null}
  </div>`;
}

function Capabilities({ caps }) {
  const rows = [
    { name: "See your profile and membership", state: caps.profile || "allowed" },
    { name: "Download login-only and purchased models", state: caps.download, fix: scopeFix("download") },
    { name: "Read your bookmarks, hidden models and Vault", state: combine(caps.bookmarks, caps.vault),
      fix: scopeFix(...["bookmarks", "vault"].filter((c) => caps[c] === "denied")) },
    { name: "Create on Civitai (spends Buzz)", state: caps.generate, fix: scopeFix("generate") },
    { name: "Post images and bookmark", state: caps.post, fix: scopeFix("post"), unknownLabel: "Checked the first time you post" },
  ];
  return html`<div class="cv-col" style="gap:6px">
    <span class="cv-label">What this key can do</span>
    ${rows.map((r) => html`<${CapabilityRow} key=${r.name} ...${r} />`)}
    <span class="cvb-note">A key made with limited permissions can't do everything. If you need a feature marked “Not
      allowed”, add a new key with more access on Civitai and replace this one.</span>
  </div>`;
}

function KeySaved({ status, onStatus, locked }) {
  const [replacing, setReplacing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [summary, setSummary] = useState({});
  const user = status.user;
  const caps = status.capabilities || {};
  const fromEnv = status.source === "env";

  useEffect(() => {
    let live = true;
    setSummary({});
    getJson("/civicomfy/account/summary")
      .then((s) => live && setSummary(s || {}))
      .catch(() => live && setSummary({ buzz: { available: false }, vault: { error: "Couldn't load the Vault" } }));
    return () => { live = false; };
  }, [status.key_hint, status.checked_at]);

  const recheck = async () => {
    setBusy(true);
    try {
      onStatus(await getJson("/civicomfy/auth/status", { refresh: 1 }));
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    const ok = await confirm({ title: "Remove the API key?", danger: true, confirmLabel: "Remove",
      message: "Civicomfy forgets this key on the server. Downloads that need a login, bookmarks, Vault, Create on " +
        "Civitai and posting stop working until you add one again. The key itself stays valid on Civitai." });
    if (!ok) return;
    setBusy(true);
    try {
      onStatus(await fetchJson("/civicomfy/auth/key", { method: "DELETE" }));
      toast("API key removed from this server", "success");
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const initial = (user?.username || "?").slice(0, 1).toUpperCase();
  const tier = tierLabel(user);
  const where = fromEnv ? "from CIVITAI_API_KEY on the server" : "saved on this server";
  const checked = status.checked_at ? `checked ${timeAgo(secs(status.checked_at))}` : "not checked yet";

  return html`
    <div class="cv-row" style="gap:14px">
      <div class="cvb-avatar" aria-hidden="true">${user?.image ? html`<img src=${user.image} alt="" referrerpolicy="no-referrer" />` : initial}</div>
      <div class="cv-col cv-grow" style="gap:3px;min-width:0">
        <div class="cv-row" style="gap:8px">
          <span class="cv-strong" style="font-size:15px">${user?.username || "Civitai account"}</span>
          ${tier ? html`<span class=${`cvb-tier ${tier === "Free" ? "cvb-tier--free" : "cvb-tier--member"}`}>${tier}</span>` : null}
        </div>
        <span class="cv-muted cv-ellipsis">API key <span class="cv-mono">${status.key_hint}</span> · ${where} · ${checked}</span>
      </div>
      ${replacing ? null : html`
        <${Button} variant="secondary" onClick=${() => setReplacing(true)} disabled=${locked}>Replace key<//>
        ${fromEnv ? null : html`<${Button} variant="secondary" class="cv-btn--danger" busy=${busy} onClick=${remove} disabled=${locked}>Remove<//>`}`}
    </div>
    ${replacing ? html`<${KeyForm} onCancel=${() => setReplacing(false)} locked=${locked}
      onSaved=${(s) => { setReplacing(false); onStatus(s); }} />` : null}
    ${fromEnv && !replacing ? html`<span class="cvb-note">This key comes from the server's <span class="cv-mono">CIVITAI_API_KEY</span>.
      Replace key saves another one here, which then takes priority.</span>` : null}
    ${status.check_error ? html`<${Callout} tone="warning" title="Civitai couldn't check the key">
      <div class="cv-col" style="gap:8px"><span>${status.check_error}</span>
        <div><${Button} size="sm" icon="refresh" busy=${busy} onClick=${recheck}>Check again<//></div></div><//>` : null}
    <div class="cvb-tiles">
      <${BuzzTile} buzz=${summary.buzz} cap=${caps.buzz} />
      <div class="cvb-tile"><span class="cv-label">Bookmarked models</span>
        ${caps.bookmarks === "denied" ? html`<span class="cv-small cv-danger-text">Not allowed for this key</span>`
          : html`<button type="button" class="cvb-tile-link" onClick=${() => navigate("bookmarks")}>Open →</button>`}</div>
      <${VaultTile} vault=${summary.vault} cap=${caps.vault} />
    </div>
    <${Capabilities} caps=${caps} />
    ${status.buzz_limit ? html`<span class="cvb-note">This key has its own Buzz limit on Civitai:
      <span class="cv-mono">${typeof status.buzz_limit === "object" ? JSON.stringify(status.buzz_limit) : status.buzz_limit}</span>.</span>` : null}`;
}

// ---------------------------------------------------------------------------------------------------------------
// Spending
// ---------------------------------------------------------------------------------------------------------------
function BuzzInput({ label, value, onCommit, disabled }) {
  const [text, setText] = useState(value === null || value === undefined ? "" : String(value));
  useEffect(() => setText(value === null || value === undefined ? "" : String(value)), [value]);
  const commit = () => {
    const t = text.trim();
    const next = t === "" ? null : Number(t.replace(/[^\d.]/g, ""));
    if (t !== "" && !Number.isFinite(next)) {
      toast("Enter a number of Buzz, or leave it empty for no limit.", "warning");
      return;
    }
    if (next !== value) onCommit(next);
  };
  return html`<${Field} label=${label}>
    <div class="cvb-suffix">
      <input class="cv-input cv-mono" inputmode="numeric" value=${text} placeholder="No limit" disabled=${disabled}
        aria-label=${label} onInput=${(e) => setText(e.currentTarget.value)} onBlur=${commit}
        onKeyDown=${(e) => { if (e.key === "Enter") { e.preventDefault(); commit(); } }} />
      <span>Buzz</span>
    </div>
  <//>`;
}

function Spending({ locked }) {
  const [s, setS] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    getJson("/civicomfy/settings/spending").then(setS).catch((e) => setError(errorText(e)));
  }, []);
  const save = async (patch) => {
    try {
      setS(await postJson("/civicomfy/settings/spending", patch));
      toast("Spending limits saved", "success");
    } catch (e) {
      toast(errorText(e), "error");
    }
  };
  const readOnly = locked || (s && s.can_change === false);
  return html`<${Card} pad as="section" aria-label="Spending">
    <div class="cv-col" style="gap:2px">
      <span class="cvb-title">Spending Buzz</span>
      <span class="cv-muted">Only Create on Civitai spends Buzz. Running on this machine is always free.</span>
    </div>
    ${error ? html`<${Callout} tone="danger">${error}<//>` : !s ? html`<div class="cvb-grid2"><${Skeleton} height=${58} /><${Skeleton} height=${58} /></div>` : html`
      <div class="cvb-grid2">
        <${BuzzInput} label="Ask me first when one run costs more than" value=${s.confirm_over} disabled=${readOnly}
          onCommit=${(v) => save({ confirm_over: v })} />
        <${BuzzInput} label="Stop at this much in one day" value=${s.daily_cap} disabled=${readOnly}
          onCommit=${(v) => save({ daily_cap: v })} />
      </div>
      <span class="cvb-note">Spent today through Civicomfy: <span class="cv-mono" style="color:var(--cv-fg)">${formatCount(s.spent_today || 0)} Buzz</span>${s.daily_cap !== null && s.daily_cap !== undefined ? ` of ${formatCount(s.daily_cap)}` : ""}.</span>
      <${Checkbox} fg checked=${!!s.allow_remote} disabled=${readOnly || s.allow_remote_forced}
        onChange=${(v) => save({ allow_remote: v })} label="Allow spending and posting from other computers on the network" />
      ${s.allow_remote_forced ? html`<span class="cvb-note">Turned on by <span class="cv-mono">CIVICOMFY_ALLOW_REMOTE_SPENDING</span> on the server.</span>` : null}
      <span class="cvb-note">ComfyUI has no login, so anyone who can open it could use your key. Leave this off unless
        your network is private. If your key's settings on Civitai offer a Buzz limit, set one there too.</span>`}
  <//>`;
}

// ---------------------------------------------------------------------------------------------------------------
// Hugging Face (session A's /civicomfy/hf/token)
// ---------------------------------------------------------------------------------------------------------------
function HuggingFace({ locked }) {
  const [hf, setHf] = useState(undefined);
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    getJson("/civicomfy/hf/token").then(setHf).catch((e) => setHf(e?.routeMissing ? null : { error: errorText(e) }));
  }, []);
  useEffect(load, []);
  const save = async () => {
    setBusy(true);
    try {
      setHf(await postJson("/civicomfy/hf/token", { token: value }));
      setEditing(false);
      setValue("");
      toast("Hugging Face token saved", "success");
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!await confirm({ title: "Remove the Hugging Face token?", confirmLabel: "Remove", danger: true,
      message: "Gated and private repos stop downloading until you add one again." })) return;
    try {
      setHf(await fetchJson("/civicomfy/hf/token", { method: "DELETE" }));
    } catch (e) {
      toast(errorText(e), "error");
    }
  };
  const has = !!hf?.has_token;
  const source = hf?.source === "file" ? html`Read token from <span class="cv-mono">huggingface-cli login</span>`
    : hf?.source === "env" ? html`Token from <span class="cv-mono">HF_TOKEN</span> on the server`
      : hf?.source === "stored" ? html`Token <span class="cv-mono">${hf.hint || ""}</span> saved on this server` : null;
  let line;
  if (hf === undefined) line = html`<${Skeleton} width=${260} />`;
  else if (hf === null) line = html`Public repos download without a token. Gated repos need one (coming with the next update).`;
  else if (hf.error) line = hf.error;
  else if (has) line = html`${source} · gated repos you accepted are available`;
  else line = html`Public repos work without one. Add a read token for gated or private repos.`;
  return html`<${Card} pad as="section" aria-label="Hugging Face" class="cvb-hf" style="flex-wrap:wrap">
    <div class="cvb-hf-mark" aria-hidden="true">HF</div>
    <div class="cv-col cv-grow" style="gap:3px;min-width:200px">
      <span class="cvb-title">Hugging Face</span>
      <span class="cv-muted">${line}</span>
    </div>
    ${hf && !hf.error ? html`${has ? html`<span class="cv-strong cv-success-text">Connected</span>` : html`<span class="cv-muted cv-strong">Not connected</span>`}
      ${editing ? null : html`<${Button} variant="secondary" disabled=${locked} onClick=${() => setEditing(true)}>${has ? "Change" : "Add token"}<//>`}
      ${has && hf.source === "stored" && !editing ? html`<${Button} variant="ghost" class="cv-btn--danger" disabled=${locked} onClick=${remove}>Remove<//>` : null}` : null}
    ${editing ? html`<div class="cv-row" style="flex-basis:100%;margin-top:6px">
      <${TextInput} type="password" class="cv-grow" value=${value} onChange=${setValue} onEnter=${save} autoFocus
        aria-label="Hugging Face token" placeholder="hf_…" />
      <${Button} variant="primary" busy=${busy} disabled=${!value.trim()} onClick=${save}>Save<//>
      <${Button} variant="ghost" onClick=${() => { setEditing(false); setValue(""); }}>Cancel<//>
    </div>` : null}
  <//>`;
}

// ---------------------------------------------------------------------------------------------------------------
// The view
// ---------------------------------------------------------------------------------------------------------------
function Accounts({ active }) {
  ensureStyles();
  const account = useStore((s) => s.account);
  const [error, setError] = useState(null);
  const setStatus = (status) => {
    if (status && typeof status === "object") store.set({ account: status });
  };
  useEffect(() => {
    if (!active) return;
    getJson("/civicomfy/auth/status").then((s) => { setError(null); setStatus(s); }).catch((e) => setError(e));
  }, [active]);

  // Another computer (LAN, RunPod proxy) can't change the key or limits unless the server allows it.
  const locked = !!account && account.can_change === false;

  let civitai;
  if (error && !account) {
    civitai = html`<${Callout} tone="danger" title="Couldn't load your account">${errorText(error)}
      ${error.routeMissing ? html`<div class="cvb-note">Restart ComfyUI to load Civicomfy's account routes.</div>` : null}<//>`;
  } else if (!account) {
    civitai = html`<div class="cv-row" style="gap:14px"><${Skeleton} width=${48} height=${48} radius=${24} />
      <div class="cv-col cv-grow" style="gap:6px"><${Skeleton} width=${160} /><${Skeleton} width=${300} height=${12} /></div></div>
      <${Skeleton} height=${70} />`;
  } else if (!account.has_key) {
    civitai = html`<${NoKey} onSaved=${setStatus} locked=${locked} />`;
  } else {
    civitai = html`<${KeySaved} status=${account} onStatus=${setStatus} locked=${locked} />`;
  }

  return html`<div class="cv-view">
    <${ViewHeader} title="Accounts">
      <span class="cv-muted cv-ellipsis">Keys are saved on the ComfyUI server, never in the browser.</span>
    <//>
    <div class="cv-scroll"><div class="cv-body"><div class="cvb-stack">
      ${locked ? html`<${Callout} tone="warning" icon="lock" title="Keys can only be set on the server">
        This ComfyUI is reached over the network, so the API key and spending limits can't be changed from this browser.
        On the server, set <span class="cv-mono">CIVITAI_API_KEY</span>, or allow changes from other computers with${" "}<span class="cv-mono">CIVICOMFY_ALLOW_REMOTE_SPENDING=1</span>, then restart ComfyUI.<//>`
        : account && account.is_local === false ? html`<${Callout} tone="info" title="Changes from other computers are on">
        This browser is on another computer. The server allows it to change the key, the limits and spending.<//>` : null}
      <${Card} pad as="section" aria-label="Civitai">${civitai}<//>
      <${Spending} locked=${locked} />
      <${HuggingFace} locked=${locked} />
    </div></div></div>
  </div>`;
}

export default { id: "accounts", label: "Accounts", icon: "key", order: 8, component: Accounts };
