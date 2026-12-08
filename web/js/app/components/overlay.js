// Layers above the window: Dialog, showDialog(), confirm(), Popover/Menu/ChipSelect, toast().
// Everything renders into one host element (.cv-root) that the shell mounts once on <body>.
import { html, cx, render, createPortal, useEffect, useLayoutEffect, useRef, useState, useId, useCallback } from "../html.js";
import { Icon } from "./Icon.js";
import { Button, IconButton, Chip } from "./core.js";

// ---------- Host ----------

let hostEl = null;

/** The <div class="cv-root"> on <body> that every layer renders into. */
export function overlayHost() {
  if (hostEl && document.body.contains(hostEl)) return hostEl;
  hostEl = document.createElement("div");
  hostEl.className = "cv-root cv-overlay-host";
  hostEl.setAttribute("data-civicomfy", "overlays");
  document.body.appendChild(hostEl);
  return hostEl;
}

// ---------- Focus trap + Escape (one stack for every layer) ----------

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), '
  + 'textarea:not([disabled]), [tabindex]:not([tabindex="-1"]), [contenteditable="true"]';

const layerStack = [];

export function focusables(root) {
  if (!root) return [];
  return [...root.querySelectorAll(FOCUSABLE)].filter((el) => el.offsetParent !== null || el === document.activeElement);
}

function isTop(entry) {
  return layerStack[layerStack.length - 1] === entry;
}

/**
 * useLayer(ref, {active, onEscape, trap=true, autoFocus=true, restoreFocus=true}):
 * while active, Tab cycles inside ref, Escape calls onEscape (top-most layer only), and focus returns to where it
 * was when the layer closes. Keys are stopped from reaching ComfyUI's canvas shortcuts.
 */
export function useLayer(ref, { active = true, onEscape = null, trap = true, autoFocus = true, restoreFocus = true } = {}) {
  const escRef = useRef(onEscape);
  escRef.current = onEscape;
  useLayoutEffect(() => {
    if (!active) return undefined;
    const entry = { ref };
    layerStack.push(entry);
    const previous = document.activeElement;
    if (autoFocus) {
      requestAnimationFrame(() => {
        const root = ref.current;
        if (!root || root.contains(document.activeElement)) return;
        const preferred = root.querySelector("[data-autofocus]") || focusables(root)[0] || root;
        if (preferred === root && !root.hasAttribute("tabindex")) root.setAttribute("tabindex", "-1");
        preferred.focus?.({ preventScroll: true });
      });
    }
    const onKey = (e) => {
      if (!isTop(entry)) return;
      const root = ref.current;
      if (!root) return;
      if (e.key === "Escape" && escRef.current) {
        e.preventDefault();
        e.stopPropagation();
        escRef.current(e);
        return;
      }
      if (e.key === "Tab" && trap) {
        const items = focusables(root);
        if (!items.length) {
          e.preventDefault();
          return;
        }
        const first = items[0];
        const last = items[items.length - 1];
        const inside = root.contains(document.activeElement);
        if (e.shiftKey && (document.activeElement === first || !inside)) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && (document.activeElement === last || !inside)) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      const i = layerStack.indexOf(entry);
      if (i >= 0) layerStack.splice(i, 1);
      if (restoreFocus && previous && typeof previous.focus === "function" && document.body.contains(previous)) {
        try {
          previous.focus({ preventScroll: true });
        } catch (_) { /* ignore */ }
      }
    };
  }, [active]);
}

/** Stop keys typed inside our layers from triggering ComfyUI's global shortcuts. */
export function stopKeys(e) {
  if (e.key !== "Escape" && e.key !== "Tab") e.stopPropagation();
}

// ---------- Dialog ----------

/** Close every Civicomfy dialog (e.g. before handing the canvas back to ComfyUI). */
export const CLOSE_OVERLAYS_EVENT = "civicomfy:close-overlays";
export function closeAllOverlays() {
  window.dispatchEvent(new Event(CLOSE_OVERLAYS_EVENT));
}

/**
 * Dialog: a modal above the window. Props: open, onClose, title, width (px), footer (vnode), dismissable (true:
 * Esc / scrim / ✕ close it), class. Children are the body.
 */
export function Dialog({ open = true, onClose, title, width = 480, footer = null, dismissable = true, class: cls = "",
  label = null, children }) {
  const ref = useRef(null);
  const titleId = useId();
  useLayer(ref, { active: open, onEscape: dismissable ? () => onClose?.() : null });
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    if (!open) return undefined;
    const fn = () => closeRef.current?.();
    window.addEventListener(CLOSE_OVERLAYS_EVENT, fn);
    return () => window.removeEventListener(CLOSE_OVERLAYS_EVENT, fn);
  }, [open]);
  if (!open) return null;
  return createPortal(html`<div class="cv-layer cv-scrim" style="z-index:1100"
      onMouseDown=${(e) => { if (dismissable && e.target === e.currentTarget) onClose?.(); }}>
    <div ref=${ref} class=${cx("cv-dialog", cls)} role="dialog" aria-modal="true" aria-labelledby=${title ? titleId : undefined}
      aria-label=${title ? undefined : label} style=${`width:${typeof width === "number" ? `${width}px` : width}`} onKeyDown=${stopKeys}>
      ${title ? html`<div class="cv-dialog-head"><h2 id=${titleId}>${title}</h2>
        ${dismissable ? html`<${IconButton} icon="x" label="Close" onClick=${() => onClose?.()} />` : null}</div>` : null}
      <div class="cv-dialog-body">${children}</div>
      ${footer ? html`<div class="cv-dialog-foot">${footer}</div>` : null}
    </div>
  </div>`, overlayHost());
}

// Imperative dialogs: showDialog((close) => vnode) -> Promise resolving with what close(value) was given.
const dialogSlots = new Set();
let dialogSeq = 0;
const dialogSubs = new Set();

function notifyDialogs() {
  dialogSubs.forEach((fn) => fn([...dialogSlots]));
}

/**
 * showDialog(render, {title, width, dismissable}) -> Promise<value>. `render(close)` returns the body; call
 * close(value) to resolve. With `title` the body is wrapped in <Dialog>; without, render() must return a full
 * <Dialog> itself (for custom footers).
 */
export function showDialog(renderFn, opts = {}) {
  return new Promise((resolve) => {
    const slot = { id: ++dialogSeq, renderFn, opts, resolve };
    slot.close = (value) => {
      dialogSlots.delete(slot);
      notifyDialogs();
      resolve(value);
    };
    dialogSlots.add(slot);
    notifyDialogs();
  });
}

/**
 * confirm({title, message, confirmLabel="Continue", cancelLabel="Cancel", danger=false}) -> Promise<boolean>.
 * `message` may be a string or a vnode.
 */
export function confirm({ title = "Are you sure?", message = "", confirmLabel = "Continue", cancelLabel = "Cancel", danger = false } = {}) {
  return showDialog((close) => html`<${Dialog} title=${title} width=${440} onClose=${() => close(false)}
      footer=${html`<${Button} onClick=${() => close(false)}>${cancelLabel}<//>
        <${Button} variant=${danger ? "danger" : "primary"} class=${danger ? "cv-btn--primary" : ""} data-autofocus
          onClick=${() => close(true)}>${confirmLabel}<//>`}>
    ${typeof message === "string" ? html`<p class="cv-prose" style="color:var(--cv-fg)">${message}</p>` : message}
  <//>`).then((v) => v === true);
}

function DialogHost() {
  const [slots, setSlots] = useState([...dialogSlots]);
  useEffect(() => {
    dialogSubs.add(setSlots);
    const closeAll = () => [...dialogSlots].forEach((slot) => slot.close(undefined));
    window.addEventListener(CLOSE_OVERLAYS_EVENT, closeAll);
    return () => {
      dialogSubs.delete(setSlots);
      window.removeEventListener(CLOSE_OVERLAYS_EVENT, closeAll);
    };
  }, []);
  return html`${slots.map((slot) => {
    const body = slot.renderFn(slot.close);
    if (!slot.opts.title) return html`<${SlotWrap} key=${slot.id}>${body}<//>`;
    return html`<${Dialog} key=${slot.id} title=${slot.opts.title} width=${slot.opts.width || 480}
      dismissable=${slot.opts.dismissable !== false} footer=${slot.opts.footer ? slot.opts.footer(slot.close) : null}
      onClose=${() => slot.close(undefined)}>${body}<//>`;
  })}`;
}

function SlotWrap({ children }) {
  return children;
}

// ---------- Popover & Menu ----------

/** Position a fixed element under (or above) an anchor rect, kept inside the viewport. */
function place(anchorRect, el, align = "start") {
  const margin = 8;
  const w = el.offsetWidth;
  const h = el.offsetHeight;
  let left = align === "end" ? anchorRect.right - w : anchorRect.left;
  left = Math.max(margin, Math.min(left, window.innerWidth - w - margin));
  let top = anchorRect.bottom + 4;
  if (top + h > window.innerHeight - margin && anchorRect.top - h - 4 > margin) top = anchorRect.top - h - 4;
  top = Math.max(margin, Math.min(top, window.innerHeight - h - margin));
  el.style.left = `${Math.round(left)}px`;
  el.style.top = `${Math.round(top)}px`;
}

/**
 * Popover: floating panel anchored to `anchor` (an element). Closes on outside click and Escape.
 * Props: open, anchor, onClose, align "start" | "end", label, minWidth.
 */
export function Popover({ open, anchor, onClose, align = "start", label = null, minWidth = null, class: cls = "", role = "dialog", children }) {
  const ref = useRef(null);
  const mw = minWidth || (anchor ? Math.max(180, anchor.offsetWidth) : 180);
  useLayer(ref, { active: open, onEscape: () => onClose?.(), trap: false });
  useLayoutEffect(() => {
    if (!open || !ref.current || !anchor) return undefined;
    const update = () => anchor && ref.current && place(anchor.getBoundingClientRect(), ref.current, align);
    update();
    const onDown = (e) => {
      if (ref.current && !ref.current.contains(e.target) && !anchor.contains(e.target)) onClose?.();
    };
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, true);
    document.addEventListener("pointerdown", onDown, true);
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
      document.removeEventListener("pointerdown", onDown, true);
    };
  }, [open, anchor, align, mw]);
  if (!open) return null;
  return createPortal(html`<div ref=${ref} class=${cx("cv-popover", cls)} role=${role} aria-label=${label}
    style=${{ minWidth: `${mw}px`, left: "-9999px", top: "-9999px" }} onKeyDown=${stopKeys}>${children}</div>`, overlayHost());
}

/**
 * Menu: a list of items inside a Popover. items: [{value, label, hint?, tip?, checked?, disabled?, icon?} | {sep:true} |
 * {head:"Title"}]. `hint` is a short line under the label; `tip` is a longer explanation shown on hover. onSelect(value, item). `filterable` adds a filter box for long lists.
 */
export function Menu({ items, onSelect, multiple = false, filterable = false, label = null }) {
  const [filter, setFilter] = useState("");
  const listRef = useRef(null);
  const shown = filter
    ? items.filter((i) => !i.sep && !i.head && String(i.label).toLowerCase().includes(filter.toLowerCase()))
    : items;
  const move = (e) => {
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    const els = [...(listRef.current?.querySelectorAll(".cv-menu-item:not(:disabled)") || [])];
    if (!els.length) return;
    const i = els.indexOf(document.activeElement);
    let next = 0;
    if (e.key === "ArrowDown") next = i < 0 ? 0 : (i + 1) % els.length;
    if (e.key === "ArrowUp") next = i < 0 ? els.length - 1 : (i - 1 + els.length) % els.length;
    if (e.key === "End") next = els.length - 1;
    els[next].focus();
  };
  useEffect(() => {
    requestAnimationFrame(() => {
      const root = listRef.current;
      if (!root) return;
      const target = filterable ? root.parentElement?.querySelector(".cv-menu-filter")
        : root.querySelector('.cv-menu-item[aria-checked="true"]') || root.querySelector(".cv-menu-item:not(:disabled)");
      target?.focus();
    });
  }, []);
  return html`<div onKeyDown=${move}>
    ${filterable ? html`<input class="cv-input cv-menu-filter" placeholder="Filter" aria-label="Filter options" value=${filter}
      onInput=${(e) => setFilter(e.currentTarget.value)}
      onKeyDown=${(e) => { if (e.key === "ArrowDown") { e.preventDefault(); listRef.current?.querySelector(".cv-menu-item")?.focus(); } }} />` : null}
    <div ref=${listRef} role="menu" aria-label=${label}>
      ${shown.length === 0 ? html`<div class="cv-menu-head" style="text-transform:none;letter-spacing:0">No matches</div>` : null}
      ${shown.map((item, idx) => {
        if (item.sep) return html`<div key=${`s${idx}`} class="cv-menu-sep" role="separator"></div>`;
        if (item.head) return html`<div key=${`h${idx}`} class="cv-menu-head">${item.head}</div>`;
        return html`<button type="button" key=${String(item.value)} class="cv-menu-item" disabled=${item.disabled}
          role=${multiple ? "menuitemcheckbox" : "menuitemradio"} aria-checked=${item.checked ? "true" : "false"}
          title=${item.tip || undefined} aria-description=${item.tip || undefined}
          onClick=${() => onSelect?.(item.value, item)}>
          <span class="cv-menu-check">${item.checked ? html`<${Icon} name="check" size=${14} />` : null}</span>
          ${item.icon ? html`<${Icon} name=${item.icon} size=${14} />` : null}
          <span class="cv-grow">${item.label}${item.hint ? html`<div class="cv-tiny cv-muted">${item.hint}</div>` : null}</span>
        </button>`;
      })}
    </div>
  </div>`;
}

/**
 * ChipSelect: a filter chip ("Type  LoRA ▾") that opens a Menu.
 * options: [{value, label}] (or strings). value: single value, or an array when `multiple`. `anyLabel` is what the
 * chip shows when nothing is picked; `clearable` adds an "Any" entry.
 */
export function ChipSelect({ k, value, options, onChange, multiple = false, anyLabel = "Any", clearable = true,
  filterable = null, size = "md", label = null, disabled = false, icon = null, showCount = false }) {
  const [open, setOpen] = useState(false);
  const anchorRef = useRef(null);
  const opts = options.map((o) => (typeof o === "object" ? o : { value: o, label: String(o) }));
  const selected = multiple ? (Array.isArray(value) ? value : []) : value;
  const labelOf = (v) => opts.find((o) => o.value === v)?.label ?? String(v);
  let shown = anyLabel;
  if (multiple && selected.length) {
    if (showCount) shown = String(selected.length);
    else shown = selected.length === 1 ? labelOf(selected[0]) : `${labelOf(selected[0])} +${selected.length - 1}`;
  }
  if (!multiple && selected !== null && selected !== undefined && selected !== "") shown = labelOf(selected);
  // Multi-select: what's selected is listed first, so it's quick to untick. The order is taken when the menu opens,
  // so an option doesn't jump away from the pointer as it's ticked.
  const [pinned, setPinned] = useState([]);
  const toggleOpen = () => {
    if (!open && multiple) setPinned(selected.slice());
    setOpen(!open);
  };
  const ordered = multiple && pinned.length
    ? [...opts.filter((o) => pinned.includes(o.value)), { sep: true }, ...opts.filter((o) => !pinned.includes(o.value))]
    : opts;
  const items = [
    ...(clearable ? [{ value: "__any__", label: anyLabel, checked: multiple ? !selected.length : (selected === null || selected === undefined || selected === "") }, { sep: true }] : []),
    ...ordered.map((o) => (o.sep ? o : { ...o, checked: multiple ? selected.includes(o.value) : o.value === selected })),
  ];
  const pick = (v) => {
    if (v === "__any__") {
      onChange?.(multiple ? [] : null);
      setOpen(false);
      return;
    }
    if (multiple) {
      onChange?.(selected.includes(v) ? selected.filter((x) => x !== v) : [...selected, v]);
    } else {
      onChange?.(v);
      setOpen(false);
    }
  };
  // Only filters that can be cleared look "on"; a Sort or Period chip always has a value.
  const active = clearable && (multiple ? selected.length > 0 : !(selected === null || selected === undefined || selected === ""));
  return html`<span ref=${anchorRef} style="display:inline-flex">
    <${Chip} k=${k} v=${shown} icon=${icon} caret size=${size} disabled=${disabled} class=${active ? "cv-on" : ""}
      aria-haspopup="menu" aria-expanded=${open ? "true" : "false"} aria-label=${label || `${k}: ${shown}`}
      onClick=${toggleOpen} />
    <${Popover} open=${open} anchor=${anchorRef.current} onClose=${() => setOpen(false)} label=${k} role="presentation">
      <${Menu} items=${items} multiple=${multiple} onSelect=${pick} label=${k}
        filterable=${filterable === null ? opts.length > 12 : filterable} />
    <//>
  </span>`;
}

/** MenuButton: any trigger (render prop gets {open, toggle, ref}) plus a Menu. */
export function MenuButton({ icon = "more", label = "More", items, onSelect, align = "end", variant = "ghost" }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  return html`<span ref=${ref} style="display:inline-flex">
    <${IconButton} icon=${icon} label=${label} variant=${variant} aria-haspopup="menu" aria-expanded=${open ? "true" : "false"}
      onClick=${() => setOpen(!open)} />
    <${Popover} open=${open} anchor=${ref.current} align=${align} onClose=${() => setOpen(false)} label=${label} role="presentation">
      <${Menu} items=${items} label=${label} onSelect=${(v, item) => { setOpen(false); onSelect?.(v, item); }} />
    <//>
  </span>`;
}

// ---------- Toasts ----------

const toastList = [];
let toastSeq = 0;
const toastSubs = new Set();

function notifyToasts() {
  toastSubs.forEach((fn) => fn([...toastList]));
}

export function dismissToast(id) {
  const i = toastList.findIndex((t) => t.id === id);
  if (i >= 0) {
    clearTimeout(toastList[i].timer);
    toastList.splice(i, 1);
    notifyToasts();
  }
}

/**
 * toast(message, kind = "info" | "success" | "warning" | "error", {duration, action: {label, onClick}, detail})
 * -> id. Errors stay 8 s, others 4 s; duration 0 keeps it until dismissed. Repeats of the same text are merged.
 */
export function toast(message, kind = "info", opts = {}) {
  const text = String(message ?? "");
  const existing = toastList.find((t) => t.text === text && t.kind === kind);
  if (existing) dismissToast(existing.id);
  const id = ++toastSeq;
  const duration = opts.duration ?? (kind === "error" ? 8000 : 4000);
  const item = { id, text, kind, action: opts.action || null, detail: opts.detail || null };
  if (duration > 0) item.timer = setTimeout(() => dismissToast(id), duration);
  toastList.push(item);
  if (toastList.length > 5) dismissToast(toastList[0].id);
  notifyToasts();
  return id;
}

function ToastHost() {
  const [items, setItems] = useState([...toastList]);
  useEffect(() => {
    toastSubs.add(setItems);
    return () => toastSubs.delete(setItems);
  }, []);
  const icon = { success: "check-circle", warning: "alert", error: "alert-circle", info: "info" };
  return html`<div class="cv-toasts" role="region" aria-label="Civicomfy notifications">
    ${items.map((t) => html`<div key=${t.id} class=${`cv-toast cv-toast--${t.kind}`} role=${t.kind === "error" ? "alert" : "status"}>
      <${Icon} name=${icon[t.kind] || "info"} size=${16} style="margin-top:1px" />
      <div class="cv-grow">
        <div>${t.text}</div>
        ${t.detail ? html`<div class="cv-small cv-muted" style="margin-top:2px">${t.detail}</div>` : null}
        ${t.action ? html`<a style="display:inline-block;margin-top:4px;font-weight:500" onClick=${() => { dismissToast(t.id); t.action.onClick?.(); }}>${t.action.label}</a>` : null}
      </div>
      <button type="button" class="cv-iconbtn cv-iconbtn--sm" aria-label="Dismiss" onClick=${() => dismissToast(t.id)}><${Icon} name="x" size=${14} /></button>
    </div>`)}
  </div>`;
}

/** Rendered once by the shell (always mounted, also while the window is closed). */
export function OverlayHost() {
  return html`<${DialogHost} /><${ToastHost} />`;
}

/** Mount the overlay host on its own (e.g. for a dialog opened while the shell isn't loaded yet). */
export function mountOverlays() {
  const el = overlayHost();
  if (!el.__cvMounted) {
    el.__cvMounted = true;
    const inner = document.createElement("div");
    el.appendChild(inner);
    render(html`<${OverlayHost} />`, inner);
  }
  return el;
}

export function useToggle(initial = false) {
  const [on, set] = useState(initial);
  return [on, useCallback(() => set((v) => !v), []), set];
}
