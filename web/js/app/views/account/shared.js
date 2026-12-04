// Shared bits for session B's views (Accounts, Library, Bookmarks): scoped CSS, small helpers.
// Colours come only from the --cv-* variables in theme.css.

const CSS = `
.cvb-lead { color: var(--cv-muted-fg); }
.cvb-stack { display: flex; flex-direction: column; gap: 16px; max-width: 1040px; }
.cvb-h2 { font-size: 18px; font-weight: 600; }
.cvb-title { font-weight: 600; }
.cvb-steps { margin: 0; padding-left: 20px; display: flex; flex-direction: column; gap: 6px; line-height: 1.5; }
.cvb-steps a, .cvb-link { color: var(--cv-primary); }
.cvb-avatar { width: 48px; height: 48px; border-radius: 50%; background: var(--cv-muted); display: flex; align-items: center;
  justify-content: center; font-weight: 600; font-size: 18px; flex-shrink: 0; overflow: hidden; }
.cvb-avatar img { width: 100%; height: 100%; object-fit: cover; }
.cvb-tiles { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.cvb-tile { background: var(--cv-bg); border-radius: 10px; padding: 12px; display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.cvb-tile-value { font-size: 16px; }
.cvb-tile-link { font-size: 15px; font-weight: 600; color: var(--cv-primary); background: none; border: 0; padding: 0; text-align: left; cursor: pointer; }
.cvb-buzz { display: flex; gap: 10px; flex-wrap: wrap; font-size: 12px; color: var(--cv-muted-fg); }
.cvb-buzz-dot { width: 7px; height: 7px; border-radius: 50%; display: inline-block; margin-right: 4px; }
.cvb-cap { display: flex; flex-direction: column; gap: 4px; padding: 7px 10px; border-radius: 8px; border: 1px solid var(--cv-border); }
.cvb-cap-row { display: flex; align-items: center; gap: 10px; }
.cvb-cap-state { font-size: 12px; font-weight: 600; }
.cvb-cap-fix { font-size: 12px; color: var(--cv-muted-fg); padding-left: 17px; line-height: 1.5; }
.cvb-note { font-size: 12px; color: var(--cv-muted-fg); line-height: 1.5; }
.cvb-grid2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.cvb-suffix { position: relative; display: flex; align-items: center; }
.cvb-suffix > input { padding-right: 52px; width: 100%; }
.cvb-suffix > span { position: absolute; right: 10px; font-size: 12px; color: var(--cv-muted-fg); pointer-events: none; }
.cvb-hf { flex-direction: row !important; align-items: center; padding: 16px 20px !important; }
.cvb-hf-mark { width: 40px; height: 40px; border-radius: 10px; display: flex; align-items: center; justify-content: center;
  font-weight: 700; color: var(--cv-warning); background: color-mix(in srgb, var(--cv-warning) 18%, var(--cv-card)); flex-shrink: 0; }
.cvb-tier { font-size: 11px; font-weight: 600; border-radius: 9999px; padding: 2px 8px; }
.cvb-tier--member { background: color-mix(in srgb, var(--cv-warning) 18%, var(--cv-card)); color: var(--cv-warning); }
.cvb-tier--free { background: var(--cv-secondary); color: var(--cv-muted-fg); }

/* Library */
.cvb-lib { display: flex; flex: 1; min-height: 0; }
.cvb-folders { width: 220px; flex-shrink: 0; border-right: 1px solid var(--cv-border); overflow-y: auto; padding: 12px 8px;
  display: flex; flex-direction: column; gap: 2px; }
.cvb-folder { display: flex; align-items: center; gap: 8px; height: 32px; padding: 0 10px; border: 0; border-radius: 8px;
  background: transparent; color: var(--cv-muted-fg); font-weight: 500; text-align: left; width: 100%; flex-shrink: 0; }
.cvb-folder:hover { background: var(--cv-accent); color: var(--cv-fg); }
.cvb-folder[aria-current="true"] { background: var(--cv-muted); color: var(--cv-fg); font-weight: 600; }
.cvb-folder > span:first-of-type { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cvb-count { font-size: 11.5px; color: var(--cv-muted-fg); font-variant-numeric: tabular-nums; }
.cvb-group-head { display: flex; align-items: baseline; gap: 8px; padding: 4px 2px; }
.cvb-group-head h2 { font-size: 14px; font-weight: 600; }
.cvb-rows { display: flex; flex-direction: column; gap: 6px; }
.cvb-file { display: flex; gap: 12px; align-items: flex-start; padding: 10px 12px; border-radius: 10px; background: var(--cv-card);
  border: 1px solid var(--cv-border-soft, var(--cv-border)); }
.cvb-file-thumb { width: 52px; height: 52px; flex-shrink: 0; border-radius: 8px; overflow: hidden; background: var(--cv-muted); }
.cvb-file-thumb .cv-thumb { width: 52px; height: 52px; }
.cvb-file-thumb .cv-thumb-veil span { display: none; }
.cvb-file-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.cvb-file-name { font-weight: 600; }
.cvb-file-id { font-size: 12.5px; color: var(--cv-fg); }
.cvb-file-meta { font-size: 12px; color: var(--cv-muted-fg); }
.cvb-file-badges { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 2px; }
.cvb-file-side { display: flex; flex-direction: column; align-items: flex-end; gap: 6px; flex-shrink: 0; }
.cvb-companions { display: flex; flex-direction: column; gap: 4px; margin-top: 4px; padding: 8px 10px; border-radius: 8px;
  background: color-mix(in srgb, var(--cv-warning) 8%, var(--cv-card)); }
.cvb-scanbar { display: flex; align-items: center; gap: 12px; padding: 10px 16px; border-bottom: 1px solid var(--cv-border); }
.cvb-scanbar .cv-progress { flex: 1; max-width: 360px; }
.cvb-toolbar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
`;

let injected = false;
export function ensureStyles() {
  if (injected || typeof document === "undefined") return;
  injected = true;
  const el = document.createElement("style");
  el.dataset.civicomfy = "session-b";
  el.textContent = CSS;
  document.head.appendChild(el);
}

/** "Gold member", "Founder member", "Free". */
export function tierLabel(user) {
  if (!user) return null;
  const t = String(user.tier || "").toLowerCase();
  if (user.is_member || (t && t !== "free")) {
    const name = t && t !== "member" ? t[0].toUpperCase() + t.slice(1) : "";
    return name ? `${name} member` : "Member";
  }
  return "Free";
}

/** Seconds since the epoch (Python time.time()) -> ms, for format.js. */
export const secs = (v) => (typeof v === "number" ? v * 1000 : v);

export const API_KEYS_URL = "https://civitai.com/user/account";

/** What each scope is called on Civitai's key form, for the "Not allowed" fixes. */
export const SCOPE_NAMES = {
  download: "Models: Read",
  bookmarks: "Collections: Read",
  vault: "Vault: Read",
  generate: "AI Services: Write",
  post: "Media: Write",
  buzz: "Buzz: Read",
};

export function scopeFix(...caps) {
  const names = caps.map((c) => SCOPE_NAMES[c]).filter(Boolean);
  const need = names.length ? ` with ${names.join(" and ")}` : "";
  return `Add a new key${need} on civitai.com → Account → API Keys, then use Replace key.`;
}
