// Addressing a TURN of a run's transcript: the one way a rail card, a result row or a deep link sends
// the reader to where something happened.
//
// A turn's address is the `data-turn` attribute its box carries (turn-box.js) and nothing else, so
// there are no ids to keep unique across the transcripts mounted on one page. A control that leads to
// a turn carries `data-turn-link="<n>"`.

import { flash, openFolds } from "/static/lib/landing.js";
import { parseHash, setQuery } from "/static/lib/router.js";

// How long a mount looks for the turn its `?turn=` names: the transcript's first page arrives after
// the view mounts. Past this the link is stale, and landing nowhere beats landing somewhere else.
const LAND_WINDOW_MS = 6000;
const LAND_POLL_MS = 150;

/** The box of `turn` in the page's OUTERMOST transcript, or null. An unfolded child's transcript sits
 *  inside its parent's and has a turn 3 of its own; and a main transcript hidden under a child run's
 *  tab is no destination — the href re-renders the view on it. */
function findTurn(root, turn) {
  const main = root.querySelector(".transcript");
  if (!main || main.closest("[hidden]")) return null;
  for (const box of main.querySelectorAll(`.turn[data-turn="${CSS.escape(String(turn))}"]`)) {
    if (box.closest(".transcript") === main) return box;
  }
  return null;
}

/** Scroll to the turn and flash it; false when it is not on the page. */
function landOnTurn(root, turn) {
  const box = findTurn(root, turn);
  if (!box) return false;
  openFolds(box);
  box.scrollIntoView({ block: "center" });
  flash(box);
  return true;
}

/** Make every turn link under `root` land, and land the `?turn=` the page was opened with. Returns
 *  the `(turn) => href` a card puts on its links. `root` is the view's own container: the listener
 *  goes with it, so there is nothing to tear down. */
export function wireTurnLinks(root, runId) {
  root.addEventListener("click", (e) => {
    const link = e.target.closest?.("[data-turn-link]");
    if (!link || !root.contains(link)) return;
    const turn = link.getAttribute("data-turn-link");
    // Landing in place keeps the live tail's position; only a turn that is not on the page follows
    // the href, which re-renders the view on it.
    if (!landOnTurn(root, turn)) return;
    e.preventDefault();
    setQuery({ turn });
  });

  const wanted = parseHash().query.turn;
  if (wanted) {
    const started = Date.now();
    const tryLand = () => {
      if (!root.isConnected || Date.now() - started > LAND_WINDOW_MS) return;
      if (!landOnTurn(root, wanted)) setTimeout(tryLand, LAND_POLL_MS);
    };
    setTimeout(tryLand, LAND_POLL_MS);
  }

  return (turn) => `#/run/${encodeURIComponent(runId)}?turn=${turn}`;
}
