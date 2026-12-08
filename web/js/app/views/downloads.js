// Downloads: active (pause / cancel), paused (resume), up next (incl. waiting for Civitai's limit), history with
// one action per outcome, free disk space. Live through the civicomfy.download websocket (lib/downloads.js).
import { html, useEffect, useState } from "../html.js";
import { useStore, navigate, back } from "../store.js";
import { postJson, errorText } from "../api.js";
import {
  ViewHeader, Button, IconButton, ProgressBar, StatusDot, Section, EmptyState, Thumb, Badge, confirm, toast, Spinner,
} from "../components/index.js";
import { formatBytes, formatSpeed, formatEta, formatDateTime, timeAgo, plural, toDate } from "../lib/format.js";
import { refreshDownloads, downloadsBadge } from "../lib/downloads.js";
import { runAction } from "./discover/common.js";

const name = (d) => [d.model_name, d.version_name && d.version_name !== "Unknown Version" && d.version_name !== d.model_name
  && d.version_name !== "main" ? d.version_name : null].filter(Boolean).join(" ") || d.filename;
const sizeOf = (d) => Number(d.known_size || d.file_size || 0);

async function act(path, body, ok) {
  try {
    const r = await postJson(path, body);
    if (ok) toast(typeof ok === "function" ? ok(r) : ok, "success", { duration: 2500 });
    refreshDownloads();
    return r;
  } catch (e) {
    toast(errorText(e), "error");
    refreshDownloads();
    return null;
  }
}

const retry = (d) => act("/civitai/retry", { download_id: d.id }, `Retrying ${d.filename}`);
const cancel = (d) => act("/civitai/cancel", { download_id: d.id });
const pause = (d) => act("/civicomfy/downloads/pause", { download_id: d.id });
const resume = (d) => act("/civicomfy/downloads/resume", { download_id: d.id });
const openFolder = (d) => act("/civitai/open_path", { download_id: d.id });

/** Ticks every second while something has a countdown (Retry-After). */
function useNow(enabled) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!enabled) return undefined;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [enabled]);
  return now;
}

function countdown(iso, now) {
  const d = toDate(iso);
  if (!d) return "";
  const s = Math.max(0, Math.round((d.getTime() - now) / 1000));
  if (s <= 0) return "now";
  if (s < 90) return `in ${s} s`;
  return `at ${d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}`;
}

function ActiveCard({ d }) {
  const size = sizeOf(d);
  const done = size * (Number(d.progress || 0) / 100);
  const starting = d.status === "starting" || (!d.progress && !d.speed);
  return html`<div class="cv-card" style="display:flex;align-items:center;gap:16px;padding:14px 16px">
    <${Thumb} src=${d.thumbnail} nsfwLevel=${d.thumbnail_nsfw_level || 0} width=${120} rounded=${9}
      style="width:52px;height:52px" revealKey=${`dl-${d.id}`} />
    <div class="cv-col cv-grow" style="gap:7px">
      <div class="cv-row" style="align-items:baseline;gap:10px;min-width:0">
        <span class="cv-strong cv-ellipsis">${name(d)}</span>
        <span class="cv-mono cv-small cv-muted cv-ellipsis">${d.filename}</span>
        <span class="cv-spacer"></span><span class="cv-muted" style="flex-shrink:0">→ ${d.model_type || "?"}</span>
      </div>
      <${ProgressBar} value=${starting ? null : Number(d.progress || 0) / 100} label=${`Downloading ${d.filename}`} />
      <div class="cv-row cv-small cv-muted" style="gap:14px">
        <span class="cv-mono">${starting ? "Starting…" : size ? `${formatBytes(done)} / ${formatBytes(size)}` : `${Math.round(d.progress || 0)}%`}</span>
        ${d.speed ? html`<span class="cv-mono">${formatSpeed(d.speed)}</span>` : null}
        ${d.eta ? html`<span class="cv-mono">${formatEta(d.eta)}</span>` : null}
        <span class="cv-spacer"></span>
        ${d.connection_type && d.connection_type !== "N/A" ? html`<span>${d.connection_type.replace(/^Multi \((\d+)\)$/, "$1 connections").replace(/^Single$/, "1 connection")}</span>` : null}
      </div>
    </div>
    <${IconButton} icon="pause" label=${`Pause ${d.filename}`} variant="outline" onClick=${() => pause(d)} />
    <${IconButton} icon="x" label=${`Cancel ${d.filename}`} variant="outline" onClick=${() => cancel(d)} />
  </div>`;
}

function QueueRow({ d, now, paused = false }) {
  const waiting = d.status === "waiting";
  return html`<div class="cv-row" style="gap:12px;padding:10px 16px;border-radius:10px;border:1px dashed var(--cv-border);color:var(--cv-muted-fg)">
    <span class="cv-mono cv-small cv-ellipsis" style="color:var(--cv-fg);max-width:40%">${d.filename}</span>
    <span class="cv-ellipsis cv-grow">${name(d) !== d.filename ? name(d) : ""} → ${d.model_type || "?"}
      ${waiting ? html` · <span class="cv-warning-text">Civitai's download limit: retrying ${countdown(d.retry_at, now)}</span>` : null}
      ${paused && d.progress ? html` · paused at ${Math.round(d.progress)}%` : null}</span>
    ${sizeOf(d) ? html`<span class="cv-mono cv-small">${formatBytes(sizeOf(d))}</span>` : null}
    ${paused ? html`<${Button} size="sm" icon="play" onClick=${() => resume(d)}>Resume<//>`
      : html`<${IconButton} size="sm" icon="pause" label=${`Pause ${d.filename}`} onClick=${() => pause(d)} />`}
    <${IconButton} size="sm" icon="x" label=${`Cancel ${d.filename}`} onClick=${() => cancel(d)} />
  </div>`;
}

function outcome(d) {
  if (d.status === "completed") return { tone: "success", label: d.expected_sha256 || d.sha256 ? "Verified" : "Done" };
  if (d.superseded) return { tone: "muted", label: "Downloaded later" };
  if (d.status === "cancelled") return { tone: "muted", label: "Cancelled" };
  const labels = {
    sign_in: "Sign in needed", generation_only: "Generation only", early_access: "Needs early access", paid: "Paid on Civitai",
    scope: "Key can't download", scan_failed: "Failed security scan", unavailable: "No longer available", archived: "Archived",
    rate_limited: "Download limit", region_blocked: "Blocked in your region", hash_mismatch: "Hash mismatch",
    size_mismatch: "Wrong size", disk_full: "Disk full", network: "Network error", link_expired: "Link expired",
    hf_gated: "Gated on Hugging Face", hf_auth: "Needs HF token", interrupted: "Interrupted", server_error: "Server error",
  };
  if (!d.error_code && /interrupted/i.test(d.error || "")) return { tone: "warning", label: "Interrupted" };
  const warn = ["early_access", "paid", "generation_only", "sign_in", "scope", "rate_limited", "hf_gated", "hf_auth"].includes(d.error_code);
  return { tone: warn ? "warning" : d.error_code === "unavailable" || d.error_code === "archived" ? "muted" : "danger",
    label: labels[d.error_code] || "Failed" };
}

function HistoryRow({ d, now }) {
  const canShowFiles = useStore((s) => s.downloads.canShowFiles);
  const st = outcome(d);
  const [open, setOpen] = useState(false);
  let action = null;
  if (d.superseded) action = null;  // a later download of the same file finished: nothing to retry
  else if (d.status === "completed") action = canShowFiles ? { label: "Show in folder", run: () => openFolder(d) } : null;
  else if (d.status === "cancelled") action = { label: "Retry", run: () => retry(d) };
  else if (d.action && d.action.kind !== "retry" && d.action.kind !== "retry_at") action = { label: d.action.label, run: () => runAction(d.action) };
  else if (d.error_code === "rate_limited" && d.retry_at && toDate(d.retry_at) > now) {
    action = { label: `Retry ${countdown(d.retry_at, now)}`, run: () => retry(d) };
  } else if (!["unavailable", "archived", "region_blocked", "scan_failed", "generation_only"].includes(d.error_code)) {
    action = { label: "Retry", run: () => retry(d) };
  }
  const detail = d.status !== "completed" && !d.superseded && (d.error || d.fix);
  return html`<div style="border-bottom:1px solid var(--cv-border)">
    <div class="cv-table-row" style="grid-template-columns:20px minmax(0,2fr) minmax(0,1.1fr) 84px 170px 130px;border-bottom:0">
      <span class=${`cv-dot cv-dot--${st.tone === "muted" ? "muted" : st.tone}`} aria-hidden="true"></span>
      <span class="cv-col" style="gap:1px;min-width:0">
        <span class="cv-ellipsis" style="font-weight:500" title=${d.filename}>${name(d)}</span>
        <span class="cv-tiny cv-muted cv-ellipsis">${d.filename} · ${timeAgo(d.end_time)}</span>
      </span>
      <span class="cv-mono cv-small cv-muted cv-ellipsis">${d.model_type || ""}</span>
      <span class="cv-mono cv-small cv-muted">${sizeOf(d) ? formatBytes(sizeOf(d)) : ""}</span>
      <span class=${`cv-state cv-state--${st.tone}`} style="font-weight:500">
        ${detail ? html`<button type="button" class="cv-row" style="gap:4px;background:none;border:0;padding:0;color:inherit"
          aria-expanded=${open} onClick=${() => setOpen(!open)}>${st.label}<span class="cv-tiny cv-muted">${open ? "▴" : "▾"}</span></button>` : st.label}
      </span>
      <span style="text-align:right">${action ? html`<a role="button" tabindex="0" onClick=${action.run}
        onKeyDown=${(e) => e.key === "Enter" && action.run()}>${action.label}</a>` : null}</span>
    </div>
    ${open && detail ? html`<div class="cv-small" style="padding:0 16px 12px 48px;line-height:1.5">
      <div>${d.error}</div>${d.fix ? html`<div class="cv-muted">${d.fix}</div>` : null}
      <div class="cv-muted cv-tiny" style="margin-top:4px">${d.status === "failed" ? `Failed ${formatDateTime(d.end_time)}` : ""}${d.civitai_page_url ? html` · <a href=${d.civitai_page_url} target="_blank" rel="noopener noreferrer">Model page ↗</a>` : null}</div>
    </div>` : null}
  </div>`;
}

function Downloads({ params = {} }) {
  // Top-level nav view: a plain title. Opened from another view's "Open downloads" link: a breadcrumb back to it.
  const fromView = params.from && params.from !== "downloads" ? params.from : null;
  const d = useStore((s) => s.downloads);
  const active = d.active || [];
  const queue = d.queue || [];
  const paused = d.paused || [];
  const history = d.history || [];
  const now = useNow(queue.some((q) => q.status === "waiting") || history.some((h) => h.retry_at));
  useEffect(() => { refreshDownloads(); }, []);
  const running = active.length + queue.length;

  const clearHistory = async () => {
    if (!(await confirm({ title: "Clear download history?", message: "Finished and failed downloads are removed from this list. Files on disk stay.", confirmLabel: "Clear history" }))) return;
    act("/civitai/clear_history", {}, "History cleared");
  };

  const disk = d.disk;
  const empty = d.loaded && !running && !paused.length && !history.length;
  return html`<div class="cv-view">
    <${ViewHeader} back=${fromView ? { label: fromView.charAt(0).toUpperCase() + fromView.slice(1), onClick: () => back(fromView) } : null} title="Downloads"
      actions=${html`
        ${disk ? html`<span class="cv-muted" title=${disk.path}>Free space on models drive: <span style="color:var(--cv-fg);font-weight:500">${formatBytes(disk.free)}</span></span>` : null}
        ${running ? html`<${Button} icon="pause" onClick=${() => act("/civicomfy/downloads/pause_all", {}, (r) => `Paused ${plural(r?.paused || 0, "download")}`)}>Pause all<//>` : null}
        ${paused.length ? html`<${Button} icon="play" onClick=${() => act("/civicomfy/downloads/resume_all", {}, (r) => `Resumed ${plural(r?.resumed || 0, "download")}`)}>Resume all<//>` : null}`} />
    ${!d.loaded ? html`<div class="cv-empty"><${Spinner} size="lg" /></div>`
      : d.error && !history.length && !running ? html`<${EmptyState} icon="alert-circle" tone="danger" title="Couldn't load downloads" text=${errorText(d.error)}>
          <${Button} icon="refresh" onClick=${refreshDownloads}>Try again<//><//>`
      : empty ? html`<${EmptyState} icon="downloads" title="No downloads yet" text="Models you download from Discover, Gallery, Workflows or Create show up here.">
          <${Button} variant="primary" icon="discover" onClick=${() => navigate("discover")}>Find models<//><//>`
      : html`<div class="cv-scroll"><div class="cv-body" style="gap:22px">
        ${disk && disk.free < 10 * 1024 ** 3 ? html`<div class="cv-callout cv-callout--warning" role="alert">Only ${formatBytes(disk.free)} free on the models drive (${disk.path}).</div>` : null}
        ${active.length ? html`<${Section} title=${`Active · ${active.length}`}>${active.map((x) => html`<${ActiveCard} key=${x.id} d=${x} />`)}<//>` : null}
        ${paused.length ? html`<${Section} title=${`Paused · ${paused.length}`}>${paused.map((x) => html`<${QueueRow} key=${x.id} d=${x} now=${now} paused />`)}<//>` : null}
        ${queue.length ? html`<${Section} title=${`Up next · ${queue.length}`}>${queue.map((x) => html`<${QueueRow} key=${x.id} d=${x} now=${now} />`)}<//>` : null}
        ${history.length ? html`<${Section} title="History" actions=${html`<a role="button" tabindex="0" onClick=${clearHistory}
            onKeyDown=${(e) => e.key === "Enter" && clearHistory()}>Clear history</a>`}>
          <div class="cv-table" role="list">${history.map((x) => html`<${HistoryRow} key=${x.id} d=${x} now=${now} />`)}</div>
        <//>` : null}
      </div></div>`}
  </div>`;
}

export default { id: "downloads", label: "Downloads", icon: "downloads", order: 6, component: Downloads, badge: downloadsBadge };
