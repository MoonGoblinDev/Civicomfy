import { CivitaiDownloaderAPI } from "../../api/civitai.js";
import { app } from "../../utils/comfy.js";
import { toggleThumbnailBlur } from "../../utils/nsfw.js";
import { errorToastText } from "../../utils/errors.js";
import { icon } from "../icons.js";
import { PLACEHOLDER_IMAGE_URL } from "../searchRenderer.js";

async function askForText(ui, title, message) {
  const dialog = app?.extensionManager?.dialog;
  if (dialog && typeof dialog.prompt === "function") {
    ui.externalDialogOpen = true;
    try {
      const value = await dialog.prompt({ title, message, defaultValue: "" });
      return typeof value === "string" ? value.trim() : "";
    } finally {
      ui.externalDialogOpen = false;
    }
  }
  const value = window.prompt(`${title}\n\n${message}`);
  return value ? value.trim() : "";
}

export function setupEventListeners(ui) {
  // --- Modal close / keyboard ---
  ui.closeButton.addEventListener("click", () => ui.closeModal());
  ui.modal.addEventListener("mousedown", (event) => {
    // Close only when the press starts on the backdrop (not when a text selection drag ends there).
    if (event.target === ui.modal) ui.closeModal();
  });
  ui.keydownHandler = (event) => ui.handleKeydown(event);

  // --- Tabs ---
  ui.tabContainer.addEventListener("click", (event) => {
    const tab = event.target.closest(".civitai-downloader-tab");
    if (tab) ui.switchTab(tab.dataset.tab);
  });
  ui.tabContainer.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
    const names = Object.keys(ui.tabs);
    const idx = names.indexOf(ui.activeTab);
    const next = names[(idx + (event.key === "ArrowRight" ? 1 : names.length - 1)) % names.length];
    ui.switchTab(next);
    ui.tabs[next]?.focus();
    event.preventDefault();
  });

  // --- Broken thumbnails fall back to the placeholder (no inline onerror) ---
  ui.modal.addEventListener("error", (event) => {
    const el = event.target;
    if (!(el instanceof HTMLElement)) return;
    if (el.tagName === "IMG" && (el.classList.contains("civitai-search-thumbnail") || el.classList.contains("civitai-download-thumbnail"))) {
      if (el.dataset.fallback === "1") return;
      el.dataset.fallback = "1";
      el.src = PLACEHOLDER_IMAGE_URL;
      el.classList.add("is-placeholder");
    } else if (el.tagName === "VIDEO" && el.classList.contains("civitai-search-thumbnail")) {
      const img = document.createElement("img");
      img.className = "civitai-search-thumbnail is-placeholder";
      img.alt = el.title || "";
      img.dataset.fallback = "1";
      img.src = PLACEHOLDER_IMAGE_URL;
      el.replaceWith(img);
    }
  }, true);

  // --- One blur toggle for every thumbnail (search, preview, status) ---
  ui.modal.addEventListener("click", (event) => {
    const thumb = event.target.closest?.(".civitai-thumbnail-container");
    if (thumb && ui.modal.contains(thumb) && toggleThumbnailBlur(thumb, ui.revealedThumbs)) {
      event.preventDefault();
      event.stopPropagation();
    }
  }, true);

  // --- Download form ---
  ui.downloadForm.addEventListener("submit", (event) => {
    event.preventDefault();
    ui.handleDownloadSubmit();
  });
  ui.downloadModelTypeSelect.addEventListener("change", () => {
    ui.companionPanel?.setPrimaryFolder(ui.downloadModelTypeSelect.value);
    ui.loadAndPopulateSubdirs(ui.downloadModelTypeSelect.value);
  });
  ui.modelUrlInput.addEventListener("input", () => ui.debounceFetchDownloadPreview());
  ui.modelUrlInput.addEventListener("paste", () => ui.debounceFetchDownloadPreview(0));
  ui.modelVersionIdInput.addEventListener("change", () => ui.fetchAndDisplayDownloadPreview());
  ui.checkCanvasButton?.addEventListener("click", () => ui.analyzeCurrentWorkflow());

  ui.createModelTypeButton.addEventListener("click", async () => {
    const name = await askForText(ui, "New model folder", "Folder name (created under models/):");
    if (!name) return;
    try {
      const res = await CivitaiDownloaderAPI.createModelType(name);
      if (res && res.success) {
        await ui.populateModelTypes();
        ui.setDownloadFolder(res.name);
        ui.showToast(`Created model folder: ${res.name}`, "success");
      } else {
        ui.showToast(res?.error || "Failed to create the model folder.", "error");
      }
    } catch (e) {
      ui.showToast(errorToastText(e, "Could not create the model folder"), "error", 6000);
    }
  });

  ui.createSubdirButton.addEventListener("click", async () => {
    const type = ui.downloadModelTypeSelect.value;
    const name = await askForText(ui, "New subfolder", "Subfolder name (nested paths like A/B are allowed):");
    if (!name) return;
    try {
      const res = await CivitaiDownloaderAPI.createModelDir(type, name);
      if (res && res.success) {
        await ui.loadAndPopulateSubdirs(type);
        if (ui.subdirSelect) ui.subdirSelect.value = res.created || "";
        ui.showToast(`Created folder: ${res.created}`, "success");
      } else {
        ui.showToast(res?.error || "Failed to create the folder.", "error");
      }
    } catch (e) {
      ui.showToast(errorToastText(e, "Could not create the folder"), "error", 6000);
    }
  });

  // --- Search source switch (radio group: arrow keys work natively) ---
  for (const radio of ui.searchSourceRadios) {
    radio.addEventListener("change", () => {
      if (radio.checked) ui.setSearchSource(radio.value);
    });
  }

  // --- Search ---
  ui.searchForm.addEventListener("submit", (event) => {
    event.preventDefault();
    ui.searchPagination.currentPage = 1;
    ui.handleSearchSubmit();
  });

  ui.searchResultsContainer.addEventListener("click", (event) => {
    const browseButton = event.target.closest(".civitai-hf-browse");
    if (browseButton) {
      event.preventDefault();
      ui.openHfBrowserFromSearch(Number(browseButton.dataset.index));
      return;
    }
    const downloadButton = event.target.closest(".civitai-search-download-button");
    if (downloadButton) {
      event.preventDefault();
      const { modelId, versionId, modelType } = downloadButton.dataset;
      if (!modelId || !versionId) {
        ui.showToast("Missing model or version ID for this entry.", "error");
        return;
      }
      ui.prefillDownload({ modelId, versionId, civitaiType: modelType });
      return;
    }

    const viewAllButton = event.target.closest(".show-all-versions-button");
    if (viewAllButton) {
      const container = ui.searchResultsContainer.querySelector(`#civitai-all-versions-${CSS.escape(viewAllButton.dataset.modelId || "")}`);
      if (!container) return;
      const show = container.hidden;
      container.hidden = !show;
      viewAllButton.setAttribute("aria-expanded", String(show));
      const label = document.createElement("span");
      label.textContent = show ? "Show less" : `All versions (${Number(viewAllButton.dataset.totalVersions) || 0})`;
      viewAllButton.replaceChildren(label);
      viewAllButton.insertAdjacentHTML("beforeend", icon(show ? "chevron-up" : "chevron-down"));
    }
  });

  ui.searchPaginationContainer.addEventListener("click", (event) => {
    const button = event.target.closest(".civitai-page-button");
    if (!button || button.disabled) return;
    const page = parseInt(button.dataset.page, 10);
    if (page && page !== ui.searchPagination.currentPage) {
      ui.searchPagination.currentPage = page;
      ui.handleSearchSubmit();
      ui.tabContents.search?.scrollTo?.({ top: 0 });
    }
  });

  // --- Status tab ---
  ui.statusContent.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    const downloadId = button.dataset.id;
    if (downloadId) {
      if (button.classList.contains("civitai-cancel-button")) ui.handleCancelDownload(downloadId);
      else if (button.classList.contains("civitai-retry-button")) ui.handleRetryDownload(downloadId, button);
      else if (button.classList.contains("civitai-openpath-button")) ui.handleOpenPath(downloadId, button);
    } else if (button.id === "civitai-clear-history-button") {
      ui.requestClearHistory();
    }
  });

  // --- Settings ---
  ui.settingsForm.addEventListener("submit", (event) => {
    event.preventDefault();
    ui.handleSettingsSave();
  });
  ui.settingsSetGlobalRootButton?.addEventListener("click", () => ui.handleSetGlobalRoot());
  ui.settingsClearGlobalRootButton?.addEventListener("click", () => ui.handleClearGlobalRoot());

  // --- Fallback confirmation dialog (only used when ComfyUI's dialog API is missing) ---
  ui.confirmClearNoButton.addEventListener("click", () => ui.resolveFallbackConfirm(false));
  ui.confirmClearYesButton.addEventListener("click", () => ui.resolveFallbackConfirm(true));
  ui.confirmClearModal.addEventListener("mousedown", (event) => {
    if (event.target === ui.confirmClearModal) ui.resolveFallbackConfirm(false);
  });
}
