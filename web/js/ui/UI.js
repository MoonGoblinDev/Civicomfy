import { Feedback } from "./feedback.js";
import { setupEventListeners } from "./handlers/eventListeners.js";
import { handleDownloadSubmit, fetchAndDisplayDownloadPreview, debounceFetchDownloadPreview } from "./handlers/downloadHandler.js";
import { handleSearchSubmit, setSearchSource, openHfBrowserFromSearch, closeHfBrowser } from "./handlers/searchHandler.js";
import { setDownloadMode, refreshSubmitButton, clearDownloadWidgets } from "./handlers/downloadHandler.js";
import { renderHfSearchResults, renderHfPagination } from "./hfSearchRenderer.js";
import {
    handleSettingsSave,
    applySettings,
    loadGlobalRootSetting,
    handleSetGlobalRoot,
    handleClearGlobalRoot,
} from "./handlers/settingsHandler.js";
import {
    startStatusUpdates,
    stopStatusUpdates,
    updateStatus,
    handleCancelDownload,
    handleRetryDownload,
    handleOpenPath,
    requestClearHistory,
    handleClearHistory,
} from "./handlers/statusHandler.js";
import { renderSearchResults } from "./searchRenderer.js";
import { renderDownloadList } from "./statusRenderer.js";
import { renderDownloadPreview } from "./previewRenderer.js";
import { modalTemplate } from "./templates.js";
import { icon, spinner } from "./icons.js";
import { CivitaiDownloaderAPI } from "../api/civitai.js";
import { readSettings } from "../utils/settings.js";
import { setSelectOptions, hasOption } from "../utils/dom.js";
import { hasComfyConfirm, comfyConfirm, currentCanvasWorkflow } from "../utils/comfy.js";
import { WorkflowPanel } from "./workflowPanel.js";

// Used when the backend is older than contract §4 (no model_types in /civitai/base_models).
const FALLBACK_SEARCH_TYPES = [
    "Checkpoint", "LORA", "LoCon", "DoRA", "TextualInversion", "Hypernetwork", "Controlnet", "Upscaler",
    "MotionModule", "VAE", "TextEncoder", "UNet", "CLIPVision", "Poses", "Wildcards", "Detection",
];

// Used when /civitai/model_types returns the legacy {key: displayName} shape.
const FALLBACK_TYPE_TO_FOLDER = {
    Checkpoint: "checkpoints", LORA: "loras", LoCon: "loras", DoRA: "loras", TextualInversion: "embeddings",
    Hypernetwork: "hypernetworks", Controlnet: "controlnet", Upscaler: "upscale_models", VAE: "vae",
    TextEncoder: "text_encoders", CLIP: "text_encoders", UNet: "diffusion_models", CLIPVision: "clip_vision",
    MotionModule: "motion_models", Poses: "poses", Wildcards: "wildcards", Detection: "ultralytics",
};

const TYPE_LABELS = {
    LORA: "LoRA", LoCon: "LyCORIS / LoCon", DoRA: "DoRA", TextualInversion: "Embedding (Textual Inversion)",
    Controlnet: "ControlNet", MotionModule: "Motion Module", TextEncoder: "Text Encoder", UNet: "UNet / Diffusion model",
    CLIPVision: "CLIP Vision", VisionLanguage: "Vision-Language", LLM: "LLM", ComfyWorkflows: "Comfy Workflows", Workflows: "Workflows",
    AestheticGradient: "Aesthetic Gradient",
};

const FOCUSABLE = 'a[href], summary, button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export class CivitaiDownloaderUI {
    constructor() {
        this.modal = null;
        this.tabs = {};
        this.tabContents = {};
        this.activeTab = "download";
        this.folders = [];
        this.civitaiTypeToFolder = {};
        this.defaultFolder = "checkpoints";
        this.statusInterval = null;
        this.statusData = { queue: [], active: [], history: [] };
        this.lastStatusSerialized = null;
        this.baseModels = [];
        this.searchPagination = { currentPage: 1, totalPages: 1, limit: 20 };
        this.modelPreviewDebounceTimeout = null;
        this.revealedThumbs = new Set();
        this.downloadBlockedReason = null;
        this.externalDialogOpen = false;
        this.fallbackConfirmResolve = null;
        this.previouslyFocused = null;
        this.downloadMode = "empty";
        this.downloadWidget = null;   // HfFileCard / HfFileBrowser in the Download tab
        this.companionPanel = null;   // CivitaiCompanionsPanel when /civicomfy/companions answered
        this.searchSource = "civitai";
        this.searchBrowser = null;
        this.hfSearchItems = [];
        this.workflowPanel = null;    // WorkflowPanel in the Download tab (Civitai / HF workflow, or the canvas)
        this.workflowSupport = null;  // null = unknown, false = the backend has no /civicomfy/workflow/* routes

        this.buildModalHTML();
        this.cacheDOMElements();
        this.setupEventListeners();
        this.feedback = new Feedback(this.toastElement);
    }

    /** Live view of the ComfyUI settings store (changes in ComfyUI Settings apply right away). */
    get settings() {
        return readSettings();
    }

    // --- Core UI Methods ---
    buildModalHTML() {
        this.modal = document.createElement("div");
        this.modal.className = "civitai-downloader-modal";
        this.modal.id = "civitai-downloader-modal";
        this.modal.innerHTML = modalTemplate();
    }

    cacheDOMElements() {
        const q = (sel) => this.modal.querySelector(sel);
        this.dialogElement = q(".civitai-downloader-modal-content");
        this.closeButton = q("#civitai-close-modal");
        this.tabContainer = q(".civitai-downloader-tabs");

        // Download tab
        this.downloadForm = q("#civitai-download-form");
        this.downloadPreviewArea = q("#civitai-download-preview-area");
        this.modelUrlInput = q("#civitai-model-url");
        this.modelVersionIdInput = q("#civitai-model-version-id");
        this.downloadModelTypeSelect = q("#civitai-model-type");
        this.createModelTypeButton = q("#civitai-create-model-type");
        this.customFilenameInput = q("#civitai-custom-filename");
        this.subdirSelect = q("#civitai-subdir-select");
        this.createSubdirButton = q("#civitai-create-subdir");
        this.saveBasePathHint = q("#civitai-save-base-path");
        this.downloadConnectionsInput = q("#civitai-connections");
        this.forceRedownloadCheckbox = q("#civitai-force-redownload");
        this.downloadSubmitButton = q("#civitai-download-submit");
        this.downloadBlockedReasonEl = q("#civitai-download-blocked-reason");
        this.noApiKeyHint = q("#civitai-no-api-key-hint");
        this.civitaiFieldsRow = q("#civitai-civitai-fields");
        this.customFilenameGroup = q("#civitai-custom-filename-group");
        this.submitRow = q("#civitai-submit-row");
        this.modelFolderFields = Array.from(this.modal.querySelectorAll(".civitai-model-folder-field"));
        this.canvasCheckRow = q("#civitai-canvas-check-row");
        this.checkCanvasButton = q("#civitai-check-canvas");

        // Search tab
        this.searchForm = q("#civitai-search-form");
        this.searchQueryInput = q("#civitai-search-query");
        this.searchTypeSelect = q("#civitai-search-type");
        this.searchBaseModelSelect = q("#civitai-search-base-model");
        this.searchSortSelect = q("#civitai-search-sort");
        this.searchSubmitButton = q("#civitai-search-submit");
        this.searchResultsContainer = q("#civitai-search-results");
        this.searchPaginationContainer = q("#civitai-search-pagination");
        this.searchSourceRadios = Array.from(this.modal.querySelectorAll('input[name="civitai-search-source"]'));
        this.hfTaskSelect = q("#civitai-hf-task");
        this.hfLibrarySelect = q("#civitai-hf-library");
        this.hfSortSelect = q("#civitai-hf-sort");
        this.hfBrowserPanel = q("#civitai-hf-browser-panel");

        // Status tab
        this.statusContent = q("#civitai-status-content");
        this.activeListContainer = q("#civitai-active-list");
        this.queuedListContainer = q("#civitai-queued-list");
        this.historyListContainer = q("#civitai-history-list");
        this.statusIndicator = q("#civitai-status-indicator");
        this.activeCountSpan = q("#civitai-active-count");
        this.clearHistoryButton = q("#civitai-clear-history-button");
        this.confirmClearModal = q("#civitai-confirm-clear-modal");
        this.confirmClearYesButton = q("#civitai-confirm-clear-yes");
        this.confirmClearNoButton = q("#civitai-confirm-clear-no");
        this.confirmTitleEl = q("#civitai-confirm-title");
        this.confirmMessageEl = q("#civitai-confirm-message");

        // Settings tab
        this.settingsForm = q("#civitai-settings-form");
        this.settingsApiKeyInput = q("#civitai-settings-api-key");
        this.settingsHfTokenInput = q("#civitai-settings-hf-token");
        this.settingsHostSelect = q("#civitai-settings-host");
        this.settingsGlobalRootInput = q("#civitai-settings-global-root");
        this.settingsSetGlobalRootButton = q("#civitai-settings-set-global-root");
        this.settingsClearGlobalRootButton = q("#civitai-settings-clear-global-root");
        this.settingsConnectionsInput = q("#civitai-settings-connections");
        this.settingsDefaultTypeSelect = q("#civitai-settings-default-type");
        this.settingsAutoOpenCheckbox = q("#civitai-settings-auto-open-status");
        this.settingsHideMatureCheckbox = q("#civitai-settings-hide-mature");
        this.settingsNsfwThresholdSelect = q("#civitai-settings-nsfw-threshold");
        this.settingsSearchLimitInput = q("#civitai-settings-search-limit");
        this.settingsSaveButton = q("#civitai-settings-save");

        this.toastElement = q("#civitai-toast");

        this.tabs = {};
        this.modal.querySelectorAll(".civitai-downloader-tab").forEach((tab) => {
            this.tabs[tab.dataset.tab] = tab;
        });
        this.tabContents = {};
        this.modal.querySelectorAll(".civitai-downloader-tab-content").forEach((content) => {
            const tabName = content.id.replace("civitai-tab-", "");
            if (tabName) this.tabContents[tabName] = content;
        });
        for (const [name, tab] of Object.entries(this.tabs)) {
            tab.id = `civitai-tabbtn-${name}`;
            tab.tabIndex = name === this.activeTab ? 0 : -1;
            this.tabContents[name]?.setAttribute("aria-labelledby", tab.id);
        }
    }

    async initializeUI() {
        await Promise.all([this.populateModelTypes(), this.populateBaseModels(), this.loadGlobalRootSetting(), this.probeWorkflowSupport()]);
        this.applySettings();
        this.setSearchSource(this.settings.searchSource, { persist: false });
        await this.setDownloadFolder(this.preferredDefaultFolder(), { force: true });
    }

    // --- Model folders (contract §3) ---
    async populateModelTypes() {
        try {
            const res = await CivitaiDownloaderAPI.getModelTypes();
            let folders = [];
            let typeMap = {};
            let defaultFolder = "checkpoints";
            if (res && Array.isArray(res.folders)) {
                folders = res.folders.filter((f) => typeof f === "string" && f);
                typeMap = res.civitai_type_to_folder && typeof res.civitai_type_to_folder === "object" ? res.civitai_type_to_folder : {};
                if (typeof res.default_folder === "string" && res.default_folder) defaultFolder = res.default_folder;
            } else if (res && typeof res === "object") {
                folders = Object.keys(res); // legacy {key: displayName}
                typeMap = FALLBACK_TYPE_TO_FOLDER;
            }
            if (folders.length === 0) throw new Error("No model folders received.");

            this.folders = [...new Set(folders)].sort((a, b) => a.localeCompare(b));
            this.civitaiTypeToFolder = typeMap;
            this.defaultFolder = this.folders.includes(defaultFolder) ? defaultFolder : this.folders[0];
        } catch (error) {
            console.error("[Civicomfy] Failed to load model folders:", error);
            this.showToast("Failed to load model folders.", "error");
            this.folders = ["checkpoints"];
            this.civitaiTypeToFolder = FALLBACK_TYPE_TO_FOLDER;
            this.defaultFolder = "checkpoints";
        }
        const current = this.downloadModelTypeSelect.value;
        const items = this.folders.map((f) => ({ value: f, text: f }));
        setSelectOptions(this.downloadModelTypeSelect, items);
        setSelectOptions(this.settingsDefaultTypeSelect, items);
        if (hasOption(this.downloadModelTypeSelect, current)) this.downloadModelTypeSelect.value = current;
    }

    preferredDefaultFolder() {
        const wanted = this.settings.defaultModelType;
        return this.folders.includes(wanted) ? wanted : this.defaultFolder;
    }

    /** Folder for a Civitai model type (e.g. "LORA" -> "loras"); falls back to the default folder. */
    folderForCivitaiType(civitaiType) {
        if (typeof civitaiType === "string" && civitaiType) {
            const map = this.civitaiTypeToFolder || {};
            let folder = map[civitaiType];
            if (!folder) {
                const key = Object.keys(map).find((k) => k.toLowerCase() === civitaiType.toLowerCase());
                folder = key ? map[key] : null;
            }
            if (folder && this.folders.includes(folder)) return folder;
        }
        return this.defaultFolder;
    }

    async setDownloadFolder(folder, { force = false } = {}) {
        const select = this.downloadModelTypeSelect;
        if (!select || !folder || !hasOption(select, folder)) return;
        if (select.value !== folder || force) {
            select.value = folder;
            this.companionPanel?.setPrimaryFolder(folder);
            await this.loadAndPopulateSubdirs(folder);
            if (this.subdirSelect) this.subdirSelect.value = "";
        }
    }

    async loadAndPopulateSubdirs(modelType) {
        const select = this.subdirSelect;
        if (!select || !modelType) return;
        const requested = modelType;
        try {
            const res = await CivitaiDownloaderAPI.getModelDirs(modelType);
            if (this.downloadModelTypeSelect.value !== requested) return; // user switched meanwhile
            const current = select.value;
            const subdirs = Array.isArray(res?.subdirs) ? res.subdirs.filter((p) => p && typeof p === "string") : [];
            setSelectOptions(select, [{ value: "", text: "(root)" }, ...subdirs.map((rel) => ({ value: rel, text: rel }))]);
            if (hasOption(select, current)) select.value = current;
            if (this.saveBasePathHint) {
                const basePath = typeof res?.base_dir === "string" ? res.base_dir : "";
                this.saveBasePathHint.textContent = basePath ? `Base path: ${basePath}` : "";
            }
        } catch (e) {
            console.error("[Civicomfy] Failed to load subfolders:", e);
            setSelectOptions(select, [{ value: "", text: "(root)" }]);
            if (this.saveBasePathHint) this.saveBasePathHint.textContent = "";
        }
    }

    // --- Search filters (contract §4) ---
    async populateBaseModels() {
        let baseModels = [];
        let modelTypes = [];
        try {
            const result = await CivitaiDownloaderAPI.getBaseModels();
            if (!result || !Array.isArray(result.base_models)) throw new Error("Invalid base models data received.");
            baseModels = result.base_models.filter((b) => typeof b === "string" && b);
            if (Array.isArray(result.model_types)) modelTypes = result.model_types.filter((t) => typeof t === "string" && t);
        } catch (error) {
            console.error("[Civicomfy] Failed to load base models:", error);
            this.showToast("Failed to load the base model list.", "error");
        }
        if (modelTypes.length === 0) modelTypes = FALLBACK_SEARCH_TYPES;

        this.baseModels = [...new Set(baseModels)].sort((a, b) => a.localeCompare(b));
        setSelectOptions(this.searchBaseModelSelect, [
            { value: "any", text: "Any base model" },
            ...this.baseModels.map((b) => ({ value: b, text: b })),
        ]);
        const typeItems = modelTypes
            .map((t) => ({ value: t, text: TYPE_LABELS[t] || t }))
            .sort((a, b) => a.text.localeCompare(b.text));
        setSelectOptions(this.searchTypeSelect, [{ value: "any", text: "Any type" }, ...typeItems]);
    }

    /** Fill the Download tab from a search result and switch to it. */
    async prefillDownload({ modelId, versionId, civitaiType }) {
        this.modelUrlInput.value = String(modelId);
        this.modelVersionIdInput.value = String(versionId);
        this.customFilenameInput.value = "";
        this.forceRedownloadCheckbox.checked = false;
        this.lastAutoFolderModel = String(modelId);
        this.switchTab("download");
        this.showToast(`Filled the download form for model ${modelId}.`, "info", 3000);
        await this.setDownloadFolder(this.folderForCivitaiType(civitaiType));
        this.fetchAndDisplayDownloadPreview();
    }

    // --- Workflows (contracts W2-W6) ---

    /** Does the backend have the workflow routes? An empty inspect body answers 400 when it does, 404 when not. */
    async probeWorkflowSupport() {
        try {
            await CivitaiDownloaderAPI.workflowInspect({ probe: true }); // 200 when supported, 404 when not
            this.setWorkflowSupport(true);
        } catch (error) {
            this.setWorkflowSupport(!error?.routeMissing);
        }
    }

    setWorkflowSupport(supported) {
        this.workflowSupport = supported;
        if (this.canvasCheckRow) this.canvasCheckRow.hidden = supported === false;
    }

    /** Analyse the workflow on the canvas (W1 "graph" source) in the Download tab. */
    async analyzeCurrentWorkflow() {
        this.switchTab("download");
        if (this.workflowSupport === null) await this.probeWorkflowSupport();
        if (this.workflowSupport === false) {
            this.showToast("This Civicomfy server can't analyse workflows. Update Civicomfy and restart ComfyUI.", "error", 6000);
            return;
        }
        let current;
        try {
            current = currentCanvasWorkflow();
        } catch (error) {
            console.error("[Civicomfy] Could not serialize the current workflow:", error);
            current = null;
        }
        if (!current) {
            this.showToast("No workflow on the canvas to check.", "error");
            return;
        }
        // Leave the Civitai / HF preview: the canvas analysis replaces it.
        this.modelUrlInput.value = "";
        this.modelVersionIdInput.value = "";
        this.previewRequestKey = `canvas|${Date.now()}`;
        clearTimeout(this.modelPreviewDebounceTimeout);
        clearDownloadWidgets(this);
        this.setDownloadBlocked(null);
        this.setDownloadMode("canvas");
        const panel = new WorkflowPanel(this, this.downloadPreviewArea, {
            source: { source: "graph", workflow: current.workflow, name: current.name },
            mode: "canvas",
            title: `Current workflow: ${current.name}`,
            getOptions: () => this.downloadFormOptions(),
            onUnsupported: () => {
                this.setWorkflowSupport(false);
                this.setDownloadMode("empty");
                this.downloadPreviewArea.replaceChildren();
                this.showToast("This Civicomfy server can't analyse workflows. Update Civicomfy and restart ComfyUI.", "error", 6000);
            },
        });
        this.workflowPanel = panel;
        await panel.load();
    }

    /** Connections / force re-download from the Download form. */
    downloadFormOptions() {
        const n = parseInt(this.downloadConnectionsInput.value, 10);
        return {
            numConnections: Number.isInteger(n) ? Math.min(16, Math.max(1, n)) : this.settings.numConnections,
            forceRedownload: this.forceRedownloadCheckbox.checked,
        };
    }

    /** "Search Civitai" / "Search Hugging Face" for a model the workflow needs. */
    searchForHint(hint, source = "civitai") {
        this.switchTab("search");
        this.setSearchSource(source === "huggingface" ? "huggingface" : "civitai");
        this.searchQueryInput.value = String(hint || "").slice(0, 200);
        if (source !== "huggingface") {
            if (this.searchTypeSelect) this.searchTypeSelect.value = "any";
            if (this.searchBaseModelSelect) this.searchBaseModelSelect.value = "any";
        }
        this.searchPagination.currentPage = 1;
        this.handleSearchSubmit();
        try { this.searchQueryInput.focus({ preventScroll: true }); } catch (_) { /* ignore */ }
    }

    setDownloadBlocked(reason) {
        this.downloadBlockedReason = reason || null;
        this.downloadSubmitButton.disabled = !!reason || (!!this.companionPanel && this.companionPanel.summary().count === 0);
        this.downloadSubmitButton.title = reason || "";
        if (this.downloadBlockedReasonEl) {
            this.downloadBlockedReasonEl.textContent = reason || "";
            this.downloadBlockedReasonEl.hidden = !reason;
        }
    }

    setSubmitLabel(text, busy = false) {
        this.downloadSubmitButton.innerHTML = busy ? spinner() : icon("download");
        const span = document.createElement("span");
        span.textContent = text;
        this.downloadSubmitButton.appendChild(span);
    }

    updateApiKeyHint() {
        if (this.noApiKeyHint) this.noApiKeyHint.hidden = !!this.settings.apiKey;
    }

    switchTab(tabId) {
        if (!this.tabs[tabId] || !this.tabContents[tabId]) return;
        if (this.activeTab !== tabId) {
            const prev = this.activeTab;
            this.tabs[prev]?.classList.remove("active");
            this.tabs[prev]?.setAttribute("aria-selected", "false");
            if (this.tabs[prev]) this.tabs[prev].tabIndex = -1;
            this.tabContents[prev]?.classList.remove("active");

            this.tabs[tabId].classList.add("active");
            this.tabs[tabId].setAttribute("aria-selected", "true");
            this.tabs[tabId].tabIndex = 0;
            this.tabContents[tabId].classList.add("active");
            this.tabContents[tabId].scrollTop = 0;
            this.activeTab = tabId;
        }

        if (tabId === "status") this.updateStatus(true);
        else if (tabId === "settings") this.applySettings();
        else if (tabId === "download") {
            this.downloadConnectionsInput.value = String(this.settings.numConnections);
            this.updateApiKeyHint();
        }
    }

    // --- Modal Control ---
    isOpen() {
        return !!this.modal?.classList.contains("open");
    }

    openModal() {
        if (!this.modal) return;
        if (!this.isOpen()) this.previouslyFocused = document.activeElement;
        this.modal.classList.add("open");
        document.body.classList.add("civitai-modal-open");
        document.addEventListener("keydown", this.keydownHandler, true);
        this.updateApiKeyHint();
        this.startStatusUpdates();
        if (this.activeTab === "status") this.updateStatus(true);
        requestAnimationFrame(() => this.focusFirstField());
    }

    closeModal() {
        if (!this.modal) return;
        this.resolveFallbackConfirm(false);
        this.modal.classList.remove("open");
        document.body.classList.remove("civitai-modal-open");
        document.removeEventListener("keydown", this.keydownHandler, true);
        this.stopStatusUpdates();
        const prev = this.previouslyFocused;
        this.previouslyFocused = null;
        if (prev && prev !== document.body && typeof prev.focus === "function" && document.contains(prev)) {
            try { prev.focus(); } catch (_) { /* ignore */ }
        }
        // Never leave focus inside the hidden modal.
        if (this.modal.contains(document.activeElement)) document.activeElement.blur();
    }

    focusFirstField() {
        const panel = this.tabContents[this.activeTab];
        const target = panel?.querySelector("input:not([type=hidden]):not([disabled]), select, textarea") || this.closeButton;
        try { target?.focus({ preventScroll: true }); } catch (_) { /* ignore */ }
    }

    handleKeydown(event) {
        if (!this.isOpen() || this.externalDialogOpen) return;
        // Leave keys alone when focus is in something that isn't ours (e.g. a ComfyUI dialog).
        const active = document.activeElement;
        const ours = !active || active === document.body || this.modal.contains(active);
        if (!ours) return;

        if (event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            if (this.fallbackConfirmResolve) this.resolveFallbackConfirm(false);
            else this.closeModal();
            return;
        }
        if (event.key === "Tab") {
            const scope = this.fallbackConfirmResolve ? this.confirmClearModal : this.dialogElement;
            const focusables = Array.from(scope.querySelectorAll(FOCUSABLE)).filter((el) => el.offsetParent !== null || el === document.activeElement);
            if (focusables.length === 0) return;
            const first = focusables[0];
            const last = focusables[focusables.length - 1];
            if (!scope.contains(active)) {
                event.preventDefault();
                first.focus();
            } else if (event.shiftKey && active === first) {
                event.preventDefault();
                last.focus();
            } else if (!event.shiftKey && active === last) {
                event.preventDefault();
                first.focus();
            }
        }
    }

    // --- Confirm dialog: ComfyUI's when available, else our own ---
    async confirm({ title, message, type = "default", confirmLabel = "" }) {
        if (hasComfyConfirm()) {
            this.externalDialogOpen = true;
            try {
                return await comfyConfirm({ title, message, type });
            } catch (e) {
                console.warn("[Civicomfy] ComfyUI confirm dialog failed, using fallback:", e);
            } finally {
                this.externalDialogOpen = false;
            }
        }
        return await new Promise((resolve) => {
            this.fallbackConfirmResolve = resolve;
            this.fallbackConfirmReturnFocus = document.activeElement;
            if (this.confirmTitleEl) this.confirmTitleEl.textContent = String(title || "Are you sure?");
            if (this.confirmMessageEl) this.confirmMessageEl.textContent = String(message || "");
            this.confirmClearYesButton.textContent = String(confirmLabel || (type === "delete" ? "Clear History" : "OK"));
            this.confirmClearYesButton.classList.toggle("danger", type === "delete");
            this.confirmClearYesButton.classList.toggle("primary", type !== "delete");
            this.confirmClearModal.hidden = false;
            this.confirmClearNoButton.focus();
        });
    }

    resolveFallbackConfirm(result) {
        const resolve = this.fallbackConfirmResolve;
        if (!resolve) return;
        this.fallbackConfirmResolve = null;
        this.confirmClearModal.hidden = true;
        resolve(result === true);
        const back = this.fallbackConfirmReturnFocus;
        this.fallbackConfirmReturnFocus = null;
        const target = back && this.modal.contains(back) && back.offsetParent !== null ? back : this.clearHistoryButton;
        try { target?.focus(); } catch (_) { /* ignore */ }
    }

    // --- Utility Methods ---
    formatBytes(bytes, decimals = 2) {
        if (bytes === null || bytes === undefined || isNaN(bytes)) return "N/A";
        if (bytes === 0) return "0 Bytes";
        const k = 1024;
        const dm = decimals < 0 ? 0 : decimals;
        const sizes = ["Bytes", "KB", "MB", "GB", "TB"];
        const i = Math.min(sizes.length - 1, Math.floor(Math.log(Math.abs(bytes)) / Math.log(k)));
        return parseFloat((bytes / Math.pow(k, i)).toFixed(dm)) + " " + sizes[i];
    }

    formatSpeed(bytesPerSecond) {
        if (!isFinite(bytesPerSecond) || bytesPerSecond <= 0) return "";
        return this.formatBytes(bytesPerSecond) + "/s";
    }

    formatDuration(isoStart, isoEnd) {
        const diffSeconds = Math.round((new Date(isoEnd) - new Date(isoStart)) / 1000);
        if (isNaN(diffSeconds) || diffSeconds < 0) return "N/A";
        if (diffSeconds < 60) return `${diffSeconds}s`;
        return `${Math.floor(diffSeconds / 60)}m ${diffSeconds % 60}s`;
    }

    showToast(message, type = "info", duration = 3000) {
        this.feedback?.show(message, type, duration);
    }

    // --- Rendering (delegated to external renderers) ---
    renderDownloadList = (items, container, emptyMessage) => renderDownloadList(this, items, container, emptyMessage);
    renderSearchResults = (items) => renderSearchResults(this, items);
    renderDownloadPreview = (data) => renderDownloadPreview(this, data);
    renderHfSearchResults = (items) => renderHfSearchResults(this, items);
    renderHfPagination = (metadata) => renderHfPagination(this, metadata);

    renderSearchPagination(metadata) {
        const container = this.searchPaginationContainer;
        if (!container) return;
        this.searchPagination = { ...this.searchPagination, ...(metadata || {}) };
        const currentPage = Number(this.searchPagination.currentPage) || 1;
        const totalPages = Number(this.searchPagination.totalPages) || 1;
        const totalItems = Number(this.searchPagination.totalItems) || 0;
        if (totalPages <= 1) {
            container.replaceChildren();
            return;
        }

        const createButton = (label, page, { disabled = false, current = false, ariaLabel = "" } = {}) => {
            const button = document.createElement("button");
            button.type = "button";
            button.className = `civitai-button small civitai-page-button${current ? " primary active" : ""}`;
            button.dataset.page = String(page);
            button.disabled = disabled;
            button.textContent = label;
            if (ariaLabel) button.setAttribute("aria-label", ariaLabel);
            if (current) button.setAttribute("aria-current", "page");
            return button;
        };
        const ellipsis = () => {
            const span = document.createElement("span");
            span.className = "civitai-pagination-ellipsis";
            span.textContent = "…";
            return span;
        };

        const fragment = document.createDocumentFragment();
        fragment.appendChild(createButton("‹ Prev", currentPage - 1, { disabled: currentPage <= 1, ariaLabel: "Previous page" }));
        const startPage = Math.max(1, currentPage - 2);
        const endPage = Math.min(totalPages, currentPage + 2);
        if (startPage > 1) fragment.appendChild(createButton("1", 1));
        if (startPage > 2) fragment.appendChild(ellipsis());
        for (let i = startPage; i <= endPage; i++) {
            fragment.appendChild(createButton(String(i), i, { current: i === currentPage }));
        }
        if (endPage < totalPages - 1) fragment.appendChild(ellipsis());
        if (endPage < totalPages) fragment.appendChild(createButton(String(totalPages), totalPages));
        fragment.appendChild(createButton("Next ›", currentPage + 1, { disabled: currentPage >= totalPages, ariaLabel: "Next page" }));

        const info = document.createElement("div");
        info.className = "civitai-pagination-info";
        info.textContent = `Page ${currentPage} of ${totalPages} (${totalItems.toLocaleString()} models)`;
        fragment.appendChild(info);
        container.replaceChildren(fragment);
    }

    // --- Event Handlers and State Management (delegated to handlers) ---
    setupEventListeners = () => setupEventListeners(this);
    applySettings = () => applySettings(this);
    handleSettingsSave = () => handleSettingsSave(this);
    loadGlobalRootSetting = () => loadGlobalRootSetting(this);
    handleSetGlobalRoot = () => handleSetGlobalRoot(this);
    handleClearGlobalRoot = () => handleClearGlobalRoot(this);
    handleDownloadSubmit = () => handleDownloadSubmit(this);
    handleSearchSubmit = () => handleSearchSubmit(this);
    setSearchSource = (source, opts) => setSearchSource(this, source, opts);
    openHfBrowserFromSearch = (index) => openHfBrowserFromSearch(this, index);
    closeHfBrowser = () => closeHfBrowser(this);
    setDownloadMode = (mode) => setDownloadMode(this, mode);
    refreshSubmitButton = () => refreshSubmitButton(this);
    fetchAndDisplayDownloadPreview = () => fetchAndDisplayDownloadPreview(this);
    debounceFetchDownloadPreview = (delay) => debounceFetchDownloadPreview(this, delay);
    startStatusUpdates = () => startStatusUpdates(this);
    stopStatusUpdates = () => stopStatusUpdates(this);
    updateStatus = (force = false) => updateStatus(this, force);
    handleCancelDownload = (downloadId) => handleCancelDownload(this, downloadId);
    handleRetryDownload = (downloadId, button) => handleRetryDownload(this, downloadId, button);
    handleOpenPath = (downloadId, button) => handleOpenPath(this, downloadId, button);
    requestClearHistory = () => requestClearHistory(this);
    handleClearHistory = () => handleClearHistory(this);
}
