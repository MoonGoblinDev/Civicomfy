// HTTP client for Civicomfy's routes. Goes through ComfyUI's api.fetchApi, which adds the base path and the
// Comfy-User header (so per-user keys and settings work on multi-user servers).
//
//   const data = await fetchJson("/civicomfy/discover/search", { query: { q: "flux" } });
//   await fetchJson("/civicomfy/auth/key", { method: "POST", body: { key } });
//
// Errors throw ApiError {status, code, message, fix, details, retryAfter, data, routeMissing}.
import { api } from "./comfy.js";

export class ApiError extends Error {
  constructor({ status = 0, code = null, message = "Something went wrong.", fix = null, details = null,
    retryAfter = null, data = null, routeMissing = false } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.fix = fix;
    this.details = details;
    this.retryAfter = retryAfter;
    this.data = data;
    this.routeMissing = routeMissing;
  }
}

function withQuery(path, query) {
  if (!query) return path;
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === "" || v === false) continue;
    if (Array.isArray(v)) v.forEach((item) => params.append(k, String(item)));
    else params.append(k, v === true ? "true" : String(v));
  }
  const qs = params.toString();
  if (!qs) return path;
  return path + (path.includes("?") ? "&" : "?") + qs;
}

/**
 * fetchJson(path, {method, body, query, signal, headers}) -> parsed JSON (null for 204).
 * `body` objects are sent as JSON; FormData / Blob pass through untouched.
 */
export async function fetchJson(path, opts = {}) {
  const { method, body, query, signal, headers = {} } = opts;
  const url = withQuery(path.startsWith("/") ? path : `/${path}`, query);
  const init = { method: method || (body !== undefined ? "POST" : "GET"), headers: { ...headers }, signal };
  if (body !== undefined) {
    if (body instanceof FormData || body instanceof Blob || typeof body === "string") {
      init.body = body;
    } else {
      init.body = JSON.stringify(body);
      init.headers["Content-Type"] = "application/json";
    }
  }
  let response;
  try {
    response = await api.fetchApi(url, init);
  } catch (e) {
    if (e?.name === "AbortError") throw e;
    throw new ApiError({ status: 0, code: "network", message: "Could not reach the ComfyUI server.",
      fix: "Check that ComfyUI is still running.", details: e?.message || String(e) });
  }
  if (!response.ok) {
    let data = null;
    let text = "";
    try {
      text = await response.text();
      data = text ? JSON.parse(text) : null;
    } catch (_) {
      data = null;
    }
    const isJson = data && typeof data === "object";
    // aiohttp answers an unknown route with a plain-text 404; Civicomfy's routes always answer JSON.
    const routeMissing = response.status === 404 && !isJson;
    const headerRetry = Number(response.headers?.get?.("Retry-After"));
    const bodyRetry = Number(isJson ? data.retry_after : NaN);
    const retryAfter = Number.isFinite(bodyRetry) && bodyRetry > 0 ? bodyRetry
      : (Number.isFinite(headerRetry) && headerRetry > 0 ? headerRetry : null);
    throw new ApiError({
      status: response.status,
      code: isJson ? (data.code ?? null) : (routeMissing ? "route_missing" : null),
      message: isJson ? String(data.error || data.message || `HTTP ${response.status}`)
        : (routeMissing ? "This feature isn't available on this server." : `HTTP ${response.status}`),
      fix: isJson ? (data.fix ?? null) : null,
      details: isJson ? (data.details ?? null) : (text || response.statusText || "").slice(0, 500),
      retryAfter,
      data: isJson ? data : null,
      routeMissing,
    });
  }
  if (response.status === 204) return null;
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch (_) {
    throw new ApiError({ status: response.status, code: "bad_json", message: "The server sent an unreadable answer." });
  }
}

export const getJson = (path, query, opts = {}) => fetchJson(path, { ...opts, query });
export const postJson = (path, body = {}, opts = {}) => fetchJson(path, { ...opts, method: "POST", body });

const routeCache = new Map();

/**
 * Whether a route exists on this server, without calling it for real: a GET on a POST-only aiohttp route answers
 * 405, a missing one a plain-text 404. Cached per path for the page's lifetime (only positive answers).
 */
export async function routeAvailable(path) {
  if (routeCache.get(path) === true) return true;
  let ok = false;
  try {
    const r = await api.fetchApi(path, { method: "GET" });
    if (r.status !== 404) ok = true;
    else {
      const text = await r.text();
      try {
        ok = !!JSON.parse(text) && typeof JSON.parse(text) === "object";
      } catch (_) {
        ok = false;
      }
    }
  } catch (_) {
    ok = false;
  }
  if (ok) routeCache.set(path, true);
  return ok;
}

/** A user-facing one-liner for any thrown error: "message. fix" */
export function errorText(err) {
  if (!err) return "";
  const msg = err.message || String(err);
  return err.fix ? `${msg} ${err.fix}` : msg;
}
