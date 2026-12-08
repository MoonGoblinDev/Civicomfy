// Live download state in store.downloads = {active, queue, history, loaded, error}.
// Pushed by the server as "civicomfy.download" websocket events; /civitai/status is fetched on start, after each
// finished download, and polled only as a fallback while something is running and no events arrive.
import { store } from "../store.js";
import { getJson } from "../api.js";
import { onComfyEvent, onReconnect } from "../events.js";

const TERMINAL = new Set(["completed", "failed", "cancelled", "paused"]);
let started = false;
let lastEventAt = 0;
let pollTimer = null;
let refreshing = null;

function setDownloads(patch) {
  store.set((s) => ({ downloads: { ...s.downloads, ...patch } }));
}

export async function refreshDownloads() {
  if (refreshing) return refreshing;
  refreshing = (async () => {
    try {
      const data = await getJson("/civitai/status");
      setDownloads({
        active: Array.isArray(data?.active) ? data.active : [],
        queue: Array.isArray(data?.queue) ? data.queue : [],
        history: Array.isArray(data?.history) ? data.history : [],
        paused: Array.isArray(data?.paused) ? data.paused : [],
        disk: data?.disk || store.get().downloads.disk || null,
        canShowFiles: data?.can_show_files === true,
        loaded: true,
        error: null,
      });
    } catch (e) {
      setDownloads({ loaded: true, error: e });
    } finally {
      refreshing = null;
    }
    schedulePoll();
  })();
  return refreshing;
}

function runningCount(d = store.get().downloads) {
  return (d.active?.length || 0) + (d.queue?.length || 0);
}

function schedulePoll() {
  clearTimeout(pollTimer);
  if (!runningCount()) return;
  // Events normally keep us current; poll only if none arrived recently.
  const quiet = Date.now() - lastEventAt > 4000;
  pollTimer = setTimeout(() => {
    if (Date.now() - lastEventAt > 4000) refreshDownloads();
    else schedulePoll();
  }, quiet ? 2000 : 4000);
}

function applyEvent(ev) {
  if (!ev || !ev.id) return;
  lastEventAt = Date.now();
  const d = store.get().downloads;
  if (ev.status === "queued" || TERMINAL.has(ev.status) || ev.status === "starting") {
    // Membership changed (queued -> active -> history): take the server's full picture.
    refreshDownloads();
    return;
  }
  const inActive = d.active.some((x) => x.id === ev.id);
  if (!inActive) {
    refreshDownloads();
    return;
  }
  const patch = { status: ev.status, progress: ev.progress, speed: ev.speed, eta: ev.eta, error: ev.error ?? null };
  if (ev.total_size) patch.known_size = ev.total_size;
  if (ev.connection_type) patch.connection_type = ev.connection_type;
  setDownloads({ active: d.active.map((x) => (x.id === ev.id ? { ...x, ...patch } : x)) });
}

/** Start following downloads (idempotent). Called by the shell on setup. */
export function startDownloads() {
  if (started) return;
  started = true;
  onComfyEvent("civicomfy.download", applyEvent);
  onReconnect(() => refreshDownloads());
  refreshDownloads();
}

/** Number shown on the nav item and the action-bar button. */
export function downloadsBadge(state) {
  const n = runningCount(state.downloads);
  return n > 0 ? n : null;
}
