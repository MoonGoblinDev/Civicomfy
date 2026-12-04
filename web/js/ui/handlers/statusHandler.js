import { CivitaiDownloaderAPI } from "../../api/civitai.js";
import { errorToastText, renderErrorBlock } from "../../utils/errors.js";
import { setButtonContent } from "../icons.js";

const POLL_MS = 3000;

export function startStatusUpdates(ui) {
    if (!ui.statusInterval) {
        ui.updateStatus();
        ui.statusInterval = setInterval(() => ui.updateStatus(), POLL_MS);
    }
}

export function stopStatusUpdates(ui) {
    if (ui.statusInterval) {
        clearInterval(ui.statusInterval);
        ui.statusInterval = null;
    }
}

/** Poll /civitai/status. `force` re-renders even when nothing changed (e.g. on tab switch). */
export async function updateStatus(ui, force = false) {
    if (!ui.modal || !ui.modal.classList.contains("open")) return;
    if (ui.statusRequestInFlight) return;
    ui.statusRequestInFlight = true;
    try {
        const data = await CivitaiDownloaderAPI.getStatus();
        if (!data || !Array.isArray(data.active) || !Array.isArray(data.queue) || !Array.isArray(data.history)) {
            throw new Error("Invalid status data received from the server.");
        }
        const serialized = JSON.stringify(data);
        const changed = serialized !== ui.lastStatusSerialized;
        ui.lastStatusSerialized = serialized;
        ui.statusData = data;

        const activeCount = data.active.length + data.queue.length;
        ui.activeCountSpan.textContent = String(activeCount);
        ui.statusIndicator.hidden = activeCount === 0;

        if (ui.activeTab === "status" && (changed || force || ui.statusErrorShown)) {
            ui.statusErrorShown = false;
            ui.renderDownloadList(data.active, ui.activeListContainer, "No active downloads.");
            ui.renderDownloadList(data.queue, ui.queuedListContainer, "Download queue is empty.");
            ui.renderDownloadList(data.history, ui.historyListContainer, "No download history yet.");
        }
    } catch (error) {
        if (ui.activeTab === "status") {
            ui.statusErrorShown = true;
            renderErrorBlock(ui.activeListContainer, error, "Could not load download status");
            ui.queuedListContainer?.replaceChildren();
            ui.historyListContainer?.replaceChildren();
        }
    } finally {
        ui.statusRequestInFlight = false;
    }
}

export async function handleCancelDownload(ui, downloadId) {
    const button = ui.modal.querySelector(`.civitai-cancel-button[data-id="${CSS.escape(downloadId)}"]`);
    if (button) {
        button.disabled = true;
        setButtonContent(button, "spinner");
        button.title = "Cancelling…";
    }
    try {
        const result = await CivitaiDownloaderAPI.cancelDownload(downloadId);
        ui.showToast(result?.message || "Cancellation requested.", "info");
        ui.updateStatus(true);
    } catch (error) {
        ui.showToast(errorToastText(error, "Cancel failed"), "error", 6000);
        if (button) {
            button.disabled = false;
            setButtonContent(button, "x");
            button.title = "Cancel download";
        }
    }
}

function sourceOf(ui, downloadId) {
    const d = ui.statusData || {};
    const all = [...(d.active || []), ...(d.queue || []), ...(d.history || [])];
    const item = all.find((i) => i && String(i.id) === String(downloadId));
    return item && (item.source === "huggingface" || item.source === "hf") ? "hf" : "civitai";
}

export async function handleRetryDownload(ui, downloadId, button) {
    const source = sourceOf(ui, downloadId);
    button.disabled = true;
    setButtonContent(button, "spinner");
    button.title = "Retrying…";
    const restore = () => {
        button.disabled = false;
        setButtonContent(button, "retry");
        button.title = "Retry download";
    };
    try {
        const settings = ui.settings;
        const result = await CivitaiDownloaderAPI.retryDownload(downloadId, {
            api_key: settings.apiKey,
            civitai_host: settings.civitaiHost,
            hf_token: settings.hfToken,
        });
        if (result && result.success) {
            ui.showToast(result.message || "Retry queued.", "success");
            if (settings.autoOpenStatusTab) ui.switchTab("status");
            ui.updateStatus(true);
        } else {
            ui.showToast(errorToastText({ message: result?.error || "Unknown error", details: result?.details }, "Retry failed", { source }), "error", 6000);
            restore();
        }
    } catch (error) {
        ui.showToast(errorToastText(error, "Retry failed", { source }), "error", 6000);
        restore();
    }
}

export async function handleOpenPath(ui, downloadId, button) {
    button.disabled = true;
    setButtonContent(button, "spinner");
    button.title = "Opening…";
    try {
        const result = await CivitaiDownloaderAPI.openPath(downloadId);
        if (result && result.success) {
            ui.showToast(result.message || "Opened the folder.", "success");
        } else {
            ui.showToast(errorToastText({ message: result?.error || "Unknown error", details: result?.details }, "Open folder failed"), "error", 6000);
        }
    } catch (error) {
        ui.showToast(errorToastText(error, "Open folder failed"), "error", 6000);
    } finally {
        button.disabled = false;
        setButtonContent(button, "folder-open");
        button.title = "Open containing folder";
    }
}

export async function requestClearHistory(ui) {
    const confirmed = await ui.confirm({
        title: "Clear download history?",
        message: "This removes every entry from the download history. This cannot be undone.",
        type: "delete",
    });
    if (confirmed) await handleClearHistory(ui);
}

export async function handleClearHistory(ui) {
    ui.clearHistoryButton.disabled = true;
    try {
        const result = await CivitaiDownloaderAPI.clearHistory();
        if (result && result.success) {
            ui.showToast(result.message || "History cleared.", "success");
            ui.statusData.history = [];
            ui.lastStatusSerialized = null;
            ui.renderDownloadList([], ui.historyListContainer, "No download history yet.");
        } else {
            ui.showToast(errorToastText({ message: result?.error || "Unknown error", details: result?.details }, "Clear history failed"), "error", 6000);
        }
    } catch (error) {
        ui.showToast(errorToastText(error, "Clear history failed"), "error", 6000);
    } finally {
        ui.clearHistoryButton.disabled = false;
    }
}
