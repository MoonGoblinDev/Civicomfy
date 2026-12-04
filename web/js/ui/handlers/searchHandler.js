import { CivitaiDownloaderAPI } from "../../api/civitai.js";
import { renderErrorBlock, errorToastText } from "../../utils/errors.js";
import { spinner } from "../icons.js";
import { saveSettings } from "../../utils/settings.js";
import { HfFileBrowser } from "../hfBrowser.js";

function setSearchButton(ui, text, disabled) {
    ui.searchSubmitButton.disabled = disabled;
    const label = ui.searchSubmitButton.querySelector("span");
    if (label) label.textContent = text;
    else ui.searchSubmitButton.textContent = text;
}

/** After a 429, keep the search button disabled with a countdown. */
function startCooldown(ui, seconds) {
    clearInterval(ui.searchCooldownTimer);
    let remaining = Math.max(1, Math.ceil(seconds));
    setSearchButton(ui, `Retry in ${remaining}s`, true);
    ui.searchCooldownTimer = setInterval(() => {
        remaining -= 1;
        if (remaining <= 0) {
            clearInterval(ui.searchCooldownTimer);
            ui.searchCooldownTimer = null;
            setSearchButton(ui, "Search", false);
        } else {
            setSearchButton(ui, `Retry in ${remaining}s`, true);
        }
    }, 1000);
}

/** Switch the Search tab between Civitai and Hugging Face (remembered in settings). */
export function setSearchSource(ui, source, { persist = true } = {}) {
    const next = source === "huggingface" ? "huggingface" : "civitai";
    const changed = ui.searchSource !== next;
    ui.searchSource = next;
    const hf = next === "huggingface";
    for (const radio of ui.searchSourceRadios) radio.checked = radio.value === next;
    ui.modal.querySelectorAll("#civitai-search-form .civitai-only").forEach((el) => { el.hidden = hf; });
    ui.modal.querySelectorAll("#civitai-search-form .hf-only").forEach((el) => { el.hidden = !hf; });
    ui.searchQueryInput.placeholder = hf ? "Search Hugging Face models…" : "Search Civitai…";
    if (changed) {
        ui.searchSeq = (ui.searchSeq || 0) + 1; // drop results of an in-flight search
        closeHfBrowser(ui);
        ui.searchPagination.currentPage = 1;
        ui.searchResultsContainer.replaceChildren();
        ui.searchPaginationContainer.replaceChildren();
    }
    if (persist && changed) saveSettings({ searchSource: next }).catch((e) => console.warn("[Civicomfy] Could not save the search source:", e));
}

/** Open the file browser for search result `index`; results stay in place (hidden) for "Back". */
export function openHfBrowserFromSearch(ui, index) {
    const item = ui.hfSearchItems?.[index];
    if (!item) return;
    closeHfBrowser(ui);
    ui.searchResultsContainer.hidden = true;
    ui.searchPaginationContainer.hidden = true;
    ui.hfBrowserPanel.hidden = false;
    const browser = new HfFileBrowser(ui, ui.hfBrowserPanel, {
        repo: item.repo,
        revision: "main",
        onBack: () => {
            closeHfBrowser(ui);
            ui.searchResultsContainer.querySelector(`.civitai-hf-browse[data-index="${Number(index)}"]`)?.focus();
        },
    });
    ui.searchBrowser = browser;
    ui.tabContents.search?.scrollTo?.({ top: 0 });
    browser.load().then(() => ui.hfBrowserPanel.querySelector(".civitai-hf-back")?.focus());
}

export function closeHfBrowser(ui) {
    ui.searchBrowser?.destroy();
    ui.searchBrowser = null;
    if (ui.hfBrowserPanel) {
        ui.hfBrowserPanel.hidden = true;
        ui.hfBrowserPanel.replaceChildren();
    }
    ui.searchResultsContainer.hidden = false;
    ui.searchPaginationContainer.hidden = false;
}

async function handleHfSearch(ui, seq) {
    const settings = ui.settings;
    const params = {
        query: ui.searchQueryInput.value.trim(),
        sort: ui.hfSortSelect.value || "downloads",
        limit: settings.searchLimit,
        page: ui.searchPagination.currentPage,
        hf_token: settings.hfToken,
    };
    if (ui.hfTaskSelect.value) params.pipeline_tag = ui.hfTaskSelect.value;
    if (ui.hfLibrarySelect.value) params.library = ui.hfLibrarySelect.value;
    const response = await CivitaiDownloaderAPI.hfSearch(params);
    if (seq !== ui.searchSeq) return; // source switched meanwhile
    if (!response || !Array.isArray(response.items)) throw new Error("Received invalid data from the Hugging Face search.");
    ui.renderHfSearchResults(response.items);
    ui.renderHfPagination({ currentPage: params.page, ...(response.metadata || {}) });
}

export async function handleSearchSubmit(ui) {
    if (ui.searchCooldownTimer) return;
    closeHfBrowser(ui);
    const source = ui.searchSource === "huggingface" ? "hf" : "civitai";
    const seq = (ui.searchSeq = (ui.searchSeq || 0) + 1);
    setSearchButton(ui, "Searching…", true);
    ui.searchResultsContainer.innerHTML = `<p class="civitai-loading">${spinner()}<span>Searching…</span></p>`;
    ui.searchPaginationContainer.replaceChildren();

    const settings = ui.settings;
    ui.searchPagination.limit = settings.searchLimit;
    const params = {
        query: ui.searchQueryInput.value.trim(),
        model_types: ui.searchTypeSelect.value === "any" ? [] : [ui.searchTypeSelect.value],
        base_models: ui.searchBaseModelSelect.value === "any" ? [] : [ui.searchBaseModelSelect.value],
        sort: ui.searchSortSelect.value,
        limit: settings.searchLimit,
        page: ui.searchPagination.currentPage,
        nsfw: !settings.hideMature,
        api_key: settings.apiKey,
        civitai_host: settings.civitaiHost,
    };

    let cooldown = 0;
    if (source === "hf") {
        try {
            await handleHfSearch(ui, seq);
        } catch (error) {
            if (seq !== ui.searchSeq) return;
            renderErrorBlock(ui.searchResultsContainer, error, "Search failed", { source: "hf" });
            ui.showToast(errorToastText(error, "Search failed", { source: "hf" }), "error", 6000);
            if (error?.status === 429) cooldown = Number(error.retryAfter) || 5;
        } finally {
            if (cooldown > 0) startCooldown(ui, cooldown);
            else setSearchButton(ui, "Search", false);
        }
        return;
    }
    try {
        const response = await CivitaiDownloaderAPI.searchModels(params);
        if (seq !== ui.searchSeq) return;
        if (!response || !response.metadata || !Array.isArray(response.items)) {
            throw new Error("Received invalid data from the search API.");
        }
        ui.renderSearchResults(response.items);
        ui.renderSearchPagination(response.metadata);
    } catch (error) {
        if (seq !== ui.searchSeq) return;
        renderErrorBlock(ui.searchResultsContainer, error, "Search failed");
        ui.showToast(errorToastText(error, "Search failed"), "error", 6000);
        if (error?.status === 429) cooldown = Number(error.retryAfter) || 5;
    } finally {
        if (cooldown > 0) startCooldown(ui, cooldown);
        else setSearchButton(ui, "Search", false);
    }
}
