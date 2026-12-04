// Lucide-style stroke icons (24×24 grid, 2px stroke, round caps). Shapes follow the ISC-licensed Lucide set.
//   html`<${Icon} name="download" size=${16} />`   Unknown names render an empty box (and warn once).
import { html } from "../html.js";

const c = (cx, cy, r) => `M${cx - r} ${cy}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0`;

export const ICONS = {
  // Nav (from the design)
  discover: `${c(12, 12, 10)}M16.2 7.8l-2.1 6.4-6.3 2.1 2.1-6.4z`,
  gallery: "M3 5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM21 15l-5-5L5 21M8.5 10a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3",
  create: "M12 3l1.9 5.6 5.6 1.4-5.6 1.9L12 17.5l-1.9-5.6L4.5 10l5.6-1.4zM19 17v4M17 19h4",
  workflows: `M6 3v6M6 15v6${c(18, 6, 3)}${c(6, 12, 3)}M18 9a9 9 0 0 1-9 9`,
  library: "M4 4h6v16H4zM14 4l6 1.5-3.5 14.5-6-1.5z",
  bookmarks: "M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z",
  downloads: "M12 3v12m-5-5 5 5 5-5M5 21h14",
  settings: "M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6",
  accounts: `${c(12, 8, 4)}M4 21a8 8 0 0 1 16 0`,

  // Actions
  search: `${c(11, 11, 7)}m20 20-3.5-3.5`,
  x: "M18 6 6 18M6 6l12 12",
  check: "M20 6 9 17l-5-5",
  plus: "M12 5v14M5 12h14",
  minus: "M5 12h14",
  "chevron-left": "m15 18-6-6 6-6",
  "chevron-right": "m9 18 6-6-6-6",
  "chevron-down": "m6 9 6 6 6-6",
  "chevron-up": "m18 15-6-6-6 6",
  "arrow-left": "M19 12H5m7 7-7-7 7-7",
  "arrow-right": "M5 12h14m-7-7 7 7-7 7",
  download: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3",
  upload: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12",
  pause: "M7 4h3v16H7zM14 4h3v16h-3z",
  play: "M7 4l13 8-13 8z",
  stop: "M6 6h12v12H6z",
  retry: "M3 12a9 9 0 0 1 15.5-6.2L21 8M21 3v5h-5M21 12a9 9 0 0 1-15.5 6.2L3 16M3 21v-5h5",
  refresh: "M3 12a9 9 0 0 1 15.5-6.2L21 8M21 3v5h-5M21 12a9 9 0 0 1-15.5 6.2L3 16M3 21v-5h5",
  trash: "M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M10 11v6M14 11v6",
  external: "M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6",
  copy: "M9 9h11v11H9zM5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1",
  link: "M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  filter: "M22 3H2l8 9.5V19l4 2v-8.5z",
  sort: "M3 6h18M6 12h12M10 18h4",
  eye: `M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z${c(12, 12, 3)}`,
  "eye-off": "M9.9 4.2A10 10 0 0 1 12 4c6.5 0 10 8 10 8a17 17 0 0 1-2.2 3.2M6.6 6.6A17 17 0 0 0 2 12s3.5 8 10 8a9.7 9.7 0 0 0 5.4-1.6M14.1 14.1a3 3 0 0 1-4.2-4.2M2 2l20 20",
  folder: "M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9l-.8-1.2A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2z",
  "folder-open": "M6 14l1.5-2.9A2 2 0 0 1 9.2 10H20a2 2 0 0 1 1.9 2.5l-1.5 6A2 2 0 0 1 18.4 20H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.7.9l.8 1.2a2 2 0 0 0 1.7.9H18a2 2 0 0 1 2 2v2",
  file: "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6",
  "hard-drive": "M22 12H2M5.5 5.1 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.8 4H7.2a2 2 0 0 0-1.7 1.1zM6 16h.01M10 16h.01",
  bookmark: "M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z",
  heart: "M19 14c1.5-1.5 3-3.2 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.8 0-3 .5-4.5 2-1.5-1.5-2.7-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4 3 5.5l7 7z",
  star: "m12 2 3.1 6.3 6.9 1-5 4.9 1.2 6.8L12 17.8 5.8 21l1.2-6.8-5-4.9 6.9-1z",
  image: `M3 5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM21 15l-5-5L5 21${c(8.5, 8.5, 1.5)}`,
  user: `${c(12, 8, 4)}M4 21a8 8 0 0 1 16 0`,
  key: `${c(7.5, 15.5, 5.5)}M21 2l-9.6 9.6M15.5 7.5l3 3L22 7l-3-3`,
  lock: "M5 11h14v10H5zM7 11V7a5 5 0 0 1 10 0v4",
  clock: `${c(12, 12, 10)}M12 6v6l4 2`,
  calendar: "M3 6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM16 2v4M8 2v4M3 10h18",
  info: `${c(12, 12, 10)}M12 16v-4M12 8h.01`,
  alert: "M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0zM12 9v4M12 17h.01",
  "alert-circle": `${c(12, 12, 10)}M12 8v4M12 16h.01`,
  "check-circle": `${c(12, 12, 10)}m8 12 3 3 5-6`,
  "x-circle": `${c(12, 12, 10)}m15 9-6 6M9 9l6 6`,
  ban: `${c(12, 12, 10)}M4.9 4.9l14.2 14.2`,
  shield: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z",
  "shield-alert": "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10zM12 8v4M12 16h.01",
  globe: `${c(12, 12, 10)}M2 12h20M12 2a15 15 0 0 1 4 10 15 15 0 0 1-4 10 15 15 0 0 1-4-10 15 15 0 0 1 4-10z`,
  zap: "M13 2 3 14h9l-1 8 10-12h-9z",
  cloud: "M17.5 19H9a7 7 0 1 1 6.7-9h1.8a4.5 4.5 0 1 1 0 9z",
  cpu: "M5 5h14v14H5zM9 9h6v6H9zM9 1v4M15 1v4M9 19v4M15 19v4M1 9h4M1 15h4M19 9h4M19 15h4",
  box: "M21 8a2 2 0 0 0-1-1.7l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.7l7 4a2 2 0 0 0 2 0l7-4a2 2 0 0 0 1-1.7zM3.3 7 12 12l8.7-5M12 22V12",
  tag: `M12.6 2.6A2 2 0 0 0 11.2 2H4a2 2 0 0 0-2 2v7.2a2 2 0 0 0 .6 1.4l8.7 8.7a2.4 2.4 0 0 0 3.4 0l6.6-6.6a2.4 2.4 0 0 0 0-3.4z${c(7.5, 7.5, 0.5)}`,
  hash: "M4 9h16M4 15h16M10 3 8 21M16 3l-2 18",
  grid: "M3 3h7v7H3zM14 3h7v7h-7zM14 14h7v7h-7zM3 14h7v7H3z",
  list: "M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01",
  sparkles: "M12 3l1.9 5.6 5.6 1.4-5.6 1.9L12 17.5l-1.9-5.6L4.5 10l5.6-1.4z",
  wand: "M15 4V2M15 16v-2M8 9h2M20 9h2M17.8 11.8 19 13M17.8 6.2 19 5M3 21l9-9M12.2 6.2 11 5",
  send: "m22 2-7 20-4-9-9-4zM22 2 11 13",
  coins: `${c(8, 8, 6)}M18.1 10.4A6 6 0 1 1 10.3 18M7 6h1v4M16.7 13.9l.7.7-2.8 2.8`,
  gift: "M3 8h18v4H3zM12 8v13M19 12v7a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-7M7.5 8a2.5 2.5 0 0 1 0-5C10 3 12 8 12 8s2-5 4.5-5a2.5 2.5 0 0 1 0 5",
  layers: "m12 2 10 5-10 5L2 7zM2 17l10 5 10-5M2 12l10 5 10-5",
  history: "M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l4 2",
  archive: "M2 3h20v5H2zM4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8M10 12h4",
  "log-out": "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9",
  video: "M3 6a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM17 10l4-2.5v9L17 14",
  audio: `M9 18V5l12-2v13${c(6, 18, 3)}${c(18, 16, 3)}`,
  hf: `${c(12, 12, 9)}M8.5 10h.01M15.5 10h.01M8.5 14.5c1 1.3 2.2 2 3.5 2s2.5-.7 3.5-2`,
  civitai: "M12 2 3.5 7v10L12 22l8.5-5V7zM15.5 9.5a4 4 0 1 0 0 5",
};

const warned = new Set();

export function Icon({ name, size = 16, strokeWidth = 2, label = null, class: cls = "", style = "" }) {
  const d = ICONS[name];
  if (!d && !warned.has(name)) {
    warned.add(name);
    console.warn(`[Civicomfy] Unknown icon: ${name}`);
  }
  const a11y = label ? { role: "img", "aria-label": label } : { "aria-hidden": "true" };
  return html`<svg class=${`cv-icon ${cls}`} style=${style} width=${size} height=${size} viewBox="0 0 24 24" fill="none"
    stroke="currentColor" stroke-width=${strokeWidth} stroke-linecap="round" stroke-linejoin="round" focusable="false" ...${a11y}>
    ${d ? html`<path d=${d} />` : null}
  </svg>`;
}

/** The Civicomfy mark: tile in the palette's primary colour (inside the window). */
export function Mark({ size = 24, mono = false }) {
  if (mono) {
    return html`<svg class="cv-icon" width=${size} height=${size} viewBox="0 0 64 64" aria-hidden="true">
      <path d="M42.6 21.4A15 15 0 1 0 42.6 42.6" fill="none" stroke="currentColor" stroke-width="8" stroke-linecap="round" />
      <circle cx="42.6" cy="42.6" r="7" fill="currentColor" /></svg>`;
  }
  return html`<svg class="cv-icon" width=${size} height=${size} viewBox="0 0 64 64" role="img" aria-label="Civicomfy">
    <rect width="64" height="64" rx="16" fill="var(--cv-primary)" />
    <path d="M42.6 21.4A15 15 0 1 0 42.6 42.6" fill="none" stroke="#fff" stroke-width="7" stroke-linecap="round" />
    <path d="M32 24v12M27 31.5l5 5 5-5" fill="none" stroke="#fff" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" />
    <circle cx="42.6" cy="42.6" r="6" fill="#fff" /></svg>`;
}
