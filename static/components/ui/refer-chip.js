// The "refer to" chip of a composer: the message being replied to, and a way to drop it. The send
// quotes it at the head of the text (components/transcript/message-parts.js owns that convention).

import { el } from "/static/lib/util.js";

/** `{ node, setRef, pending, clear }`. `setRef({ label, snippet })` shows the reference and focuses
 *  `focusEl`, the composer; `pending` is the one set, or null. */
export function referChip(focusEl, { className = "composer-ref" } = {}) {
  let pending = null;
  const refText = el("span", { class: "ref-text" });
  const refClear = el("button", { class: "btn small ghost", title: "drop the reference" }, "✕");
  const node = el("div", { class: className, hidden: true }, "↩ ", refText, refClear);
  const setRef = (r) => {
    pending = r;
    node.hidden = !r;
    if (r) { refText.textContent = `${r.label}: ${r.snippet}`; focusEl.focus(); }
  };
  refClear.onclick = () => setRef(null);
  return { node, setRef, get pending() { return pending; }, clear: () => setRef(null) };
}
