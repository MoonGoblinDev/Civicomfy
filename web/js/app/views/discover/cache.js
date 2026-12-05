// Recent Discover reads, scoped to the current ComfyUI user and account settings.
import { api } from "../../comfy.js";
import { onComfyEvent, onReconnect } from "../../events.js";
import { store } from "../../store.js";

const entries = new Map();
const DETAIL_TTL = 60_000;
const README_TTL = 5 * 60_000;
const MAX_ENTRIES = 40;
let scope = [];
let generation = 0;

function syncScope() {
  const { account, hfToken } = store.get();
  const next = [api.user, account, hfToken];
  if (next.some((value, index) => value !== scope[index])) {
    entries.clear();
    generation++;
    scope = next;
  }
}

function keyFor(parts) {
  syncScope();
  return JSON.stringify(parts);
}

function storeEntry(key, entry) {
  entries.delete(key);
  entries.set(key, entry);
  if (entries.size > MAX_ENTRIES) entries.delete(entries.keys().next().value);
}

onComfyEvent("civicomfy.download", (event) => {
  if (event?.status !== "completed") return;
  generation++;
  for (const [key, entry] of entries) if (entry.kind !== "readme") entries.delete(key);
});
onReconnect(() => {
  generation++;
  entries.clear();
});

export function readDiscover(parts) {
  const entry = entries.get(keyFor(parts));
  return entry?.expires > Date.now() ? entry.value : null;
}

// Search builds up a result list page by page. A reply from before a cache
// invalidation must not repopulate it with data from a previous session.
export function saveDiscoverSnapshot(parts) {
  const key = keyFor(parts);
  const started = generation;
  return (value) => {
    syncScope();
    if (started === generation) storeEntry(key, { kind: parts[0], value, expires: Date.now() + DETAIL_TTL });
  };
}

export function loadDiscover(parts, load) {
  const key = keyFor(parts);
  const previous = entries.get(key);
  if (previous?.promise) return previous.promise;
  if (previous?.expires > Date.now()) return Promise.resolve(previous.value);

  const entry = { kind: parts[0], promise: null, value: null, expires: 0 };
  entry.promise = Promise.resolve().then(load).then((value) => {
    entry.value = value;
    entry.expires = Date.now() + (entry.kind === "readme" ? README_TTL : DETAIL_TTL);
    entry.promise = null;
    return value;
  }, (error) => {
    if (entries.get(key) === entry) entries.delete(key);
    throw error;
  });
  storeEntry(key, entry);
  return entry.promise;
}
