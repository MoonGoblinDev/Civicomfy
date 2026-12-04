// Detects Hugging Face links / ids in the Download tab input. The backend parses them again
// (contract C1 parse_hf_url); this only decides which flow the UI shows.

import { isHfHostname, isValidHfRepoId } from "./sanitize.js";

// Filenames that look like a file (have an extension) rather than a folder.
const FILE_RE = /\.[A-Za-z0-9]{1,12}$/;

function cleanSegments(parts) {
  const out = [];
  for (const raw of parts) {
    if (!raw) continue;
    let seg;
    try {
      seg = decodeURIComponent(raw);
    } catch (_) {
      return null;
    }
    if (seg === "." || seg === ".." || seg.includes("\\") || /[\u0000-\u001f]/.test(seg)) return null;
    out.push(seg);
  }
  return out;
}

function result(repo, revision, pathParts, hint) {
  if (!isValidHfRepoId(repo)) return null;
  const path = pathParts && pathParts.length ? pathParts.join("/") : null;
  let kind = "repo";
  if (path) kind = hint === "file" || (hint !== "folder" && FILE_RE.test(path)) ? "file" : "folder";
  return { repo, revision: revision || "main", path, kind };
}

/**
 * Parse a Hugging Face URL (huggingface.co / hf.co) or a bare "owner/repo[/path]".
 * Returns {repo, revision, path, kind: "file"|"folder"|"repo"} or null (not HF, or a dataset/space link).
 */
export function parseHfInput(text) {
  const input = String(text ?? "").trim();
  if (!input) return null;

  if (/^https?:\/\//i.test(input) || /^(www\.)?(huggingface\.co|hf\.co)\//i.test(input)) {
    let url;
    try {
      url = new URL(/^https?:\/\//i.test(input) ? input : `https://${input}`);
    } catch (_) {
      return null;
    }
    if (!isHfHostname(url.hostname)) return null;
    const parts = cleanSegments(url.pathname.split("/"));
    if (!parts || parts.length < 2) return null;
    if (parts[0] === "datasets" || parts[0] === "spaces" || parts[0] === "models" && parts.length < 3) return null;
    const segs = parts[0] === "models" ? parts.slice(1) : parts;
    const repo = `${segs[0]}/${segs[1]}`;
    const action = segs[2];
    if (action === "resolve" || action === "blob") {
      return segs.length > 4 ? result(repo, segs[3], segs.slice(4), "file") : result(repo, segs[3], null);
    }
    if (action === "tree") return result(repo, segs[3], segs.slice(4), "folder");
    return result(repo, "main", null);
  }

  // Bare form: owner/repo[/path/in/repo]. Not numeric, no spaces, no scheme.
  if (/^\d+$/.test(input) || /\s/.test(input) || !input.includes("/")) return null;
  if (/^(www\.)?civitai\./i.test(input)) return null;
  const parts = cleanSegments(input.split("/"));
  if (!parts || parts.length < 2) return null;
  return result(`${parts[0]}/${parts[1]}`, "main", parts.slice(2));
}
