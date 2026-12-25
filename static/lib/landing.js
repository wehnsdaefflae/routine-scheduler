// Landing on a node: what every journey that sends the reader to something on the page does
// before and after its scroll.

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
