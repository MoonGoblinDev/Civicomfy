# Civicomfy 2.0 frontend foundation (session A)

Ready to use. Everything lives in `web/js/app/`. Source comments next to each component have the full prop list.

## Writing a view

`web/js/app/views/<id>.js`:

```js
import { html, useState, useEffect } from "../html.js";
import { ViewHeader, Button, EmptyState, toast } from "../components/index.js";
import { useStore, navigate, store } from "../store.js";
import { fetchJson, getJson, postJson, ApiError, errorText, routeAvailable } from "../api.js";
import { useComfyEvent, onComfyEvent } from "../events.js";
import { app, api, openWorkflowOnCanvas, currentCanvasWorkflow } from "../comfy.js";
import { formatBytes, formatCount, timeAgo, timeUntil, copyText } from "../lib/format.js";

function Gallery({ params, active }) {          // params from navigate(); active = visible and window open
  return html`<div class="cv-view">
    <${ViewHeader} title="Gallery" actions=${html`<${Button}>…<//>`}>…search/segmented…<//>
    <div class="cv-scroll"><div class="cv-body">…</div></div>
  </div>`;
}
export default { id: "gallery", label: "Gallery", icon: "gallery", order: 1, component: Gallery, badge: (s) => null };
```

- Views stay mounted after their first visit (hidden when inactive), so local state and scroll survive switching.
  Use `active` to pause polling.
- `ViewHeader` includes the window's close button. Use it (or put your own close button) in every view.
- A view that throws shows "This view stopped working" with Try again; the rest of the window keeps working.
- Nav order is fixed: discover, gallery, create, workflows, library, bookmarks, downloads, settings, accounts.
  settings + accounts sit in the "Settings" group. `icon` is an `Icon` name (nav icons exist for every id).
- `badge(state) -> number|null` shows on your nav item. The action-bar badge sums the `downloads` and `create`
  view badges (C: return your running-job count from `create`'s badge).

## html.js
`html` (htm bound to Preact `h`), `render`, `Fragment`, `createPortal`, all hooks (`useState`, `useEffect`,
`useMemo`, `useRef`, `useCallback`, `useReducer`, `useContext`, `useId`, `useLayoutEffect`, `useErrorBoundary`),
`cx(...classes)`. Preact 11.2.0, htm 3.1.1. Close tags with `<//>`.

## store.js
- `store.get()`, `store.set(patch | (s) => patch)`, `store.subscribe(fn)`; `useStore(selector)` (shallow compare).
- Top-level keys by owner: `prefs`, `downloads`, `ui` (A); `account`, `library` (B); `create` (C); `gallery` (D).
  The shell loads `account` once from `GET /civicomfy/auth/status` on startup (and after the 1.x key migration);
  B, refresh it with `store.set({ account: status })` whenever it changes.
- `navigate(viewId, params)`, `back(fallback)`, `actions.open(id?, params?)`, `actions.close()`.
  Detail: `navigate("discover", { model: id, version: vid })`.
- `store.get().prefs`: `civitaiHost, numConnections, defaultModelType, nsfwBlurMinLevel, hideMature, searchLimit,
  searchSource, autoOpenDownloads` (ComfyUI settings `Civicomfy.*`). `setPref(key, value)`.
- `setUi({key: value})` for per-browser UI memory (localStorage, `store.get().ui`).

## api.js
- `fetchJson(path, {method, body, query, signal})` → JSON. Goes through ComfyUI's `api.fetchApi` (Comfy-User header).
  `getJson(path, query)`, `postJson(path, body)`.
- Throws `ApiError {status, code, message, fix, details, retryAfter, data, routeMissing}`. `routeMissing` is true for
  aiohttp's plain-text 404 (module not loaded). `errorText(err)` = "message fix".
- `routeAvailable(path)`: true if the route exists (GET on a POST-only route answers 405). Cached when true.

## events.js
`onComfyEvent(type, fn) -> unsubscribe`, `useComfyEvent(type, fn)` (component lifetime), `onReconnect(fn)`.

## comfy.js
`app`, `api`, `settingStore()`, `openWorkflowOnCanvas(data, name, {savedPath, confirmReplace})` (new tab; handles
API-format prompts), `currentCanvasWorkflow()`, `isApiFormatWorkflow`, `cleanWorkflowName`, `refreshWorkflowsSidebar`.

## Components (`components/index.js`)
- `Button {variant: default|primary|secondary|ghost|danger, size: sm|md|lg, icon, iconRight, href, busy, block}`
- `IconButton {icon, label (required), size, variant: ghost|outline, href}`
- `Chip {k, v, caret, pressed, icon, size}` · `ChipSelect {k, value, options, onChange, multiple, anyLabel, clearable, filterable}`
- `Segmented {options:[{value,label,icon?}], value, onChange, label, size}` · `Tabs {tabs:[{id,label,count?}], value, onChange}`
- `Field {label, hint, error}` wraps one control (wires id/aria) · `TextInput {value, onChange, onEnter, type, mono}` ·
  `SearchInput {value, onChange, onEnter, placeholder}` · `TextArea` · `Select {options, value, onChange, placeholder}` ·
  `Checkbox {checked, onChange, label, fg}` · `Slider {value, onChange, min, max, step, format}` ·
  `NumberInput {value, onChange, min, max, step, label}` — all `onChange(value)`, not the event.
- `Badge {tone: default|count|primary|success|warning|danger|muted|overlay, icon}` ·
  `StatusDot {tone: success|warning|danger|primary|muted}` (+ children = coloured label) ·
  `ProgressBar {value 0–1 | null (indeterminate), tone, thin}` · `Spinner {size: sm|lg}` · `Skeleton {width, height}`
- `Card {pad, inset}` · `Section {title, meta, actions}` (uppercase label head) · `EmptyState {icon, title, text, tone}`
  (+ children = actions) · `Callout {tone: info|warning|danger|success, title}`
- `Dialog {open, onClose, title, width, footer, dismissable}` (portal, focus trap, Esc) ·
  `showDialog((close) => vnode, {title?, width?, footer?: (close) => vnode}) -> Promise<value>` ·
  `confirm({title, message, confirmLabel, cancelLabel, danger}) -> Promise<boolean>`
- `Popover {open, anchor, onClose, align}` · `Menu {items:[{value,label,checked,icon,hint}|{sep}|{head}], onSelect}` ·
  `MenuButton {icon, label, items, onSelect}`
- `toast(message, kind: info|success|warning|error, {duration, action: {label, onClick}, detail})` (also exported as `Toast`)
- `Thumb {src, type, nsfwLevel, blurAt (default: the Settings blur level), height, ratio, width (CDN resize),
  revealKey, badges, topBadges, rounded}` — click to reveal, `civitaiImageUrl(url, width)`
- `ModelCard {item, onOpen, selected, extra, actions}` with the Discover item shape below · `modelState(item)`
- `FileRow {name, meta, folder, size, state:{tone,label}, checked, onToggle, radio, group, plain, actions}`
- `Icon {name, size, strokeWidth, label}` (see `ICONS` in Icon.js; ask A for more) · `Mark` (the logo tile)
- `ViewHeader {back: {label, onClick}, title, actions}` (+ children in the middle)
- `useLayer(ref, {active, onEscape, trap})` for your own overlays; `stopKeys` keeps keys away from ComfyUI shortcuts.

## Discover item shape (search results; B's bookmarks return the same)
```
{ id, source: "civitai"|"hf", name, type, base_model, creator: {username, image},
  image: {url, type: "image"|"video", nsfw_level}, stats: {downloads, likes, rating, rating_count},
  size_bytes, version: {id, name}, flags: {early_access: {ends_at}|null, paid, generation_only, archived},
  installed: bool|null, url }
```

## CSS
`theme.css` is loaded once. Every colour is a `--cv-*` variable (`--cv-bg, --cv-card, --cv-secondary, --cv-muted,
--cv-accent, --cv-input, --cv-fg, --cv-muted-fg, --cv-primary, --cv-destructive, --cv-warning, --cv-success,
--cv-border, --cv-shadow, --cv-ring`). Utility classes: `cv-row cv-col cv-grow cv-spacer cv-wrap cv-muted cv-small
cv-tiny cv-strong cv-mono cv-ellipsis cv-label cv-scroll cv-body cv-grid cv-tag cv-code cv-prose cv-divider`.
View-specific CSS: put a `<style>` in your view or a CSS file you load yourself, using only `--cv-*` variables,
scoped under your own class prefix.

## Hugging Face token
Moves server-side too: `GET /civicomfy/hf/token` → `{has_token, source: "stored"|"env"|"file"|null, hint}`,
`POST /civicomfy/hf/token {token}`, `DELETE /civicomfy/hf/token` (session A, `server/routes/HuggingFace.py`;
lands with Phase 2). B: the Accounts HF card can use these.

## Session A routes (landed)

- `GET /civicomfy/discover/search?q=&source=civitai|hf&types=&base=&sort=&period=&rating=pg|pg13|r|x|all&gguf=&hide_paid=&early_access=hide|only&checkpoint_type=&hide_installed=&cursor=&limit=`
  → `{items: [Discover item], next_cursor, total, engine: "search"|"rest"|"hf", notice?}`, or `{link: {kind: "civitai", model_id, version_id} | {kind: "hf", repo, revision, path, target}}`
  for a pasted link / AIR. Proxy failures fall back to `/api/v1/models` (cursor `r:…`).
- `GET /civicomfy/discover/filters` → `{types, base_models, sorts, periods, ratings, checkpoint_types, hf_sorts}` (each `[{value, label}]`).
- `GET /civicomfy/discover/model/{id}?version=` → `{model, versions, version: {files: [{id, name, kind: model|extra, format, fp, size, quant, size_bytes, sha256, folder, installed, scan}], images, trained_words, gating, air, …}, has_key}`.
- `POST /civicomfy/discover/precheck {version_id, file_id?, model_id?, usage_control?}` → `{ok: true}` or `{ok: false, code, message, fix, action}` (never downloads).
- `POST /civicomfy/download_files {items, group?}` → `{results, group}`; Python: `server.routes.DownloadFiles.queue_download_items(items, group=, request=)`.
- `POST /civicomfy/downloads/pause|resume {download_id}`, `POST /civicomfy/downloads/pause_all|resume_all`, `GET /civicomfy/downloads/group/{group}`.
- `GET /civitai/status` now also has `paused` and `disk: {path, free, total}`; history items carry `error_code, fix, action, retry_at, deadline`.
- `GET|POST|DELETE /civicomfy/hf/token`.
- Refusal codes: `utils/refusals.py` (`classify(status, body, host=…)`, `paid_flags(version.paidAccess)`).
- The 1.x frontend is removed. Its backend routes (`/civitai/search`, `/civitai/base_models`, `/civitai/download`, …) stay as API.

## Theme update (all 9 palettes checked)
- `--cv-link`: use it (not `--cv-primary`) for TEXT in the primary tone: links, primary-tone labels. Light's sky
  blue, Morning Class's brown and Skeleton's grey primaries are unreadable as text on their own windows.
  `<a>`, `.cv-badge--primary`, `.cv-state--primary` and `.cv-prose a` already use it. Keep `--cv-primary` for fills,
  borders and focus rings.
- `--cv-muted-fg` is now ComfyUI's muted-foreground nudged 20% toward the text colour (Solarized's was too faint).
- Discover search also takes `runnable=true` ("Only what my setup can run"); `GET discover/filters` returns
  `runnable: {rule, gpu}` for the tooltip. Model pages read bookmark state from D's `GET social/bookmark?model_id=`.
