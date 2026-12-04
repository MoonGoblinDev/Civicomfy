// AudioPlayer (session B, in A's components with A's OK): play/pause, a waveform you can click or drag to seek, time, and download.
// Colours come from the --cv-* theme variables only. The waveform is decoded from the file with Web Audio (no
// library); if decoding fails it falls back to a plain progress bar.
//   <AudioPlayer src=${url} title="song.mp3" compact />          (compact: one line, for queue tiles)
import { html, useState, useEffect, useRef, useCallback } from "../html.js";
import { Icon } from "./Icon.js";

const BARS = 96;
const peaksCache = new Map();

async function loadPeaks(src) {
  if (peaksCache.has(src)) return peaksCache.get(src);
  const p = (async () => {
    const res = await fetch(src);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const buf = await res.arrayBuffer();
    const Ctx = window.AudioContext || window.webkitAudioContext;
    const ctx = new Ctx();
    try {
      const audio = await ctx.decodeAudioData(buf);
      const data = audio.getChannelData(0);
      const step = Math.max(1, Math.floor(data.length / BARS));
      const peaks = [];
      for (let i = 0; i < BARS; i++) {
        let max = 0;
        for (let j = i * step, end = Math.min(data.length, (i + 1) * step); j < end; j += 16) {
          const v = Math.abs(data[j]);
          if (v > max) max = v;
        }
        peaks.push(max);
      }
      const top = Math.max(...peaks, 0.001);
      return { peaks: peaks.map((v) => v / top), duration: audio.duration };
    } finally {
      ctx.close?.();
    }
  })();
  peaksCache.set(src, p);
  p.catch(() => peaksCache.delete(src));
  return p;
}

function cssVar(el, name, fallback) {
  const v = el ? getComputedStyle(el).getPropertyValue(name).trim() : "";
  return v || fallback;
}

function fmtTime(s) {
  if (!Number.isFinite(s) || s < 0) return "0:00";
  const m = Math.floor(s / 60);
  return `${m}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
}

const CSS = `
.cvb-player { display: flex; align-items: center; gap: 10px; padding: 8px 10px; border-radius: 10px;
  background: var(--cv-secondary); min-width: 0; }
.cvb-player--compact { padding: 6px 8px; gap: 8px; }
.cvb-player-play { width: 34px; height: 34px; border-radius: 50%; border: 0; display: flex; align-items: center;
  justify-content: center; background: var(--cv-primary); color: var(--cv-on-primary, #fff); flex-shrink: 0; cursor: pointer; }
.cvb-player--compact .cvb-player-play { width: 28px; height: 28px; }
.cvb-player-wave { flex: 1; min-width: 60px; height: 40px; cursor: pointer; display: block; border-radius: 4px; }
.cvb-player--compact .cvb-player-wave { height: 26px; }
.cvb-player-wave:focus-visible { outline: 2px solid var(--cv-ring, var(--cv-primary)); outline-offset: 2px; }
.cvb-player-time { font-size: 11.5px; color: var(--cv-muted-fg); font-variant-numeric: tabular-nums; white-space: nowrap; }
.cvb-player-dl { color: var(--cv-muted-fg); display: flex; padding: 4px; border-radius: 6px; }
.cvb-player-dl:hover { color: var(--cv-fg); background: var(--cv-accent); }
.cvb-player-col { display: flex; flex-direction: column; gap: 2px; flex: 1; min-width: 0; }
.cvb-player-title { font-size: 12px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
`;
let styled = false;
function ensureStyles() {
  if (styled || typeof document === "undefined") return;
  styled = true;
  const el = document.createElement("style");
  el.dataset.civicomfy = "audio-player";
  el.textContent = CSS;
  document.head.appendChild(el);
}

export function AudioPlayer({ src, title = null, compact = false, download = true, durationHint = null }) {
  ensureStyles();
  const audioRef = useRef(null);
  const canvasRef = useRef(null);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(durationHint || 0);
  const [peaks, setPeaks] = useState(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let live = true;
    setPeaks(null);
    setFailed(false);
    if (!src) return undefined;
    loadPeaks(src).then((r) => { if (live) { setPeaks(r.peaks); if (r.duration) setDuration(r.duration); } })
      .catch(() => live && setFailed(true));
    return () => { live = false; };
  }, [src]);

  const draw = useCallback(() => {
    const c = canvasRef.current;
    if (!c) return;
    const dpr = window.devicePixelRatio || 1;
    const w = c.clientWidth, h = c.clientHeight;
    if (!w || !h) return;
    if (c.width !== w * dpr || c.height !== h * dpr) { c.width = w * dpr; c.height = h * dpr; }
    const g = c.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    const played = cssVar(c, "--cv-primary", "#3b82f6");
    const rest = cssVar(c, "--cv-muted-fg", "#888");
    const frac = duration ? Math.min(1, time / duration) : 0;
    const list = peaks || Array.from({ length: BARS }, () => 0.12);
    const bw = w / list.length;
    list.forEach((p, i) => {
      const bh = Math.max(2, p * (h - 2));
      g.fillStyle = (i + 0.5) / list.length <= frac ? played : rest;
      g.globalAlpha = peaks ? 1 : 0.35;
      g.fillRect(i * bw + bw * 0.15, (h - bh) / 2, Math.max(1, bw * 0.7), bh);
    });
    g.globalAlpha = 1;
  }, [peaks, time, duration]);

  useEffect(draw, [draw]);
  useEffect(() => {
    const c = canvasRef.current;
    if (!c || typeof ResizeObserver === "undefined") return undefined;
    const ro = new ResizeObserver(() => draw());
    ro.observe(c);
    return () => ro.disconnect();
  }, [draw]);

  const toggle = (e) => {
    e?.stopPropagation?.();
    const a = audioRef.current;
    if (!a) return;
    if (a.paused) {
      document.querySelectorAll("audio[data-cvb-player]").forEach((other) => { if (other !== a) other.pause(); });
      a.play().catch(() => setFailed(true));
    } else a.pause();
  };
  const seekTo = (frac) => {
    const a = audioRef.current;
    if (!a || !duration) return;
    a.currentTime = Math.max(0, Math.min(1, frac)) * duration;
    setTime(a.currentTime);
  };
  const onPointer = (e) => {
    e.stopPropagation();
    const r = e.currentTarget.getBoundingClientRect();
    seekTo((e.clientX - r.left) / r.width);
  };
  const onKey = (e) => {
    const a = audioRef.current;
    if (!a) return;
    if (e.key === " " || e.key === "Enter") { e.preventDefault(); toggle(); }
    else if (e.key === "ArrowRight") { e.preventDefault(); a.currentTime = Math.min(duration, a.currentTime + 5); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); a.currentTime = Math.max(0, a.currentTime - 5); }
    e.stopPropagation();
  };

  const timeText = `${fmtTime(time)} / ${fmtTime(duration)}`;
  return html`<div class=${`cvb-player${compact ? " cvb-player--compact" : ""}`} onClick=${(e) => e.stopPropagation()}>
    <audio ref=${audioRef} src=${src} preload="metadata" data-cvb-player
      onPlay=${() => setPlaying(true)} onPause=${() => setPlaying(false)} onEnded=${() => { setPlaying(false); setTime(0); }}
      onTimeUpdate=${(e) => setTime(e.currentTarget.currentTime)}
      onLoadedMetadata=${(e) => { if (Number.isFinite(e.currentTarget.duration)) setDuration(e.currentTarget.duration); }}
      onError=${() => setFailed(true)}></audio>
    <button type="button" class="cvb-player-play" onClick=${toggle} aria-label=${playing ? "Pause" : "Play"}>
      <${Icon} name=${playing ? "pause" : "play"} size=${compact ? 13 : 15} /></button>
    <div class="cvb-player-col">
      ${title && !compact ? html`<span class="cvb-player-title" title=${title}>${title}</span>` : null}
      <canvas ref=${canvasRef} class="cvb-player-wave" role="slider" tabindex="0" aria-label=${`Seek${title ? ` in ${title}` : ""}`}
        aria-valuemin="0" aria-valuemax=${Math.round(duration) || 0} aria-valuenow=${Math.round(time)} aria-valuetext=${timeText}
        onPointerDown=${onPointer} onKeyDown=${onKey}></canvas>
    </div>
    <span class="cvb-player-time">${failed && !duration ? "Can't play" : timeText}</span>
    ${download && src ? html`<a class="cvb-player-dl" href=${src} download=${title || ""} aria-label="Download" title="Download"
      onClick=${(e) => e.stopPropagation()}><${Icon} name="download" size=${14} /></a>` : null}
  </div>`;
}
