// API client for Civicomfy UI
// Wraps ComfyUI's fetchApi with consistent error handling.

import { api } from "../../../../scripts/api.js";

const JSON_HEADERS = { "Content-Type": "application/json" };

function postJson(body) {
  return { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body ?? {}) };
}

export class CivitaiDownloaderAPI {
  /**
   * Errors thrown carry: message (backend `error`), details (backend `details`), status,
   * retryAfter (seconds, for 429) and data (the parsed error body).
   */
  static async _request(endpoint, options = {}) {
    const url = endpoint.startsWith("/") ? endpoint : `/${endpoint}`;
    let response;
    try {
      response = await api.fetchApi(url, options);
    } catch (networkError) {
      const err = new Error("Could not reach the ComfyUI server.");
      err.details = networkError?.message || String(networkError);
      throw err;
    }

    if (!response.ok) {
      const status = response.status;
      let errorData = null;
      let rawText = "";
      try {
        rawText = await response.text();
        errorData = rawText ? JSON.parse(rawText) : null;
      } catch (_) {
        errorData = null;
      }
      // aiohttp answers an unknown route with a plain-text 404; our routes always answer JSON.
      const routeMissing = status === 404 && (!errorData || typeof errorData !== "object");
      if (!errorData || typeof errorData !== "object") {
        errorData = { error: `HTTP error ${status}`, details: String(rawText || response.statusText || "").substring(0, 500) };
      }
      const err = new Error(errorData.error || errorData.message || errorData.reason || `HTTP error ${status}`);
      err.details = errorData.details ?? errorData.detail ?? null;
      err.status = status;
      const headerRetry = Number(response.headers?.get?.("Retry-After"));
      const bodyRetry = Number(errorData.retry_after);
      err.retryAfter = Number.isFinite(bodyRetry) && bodyRetry > 0 ? bodyRetry : (Number.isFinite(headerRetry) && headerRetry > 0 ? headerRetry : null);
      err.data = errorData;
      err.routeMissing = routeMissing;
      throw err;
    }

    if (response.status === 204 || response.headers.get("Content-Length") === "0") {
      return null;
    }
    return await response.json();
  }

  /** params: {model_url_or_id, model_type, model_version_id, file_id?, custom_filename, subdir, num_connections, force_redownload, api_key, civitai_host} */
  static downloadModel(params) {
    return this._request("/civitai/download", postJson(params));
  }

  /** params: {model_url_or_id, model_version_id, file_id?, api_key, civitai_host} */
  static getModelDetails(params) {
    return this._request("/civitai/get_model_details", postJson(params));
  }

  static getStatus() {
    return this._request("/civitai/status");
  }

  static cancelDownload(downloadId) {
    return this._request("/civitai/cancel", postJson({ download_id: downloadId }));
  }

  /** params: {query, model_types, base_models, sort, limit, page, nsfw, api_key, civitai_host} */
  static searchModels(params) {
    return this._request("/civitai/search", postJson(params));
  }

  /** -> {base_models: [...], model_types: [...]} */
  static getBaseModels() {
    return this._request("/civitai/base_models");
  }

  /** -> {folders: [...], civitai_type_to_folder: {...}, default_folder} */
  static getModelTypes() {
    return this._request("/civitai/model_types");
  }

  static getModelDirs(modelType) {
    const q = encodeURIComponent(modelType || "checkpoints");
    return this._request(`/civitai/model_dirs?type=${q}`);
  }

  static createModelDir(modelType, newDir, root = "") {
    return this._request("/civitai/create_dir", postJson({ model_type: modelType, new_dir: newDir, root }));
  }

  static createModelType(name) {
    return this._request("/civitai/create_model_type", postJson({ name }));
  }

  static getGlobalRoot() {
    return this._request("/civitai/global_root");
  }

  static setGlobalRoot(path) {
    return this._request("/civitai/global_root", postJson({ path }));
  }

  static clearGlobalRoot() {
    return this._request("/civitai/global_root/clear", postJson({}));
  }

  /** Retry a failed/cancelled download; the API key / HF token are re-sent because history never stores them. */
  static retryDownload(downloadId, { api_key = "", civitai_host = "", hf_token = "" } = {}) {
    return this._request("/civitai/retry", postJson({ download_id: downloadId, api_key, civitai_host, hf_token }));
  }

  // --- Hugging Face (contract C2) ---

  /** params: {query, sort, limit, page, pipeline_tag?, library?, hf_token} -> {items, metadata:{currentPage,pageSize,hasMore}} */
  static hfSearch(params) {
    return this._request("/civicomfy/hf/search", postJson(params));
  }

  /** params: {repo | url, revision?, path_prefix?, hf_token} -> {repo, revision, url, gated, private, ..., files:[...]} */
  static hfRepo(params) {
    return this._request("/civicomfy/hf/repo", postJson(params));
  }

  /** params: {url | (repo, revision, path), hf_token} -> {repo, revision, path, filename, size, sha256, url, suggested_folder, allowed} */
  static hfFile(params) {
    return this._request("/civicomfy/hf/file", postJson(params));
  }

  // --- Multi-file downloads and companions (contracts C6, C7) ---

  /**
   * Civitai: {model_url_or_id, model_version_id?, file_id?, api_key, civitai_host, hf_token}
   * Hugging Face: {source: "hf", repo, revision, paths: [...], hf_token}
   * -> {family, base_model, version_files, companions, pair, main_kind, warnings}
   */
  static companions(params) {
    return this._request("/civicomfy/companions", postJson(params));
  }

  /** params: {items:[...], api_key?, hf_token?, civitai_host?, num_connections?, force_redownload?} -> {results:[...]} */
  static downloadFiles(params) {
    return this._request("/civicomfy/download_files", postJson(params));
  }

  // --- Workflows (contracts W2-W4) ---

  /**
   * source: one W1 source ({source: "civitai", model_version_id, file_id} | {source: "hf", repo, revision, path}
   * | {source: "graph", workflow, name}) plus api_key / hf_token / civitai_host.
   * -> {workflows: [...], models: [...], missing_nodes: [...], companions: [...], warnings: [...]}
   */
  static workflowInspect(params) {
    return this._request("/civicomfy/workflow/inspect", postJson(params));
  }

  /** params: W1 source (civitai / hf) + {workflow_ids, subdir, overwrite, api_key, hf_token, civitai_host} -> {saved: [...]} */
  static workflowSave(params) {
    return this._request("/civicomfy/workflow/save", postJson(params));
  }

  /** -> {name, workflow} for a workflow id from workflowInspect (404 once the server cache expired). */
  static workflowContent(id) {
    return this._request("/civicomfy/workflow/content", postJson({ id }));
  }

  static openPath(downloadId) {
    return this._request("/civitai/open_path", postJson({ download_id: downloadId }));
  }

  static clearHistory() {
    return this._request("/civitai/clear_history", postJson({}));
  }
}
