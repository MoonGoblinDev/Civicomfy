// Escaping, URL allowlisting and HTML sanitizing for everything that comes from
// Civitai or the backend. Nothing from those sources may reach innerHTML unescaped.

const HTML_ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;", "`": "&#96;" };

/** Escape a value for use as HTML text content. null/undefined become "". */
export function escapeHtml(value) {
  if (value === null || value === undefined) return "";
  return String(value).replace(/[&<>"'`]/g, (c) => HTML_ESCAPES[c]);
}

/** Escape a value for use inside a double- or single-quoted HTML attribute. */
export function escapeAttr(value) {
  return escapeHtml(value).replace(/[\r\n\t]/g, " ");
}

// Hosts we accept for Civitai pages and images (and their subdomains).
const CIVITAI_HOSTS = ["civitai.com", "civitai.red", "civitai.green"];
export const SELECTABLE_CIVITAI_HOSTS = ["civitai.red", "civitai.com"];
export const DEFAULT_CIVITAI_HOST = "civitai.red";

function isCivitaiHostname(hostname) {
  const h = String(hostname || "").toLowerCase();
  return CIVITAI_HOSTS.some((base) => h === base || h.endsWith("." + base));
}

// Hugging Face pages (exact hosts only: no CDN / xethub subdomains).
const HF_HOSTS = new Set(["huggingface.co", "www.huggingface.co", "hf.co"]);

export function isHfHostname(hostname) {
  return HF_HOSTS.has(String(hostname || "").toLowerCase());
}

const LOCAL_EXTENSION_PREFIX = "/extensions/Civicomfy/";

function parseHttpsUrl(url, base) {
  if (typeof url !== "string") return null;
  const trimmed = url.trim();
  if (!trimmed) return null;
  try {
    const parsed = base ? new URL(trimmed, base) : new URL(trimmed);
    if (parsed.protocol !== "https:") return null;
    if (parsed.username || parsed.password) return null;
    return parsed;
  } catch (_) {
    return null;
  }
}

function isSafeLocalPath(url) {
  return (
    typeof url === "string" &&
    url.startsWith(LOCAL_EXTENSION_PREFIX) &&
    !url.includes("..") &&
    !url.includes("\\") &&
    !/[\s"'<>`]/.test(url)
  );
}

/**
 * Returns the URL if it is an https: URL on a Civitai or Hugging Face host (or a relative path
 * under /extensions/Civicomfy/ when allowLocal is set), else the fallback (default null).
 * Use it for thumbnails, previews and "View on Civitai / Hugging Face" links.
 */
export function safeUrl(url, { allowLocal = false, fallback = null } = {}) {
  if (allowLocal && isSafeLocalPath(url)) return url;
  const parsed = parseHttpsUrl(url);
  if (!parsed || !(isCivitaiHostname(parsed.hostname) || isHfHostname(parsed.hostname))) return fallback;
  return parsed.href;
}

// Hugging Face repo ids: "owner/name" with the characters the Hub allows.
const HF_REPO_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,95}\/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$/;

/** True for a well-formed "owner/name" Hugging Face repo id. */
export function isValidHfRepoId(repo) {
  return typeof repo === "string" && HF_REPO_RE.test(repo) && !repo.includes("..");
}

function encodePath(path) {
  return String(path || "")
    .split("/")
    .filter((p) => p && p !== "." && p !== "..")
    .map(encodeURIComponent)
    .join("/");
}

/**
 * Build a https://huggingface.co link for a repo (optionally a file or folder in it).
 * Returns null for a malformed repo id. kind: "file" -> /blob/, "folder" -> /tree/.
 */
export function hfRepoUrl(repo, { revision = "main", path = "", kind = "repo" } = {}) {
  if (!isValidHfRepoId(repo)) return null;
  const base = `https://huggingface.co/${repo.split("/").map(encodeURIComponent).join("/")}`;
  const rev = encodeURIComponent(String(revision || "main"));
  const p = encodePath(path);
  if (kind === "file" && p) return `${base}/blob/${rev}/${p}`;
  if (kind === "folder" && p) return `${base}/tree/${rev}/${p}`;
  return base;
}

/** Normalise the configured host: one of SELECTABLE_CIVITAI_HOSTS, else the default. */
export function normalizeCivitaiHost(host) {
  const h = String(host || "").trim().toLowerCase();
  return SELECTABLE_CIVITAI_HOSTS.includes(h) ? h : DEFAULT_CIVITAI_HOST;
}

/** Build a "View on Civitai" link on the chosen host. */
export function civitaiModelUrl(host, modelId, versionId) {
  const id = Number(modelId);
  if (!Number.isInteger(id) || id <= 0) return null;
  const vid = Number(versionId);
  const query = Number.isInteger(vid) && vid > 0 ? `?modelVersionId=${vid}` : "";
  return `https://${normalizeCivitaiHost(host)}/models/${id}${query}`;
}

// --- HTML sanitizer (for model/version descriptions) ---

const ALLOWED_TAGS = new Set([
  "p", "br", "strong", "b", "em", "i", "u", "s", "strike", "del", "ins", "sub", "sup", "mark", "small",
  "ul", "ol", "li", "a", "img", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "code", "pre",
  "span", "div", "hr", "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption",
]);

// Dropped together with everything inside them.
const DROP_WITH_CONTENT = new Set([
  "script", "style", "iframe", "frame", "frameset", "object", "embed", "applet", "svg", "math",
  "form", "input", "button", "textarea", "select", "option", "optgroup", "datalist", "template",
  "noscript", "noembed", "noframes", "link", "meta", "base", "title", "head", "video", "audio",
  "source", "track", "canvas", "dialog", "portal", "xml", "picture", "map", "area",
]);

const HTML_NS = "http://www.w3.org/1999/xhtml";
const MAX_DEPTH = 64;
const IMAGE_HOSTS = new Set(["image.civitai.com"]);

function safeDescriptionImageSrc(src, imageBase) {
  const parsed = parseHttpsUrl(src, imageBase);
  if (!parsed) return null;
  const host = parsed.hostname.toLowerCase();
  if (imageBase ? !isHfHostname(host) && host !== "cdn-uploads.huggingface.co" : !IMAGE_HOSTS.has(host)) return null;
  return parsed.href;
}

function copyChildren(srcNode, dstNode, depth, options) {
  for (const child of Array.from(srcNode.childNodes)) {
    if (child.nodeType === Node.TEXT_NODE) {
      dstNode.appendChild(document.createTextNode(child.data));
      continue;
    }
    if (child.nodeType !== Node.ELEMENT_NODE) continue; // comments, PIs, etc.

    const tag = String(child.localName || "").toLowerCase();
    if (child.namespaceURI !== HTML_NS || DROP_WITH_CONTENT.has(tag)) continue;

    if (depth >= MAX_DEPTH) {
      dstNode.appendChild(document.createTextNode(child.textContent || ""));
      continue;
    }

    if (!ALLOWED_TAGS.has(tag)) {
      // Unknown but harmless wrapper (e.g. <font>, <center>): keep its content only.
      copyChildren(child, dstNode, depth + 1, options);
      continue;
    }

    let el;
    if (tag === "a") {
      const href = parseHttpsUrl(child.getAttribute("href"), options.linkBase || "https://civitai.com/")?.href;
      if (!href) {
        copyChildren(child, dstNode, depth + 1, options);
        continue;
      }
      el = document.createElement("a");
      el.setAttribute("href", href);
      el.setAttribute("target", "_blank");
      el.setAttribute("rel", "noopener noreferrer nofollow");
    } else if (tag === "img") {
      const src = safeDescriptionImageSrc(child.getAttribute("src"), options.imageBase);
      if (!src) continue;
      el = document.createElement("img");
      el.setAttribute("src", src);
      el.setAttribute("loading", "lazy");
      el.setAttribute("decoding", "async");
      el.setAttribute("referrerpolicy", "no-referrer");
    } else {
      el = document.createElement(tag);
    }

    for (const attr of ["alt", "title"]) {
      const value = child.getAttribute(attr);
      if (value !== null && (attr !== "alt" || tag === "img")) {
        el.setAttribute(attr, value.slice(0, 300));
      }
    }

    if (tag !== "img" && tag !== "br" && tag !== "hr") {
      copyChildren(child, el, depth + 1, options);
    }
    dstNode.appendChild(el);
  }
}

/**
 * Sanitize untrusted HTML into a DocumentFragment of the live document.
 * The input is parsed in an inert DOMParser document (no scripts run, nothing loads),
 * then rebuilt element by element from an allowlist. Only href/src/alt/title survive.
 */
export function sanitizeHtml(html, options = {}) {
  const fragment = document.createDocumentFragment();
  if (html === null || html === undefined || html === "") return fragment;
  let doc;
  try {
    doc = new DOMParser().parseFromString(String(html), "text/html");
  } catch (_) {
    fragment.appendChild(document.createTextNode(String(html)));
    return fragment;
  }
  if (doc && doc.body) copyChildren(doc.body, fragment, 0, options);
  return fragment;
}

/** Replace the children of `element` with the sanitized form of `html`. */
export function setSanitizedHtml(element, html, options) {
  if (!element) return;
  element.replaceChildren(sanitizeHtml(html, options));
}
