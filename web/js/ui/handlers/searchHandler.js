import { CivitaiDownloaderAPI } from "../../api/civitai.js";
import { renderErrorBlock, errorToastText } from "../../utils/errors.js";
import { spinner } from "../icons.js";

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

export async function handleSearchSubmit(ui) {
    if (ui.searchCooldownTimer) return;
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
    try {
        const response = await CivitaiDownloaderAPI.searchModels(params);
        if (!response || !response.metadata || !Array.isArray(response.items)) {
            throw new Error("Received invalid data from the search API.");
        }
        ui.renderSearchResults(response.items);
        ui.renderSearchPagination(response.metadata);
    } catch (error) {
        renderErrorBlock(ui.searchResultsContainer, error, "Search failed");
        ui.showToast(errorToastText(error, "Search failed"), "error", 6000);
        if (error?.status === 429) cooldown = Number(error.retryAfter) || 5;
    } finally {
        if (cooldown > 0) startCooldown(ui, cooldown);
        else setSearchButton(ui, "Search", false);
    }
}
