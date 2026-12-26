// Landing on a node: what every journey that sends the reader to something on the page does
// around its scroll.

/** Open every <details> on the way to `node`, and the page tab it sits under: inside a closed
 *  fold or a hidden pane it has no box, so a scroll to it lands nowhere. */
export function openFolds(node) {
  const pane = node.closest("[data-tab-pane]");
  // the pane's owner (components/ui/page-tabs.js) shows it; `hidden` is not this module's to write
  if (pane?.hidden) pane.dispatchEvent(new CustomEvent("tab-show"));
  for (let d = node.closest("details"); d; d = d.parentElement?.closest("details")) d.open = true;
}

/** Light `node` with the landing outline (`.ref-flash`, a 2.4 s animation), and take the class
 *  off once it has played so the next landing on the same node animates again. */
export function flash(node) {
  node.classList.add("ref-flash");
  setTimeout(() => node.classList.remove("ref-flash"), 2500);
}

/** Open every fold on the way to `node`, bring it to the middle of the screen, flash it. */
export function reveal(node) {
  if (!node) return false;
  openFolds(node);
  node.scrollIntoView({ block: "center" });
  flash(node);
  return true;
}

const READER_MOVES = ["wheel", "touchstart", "keydown", "pointerdown"];

/** Land on `node` as a page OPENS on it: reveal it, then HOLD it in place while the sections above it
 *  fill in, which would push it down the screen. The hold ends at the reader's first move, or after
 *  `holdMs`. */
export function landOn(root, node, { holdMs = 1500 } = {}) {
  if (!reveal(node)) return;
  const ro = new ResizeObserver(() => node.scrollIntoView({ block: "center" }));
  const stop = () => {
    ro.disconnect();
    for (const ev of READER_MOVES) removeEventListener(ev, stop, true);
  };
  for (const ev of READER_MOVES) addEventListener(ev, stop, { capture: true, passive: true });
  ro.observe(root);
  setTimeout(stop, holdMs);
}
