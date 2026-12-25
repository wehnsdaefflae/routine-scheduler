// The console's dialogs, in place of every native confirm() and prompt(). `openModal` is the shell
// under all of them, so what makes an overlay a DIALOG is written once: its role and name, focus
// moved in, trapped and given back, Escape — and a click on the scrim, unless opted out — to cancel.
//   if (!(await confirmDialog("Delete X?"))) return;
//   const name = await promptDialog("new tag"); if (name == null) return;

import { el } from "/static/lib/util.js";

const FOCUSABLE = "button, input, select, textarea, a[href], [tabindex]:not([tabindex='-1'])";
let labels = 0;

/**
 * Mount `panel` as a modal dialog; returns its close(), which gives focus back to what held it.
 * `label` is the element that names the dialog, `focus` the control focused on open, `onCancel`
 * what Escape and a click on the scrim do. `scrimCancels: false` is for an editor holding half-made
 * changes: a stray click then does nothing, while Escape and its own button still cancel.
 */
export function openModal(panel, { label, focus, onCancel, scrimCancels = true }) {
  const opener = document.activeElement;
  if (label) {
    label.id ||= `modal-label-${++labels}`;
    panel.setAttribute("aria-labelledby", label.id);
  }
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-modal", "true");
  // A click on the dialog's own text focuses the nearest focusable ancestor: this panel, so that it
  // is never the page behind, out of reach of the keys and the trap below.
  panel.tabIndex = -1;
  const overlay = el("div", { class: "modal-overlay" }, panel);
  overlay.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); onCancel(); return; }
    if (e.key !== "Tab") return;
    e.preventDefault();
    const stops = [...panel.querySelectorAll(FOCUSABLE)]
      .filter((n) => !n.disabled && n.getClientRects().length);
    if (!stops.length) { panel.focus(); return; }
    const i = stops.indexOf(document.activeElement);
    const next = e.shiftKey ? (i <= 0 ? stops.length - 1 : i - 1)
                            : (i === -1 || i === stops.length - 1 ? 0 : i + 1);
    stops[next].focus();
  });
  if (scrimCancels) overlay.addEventListener("click", (e) => { if (e.target === overlay) onCancel(); });
  // and one that does not cancel must not take the focus either, for the same reason
  else overlay.addEventListener("mousedown", (e) => { if (e.target === overlay) e.preventDefault(); });
  document.body.append(overlay);
  (focus || panel).focus();
  return () => {
    overlay.remove();
    if (opener && document.contains(opener)) opener.focus();
  };
}

function modal({ message, input = null, confirmLabel, danger, required = false }) {
  return new Promise((resolve) => {
    const cancelValue = input ? null : false;
    const ok = el("button", { class: danger ? "btn danger armed" : "btn primary" }, confirmLabel);
    const cancel = el("button", { class: "btn" }, "cancel");
    const msg = el("div", { class: "dlg-msg" }, message);
    const panel = el("div", { class: "panel" }, msg, input,
      el("div", { class: "row mt", style: "justify-content:flex-end; gap:8px" }, cancel, ok));
    const done = (value) => { close(); resolve(value); };
    // The handler checks `disabled` too: Enter calls it directly, past the disabled button.
    if (required) {
      const sync = () => { ok.disabled = !input.value.trim(); };
      sync();
      input.addEventListener("change", sync);
      input.addEventListener("input", sync);
    }
    ok.onclick = () => { if (!ok.disabled) done(input ? input.value.trim() : true); };
    cancel.onclick = () => done(cancelValue);
    // Enter confirms from the input or the panel; a focused BUTTON keeps its own, or Enter on
    // "cancel" would run the very action the reader had tabbed away from.
    panel.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && e.target.tagName !== "BUTTON") { e.preventDefault(); ok.onclick(); }
    });
    const close = openModal(panel, { label: msg, focus: input || ok,
                                     onCancel: () => done(cancelValue) });
  });
}

/** Ask yes or no: resolves true or false. The confirm is red unless `danger` is false. */
export function confirmDialog(message, { confirmLabel = "confirm", danger = true } = {}) {
  return modal({ message, confirmLabel, danger });
}

/** Ask yes or no with ONE choice to make first: `select`, whose empty option means "not chosen yet".
 *  Resolves the chosen value, or null on cancel. */
export function chooseDialog(message, select, { confirmLabel = "confirm", danger = true } = {}) {
  return modal({ message, input: select, confirmLabel, danger, required: true });
}

/** Ask for a line of text: resolves it trimmed, or null on cancel. */
export function promptDialog(message, { placeholder = "", value = "" } = {}) {
  const input = el("input", { type: "text", placeholder, "data-nopersist": true,
    style: "width:100%; margin-top:10px" });
  input.value = value;
  return modal({ message, input, confirmLabel: "ok", danger: false });
}
