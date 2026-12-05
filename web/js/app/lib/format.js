// Plain formatting helpers: sizes, counts, times. Voice: "Missing · 11.9 GB", "3 min left".

export function formatBytes(bytes, { digits = 1 } = {}) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n < 0) return "";
  if (n < 1024) return `${Math.round(n)} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  const d = v >= 100 || i === 0 ? 0 : digits;
  return `${v.toFixed(d)} ${units[i]}`;
}

export function formatSpeed(bytesPerSecond) {
  const n = Number(bytesPerSecond);
  if (!Number.isFinite(n) || n <= 0) return "";
  return `${formatBytes(n)}/s`;
}

/** 48213 -> "48k", 1530000 -> "1.5M" */
export function formatCount(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return "0";
  if (n < 1000) return String(Math.round(n));
  if (n < 10000) return `${(n / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  if (n < 1e6) return `${Math.round(n / 1000)}k`;
  return `${(n / 1e6).toFixed(1).replace(/\.0$/, "")}M`;
}

/** seconds -> "6 s left", "3 min left", "1 h 20 min left" */
export function formatEta(seconds) {
  const s = Number(seconds);
  if (!Number.isFinite(s) || s <= 0) return "";
  if (s < 60) return `${Math.ceil(s)} s left`;
  if (s < 3600) return `${Math.round(s / 60)} min left`;
  const h = Math.floor(s / 3600);
  const m = Math.round((s % 3600) / 60);
  return m ? `${h} h ${m} min left` : `${h} h left`;
}

export function formatDuration(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60 ? `${s % 60} s` : ""}`.trim();
  return `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
}

export function toDate(value) {
  if (value === null || value === undefined || value === "") return null;
  const d = typeof value === "number" ? new Date(value < 1e12 ? value * 1000 : value) : new Date(value);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function formatDate(value) {
  const d = toDate(value);
  return d ? d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "";
}

export function formatDateTime(value) {
  const d = toDate(value);
  return d ? d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
}

/** "just now", "5 min ago", "3 h ago", "2 days ago", else a date. */
export function timeAgo(value) {
  const d = toDate(value);
  if (!d) return "";
  const s = (Date.now() - d.getTime()) / 1000;
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  if (s < 86400 * 14) return `${Math.round(s / 86400)} days ago`;
  return formatDate(d);
}

/** Time until a date: "4 days", "6 h", "20 min". Empty when it's past. */
export function timeUntil(value) {
  const d = toDate(value);
  if (!d) return "";
  const s = (d.getTime() - Date.now()) / 1000;
  if (s <= 0) return "";
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min`;
  if (s < 86400 * 2) return `${Math.round(s / 3600)} h`;
  return `${Math.round(s / 86400)} days`;
}

export function plural(n, one, many = `${one}s`) {
  return `${n} ${Number(n) === 1 ? one : many}`;
}

/** Civitai nsfwLevel bit flags -> label. */
export function nsfwLabel(level) {
  const n = Number(level) || 0;
  if (n >= 32) return "Blocked";
  if (n >= 16) return "XXX";
  if (n >= 8) return "X";
  if (n >= 4) return "R";
  if (n >= 2) return "PG-13";
  return "PG";
}

export const NSFW_LEVELS = [
  { value: 0, label: "Never blur" },
  { value: 2, label: "PG-13 and above" },
  { value: 4, label: "R and above" },
  { value: 8, label: "X and above" },
  { value: 16, label: "XXX only" },
];

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(String(text));
    return true;
  } catch (_) {
    try {
      const ta = document.createElement("textarea");
      ta.value = String(text);
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    } catch (__) {
      return false;
    }
  }
}
