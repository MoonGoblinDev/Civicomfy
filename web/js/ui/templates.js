// Static modal template for the Civicomfy UI. No dynamic values are interpolated here;
// everything from the backend or Civitai is filled in later with textContent or escaping.

import { icon } from "./icons.js";

const SORT_OPTIONS = [
  "Relevancy", "Most Downloaded", "Highest Rated", "Most Liked", "Most Discussed",
  "Most Collected", "Most Buzz", "Newest",
];

const HF_TASKS = [
  ["", "Any task"], ["text-to-image", "Text to image"], ["text-to-video", "Text to video"],
  ["image-to-video", "Image to video"], ["image-to-image", "Image to image"],
];
const HF_LIBRARIES = [["", "Any library"], ["diffusers", "diffusers"], ["gguf", "GGUF"], ["diffusion-single-file", "Single-file diffusion"]];
const HF_SORTS = [["downloads", "Most downloads"], ["likes", "Most likes"], ["trending", "Trending"], ["updated", "Recently updated"]];

export function modalTemplate() {
  return `
    <div class="civitai-downloader-modal-content" role="dialog" aria-modal="true" aria-labelledby="civitai-modal-title">
      <div class="civitai-downloader-header">
        <h2 id="civitai-modal-title">Civicomfy</h2>
        <button type="button" class="civitai-close-button" id="civitai-close-modal" title="Close (Esc)" aria-label="Close">${icon("x")}</button>
      </div>
      <div class="civitai-downloader-body">
        <div class="civitai-downloader-tabs" role="tablist">
          <button type="button" role="tab" class="civitai-downloader-tab active" data-tab="download" aria-selected="true" aria-controls="civitai-tab-download">${icon("download")}<span>Download</span></button>
          <button type="button" role="tab" class="civitai-downloader-tab" data-tab="search" aria-selected="false" aria-controls="civitai-tab-search">${icon("search")}<span>Search</span></button>
          <button type="button" role="tab" class="civitai-downloader-tab" data-tab="status" aria-selected="false" aria-controls="civitai-tab-status">${icon("layers")}<span>Status</span> <span id="civitai-status-indicator" class="civitai-count-badge" hidden><span id="civitai-active-count">0</span></span></button>
          <button type="button" role="tab" class="civitai-downloader-tab" data-tab="settings" aria-selected="false" aria-controls="civitai-tab-settings">${icon("settings")}<span>Settings</span></button>
        </div>

        <div id="civitai-tab-download" class="civitai-downloader-tab-content active" role="tabpanel">
          <form id="civitai-download-form" novalidate>
            <p id="civitai-no-api-key-hint" class="civitai-hint civitai-notice" hidden>
              No Civitai API key set. Many downloads need one: add it in the Settings tab.
            </p>
            <div class="civitai-form-group">
              <label for="civitai-model-url">Civitai or Hugging Face link</label>
              <input type="text" id="civitai-model-url" class="civitai-input" placeholder="e.g. https://civitai.red/models/12345, 12345, or https://huggingface.co/owner/repo" autocomplete="off" spellcheck="false" required>
              <p class="civitai-hint">Civitai: civitai.com / civitai.red links or a model ID (add <code>?modelVersionId=…</code> or use the Version ID field). Hugging Face: a repo, folder or file link, or <code>owner/repo[/path]</code>. Workflows (Civitai workflows, Hugging Face <code>.json</code> / <code>.zip</code>) show the models they need.</p>
              <div class="civitai-canvas-check" id="civitai-canvas-check-row" hidden>
                <button type="button" id="civitai-check-canvas" class="civitai-button small" title="Find the models the workflow on the canvas needs">${icon("search")}<span>Check the current workflow</span></button>
                <span class="civitai-hint">Find missing models for the workflow open on the canvas.</span>
              </div>
            </div>
            <div class="civitai-form-row" id="civitai-civitai-fields">
              <div class="civitai-form-group civitai-model-folder-field">
                <label for="civitai-model-type">Save to folder</label>
                <div class="civitai-input-with-button">
                  <select id="civitai-model-type" class="civitai-select" required></select>
                  <button type="button" id="civitai-create-model-type" class="civitai-button small icon-only" title="Create a new model folder" aria-label="Create a new model folder">${icon("folder-plus")}</button>
                </div>
              </div>
              <div class="civitai-form-group civitai-model-folder-field">
                <label for="civitai-subdir-select">Subfolder</label>
                <div class="civitai-input-with-button">
                  <select id="civitai-subdir-select" class="civitai-select">
                    <option value="">(root)</option>
                  </select>
                  <button type="button" id="civitai-create-subdir" class="civitai-button small icon-only" title="Create a new subfolder" aria-label="Create a new subfolder">${icon("folder-plus")}</button>
                </div>
                <p id="civitai-save-base-path" class="civitai-hint civitai-path-hint"></p>
              </div>
              <div class="civitai-form-group">
                <label for="civitai-model-version-id">Version ID (optional)</label>
                <input type="number" id="civitai-model-version-id" class="civitai-input" placeholder="Overrides URL / latest" min="1" step="1">
              </div>
            </div>
            <div class="civitai-form-row">
              <div class="civitai-form-group" id="civitai-custom-filename-group">
                <label for="civitai-custom-filename">Custom filename (optional, main file only)</label>
                <input type="text" id="civitai-custom-filename" class="civitai-input" placeholder="Leave blank to keep the original name" autocomplete="off" spellcheck="false">
              </div>
              <div class="civitai-form-group">
                <label for="civitai-connections">Connections</label>
                <input type="number" id="civitai-connections" class="civitai-input" value="1" min="1" max="16" step="1" required>
              </div>
            </div>
            <div class="civitai-form-group inline">
              <input type="checkbox" id="civitai-force-redownload" class="civitai-checkbox">
              <label for="civitai-force-redownload">Force re-download (if the file exists)</label>
            </div>
            <div id="civitai-download-preview-area" class="civitai-download-preview-area" aria-live="polite"></div>
            <div class="civitai-submit-row" id="civitai-submit-row">
              <button type="submit" id="civitai-download-submit" class="civitai-button primary">${icon("download")}<span>Start Download</span></button>
              <p id="civitai-download-blocked-reason" class="civitai-blocked-reason" hidden></p>
            </div>
          </form>
        </div>

        <div id="civitai-tab-search" class="civitai-downloader-tab-content" role="tabpanel">
          <form id="civitai-search-form" novalidate>
            <div class="civitai-segmented" role="radiogroup" aria-label="Search source">
              <label class="civitai-segment"><input type="radio" name="civitai-search-source" value="civitai" checked><span>Civitai</span></label>
              <label class="civitai-segment"><input type="radio" name="civitai-search-source" value="huggingface">${icon("hf")}<span>Hugging Face</span></label>
            </div>
            <div class="civitai-search-controls">
              <input type="search" id="civitai-search-query" class="civitai-input" placeholder="Search Civitai…" aria-label="Search query" autocomplete="off">
              <select id="civitai-search-type" class="civitai-select civitai-only" aria-label="Model type">
                <option value="any">Any type</option>
              </select>
              <select id="civitai-search-base-model" class="civitai-select civitai-only" aria-label="Base model">
                <option value="any">Any base model</option>
              </select>
              <select id="civitai-search-sort" class="civitai-select civitai-only" aria-label="Sort order">
                ${SORT_OPTIONS.map((s) => `<option value="${s}">${s}</option>`).join("")}
              </select>
              <select id="civitai-hf-task" class="civitai-select hf-only" aria-label="Task" hidden>
                ${HF_TASKS.map(([v, t]) => `<option value="${v}">${t}</option>`).join("")}
              </select>
              <select id="civitai-hf-library" class="civitai-select hf-only" aria-label="Library" hidden>
                ${HF_LIBRARIES.map(([v, t]) => `<option value="${v}">${t}</option>`).join("")}
              </select>
              <select id="civitai-hf-sort" class="civitai-select hf-only" aria-label="Sort order" hidden>
                ${HF_SORTS.map(([v, t]) => `<option value="${v}">${t}</option>`).join("")}
              </select>
              <button type="submit" id="civitai-search-submit" class="civitai-button primary">${icon("search")}<span>Search</span></button>
            </div>
          </form>
          <div id="civitai-search-results" class="civitai-search-results" aria-live="polite"></div>
          <div id="civitai-search-pagination" class="civitai-pagination"></div>
          <div id="civitai-hf-browser-panel" class="civitai-hf-browser-panel" hidden></div>
        </div>

        <div id="civitai-tab-status" class="civitai-downloader-tab-content" role="tabpanel">
          <div id="civitai-status-content">
            <div class="civitai-status-section">
              <h3>Active Downloads</h3>
              <div id="civitai-active-list" class="civitai-download-list"><p class="civitai-empty">No active downloads.</p></div>
            </div>
            <div class="civitai-status-section">
              <h3>Queued Downloads</h3>
              <div id="civitai-queued-list" class="civitai-download-list"><p class="civitai-empty">Download queue is empty.</p></div>
            </div>
            <div class="civitai-status-section">
              <div class="civitai-section-header">
                <h3>Download History</h3>
                <button type="button" id="civitai-clear-history-button" class="civitai-button danger small" title="Clear all history items">${icon("trash")}<span>Clear History</span></button>
              </div>
              <div id="civitai-history-list" class="civitai-download-list"><p class="civitai-empty">No download history yet.</p></div>
            </div>
          </div>
        </div>

        <div id="civitai-tab-settings" class="civitai-downloader-tab-content" role="tabpanel">
          <form id="civitai-settings-form" novalidate>
            <p class="civitai-hint">These settings are stored in ComfyUI's settings and are also available under ComfyUI Settings → Civicomfy.</p>
            <div class="civitai-settings-container">
              <div class="civitai-settings-section">
                <h4>Civitai</h4>
                <div class="civitai-form-group">
                  <label for="civitai-settings-api-key">Civitai API key (optional)</label>
                  <input type="password" id="civitai-settings-api-key" class="civitai-input" placeholder="Paste your API key" autocomplete="new-password" spellcheck="false">
                  <p class="civitai-hint">Needed for many downloads. Create one with the <strong>ModelsRead</strong> scope at <a href="https://civitai.com/user/account" target="_blank" rel="noopener noreferrer">civitai.com/user/account</a>. Leave blank to use the server's <code>CIVITAI_API_KEY</code>.</p>
                </div>
                <div class="civitai-form-group">
                  <label for="civitai-settings-host">Civitai site</label>
                  <select id="civitai-settings-host" class="civitai-select">
                    <option value="civitai.red">civitai.red (all content)</option>
                    <option value="civitai.com">civitai.com (SFW only)</option>
                  </select>
                </div>
              </div>
              <div class="civitai-settings-section">
                <h4>Hugging Face</h4>
                <div class="civitai-form-group">
                  <label for="civitai-settings-hf-token">Hugging Face token (optional)</label>
                  <input type="password" id="civitai-settings-hf-token" class="civitai-input" placeholder="hf_…" autocomplete="new-password" spellcheck="false">
                  <p class="civitai-hint">Needed for gated or private repos. A <strong>Read</strong> token is enough: create one at <a href="https://huggingface.co/settings/tokens" target="_blank" rel="noopener noreferrer">huggingface.co/settings/tokens</a>. Gated repos also need their license accepted on the repo's page on huggingface.co. Leave blank to use the server's <code>HF_TOKEN</code> or <code>huggingface-cli login</code>. Only ever sent to huggingface.co.</p>
                </div>
              </div>
              <div class="civitai-settings-section">
                <h4>Downloads</h4>
                <div class="civitai-form-group">
                  <label for="civitai-settings-default-type">Default save folder</label>
                  <select id="civitai-settings-default-type" class="civitai-select"></select>
                </div>
                <div class="civitai-form-group">
                  <label for="civitai-settings-connections">Default connections</label>
                  <input type="number" id="civitai-settings-connections" class="civitai-input" value="1" min="1" max="16" step="1">
                  <p class="civitai-hint">1 is the safest. More connections can speed up large downloads.</p>
                </div>
                <div class="civitai-form-group inline">
                  <input type="checkbox" id="civitai-settings-auto-open-status" class="civitai-checkbox">
                  <label for="civitai-settings-auto-open-status">Switch to the Status tab after starting a download</label>
                </div>
                <div class="civitai-form-group">
                  <label for="civitai-settings-global-root">Global download root (optional)</label>
                  <input type="text" id="civitai-settings-global-root" class="civitai-input" placeholder="e.g. /runpod-volume/ComfyUI or F:/Models/ComfyUI" spellcheck="false">
                  <p class="civitai-hint">When set, downloads go to <code>&lt;global_root&gt;/&lt;folder&gt;</code>. Saved on the server right away.</p>
                  <div class="civitai-button-row">
                    <button type="button" id="civitai-settings-set-global-root" class="civitai-button small">Set Global Root</button>
                    <button type="button" id="civitai-settings-clear-global-root" class="civitai-button danger small">Clear Global Root</button>
                  </div>
                </div>
              </div>
              <div class="civitai-settings-section">
                <h4>Search</h4>
                <div class="civitai-form-group inline">
                  <input type="checkbox" id="civitai-settings-hide-mature" class="civitai-checkbox">
                  <label for="civitai-settings-hide-mature">Hide explicit (X and above) models in search</label>
                </div>
                <div class="civitai-form-group">
                  <label for="civitai-settings-nsfw-threshold">Blur thumbnails at or above level</label>
                  <select id="civitai-settings-nsfw-threshold" class="civitai-select">
                    <option value="0">Never blur</option>
                    <option value="2">PG-13 (2) and above</option>
                    <option value="4">R (4) and above</option>
                    <option value="8">X (8) and above</option>
                    <option value="16">XXX (16) and above</option>
                    <option value="32">Blocked (32) only</option>
                  </select>
                  <p class="civitai-hint">Click a blurred thumbnail to reveal it.</p>
                </div>
                <div class="civitai-form-group">
                  <label for="civitai-settings-search-limit">Results per page</label>
                  <input type="number" id="civitai-settings-search-limit" class="civitai-input" value="20" min="5" max="100" step="1">
                </div>
              </div>
            </div>
            <button type="submit" id="civitai-settings-save" class="civitai-button primary civitai-settings-save">Save Settings</button>
          </form>
        </div>
      </div>
      <div id="civitai-toast" class="civitai-toast" aria-live="polite"></div>
      <div id="civitai-confirm-clear-modal" class="civitai-confirmation-modal" hidden>
        <div class="civitai-confirmation-modal-content" role="alertdialog" aria-modal="true" aria-labelledby="civitai-confirm-title">
          <h4 id="civitai-confirm-title">Clear download history?</h4>
          <p id="civitai-confirm-message">This removes every entry from the download history. This cannot be undone.</p>
          <div class="civitai-confirmation-modal-actions">
            <button type="button" id="civitai-confirm-clear-no" class="civitai-button secondary">Cancel</button>
            <button type="button" id="civitai-confirm-clear-yes" class="civitai-button danger">Clear History</button>
          </div>
        </div>
      </div>
    </div>
  `;
}
