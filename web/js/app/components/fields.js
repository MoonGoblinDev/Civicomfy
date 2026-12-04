// Form controls. Each takes `value` + `onChange(value)` (the value, not the event).
// Wrap them in <Field label hint error> for an accessible label: Field passes its generated id down through `id`.
import { html, cx, useId, cloneElement, toChildArray, useRef, useEffect } from "../html.js";
import { Icon } from "./Icon.js";

/** Field: label + control + hint/error. The first child gets id/aria-describedby wired up. */
export function Field({ label, hint = null, error = null, class: cls = "", children, inline = false }) {
  const id = useId();
  const hintId = `${id}-hint`;
  const kids = toChildArray(children);
  const first = kids[0];
  const described = error || hint ? hintId : undefined;
  const control = first && typeof first === "object"
    ? cloneElement(first, { id: first.props.id || id, "aria-describedby": described, "aria-invalid": error ? "true" : undefined })
    : first;
  return html`<div class=${cx("cv-field", cls)} style=${inline ? "flex-direction:row;align-items:center;gap:10px" : ""}>
    ${label ? html`<label class="cv-field-label" for=${first?.props?.id || id}>${label}</label>` : null}
    ${control}${kids.slice(1)}
    ${error ? html`<span class="cv-field-error" id=${hintId}>${error}</span>`
      : hint ? html`<span class="cv-field-hint" id=${hintId}>${hint}</span>` : null}
  </div>`;
}

export function TextInput({ value = "", onChange, onEnter, type = "text", mono = false, class: cls = "", autoFocus = false, ...rest }) {
  const ref = useRef(null);
  useEffect(() => {
    if (autoFocus) ref.current?.focus();
  }, []);
  return html`<input ref=${ref} type=${type} class=${cx("cv-input", mono && "cv-mono", cls)} value=${value ?? ""}
    onInput=${(e) => onChange?.(e.currentTarget.value)}
    onKeyDown=${(e) => { if (e.key === "Enter" && onEnter) { e.preventDefault(); onEnter(e.currentTarget.value); } }}
    autocomplete="off" spellcheck=${type === "text" ? undefined : "false"} ...${rest} />`;
}

/** SearchInput: the rounded search field with a leading icon and a clear button. */
export function SearchInput({ value = "", onChange, onEnter, placeholder = "Search", label = null, inputRef = null, class: cls = "", ...rest }) {
  const local = useRef(null);
  const ref = inputRef || local;
  return html`<label class=${cx("cv-search", cls)}>
    <${Icon} name="search" class="cv-muted" />
    <input ref=${ref} type="search" value=${value ?? ""} placeholder=${placeholder} aria-label=${label || placeholder}
      onInput=${(e) => onChange?.(e.currentTarget.value)}
      onKeyDown=${(e) => {
        if (e.key === "Enter") { e.preventDefault(); onEnter?.(e.currentTarget.value); }
        if (e.key === "Escape" && value) { e.preventDefault(); e.stopPropagation(); onChange?.(""); onEnter?.(""); }
      }}
      autocomplete="off" spellcheck="false" ...${rest} />
    ${value ? html`<button type="button" class="cv-iconbtn cv-iconbtn--sm" aria-label="Clear search"
      onClick=${() => { onChange?.(""); onEnter?.(""); ref.current?.focus(); }}><${Icon} name="x" size=${14} /></button>` : null}
  </label>`;
}

export function TextArea({ value = "", onChange, rows = 4, class: cls = "", ...rest }) {
  return html`<textarea class=${cx("cv-textarea", cls)} rows=${rows} value=${value ?? ""}
    onInput=${(e) => onChange?.(e.currentTarget.value)} ...${rest}></textarea>`;
}

/** Select: options [{value, label, disabled?}] or plain strings. */
export function Select({ value, onChange, options = [], placeholder = null, class: cls = "", ...rest }) {
  const opts = options.map((o) => (typeof o === "object" ? o : { value: o, label: String(o) }));
  return html`<select class=${cx("cv-select", cls)} value=${value ?? ""} onChange=${(e) => {
    const raw = e.currentTarget.value;
    const match = opts.find((o) => String(o.value) === raw);
    onChange?.(match ? match.value : raw);
  }} ...${rest}>
    ${placeholder !== null ? html`<option value="" disabled=${value !== "" && value !== null && value !== undefined}>${placeholder}</option>` : null}
    ${opts.map((o) => html`<option key=${String(o.value)} value=${String(o.value)} disabled=${o.disabled}>${o.label}</option>`)}
  </select>`;
}

/** Checkbox with its label. `fg` uses the foreground colour for the label (default is muted). */
export function Checkbox({ checked = false, onChange, label, fg = false, disabled = false, class: cls = "", ...rest }) {
  return html`<label class=${cx("cv-check", fg && "cv-check--fg", cls)} style=${disabled ? "opacity:.5;cursor:default" : ""}>
    <input type="checkbox" checked=${!!checked} disabled=${disabled} onChange=${(e) => onChange?.(e.currentTarget.checked)} ...${rest} />
    ${label}</label>`;
}

/** Slider: range input with the value shown after it. `format(v)` for the shown value. */
export function Slider({ value, onChange, min = 0, max = 1, step = 0.05, format = (v) => v, label = null, class: cls = "", ...rest }) {
  return html`<div class=${cx("cv-slider", cls)}>
    <input type="range" min=${min} max=${max} step=${step} value=${value} aria-label=${label}
      onInput=${(e) => onChange?.(Number(e.currentTarget.value))} ...${rest} />
    <output>${format(value)}</output></div>`;
}

/** NumberInput with − / + steppers, clamped to [min, max]. */
export function NumberInput({ value, onChange, min = -Infinity, max = Infinity, step = 1, class: cls = "", label = null, ...rest }) {
  const clamp = (n) => Math.min(max, Math.max(min, n));
  const set = (n) => {
    if (!Number.isFinite(n)) return;
    const decimals = String(step).includes(".") ? String(step).split(".")[1].length : 0;
    onChange?.(clamp(Number(n.toFixed(decimals))));
  };
  return html`<div class=${cx("cv-number", cls)}>
    <button type="button" aria-label=${`Decrease${label ? ` ${label}` : ""}`} onClick=${() => set(Number(value) - step)} disabled=${Number(value) <= min}>−</button>
    <input type="number" inputmode="decimal" value=${value} min=${Number.isFinite(min) ? min : undefined}
      max=${Number.isFinite(max) ? max : undefined} step=${step} aria-label=${label}
      onChange=${(e) => set(Number(e.currentTarget.value))} ...${rest} />
    <button type="button" aria-label=${`Increase${label ? ` ${label}` : ""}`} onClick=${() => set(Number(value) + step)} disabled=${Number(value) >= max}>+</button>
  </div>`;
}
