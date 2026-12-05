// Bookmarks (session B): your bookmarked Civitai models as Discover cards, with cursor paging, plus your Vault.
import { html, useState, useEffect, useRef, useCallback } from "../html.js";
import {
  ViewHeader, Button, Tabs, ModelCard, EmptyState, Skeleton, Callout, Thumb, Badge, StatusDot, Icon, toast,
} from "../components/index.js";
import { store, useStore, navigate } from "../store.js";
import { getJson, postJson, errorText } from "../api.js";
import { formatBytes, formatCount, timeAgo } from "../lib/format.js";
import { ensureStyles, scopeFix, API_KEYS_URL } from "./account/shared.js";

function useCursorList(path, enabled) {
  const [items, setItems] = useState(null);
  const [cursor, setCursor] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);
  const [extra, setExtra] = useState({});
  const req = useRef(0);
  const load = useCallback(async (more = false) => {
    const id = ++req.current;
    setLoading(true);
    try {
      const res = await getJson(path, { cursor: more ? cursor : null, host: store.get().prefs.civitaiHost });
      if (id !== req.current) return;
      setItems((prev) => (more && prev ? [...prev, ...res.items] : res.items));
      setCursor(res.next_cursor || null);
      setExtra(res);
      setError(null);
    } catch (e) {
      if (id === req.current) setError(e);
    } finally {
      if (id === req.current) setLoading(false);
    }
  }, [path, cursor]);
  useEffect(() => { if (enabled && items === null) load(false); }, [enabled]);
  return { items, cursor, error, loading, extra, load, setItems };
}

function NeedsKey({ what }) {
  return html`<${EmptyState} icon="key" title=${`${what} need your Civitai API key`}
    text="Add a key in Accounts. It stays on the ComfyUI server.">
    <${Button} variant="primary" onClick=${() => navigate("accounts")}>Open Accounts<//><//>`;
}

function NotAllowed({ cap, what }) {
  return html`<${EmptyState} icon="lock" tone="warning" title=${`This API key can't read your ${what}`} text=${scopeFix(cap)}>
    <${Button} href=${API_KEYS_URL} iconRight="external">Open API keys<//>
    <${Button} onClick=${() => navigate("accounts")}>Accounts<//><//>`;
}

function ErrorState({ error, retry }) {
  if (error?.code === "no_key") return html`<${NeedsKey} what="Bookmarks" />`;
  return html`<${EmptyState} icon="alert" tone="danger" title="Couldn't load this from Civitai" text=${errorText(error)}>
    <${Button} onClick=${retry}>Try again<//><//>`;
}

function Grid({ children }) {
  return html`<div class="cv-grid">${children}</div>`;
}

function LoadMore({ list }) {
  const sentinel = useRef(null);
  useEffect(() => {
    if (!list.cursor || !sentinel.current || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting) && !list.loading) list.load(true);
    }, { rootMargin: "400px" });
    io.observe(sentinel.current);
    return () => io.disconnect();
  }, [list.cursor, list.loading]);
  if (!list.cursor) return null;
  return html`<div ref=${sentinel} class="cv-row" style="justify-content:center">
    <${Button} busy=${list.loading} onClick=${() => list.load(true)}>Load more<//></div>`;
}

function Skeletons() {
  return html`<${Grid}>${Array.from({ length: 8 }, (_, i) => html`<div key=${i} class="cv-mcard" aria-hidden="true">
    <${Skeleton} height=${176} radius=${0} /><div class="cv-mcard-body"><${Skeleton} width="70%" /><${Skeleton} width="50%" height=${11} /></div></div>`)}<//>`;
}

// ---------------------------------------------------------------------------------------------------------------
function BookmarksTab({ active, caps }) {
  const list = useCursorList("/civicomfy/library/bookmarks", active && caps.bookmarks !== "denied");
  if (caps.bookmarks === "denied") return html`<${NotAllowed} cap="bookmarks" what="bookmarks" />`;
  if (list.error && !list.items) return html`<${ErrorState} error=${list.error} retry=${() => list.load(false)} />`;
  if (!list.items) return html`<${Skeletons} />`;
  if (!list.items.length) {
    return html`<${EmptyState} icon="bookmark" title="No bookmarks yet"
      text="Bookmark models on Civitai, or from a model's page in Discover, and they show up here.">
      <${Button} onClick=${() => navigate("discover")}>Open Discover<//><//>`;
  }
  return html`<${Grid}>${list.items.map((item) => html`<${ModelCard} key=${item.id} item=${item}
      onOpen=${() => navigate("discover", { model: item.id, version: item.version?.id })} />`)}<//>
    ${list.error ? html`<${Callout} tone="danger">${errorText(list.error)}<//>` : null}
    <${LoadMore} list=${list} />`;
}

// ---------------------------------------------------------------------------------------------------------------
function VaultCard({ item, onQueued }) {
  const [busy, setBusy] = useState(false);
  const download = async (e) => {
    e.stopPropagation();
    setBusy(true);
    try {
      const r = await postJson("/civicomfy/vault/download", { item_id: item.id, civitai_host: store.get().prefs.civitaiHost });
      toast(`Downloading to ${r.folder}`, "success", { action: { label: "Open downloads", onClick: () => navigate("downloads") } });
      onQueued(item.id);
    } catch (err) {
      if (err.code === "installed") {
        toast("Already in your library", "info");
        onQueued(item.id);
      } else toast(errorText(err), "error");
    } finally {
      setBusy(false);
    }
  };
  const card = {
    id: item.model_id || item.id, source: "civitai", name: item.name, type: item.type, base_model: item.base_model,
    creator: { username: item.creator }, image: { url: item.thumbnail?.url, type: "image", nsfw_level: 0 },
    stats: {}, size_bytes: item.size_kb ? item.size_kb * 1024 : null, flags: {}, installed: item.installed,
    state: item.installed ? { tone: "success", label: "Installed" }
      : item.status !== "Stored" ? { tone: "warning", label: item.status === "Failed" ? "Civitai couldn't store it" : "Being stored on Civitai" }
        : { tone: "muted", label: item.version_name || "In your Vault" },
  };
  return html`<${ModelCard} item=${card} onOpen=${() => item.model_id && navigate("discover", { model: item.model_id, version: item.version_id })}
    actions=${!item.installed && item.status === "Stored" ? html`<${Button} size="sm" variant="secondary" icon="download" busy=${busy}
      onClick=${download} aria-label=${`Download ${item.name}`}>Get<//>` : null} />`;
}

function VaultTab({ active, caps }) {
  const list = useCursorList("/civicomfy/vault/items", active && caps.vault !== "denied");
  if (caps.vault === "denied") return html`<${NotAllowed} cap="vault" what="Vault" />`;
  if (list.error && !list.items) {
    if (list.error.code === "no_key") return html`<${NeedsKey} what="Vault downloads" />`;
    return html`<${ErrorState} error=${list.error} retry=${() => list.load(false)} />`;
  }
  if (!list.items) return html`<${Skeletons} />`;
  if (list.extra.member === false) {
    return html`<${EmptyState} icon="archive" title="Vault is for Civitai members"
      text="Members keep copies of models in their Vault, even if the creator removes them. Download them here.">
      <${Button} href="https://civitai.com/pricing" iconRight="external">See membership<//><//>`;
  }
  const used = list.extra.used_kb, total = list.extra.total_kb;
  const markInstalled = (id) => list.setItems((xs) => xs.map((x) => (x.id === id ? { ...x, installed: true } : x)));
  return html`
    ${total ? html`<div class="cv-row cv-small cv-muted" style="gap:8px"><${Icon} name="archive" size=${14} />
      <span><span class="cv-mono" style="color:var(--cv-fg)">${formatBytes(used * 1024)}</span> of ${formatBytes(total * 1024)} used
      · ${formatCount(list.extra.total ?? list.items.length)} items</span></div>` : null}
    ${list.items.length ? html`<${Grid}>${list.items.map((item) => html`<${VaultCard} key=${item.id} item=${item} onQueued=${markInstalled} />`)}<//>`
      : html`<${EmptyState} icon="archive" title="Your Vault is empty" text="Save model versions to your Vault on Civitai and download them here." />`}
    <${LoadMore} list=${list} />`;
}

// ---------------------------------------------------------------------------------------------------------------
function Bookmarks({ params, active }) {
  ensureStyles();
  const account = useStore((s) => s.account);
  const [tab, setTab] = useState(params?.tab === "vault" ? "vault" : "bookmarks");
  useEffect(() => { if (params?.tab) setTab(params.tab === "vault" ? "vault" : "bookmarks"); }, [params?.tab]);
  const caps = account?.capabilities || {};
  let body;
  if (account && !account.has_key) body = html`<${NeedsKey} what=${tab === "vault" ? "Vault downloads" : "Bookmarks"} />`;
  else if (tab === "vault") body = html`<${VaultTab} active=${active && tab === "vault"} caps=${caps} />`;
  else body = html`<${BookmarksTab} active=${active && tab === "bookmarks"} caps=${caps} />`;
  return html`<div class="cv-view">
    <${ViewHeader} title="Bookmarks">
      <${Tabs} label="Bookmarks or Vault" value=${tab} onChange=${setTab}
        tabs=${[{ id: "bookmarks", label: "Bookmarked models" }, { id: "vault", label: "Vault" }]} />
    <//>
    <div class="cv-scroll"><div class="cv-body">${body}</div></div>
  </div>`;
}

export default { id: "bookmarks", label: "Bookmarks", icon: "bookmarks", order: 5, component: Bookmarks };
