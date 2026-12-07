// Thumb (with NSFW blur), ModelCard and FileRow.
import { html, cx, useState, useEffect } from "../html.js";
import { Icon } from "./Icon.js";
import { Badge, StatusDot } from "./core.js";
import { useStore } from "../store.js";
import { formatBytes, formatCount, nsfwLabel, timeUntil } from "../lib/format.js";

const revealed = new Set();
const revealListeners = new Set();  // every mounted Thumb: a reveal / hide shows on each copy of the image
function setRevealed(key, on) {
  if (on) revealed.add(key);
  else revealed.delete(key);
  revealListeners.forEach((fn) => fn());
}

/** A Civitai image URL resized on Civitai's CDN (`/width=N/`), so grids don't load originals. */
export function civitaiImageUrl(url, width = 450) {
  if (!url || typeof url !== "string") return url;
  if (!/image\.civitai\.com|imagecache\.civitai\.com|civitai\.(com|red|green)/.test(url)) return url;
  // .../<uuid>/<options>/<name> where options is e.g. "width=450", "original=true" or
  // "anim=false,transcode=true,width=450" (a video's poster frame): change only the width in it.
  const parts = url.split("/");
  // Search hits have no file name: the options are the last segment.
  const last = parts.length - 1;
  const i = parts[last].includes("=") && !parts[last].includes(".") ? last
    : parts.length >= 2 && parts[last - 1].includes("=") ? last - 1 : -1;
  if (i >= 0) {
    const opts = parts[i].split(",").filter((o) => !/^(width|original)=/.test(o));
    parts[i] = [...opts, `width=${width}`].join(",");
    return parts.join("/");
  }
  const j = url.lastIndexOf("/");
  return j > 0 ? `${url.slice(0, j)}/width=${width}${url.slice(j)}` : url;
}

export function isVideoUrl(url, type = null) {
  const u = String(url || "");
  // Civitai's poster frame of a video (".../anim=false,transcode=true,width=450/x.mp4") is a JPEG despite the name.
  if (/[/,]anim=false[,/]/.test(u)) return false;
  return type === "video" || /\.(mp4|webm|mov)(\?|$)/i.test(u);
}

/**
 * Thumb: image or video with NSFW blur. Props: src, type ("image" | "video"), nsfwLevel, blurAt (defaults to the
 * Settings value), alt, height (px or CSS), ratio ("4/5"), width (CDN resize, Civitai only), revealKey (keeps a
 * reveal across re-renders), badges (bottom-left vnodes), topBadges (top-right), rounded, class.
 * Clicking a blurred thumb reveals it (the click doesn't reach the parent).
 */
export function Thumb({ src, type = null, nsfwLevel = 0, blurAt = null, alt = "", height = null, ratio = null, width = 450,
  revealKey = null, badges = null, topBadges = null, rounded = 0, class: cls = "", style = "", onClick = null, controls = false }) {
  const threshold = useStore((s) => (blurAt !== null ? blurAt : s.prefs.nsfwBlurMinLevel));
  const key = revealKey || src || "";
  const [, bump] = useState(0);
  useEffect(() => {
    const fn = () => bump((n) => n + 1);
    revealListeners.add(fn);
    return () => revealListeners.delete(fn);
  }, []);
  const [failed, setFailed] = useState(false);
  const level = Number(nsfwLevel) || 0;
  const mature = threshold > 0 && level >= threshold;
  const blur = mature && !revealed.has(key);
  const video = isVideoUrl(src, type);
  const url = video ? src : civitaiImageUrl(src, width);
  const box = [
    height ? `height:${typeof height === "number" ? `${height}px` : height}` : "",
    ratio ? `aspect-ratio:${ratio}` : "",
    rounded ? `border-radius:${rounded}px` : "",
    style,
  ].filter(Boolean).join(";");
  const reveal = (e) => {
    e.stopPropagation();
    e.preventDefault();
    setRevealed(key, true);
  };
  const hide = (e) => {
    e.stopPropagation();
    e.preventDefault();
    setRevealed(key, false);
  };
  return html`<div class=${cx("cv-thumb", blur && "cv-blurred", cls)} style=${box} onClick=${onClick}>
    ${!src || failed ? html`<div class="cv-thumb-empty"><${Icon} name="image" size=${22} /></div>`
      : video && controls && !blur ? html`<video src=${url} controls autoplay loop playsinline aria-label=${alt}
          onError=${() => setFailed(true)}></video>`
      : video ? html`<video src=${url} muted loop playsinline preload="metadata" aria-label=${alt}
          onMouseEnter=${(e) => !blur && e.currentTarget.play?.().catch(() => {})}
          onMouseLeave=${(e) => e.currentTarget.pause?.()} onError=${() => setFailed(true)}></video>`
        : html`<img src=${url} alt=${alt} loading="lazy" decoding="async" referrerpolicy="no-referrer" onError=${() => setFailed(true)} />`}
    ${blur ? html`<button type="button" class="cv-thumb-veil" onClick=${reveal} aria-label=${`Show ${nsfwLabel(level)} image`}>
      <${Icon} name="eye-off" size=${18} /><span>${nsfwLabel(level)}</span><span class="cv-tiny" style="font-weight:500">Click to show</span>
    </button>` : null}
    ${mature && !blur ? html`<button type="button" class="cv-thumb-hide" onClick=${hide} aria-label="Hide this image again"
      title="Hide again"><${Icon} name="eye-off" size=${14} /></button>` : null}
    ${topBadges ? html`<div class="cv-thumb-badges-top">${topBadges}</div>` : null}
    ${badges ? html`<div class="cv-thumb-badges">${badges}</div>` : null}
  </div>`;
}

/**
 * The state line of a model: {tone, label}. Uses item.state when set, else installed / gating flags.
 * flags: {early_access: {ends_at} | null, paid, generation_only, archived}
 */
export function modelState(item) {
  if (item?.state && item.state.label) return item.state;
  const f = item?.flags || {};
  if (item?.installed) return { tone: "success", label: "Installed" };
  if (f.archived) return { tone: "muted", label: "Archived" };
  if (f.generation_only) return { tone: "warning", label: "Generation only" };
  return null;
}

/**
 * ModelCard: a Discover / Bookmarks / Library card. item (Discover search shape):
 *   {id, source, name, type, base_model, creator: {username}, image: {url, type, nsfw_level},
 *    stats: {downloads, likes}, size_bytes, flags, installed}
 * Props: onOpen(item), selected, extra (vnode under the meta line), actions (vnode in the footer, right side).
 */
export function ModelCard({ item, onOpen, selected = false, extra = null, actions = null, imageHeight = 176 }) {
  // Generation only is an access badge on the image, like Paid / Early access, not a footer state.
  const genOnly = !!item.flags?.generation_only && !item.installed && !item.state?.label;
  const st = genOnly ? null : modelState(item);
  const creator = item.creator?.username || item.creator || "";
  const stats = item.stats || {};
  const meta = [
    creator ? `by ${creator}` : null,
    stats.downloads !== undefined && stats.downloads !== null ? `↓ ${formatCount(stats.downloads)}` : null,
    stats.likes !== undefined && stats.likes !== null ? `♥ ${formatCount(stats.likes)}` : null,
  ].filter(Boolean).join(" · ");
  const badges = html`${item.type ? html`<${Badge} tone="overlay">${item.type}<//>` : null}
    ${item.base_model ? html`<${Badge} tone="overlay">${item.base_model}<//>` : null}`;
  const { paid, early_access: earlyAccess } = item.flags || {};
  const earlyAccessLeft = timeUntil(earlyAccess?.ends_at);
  const accessBadges = paid || earlyAccess || genOnly ? html`
    ${genOnly ? html`<${Badge} tone="overlay" title="The creator allows generation only: it runs on Civitai, not downloadable">Generation only<//>` : null}
    ${paid ? html`<${Badge} tone="overlay">Paid<//>` : null}
    ${earlyAccess ? html`<${Badge} tone="overlay" title=${earlyAccessLeft ? `Early access ends in ${earlyAccessLeft}` : undefined}>Early access<//>` : null}` : null;
  return html`<article class=${cx("cv-mcard", selected && "cv-selected")} tabindex="0" role="button"
       aria-label=${[item.name, item.type, item.base_model, genOnly && "Generation only", paid && "Paid", earlyAccess && "Early access", st?.label].filter(Boolean).join(", ")}
      onClick=${() => onOpen?.(item)} onKeyDown=${(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpen?.(item); } }}>
    <${Thumb} src=${item.image?.url} type=${item.image?.type} nsfwLevel=${item.image?.nsfw_level ?? item.nsfw_level ?? 0}
      revealKey=${`model-${item.source}-${item.id}`} height=${imageHeight} badges=${badges} topBadges=${accessBadges} alt="" />
    <div class="cv-mcard-body">
      <span class="cv-mcard-name cv-ellipsis" title=${item.name}>${item.name}</span>
      ${meta ? html`<span class="cv-mcard-meta cv-ellipsis">${meta}</span>` : null}
      ${extra}
      ${st || actions || item.size_bytes ? html`<div class="cv-mcard-foot">
        ${st ? html`<${StatusDot} tone=${st.tone}>${st.label}<//>` : null}
        <span class="cv-spacer"></span>
        ${actions}
        ${item.size_bytes ? html`<span class="cv-mono cv-muted" style="font-size:11.5px">${formatBytes(item.size_bytes)}</span>` : null}
      </div>` : null}
    </div>
  </article>`;
}

/**
 * FileRow: one file line. Props: name, meta (text after the name, e.g. "LoRA · SafeTensor · fp16"), folder
 * ("→ loras"), size (bytes or text), state {tone, label}, checked/onToggle (adds a checkbox), radio (with `name`
 * group) , selectable, plain (no card background), actions (vnode at the end), children (under the meta).
 */
export function FileRow({ name, meta = null, folder = null, size = null, state = null, checked, onToggle = null,
  radio = false, group = null, disabled = false, plain = false, actions = null, title = null, children, class: cls = "" }) {
  const hasToggle = typeof onToggle === "function";
  const sizeText = typeof size === "number" ? formatBytes(size) : size;
  const Tag = hasToggle ? "label" : "div";
  return html`<${Tag} class=${cx("cv-filerow", plain && "cv-filerow--plain", hasToggle && "cv-filerow--selectable",
      hasToggle && checked && radio && "cv-filerow--on", cls)} style=${disabled ? "opacity:.55" : ""} title=${title}>
    ${hasToggle ? html`<input type=${radio ? "radio" : "checkbox"} name=${group} checked=${!!checked} disabled=${disabled}
      onChange=${(e) => onToggle(e.currentTarget.checked)} />` : null}
    <span class="cv-col cv-grow" style="gap:2px">
      <span class="cv-filerow-name cv-ellipsis" title=${name}>${name}</span>
      ${meta || folder ? html`<span class="cv-filerow-meta cv-ellipsis">${meta}${meta && folder ? " → " : folder ? "→ " : ""}${folder ? html`<span style="color:var(--cv-fg)">${folder}</span>` : null}</span>` : null}
      ${children}
    </span>
    ${state ? html`<${StatusDot} tone=${state.tone}>${state.label}<//>` : null}
    ${sizeText ? html`<span class="cv-filerow-size">${sizeText}</span>` : null}
    ${actions}
  </${Tag}>`;
}
