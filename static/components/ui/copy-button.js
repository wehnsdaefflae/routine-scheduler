// A button that copies a text. The browser may deny the clipboard (an insecure origin, an unfocused
// page): a copy that did not happen is said, never shown as one that did.

import { el, toast } from "/static/lib/util.js";

const MARK_MS = 1200;

/** `said(copied, button)` words the outcome; `getText` is asked at the press. */
function copying(attrs, label, getText, said) {
  const btn = el("button", attrs, label);
  btn.onclick = async () => {
    let copied = true;
    try { await navigator.clipboard.writeText(getText()); } catch { copied = false; }
    said(copied, btn);
  };
  return btn;
}

/** The corner control of a message or a row: ⧉, then ✓ or ✕ for a moment. */
export function copyGlyph(getText, cls = "copy-msg", title = "copy message text") {
  return copying({ class: cls, title }, "⧉", getText, (copied, btn) => {
    btn.textContent = copied ? "✓" : "✕";
    setTimeout(() => { btn.textContent = "⧉"; }, MARK_MS);
  });
}

/** The "copy" button beside a value: a toast says `okMsg`, or how to copy it by hand. */
export function copyButton(text, okMsg) {
  return copying({ class: "btn small", style: "margin-left:8px" }, "copy", () => text, (copied) => {
    if (copied) toast(okMsg);
    else toast("clipboard blocked — select the text and press Ctrl-C", 4000, { error: true });
  });
}
