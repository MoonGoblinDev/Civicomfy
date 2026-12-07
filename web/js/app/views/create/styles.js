// Create view styles (session C). Only --cv-* tokens; white text on primary and dark overlays on images are the
// two allowed exceptions. Measurements follow the design board's Create screen.
const CSS = `
.cvc { flex: 1; min-height: 0; display: flex; }
.cvc-panel { width: 432px; flex-shrink: 0; border-right: 1px solid var(--cv-border); display: flex; flex-direction: column; min-height: 0; }
.cvc-form { flex: 1; min-height: 0; overflow: auto; padding: 14px 16px; display: flex; flex-direction: column; gap: 14px; }
.cvc-form > *, .cvc-foot > *, .cvc-results > * { flex-shrink: 0; }
.cvc-foot { padding: 12px 16px 16px; border-top: 1px solid var(--cv-border); display: flex; flex-direction: column; gap: 10px;
  background: var(--cv-bg); }
.cvc-main { flex: 1; min-width: 0; display: flex; flex-direction: column; min-height: 0; }
.cvc-mainhead { display: flex; align-items: center; gap: 8px; padding: 12px 16px; border-bottom: 1px solid var(--cv-border); }
.cvc-results { flex: 1; min-height: 0; overflow: auto; padding: 14px 16px; display: flex; flex-direction: column; gap: 14px; }

.cvc-lbl { font-size: 12px; font-weight: 600; color: var(--cv-muted-fg); }
.cvc-sec { display: flex; flex-direction: column; gap: 6px; }
.cvc-row { display: flex; align-items: center; gap: 8px; min-width: 0; }
/* Text actions (Change, Swap, Add LoRA, Enhance...): a quiet button, not a blue link. */
.cvc-lnk { display: inline-flex; align-items: center; gap: 4px; border: 0; border-radius: 6px; padding: 3px 8px;
  background: color-mix(in srgb, var(--cv-fg) 7%, transparent); color: var(--cv-fg); font-size: 12px; font-weight: 600;
  cursor: pointer; font-family: inherit; white-space: nowrap; text-decoration: none; transition: background .12s; }
.cvc-lnk:hover { background: color-mix(in srgb, var(--cv-fg) 14%, transparent); }
.cvc-lnk:disabled { opacity: .45; cursor: default; background: color-mix(in srgb, var(--cv-fg) 7%, transparent); }
.cvc-lnk--plain { background: transparent; padding: 0; border-radius: 0; color: var(--cv-muted-fg); }
.cvc-lnk--plain:hover { background: transparent; color: var(--cv-fg); }
.cvc-count { font-size: 11px; font-weight: 600; background: var(--cv-secondary); border-radius: 9999px; padding: 1px 7px; }
.cvc-hint { font-size: 12px; color: var(--cv-muted-fg); line-height: 1.45; }
.cvc-card { border-radius: 10px; background: var(--cv-card); border: 1px solid var(--cv-border); }

.cvc-seg { display: flex; gap: 2px; background: var(--cv-secondary); border-radius: 8px; padding: 3px; }
.cvc-seg > button { flex: 1; height: 28px; border: 0; border-radius: 6px; font-weight: 600; background: transparent;
  color: var(--cv-muted-fg); cursor: pointer; font-family: inherit; font-size: 13px; white-space: nowrap; }
.cvc-mainhead .cvc-seg { flex: 0 0 auto; }
.cvc-mainhead .cvc-seg > button { flex: 0 0 auto; padding: 0 12px; }
.cvc-seg > button[aria-checked="true"], .cvc-seg > button[aria-selected="true"] { background: var(--cv-muted); color: var(--cv-fg); }

.cvc-type { padding: 10px; display: flex; flex-direction: column; gap: 10px; }
.cvc-tile { width: 36px; height: 36px; border-radius: 8px; background: var(--cv-secondary); display: flex; align-items: center;
  justify-content: center; flex-shrink: 0; }
.cvc-ops { display: flex; gap: 6px; }
.cvc-op { flex: 1; height: 34px; border-radius: 8px; font-weight: 600; border: 1px solid var(--cv-border); background: transparent;
  color: var(--cv-muted-fg); cursor: pointer; font-family: inherit; font-size: 13px; min-width: 0; padding: 0 6px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cvc-op[aria-selected="true"] { border-color: var(--cv-primary); background: color-mix(in srgb, var(--cv-primary) 14%, transparent);
  color: var(--cv-fg); }
.cvc-op:disabled { opacity: .5; cursor: not-allowed; font-size: 12px; }

.cvc-eco { overflow: hidden; }
.cvc-eco-head { padding: 9px 12px; border-bottom: 1px solid var(--cv-border); }
.cvc-model { padding: 10px 12px; gap: 10px; }
.cvc-model-thumb { width: 52px; height: 52px; border-radius: 8px; flex-shrink: 0; overflow: hidden;
  background: color-mix(in srgb, var(--cv-primary) 22%, var(--cv-muted)); }
.cvc-model-thumb .cv-thumb { width: 100%; height: 100%; border-radius: 8px; }
.cvc-res-thumb { width: 28px; height: 28px; border-radius: 6px; overflow: hidden; flex-shrink: 0; background: var(--cv-muted); }
.cvc-res-thumb:empty { display: none; }
.cvc-res-thumb .cv-thumb { width: 100%; height: 100%; }
.cvc-pick-thumb { width: 48px; height: 48px; border-radius: 6px; flex-shrink: 0; }
.cvc-model-name { display: flex; flex-direction: column; gap: 2px; flex: 1; min-width: 0; }
.cvc-model-name > span:first-child { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cvc-state { font-size: 12px; font-weight: 600; }
.cvc-state--success { color: var(--cv-success); }
.cvc-state--warning { color: var(--cv-warning); }
.cvc-state--danger { color: var(--cv-destructive); }
.cvc-state--muted { color: var(--cv-muted-fg); }
.cvc-state--primary { color: var(--cv-primary); }

.cvc-res { display: flex; flex-direction: column; gap: 6px; padding: 8px 10px; border-radius: 8px; background: var(--cv-secondary); }
.cvc-res-name { font-weight: 500; flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cvc-x { border: 0; background: transparent; color: var(--cv-muted-fg); padding: 0 2px; cursor: pointer; font-size: 16px; line-height: 1; }
.cvc-x:hover { color: var(--cv-fg); }
.cvc-range { flex: 1; accent-color: var(--cv-primary); min-width: 0; }
.cvc-val { font-size: 12px; width: 38px; text-align: right; }

.cvc-prompt { resize: vertical; border: 0; border-radius: 8px; background: var(--cv-input); padding: 10px; line-height: 1.5;
  color: var(--cv-fg); font-family: inherit; font-size: 13px; min-height: 40px; }
.cvc-prompt:focus { outline: 2px solid var(--cv-ring, var(--cv-primary)); outline-offset: -1px; }

.cvc-ratios { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; }
.cvc-ratio { height: 54px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 2px;
  border-radius: 8px; border: 1px solid transparent; background: var(--cv-secondary); color: var(--cv-fg); cursor: pointer;
  font-family: inherit; font-size: 13px; }
.cvc-ratio[aria-pressed="true"] { border-color: var(--cv-primary); background: color-mix(in srgb, var(--cv-primary) 14%, var(--cv-secondary)); }
.cvc-ratio > span:last-child { font-size: 11px; color: var(--cv-muted-fg); }
.cvc-ratio:hover { background: var(--cv-accent); }

.cvc-pill { height: 30px; padding: 0 10px; border-radius: 9999px; border: 0; background: var(--cv-secondary); color: var(--cv-fg);
  cursor: pointer; font-family: inherit; font-size: 13px; display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
.cvc-pill:hover { background: var(--cv-accent); }
.cvc-pill > span:first-child { color: var(--cv-muted-fg); }

.cvc-adv { border-radius: 10px; border: 1px solid var(--cv-border); overflow: hidden; }
.cvc-adv-head { padding: 10px 12px; background: var(--cv-card); border: 0; width: 100%; cursor: pointer; font-family: inherit;
  color: var(--cv-fg); font-size: 13px; text-align: left; }
.cvc-adv-head[aria-expanded="true"] { border-bottom: 1px solid var(--cv-border); }
.cvc-adv-body { padding: 12px; display: flex; flex-direction: column; gap: 14px; }
.cvc-preset { height: 24px; padding: 0 8px; border-radius: 6px; border: 0; font-size: 12px; font-weight: 600;
  background: var(--cv-secondary); color: var(--cv-muted-fg); cursor: pointer; font-family: inherit; }
.cvc-preset[aria-pressed="true"] { background: var(--cv-primary); color: #fff; }
.cvc-fld { height: 32px; border: 0; border-radius: 8px; background: var(--cv-input); padding: 0 10px; box-sizing: border-box;
  color: var(--cv-fg); font-family: inherit; font-size: 13px; min-width: 0; }
.cvc-fld:focus { outline: 2px solid var(--cv-ring, var(--cv-primary)); outline-offset: -1px; }
.cvc-numfld { width: 64px; text-align: right; }
.cvc-btn2 { height: 32px; padding: 0 12px; border-radius: 8px; border: 0; background: var(--cv-secondary); color: var(--cv-fg);
  cursor: pointer; font-family: inherit; font-size: 13px; }
.cvc-btn2[aria-pressed="true"] { background: var(--cv-muted); font-weight: 600; }
.cvc-btn2:hover { background: var(--cv-accent); }
.cvc-dashed { height: 32px; border-radius: 8px; border: 1px dashed var(--cv-border); background: transparent;
  color: var(--cv-muted-fg); cursor: pointer; font-family: inherit; font-size: 13px; padding: 0 10px; }
.cvc-dashed:hover { color: var(--cv-fg); border-color: var(--cv-muted-fg); }
.cvc-cn { padding: 8px; border-radius: 8px; background: var(--cv-secondary); gap: 10px; align-items: flex-start; }
.cvc-cn-img { width: 44px; height: 44px; border-radius: 6px; flex-shrink: 0; object-fit: cover;
  background: color-mix(in srgb, var(--cv-fg) 10%, var(--cv-muted)); }
.cvc-src { display: flex; gap: 10px; align-items: center; padding: 8px; border-radius: 8px; background: var(--cv-secondary); }
.cvc-src img { width: 64px; height: 64px; border-radius: 6px; object-fit: cover; background: var(--cv-muted); flex-shrink: 0; }

.cvc-runon { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; }
.cvc-runopt { height: 52px; display: flex; flex-direction: column; align-items: flex-start; justify-content: center; gap: 2px;
  padding: 0 12px; border-radius: 8px; border: 1px solid var(--cv-border); background: transparent; color: var(--cv-fg);
  cursor: pointer; font-family: inherit; font-size: 13px; text-align: left; min-width: 0; }
.cvc-runopt > span:last-child { font-size: 12px; color: var(--cv-muted-fg); white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; max-width: 100%; }
.cvc-runopt[aria-checked="true"] { border-color: var(--cv-primary); background: color-mix(in srgb, var(--cv-primary) 14%, transparent); }
.cvc-runopt[data-off="true"] > span:first-child { color: var(--cv-muted-fg); }
.cvc-before { padding: 10px 12px; display: flex; flex-direction: column; gap: 6px; }
.cvc-check { font-size: 12.5px; }
.cvc-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
.cvc-dot--success { background: var(--cv-success); }
.cvc-dot--warning { background: var(--cv-warning); }
.cvc-dot--danger { background: var(--cv-destructive); }
.cvc-dot--primary { background: var(--cv-primary); }
.cvc-dot--muted { background: var(--cv-muted-fg); }
.cvc-ell { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cvc-sep { height: 1px; background: var(--cv-border); margin: 2px 0; }
.cvc-slots { display: flex; gap: 3px; }
.cvc-slots > span { width: 14px; height: 5px; border-radius: 9999px; background: var(--cv-muted); }
.cvc-slots > span[data-on="true"] { background: var(--cv-primary); }

.cvc-go { display: flex; align-items: center; gap: 8px; }
.cvc-qty { display: flex; flex-direction: column; align-items: center; justify-content: center; width: 56px; height: 44px;
  border-radius: 8px; background: var(--cv-input); flex-shrink: 0; position: relative; }
.cvc-qty input { width: 40px; border: 0; background: transparent; text-align: center; font-weight: 600; font-size: 14px;
  color: var(--cv-fg); font-family: inherit; padding: 0; -moz-appearance: textfield; }
.cvc-qty input::-webkit-inner-spin-button, .cvc-qty input::-webkit-outer-spin-button { -webkit-appearance: none; margin: 0; }
.cvc-qty > span { font-size: 10px; color: var(--cv-muted-fg); }
.cvc-gen { flex: 1; height: 44px; border-radius: 8px; border: 0; background: var(--cv-primary); color: #fff; font-weight: 600;
  font-size: 15px; cursor: pointer; font-family: inherit; min-width: 0; padding: 0 10px; white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; }
.cvc-gen[data-split="true"] { border-radius: 8px 0 0 8px; }
.cvc-gen:disabled, .cvc-cost:disabled { opacity: .55; cursor: not-allowed; }
.cvc-gen:hover:not(:disabled), .cvc-cost:hover:not(:disabled) { filter: brightness(1.08); }
.cvc-cost { height: 44px; margin-left: -8px; padding: 0 10px; border-radius: 0 8px 8px 0; border: 0;
  border-left: 1px solid color-mix(in srgb, #fff 25%, transparent); background: var(--cv-primary); color: #fff; font-weight: 600;
  cursor: pointer; font-family: inherit; font-size: 13px; white-space: nowrap; display: inline-flex; align-items: center; gap: 4px; }
.cvc-cost .cv-spinner { width: 12px; height: 12px; border-color: color-mix(in srgb, #fff 35%, transparent); border-top-color: #fff; }
.cvc-reset { width: 44px; height: 44px; border-radius: 8px; border: 0; background: var(--cv-secondary); color: var(--cv-fg);
  cursor: pointer; flex-shrink: 0; display: flex; align-items: center; justify-content: center; }
.cvc-reset:hover { background: var(--cv-accent); }
.cvc-balance { display: inline-flex; gap: 10px; }
.cvc-refused { border-left: 2px solid var(--cv-destructive); padding: 2px 0 2px 10px; line-height: 1.45; }
.cvc-outopts { gap: 8px; flex-wrap: nowrap; }
.cvc-outopts .cvc-pill { height: 26px; padding: 0 9px; font-size: 12px; white-space: nowrap; }
.cvc-balance > span { display: inline-flex; align-items: center; gap: 3px; cursor: default; font-variant-numeric: tabular-nums; }
.cvc-buzz-blue { color: var(--cv-primary); }
.cvc-buzz-yellow { color: var(--cv-warning); }
.cvc-buzz-green { color: var(--cv-success); }

.cvc-batch { border-radius: 12px; background: var(--cv-card); border: 1px solid color-mix(in srgb, var(--cv-border) 60%, transparent);
  display: flex; flex-direction: column; overflow: hidden; }
/* Header and footer strips: a shade darker than the body, divided by a hairline. */
.cvc-batch-head, .cvc-batch .cvc-acts { background: color-mix(in srgb, var(--cv-bg) 55%, var(--cv-card)); }
.cvc-batch-head { display: flex; align-items: center; gap: 8px; min-width: 0; padding: 9px 14px;
  border-bottom: 1px solid color-mix(in srgb, var(--cv-border) 60%, transparent); }
.cvc-batch-body { display: flex; flex-direction: column; gap: 10px; padding: 12px 14px 14px; }
.cvc-batch .cvc-acts { padding: 6px 10px; border-top: 1px solid color-mix(in srgb, var(--cv-border) 60%, transparent); }
.cvc-batch-meta { font-size: 12px; color: var(--cv-muted-fg); min-width: 0; flex: 1; }
.cvc-batch-time { font-size: 12px; color: var(--cv-muted-fg); white-space: nowrap; }
.cvc-pill-state { display: inline-flex; align-items: center; gap: 6px; height: 22px; padding: 0 9px; border-radius: 9999px;
  font-size: 12px; font-weight: 600; white-space: nowrap; }
.cvc-pill-state .cvc-dot { width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.cvc-pill-state--success { color: var(--cv-success); background: color-mix(in srgb, var(--cv-success) 14%, transparent); }
.cvc-pill-state--destructive { color: var(--cv-destructive); background: color-mix(in srgb, var(--cv-destructive) 14%, transparent); }
.cvc-pill-state--info, .cvc-pill-state--primary { color: var(--cv-primary); background: color-mix(in srgb, var(--cv-primary) 14%, transparent); }
.cvc-pill-state--muted { color: var(--cv-muted-fg); background: var(--cv-secondary); }
.cvc-where { display: inline-flex; align-items: center; gap: 4px; height: 22px; font-size: 11.5px; font-weight: 500; color: var(--cv-muted-fg);
  background: var(--cv-secondary); border-radius: 9999px; padding: 0 8px; white-space: nowrap; }
.cvc-batch-prompt { margin: 0; font-size: 13px; line-height: 1.45; color: var(--cv-fg); opacity: .85; display: -webkit-box;
  -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
.cvc-imgs { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; align-items: start; }
.cvc-imgs--one { grid-template-columns: minmax(0, 280px); }
.cvc-img { position: relative; width: 100%; max-height: 360px; border-radius: 10px; overflow: hidden; background: var(--cv-muted);
  border: 0; padding: 0; cursor: zoom-in; }
.cvc-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
.cvc-img--ph { background: color-mix(in srgb, var(--cv-primary) 10%, var(--cv-muted)); cursor: default; }
.cvc-img--note { display: flex; align-items: center; justify-content: center; padding: 8px; text-align: center;
  font-size: 11px; color: var(--cv-muted-fg); }
.cvc-img--broken img { visibility: hidden; }
.cvc-img--broken::after { content: "Link expired: reopen My generations"; position: absolute; inset: 0; display: flex;
  align-items: center; justify-content: center; padding: 8px; text-align: center; font-size: 11px; color: var(--cv-muted-fg); }
.cvc-media { width: 100%; height: 100%; object-fit: cover; display: block; background: var(--cv-muted); }
.cvc-img--audio { grid-column: 1 / -1; max-width: 420px; }
.cvc-audio { display: flex; flex-direction: column; justify-content: center; gap: 6px; padding: 10px; height: 100%;
  box-sizing: border-box; background: var(--cv-secondary); }
.cvc-audio audio { width: 100%; height: 32px; }
.cvc-audio--full { height: auto; min-height: 140px; align-items: center; border-radius: 8px; }
.cvc-3d { height: 100%; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px;
  background: color-mix(in srgb, var(--cv-primary) 10%, var(--cv-muted)); color: var(--cv-muted-fg); }
.cvc-3d--full { min-height: 220px; border-radius: 8px; }
video.cvc-lightbox { width: 100%; background: var(--cv-muted); }
.cvc-img-acts { position: absolute; right: 6px; bottom: 6px; display: flex; gap: 4px; opacity: 0; transition: opacity .12s; }
.cvc-img:hover .cvc-img-acts, .cvc-img:focus-within .cvc-img-acts { opacity: 1; }
.cvc-img-act { width: 28px; height: 28px; display: inline-flex; align-items: center; justify-content: center; border-radius: 8px; border: 0;
  background: rgb(0 0 0 / 0.6); color: #fff; cursor: pointer; backdrop-filter: blur(4px); }
.cvc-img-act:hover { background: rgb(0 0 0 / 0.82); }
.cvc-acts { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.cvc-act { display: inline-flex; align-items: center; gap: 6px; height: 28px; padding: 0 10px; border-radius: 7px; border: 0;
  background: transparent; color: var(--cv-muted-fg); font-size: 12.5px; font-weight: 500; cursor: pointer; font-family: inherit; }
.cvc-act:hover, .cvc-act[aria-pressed="true"] { background: var(--cv-secondary); color: var(--cv-fg); }
.cvc-act--icon { width: 28px; padding: 0; justify-content: center; }
.cvc-act--danger:hover { color: var(--cv-destructive); background: color-mix(in srgb, var(--cv-destructive) 14%, transparent); }
.cvc-act:disabled { opacity: .5; cursor: default; }
.cvc-err { font-size: 12px; color: var(--cv-muted-fg); line-height: 1.45; }
.cvc-err b { color: var(--cv-fg); font-weight: 600; }

.cvc-pick { display: flex; flex-direction: column; gap: 10px; min-height: 360px; justify-content: flex-start; }
.cvc-pick > * { flex: 0 0 auto; }
.cvc-pick-list { display: flex; flex-direction: column; gap: 2px; max-height: 56vh; overflow: auto; margin: 0 -6px; }
.cvc-pick-item { display: flex; gap: 12px; align-items: center; padding: 8px 6px; border-radius: 10px; border: 0;
  background: transparent; color: var(--cv-fg); cursor: pointer; text-align: left; font-family: inherit; font-size: 13px; }
.cvc-pick-item:hover, .cvc-pick-item:focus-visible { background: var(--cv-secondary); }
.cvc-verchip { display: inline-flex; align-items: center; gap: 4px; max-width: 170px; height: 28px; padding: 0 8px 0 10px;
  border-radius: 8px; border: 1px solid var(--cv-border); background: transparent; color: var(--cv-fg); font: inherit;
  font-size: 12px; cursor: pointer; }
.cvc-verchip:hover, .cvc-verchip[aria-expanded="true"] { background: var(--cv-accent); }
.cvc-verchip svg { flex-shrink: 0; color: var(--cv-muted-fg); }
.cvc-pick-item:focus-visible { background: var(--cv-accent); }
.cvc-pick-item:focus-visible { outline: 2px solid var(--cv-ring, var(--cv-primary)); outline-offset: -1px; }
.cvc-pick-item img, .cvc-pick-ph { width: 48px; height: 48px; border-radius: 6px; object-fit: cover; flex-shrink: 0; background: var(--cv-muted); }
.cvc-pick-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; max-height: 52vh; overflow: auto; }
.cvc-pick-grid button { height: 110px; border-radius: 8px; overflow: hidden; border: 2px solid transparent; padding: 0;
  background: var(--cv-muted); cursor: pointer; }
.cvc-pick-grid button:hover, .cvc-pick-grid button:focus-visible { border-color: var(--cv-primary); }
.cvc-pick-grid img { width: 100%; height: 100%; object-fit: cover; display: block; }
.cvc-sizes { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; }
.cvc-lightbox { max-width: 100%; max-height: 70vh; display: block; margin: 0 auto; border-radius: 8px; }
.cvc-log { font-family: var(--cv-mono, ui-monospace, monospace); font-size: 11px; background: var(--cv-secondary); border-radius: 8px;
  padding: 8px; max-height: 160px; overflow: auto; white-space: pre-wrap; }
`;

let injected = false;
export function ensureCreateStyles() {
  if (injected || typeof document === "undefined") return;
  injected = true;
  const el = document.createElement("style");
  el.dataset.civicomfy = "session-c-create";
  el.textContent = CSS;
  document.head.appendChild(el);
}
