import { CivitaiDownloaderAPI } from "../../api/civitai.js";
import { describeError, errorToastText, renderErrorBlock } from "../../utils/errors.js";
import { parseHfInput } from "../../utils/hf.js";
import { spinner } from "../icons.js";
import { HfFileBrowser } from "../hfBrowser.js";
import { HfFileCard } from "../hfFileCard.js";
import { CivitaiCompanionsPanel } from "../civitaiCompanions.js";
import { WorkflowPanel, isWorkflowType, isWorkflowPath } from "../workflowPanel.js";
import { escapeHtml as esc, escapeAttr as attr, hfRepoUrl } from "../../utils/sanitize.js";
import { icon } from "../icons.js";

// Download tab modes: "empty" | "civitai" | "hf-file" | "hf-repo" | "workflow" (Civitai workflow version)
// | "hf-workflow" (HF .json / .zip) | "canvas" (the workflow on the canvas).
const WORKFLOW_MODES = new Set(["workflow", "hf-workflow", "canvas"]);

export function debounceFetchDownloadPreview(ui, delay = 500) {
    clearTimeout(ui.modelPreviewDebounceTimeout);
    ui.modelPreviewDebounceTimeout = setTimeout(() => {
        // Typing that ends on the same value (or paste + input for one paste) doesn't reload.
        if (previewKey(ui) === ui.previewRequestKey) return;
        fetchAndDisplayDownloadPreview(ui);
    }, delay);
}

function previewKey(ui) {
    const text = ui.modelUrlInput.value.trim();
    const versionId = parseHfInput(text) ? null : parseVersionId(ui.modelVersionIdInput.value);
    return `${text}|${versionId ?? ""}`;
}

function parseVersionId(value) {
    const n = parseInt(String(value ?? "").trim(), 10);
    return Number.isInteger(n) && n > 0 ? n : null;
}

function connectionsFromForm(ui) {
    const n = parseInt(ui.downloadConnectionsInput.value, 10);
    return Number.isInteger(n) ? Math.min(16, Math.max(1, n)) : ui.settings.numConnections;
}

export function clearDownloadWidgets(ui) {
    ui.downloadWidget?.destroy?.();
    ui.downloadWidget = null;
    ui.companionPanel?.destroy?.();
    ui.companionPanel = null;
    ui.workflowPanel?.destroy?.();
    ui.workflowPanel = null;
}

const clearWidgets = clearDownloadWidgets;

function workflowPanelOptions(ui, extra) {
    return { getOptions: () => ui.downloadFormOptions(), ...extra };
}

/** Show / hide the form fields that only make sense for one source, and refresh the submit button. */
export function setDownloadMode(ui, mode) {
    ui.downloadMode = mode;
    const hf = mode === "hf-file" || mode === "hf-repo";
    const workflow = WORKFLOW_MODES.has(mode);
    // A Civitai workflow keeps the Version ID field; the model folder fields belong to the workflow panel's models.
    if (ui.civitaiFieldsRow) ui.civitaiFieldsRow.hidden = hf || mode === "hf-workflow" || mode === "canvas";
    for (const el of ui.modelFolderFields || []) el.hidden = workflow;
    if (ui.customFilenameGroup) ui.customFilenameGroup.hidden = mode === "hf-repo" || workflow;
    if (ui.submitRow) ui.submitRow.hidden = hf || workflow;
    refreshSubmitButton(ui);
}

/** Submit label: "Download selected (N files, X GB)" with companions, else the single-file flow. */
export function refreshSubmitButton(ui) {
    if (ui.submitBusy) return;
    const panel = ui.companionPanel;
    if (ui.downloadMode === "civitai" && panel) {
        const { count, text } = panel.summary();
        ui.setSubmitLabel(`Download selected (${text})`);
        ui.downloadSubmitButton.disabled = !!ui.downloadBlockedReason || count === 0;
    } else {
        ui.setSubmitLabel("Start Download");
        ui.downloadSubmitButton.disabled = !!ui.downloadBlockedReason;
    }
}

export async function fetchAndDisplayDownloadPreview(ui) {
    const text = ui.modelUrlInput.value.trim();
    const hf = parseHfInput(text);
    const versionId = hf ? null : parseVersionId(ui.modelVersionIdInput.value);
    const requestKey = previewKey(ui);
    ui.previewRequestKey = requestKey;
    clearWidgets(ui);
    ui.setDownloadBlocked(null);

    if (!text) {
        setDownloadMode(ui, "empty");
        ui.downloadPreviewArea.replaceChildren();
        return;
    }

    if (hf) {
        if (hf.kind === "file" && isWorkflowPath(hf.path) && ui.workflowSupport !== false) {
            setDownloadMode(ui, "hf-workflow");
            const link = hfRepoUrl(hf.repo, { revision: hf.revision, path: hf.path, kind: "file" });
            ui.downloadPreviewArea.innerHTML = `
                <div class="civitai-hf-card">
                    <div class="civitai-hf-header">
                        <span class="civitai-hf-avatar">${icon("hf")}</span>
                        <div class="civitai-hf-header-info">
                            <h4 title="${attr(hf.path)}">${esc(hf.path.split("/").pop())}</h4>
                            <p class="civitai-muted">${esc(hf.repo)} @ ${esc(hf.revision)}</p>
                        </div>
                        ${link ? `<a href="${attr(link)}" target="_blank" rel="noopener noreferrer" class="civitai-button small" title="Open on Hugging Face"><span>Open on Hugging Face</span>${icon("external-link")}</a>` : ""}
                    </div>
                    <div data-role="workflow"></div>
                </div>`;
            const panel = new WorkflowPanel(ui, ui.downloadPreviewArea.querySelector('[data-role="workflow"]'), workflowPanelOptions(ui, {
                source: { source: "hf", repo: hf.repo, revision: hf.revision, path: hf.path },
                onUnsupported: () => {
                    if (ui.previewRequestKey === requestKey) fetchAndDisplayDownloadPreview(ui); // old single-file flow
                },
            }));
            ui.workflowPanel = panel;
            await panel.load();
            return;
        }
        if (hf.kind === "file") {
            setDownloadMode(ui, "hf-file");
            const card = new HfFileCard(ui, ui.downloadPreviewArea, {
                parsed: hf,
                getOptions: () => ({
                    numConnections: connectionsFromForm(ui),
                    forceRedownload: ui.forceRedownloadCheckbox.checked,
                    filename: ui.customFilenameInput.value.trim(),
                }),
            });
            ui.downloadWidget = card;
            await card.load();
        } else {
            setDownloadMode(ui, "hf-repo");
            const browser = new HfFileBrowser(ui, ui.downloadPreviewArea, {
                repo: hf.repo,
                revision: hf.revision,
                pathPrefix: hf.kind === "folder" ? hf.path : null,
                getOptions: () => ({ numConnections: connectionsFromForm(ui), forceRedownload: ui.forceRedownloadCheckbox.checked }),
            });
            ui.downloadWidget = browser;
            await browser.load();
        }
        return;
    }

    setDownloadMode(ui, "civitai");
    ui.downloadPreviewArea.innerHTML = `<p class="civitai-loading">${spinner()}<span>Loading model details…</span></p>`;

    const settings = ui.settings;
    const params = {
        model_url_or_id: text,
        model_version_id: versionId,
        api_key: settings.apiKey,
        civitai_host: settings.civitaiHost,
    };
    // Companions load in parallel; a failure (or an older backend without the route) keeps the single-file flow.
    const companionsPromise = CivitaiDownloaderAPI.companions({ ...params, hf_token: settings.hfToken })
        .then((data) => ({ data }), (error) => ({ error }));

    let details;
    try {
        details = await CivitaiDownloaderAPI.getModelDetails(params);
        if (ui.previewRequestKey !== requestKey) return; // a newer request superseded this one
        if (!details || details.success === false) {
            renderErrorBlock(ui.downloadPreviewArea, { message: details?.error || "Unknown backend error", details: details?.details }, "Failed to get details");
            return;
        }
        const state = ui.renderDownloadPreview(details);
        ui.setDownloadBlocked(state?.blocked ? state.reason : null);
        if (isWorkflowType(details.model_type) && ui.workflowSupport !== false) {
            mountCivitaiWorkflow(ui, details, null, requestKey);
            return;
        }
        // Pick the save folder from the Civitai type, once per model (keeps manual choices).
        const modelKey = String(details.model_id ?? text);
        if (details.model_type && ui.lastAutoFolderModel !== modelKey) {
            ui.lastAutoFolderModel = modelKey;
            await ui.setDownloadFolder(ui.folderForCivitaiType(details.model_type));
        }
    } catch (error) {
        if (ui.previewRequestKey !== requestKey) return;
        renderErrorBlock(ui.downloadPreviewArea, error, "Could not load model details");
        return;
    }

    const { data, error } = await companionsPromise;
    if (ui.previewRequestKey !== requestKey) return;
    const slot = ui.downloadPreviewArea.querySelector('[data-role="companions"]');
    if (!slot) return;
    // A version whose files are all workflows (e.g. typed "Other" on Civitai) is shown as a workflow too.
    const versionFiles = Array.isArray(data?.version_files) ? data.version_files.filter((f) => f && typeof f === "object") : [];
    const workflowFiles = versionFiles.filter((f) => f.is_workflow === true);
    if (ui.workflowSupport !== false && workflowFiles.length && workflowFiles.length === versionFiles.length) {
        mountCivitaiWorkflow(ui, details, null, requestKey);
        return;
    }
    if (error || !data || !Array.isArray(data.version_files)) {
        if (error && error.status !== 404) {
            const p = document.createElement("p");
            p.className = "civitai-hint";
            p.textContent = `Companion files unavailable (${describeError(error).text}). Downloading the selected file only.`;
            slot.replaceChildren(p);
        }
        refreshSubmitButton(ui);
        return;
    }
    const panel = new CivitaiCompanionsPanel(ui, slot, data, details, { onChange: () => refreshSubmitButton(ui) });
    if (!panel.usable) {
        refreshSubmitButton(ui);
        return; // no version files: keep the old flow (warnings are still shown)
    }
    ui.companionPanel = panel;
    ui.downloadPreviewArea.querySelector(".civitai-file-select-group")?.remove();
    if (ui.workflowSupport !== false && workflowFiles.length) addIncludedWorkflowOffer(ui, slot, details, workflowFiles, requestKey);
    // The primary file's folder (e.g. diffusion_models from the header check) drives "Save to folder".
    const primaryFolder = panel.primaryFolder();
    if (primaryFolder && ui.downloadModelTypeSelect.value !== primaryFolder) await ui.setDownloadFolder(primaryFolder);
    refreshSubmitButton(ui);
}

/** Show the Workflow panel for a Civitai workflow version in the preview's companions slot. */
function mountCivitaiWorkflow(ui, details, fileId, requestKey) {
    const slot = ui.downloadPreviewArea.querySelector('[data-role="companions"]');
    const versionId = parseVersionId(details?.version_id);
    if (!slot || !versionId) return;
    ui.companionPanel?.destroy?.();
    ui.companionPanel = null;
    ui.downloadPreviewArea.querySelector(".civitai-file-select-group")?.remove();
    setDownloadMode(ui, "workflow");
    const panel = new WorkflowPanel(ui, slot, workflowPanelOptions(ui, {
        source: { source: "civitai", model_version_id: versionId, file_id: fileId },
        onUnsupported: () => {
            if (ui.previewRequestKey === requestKey) fetchAndDisplayDownloadPreview(ui); // the old model flow
        },
    }));
    ui.workflowPanel = panel;
    panel.load();
}

/** A model version that also ships a workflow file: offer the Workflow panel for it below the files. */
function addIncludedWorkflowOffer(ui, slot, details, workflowFiles, requestKey) {
    const versionId = parseVersionId(details?.version_id);
    if (!versionId) return;
    const box = document.createElement("div");
    box.className = "civitai-workflow-offer";
    box.innerHTML = `
        <p>${icon("layers")}<span>This version also includes ${workflowFiles.length === 1 ? "a workflow" : `${workflowFiles.length} workflows`}: <strong>${esc(workflowFiles.map((f) => f.name || "workflow").join(", "))}</strong></span></p>
        <button type="button" class="civitai-button small civitai-workflow-offer-button">${icon("search")}<span>Show the workflow and the models it needs</span></button>
        <div data-role="included-workflow"></div>`;
    slot.appendChild(box);
    const button = box.querySelector(".civitai-workflow-offer-button");
    button.addEventListener("click", () => {
        if (ui.previewRequestKey !== requestKey) return;
        button.remove();
        const fileId = workflowFiles.length === 1 ? parseVersionId(workflowFiles[0].file_id) : null;
        const panel = new WorkflowPanel(ui, box.querySelector('[data-role="included-workflow"]'), workflowPanelOptions(ui, {
            source: { source: "civitai", model_version_id: versionId, file_id: fileId },
        }));
        ui.workflowPanel?.destroy?.();
        ui.workflowPanel = panel;
        panel.load();
    });
}

export async function handleDownloadSubmit(ui) {
    if (WORKFLOW_MODES.has(ui.downloadMode)) return; // the Workflow panel has its own buttons
    if (ui.downloadMode === "hf-file" || ui.downloadMode === "hf-repo") {
        await ui.downloadWidget?.download?.();
        return;
    }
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

    ui.submitBusy = true;
    ui.downloadSubmitButton.disabled = true;
    ui.setSubmitLabel("Starting…", true);
    try {
        if (ui.companionPanel) {
            await ui.companionPanel.submit({
                subdir: ui.subdirSelect ? ui.subdirSelect.value.trim() : "",
                filename: ui.customFilenameInput.value.trim(),
                numConnections: connectionsFromForm(ui),
                forceRedownload: ui.forceRedownloadCheckbox.checked,
            });
        } else {
            await singleFileDownload(ui, modelUrlOrId);
        }
    } finally {
        ui.submitBusy = false;
        refreshSubmitButton(ui);
    }
}

/** The round-1 flow: POST /civitai/download for one file. */
async function singleFileDownload(ui, modelUrlOrId) {
    const settings = ui.settings;
    const params = {
        model_url_or_id: modelUrlOrId,
        model_type: ui.downloadModelTypeSelect.value,
        model_version_id: parseVersionId(ui.modelVersionIdInput.value),
        custom_filename: ui.customFilenameInput.value.trim(),
        subdir: ui.subdirSelect ? ui.subdirSelect.value.trim() : "",
        num_connections: connectionsFromForm(ui),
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
        const text = error?.status === 409 ? describeError(error, "Already downloading").text : errorToastText(error, "Download failed");
        ui.showToast(text, "error", 8000);
    }
}
