// Library (session B): every model file in ComfyUI's folders, identified on Civitai by its SHA256.
// Grouped by folder, with search, update badges, missing family companions, and scan progress.
import { html, useState, useEffect, useMemo, useRef, useCallback } from "../html.js";
import {
  ViewHeader, Button, IconButton, SearchInput, Segmented, Badge, ProgressBar, EmptyState, Callout, Skeleton, Thumb,
  Icon, toast, MenuButton,
} from "../components/index.js";
import { store, useStore, navigate } from "../store.js";
import { getJson, postJson, errorText } from "../api.js";
import { useComfyEvent } from "../events.js";
import { formatBytes, formatCount, timeAgo, plural, copyText } from "../lib/format.js";
import { ensureStyles, secs } from "./account/shared.js";

const PAGE = 200;
const TYPE_LABELS = { LORA: "LoRA", LoCon: "LyCORIS", TextualInversion: "Embedding", Controlnet: "ControlNet",
  MotionModule: "Motion", VAE: "VAE", Checkpoint: "Checkpoint", Upscaler: "Upscaler", DoRA: "DoRA" };
const SHOW = [
  { value: "", label: "All" },
  { value: "updates", label: "Updates" },
  { value: "missing", label: "Missing parts" },
  { value: "unidentified", label: "Not on Civitai" },
];
const PHASE = {
  listing: "Looking for model files…",
  hashing: "Hashing new and changed files",
  identifying: "Identifying files on Civitai…",
  details: "Loading details from Civitai…",
  updates: "Checking for updates…",
};

function scanLine(st) {
  if (!st) return "";
  if (st.phase === "hashing") {
    const left = Math.max(0, (st.total || 0) - (st.done || 0));
    const bytes = st.bytes_total ? ` · ${formatBytes(st.bytes_done || 0)} of ${formatBytes(st.bytes_total)}` : "";
    return `${PHASE.hashing}: ${plural(left, "file")} left${bytes}`;
  }
  return PHASE[st.phase] || "Scanning…";
}

function scanProgress(st) {
  if (!st || st.phase !== "hashing") return null;
  if (st.bytes_total) return (st.bytes_done || 0) / st.bytes_total;
  return st.total ? (st.done || 0) / st.total : null;
}

// ---------------------------------------------------------------------------------------------------------------
// one file
// ---------------------------------------------------------------------------------------------------------------
function Companions({ file }) {
  const [busy, setBusy] = useState(null);
  const get = async (items, key) => {
    setBusy(key);
    try {
      const res = await postJson("/civicomfy/download_files", { items, civitai_host: store.get().prefs.civitaiHost });
      const rows = res?.results || [];
      const queued = rows.filter((r) => r.status === "queued").length;
      const exists = rows.filter((r) => r.status === "exists").length;
      const failed = rows.filter((r) => r.status === "error");
      if (queued) toast(`Downloading ${plural(queued, "file")}`, "success", { action: { label: "Open downloads", onClick: () => navigate("downloads") } });
      if (exists) toast(`${plural(exists, "file")} already there; rescan to update the library`, "info");
      if (failed.length) toast(failed[0].error || "Couldn't queue the download", "error", { detail: failed[0].details });
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setBusy(null);
    }
  };
  const items = file.missing_companions.filter((c) => c.variant?.id).map((c) => ({ source: "catalog", variant_id: c.variant.id }));
  return html`<div class="cvb-companions">
    <div class="cv-row" style="gap:8px">
      <${Icon} name="alert" size=${14} class="cv-warning-text" />
      <span class="cv-small cv-strong cv-grow">Needs ${plural(file.missing_companions.length, "more file")} to run</span>
      ${items.length > 1 ? html`<${Button} size="sm" icon="download" busy=${busy === "all"} onClick=${() => get(items, "all")}>
        Download all · ${formatBytes(file.missing_companions.reduce((n, c) => n + (c.variant?.size || 0), 0))}<//>` : null}
    </div>
    ${file.missing_companions.map((c) => html`<div class="cv-row" key=${c.key} style="gap:8px">
      <span class="cv-small cv-grow cv-ellipsis">${c.label}
        <span class="cv-muted"> · ${c.variant?.filename || ""} → ${c.folder}</span></span>
      ${c.variant?.size ? html`<span class="cv-mono cv-tiny cv-muted">${formatBytes(c.variant.size)}</span>` : null}
      ${c.variant?.id ? html`<${Button} size="sm" variant="ghost" icon="download" busy=${busy === c.key}
        onClick=${() => get([{ source: "catalog", variant_id: c.variant.id }], c.key)}>Download<//>` : null}
    </div>`)}
  </div>`;
}

function FileItem({ file }) {
  const civ = file.civitai;
  const upd = file.update_available;
  const known = !!(civ && civ.name);          // identified and its details are in
  const pending = !!(civ && !civ.name);       // identified by hash, details still coming from Civitai
  const title = known ? civ.name : file.filename;
  const identity = known ? [civ.version_name, civ.base_model].filter(Boolean).join(" · ") : null;
  const fileLine = [
    known ? file.filename : null,
    file.subdir ? `${file.subdir}/` : null,
    formatBytes(file.size),
  ].filter(Boolean).join(" · ");
  const openDiscover = () => navigate("discover", { model: civ.model_id, version: civ.version_id });
  const host = store.get().prefs.civitaiHost || "civitai.com";
  const pageUrl = civ?.model_id ? `https://${host}/models/${civ.model_id}?modelVersionId=${civ.version_id}` : null;
  const menu = [
    ...(civ?.model_id ? [{ value: "discover", label: "Open in Discover", icon: "discover" }] : []),
    ...(pageUrl ? [{ value: "civitai", label: "Open on Civitai", icon: "external" }] : []),
    { value: "path", label: "Copy file path", icon: "copy" },
    ...(file.sha256 ? [{ value: "sha", label: "Copy SHA256", icon: "hash" }] : []),
    ...(civ?.air ? [{ value: "air", label: "Copy AIR", icon: "link" }] : []),
  ];
  const onMenu = async (v) => {
    if (v === "discover") openDiscover();
    else if (v === "civitai") window.open(pageUrl, "_blank", "noopener");
    else {
      const text = v === "path" ? file.path : v === "sha" ? file.sha256 : civ.air;
      const ok = await copyText(text);
      toast(ok ? "Copied" : "Couldn't copy", ok ? "success" : "error");
    }
  };
  return html`<div class="cvb-file">
    <div class="cvb-file-thumb">
      ${civ?.thumbnail?.url ? html`<${Thumb} src=${civ.thumbnail.url} nsfwLevel=${civ.thumbnail.nsfw_level || 0} width=${160}
        revealKey=${`lib-${civ.version_id}`} alt="" />`
        : html`<div class="cv-thumb-empty" style="width:52px;height:52px"><${Icon} name=${civ ? "image" : "file"} size=${20} /></div>`}
    </div>
    <div class="cvb-file-main">
      <span class="cvb-file-name cv-ellipsis" title=${title}>${title}</span>
      ${identity ? html`<span class="cvb-file-id cv-ellipsis">${identity}</span>` : null}
      <span class="cvb-file-meta cv-ellipsis" title=${file.path}>${fileLine}</span>
      <div class="cvb-file-badges">
        ${civ?.type ? html`<${Badge} tone="muted">${TYPE_LABELS[civ.type] || civ.type}<//>` : null}
        ${pending ? html`<${Badge} tone="muted" icon="clock">Getting details from Civitai…<//>` : null}
        ${upd ? html`<button type="button" class="cv-badge cv-badge--primary" style="border:0;cursor:pointer"
          title="Open the newer version in Discover" onClick=${() => navigate("discover", { model: civ.model_id, version: upd.version_id })}>
          <${Icon} name="arrow-right" size=${11} strokeWidth=${2.4} />Update: ${upd.name}</button>` : null}
        ${!file.hashed ? html`<${Badge} tone="muted" icon="clock">Not hashed yet<//>`
          : !civ ? html`<${Badge} tone="muted">Not on Civitai<//>` : null}
      </div>
      ${file.missing_companions?.length ? html`<${Companions} file=${file} />` : null}
    </div>
    <div class="cvb-file-side">
      <div class="cv-row" style="gap:4px">
        ${civ?.model_id ? html`<${Button} size="sm" variant="secondary" icon="discover" onClick=${openDiscover}>Discover<//>` : null}
        <${MenuButton} items=${menu} onSelect=${onMenu} label="More actions" />
      </div>
    </div>
  </div>`;
}

// ---------------------------------------------------------------------------------------------------------------
// the view
// ---------------------------------------------------------------------------------------------------------------
function Library({ active }) {
  ensureStyles();
  const [status, setStatus] = useState(null);
  const [statusError, setStatusError] = useState(null);
  const [folder, setFolder] = useState("");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [show, setShow] = useState("");
  const [items, setItems] = useState(null);
  const [cursor, setCursor] = useState(null);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [listError, setListError] = useState(null);
  const [starting, setStarting] = useState(false);
  const live = useRef(null);
  const reqId = useRef(0);

  const loadStatus = useCallback(async () => {
    try {
      const s = await getJson("/civicomfy/library/status");
      setStatus(s);
      setStatusError(null);
      store.set({ library: s });
      return s;
    } catch (e) {
      setStatusError(e);
      return null;
    }
  }, []);

  const loadFiles = useCallback(async (append = false, from = null) => {
    const id = ++reqId.current;
    setLoading(true);
    try {
      const res = await getJson("/civicomfy/library/files", { folder, q: query, show, cursor: append ? from : null, limit: PAGE });
      if (id !== reqId.current) return;
      setItems((prev) => (append && prev ? [...prev, ...res.items] : res.items));
      setCursor(res.next_cursor);
      setTotal(res.total ?? res.items.length);
      setListError(null);
    } catch (e) {
      if (id === reqId.current) setListError(e);
    } finally {
      if (id === reqId.current) setLoading(false);
    }
  }, [folder, query, show]);

  useEffect(() => {
    if (!active) return;
    loadStatus();
    // Catch up with the disk: drop files that are gone, pick up new ones (only new or changed files get hashed).
    postJson("/civicomfy/library/refresh", { civitai_host: store.get().prefs.civitaiHost })
      .then((r) => { if (r?.started) setStatus((st) => ({ ...(st || {}), state: "scanning" })); })
      .catch(() => {});
  }, [active]);
  useEffect(() => { if (active) loadFiles(false); }, [active, folder, query, show]);
  useEffect(() => {
    const t = setTimeout(() => setQuery(q.trim()), 250);
    return () => clearTimeout(t);
  }, [q]);

  // Live progress over ComfyUI's websocket; reload the list when a scan ends.
  useComfyEvent("civicomfy.library", (d) => {
    live.current = d;
    setStatus((s) => ({ ...(s || {}), ...d }));
    if (d.state === "idle") {
      loadStatus();
      loadFiles(false);
    }
  });
  // Fallback polling while scanning (missed websocket events, reconnects).
  useEffect(() => {
    if (!active || status?.state !== "scanning") return;
    const t = setInterval(loadStatus, 3000);
    return () => clearInterval(t);
  }, [active, status?.state]);

  const scan = async (opts = {}) => {
    setStarting(true);
    try {
      const r = await postJson("/civicomfy/library/scan", { civitai_host: store.get().prefs.civitaiHost, ...opts });
      if (!r.started) toast("A scan is running; another pass will follow it.", "info");
      setStatus((s) => ({ ...(s || {}), state: "scanning", phase: "listing", done: 0, total: 0 }));
    } catch (e) {
      toast(errorText(e), "error");
    } finally {
      setStarting(false);
    }
  };

  const scanning = status?.state === "scanning";
  const neverScanned = status && !status.last_scan_at && !scanning;
  const folders = status?.folders || [];

  const groups = useMemo(() => {
    const out = [];
    for (const f of items || []) {
      const last = out[out.length - 1];
      if (last && last.folder === f.folder) last.files.push(f);
      else out.push({ folder: f.folder, files: [f] });
    }
    return out;
  }, [items]);
  const folderInfo = (name) => folders.find((f) => f.folder === name);

  const header = html`<${ViewHeader} title="Library"
      actions=${html`<${Button} icon="refresh" busy=${starting} disabled=${scanning} onClick=${() => scan()}>
        ${scanning ? "Scanning…" : "Rescan"}<//>
        <${MenuButton} label="Scan options" items=${[
          { value: "identify", label: "Ask Civitai again about every file", icon: "refresh" },
          ...(folder ? [{ value: "folder", label: `Rescan ${folder} only`, icon: "folder" }] : []),
        ]} onSelect=${(v) => v === "identify" ? scan({ force_identify: true }) : scan({ folders: [folder] })} />`}>
      <${SearchInput} value=${q} onChange=${setQ} placeholder="Search your models by name, file, base model…" label="Search the library" />
    <//>`;

  if (statusError && !status) {
    return html`<div class="cv-view">${header}<div class="cv-body">
      <${EmptyState} icon="alert" tone="danger" title="Couldn't load the library" text=${errorText(statusError)}>
        <${Button} onClick=${loadStatus}>Try again<//><//></div></div>`;
  }

  const scanBar = scanning ? html`<div class="cvb-scanbar" role="status" aria-live="polite">
      <span class="cv-strong cv-small">${scanLine(status)}</span>
      <${ProgressBar} value=${scanProgress(status)} label="Library scan" />
      ${status.current ? html`<span class="cv-small cv-muted cv-ellipsis" style="max-width:280px">${status.current}</span>` : null}
      <span class="cv-spacer"></span>
      <span class="cv-tiny cv-muted">ComfyUI keeps working while this runs.</span>
    </div>` : status?.error ? html`<div class="cvb-scanbar"><${Icon} name="alert" class="cv-warning-text" size=${14} />
      <span class="cv-small">${status.error}</span></div>` : null;

  let body;
  if (!status || (items === null && !listError)) {
    body = html`<div class="cv-body"><div class="cvb-rows">${[0, 1, 2, 3, 4].map((i) => html`<${Skeleton} key=${i} height=${74} radius=${10} />`)}</div></div>`;
  } else if (neverScanned && !(items || []).length) {
    body = html`<div class="cv-body"><${EmptyState} icon="library" title="Scan your models"
      text="Civicomfy hashes each model file once to find it on Civitai, then shows updates and missing parts. Big checkpoints take a while; ComfyUI keeps working meanwhile.">
      <${Button} variant="primary" icon="search" busy=${starting} onClick=${() => scan()}>Scan now<//><//></div>`;
  } else if (listError) {
    body = html`<div class="cv-body"><${EmptyState} icon="alert" tone="danger" title="Couldn't load your files" text=${errorText(listError)}>
      <${Button} onClick=${() => loadFiles(false)}>Try again<//><//></div>`;
  } else if (!items.length) {
    const filtered = query || show || folder;
    body = html`<div class="cv-body"><${EmptyState} icon=${filtered ? "search" : "folder"}
      title=${filtered ? "Nothing matches" : scanning ? "Looking for model files…" : "No model files found"}
      text=${filtered ? "Try another search or filter." : scanning ? null : "Model files in ComfyUI's model folders show up here after a scan."}>
      ${filtered ? html`<${Button} onClick=${() => { setQ(""); setShow(""); setFolder(""); }}>Clear filters<//>` : null}<//></div>`;
  } else {
    body = html`<div class="cv-body">
      ${groups.map((g) => {
        const info = folderInfo(g.folder);
        return html`<section key=${g.folder} class="cv-col" style="gap:8px" aria-label=${g.folder}>
          <div class="cvb-group-head"><h2>${g.folder}</h2>
            <span class="cv-tiny cv-muted">${info ? `${plural(info.files, "file")} · ${formatBytes(info.bytes)} · ${info.identified} on Civitai` : ""}</span></div>
          <div class="cvb-rows">${g.files.map((f) => html`<${FileItem} key=${f.path} file=${f} />`)}</div>
        </section>`;
      })}
      ${cursor ? html`<div class="cv-row" style="justify-content:center"><${Button} busy=${loading} onClick=${() => loadFiles(true, cursor)}>
        Show more (${formatCount(total - items.length)} left)<//></div>` : null}
    </div>`;
  }

  const allCount = status?.files ?? 0;
  return html`<div class="cv-view">
    ${header}
    ${scanBar}
    <div class="cvb-lib">
      <nav class="cvb-folders" aria-label="Folders">
        <button type="button" class="cvb-folder" aria-current=${folder === "" ? "true" : "false"} onClick=${() => setFolder("")}>
          <${Icon} name="layers" size=${15} /><span>All files</span><span class="cvb-count">${formatCount(allCount)}</span></button>
        ${folders.map((f) => html`<button type="button" key=${f.folder} class="cvb-folder" aria-current=${folder === f.folder ? "true" : "false"}
          onClick=${() => setFolder(f.folder)} title=${f.folder}>
          <${Icon} name="folder" size=${15} /><span>${f.folder || "(other)"}</span>
          ${f.updates ? html`<span class="cv-badge cv-badge--primary" title=${`${f.updates} updates`}>${f.updates}</span>` : null}
          <span class="cvb-count">${formatCount(f.files)}</span></button>`)}
        ${status ? html`<div class="cv-col cv-tiny cv-muted" style="gap:4px;padding:14px 10px 4px;line-height:1.5">
          ${status.last_scan_at ? html`<span>Scanned ${timeAgo(secs(status.last_scan_at))}</span>` : null}
          ${allCount ? html`<span>${formatCount(status.identified || 0)} of ${formatCount(allCount)} found on Civitai</span>` : null}
          ${allCount ? html`<span>${formatBytes(status.bytes || 0)} in all</span>` : null}
        </div>` : null}
      </nav>
      <div class="cv-col cv-grow" style="min-width:0">
        <div class="cvb-toolbar" style="padding:10px 24px 0">
          <${Segmented} size="sm" label="Show" value=${show} onChange=${setShow} options=${SHOW.map((o) => ({
            ...o, label: o.value === "updates" && status?.updates ? `${o.label} · ${status.updates}`
              : o.value === "missing" && status?.missing_companions ? `${o.label} · ${status.missing_companions}` : o.label }))} />
          <span class="cv-spacer"></span>
          ${items ? html`<span class="cv-small cv-muted">${plural(total, "file")}</span>` : null}
        </div>
        <div class="cv-scroll">${body}</div>
      </div>
    </div>
  </div>`;
}

export default { id: "library", label: "Library", icon: "library", order: 4, component: Library };
