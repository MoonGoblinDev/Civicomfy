// Basic building blocks. Every component accepts `class` (extra class names) and passes unknown props
// (aria-*, title, data-*, id) to its root element where it makes sense.
import { html, cx, useId } from "../html.js";
import { Icon } from "./Icon.js";
import { actions } from "../store.js";

/**
 * Button: variant "default" (outlined) | "primary" | "secondary" | "ghost" | "danger"; size "sm" | "md" | "lg".
 * `icon` (name) before the label, `iconRight` after; `href` renders a link (opens in a new tab when external);
 * `busy` shows a spinner and disables.
 */
export function Button({ variant = "default", size = "md", icon = null, iconRight = null, href = null, busy = false,
  block = false, disabled = false, type = "button", class: cls = "", children, ...rest }) {
  const classes = cx("cv-btn", variant !== "default" && `cv-btn--${variant}`, size !== "md" && `cv-btn--${size}`,
    block && "cv-btn--block", cls);
  const iconSize = size === "sm" ? 14 : 16;
  const inner = html`${busy ? html`<${Spinner} size="sm" />` : icon ? html`<${Icon} name=${icon} size=${iconSize} />` : null}
    ${children}${iconRight ? html`<${Icon} name=${iconRight} size=${iconSize} />` : null}`;
  if (href) {
    const external = /^https?:/i.test(href);
    return html`<a class=${classes} href=${href} target=${external ? "_blank" : undefined}
      rel=${external ? "noopener noreferrer" : undefined} ...${rest}>${inner}</a>`;
  }
  return html`<button type=${type} class=${classes} disabled=${disabled || busy} aria-busy=${busy ? "true" : undefined} ...${rest}>${inner}</button>`;
}

/** IconButton: an icon-only button. `label` is required (aria-label + tooltip). variant "ghost" | "outline". */
export function IconButton({ icon, label, size = "md", variant = "ghost", href = null, class: cls = "", iconSize, ...rest }) {
  const classes = cx("cv-iconbtn", variant === "outline" && "cv-iconbtn--outline", size === "sm" && "cv-iconbtn--sm", cls);
  const inner = html`<${Icon} name=${icon} size=${iconSize || (size === "sm" ? 14 : 16)} />`;
  if (href) {
    return html`<a class=${classes} href=${href} target="_blank" rel="noopener noreferrer" aria-label=${label} title=${label} ...${rest}>${inner}</a>`;
  }
  return html`<button type="button" class=${classes} aria-label=${label} title=${label} ...${rest}>${inner}</button>`;
}

/**
 * Chip: a rounded pill button. As a filter it shows "k v ▾" (pass `k` and `v`, plus `caret`). As a toggle, pass
 * `pressed` (true/false). Plain tags: use <span class="cv-tag">.
 */
export function Chip({ k = null, v = null, pressed, caret = false, icon = null, size = "md", class: cls = "", children, ...rest }) {
  return html`<button type="button" class=${cx("cv-chip", size === "sm" && "cv-chip--sm", cls)}
    aria-pressed=${pressed === undefined ? undefined : pressed ? "true" : "false"} ...${rest}>
    ${icon ? html`<${Icon} name=${icon} size=${14} />` : null}
    ${k !== null ? html`<span class="cv-chip-k">${k}</span>` : null}
    ${v !== null ? html`<span class="cv-chip-v">${v}</span>` : null}
    ${children}
    ${caret ? html`<${Icon} name="chevron-down" size=${12} strokeWidth=${2.4} class="cv-muted" />` : null}
  </button>`;
}

/** Segmented: radio group. options [{value, label, icon?, disabled?}] */
export function Segmented({ options, value, onChange, label, size = "md", class: cls = "" }) {
  const onKey = (e) => {
    if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    e.preventDefault();
    const enabled = options.filter((o) => !o.disabled);
    const i = enabled.findIndex((o) => o.value === value);
    const next = enabled[(i + (e.key === "ArrowRight" ? 1 : -1) + enabled.length) % enabled.length];
    if (next) {
      onChange?.(next.value);
      const btn = e.currentTarget.querySelector(`[data-value="${CSS.escape(String(next.value))}"]`);
      btn?.focus();
    }
  };
  return html`<div role="radiogroup" aria-label=${label} class=${cx("cv-seg", size === "sm" && "cv-seg--sm", cls)} onKeyDown=${onKey}>
    ${options.map((o) => html`<button type="button" role="radio" key=${o.value} data-value=${o.value}
      aria-checked=${o.value === value ? "true" : "false"} tabindex=${o.value === value ? 0 : -1} disabled=${o.disabled}
      title=${o.title} onClick=${() => onChange?.(o.value)}>
      ${o.icon ? html`<${Icon} name=${o.icon} size=${14} />` : null}${o.label}</button>`)}
  </div>`;
}

/** Tabs: tabs [{id, label, count?}], value, onChange. Render the panel yourself. */
export function Tabs({ tabs, value, onChange, label, class: cls = "" }) {
  const onKey = (e) => {
    if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    e.preventDefault();
    const i = tabs.findIndex((t) => t.id === value);
    const next = tabs[(i + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length];
    if (next) onChange?.(next.id);
  };
  return html`<div role="tablist" aria-label=${label} class=${cx("cv-tabs", cls)} onKeyDown=${onKey}>
    ${tabs.map((t) => html`<button type="button" role="tab" key=${t.id} aria-selected=${t.id === value ? "true" : "false"}
      tabindex=${t.id === value ? 0 : -1} onClick=${() => onChange?.(t.id)}>
      ${t.label}${t.count !== undefined && t.count !== null ? html`<span class="cv-badge cv-badge--muted">${t.count}</span>` : null}
    </button>`)}
  </div>`;
}

/** Badge: tone "default" | "count" | "primary" | "success" | "warning" | "danger" | "muted" | "overlay". */
export function Badge({ tone = "default", icon = null, class: cls = "", children, ...rest }) {
  return html`<span class=${cx("cv-badge", tone !== "default" && `cv-badge--${tone}`, cls)} ...${rest}>
    ${icon ? html`<${Icon} name=${icon} size=${11} strokeWidth=${2.4} />` : null}${children}</span>`;
}

/** StatusDot: tone "success" | "warning" | "danger" | "primary" | "muted". With children: dot + coloured label. */
export function StatusDot({ tone = "muted", children, class: cls = "", ...rest }) {
  const dot = html`<span class=${cx("cv-dot", `cv-dot--${tone}`)} aria-hidden="true"></span>`;
  if (children === undefined || children === null || children === "") return html`<span class=${cx("cv-dot", `cv-dot--${tone}`, cls)} ...${rest}></span>`;
  return html`<span class=${cx("cv-state", `cv-state--${tone}`, cls)} ...${rest}>${dot}<span>${children}</span></span>`;
}

/** ProgressBar: value 0–1 (null = indeterminate). tone "primary" | "success" | "warning" | "danger". */
export function ProgressBar({ value = null, tone = "primary", thin = false, label = "Progress", class: cls = "" }) {
  const indeterminate = value === null || value === undefined || !Number.isFinite(Number(value));
  const pct = indeterminate ? 0 : Math.max(0, Math.min(1, Number(value))) * 100;
  return html`<div class=${cx("cv-progress", thin && "cv-progress--thin", tone !== "primary" && `cv-progress--${tone}`,
    indeterminate && "cv-progress--indeterminate", cls)} role="progressbar" aria-label=${label}
    aria-valuemin="0" aria-valuemax="100" aria-valuenow=${indeterminate ? undefined : Math.round(pct)}>
    <div style=${`width:${pct}%`}></div></div>`;
}

/** Card: a panel. `pad` adds the standard padding and column layout; `inset` is the darker inner tile. */
export function Card({ pad = false, inset = false, as = "div", class: cls = "", children, ...rest }) {
  const Tag = as;
  return html`<${Tag} class=${cx("cv-card", pad && "cv-card--pad", inset && "cv-card--inset", cls)} ...${rest}>${children}</${Tag}>`;
}

/** Section: an uppercase label, optional `meta` after it and `actions` on the right, then the children. */
export function Section({ title, meta = null, actions: right = null, class: cls = "", children, ...rest }) {
  const id = useId();
  return html`<section class=${cx("cv-section", cls)} aria-labelledby=${title ? id : undefined} ...${rest}>
    ${title || right ? html`<div class="cv-section-head">
      ${title ? html`<span class="cv-label" id=${id}>${title}</span>` : null}
      ${meta ? html`<span class="cv-tiny cv-muted">${meta}</span>` : null}
      <span class="cv-spacer"></span>${right}</div>` : null}
    ${children}
  </section>`;
}

/** EmptyState: icon, title, text, and optional action(s). tone "default" | "warning" | "danger". */
export function EmptyState({ icon = "search", title, text = null, tone = "default", children, class: cls = "" }) {
  return html`<div class=${cx("cv-empty", tone !== "default" && `cv-empty--${tone}`, cls)} role=${tone === "danger" ? "alert" : undefined}>
    ${icon ? html`<div class="cv-empty-icon"><${Icon} name=${icon} size=${22} /></div>` : null}
    ${title ? html`<div class="cv-empty-title">${title}</div>` : null}
    ${text ? html`<div class="cv-empty-text">${text}</div>` : null}
    ${children ? html`<div class="cv-row cv-wrap" style="justify-content:center;margin-top:4px">${children}</div>` : null}
  </div>`;
}

/** Callout: an inline message box. tone "info" | "warning" | "danger" | "success". */
export function Callout({ tone = "info", icon = null, title = null, children, class: cls = "" }) {
  const glyph = icon || { info: "info", warning: "alert", danger: "alert-circle", success: "check-circle" }[tone];
  return html`<div class=${cx("cv-callout", tone !== "info" && `cv-callout--${tone}`, cls)} role=${tone === "danger" ? "alert" : undefined}>
    <${Icon} name=${glyph} size=${16} style="margin-top:2px" />
    <div class="cv-grow">${title ? html`<div class="cv-strong">${title}</div>` : null}${children}</div>
  </div>`;
}

/** Spinner: size "sm" | "lg". */
export function Spinner({ size = "sm", label = "Loading" }) {
  return html`<span class=${cx("cv-spinner", size === "lg" && "cv-spinner--lg")} role="status" aria-label=${label}></span>`;
}

/** Skeleton block for loading states. */
export function Skeleton({ width = "100%", height = 14, radius = 6, style = "" }) {
  const w = typeof width === "number" ? `${width}px` : width;
  return html`<div class="cv-skeleton" aria-hidden="true" style=${`width:${w};height:${height}px;border-radius:${radius}px;${style}`}></div>`;
}

/**
 * ViewHeader: the top bar of a view, with the window's close button on the right.
 * `back` {label, onClick} renders "‹ label" first; `title`, then children (search, segmented…), then `actions`.
 */
export function ViewHeader({ back: backTo = null, title = null, actions: right = null, children, class: cls = "" }) {
  return html`<header class=${cx("cv-header", cls)}>
    ${backTo ? html`<button type="button" class="cv-crumb" onClick=${backTo.onClick}><${Icon} name="chevron-left" />${backTo.label}</button>
      ${title ? html`<span class="cv-muted" aria-hidden="true">/</span>` : null}` : null}
    ${title ? html`<h1 class="cv-ellipsis">${title}</h1>` : null}
    ${children}
    ${right ? html`<span class="cv-spacer"></span>${right}` : (children ? null : html`<span class="cv-spacer"></span>`)}
    <span class="cv-header-close"><${IconButton} icon="x" label="Close Civicomfy" onClick=${() => actions.close()} /></span>
  </header>`;
}
