// The edge of the settled history: the store reads it as a window of the newest rows, so the page
// says how much of it is showing and offers the next step, instead of a list that silently stops.

import { act, el } from "/static/lib/util.js";
import { wantSettled, loadQuestions } from "/static/data/questions-store.js";

/** Settled rows per step: the first window, and each "show older". */
export const SETTLED_PAGE = 25;

/** The footer under the list, or null when every settled decision is shown. `snapshot` is the
 *  store's; `onLoaded` gets the wider one the button fetched. */
export function settledMore(snapshot, onLoaded) {
  const total = snapshot?.settledTotal || 0;
  const shown = Math.min(snapshot?.settled || 0, total);
  if (shown >= total) return null;
  const more = el("button", { class: "btn small", "data-settled-more": "" },
    `show ${Math.min(SETTLED_PAGE, total - shown)} older`);
  more.onclick = () => act(more, async () => {
    wantSettled(shown + SETTLED_PAGE);
    onLoaded(await loadQuestions());
  });
  return el("div", { class: "row mt faint small", style: "gap:10px" },
    el("span", {}, `settled: showing the newest ${shown} of ${total}`), more);
}
