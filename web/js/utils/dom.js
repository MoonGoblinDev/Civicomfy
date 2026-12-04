// File: web/js/utils/dom.js

/**
 * Adds a stylesheet link to <head>, resolved relative to this module (import.meta.url)
 * so it works whatever the install folder is called.
 * @param {string} relativeHref - Path relative to this file (e.g. '../civitaiDownloader.css').
 * @param {string} [id="civitai-downloader-styles"] - Element id, used to avoid duplicates.
 */
export function addCssLink(relativeHref, id = "civitai-downloader-styles") {
  if (document.getElementById(id)) return;
  try {
    const link = document.createElement("link");
    link.id = id;
    link.rel = "stylesheet";
    link.href = new URL(relativeHref, import.meta.url).href;
    link.onerror = () => console.error("[Civicomfy] Failed to load CSS from:", link.href);
    document.head.appendChild(link);
  } catch (e) {
    console.error("[Civicomfy] Could not add the CSS link:", e);
  }
}

/** Replace a <select>'s options. `items` are {value, text, disabled?}; text is set safely. */
export function setSelectOptions(select, items) {
  if (!select) return;
  const fragment = document.createDocumentFragment();
  for (const item of items) {
    const opt = document.createElement("option");
    opt.value = String(item.value ?? "");
    opt.textContent = String(item.text ?? item.value ?? "");
    if (item.disabled) opt.disabled = true;
    fragment.appendChild(opt);
  }
  select.replaceChildren(fragment);
}

/** True if the select has an option with this exact value. */
export function hasOption(select, value) {
  return !!select && Array.from(select.options).some((o) => o.value === value);
}
