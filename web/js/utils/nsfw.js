// NSFW level helpers. Civitai levels are bit flags: 1 PG, 2 PG-13, 4 R, 8 X, 16 XXX, 32 Blocked.

function toLevel(value) {
  if (Array.isArray(value)) {
    const nums = value.map(Number).filter(Number.isFinite);
    return nums.length ? Math.max(...nums) : null;
  }
  const n = Number(value);
  return value !== null && value !== undefined && value !== "" && Number.isFinite(n) ? n : null;
}

/** Thumbnail nsfw level of a search hit: thumbnailNsfwLevel, then images[0].nsfwLevel, then max of hit.nsfwLevel. */
export function hitNsfwLevel(hit) {
  if (!hit || typeof hit !== "object") return 0;
  const firstImage = Array.isArray(hit.images) && hit.images.length > 0 ? hit.images[0] : null;
  return (
    toLevel(hit.thumbnailNsfwLevel) ??
    toLevel(firstImage?.nsfwLevel) ??
    toLevel(hit.maxNsfwLevel) ??
    toLevel(hit.nsfwLevel) ??
    0
  );
}

/** Generic level from a backend value (int, array, or missing). */
export function nsfwLevelOf(value) {
  return toLevel(value) ?? 0;
}

/** Whether a thumbnail at `level` should be blurred with the current settings (threshold 0 = never). */
export function shouldBlur(level, settings) {
  const threshold = Number(settings?.nsfwBlurMinLevel ?? 4);
  return threshold > 0 && Number.isFinite(level) && level >= threshold;
}

export function nsfwLabel(level) {
  if (level >= 32) return "Blocked";
  if (level >= 16) return "XXX";
  if (level >= 8) return "X";
  if (level >= 4) return "R";
  if (level >= 2) return "PG-13";
  return "PG";
}

/** Overlay markup for a blurred thumbnail (static text only). */
export function nsfwOverlayHtml(level) {
  return `<div class="civitai-nsfw-overlay" title="Mature content: click to reveal">${nsfwLabel(level)}</div>`;
}

/**
 * Toggle blur on a thumbnail container that was rendered as blurrable. Returns true if handled.
 * `revealed` (a Set) remembers revealed thumbnails across re-renders, keyed by data-reveal-key.
 */
export function toggleThumbnailBlur(container, revealed = null) {
  if (!container || container.dataset.blurrable !== "1") return false;
  const level = Number(container.dataset.nsfwLevel) || 0;
  const key = container.dataset.revealKey || "";
  if (container.classList.contains("blurred")) {
    container.classList.remove("blurred");
    container.querySelector(".civitai-nsfw-overlay")?.remove();
    if (revealed && key) revealed.add(key);
  } else {
    container.classList.add("blurred");
    if (revealed && key) revealed.delete(key);
    if (!container.querySelector(".civitai-nsfw-overlay")) {
      container.insertAdjacentHTML("beforeend", nsfwOverlayHtml(level));
    }
  }
  return true;
}
