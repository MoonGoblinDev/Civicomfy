import { app } from "../../../scripts/app.js";
import { addCssLink } from "./utils/dom.js";
import { SETTINGS_DEFINITIONS, migrateCookieSettings } from "./utils/settings.js";
import { CivitaiDownloaderUI } from "./ui/UI.js";

const EXTENSION_NAME = "Civicomfy";
const COMMAND_ID = "Civicomfy.Open";
const FIND_MISSING_COMMAND_ID = "Civicomfy.FindMissingModels";
const CSS_URL = `../civitaiDownloader.css`;
// Icon class defined in civitaiDownloader.css (an SVG mask), used by the command and the action bar button.
const ICON_CLASS = "civicomfy-icon";

let uiInstance = null;
let uiInitPromise = null;

async function getUI() {
    if (uiInstance) return uiInstance;
    if (!uiInitPromise) {
        uiInitPromise = (async () => {
            const ui = new CivitaiDownloaderUI();
            document.body.appendChild(ui.modal);
            uiInstance = ui;
            try {
                await ui.initializeUI();
            } catch (error) {
                console.error(`[${EXTENSION_NAME}] Error during UI initialization:`, error);
                ui.showToast("Error initializing Civicomfy. Check the browser console.", "error", 5000);
            }
            return ui;
        })();
    }
    return uiInitPromise;
}

async function openCivicomfy() {
    try {
        const ui = await getUI();
        ui.openModal();
    } catch (error) {
        console.error(`[${EXTENSION_NAME}] Cannot open the UI:`, error);
    }
}

async function findMissingModels() {
    try {
        const ui = await getUI();
        ui.openModal();
        await ui.analyzeCurrentWorkflow();
    } catch (error) {
        console.error(`[${EXTENSION_NAME}] Cannot check the current workflow:`, error);
    }
}

// --- Fallback for old frontends without app.extensionManager (or with the legacy menu) ---
function addLegacyMenuButton(attempt = 0) {
    if (document.getElementById("civitai-downloader-button")) return;
    const buttonGroup = document.querySelector(".comfyui-button-group");
    const legacyMenu = document.querySelector(".comfy-menu");
    if (!buttonGroup && !legacyMenu) {
        // Bounded retry: the menu may not be in the DOM yet. Give up after ~5 seconds.
        if (attempt < 10) setTimeout(() => addLegacyMenuButton(attempt + 1), 500);
        return;
    }
    const button = document.createElement("button");
    button.id = "civitai-downloader-button";
    button.type = "button";
    button.textContent = "Civicomfy";
    button.title = "Open Civicomfy";
    button.addEventListener("click", openCivicomfy);
    if (buttonGroup) {
        buttonGroup.appendChild(button);
    } else {
        const settingsButton = legacyMenu.querySelector("#comfy-settings-button");
        if (settingsButton) settingsButton.insertAdjacentElement("beforebegin", button);
        else legacyMenu.appendChild(button);
    }
}

function usesLegacyMenu() {
    if (!app.extensionManager) return true;
    try {
        const value = app.extensionManager.setting?.get?.("Comfy.UseNewMenu");
        return value === "Disabled";
    } catch (_) {
        return false;
    }
}

app.registerExtension({
    name: "Civicomfy.CivitaiDownloader",
    settings: SETTINGS_DEFINITIONS,
    commands: [
        {
            id: COMMAND_ID,
            label: "Civicomfy: Search and download Civitai models",
            menubarLabel: "Civicomfy",
            icon: ICON_CLASS,
            function: openCivicomfy,
        },
        {
            id: FIND_MISSING_COMMAND_ID,
            label: "Civicomfy: Find missing models for this workflow",
            menubarLabel: "Civicomfy: Find missing models for this workflow",
            icon: ICON_CLASS,
            function: findMissingModels,
        },
    ],
    menuCommands: [
        { path: ["Extensions"], commands: [COMMAND_ID, FIND_MISSING_COMMAND_ID] },
    ],
    // Ignored by frontends that don't support action bar buttons.
    actionBarButtons: [
        {
            icon: ICON_CLASS,
            label: "Civicomfy",
            tooltip: "Search and download models from Civitai",
            onClick: openCivicomfy,
        },
    ],
    async setup() {
        addCssLink(CSS_URL);
        try {
            await migrateCookieSettings();
        } catch (error) {
            console.warn(`[${EXTENSION_NAME}] Could not migrate settings from the old cookie:`, error);
        }
        if (usesLegacyMenu()) addLegacyMenuButton();
    },
});
