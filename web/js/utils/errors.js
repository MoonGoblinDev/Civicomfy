// Turn backend / Civitai errors into readable messages, with an API key hint for 401/403.

export const API_KEY_URL = "https://civitai.com/user/account";
export const HF_TOKEN_URL = "https://huggingface.co/settings/tokens";

function detailsToString(details) {
  if (details === null || details === undefined) return "";
  if (typeof details === "string") return details;
  try {
    return JSON.stringify(details);
  } catch (_) {
    return String(details);
  }
}

function truncate(text, max = 400) {
  const s = String(text ?? "");
  return s.length > max ? s.slice(0, max) + "…" : s;
}

/**
 * @param {object} [opts] {source: "civitai" | "hf"} picks the rate-limit wording and the auth hint.
 * @returns {{text: string, hint: string|null, status: number|undefined, retryAfter: number|null, source: string}}
 */
export function describeError(error, prefix = "", { source = "civitai" } = {}) {
  const hf = source === "hf";
  const status = error?.status;
  let main = String(error?.message || "Unknown error");
  const details = detailsToString(error?.details);
  if (details && details !== main && !main.includes(details)) main += ` (${details})`;

  let retryAfter = null;
  if (status === 429) {
    const secs = Number(error?.retryAfter);
    retryAfter = Number.isFinite(secs) && secs > 0 ? Math.ceil(secs) : null;
    main = `Rate limited by ${hf ? "Hugging Face" : "Civitai"}, ${retryAfter ? `retry in ${retryAfter}s` : "try again in a moment"}.`;
  }

  let hint = null;
  if (status === 401 || status === 403) {
    hint = hf
      ? "This repo may be gated or private: add a Hugging Face token in the Civicomfy Settings tab and accept the license on the repo's page."
      : "This may need a Civitai API key with the ModelsRead scope. Add it in the Civicomfy Settings tab.";
  }

  const text = truncate(prefix ? `${prefix}: ${main}` : main);
  return { text, hint, status, retryAfter, source: hf ? "hf" : "civitai" };
}

/** Short one-line message for toasts. */
export function errorToastText(error, prefix = "", opts = {}) {
  const info = describeError(error, prefix, opts);
  return info.hint ? `${info.text} ${info.hint}` : info.text;
}

/** Render an error block (text set safely) into `container`, replacing its content. */
export function renderErrorBlock(container, error, prefix = "", opts = {}) {
  if (!container) return;
  const info = describeError(error, prefix, opts);
  const wrap = document.createElement("div");
  wrap.className = "civitai-error-block";
  wrap.setAttribute("role", "alert");
  const p = document.createElement("p");
  p.className = "civitai-error-text";
  p.textContent = info.text;
  wrap.appendChild(p);
  if (info.hint) {
    const hint = document.createElement("p");
    hint.className = "civitai-error-hint";
    hint.textContent = info.hint + " ";
    const link = document.createElement("a");
    link.href = info.source === "hf" ? HF_TOKEN_URL : API_KEY_URL;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = info.source === "hf" ? "Create a token on huggingface.co" : "Create a key on civitai.com";
    hint.appendChild(link);
    wrap.appendChild(hint);
  }
  container.replaceChildren(wrap);
}
