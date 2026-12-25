// The head of the run page: which run this is, the word for its state, whether the page is attached to
// it, and how long it has taken. The levers a reader rarely needs sit in its ⋯ menu.

import { moreMenu } from "/static/components/ui/more-menu.js";
import { fmtAbs, fmtDur, toDate } from "/static/lib/format.js";
import { TERMINAL, WORKING } from "/static/lib/states.js";
import { el, streamStatus } from "/static/lib/util.js";

const TICK_MS = 5000;

/** Colour only for a run that is live, asks, or needs a look; a finished one is silent. */
function stateTone(state) {
  if (WORKING.has(state)) return "live";
  if (state === "waiting_user") return "summons";
  if (state === "failed") return "err";
  return state === "finished" ? "" : "warn";
}

/**
 * The head of the run of `slug` started at `ts`: `node`, and the hosts others fill — `controls`,
 * `nav` (the way to other runs) and `menu` (the ⋯ panel). `setState(state, updated)` paints the state
 * and the duration, `setHome(home)` names a home that is not a routine, `setStream(status)` the live
 * stream, `stop()` ends the clock.
 */
export function createRunHead({ slug, ts }) {
  const word = el("span", { class: "word run-state" }, "connecting");
  const stream = streamStatus();
  const duration = el("span", { class: "muted" });
  const controls = el("div", { class: "row" });
  const nav = el("span", {});
  const more = moreMenu("more for this run");
  const kicker = el("div", { class: "kicker", hidden: true });
  const title = el("a", { href: `#/routine/${slug}` }, slug);
  const node = el("div", { class: "page-head" },
    el("div", {}, kicker,
      el("h1", {}, title, `, run of ${fmtAbs(ts)}`),
      el("div", { class: "runbar" }, word, stream.node, duration)),
    el("div", { class: "row" }, controls, nav, more));

  // From the start to now while the run is live; an ended one stands at its last update.
  let state = "", updated = "";
  function showDuration() {
    const start = toDate(ts);
    const end = TERMINAL.has(state) ? toDate(updated) : new Date();
    if (start && end) duration.textContent = `⏱ ${fmtDur((end - start) / 1000)}`;
  }
  const clock = setInterval(showDuration, TICK_MS);

  return {
    node, controls, nav, menu: more.pop, setStream: stream.set,
    setState(next, at) {
      state = next;
      if (at) updated = at;
      word.textContent = state;
      word.className = `word run-state ${stateTone(state)}`;
      showDuration();
    },
    setHome(home) {
      if (home === "routine") return;   // the crumbs already say it
      kicker.textContent = `${home === "background" ? "background task" : home} / ${slug}`;
      kicker.hidden = false;
      // a detached task has no page of its own: its result goes to its owner
      if (home === "background") title.removeAttribute("href");
      else title.href = `#/conversations/${slug}`;
    },
    stop() { clearInterval(clock); },
  };
}
