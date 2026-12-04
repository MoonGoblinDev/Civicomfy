import { CivitaiDownloaderAPI } from "../../api/civitai.js";
import { readSettings, saveSettings, MAX_CONNECTIONS } from "../../utils/settings.js";
import { errorToastText } from "../../utils/errors.js";
import { hasOption } from "../../utils/dom.js";

/** Fill the Settings tab (and download defaults) from the ComfyUI settings store. */
export function applySettings(ui) {
    const s = readSettings();
    if (ui.settingsApiKeyInput) ui.settingsApiKeyInput.value = s.apiKey;
    if (ui.settingsHfTokenInput) ui.settingsHfTokenInput.value = s.hfToken;
    if (ui.settingsHostSelect) ui.settingsHostSelect.value = s.civitaiHost;
    if (ui.settingsConnectionsInput) ui.settingsConnectionsInput.value = String(s.numConnections);
    if (ui.settingsDefaultTypeSelect) {
        if (hasOption(ui.settingsDefaultTypeSelect, s.defaultModelType)) {
            ui.settingsDefaultTypeSelect.value = s.defaultModelType;
        } else if (ui.settingsDefaultTypeSelect.options.length) {
            ui.settingsDefaultTypeSelect.value = hasOption(ui.settingsDefaultTypeSelect, ui.defaultFolder)
                ? ui.defaultFolder
                : ui.settingsDefaultTypeSelect.options[0].value;
        }
    }
    if (ui.settingsAutoOpenCheckbox) ui.settingsAutoOpenCheckbox.checked = s.autoOpenStatusTab;
    if (ui.settingsHideMatureCheckbox) ui.settingsHideMatureCheckbox.checked = s.hideMature;
    if (ui.settingsNsfwThresholdSelect) {
        const value = String(s.nsfwBlurMinLevel);
        if (!hasOption(ui.settingsNsfwThresholdSelect, value)) {
            const opt = document.createElement("option");
            opt.value = value;
            opt.textContent = `Level ${value} and above`;
            ui.settingsNsfwThresholdSelect.appendChild(opt);
        }
        ui.settingsNsfwThresholdSelect.value = value;
    }
    if (ui.settingsSearchLimitInput) ui.settingsSearchLimitInput.value = String(s.searchLimit);
    if (ui.downloadConnectionsInput) ui.downloadConnectionsInput.value = String(s.numConnections);
    ui.searchPagination.limit = s.searchLimit;
    ui.updateApiKeyHint();
}

export async function handleSettingsSave(ui) {
    const numConnections = parseInt(ui.settingsConnectionsInput.value, 10);
    if (!Number.isInteger(numConnections) || numConnections < 1 || numConnections > MAX_CONNECTIONS) {
        ui.showToast(`Connections must be between 1 and ${MAX_CONNECTIONS}.`, "error");
        return;
    }
    const searchLimit = parseInt(ui.settingsSearchLimitInput.value, 10);
    if (!Number.isInteger(searchLimit) || searchLimit < 5 || searchLimit > 100) {
        ui.showToast("Results per page must be between 5 and 100.", "error");
        return;
    }
    const defaultModelType = ui.settingsDefaultTypeSelect.value;

    ui.settingsSaveButton.disabled = true;
    try {
        const values = {
            apiKey: ui.settingsApiKeyInput.value.trim(),
            hfToken: ui.settingsHfTokenInput ? ui.settingsHfTokenInput.value.trim() : ui.settings.hfToken,
            civitaiHost: ui.settingsHostSelect.value,
            numConnections,
            autoOpenStatusTab: ui.settingsAutoOpenCheckbox.checked,
            hideMature: ui.settingsHideMatureCheckbox.checked,
            nsfwBlurMinLevel: Number(ui.settingsNsfwThresholdSelect.value),
            searchLimit,
        };
        if (defaultModelType) values.defaultModelType = defaultModelType;
        await saveSettings(values);
        ui.showToast("Settings saved.", "success");
    } catch (e) {
        console.error("[Civicomfy] Failed to save settings:", e);
        ui.showToast("Could not save settings.", "error");
    } finally {
        ui.settingsSaveButton.disabled = false;
    }
    applySettings(ui);
    if (defaultModelType) await ui.setDownloadFolder(defaultModelType);
}

export async function loadGlobalRootSetting(ui) {
    if (!ui.settingsGlobalRootInput) return;
    try {
        const result = await CivitaiDownloaderAPI.getGlobalRoot();
        ui.settingsGlobalRootInput.value = (result && typeof result.global_root === "string") ? result.global_root : "";
    } catch (e) {
        console.warn("[Civicomfy] Failed to load the global root setting:", e);
    }
}

export async function handleSetGlobalRoot(ui) {
    if (!ui.settingsGlobalRootInput) return;
    const path = ui.settingsGlobalRootInput.value.trim();
    if (!path) {
        ui.showToast("Enter a global root path first.", "error");
        return;
    }
    try {
        const result = await CivitaiDownloaderAPI.setGlobalRoot(path);
        ui.settingsGlobalRootInput.value = (result && typeof result.global_root === "string") ? result.global_root : path;
        ui.showToast("Global root updated.", "success");
        await ui.loadAndPopulateSubdirs(ui.downloadModelTypeSelect?.value);
    } catch (e) {
        ui.showToast(errorToastText(e, "Could not set the global root"), "error", 6000);
    }
}

export async function handleClearGlobalRoot(ui) {
    if (!ui.settingsGlobalRootInput) return;
    try {
        await CivitaiDownloaderAPI.clearGlobalRoot();
        ui.settingsGlobalRootInput.value = "";
        ui.showToast("Global root cleared. Using the default ComfyUI paths.", "success");
        await ui.loadAndPopulateSubdirs(ui.downloadModelTypeSelect?.value);
    } catch (e) {
        ui.showToast(errorToastText(e, "Could not clear the global root"), "error", 6000);
    }
}
