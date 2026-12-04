import { CivitaiDownloaderAPI } from "../../api/civitai.js";
import { describeError, errorToastText, renderErrorBlock } from "../../utils/errors.js";
import { spinner } from "../icons.js";

export function debounceFetchDownloadPreview(ui, delay = 500) {
    clearTimeout(ui.modelPreviewDebounceTimeout);
    ui.modelPreviewDebounceTimeout = setTimeout(() => {
        fetchAndDisplayDownloadPreview(ui);
    }, delay);
}

function parseVersionId(value) {
    const n = parseInt(String(value ?? "").trim(), 10);
    return Number.isInteger(n) && n > 0 ? n : null;
}

export async function fetchAndDisplayDownloadPreview(ui) {
    const modelUrlOrId = ui.modelUrlInput.value.trim();
    const versionId = parseVersionId(ui.modelVersionIdInput.value);
    const requestKey = `${modelUrlOrId}|${versionId ?? ""}`;
    ui.previewRequestKey = requestKey;
    ui.setDownloadBlocked(null);

    if (!modelUrlOrId) {
        ui.downloadPreviewArea.replaceChildren();
        return;
    }

    ui.downloadPreviewArea.innerHTML = `<p class="civitai-loading">${spinner()}<span>Loading model details…</span></p>`;

    const settings = ui.settings;
    const params = {
        model_url_or_id: modelUrlOrId,
        model_version_id: versionId,
        api_key: settings.apiKey,
        civitai_host: settings.civitaiHost,
    };

    try {
        const result = await CivitaiDownloaderAPI.getModelDetails(params);
        if (ui.previewRequestKey !== requestKey) return; // a newer request superseded this one
        if (result && result.success !== false) {
            const state = ui.renderDownloadPreview(result);
            ui.setDownloadBlocked(state?.blocked ? state.reason : null);
            // Pick the save folder from the Civitai type, once per model (keeps manual choices).
            const modelKey = String(result.model_id ?? modelUrlOrId);
            if (result.model_type && ui.lastAutoFolderModel !== modelKey) {
                ui.lastAutoFolderModel = modelKey;
                await ui.setDownloadFolder(ui.folderForCivitaiType(result.model_type));
            }
        } else {
            renderErrorBlock(ui.downloadPreviewArea, { message: result?.error || "Unknown backend error", details: result?.details }, "Failed to get details");
        }
    } catch (error) {
        if (ui.previewRequestKey !== requestKey) return;
        renderErrorBlock(ui.downloadPreviewArea, error, "Could not load model details");
    }
}

function resetSubmitButton(ui) {
    ui.downloadSubmitButton.disabled = !!ui.downloadBlockedReason;
    ui.setSubmitLabel("Start Download");
}

export async function handleDownloadSubmit(ui) {
    if (ui.downloadBlockedReason) {
        ui.showToast(ui.downloadBlockedReason, "error", 5000);
        return;
    }
    const modelUrlOrId = ui.modelUrlInput.value.trim();
    if (!modelUrlOrId) {
        ui.showToast("Enter a model URL or ID first.", "error");
        ui.modelUrlInput.focus();
        return;
    }

    ui.downloadSubmitButton.disabled = true;
    ui.setSubmitLabel("Starting…", true);

    const settings = ui.settings;
    const connections = parseInt(ui.downloadConnectionsInput.value, 10);
    const params = {
        model_url_or_id: modelUrlOrId,
        model_type: ui.downloadModelTypeSelect.value,
        model_version_id: parseVersionId(ui.modelVersionIdInput.value),
        custom_filename: ui.customFilenameInput.value.trim(),
        subdir: ui.subdirSelect ? ui.subdirSelect.value.trim() : "",
        num_connections: Number.isInteger(connections) ? Math.min(16, Math.max(1, connections)) : settings.numConnections,
        force_redownload: ui.forceRedownloadCheckbox.checked,
        api_key: settings.apiKey,
        civitai_host: settings.civitaiHost,
    };

    const fileSelectEl = ui.modal.querySelector("#civitai-file-select");
    if (fileSelectEl && fileSelectEl.value) {
        const fid = parseInt(fileSelectEl.value, 10);
        if (Number.isInteger(fid)) params.file_id = fid;
    }

    try {
        const result = await CivitaiDownloaderAPI.downloadModel(params);
        const status = result?.status;
        if (status === "queued") {
            ui.showToast(`Download queued: ${result.details?.filename || "model"}`, "success");
            if (settings.autoOpenStatusTab) ui.switchTab("status");
            else ui.updateStatus();
        } else if (status === "exists") {
            ui.showToast(result.message || "The file already exists. Tick \"Force re-download\" to replace it.", "info", 5000);
        } else if (status === "exists_size_mismatch") {
            ui.showToast(result.message || "A file with this name exists but its size differs. Tick \"Force re-download\" to replace it.", "warning", 7000);
        } else {
            ui.showToast(`Unexpected response: ${status ?? "none"} ${result?.message || ""}`.trim(), "info");
        }
    } catch (error) {
        let text;
        if (error?.status === 409) {
            text = describeError(error, "Already downloading").text;
        } else {
            text = errorToastText(error, "Download failed");
        }
        ui.showToast(text, "error", 8000);
    } finally {
        resetSubmitButton(ui);
    }
}
