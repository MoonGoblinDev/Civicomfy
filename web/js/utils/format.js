// Small formatting helpers shared by the renderers.

export function formatBytes(bytes, decimals = 2) {
  const n = Number(bytes);
  if (bytes === null || bytes === undefined || !Number.isFinite(n)) return "N/A";
  if (n === 0) return "0 Bytes";
  const k = 1024;
  const sizes = ["Bytes", "KB", "MB", "GB", "TB"];
  const i = Math.max(0, Math.min(sizes.length - 1, Math.floor(Math.log(Math.abs(n)) / Math.log(k))));
  return parseFloat((n / Math.pow(k, i)).toFixed(decimals < 0 ? 0 : decimals)) + " " + sizes[i];
}

/** Size in bytes, or null when unknown / not a positive number. */
export function positiveSize(value) {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? n : null;
}

export function formatCount(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n.toLocaleString() : "0";
}

export function formatDate(value) {
  if (!value) return "N/A";
  const d = new Date(value);
  return isNaN(d.getTime()) ? "N/A" : d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

/** "N files, X GB" (a "+" when some sizes are unknown). */
export function selectionSummary(count, totalBytes, unknownCount = 0) {
  const files = `${count} file${count === 1 ? "" : "s"}`;
  if (count === 0) return files;
  const size = totalBytes > 0 ? formatBytes(totalBytes) : (unknownCount ? "size unknown" : "0 Bytes");
  return `${files}, ${size}${unknownCount && totalBytes > 0 ? "+" : ""}`;
}

/** First 12 hex chars of a sha256, or "". */
export function shortSha(sha) {
  const s = String(sha || "").trim().toLowerCase();
  return /^[0-9a-f]{12,}$/.test(s) ? s.slice(0, 12) : "";
}
